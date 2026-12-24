"""Short local excursions using odometry and the simulated head range sensor."""

import json
import random
from math import atan2, cos, hypot, sin
from threading import Event, Thread
from time import monotonic

from .ipc import SIM_SOCKET, channel, send
from .motion import Motion

TOF_SOCKET = SIM_SOCKET.with_name("duck-a-tof.sock")


def clearance(frame):
    """Return forward clearance and the direction with more space (+1 left)."""
    if (frame["rows"], frame["cols"]) != (8, 8) or not (
        len(frame["status"]) == len(frame["distance_mm"]) == 64
    ):
        raise ValueError("Unexpected Microduck ToF frame")
    # Column zero is left. Unknown returns cannot establish a clear path.
    ranges = [d if s in (5, 9) else 4000 if s == 255 else 0
              for s, d in zip(frame["status"], frame["distance_mm"])]
    left = right = 0
    blocked = False
    for row in range(2, 7):
        line = ranges[row * 8:row * 8 + 8]
        left += sum(min(d, 1200) for d in line[:4])
        right += sum(min(d, 1200) for d in line[4:])
        if min(line[1:7]) < 380:
            blocked = True
    # Require evidence of nearby floor before advancing. The lowest beams
    # should meet the ground, including when the centre rows see open space.
    floor = sum(1 for d in ranges[57:63] if 300 <= d <= 1000)
    return not blocked and floor >= 4, 1 if left >= right else -1


class Wander(Motion):
    def __init__(self, robot, arguments, guard):
        super().__init__(robot, "wander", arguments, guard=guard)
        self.closed = Event()
        self.frame = self.failure = None
        self.heading = None
        self.origin = None
        self.deadline = 0
        self.last_frame = None
        self.clear_count = 0
        Thread(target=self.receive, daemon=True).start()

    def receive(self):
        try:
            with channel(TOF_SOCKET) as stream:
                send(stream, "tof.stream", {})
                while not self.closed.is_set():
                    event = json.loads(stream.readline())
                    if event["method"] == "tof.frame":
                        self.frame = event["params"]
        except Exception as exc:
            self.failure = exc

    def release(self):
        self.closed.set()
        self.guard.stop(self.robot)

    def advance(self):
        self.elapsed = self.clock() - self.start
        state = self.checked_posture()
        if self.failure is not None:
            raise RuntimeError(f"Wander lost depth: {self.failure}")
        frame = self.frame
        if frame is None and self.elapsed < 1:
            return
        if frame is None or not 0 <= monotonic() - frame["t_ns"] / 1e9 < 0.35:
            raise RuntimeError("Wander needs fresh depth")
        if self.elapsed < self.next_send:
            return
        self.next_send = self.elapsed + 0.04
        self.robot.command("head")
        vx, yaw = self.steer(state["odom"], frame)
        self.robot.command("move", vx=vx, vyaw=yaw)

    def steer(self, odom, frame):
        x, y = odom["position"][:2]
        yaw = odom["yaw"]
        clear, side = clearance(frame)
        if self.last_frame != frame["seq"]:
            self.last_frame = frame["seq"]
            self.clear_count = self.clear_count + 1 if clear else 0
        if self.heading is None:
            if not clear:
                self.turn(yaw + side * random.uniform(0.8, 1.6))
            elif self.clear_count < 3:
                return 0, 0
            else:
                if self.origin is None:
                    self.origin = x, y
                    self.distance = random.uniform(0.35, 0.75)
                    self.deadline = self.elapsed + 5
                if (self.elapsed < self.deadline
                        and hypot(x - self.origin[0], y - self.origin[1]) < self.distance):
                    return 0.18, 0
                self.turn(yaw + random.choice((-1, 1)) * random.uniform(0.6, 1.8))
        error = atan2(sin(self.heading - yaw), cos(self.heading - yaw))
        if abs(error) < 0.15 or self.elapsed >= self.deadline:
            self.heading = None
            self.clear_count = 0
            return 0, 0
        return 0, 0.75 if error > 0 else -0.75

    def turn(self, heading):
        self.heading = heading
        self.origin = None
        self.deadline = self.elapsed + 4
