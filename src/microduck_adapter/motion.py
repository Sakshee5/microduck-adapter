"""Bounded motion commands. robotd owns balance and executes the pretrained policies."""

from dataclasses import dataclass
from time import monotonic

from behavior_adapter import schemas

from .expressions import EXPRESSIONS
from .skills import SKILLS

POSTURES = {"sit": "sit", "stand": "walk", "neutral": "walk"}
SIT_RAMP = 2.15
SKILL_SETTLE = 0.12
DIRECTIONS = {"forward": (0.20, 0), "turn_left": (0, 0.85), "turn_right": (0, -0.85)}
WALK = {
    "type": "object", "additionalProperties": False,
    "properties": {
        "direction": {"type": "string", "enum": list(DIRECTIONS), "default": "forward"},
        "duration_s": {"title": "Duration (seconds)", "type": "number", "minimum": 0.5,
                       "maximum": 8, "default": 3},
    },
}


def claims(name):
    if name in EXPRESSIONS:
        return {"duck.head": "write", "duck.legs": "write", "duck.voice": "write"}
    if name == "walk":
        return {"duck.legs": "write"}
    return {"duck.head": "write", "duck.legs": "write"}


def check_state(state, skill=None):
    safety = state["safety"]
    for flag in ("fallen", "limp", "picked_up"):
        if safety[flag]:
            raise RuntimeError(f"Microduck is {flag}")
    if skill and state["policy"] in (skill, skill + ":unwind"):
        return
    if state["policy"] not in ("walk", "sit", "rise"):
        raise RuntimeError(f"Unexpected policy: {state['policy']}")


@dataclass
class OutputGuard:
    """Keep release conditions across sessions without retaining an old socket."""

    target: str | None = None
    until: float = 0
    stop_error: str | None = None

    def stop(self, robot):
        try:
            robot.command("stop")
        except Exception as exc:
            self.stop_error = str(exc) or type(exc).__name__
            raise
        self.stop_error = None

    def confirm_release(self, robot):
        if self.target is not None:
            _, state = robot.latest()
            if monotonic() < self.until or state["policy"] != self.target:
                raise RuntimeError("Microduck output busy")
        if self.stop_error is not None:
            # Only a stop may be retried on a new connection, never the motion.
            self.stop(robot)


