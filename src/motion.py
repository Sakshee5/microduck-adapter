"""Bounded motion commands. robotd owns balance and executes the pretrained policies."""

from time import monotonic, sleep

from behavior_adapter import schemas

from .hop import DURATION, SKILL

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
    if name == "walk":
        return {"duck.legs": "write"}
    return {"duck.head": "write", "duck.legs": "write"}


def check_state(state, hopping=False):
    safety = state["safety"]
    for flag in ("fallen", "limp", "picked_up"):
        if safety[flag]:
            raise RuntimeError(f"Microduck is {flag}")
    if hopping and state["policy"] == SKILL:
        return
    if state["policy"] not in ("walk", "sit", "rise"):
        raise RuntimeError(f"Unexpected policy: {state['policy']}")


class Motion:
    def __init__(self, robot, name, arguments, clock=monotonic):
        self.robot = robot
        self.name = name
        self.clock = clock
        self.status = "running"
        self.start = clock()
        self.elapsed = 0
        self.next_send = 0
        self.hop_sent = None
        self.hop_seen = False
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
            raise RuntimeError("Run Stand before walking or hopping")
        elif name == "excited":
            self.center()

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
        check_state(state, hopping=self.hop_sent is not None)
        if self.name == "excited":
            self.advance_hop(state)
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

    def advance_hop(self, state):
        if self.hop_sent is None:
            if state["policy"] != "walk":
                raise RuntimeError("Happy Hop requires standing")
            # The training entry is one second of zero commands after walking.
            if self.elapsed < 1:
                self.robot.command("move", vx=0, vyaw=0)
                self.robot.command("head")
                return
            if any(abs(v) > 0.01 for v in state["move"]["applied"]):
                raise RuntimeError("Microduck is still moving")
            self.robot.command("do", skill=SKILL)
            self.hop_sent = self.elapsed
            return

        since_start = self.elapsed - self.hop_sent
        if state["policy"] == SKILL:
            self.hop_seen = True
        elif state["policy"] != "walk":
            raise RuntimeError("Happy Hop interrupted")
        elif self.hop_seen:
            self.status = "completed"
            return
        elif since_start > 0.5:
            raise RuntimeError("Happy Hop did not start")
        if since_start > DURATION + 0.5:
            raise RuntimeError("Happy Hop did not finish")

    def release(self):
        if self.name in ("walk", "excited"):
            self.robot.command("stop")

    def cancel(self):
        if self.status != "running":
            return
        if self.name in POSTURES or self.hop_sent is not None:
            # robotd owns the legs until a committed transition or hop finishes.
            deadline = monotonic() + 2.5
            while self.status == "running":
                self.advance()
                if self.status == "running":
                    if monotonic() > deadline:
                        raise RuntimeError("Microduck motion did not settle")
                    sleep(0.02)
        else:
            self.release()
        self.status = "cancelled"

    def poll(self):
        if self.status == "running":
            try:
                self.advance()
            except Exception:
                self.status = "failed"
                self.release()
                raise
        return {"status": self.status, "result": {"action": self.name, "duration_s": self.elapsed}}
