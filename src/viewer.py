"""Render a read-only mirror of duck-body's selected scene on the HTTP thread."""

import json
import os
import socket
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, HTTPServer
from io import BytesIO
from math import isfinite
from pathlib import Path
from threading import Thread
from urllib.parse import parse_qs, urlsplit

import mujoco
import numpy as np
from mjlab_microduck.sim.body_server import JOINT_NAMES, SCENES
from PIL import Image

from .expressions import EXPRESSIONS, sound_path


def camera_for(query):
    params = parse_qs(query)
    camera = mujoco.MjvCamera()
    mujoco.mjv_defaultCamera(camera)
    for field, default, low, high in (
        ("azimuth", 145, -360, 360),
        ("elevation", -15, -85, 0),
        ("distance", 0.45, 0.22, 2),
    ):
        value = float(params.get(field, [default])[0])
        if not isfinite(value):
            raise ValueError(field)
        setattr(camera, field, max(low, min(high, value)))
    return camera


def exchange(stream, **message):
    stream.write(json.dumps(message).encode() + b"\n")
    stream.flush()
    return json.loads(stream.readline())


class Mirror:
    def __init__(self):
        scene = os.environ.get("DUCK_SIM_SCENE", "backlash")
        path = Path(scene) if "/" in scene else SCENES / f"scene_{scene}.xml"
        self.model = mujoco.MjModel.from_xml_path(str(path))
        # The CAD camera is mounted sideways and faces backward. Use the sensor
        # site's forward (+X) and up (+Z) axes for an upright first-person view.
        head = self.model.cam("head_camera")
        axes = np.empty(9)
        mujoco.mju_quat2Mat(axes, self.model.site("head_camera").quat)
        forward, left, up = axes.reshape(3, 3).T
        mujoco.mju_mat2Quat(head.quat, np.column_stack((-left, up, -forward)).ravel())
        self.data = mujoco.MjData(self.model)
        self.indices = [self.model.jnt_qposadr[self.model.actuator(name).trnid[0]]
                        for name in JOINT_NAMES]
        self.renderer = None

    def frame(self, body, camera, mode="orbit"):
        if self.renderer is None:
            self.renderer = mujoco.Renderer(self.model, height=480, width=640)
        self.data.qpos[:3] = body["trunk"]
        self.data.qpos[3:7] = body["imu"]["quat"]
        self.data.qpos[self.indices] = body["positions"]
        mujoco.mj_forward(self.model, self.data)
        # Clip the inside of the camera housing in the head view.
        self.model.vis.map.znear = (0.045 if mode == "head" else 0.01) / self.model.stat.extent
        if mode == "head":
            camera = "head_camera"
        elif mode == "overhead":
            camera.lookat[:] = (0, 0, 0)
            camera.azimuth = 90
            camera.elevation = -90
            camera.distance = 10.1
        else:
            camera.lookat[:] = (*body["trunk"][:2], 0.12)
        self.renderer.update_scene(self.data, camera=camera)
        if mode == "overhead":
            scene = self.renderer.scene
            marker = scene.geoms[scene.ngeom]
            mujoco.mjv_initGeom(marker, mujoco.mjtGeom.mjGEOM_CYLINDER,
                               np.array([0.13, 0.012, 0.0]), np.array([*body["trunk"][:2], 0.025]),
                               np.eye(3).ravel(), np.array([1.0, 0.35, 0.0, 1.0], dtype=np.float32))
            scene.ngeom += 1
        image = BytesIO()
        Image.fromarray(self.renderer.render()).save(image, "JPEG", quality=88)
        return image.getvalue()


class View(BaseHTTPRequestHandler):
    timeout = 2

    def log_message(self, *args):
        pass

    def do_GET(self):
        url = urlsplit(self.path)
        if url.path == "/":
            mime = "text/html; charset=utf-8"
            data = Path(__file__).with_name("viewer.html").read_bytes()
        elif url.path.startswith("/voice/"):
            name = url.path.removeprefix("/voice/")
            if name not in EXPRESSIONS:
                return self.send_error(404)
            try:
                data = sound_path(name).read_bytes()
            except OSError:
                return self.send_error(503, "Duck voice unavailable")
            mime = "audio/wav"
        elif url.path == "/depth":
            mime = "application/json"
            try:
                depth = exchange(self.server.body, op="tof")
                data = json.dumps(depth).encode()
            except (OSError, ValueError) as exc:
                return self.send_error(503, str(exc))
        elif url.path == "/frame.jpg":
            mime = "image/jpeg"
            try:
                camera = camera_for(url.query)
                body = exchange(self.server.body, op="read")
                mode = parse_qs(url.query).get("mode", ["orbit"])[0]
                data = self.server.mirror.frame(body, camera, mode)
            except (OSError, ValueError, KeyError, RuntimeError) as exc:
                return self.send_error(503, str(exc))
        else:
            return self.send_error(404)
        self.send_response(200)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        if url.path in ("/frame.jpg", "/depth") and (cue := self.server.voice.current()):
            self.send_header("X-Duck-Voice", json.dumps(cue))
        self.end_headers()
        try:
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError):
            pass  # The viewer was closed while MuJoCo was rendering.


@contextmanager
def viewer(port, voice):
    with socket.create_connection(("127.0.0.1", 7801), timeout=1) as sock, \
            sock.makefile("rwb") as body, HTTPServer(("127.0.0.1", port), View) as server:
        if exchange(body, op="hello", protocol=1, joints=15).get("protocol") != 1:
            raise RuntimeError("Unexpected duck-body protocol")
        server.body = body
        server.voice = voice
        server.mirror = Mirror()

        def run():
            try:
                server.serve_forever(poll_interval=0.1)
            finally:
                if server.mirror.renderer:
                    server.mirror.renderer.close()

        thread = Thread(target=run)
        thread.start()
        try:
            yield
        finally:
            server.shutdown()
            thread.join()
