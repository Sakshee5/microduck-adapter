"""Local simulator JSON-RPC. Only robotd commands the motors."""

import json
import logging
import os
import socket
from contextlib import contextmanager
from pathlib import Path
from threading import Event, Thread
from time import monotonic

SIM_SOCKET = Path(os.environ.get("DUCK_SIM_STATE") or Path.home() / ".cache/duck-sim") / "duck-a.sock"
MEDIA_SOCKET = SIM_SOCKET.with_name("duck-a-frame.sock")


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

    def receive(self, stream, closed, publish):
        while not closed.is_set():
            line = stream.readline()
            if not line:
                raise ConnectionError("robotd closed the state socket")
            frame = json.loads(line)
            if frame["method"] == "robot.state":
                self.sample = monotonic(), frame["params"]
                publish(self)

    def latest(self):
        if self.failure:
            raise RuntimeError(f"Lost Microduck state stream ({self.failure}). Reconnecting") from self.failure
        if self.sample is None or monotonic() - self.sample[0] > 0.5:
            raise RuntimeError("Stale Microduck state")
        return self.sample

    def command(self, method, **params):
        if self.failure:
            raise RuntimeError("Microduck connection changed during motion")
        try:
            send(self.commands, "robot." + method, params, notify=method in ("head", "move"))
        except (OSError, ValueError, KeyError, TypeError) as exc:
            self.failure = exc
            raise


class Subscription:
    """Publish fresh sessions. A motion stays bound to the sockets it started on."""

    def __init__(self):
        self.ready = Event()
        self.closed = Event()
        self.robot = None
        self.error = None

    def publish(self, robot):
        if robot.failure:
            raise robot.failure
        if robot is not self.robot:
            self.robot = robot
            self.ready.set()

    def current(self):
        if self.robot is None:
            raise RuntimeError(f"No Microduck state received: {self.error or 'timeout'}")
        return self.robot

    def run(self):
        delay = 0.1
        while not self.closed.is_set():
            robot = None
            try:
                with channel(SIM_SOCKET) as states, channel(SIM_SOCKET) as commands:
                    info = send(states, "robot.subscribe", {"hz": 50})
                    if not info.get("walk") or not info.get("sitstand"):
                        raise RuntimeError("Microduck needs walking and sitting policies")
                    robot = Robot(commands)
                    robot.receive(states, self.closed, self.publish)
            except (OSError, ValueError, KeyError, TypeError, RuntimeError) as exc:
                if robot is not None:
                    robot.failure = exc
                    if robot.sample:
                        delay = 0.1
                self.error = exc
                if not self.closed.is_set():
                    logging.warning("Microduck state disconnected (%s). Retrying in %.1fs", exc, delay)
                    self.closed.wait(delay)
                    delay = min(2, delay * 2)


@contextmanager
def connect():
    subscription = Subscription()
    reader = Thread(target=subscription.run, daemon=True)
    reader.start()
    try:
        subscription.ready.wait(2)
        subscription.current().latest()
        yield subscription.current
    finally:
        subscription.closed.set()
        reader.join()
