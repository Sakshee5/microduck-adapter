"""Motion ownership, protocol and simulator viewer checks without live devices."""

import json
import unittest
from contextlib import nullcontext
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from unittest.mock import Mock, call, patch

from microduck_adapter import hop
from microduck_adapter.ipc import Robot, send
from microduck_adapter.motion import Motion
from microduck_adapter.provider import DuckProvider
from microduck_adapter.viewer import camera_for


class PlaybackTests(unittest.TestCase):
    def setUp(self):
        self.now = 0
        self.state = {"move": {"applied": [0.0] * 3}, "policy": "walk",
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

    def test_excited_waits_for_stand_then_tracks_one_hop_skill(self):
        motion = self.start("excited")
        trigger = call("do", skill=hop.SKILL)
        self.now = 0.9
        motion.poll()
        self.assertNotIn(trigger, self.robot.command.mock_calls)
        self.now = 1
        motion.poll()
        self.assertEqual(motion.poll()["status"], "running")
        self.state["policy"] = hop.SKILL
        self.assertEqual(motion.poll()["status"], "running")
        self.now += hop.DURATION
        self.state["policy"] = "walk"
        self.assertEqual(motion.poll()["status"], "completed")
        self.assertEqual(self.robot.command.mock_calls.count(trigger), 1)

    def test_no_hop_while_seated_or_moving(self):
        self.state["policy"] = "sit"
        with self.assertRaisesRegex(RuntimeError, "Stand"):
            self.start("excited")
        self.state["policy"] = "walk"
        motion = self.start("excited")
        self.state["move"]["applied"][0] = 0.1
        self.now = 1
        with self.assertRaisesRegex(RuntimeError, "still moving"):
            motion.poll()
        self.assertNotIn(call("do", skill=hop.SKILL), self.robot.command.mock_calls)

    def test_missing_or_stalled_hop_fails(self):
        for policy, error in (("walk", "did not start"), (hop.SKILL, "did not finish")):
            motion = self.start("excited")
            self.now += 1
            motion.poll()
            self.state["policy"] = policy
            self.now += 3
            with self.assertRaisesRegex(RuntimeError, error):
                motion.poll()
            self.assertEqual(motion.status, "failed")

    def test_hop_cancel_before_and_after_trigger(self):
        self.start("excited").cancel()
        self.assertNotIn(call("do", skill=hop.SKILL), self.robot.command.mock_calls)
        motion = self.start("excited")
        self.now = 1
        motion.poll()
        self.robot.latest.side_effect = [(0, {**self.state, "policy": hop.SKILL}), (1, self.state)]
        motion.cancel()
        self.assertEqual(motion.status, "cancelled")
        self.assertEqual(self.robot.command.mock_calls.count(call("do", skill=hop.SKILL)), 1)

    def test_exclusive_motion_and_disconnect(self):
        with self.provider.open() as session:
            walk = session.start("walk", {})
            walk.poll()
            with self.assertRaisesRegex(RuntimeError, "busy"):
                session.start("excited", {})
            with self.assertRaisesRegex(RuntimeError, "already open"):
                with self.provider.open():
                    self.fail()
        self.robot.command.assert_called_with("stop")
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


class HopSetupTests(unittest.TestCase):
    @patch.object(hop, "SHA256", sha256(b"model").hexdigest())
    @patch.object(hop, "urlopen")
    def test_only_cache_verified_model_and_recheck_on_reuse(self, download):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "model.onnx"
            download.side_effect = [BytesIO(b"bad"), BytesIO(b"model")]
            with self.assertRaisesRegex(RuntimeError, "checksum"):
                hop.ensure_model(path)
            self.assertFalse(path.exists())
            hop.ensure_model(path)
            hop.ensure_model(path)
            self.assertEqual(download.call_count, 2)
            path.write_bytes(b"bad")
            with self.assertRaisesRegex(RuntimeError, "checksum"):
                hop.ensure_model(path)

    @patch.object(hop, "sleep")
    def test_reload_needs_continuously_upright_feedback(self, _sleep):
        robot = Mock()
        safety = dict(fallen=False, picked_up=False, limp=False, gravity=[0, 0, -1])
        standing = dict(policy="walk", safety=safety)
        fallen = dict(policy="walk", safety={**safety, "fallen": True})
        robot.latest.side_effect = [(0, standing), (0.4, fallen), (0.6, standing), (1.2, standing)]
        hop.wait_for_balance(robot, monotonic() + 1)
        self.assertEqual(robot.latest.call_count, 4)
        with self.assertRaisesRegex(RuntimeError, "balance"):
            hop.wait_for_balance(robot, monotonic() - 1)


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
