"""Motion ownership, protocol and simulator viewer checks without live devices."""

import json
import unittest
from contextlib import nullcontext
from time import monotonic
from unittest.mock import Mock, call

from microduck_adapter.ipc import Robot, send
from microduck_adapter.motion import HEAD, Motion, gesture
from microduck_adapter.provider import DuckProvider
from microduck_adapter.viewer import camera_for


class PlaybackTests(unittest.TestCase):
    def setUp(self):
        self.now = 0
        self.state = {"head": [0.0] * 4, "policy": "walk",
                      "safety": {"fallen": False, "limp": False, "picked_up": False}}
        self.robot = Mock()
        self.robot.latest.return_value = 0, self.state
        self.provider = DuckProvider(connection=lambda: nullcontext(self.robot))

    def start(self, name, **arguments):
        return Motion(self.robot, name, arguments, clock=lambda: self.now)

    def test_walk_refreshes_and_stops(self):
        move = self.start("walk", direction="turn_right", duration_s=1)
        move.poll()
        self.robot.command.assert_called_once_with("move", vx=0, vyaw=-0.85)
        self.now = 0.1
        move.poll()
        self.now = 1
        self.assertEqual(move.poll(), {"status": "completed", "result": {"action": "walk", "duration_s": 1}})
        move.cancel()
        self.assertEqual(self.robot.command.call_count, 3)
        self.robot.command.assert_called_with("stop")

    def test_invalid_inputs_never_send(self):
        for args in ({"duration_s": -1}, {"duration_s": float("nan")}, {"direction": "bad"}):
            with self.assertRaises(ValueError):
                self.start("walk", **args)
        self.state["policy"] = "sit"
        with self.assertRaisesRegex(RuntimeError, "Stand"):
            self.start("walk")
        self.robot.command.assert_not_called()

    def test_same_posture_never_toggles(self):
        for policy, name in (("walk", "stand"), ("sit", "sit")):
            self.state["policy"] = policy
            self.assertEqual(self.start(name).poll()["status"], "completed")
        self.assertNotIn(call("do", skill="sit_toggle"), self.robot.command.mock_calls)

    def test_sit_and_rise_need_feedback(self):
        sit = self.start("sit")
        self.robot.command.assert_called_with("do", skill="sit_toggle")
        self.state["policy"] = "sit"
        self.now = 1
        self.assertEqual(sit.poll()["status"], "running")
        self.now = 2.2
        self.assertEqual(sit.poll()["status"], "completed")
        rise = self.start("stand")
        self.state["policy"] = "rise"
        self.assertEqual(rise.poll()["status"], "running")
        self.state["policy"] = "walk"
        self.assertEqual(rise.poll()["status"], "completed")

    def test_cancel_after_committed_posture_does_not_reverse_it(self):
        sit = self.start("sit")
        self.now = 2.3
        self.state["policy"] = "sit"
        sit.cancel()
        sit.cancel()
        self.assertEqual(sit.poll()["status"], "cancelled")
        self.assertEqual(self.robot.command.mock_calls.count(call("do", skill="sit_toggle")), 1)

    def test_stalled_posture_times_out(self):
        sit = self.start("sit")
        self.now = 5
        with self.assertRaisesRegex(RuntimeError, "did not reach"):
            sit.poll()

    def test_gestures_return_to_their_start(self):
        for name in HEAD:
            for phase in (0, 1):
                for angle in gesture(name, phase):
                    self.assertAlmostEqual(angle, 0)

    def test_concurrent_head_cancel_and_disconnect(self):
        with self.provider.open() as session:
            walk = session.start("walk", {})
            walk.poll()
            nod = session.start("nod", {})
            with self.assertRaisesRegex(RuntimeError, "busy"):
                session.start("sit", {})
            with self.assertRaisesRegex(RuntimeError, "already open"):
                with self.provider.open():
                    self.fail()
            nod.cancel()
            session.start("curious", {})
            nod.cancel()
            self.assertEqual(walk.poll()["status"], "running")
            self.assertNotIn(call("stop"), self.robot.command.mock_calls)
        self.assertIn(call("stop"), self.robot.command.mock_calls)
        self.assertEqual(walk.poll()["status"], "cancelled")
        with self.assertRaises(ValueError):
            session.start("walk", {})

    def test_fall_aborts_motion(self):
        walk = self.start("walk")
        walk.poll()
        self.state["safety"]["fallen"] = True
        with self.assertRaisesRegex(RuntimeError, "fallen"):
            walk.poll()
        self.robot.command.assert_called_with("stop")


class TransportTests(unittest.TestCase):
    def test_telemetry_timeout_and_disconnect(self):
        robot = Robot(Mock())
        robot.sample = monotonic() - 1, {}
        with self.assertRaisesRegex(RuntimeError, "Stale"):
            robot.latest()
        stream = Mock()
        stream.readline.return_value = b""
        robot.receive(stream)
        with self.assertRaisesRegex(RuntimeError, "Lost"):
            robot.latest()

    def test_continuous_intents_are_notifications(self):
        stream = Mock()
        send(stream, "robot.move", {"vx": 0.2}, notify=True)
        self.assertNotIn("id", json.loads(stream.write.call_args.args[0]))
        stream.readline.assert_not_called()

    def test_refusal_and_rpc_error(self):
        for response in ({"error": {"message": "busy"}},
                         {"result": {"accepted": False, "reason": "busy"}}):
            stream = Mock()
            stream.readline.return_value = json.dumps(response)
            with self.assertRaisesRegex(RuntimeError, "busy"):
                send(stream, "robot.do", {"skill": "sit_toggle"})

    def test_view_limits(self):
        camera = camera_for("distance=0&elevation=90")
        self.assertEqual(camera.distance, 0.22)
        self.assertEqual(camera.elevation, 0)
        with self.assertRaises(ValueError):
            camera_for("azimuth=nan")
