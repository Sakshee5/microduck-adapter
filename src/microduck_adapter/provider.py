"""Behavior adapter for the default local Microduck simulation."""

from contextlib import contextmanager
from threading import Lock

from behavior_adapter import schemas

from .expressions import EXPRESSIONS, Voice
from .ipc import connect
from .skills import SKILLS
from .motion import POSTURES, WALK, Motion, OutputGuard, claims

NAMES = ("walk", *POSTURES, *SKILLS, *EXPRESSIONS)


class Session:
    # Only explicit controller polling should refresh movement intents.
    background_poll = False

    def __init__(self, current, provider):
        self.provider = provider
        self.current = current
        self.active = None
        self.closed = False

    def latest(self, stream):
        if self.closed or stream != "duck.state":
            raise ValueError("Inactive session or unknown stream")
        stamp, state = self.current().latest()
        return stamp, {key: state[key] for key in ("policy", "move", "head", "safety", "odom", "loop")}

    def start(self, name, arguments):
        if self.closed or name not in NAMES:
            raise ValueError("Inactive session or unknown operation")
        if self.provider.voice.current() or (self.active and self.active.status == "running"):
            raise RuntimeError("Microduck output busy")
        robot = self.current()
        self.provider.guard.confirm_release(robot)
        # Install the guard before dispatch, even if start loses its reply.
        self.provider.guard = OutputGuard()
        self.active = Motion(robot, name, arguments, voice=self.provider.voice, guard=self.provider.guard)
        return self.active


class DuckProvider:
    def __init__(self, viewer_port=None, *, connection=connect):
        self.viewer_port = viewer_port
        self.connection = connection
        self.lock = Lock()
        self.voice = Voice()
        self.guard = OutputGuard()

    def describe(self):
        operations = {
            name: {"input": schemas.EMPTY, "output": schemas.PLAYBACK, "claims": claims(name)}
            for name in NAMES
        }
        operations["walk"].update(input="walk.v1", parameters=WALK)
        description = {
            "version": 1, "robot_id": "microduck", "provider": "duck",
            "resources": ["duck.head", "duck.legs", "duck.voice", "duck.state"],
            "streams": {"duck.state": {"output": "microduck-state.v1", "role": "state",
                                       "required_for_actions": True,
                                       "claims": {"duck.state": "read"}}},
            "operations": operations,
        }
        if self.viewer_port:
            description["visualizations"] = [{
                "id": "microduck", "type": "embed", "title": "Microduck · MuJoCo",
                "placement": "primary", "url": f"http://127.0.0.1:{self.viewer_port}/",
                "hint": "Drag to orbit, scroll to zoom, double-click to reset",
            }]
        return description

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
                    if session.active and session.active.status == "running" and not session.active.committed:
                        session.active.cancel()
        finally:
            self.lock.release()
