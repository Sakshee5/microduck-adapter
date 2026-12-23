"""Motion ownership, protocol and simulator viewer checks without live devices."""

import json
import unittest
from contextlib import nullcontext
from dataclasses import replace
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from unittest.mock import Mock, call, patch

from microduck_adapter import skills
from microduck_adapter.expressions import EXPRESSIONS, sound_path
from microduck_adapter.ipc import Robot, Subscription, send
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
        self.provider = DuckProvider(connection=lambda: nullcontext(lambda: self.robot))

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
        self.assertTrue(sit.poll()["committed"])
        with self.assertRaisesRegex(RuntimeError, "committed"):
            sit.cancel()
        self.now = 2.3
        self.state["policy"] = "sit"
        self.assertEqual(sit.poll()["status"], "completed")
        sit.cancel()
        self.assertEqual(sit.poll()["status"], "completed")
        self.assertEqual(self.robot.command.mock_calls.count(call("do", skill="sit_toggle")), 1)

    def test_stalled_posture_times_out(self):
        sit = self.start("sit")
        self.now = 5
        with self.assertRaisesRegex(RuntimeError, "did not reach"):
            sit.poll()

    def test_happy_hop_waits_for_stand_then_tracks_one_hop_skill(self):
        motion = self.start("happy_hop")
        trigger = call("do", skill="happy-hop")
        self.now = 0.9
        motion.poll()
        self.assertNotIn(trigger, self.robot.command.mock_calls)
        self.now = 1
        motion.poll()
        self.assertEqual(motion.poll()["status"], "running")
        self.state["policy"] = "happy-hop"
        self.assertEqual(motion.poll()["status"], "running")
        self.now += skills.MODELS["happy_hop"].duration + 0.2
        self.state["policy"] = "walk"
        receipt = motion.poll()
        self.assertEqual(receipt["status"], "completed")
        self.assertEqual(receipt["result"]["action"], "happy_hop")
        self.assertEqual(self.robot.command.mock_calls.count(trigger), 1)

    def test_no_hop_while_seated_or_moving(self):
        self.state["policy"] = "sit"
        with self.assertRaisesRegex(RuntimeError, "Stand"):
            self.start("happy_hop")
        self.state["policy"] = "walk"
        motion = self.start("happy_hop")
        self.state["move"]["applied"][0] = 0.1
        self.now = 1
        with self.assertRaisesRegex(RuntimeError, "still moving"):
            motion.poll()
        self.assertNotIn(call("do", skill="happy-hop"), self.robot.command.mock_calls)

    def test_missing_or_stalled_hop_fails(self):
        for policy, error in (("walk", "did not start"), ("happy-hop", "did not finish")):
            motion = self.start("happy_hop")
            self.now += 1
            motion.poll()
            self.state["policy"] = policy
            self.now += 3
            with self.assertRaisesRegex(RuntimeError, error):
                motion.poll()
            self.assertEqual(motion.status, "failed")

    def test_hop_cancel_before_and_after_trigger(self):
        self.start("happy_hop").cancel()
        self.assertNotIn(call("do", skill="happy-hop"), self.robot.command.mock_calls)
        motion = self.start("happy_hop")
        self.now = 1
        self.assertTrue(motion.poll()["committed"])
        with self.assertRaisesRegex(RuntimeError, "committed"):
            motion.cancel()
        self.state["policy"] = "happy-hop"
        self.assertTrue(motion.poll()["committed"])
        self.now += 2.3
        self.state["policy"] = "walk"
        self.assertEqual(motion.poll()["status"], "completed")
        self.assertEqual(self.robot.command.mock_calls.count(call("do", skill="happy-hop")), 1)

    def test_skill_keeps_legs_until_unwind_finishes(self):
        for name, (skill, duration) in skills.SKILLS.items():
            with self.subTest(name=name):
                motion = self.start(name)
                self.now += 1.01
                motion.poll()
                self.robot.command.assert_called_with("do", skill=skill)
                self.state["policy"] = skill
                self.assertTrue(motion.poll()["committed"])
                self.now += duration
                if name in skills.MODELS and skills.MODELS[name].unwind:
                    self.state["policy"] += ":unwind"
                    self.assertEqual(motion.poll()["status"], "running")
                self.state["policy"] = "walk"
                self.now += 0.2
                self.assertEqual(motion.poll()["status"], "completed")

    def test_expression_uses_native_timeline_and_returns_public_name(self):
        for name, clip in (("curious_chirp", "curious"), ("nod", "yes"),
                           ("nod_fast", "yes_fast"), ("shake_head", "no"), ("ponder", "mmh")):
            with self.subTest(name=name):
                motion = self.start(name)
                self.robot.command.assert_called_with("do", skill=clip)
                self.now += 3.1
                receipt = motion.poll()
                self.assertEqual(receipt["status"], "completed")
                self.assertEqual(receipt["result"]["action"], name)

    def test_all_native_expressions_wait_for_last_keyframe(self):
        self.assertEqual(len(EXPRESSIONS), 13)
        for name, (clip, duration) in EXPRESSIONS.items():
            with self.subTest(name=name):
                self.state["policy"] = "walk"
                motion = self.start(name)
                self.robot.command.assert_called_with("do", skill=clip)
                if name == "devastated":
                    self.state["policy"] = "sit"
                self.now += duration
                self.assertTrue(motion.poll()["committed"])
                self.now += 0.2
                self.assertEqual(motion.poll()["status"], "completed")

    def test_devastated_requires_actual_sit(self):
        motion = self.start("devastated")
        self.now = 9
        with self.assertRaisesRegex(RuntimeError, "sit"):
            motion.poll()

    @patch("microduck_adapter.motion.monotonic")
    @patch("microduck_adapter.expressions.monotonic")
    def test_expression_cancel_keeps_voice_busy_across_reconnect(self, clock, motion_clock):
        clock.return_value = motion_clock.return_value = 1
        with self.provider.open() as session:
            motion = session.start("cheer", {})
            self.robot.command.assert_called_with("do", skill="excited")
            self.assertTrue(motion.poll()["committed"])
            with self.assertRaisesRegex(RuntimeError, "committed"):
                motion.cancel()
        with self.provider.open() as session:
            clock.return_value = motion_clock.return_value = 2
            self.assertEqual(self.provider.voice.current(), ("cheer", 1, 1))
            with self.assertRaisesRegex(RuntimeError, "busy"):
                session.start("laugh", {})
            clock.return_value = motion_clock.return_value = 5
            self.assertIsNone(self.provider.voice.current())
            session.start("walk", {})

    def test_expression_does_not_start_from_seat(self):
        self.state["policy"] = "sit"
        with self.assertRaisesRegex(RuntimeError, "Stand"):
            self.start("cheer")
        self.robot.command.assert_not_called()

    def test_exclusive_motion_and_disconnect(self):
        with self.provider.open() as session:
            walk = session.start("walk", {})
            walk.poll()
            with self.assertRaisesRegex(RuntimeError, "busy"):
                session.start("happy_hop", {})
            with self.assertRaisesRegex(RuntimeError, "already open"):
                with self.provider.open():
                    self.fail()
        self.robot.command.assert_called_with("stop")
        self.assertEqual(walk.poll()["status"], "cancelled")
        with self.assertRaises(ValueError):
            session.start("walk", {})

    @patch("microduck_adapter.motion.monotonic", return_value=0)
    def test_reopen_during_sit_waits_for_ramp_and_target(self, clock):
        with self.provider.open() as session:
            sit = session.start("sit", {})
            self.state["policy"] = "sit"
            self.assertTrue(sit.poll()["committed"])
        with self.provider.open() as session:
            with self.assertRaisesRegex(RuntimeError, "busy"):
                session.start("stand", {})
            clock.return_value = 2.2
            self.state["policy"] = "walk"
            with self.assertRaisesRegex(RuntimeError, "busy"):
                session.start("cheer", {})
            self.assertEqual(self.robot.command.mock_calls.count(call("do", skill="sit_toggle")), 1)
            self.state["policy"] = "sit"
            session.start("stand", {})
            self.assertEqual(self.robot.command.mock_calls.count(call("do", skill="sit_toggle")), 2)

    @patch("microduck_adapter.motion.monotonic", return_value=0)
    def test_reopen_during_skill_waits_for_duration_and_return_to_walk(self, clock):
        with self.provider.open() as session:
            hop = session.start("happy_hop", {})
            clock.return_value = 1.1
            self.assertTrue(hop.poll()["committed"])
        old = self.robot
        self.robot = Mock()
        self.robot.latest.return_value = 0, self.state
        with self.provider.open() as session:
            # Feedback can still say walk immediately after dispatch.
            with self.assertRaisesRegex(RuntimeError, "busy"):
                session.start("walk", {})
            clock.return_value = 3.4
            self.state["policy"] = "happy-hop:unwind"
            with self.assertRaisesRegex(RuntimeError, "busy"):
                session.start("walk", {})
            self.state["policy"] = "walk"
            session.start("walk", {}).poll()
            self.robot.command.assert_called_once_with("move", vx=0.20, vyaw=0)
        old.command.assert_called_with("do", skill="happy-hop")

    def test_failed_stop_is_reported_and_must_be_confirmed_before_replacement(self):
        with self.provider.open() as session:
            walk = session.start("walk", {})
            walk.poll()
            self.state["safety"]["fallen"] = True
            self.robot.command.side_effect = RuntimeError("stop refused")
            with self.assertRaisesRegex(RuntimeError, "fallen.*stop refused"):
                walk.poll()
            with self.assertRaisesRegex(RuntimeError, "stop refused"):
                walk.cancel()
            self.state["safety"]["fallen"] = False
            with self.assertRaisesRegex(RuntimeError, "stop refused"):
                session.start("walk", {})
        with self.provider.open() as session:
            self.robot.command.reset_mock(side_effect=True)
            session.start("walk", {}).poll()
            self.assertEqual(self.robot.command.mock_calls, [
                call("stop"), call("move", vx=0.20, vyaw=0),
            ])
            walk.cancel()
            self.assertEqual(self.robot.command.call_count, 2)

    def test_cancel_failure_never_refreshes_walk_or_reports_success(self):
        with self.provider.open() as session:
            walk = session.start("walk", {})
            walk.poll()
            self.robot.command.side_effect = TimeoutError("no reply")
            with self.assertRaisesRegex(TimeoutError, "no reply"):
                walk.cancel()
            with self.assertRaisesRegex(RuntimeError, "stop unconfirmed"):
                walk.cancel()
            receipt = walk.poll()
            self.assertEqual(receipt["status"], "failed")
            self.assertIn("no reply", receipt["error"])
            self.assertEqual(self.robot.command.call_count, 2)

    @patch("microduck_adapter.motion.monotonic", return_value=0)
    def test_lost_dispatch_reply_keeps_guard_but_refusal_releases_it(self, clock):
        with self.provider.open() as session:
            self.robot.command.side_effect = [None, None, TimeoutError("lost reply")]
            with self.assertRaisesRegex(TimeoutError, "lost reply"):
                session.start("sit", {})
            self.state["policy"] = "sit"
            with self.assertRaisesRegex(RuntimeError, "busy"):
                session.start("stand", {})
            clock.return_value = 2.2
            self.robot.command.side_effect = [None, None, RuntimeError("refused")]
            with self.assertRaisesRegex(RuntimeError, "refused"):
                session.start("stand", {})
            self.robot.command.side_effect = None
            session.start("stand", {})

    @patch("microduck_adapter.motion.monotonic", return_value=0)
    def test_failed_poll_keeps_guard_after_subscription_recovers(self, clock):
        with self.provider.open() as session:
            sit = session.start("sit", {})
            self.robot.latest.side_effect = RuntimeError("lost state")
            with self.assertRaisesRegex(RuntimeError, "lost state"):
                sit.poll()
            self.robot.latest.side_effect = None
            self.state["policy"] = "sit"
            with self.assertRaisesRegex(RuntimeError, "busy"):
                session.start("stand", {})
            clock.return_value = 2.2
            session.start("stand", {})

    def test_center_rechecks_policy_before_toggle_or_expression(self):
        def seated(method, **params):
            if method == "head":
                self.state["policy"] = "sit"

        self.robot.command.side_effect = seated
        self.assertEqual(self.start("sit").poll()["status"], "completed")
        self.state["policy"] = "walk"
        with self.assertRaisesRegex(RuntimeError, "Stand"):
            self.start("cheer")
        self.assertFalse(any(c.args[0] == "do" for c in self.robot.command.call_args_list))

    def test_fall_aborts_motion(self):
        walk = self.start("walk")
        walk.poll()
        self.state["safety"]["fallen"] = True
        with self.assertRaisesRegex(RuntimeError, "fallen"):
            walk.poll()
        self.robot.command.assert_called_with("stop")


