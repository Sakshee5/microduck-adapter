from unittest import TestCase

import numpy as np
from websockets.exceptions import ConnectionClosed, InvalidStatus
from websockets.sync.client import connect

from microduck_adapter.audio import BrowserAudio, FRAMES


class BrowserAudioTests(TestCase):
    def setUp(self):
        self.audio = BrowserAudio(port=0)
        self.enterContext(self.audio.open())
        self.packet = np.linspace(-1, 1, FRAMES, dtype=np.float32).tobytes()

    def test_restrict_origin_and_single_tab(self):
        self.enterContext(self.assertLogs("websockets.server", level="ERROR"))
        port = self.enterContext(self.audio.serve())
        url = f"ws://127.0.0.1:{port}"
        origin = "http://127.0.0.1:8765"
        with self.assertRaises(InvalidStatus):
            connect(url, origin="https://example.org", proxy=None)
        with connect(url, origin=origin, proxy=None) as first:
            first.send(self.packet)
            self.assertEqual(first.recv(timeout=2), "connecting")
            with connect(url, origin=origin, proxy=None) as second:
                with self.assertRaises(ConnectionClosed) as exc:
                    second.recv(timeout=2)
                self.assertEqual(exc.exception.rcvd.code, 1013)
            speaker = self.audio.start("stream_audio", {})
            speaker.append(np.frombuffer(self.packet, dtype="<f4"))
            first.send(self.packet)
            self.assertEqual(first.recv(timeout=2), "ready")
            self.assertEqual(first.recv(timeout=2), self.packet)
            speaker.cancel()

    def test_disconnect_and_overrun_cannot_replay_previous_conversation(self):
        self.assertEqual(self.audio.read_since("audio.input", None), (0, ()))
        with self.assertRaises(RuntimeError):
            self.audio.latest("audio.input")
        self.audio.client = object()
        self.audio.exchange(self.audio.client, self.packet)
        cursor, blocks = self.audio.read_since("audio.input", None)
        self.assertGreater(cursor, 0)
        self.assertFalse(blocks)
        self.audio.exchange(self.audio.client, self.packet)
        current, blocks = self.audio.read_since("audio.input", cursor)
        self.assertEqual([b.tobytes() for b in blocks], [self.packet])
        self.assertEqual(self.audio.read_since("audio.input", current), (current, ()))
        for _ in range(101):
            self.audio.exchange(self.audio.client, self.packet)
        self.assertEqual(self.audio.read_since("audio.input", current), (0, ()))
        self.audio.disconnect()
        self.assertEqual(self.audio.read_since("audio.input", None), (0, ()))
        self.assertFalse(self.audio.blocks)

    def test_invalid_audio_and_abandoned_playback(self):
        self.audio.client = object()
        for packet in ("text", b"too short", np.full(FRAMES, np.nan, dtype="<f4").tobytes()):
            with self.assertRaises(ValueError):
                self.audio.exchange(self.audio.client, packet)
        speaker = self.audio.start("stream_audio", {})
        with self.assertRaises(RuntimeError):
            self.audio.start("stream_audio", {})
        speaker.append(np.ones(10, dtype=np.float32))
        speaker.cancel()
        self.assertEqual(self.audio.exchange(self.audio.client, self.packet), ("flush", b""))
        with self.assertRaises(RuntimeError):
            speaker.append(np.zeros(10, dtype=np.float32))
