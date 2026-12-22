"""Render a read-only mirror of duck-body's default scene on the HTTP thread."""

import json
import socket
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, HTTPServer
from io import BytesIO
from math import isfinite
from pathlib import Path
from threading import Thread
from urllib.parse import parse_qs, urlsplit

import mujoco
from mjlab_microduck.sim.body_server import JOINT_NAMES, SCENES
from PIL import Image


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
        self.model = mujoco.MjModel.from_xml_path(str(SCENES / "scene_backlash.xml"))
        self.data = mujoco.MjData(self.model)
        self.indices = [self.model.jnt_qposadr[self.model.actuator(name).trnid[0]]
                        for name in JOINT_NAMES]
        self.renderer = None

    def frame(self, body, camera):
        if self.renderer is None:
            self.renderer = mujoco.Renderer(self.model, height=480, width=640)
        self.data.qpos[:3] = body["trunk"]
        self.data.qpos[3:7] = body["imu"]["quat"]
        self.data.qpos[self.indices] = body["positions"]
        mujoco.mj_forward(self.model, self.data)
        camera.lookat[:] = (*body["trunk"][:2], 0.12)
        self.renderer.update_scene(self.data, camera=camera)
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
        elif url.path == "/frame.jpg":
            mime = "image/jpeg"
            try:
                camera = camera_for(url.query)
                body = exchange(self.server.body, op="read")
                data = self.server.mirror.frame(body, camera)
            except (OSError, ValueError, KeyError, RuntimeError) as exc:
                return self.send_error(503, str(exc))
        else:
            return self.send_error(404)
        self.send_response(200)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)


@contextmanager
def viewer(port):
    with socket.create_connection(("127.0.0.1", 7801), timeout=1) as sock, \
            sock.makefile("rwb") as body, HTTPServer(("127.0.0.1", port), View) as server:
        if exchange(body, op="hello", protocol=1, joints=15).get("protocol") != 1:
            raise RuntimeError("Unexpected duck-body protocol")
        server.body = body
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
