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

    def test_soccer_adds_one_free_ball_at_reset_and_in_every_keyframe(self):
        layout = b"""<mujoco><worldbody><geom type="box" size="1 1 .01"/>
            <geom name="lm_living" type="sphere" size=".2" contype="0" conaffinity="0"/>
            <geom name="wall" type="box" size=".1 .2 .3"/>
            </worldbody></mujoco>"""
        with TemporaryDirectory() as folder:
            path = Path(folder) / "scene.xml"
            build_apartment(layout, path, soccer=True)
            scene = mujoco.MjModel.from_xml_path(str(path))
        with self.assertRaises(KeyError):
            scene.geom("lm_living")
        self.assertGreaterEqual(scene.geom("wall").id, 0)
        camera = mujoco.MjvCamera()
        mujoco.mjv_defaultFreeCamera(scene, camera)
        self.assertLess(camera.distance, 3)
        self.assertLess(camera.elevation, -50)
        self.assertAlmostEqual(camera.lookat[0], .4)
        self.assertAlmostEqual(scene.body("soccer_ball").mass[0], .015)
        self.assertEqual(scene.geom("soccer_ball").size[0], .035)
        for pose in [scene.qpos0, *scene.key_qpos]:
            self.assertEqual(pose[-7:].tolist(), [.85, .05, .035, 1, 0, 0, 0])

    def test_corrupt_layout_is_never_compiled(self):
        with TemporaryDirectory() as folder, patch.object(Path, "home", return_value=Path(folder)):
            cache = Path(folder) / ".cache/microduck-adapter"
            cache.mkdir(parents=True)
            (cache / "apartment.xml").write_bytes(b"bad")
            with self.assertRaisesRegex(RuntimeError, "checksum"):
                apartment()
            self.assertFalse((cache / "apartment-backlash.xml").exists())
