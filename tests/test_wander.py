"""Local exploration and the simulator policy configuration."""

from pathlib import Path
from time import monotonic
import tomllib
from unittest import TestCase
from unittest.mock import Mock, patch

from microduck_adapter.depth import Depth
from microduck_adapter.motion import OutputGuard
from microduck_adapter.sim import MODELS, policy_config
from microduck_adapter.wander import Wander, clearance


def depth():
    return dict(rows=8, cols=8, seq=0, t_ns=monotonic() * 1e9,
                status=[5] * 64, distance_mm=[1200] * 56 + [400] * 8)


class WanderTests(TestCase):
    def setUp(self):
        self.robot = Mock()
        self.odom = {"position": [0, 0, .12], "yaw": 0}
        self.robot.latest.return_value = monotonic(), {
            "policy": "walk", "odom": self.odom,
            "safety": {"fallen": False, "limp": False, "picked_up": False},
        }
        self.depth = Depth()
        self.depth.worker = Mock()
        self.wander = Wander(self.robot, {}, OutputGuard(), self.depth)
        self.addCleanup(self.wander.cancel)

    def test_wait_for_distinct_clear_frames_then_turn_after_short_leg(self):
        frame = depth()
        for seq in (1, 1, 1, 2):
            frame["seq"] = seq
            self.assertEqual(self.wander.steer(self.odom, frame), (0, 0))
        frame["seq"] += 1
        self.assertEqual(self.wander.steer(self.odom, frame), (.18, 0))
        self.odom["position"][0] = .8
        vx, yaw = self.wander.steer(self.odom, frame)
        self.assertEqual(vx, 0)
        self.assertGreater(abs(yaw), 0)

    def test_turn_away_from_obstacle_and_require_floor(self):
        frame = depth()
        frame["distance_mm"][18] = 270
        self.assertEqual(self.wander.steer(self.odom, frame), (0, -.75))
        frame = depth()
        frame["status"][-8:] = [255] * 8
        self.assertFalse(clearance(frame)[0])
        frame = depth()
        frame["status"][20] = 1
        self.assertFalse(clearance(frame)[0])

    def test_stale_depth_stops_motion(self):
        self.depth.frame = depth()
        self.depth.frame["t_ns"] -= 1e9
        with self.assertRaisesRegex(RuntimeError, "Stale depth"):
            self.wander.poll()
        self.robot.command.assert_called_with("stop")
        self.assertFalse(self.depth.closed.is_set())

    def test_blockage_sweeps_consistently_then_stops(self):
        frame = depth()
        frame["distance_mm"][18] = 220
        self.assertEqual(self.wander.steer(self.odom, frame), (0, -.75))
        self.odom["yaw"] = -1.2
        self.assertEqual(self.wander.steer(self.odom, frame), (0, 0))
        frame["distance_mm"][18] = 1200
        frame["distance_mm"][21] = 220
        self.assertEqual(self.wander.steer(self.odom, frame), (0, -.75))
        self.wander.start -= 21
        self.depth.frame = frame
        with self.assertRaisesRegex(RuntimeError, "no forward progress"):
            self.wander.poll()
        self.robot.command.assert_called_with("stop")

    def test_progress_refreshes_budget_and_allows_a_new_scan(self):
        frame = depth()
        for i in range(3):
            frame["seq"] = i
            self.wander.steer(self.odom, frame)
        self.wander.elapsed = 3
        self.odom["position"][0] = .12
        self.wander.steer(self.odom, frame)
        self.assertEqual(self.wander.progress_at, 3)
        self.wander.elapsed = 21
        self.wander.steer(self.odom, frame)
        self.assertEqual(self.wander.progress_at, 3)

    def test_cancel_stops_motion_but_preserves_shared_depth(self):
        self.wander.cancel()
        self.assertFalse(self.depth.closed.is_set())
        self.robot.command.assert_called_with("stop")


class SimulatorTests(TestCase):
    @patch("microduck_adapter.sim.ensure_model")
    def test_preload_all_verified_policies(self, ensure):
        entries = tomllib.loads(policy_config(Path("/cache")))["policy"]["skill"]
        self.assertEqual(ensure.call_count, len(MODELS))
        self.assertEqual([item["name"] for item in entries], [m.name for m in MODELS.values()])
        for item, model in zip(entries, MODELS.values()):
            self.assertEqual(item["params"]["action_scale"], model.scale)
            self.assertEqual(item["command"], list(model.command))
