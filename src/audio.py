"""One Studio tab supplies ordered mic blocks and plays streamed replies."""

from collections import deque
from contextlib import contextmanager
from threading import Lock, Thread
from time import monotonic

import numpy as np
from behavior_adapter import schemas
from websockets.exceptions import ConnectionClosed
from websockets.sync.server import serve

RATE = 24000
FRAMES = 480  # One 20 ms microphone packet.


class Speaker:
    def __init__(self, session):
        self.session = session
        self.status = "running"

    def poll(self):
        return {"status": self.status}

    def append(self, samples):
        with self.session.lock:
            if self.status != "running":
                raise RuntimeError("Speaker closed")
            if len(self.session.output) + samples.nbytes > RATE * 4 * 4:
                raise BufferError("Browser playback backlog")
            if self.session.client is not None:
                self.session.output.extend(samples.tobytes())

    def flush(self):
        with self.session.lock:
            if self.status == "running":
                self.session.output.clear()
                self.session.flush = True

    def cancel(self):
        with self.session.lock:
            if self.status == "running":
                self.status = "cancelled"
                self.session.output.clear()
                self.session.flush = True


class BrowserAudio:
    def __init__(self, port=8767):
        self.port = port
        self.lock = Lock()
        self.opened = False
        self.client = None
        self.sequence = 0
        self.blocks = deque(maxlen=100)
        self.output = bytearray()
        self.speaker = None
        self.flush = False

    def describe(self):
        return {
            "version": 1, "robot_id": "microduck", "provider": "laptop",
            "resources": ["audio.input", "audio.output"],
            "streams": {"audio.input": {
                "output": schemas.MONO_F32, "claims": {"audio.input": "read"},
                "sample_rate": RATE, "ordered": True, "on_demand": True, "browser_port": self.port,
            }},
            "operations": {"stream_audio": {
                "input": schemas.EMPTY, "output": schemas.AUDIO_STREAM,
                "claims": {"audio.output": "write"}, "sample_rate": RATE,
            }},
        }

    @contextmanager
    def open(self):
        with self.lock:
            if self.opened:
                raise RuntimeError("Audio already open")
            self.opened = True
        try:
            yield self
        finally:
            with self.lock:
                self.opened = False
                if self.speaker:
                    self.speaker.status = "cancelled"
                self.disconnect()

    def disconnect(self):
        self.client = None
        self.blocks.clear()
        self.output.clear()
        self.flush = False

    def latest(self, stream):
        with self.lock:
            if stream != "audio.input" or not self.blocks:
                raise RuntimeError("Microphone unavailable")
            return self.stamp, self.blocks[-1]

    def read_since(self, stream, cursor):
        with self.lock:
            if stream != "audio.input":
                raise ValueError("Unknown stream")
            if self.client is None:
                return 0, ()
            if cursor is None:
                return self.sequence, ()
            count = self.sequence - cursor
            if not 0 <= count <= len(self.blocks):
                # A reconnect or overrun must never join two conversations.
                return 0, ()
            return self.sequence, tuple(self.blocks)[len(self.blocks) - count:]

    def start(self, name, arguments):
        with self.lock:
            if name != "stream_audio" or not self.opened:
                raise ValueError("Unknown or inactive operation")
            if self.speaker and self.speaker.status == "running":
                raise RuntimeError("Speaker busy")
            self.speaker = Speaker(self)
            return self.speaker

    def exchange(self, client, packet):
        if not isinstance(packet, bytes) or len(packet) != FRAMES * 4:
            raise ValueError("Expected 20 ms of mono float32 audio")
        samples = np.frombuffer(packet, dtype="<f4")
        schemas.validate_samples(samples)
        with self.lock:
            if self.client is not client:
                return "closed", b""
            self.sequence += 1
            self.blocks.append(samples)
            self.stamp = monotonic()
            state = "ready" if self.speaker and self.speaker.status == "running" else "connecting"
            payload = bytes(self.output)
            self.output.clear()
            flush, self.flush = self.flush, False
            return ("flush" if flush else state), payload

    def handle(self, client):
        with self.lock:
            available = self.opened and self.client is None and (
                not self.speaker or self.speaker.status != "running")
            if available:
                self.client = client
                self.sequence += 1
                self.flush = False
        if not available:
            return client.close(1013, "Audio busy or offline")
        try:
            state = None
            while True:
                packet = client.recv(timeout=3)
                status, payload = self.exchange(client, packet)
                if status == "closed":
                    break
                if status != state or status == "flush":
                    client.send(status)
                    state = status
                if payload:
                    client.send(payload)
        except (ConnectionClosed, TimeoutError, ValueError):
            pass
        finally:
            with self.lock:
                if self.client is client:
                    self.disconnect()

    @contextmanager
    def serve(self):
        origins = ["http://127.0.0.1:8765", "http://localhost:8765"]
        with serve(self.handle, "127.0.0.1", self.port, origins=origins,
                   compression=None, max_size=FRAMES * 4, close_timeout=1) as server:
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                yield server.socket.getsockname()[1]
            finally:
                server.shutdown()
                thread.join()
