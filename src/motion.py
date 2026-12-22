"""Bounded motion commands. robotd owns balance and executes the pretrained policies."""

from contextlib import suppress
from time import monotonic

from behavior_adapter import schemas

from .expressions import EXPRESSIONS
from .skills import SKILLS

POSTURES = {"sit": "sit", "stand": "walk", "neutral": "walk"}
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


class Motion:
    def __init__(self, robot, name, arguments, clock=monotonic, voice=None):
        self.robot = robot
        self.name = name
        self.clock = clock
        self.status = "running"
        self.start = clock()
        self.elapsed = 0
        self.next_send = 0
        self.skill_sent = None
        self.skill_seen = False
        self.skill = None
        _, state = robot.latest()
        check_state(state)
        if name == "walk":
            options = schemas.validate_payload(WALK, arguments, defaults=True)
            self.duration = options["duration_s"]
            self.velocity = DIRECTIONS[options["direction"]]
        else:
            schemas.validate_arguments(schemas.EMPTY, arguments)
        if name in POSTURES:
            self.target = POSTURES[name]
            if state["policy"] == "rise":
                raise RuntimeError("Wait for Microduck to finish standing")
            self.changed = state["policy"] != self.target
            self.center()
            if self.changed:
                robot.command("do", skill="sit_toggle")
        elif state["policy"] != "walk":
            raise RuntimeError("Run Stand before walking, performing a skill or expressing an emotion")
        elif name in SKILLS:
            self.skill, self.duration = SKILLS[name]
            self.center()
        elif name in EXPRESSIONS:
            clip, duration = EXPRESSIONS[name]
            self.center()
            robot.command("do", skill=clip)
            self.start = clock()
            self.duration = duration + 0.1
            if voice:
                voice.started(name)

    def center(self):
        self.robot.command("stop")
        self.robot.command("head")

    def settled(self, state):
        # The daemon labels the whole two-second descent "sit", including its ramp.
        return state["policy"] == self.target and (
            not self.changed or self.target != "sit" or self.elapsed >= 2.15
        )

    def advance(self):
        self.elapsed = self.clock() - self.start
        _, state = self.robot.latest()
        check_state(state, self.skill if self.skill_sent is not None else None)
        if self.skill:
            self.advance_skill(state)
            return
        if self.name in EXPRESSIONS:
            expected = "sit" if self.name == "devastated" else "walk"
            if self.elapsed >= self.duration:
                if state["policy"] != expected:
                    raise RuntimeError(f"{self.name} did not end in {expected}")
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
                self.robot.command("head")
                return
            if any(abs(v) > 0.01 for v in state["move"]["applied"]):
                raise RuntimeError("Microduck is still moving")
            self.robot.command("do", skill=self.skill)
            self.skill_sent = self.elapsed
            return

        since_start = self.elapsed - self.skill_sent
        if state["policy"] in (self.skill, self.skill + ":unwind"):
            self.skill_seen = True
        elif state["policy"] != "walk":
            raise RuntimeError(f"{self.skill} interrupted")
        elif self.skill_seen:
            if since_start >= self.duration + 0.12:
                self.status = "completed"
            return
        elif since_start > 0.5:
            raise RuntimeError(f"{self.skill} did not start")
        if since_start > self.duration + 0.65:
            raise RuntimeError(f"{self.skill} did not finish")

    def release(self):
        if self.name == "walk" or self.skill:
            self.robot.command("stop")

    @property
    def committed(self):
        # A native timeline, seat transition or dispatched policy cannot be preempted.
        return self.status == "running" and (
            self.name in EXPRESSIONS or self.name in POSTURES and self.changed or self.skill_sent is not None
        )

    def cancel(self):
        if self.status != "running":
            return
        if self.committed:
            raise RuntimeError("Motion committed. Poll until the duck settles before releasing outputs.")
        self.release()
        self.status = "cancelled"

    def poll(self):
        if self.status == "running":
            try:
                self.advance()
            except Exception:
                self.status = "failed"
                # Preserve the original error when the old command socket is gone too.
                with suppress(OSError, RuntimeError, ValueError):
                    self.release()
                raise
        state = {"status": self.status, "result": {"action": self.name, "duration_s": self.elapsed}}
        if self.committed:
            state["committed"] = True
        return state
