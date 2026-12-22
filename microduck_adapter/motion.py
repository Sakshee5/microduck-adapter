"""Bounded motion commands. robotd owns balance and executes the pretrained policies."""

from math import cos, pi, sin
from time import monotonic, sleep

from behavior_adapter import schemas

HEAD = {"nod": 0.9, "curious": 2.2, "excited": 1.8, "shy": 2.4}
LEGS = {"walk", "spin"}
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
    if name in HEAD:
        return {"duck.head": "write"}
    if name in LEGS:
        return {"duck.legs": "write"}
    return {"duck.head": "write", "duck.legs": "write"}


def gesture(name, phase):
    """Smooth offsets in radians around the head position at admission."""
    pulse = (1 - cos(2 * pi * phase)) / 2
    if name == "nod":
        return 0, 0.42 * pulse, 0, 0
    if name == "curious":
        return -0.18 * pulse, 0.10 * pulse, 0.48 * pulse, 0.35 * pulse
    if name == "shy":
        return 0.15 * pulse, 0.23 * pulse, -0.72 * pulse, -0.16 * pulse
    bounce = sin(4 * pi * phase) * sin(pi * phase)
    return 0.22 * bounce, -0.15 * bounce, 0.48 * bounce, 0.18 * bounce


def check_state(state):
    safety = state["safety"]
    for flag in ("fallen", "limp", "picked_up"):
        if safety[flag]:
            raise RuntimeError(f"Microduck is {flag}")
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
        self.duration = HEAD.get(name, 3.0)
        _, state = robot.latest()
        check_state(state)
        self.head = state["head"]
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
            robot.command("stop")
            self.aim((0, 0, 0, 0))
            if self.changed:
                robot.command("do", skill="sit_toggle")
        elif state["policy"] != "walk":
            raise RuntimeError("Run Stand before walking or gesturing")

    def aim(self, angles):
        neck, pitch, yaw, roll = angles
        self.robot.command("head", neck_pitch=neck, head_pitch=pitch, head_yaw=yaw, head_roll=roll)

    def settled(self, state):
        # The daemon labels the whole two-second descent "sit", including its ramp.
        return state["policy"] == self.target and (
            not self.changed or self.target != "sit" or self.elapsed >= 2.15
        )

    def advance(self):
        self.elapsed = self.clock() - self.start
        _, state = self.robot.latest()
        check_state(state)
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
            phase = self.elapsed / self.duration
            if self.name in HEAD:
                delta = gesture(self.name, phase)
                self.aim([a + b for a, b in zip(self.head, delta)])
            elif self.name == "spin":
                self.robot.command("move", vyaw=1.2 * sin(2 * pi * phase))
            else:
                vx, vyaw = self.velocity
                self.robot.command("move", vx=vx, vyaw=vyaw)

    def release(self):
        if self.name in LEGS:
            self.robot.command("stop")
        elif self.name in HEAD:
            self.aim(self.head)

    def cancel(self):
        if self.status != "running":
            return
        if self.name in POSTURES:
            # sit_toggle cannot be reversed mid-transition. Never release the legs early.
            deadline = monotonic() + 2.5
            while self.status == "running":
                self.advance()
                if self.status == "running":
                    if monotonic() > deadline:
                        raise RuntimeError("Microduck posture did not settle")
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
