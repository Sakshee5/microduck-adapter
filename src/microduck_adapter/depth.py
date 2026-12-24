"""One lazy, shared subscription to the head-mounted time-of-flight sensor."""

import json
from threading import Event, Thread
from time import monotonic

from .ipc import SIM_SOCKET, channel, send

TOF_SOCKET = SIM_SOCKET.with_name("duck-a-tof.sock")


class Depth:
    def __init__(self):
        self.closed = Event()
        self.first = Event()
        self.frame = self.failure = self.worker = None

    def receive(self):
        try:
            with channel(TOF_SOCKET) as stream:
                send(stream, "tof.stream", {})
                while not self.closed.is_set():
                    event = json.loads(stream.readline())
                    if event["method"] == "tof.frame":
                        self.frame = event["params"]
                        self.first.set()
        except Exception as exc:
            self.failure = exc
            self.first.set()

    def latest(self, timeout=0):
        if self.closed.is_set():
            raise RuntimeError("Depth stream closed")
        if self.worker is None:
            self.first.clear()
            self.worker = Thread(target=self.receive, name="microduck-depth", daemon=True)
            self.worker.start()
        if timeout:
            self.first.wait(timeout)
        if self.failure is not None:
            error, self.failure = self.failure, None
            self.frame = self.worker = None
            raise RuntimeError(f"Lost depth: {error}") from error
        frame = self.frame
        if frame is None:
            return None
        stamp = frame["t_ns"] / 1e9
        if not 0 <= monotonic() - stamp < 0.35:
            raise RuntimeError("Stale depth frame")
        return stamp, frame

    def close(self):
        self.closed.set()
        if self.worker:
            self.worker.join(1.5)