class SkillSetupTests(unittest.TestCase):
    @patch.object(skills, "urlopen")
    def test_only_cache_verified_model_and_recheck_on_reuse(self, download):
        with TemporaryDirectory() as folder:
            model = replace(skills.MODELS["happy_hop"], sha256=sha256(b"model").hexdigest())
            path = Path(folder) / "model.onnx"
            download.side_effect = [BytesIO(b"bad"), BytesIO(b"model")]
            with self.assertRaisesRegex(RuntimeError, "checksum"):
                skills.ensure_model(model, path)
            self.assertFalse(path.exists())
            skills.ensure_model(model, path)
            skills.ensure_model(model, path)
            self.assertEqual(download.call_count, 2)
            path.write_bytes(b"bad")
            with self.assertRaisesRegex(RuntimeError, "checksum"):
                skills.ensure_model(model, path)

    @patch.object(skills, "sleep")
    @patch.object(skills, "wait_for_balance")
    @patch.object(skills, "connect")
    @patch.object(skills, "send")
    @patch.object(skills, "channel")
    @patch.object(skills, "ensure_model")
    @patch.object(skills, "installed")
    def test_coalesced_registration_only_reloads_once(self, installed, ensure, channel, send,
                                                       connect, balance, sleep):
        names = {model.name for model in skills.MODELS.values()}
        installed.side_effect = [set(), {"flamingo"}, {"flamingo"}, names]
        skills.prepare()
        methods = [c.args[1] for c in send.call_args_list]
        self.assertEqual(methods, ["robot.setSkill"] * len(names) + ["robot.reloadPolicies"])
        balance.assert_called_once()

    @patch.object(skills, "sleep")
    def test_reload_needs_continuously_upright_feedback(self, _sleep):
        robot = Mock()
        safety = dict(fallen=False, picked_up=False, limp=False, gravity=[0, 0, -1])
        standing = dict(policy="walk", safety=safety)
        fallen = dict(policy="walk", safety={**safety, "fallen": True})
        robot.latest.side_effect = [(0, standing), (0.4, fallen), (0.6, standing), (1.2, standing)]
        skills.wait_for_balance(robot, monotonic() + 1)
        self.assertEqual(robot.latest.call_count, 4)
        with self.assertRaisesRegex(RuntimeError, "balance"):
            skills.wait_for_balance(robot, monotonic() - 1)


