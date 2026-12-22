"""Install the pinned community policy in duck-sim's local robotd."""

from hashlib import sha256
from pathlib import Path
from time import monotonic, sleep
from urllib.request import urlopen

from .ipc import SIM_SOCKET, channel, connect, send

SKILL = "happy-hop"
DURATION = 2.1
URL = ("https://huggingface.co/joanfox/microduck-happy-hop/resolve/"
       "c0447da668255436eea070e862ad8eb89bad2ba1/policy.onnx")
SHA256 = "abd6db1bca2f2a583508cfd9a6fd144a7cce65b302827b9b9a0c5227fc2acae9"


def ensure_model(path):
    cached = path.is_file()
    if cached:
        data = path.read_bytes()
    else:
        print("Downloading Microduck Happy Hop from Hugging Face", flush=True)
        with urlopen(URL, timeout=20) as response:
            data = response.read(1_000_000)
    if sha256(data).hexdigest() != SHA256:
        raise RuntimeError(f"Happy Hop checksum mismatch. Check the download or remove {path}")
    if not cached:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)


def installed():
    with channel(SIM_SOCKET) as states:
        info = send(states, "robot.subscribe", {"hz": 1})
        return SKILL in info["skills"]


def wait_for_balance(robot, deadline):
    # A full policy reload can briefly tip the simulated duck during the home ramp.
    stable_since = None
    while monotonic() < deadline:
        stamp, state = robot.latest()
        safety = state["safety"]
        if (state["policy"] == "walk" and safety["gravity"][2] < -0.97
                and not any(safety[key] for key in ("fallen", "picked_up", "limp"))):
            if stable_since is None:
                stable_since = stamp
            if stamp - stable_since >= 0.5:
                return
        else:
            stable_since = None
        sleep(0.05)
    raise RuntimeError("Microduck did not balance after loading Happy Hop")


def prepare():
    path = Path.home() / ".cache/microduck-adapter/happy-hop.onnx"
    ensure_model(path)
    if installed():
        return
    with channel(SIM_SOCKET) as commands:
        send(commands, "robot.setSkill", {
            "name": SKILL, "path": str(path), "duration": DURATION,
            "action_scale": 1.0, "entry_pose": "standing", "command": [0, 0, 0],
        })
    # robotd accepts the request before it has reloaded the policy set.
    deadline = monotonic() + 10
    while not installed():
        if monotonic() > deadline:
            raise RuntimeError("Microduck did not load Happy Hop")
        sleep(0.1)
    with connect() as robot:
        wait_for_balance(robot, deadline)
