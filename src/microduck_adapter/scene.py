"""Assemble the archived apartment around the installed, backlash-enabled duck."""

from hashlib import sha256
from pathlib import Path
from urllib.request import urlopen
from xml.etree import ElementTree as ET

from mjlab_microduck.sim.body_server import SCENES

URL = ("https://raw.githubusercontent.com/pollen-robotics/microduck_rl/"
       "96a6d9b4b4947d7d96ab5957dfef2029bbb77a73/src/mjlab_microduck/robot/microduck/apartment.xml")
DIGEST = "4e6a6f5baf07ab842d9860a2e5baa72f516b864213cecb8184123d17ab23d7de"


def build_apartment(layout, output, *, soccer=False):
    scene = ET.parse(SCENES / "scene_backlash.xml")
    root = scene.getroot()
    # Use absolute mesh paths because duck-body reads this scene from the cache.
    include = root.find("include")
    robot = ET.parse(SCENES / include.get("file")).getroot()
    robot.find("compiler").set("meshdir", str(SCENES / "assets"))
    root.remove(include)
    root[:0] = list(robot)

    # The archived props don't match the size, colour or mass used for soccer.
    room = ET.fromstring(layout)
    world = room.find("worldbody")
    for body in world.findall("body"):
        if body.find("freejoint") is not None:
            world.remove(body)
    if soccer:
        # The archived localization landmarks are non-colliding props.
        # MuJoCo depth rays still hit them, including a 40 cm sphere by spawn.
        for geom in world.findall("geom"):
            if geom.get("name", "").startswith("lm_") and geom.get("contype") == geom.get("conaffinity") == "0":
                world.remove(geom)
        # This backlash export renders upright after duck-body's camera fix.
        # mediad expects the simulated sensor rolled 90 degrees (Zero 3W).
        root.find(".//camera[@name='head_camera']").set("quat", "0 -1 -1 0")
        # Frame the duck and ball from above the living room. MuJoCo's
        # auto-fit centers the whole apartment behind the exterior wall.
        ET.SubElement(root, "statistic", center="0.4 0 0.1", extent="1.7")
        root.find("visual/global").attrib.update(azimuth="75", elevation="-72")
        # Keep offscreen frames within the physics budget on WSL software GL.
        ET.SubElement(root.find("visual"), "quality", offsamples="0")
        for light in root.iter("light"):
            light.set("castshadow", "false")
        for material in room.iter("material"):
            material.set("reflectance", "0")
        # duck-body always spawns at (0, 0). Put the open living-room lane
        # around that origin, away from the office cabinet and stairwell.
        room_frame = ET.Element("frame", pos="3.25 1.95 0")
        room_frame.extend(world)
        world[:] = [room_frame]
        pos = "0.85 0.05 0.035"
        ball = ET.SubElement(world, "body", name="soccer_ball", pos=pos)
        ET.SubElement(ball, "freejoint", name="ball_joint")
        ET.SubElement(ball, "geom", name="soccer_ball", type="sphere", size="0.035",
                      mass="0.015", rgba="0.68 0.10 0.98 1", contype="1", conaffinity="1")
        for key in root.iter("key"):
            if "qpos" in key.attrib:
                key.set("qpos", key.get("qpos") + " " + pos + " 1 0 0 0")
            if "qvel" in key.attrib:
                key.set("qvel", key.get("qvel") + " 0 0 0 0 0 0")
    for section in root.findall("worldbody"):
        floor = section.find("geom[@name='floor']")
        if floor is not None:
            section.remove(floor)
    root.extend(room)
    scene.write(output, encoding="utf-8")


def apartment(*, soccer=False):
    cache = Path.home() / ".cache/microduck-adapter"
    cache.mkdir(parents=True, exist_ok=True)
    source = cache / "apartment.xml"
    if source.is_file():
        data = source.read_bytes()
    else:
        with urlopen(URL, timeout=20) as response:
            data = response.read(200_000)
    if sha256(data).hexdigest() != DIGEST:
        raise RuntimeError(f"Apartment checksum mismatch. Check {source}")
    if not source.exists():
        source.write_bytes(data)
    path = cache / ("apartment-soccer.xml" if soccer else "apartment-backlash.xml")
    build_apartment(data, path, soccer=soccer)
    return path


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("--soccer", action="store_true")
    print(apartment(soccer=parser.parse_args().soccer))
