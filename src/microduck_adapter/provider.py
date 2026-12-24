"""Behavior adapter for the default local Microduck simulation."""

from contextlib import contextmanager
from threading import Lock

from behavior_adapter import schemas

from .depth import Depth
from .expressions import EXPRESSIONS
from .ipc import connect
from .skills import SKILLS
from .motion import POSTURES, WALK, Motion, OutputGuard, claims
from .soccer import Soccer
from .wander import Wander

NAMES = ("walk", *POSTURES, *SKILLS, *EXPRESSIONS, "play_soccer", "wander")


class Session:
    # Only explicit controller polling should refresh movement intents.
    background_poll = False

    def __init__(self, current, provider):
        self.provider = provider
        self.current = current
        self.active = None
        self.depth = Depth() if "wander" in provider.names else None
        self.closed = False

    def latest(self, stream):
        if not self.closed and stream == "duck.depth" and self.depth is not None:
            sample = self.depth.latest(timeout=1)
            if sample is None:
                raise RuntimeError("Waiting for depth")
            return sample
        if self.closed or stream != "duck.state":
            raise ValueError("Inactive session or unknown stream")
        stamp, state = self.current().latest()
        observation = {key: state[key] for key in ("policy", "move", "head", "safety", "odom", "loop")}
        observation["soccer"] = state.get("soccer")
        return stamp, observation

    def start(self, name, arguments):
        if self.closed or name not in self.provider.names:
            raise ValueError("Inactive session or unknown operation")
        if self.active and self.active.status == "running":
            raise RuntimeError("Microduck output busy")
        robot = self.current()
        self.provider.guard.confirm_release(robot)
        # Install the guard before dispatch, even if start loses its reply.
        self.provider.guard = OutputGuard()
        if name == "play_soccer":
            self.active = Soccer(robot, arguments, self.provider.guard)
        elif name == "wander":
            self.active = Wander(robot, arguments, self.provider.guard, self.depth)
        else:
            self.active = Motion(robot, name, arguments, guard=self.provider.guard)
        return self.active


class DuckProvider:
    def __init__(self, *, connection=connect, soccer=False):
        self.names = ("walk", *POSTURES, "kick_left", "kick_right", "play_soccer") if soccer else NAMES
        self.connection = connection
        self.lock = Lock()
        self.guard = OutputGuard()

    def describe(self):
        operations = {
            name: {"input": schemas.EMPTY, "output": schemas.PLAYBACK, "claims": claims(name)}
            for name in self.names
        }
        operations["walk"].update(input="walk.v1", parameters=WALK)
        streams = {"duck.state": {"output": "microduck-state.v1", "role": "state",
                                  "required_for_actions": True, "claims": {"duck.state": "read"}}}
        if "wander" in self.names:
            streams["duck.depth"] = {"output": "tof-grid.v1", "claims": {"duck.depth": "read"}}
        return {
            "version": 1, "robot_id": "microduck", "provider": "duck",
            "resources": ["duck.head", "duck.legs", "audio.output", *streams],
            "streams": streams,
            "operations": operations,
        }

    @contextmanager
    def open(self):
        if not self.lock.acquire(blocking=False):
            raise RuntimeError("Microduck already open")
        try:
            with self.connection() as current:
                session = Session(current, self)
                try:
                    yield session
                finally:
                    session.closed = True
                    try:
                        if session.active and session.active.status == "running" and not session.active.committed:
                            session.active.cancel()
                    finally:
                        if session.depth is not None:
                            session.depth.close()
        finally:
            self.lock.release()
