"""Local simulator JSON-RPC. Only robotd commands the motors."""

import json
import socket
from contextlib import contextmanager
from pathlib import Path
from threading import Event, Thread
from time import monotonic

SIM_SOCKET = Path.home() / ".cache/duck-sim/duck-a.sock"


@contextmanager
def channel(path):
    with socket.socket(socket.AF_UNIX) as sock:
        sock.settimeout(1)
        sock.connect(str(path))
        with sock.makefile("rwb") as stream:
            yield stream


def send(stream, method, params, *, notify=False):
    message = {"jsonrpc": "2.0", "method": method, "params": params}
    if not notify:
        message["id"] = 1
    stream.write(json.dumps(message, allow_nan=False).encode() + b"\n")
    stream.flush()
    if not notify:
        reply = json.loads(stream.readline())
        if "error" in reply:
            raise RuntimeError(reply["error"]["message"])
        result = reply["result"]
        if not result["accepted"]:
            raise RuntimeError(result.get("reason", f"{method} refused"))
        return result


class Robot:
    def __init__(self, commands):
        self.commands = commands
        self.sample = None
        self.failure = None
        self.ready = Event()
        self.closed = Event()

    def receive(self, stream):
        try:
            while not self.closed.is_set():
                frame = json.loads(stream.readline())
                if frame["method"] == "robot.state":
                    self.sample = monotonic(), frame["params"]
                    self.ready.set()
        except (OSError, ValueError, KeyError, TypeError) as exc:
            self.failure = exc
            self.ready.set()

    def latest(self):
        if self.failure:
            raise RuntimeError("Lost Microduck state stream") from self.failure
        if self.sample is None or monotonic() - self.sample[0] > 0.5:
            raise RuntimeError("Stale Microduck state")
        return self.sample

    def command(self, method, **params):
        send(self.commands, "robot." + method, params, notify=method in ("head", "move"))


@contextmanager
def connect():
    with channel(SIM_SOCKET) as states, channel(SIM_SOCKET) as commands:
        info = send(states, "robot.subscribe", {"hz": 50})
        if not info.get("walk") or not info.get("sitstand"):
            raise RuntimeError("Microduck needs walking and sitting policies")
        robot = Robot(commands)
        reader = Thread(target=robot.receive, args=(states,), daemon=True)
        reader.start()
        try:
            robot.ready.wait(1)
            robot.latest()
            yield robot
        finally:
            robot.closed.set()
            reader.join()