class TransportTests(unittest.TestCase):
    @patch("microduck_adapter.ipc.monotonic")
    def test_delayed_stop_blocks_commands_on_stale_feedback(self, clock):
        def delayed_reply():
            clock.return_value = 0.6
            return b'{"result":{"accepted":true}}'

        for name in ("sit", "cheer", "happy_hop"):
            with self.subTest(name=name):
                clock.return_value = 0
                stream = Mock()
                stream.readline.side_effect = delayed_reply
                robot = Robot(stream)
                robot.sample = 0, {"policy": "walk",
                                   "safety": {"fallen": False, "limp": False, "picked_up": False}}
                with self.assertRaisesRegex(RuntimeError, "Stale"):
                    Motion(robot, name, {})
                self.assertEqual([json.loads(c.args[0])["method"] for c in stream.write.call_args_list],
                                 ["robot.stop"])

    def test_telemetry_timeout_and_disconnect(self):
        robot = Robot(Mock())
        robot.sample = monotonic() - 1, {}
        with self.assertRaisesRegex(RuntimeError, "Stale"):
            robot.latest()
        robot.failure = TimeoutError("timed out")
        with self.assertRaisesRegex(RuntimeError, "timed out"):
            robot.latest()

    @patch("microduck_adapter.ipc.channel")
    def test_reconnect_after_eof_does_not_resume_walk(self, channel):
        subscription = Subscription()
        info = json.dumps({"result": {"accepted": True, "walk": True, "sitstand": True}})
        state = json.dumps({"method": "robot.state", "params": {
            "policy": "walk", "safety": {"fallen": False, "limp": False, "picked_up": False}
        }})
        old, new = Mock(), Mock()
        first, second = Mock(), Mock()
        channel.side_effect = [nullcontext(s) for s in (first, old, second, new)]
        motions = []

        def disconnect():
            motions.append(Motion(subscription.current(), "walk", {}))
            return b""

        def finish():
            subscription.closed.set()
            return state

        def stream(end):
            yield info
            yield state
            yield end()

        first.readline.side_effect = stream(disconnect)
        second.readline.side_effect = stream(finish)
        subscription.run()
        with self.assertRaisesRegex(RuntimeError, "Lost Microduck"):
            motions[0].poll()
        new.write.assert_not_called()
        self.assertEqual(subscription.current().latest()[1]["policy"], "walk")
        new.readline.return_value = json.dumps({"result": {"accepted": True}})
        Motion(subscription.current(), "cheer", {})
        self.assertEqual(json.loads(new.write.call_args.args[0])["params"], {"skill": "excited"})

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

    def test_sound_lookup_accepts_only_known_expressions(self):
        with self.assertRaises(KeyError):
            sound_path("../private")
        with TemporaryDirectory() as folder:
            root = Path(folder)
            bank = root / "sounds/duck-a"
            bank.mkdir(parents=True)
            (bank / ".seed").write_text("42:6")
            clip = root / "robotd/emotion-voice/42/excited.wav"
            clip.parent.mkdir(parents=True)
            clip.write_bytes(b"audio")
            with patch("microduck_adapter.expressions.SIM_SOCKET", root / "duck-a.sock"):
                self.assertEqual(sound_path("cheer"), clip)
                with patch("microduck_adapter.expressions.__file__",
                           root / "adapter/src/microduck_adapter/expressions.py"):
                    self.assertEqual(sound_path("nod"), root / "microduck/robotd/emotions/yes.wav")

    def test_view_limits(self):
        camera = camera_for("distance=0&elevation=90")
        self.assertEqual(camera.distance, 0.22)
        self.assertEqual(camera.elevation, 0)
        with self.assertRaises(ValueError):
            camera_for("azimuth=nan")