class Motion:
    def __init__(self, robot, name, arguments, clock=None, voice=None, guard=None):
        self.robot = robot
        self.name = name
        self.guard = guard or OutputGuard()
        self.clock = clock or monotonic
        self.status = "running"
        self.error = None
        self.elapsed = 0
        self.next_send = 0
        self.skill_sent = None
        self.skill_seen = False
        self.skill = None
        if name == "walk":
            options = schemas.validate_payload(WALK, arguments, defaults=True)
            self.duration = options["duration_s"]
            self.velocity = DIRECTIONS[options["direction"]]
        else:
            schemas.validate_arguments(schemas.EMPTY, arguments)
        state = self.checked_posture()
        if name != "walk":
            # A stop waits for a reply. Recheck feedback before each subsequent command.
            self.guard.stop(robot)
            self.checked_posture()
            robot.command("head")
            state = self.checked_posture()
        if name in POSTURES:
            self.target = POSTURES[name]
            self.changed = state["policy"] != self.target
            if self.changed:
                self.dispatch("sit_toggle", self.target, SIT_RAMP if self.target == "sit" else 0)
        elif name in SKILLS:
            self.skill, self.duration = SKILLS[name]
        elif name in EXPRESSIONS:
            clip, duration = EXPRESSIONS[name]
            self.duration = duration + 0.1
            self.target = "sit" if name == "devastated" else "walk"
            self.dispatch(clip, self.target, self.duration)
            if voice:
                voice.started(name)
        self.start = self.clock()

    def checked_state(self):
        _, state = self.robot.latest()
        check_state(state, self.skill if self.skill_sent is not None else None)
        return state

    def checked_posture(self):
        state = self.checked_state()
        if self.name in POSTURES:
            if state["policy"] == "rise":
                raise RuntimeError("Wait for Microduck to finish standing")
        elif state["policy"] != "walk":
            raise RuntimeError("Run Stand before walking, performing a skill or expressing an emotion")
        return state

    def dispatch(self, skill, target, duration):
        # A lost reply may mean the motion is already running. Only a definite
        # refusal (or a connection known to be dead before sending) releases it.
        self.guard.target = target
        try:
            self.robot.command("do", skill=skill)
        except RuntimeError:
            self.guard.target = None
            raise
        finally:
            self.guard.until = self.clock() + duration

    def settled(self, state):
        # The daemon labels the whole two-second descent "sit", including its ramp.
        return state["policy"] == self.target and (
            not self.changed or self.target != "sit" or self.elapsed >= SIT_RAMP
        )

    def advance(self):
        self.elapsed = self.clock() - self.start
        state = self.checked_state()
        if self.skill:
            self.advance_skill(state)
            return
        if self.name in EXPRESSIONS:
            if self.elapsed >= self.duration:
                if state["policy"] != self.target:
                    raise RuntimeError(f"{self.name} did not end in {self.target}")
                self.status = "completed"
            return
        if self.name in POSTURES:
            if self.settled(state):
                self.status = "completed"
            elif self.elapsed > 4:
                raise RuntimeError(f"Microduck did not reach {self.target}")
            return
        if state["policy"] != "walk":
            raise RuntimeError("Walking policy interrupted")
        if self.elapsed >= self.duration:
            self.release()
            self.status = "completed"
        elif self.elapsed >= self.next_send:
            self.next_send = self.elapsed + 0.025
            vx, vyaw = self.velocity
            self.robot.command("move", vx=vx, vyaw=vyaw)

    def advance_skill(self, state):
        if self.skill_sent is None:
            if state["policy"] != "walk":
                raise RuntimeError(f"{self.skill} requires standing")
            # The training entry is one second of zero commands after walking.
            if self.elapsed < 1:
                self.robot.command("move", vx=0, vyaw=0)
                self.checked_posture()
                self.robot.command("head")
                return
            if any(abs(v) > 0.01 for v in state["move"]["applied"]):
                raise RuntimeError("Microduck is still moving")
            self.dispatch(self.skill, "walk", self.duration + SKILL_SETTLE)
            self.skill_sent = self.clock() - self.start
            return

        since_start = self.elapsed - self.skill_sent
        if state["policy"] in (self.skill, self.skill + ":unwind"):
            self.skill_seen = True
        elif state["policy"] != "walk":
            raise RuntimeError(f"{self.skill} interrupted")
        elif self.skill_seen:
            if since_start >= self.duration + SKILL_SETTLE:
                self.status = "completed"
            return
        elif since_start > 0.5:
            raise RuntimeError(f"{self.skill} did not start")
        if since_start > self.duration + 0.65:
            raise RuntimeError(f"{self.skill} did not finish")

    def release(self):
        if self.name == "walk" or self.skill:
            self.guard.stop(self.robot)

    @property
    def committed(self):
        # A native timeline, seat transition or dispatched policy cannot be preempted.
        return self.status == "running" and self.guard.target is not None

    def cancel(self):
        if self.guard.stop_error is not None:
            raise RuntimeError(f"Microduck stop unconfirmed ({self.guard.stop_error})")
        if self.guard.target is not None:
            raise RuntimeError("Motion committed. Poll until the duck settles before releasing outputs.")
        if self.status != "running":
            return
        try:
            self.release()
        except Exception as exc:
            self.status = "failed"
            self.error = str(exc) or type(exc).__name__
            raise
        self.status = "cancelled"

    def poll(self):
        if self.status == "running":
            try:
                self.advance()
            except Exception as exc:
                self.status = "failed"
                self.error = str(exc) or type(exc).__name__
                if self.guard.target is None and self.guard.stop_error is None:
                    try:
                        self.release()
                    except Exception as cleanup:
                        self.error += f" (cleanup failed: {cleanup})"
                        raise RuntimeError(self.error) from exc
                raise
            if self.status == "completed":
                self.guard.target = None
        state = {"status": self.status, "result": {"action": self.name, "duration_s": self.elapsed}}
        if self.error is not None:
            state["error"] = self.error
        if self.committed:
            state["committed"] = True
        return state
