"""Read the simulator's head camera and native purple-ball observations from mediad."""

import json
from contextlib import contextmanager
from threading import Event, Thread
from time import monotonic, time

import numpy as np
from behavior_adapter import schemas

from .ipc import MEDIA_SOCKET, channel


def request(stream, method):
    stream.write(json.dumps({"jsonrpc": "2.0", "method": method, "id": 1, "params": {}}).encode() + b"\n")
    stream.flush()
    reply = json.loads(stream.readline())
    if "error" in reply:
        raise RuntimeError(reply["error"]["message"])
    return reply["result"]


def frame():
    with channel(MEDIA_SOCKET) as stream:
        header = request(stream, "media.frame")
        w, h = header["width"], header["height"]
        if header["format"] != "UYVY" or header["bytes"] != w * h * 2 or w % 2:
            raise ValueError("Unexpected mediad frame format")
        data = stream.read(header["bytes"])
    stamp = monotonic() - (time() - header["captured_at_unix_us"] / 1e6)
    # MuJoCo uses full-range BT.601, two luma values per chroma pair.
    pairs = np.frombuffer(data, dtype=np.uint8).reshape(h, w // 2, 4).astype(np.float32)
    u, v = pairs[:, :, 0:1] - 128, pairs[:, :, 2:3] - 128
    y = pairs[:, :, 1::2]
    bgr = np.stack((y + 1.772 * u, y - 0.344136 * u - 0.714136 * v, y + 1.402 * v), axis=-1)
    image = bgr.reshape(h, w, 3).clip(0, 255).astype(np.uint8)
    return stamp, np.ascontiguousarray(np.rot90(image, -header["rotate"] // 90))


class Camera:
    def __init__(self):
        self.closed = Event()
        self.ready = Event()
        self.sample = None
        self.error = None

    def receive(self):
        try:
            with channel(MEDIA_SOCKET) as stream:
                request(stream, "media.ball")
                while not self.closed.is_set():
                    message = json.loads(stream.readline())
                    if message["method"] == "media.ballSeen":
                        self.sample = monotonic(), message["params"]
                        self.ready.set()
        except Exception as exc:
            self.error = exc
            self.ready.set()

    def latest(self, name):
        if name == "camera.rgb":
            return frame()
        if name != "camera.ball":
            raise ValueError(name)
        if self.error:
            raise RuntimeError(f"Ball detector disconnected: {self.error}") from self.error
        if not self.sample or monotonic() - self.sample[0] > 0.75:
            raise RuntimeError("Stale ball detector")
        return self.sample


class CameraProvider:
    def describe(self):
        return {
            "version": 1, "robot_id": "microduck", "provider": "camera",
            "resources": ["camera.rgb"],
            "streams": {
                "camera.rgb": {"output": schemas.BGR8, "claims": {"camera.rgb": "read"}},
                "camera.ball": {"output": "ball-sighting.v1", "claims": {"camera.rgb": "read"}},
            },
            "operations": {},
        }

    @contextmanager
    def open(self):
        camera = Camera()
        thread = Thread(target=camera.receive, daemon=True)
        thread.start()
        try:
            camera.ready.wait(2)
            camera.latest("camera.ball")
            yield camera
        finally:
            camera.closed.set()
            thread.join()
