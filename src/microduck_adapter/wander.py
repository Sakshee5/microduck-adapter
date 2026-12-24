"""Short local excursions using odometry and the simulated head range sensor."""

import random
from math import atan2, cos, hypot, sin

from .motion import Motion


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
    def __init__(self, robot, arguments, guard, depth):
        super().__init__(robot, "wander", arguments, guard=guard)
        self.depth = depth
        self.scan_side = None
        self.progress_at = 0
        self.progress_from = None
        self.heading = None
        self.origin = None
        self.deadline = 0
        self.last_frame = None
        self.clear_count = 0

    def release(self):
        self.guard.stop(self.robot)

    def advance(self):
        self.elapsed = self.clock() - self.start
        state = self.checked_posture()
        sample = self.depth.latest()
        if sample is None:
            if self.elapsed >= 1:
                raise RuntimeError("Wander needs fresh depth")
            return
        _, frame = sample
        if self.elapsed < self.next_send:
            return
        self.next_send = self.elapsed + 0.04
        self.robot.command("head")
        vx, yaw = self.steer(state["odom"], frame)
        self.robot.command("move", vx=vx, vyaw=yaw)

    def steer(self, odom, frame):
        x, y = odom["position"][:2]
        yaw = odom["yaw"]
        # Count progress along a walking leg, never incidental drift in a turn.
        if self.origin is not None and hypot(x - self.progress_from[0], y - self.progress_from[1]) >= .08:
            self.progress_from = x, y
            self.progress_at = self.elapsed
            self.scan_side = None
        if self.elapsed - self.progress_at >= 20:
            raise RuntimeError("Wander blocked: no forward progress for 20 seconds")
        clear, side = clearance(frame)
        if self.last_frame != frame["seq"]:
            self.last_frame = frame["seq"]
            self.clear_count = self.clear_count + 1 if clear else 0
        if self.heading is None:
            if not clear:
                # Keep sweeping the same way through a dead end. Re-evaluating
                # the clearer side on each turn can oscillate between two walls.
                self.scan_side = self.scan_side or side
                self.turn(yaw + self.scan_side * 1.2)
            elif self.clear_count < 3:
                return 0, 0
            else:
                if self.origin is None:
                    self.origin = self.progress_from = x, y
                    self.distance = random.uniform(0.35, 0.75)
                    self.deadline = self.elapsed + 5
                if (self.elapsed < self.deadline
                        and hypot(x - self.origin[0], y - self.origin[1]) < self.distance):
                    return 0.18, 0
                if self.elapsed >= self.deadline:
                    self.scan_side = self.scan_side or side
                    self.turn(yaw + self.scan_side * 1.2)
                else:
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
