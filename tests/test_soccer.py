"""Native camera and latched soccer mode, without GStreamer or daemon processes."""

from contextlib import nullcontext
from io import BytesIO
from threading import Event
from time import monotonic, sleep
from unittest import TestCase
from unittest.mock import Mock, patch

from microduck_adapter.camera import Camera, frame
from microduck_adapter.motion import OutputGuard
from microduck_adapter.soccer import Soccer


class CameraTests(TestCase):
    def test_uyvy_pairs_rotate_clockwise(self):
        stream = BytesIO(bytes([128, 10, 128, 20, 128, 30, 128, 40]))
        header = dict(format="UYVY", width=2, height=2, bytes=8, rotate=90, captured_at_unix_us=0)
        with patch("microduck_adapter.camera.channel", return_value=nullcontext(stream)), \
                patch("microduck_adapter.camera.request", return_value=header):
            _, image = frame()
        self.assertTrue(image.flags.c_contiguous)
        self.assertEqual(image[:, :, 1].tolist(), [[30, 10], [40, 20]])

    def test_stale_and_broken_detector_are_not_new_sightings(self):
        camera = Camera()
        camera.sample = monotonic() - 5, {"seen": True}
        with self.assertRaisesRegex(RuntimeError, "Stale"):
            camera.latest("camera.ball")
        camera.error = EOFError()
        with self.assertRaisesRegex(RuntimeError, "disconnected"):
            camera.latest("camera.ball")


class SoccerTests(TestCase):
    def setUp(self):
        self.state = {"policy": "walk", "odom": {"position": [0, 0, .12]},
                      "safety": {"limp": False, "fallen": False, "picked_up": False}}
        self.robot = Mock()
        self.robot.latest.side_effect = lambda: (monotonic(), self.state)
        self.guard = OutputGuard()
        off = patch("microduck_adapter.soccer.switch_off")
        self.off = off.start()
        self.addCleanup(off.stop)

    def start(self):
        def enable(*args, **kwargs):
            self.state["soccer"] = {"autonomous": True, "target_m": [.8, 0], "ball": {"seen": True}}
        self.robot.command.side_effect = enable
        game = Soccer(self.robot, {}, self.guard)
        self.addCleanup(game.cancel)
        return game

    def test_game_continues_through_kicks_and_search_until_cancelled(self):
        game = self.start()
        for policy in ("kick_right", "kick_left"):
            self.state["policy"] = policy
            deadline = monotonic() + .5
            while not game.committed and monotonic() < deadline:
                sleep(.01)
            self.assertTrue(game.poll()["committed"])
            self.state["soccer"].update(ball={"seen": False}, target_m=None)
            self.state["policy"] = "walk"
            while game.committed and monotonic() < deadline:
                sleep(.01)
            self.assertFalse(game.committed)
            self.assertEqual(game.poll()["status"], "running")
            self.off.assert_not_called()
        self.robot.command.assert_called_once_with("soccer", active=True, autonomous=True)
        game.cancel()
        self.off.assert_called_once()

    def test_cancel_and_client_disconnect_disable_mode(self):
        game = self.start()
        game.cancel()
        self.off.assert_called_once()
        self.assertEqual(game.poll()["status"], "cancelled")

    def test_watchdog_disables_unpolled_game(self):
        game = self.start()
        game.last_poll -= 2
        self.assertTrue(game.stopped.wait(1))
        self.assertIn("polling", game.error)
        self.off.assert_called_once()

    def test_lost_camera_while_tracking_stops_motion(self):
        tracked = Event()

        def observe():
            sample = {**self.state, "soccer": dict(self.state.get("soccer", {}))}
            if sample["soccer"]:
                tracked.set()
            return monotonic(), sample

        self.robot.latest.side_effect = observe
        game = self.start()
        self.assertTrue(tracked.wait(1))
        self.state["soccer"].pop("ball")
        self.assertTrue(game.stopped.wait(1))
        self.assertIn("camera", game.error)
        self.off.assert_called_once()

    def test_unconfirmed_enable_uses_independent_stop(self):
        self.robot.command.side_effect = ConnectionError("lost response")
        game = Soccer(self.robot, {}, self.guard)
        self.assertTrue(game.stopped.wait(1))
        self.off.assert_called_once()
        self.assertEqual(game.poll()["status"], "failed")

    def test_excess_travel_aborts_game(self):
        game = self.start()
        self.state["odom"]["position"][0] = 1.5
        self.assertTrue(game.stopped.wait(1))
        self.assertIn("distance", game.error)
        self.off.assert_called_once()

    def test_unconfirmed_stop_blocks_later_motion(self):
        self.off.side_effect = ConnectionError("no socket")
        with self.assertLogs(level="WARNING"):
            game = Soccer(self.robot, {}, self.guard)
            with self.assertRaisesRegex(RuntimeError, "stop unconfirmed"):
                game.cancel()
        with self.assertRaisesRegex(RuntimeError, "output busy"):
            self.guard.confirm_release(self.robot)
