"""Apartment composition without network access or a running simulator."""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import mujoco
from mjlab_microduck.sim.body_server import SCENES

from microduck_adapter.scene import apartment, build_apartment


class SceneTests(unittest.TestCase):
    def test_static_layout_preserves_robot_and_replaces_training_floor(self):
        layout = b"""<mujoco><worldbody>
            <geom name="hall" type="box" size="1 2 0.01"/>
            <body name="loose"><freejoint/><geom type="sphere" size=".05"/></body>
        </worldbody></mujoco>"""
        with TemporaryDirectory() as folder:
            path = Path(folder) / "scene.xml"
            build_apartment(layout, path)
            scene = mujoco.MjModel.from_xml_path(str(path))
        base = mujoco.MjModel.from_xml_path(str(SCENES / "scene_backlash.xml"))
        self.assertEqual(scene.nq, base.nq)
        self.assertEqual(scene.key("SIT").qpos.tolist(), base.key("SIT").qpos.tolist())
        self.assertGreaterEqual(scene.geom("hall").id, 0)
        with self.assertRaises(KeyError):
            scene.geom("floor")
        with self.assertRaises(KeyError):
            scene.body("loose")

    def test_corrupt_layout_is_never_compiled(self):
        with TemporaryDirectory() as folder, patch.object(Path, "home", return_value=Path(folder)):
            cache = Path(folder) / ".cache/microduck-adapter"
            cache.mkdir(parents=True)
            (cache / "apartment.xml").write_bytes(b"bad")
            with self.assertRaisesRegex(RuntimeError, "checksum"):
                apartment()
            self.assertFalse((cache / "apartment-backlash.xml").exists())
