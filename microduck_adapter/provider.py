"""Behavior adapter for the default local Microduck simulation."""

from contextlib import contextmanager
from threading import Lock

from behavior_adapter import schemas

from .ipc import connect
from .motion import HEAD, LEGS, POSTURES, WALK, Motion, claims

NAMES = (*HEAD, *sorted(LEGS), *POSTURES)


class Session:
    # Only explicit controller polling should refresh movement intents.
    background_poll = False

    def __init__(self, robot):
        self.robot = robot
        self.active = []
        self.closed = False

    def latest(self, stream):
        if self.closed or stream != "duck.state":
            raise ValueError("Inactive session or unknown stream")
        stamp, state = self.robot.latest()
        return stamp, {key: state[key] for key in ("policy", "move", "head", "safety", "odom", "loop")}

    def start(self, name, arguments):
        if self.closed or name not in NAMES:
            raise ValueError("Inactive session or unknown operation")
        self.active = [motion for motion in self.active if motion.status == "running"]
        if any(claims(name).keys() & claims(motion.name).keys() for motion in self.active):
            raise RuntimeError("Microduck output busy")
        motion = Motion(self.robot, name, arguments)
        self.active.append(motion)
        return motion


class DuckProvider:
    def __init__(self, viewer_port=None, *, connection=connect):
        self.viewer_port = viewer_port
        self.connection = connection
        self.lock = Lock()

    def describe(self):
        operations = {
            name: {"input": schemas.EMPTY, "output": schemas.PLAYBACK, "claims": claims(name)}
            for name in NAMES
        }
        operations["walk"].update(input="walk.v1", parameters=WALK)
        description = {
            "version": 1, "robot_id": "microduck", "provider": "duck",
            "resources": ["duck.head", "duck.legs", "duck.state"],
            "streams": {"duck.state": {"output": "microduck-state.v1", "role": "state",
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
            with self.connection() as robot:
                session = Session(robot)
                try:
                    yield session
                finally:
                    session.closed = True
                    for motion in session.active:
                        motion.cancel()
        finally:
            self.lock.release()
