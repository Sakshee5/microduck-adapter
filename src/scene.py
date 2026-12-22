"""Assemble the archived apartment around the installed, backlash-enabled duck."""

from hashlib import sha256
from pathlib import Path
from urllib.request import urlopen
from xml.etree import ElementTree as ET

from mjlab_microduck.sim.body_server import SCENES

URL = ("https://raw.githubusercontent.com/pollen-robotics/microduck_rl/"
       "96a6d9b4b4947d7d96ab5957dfef2029bbb77a73/src/mjlab_microduck/robot/microduck/apartment.xml")
DIGEST = "4e6a6f5baf07ab842d9860a2e5baa72f516b864213cecb8184123d17ab23d7de"


def build_apartment(layout, output):
    scene = ET.parse(SCENES / "scene_backlash.xml")
    root = scene.getroot()
    # Use absolute mesh paths because duck-body reads this scene from the cache.
    include = root.find("include")
    robot = ET.parse(SCENES / include.get("file")).getroot()
    robot.find("compiler").set("meshdir", str(SCENES / "assets"))
    root.remove(include)
    root[:0] = list(robot)

    # The apartment supplies floors. Loose objects need their own pose stream
    # and extra keyframe coordinates, so only include the static environment.
    room = ET.fromstring(layout)
    world = room.find("worldbody")
    for body in world.findall("body"):
        if body.find("freejoint") is not None:
            world.remove(body)
    for section in root.findall("worldbody"):
        floor = section.find("geom[@name='floor']")
        if floor is not None:
            section.remove(floor)
    root.extend(room)
    scene.write(output, encoding="utf-8")


def apartment():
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
    path = cache / "apartment-backlash.xml"
    build_apartment(data, path)
    return path


if __name__ == "__main__":
    print(apartment())
