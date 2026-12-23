"""Pinned community models and bounded one-shot skills for the legged simulator."""

from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from time import monotonic, sleep
from urllib.request import urlopen

from .ipc import SIM_SOCKET, channel, connect, send


@dataclass(frozen=True)
class Model:
    name: str
    repo: str
    revision: str
    sha256: str
    duration: float
    command: tuple = (0, 0, 0)
    unwind: float = 0
    scale: float = 1.0


MODELS = {
    "flamingo": Model(
        "flamingo", "RemiFabre/microduck-flamingo-cycle",
        "a69e4f6103a70e355983eb5d4e919da76778a40f",
        "df77929c39d7695092bdaf810c2075e20a9ba91abd8192b4073d3de593d56904",
        2.4, command=(1, 1, 0), unwind=1.6,
    ),
    "mad_spin": Model(
        "mad-spin", "bluepanda/mad-spin",
        "31d013911d9330fd245a25ad972f4d5f8566302a",
        "88b5aafc85129c70cf8bc85c07de2ee5ae1359cc696682a9c78c86fe4863f9dd",
        2, command=(0, 0, 1), unwind=2.6,
    ),
    "moonwalk": Model(
        "moonwalk", "fffiloni/microduck-moonwalk-backward-55e6af",
        "951073cb7791a898e3e5ecb242c5bcccf40aa72f",
        "924e0bb28bc4ea5610cc8eeb9e5973e2bad467698984da2f13a8426a84c518c4",
        2.5, command=(-0.15, 0, 0), unwind=0.6,
    ),
    "polite_bow": Model(
        "polite-bow", "fffiloni/microduck-polite-bow-b1d864",
        "9a9d21a85cf7b5cbd1854c03ad58bd949502a5ea",
        "f2f777919cee080d2d172c635d4b6ead14c0e01a7065ac64bd21cc5fad14158c",
        2,
    ),
    "running": Model(
        "running", "zhoumiaosen/microduck-running",
        "49f70558bd8f42f0f05fcdea64f4bec596c9a3a6",
        "0281e6886b487a5df9760521a1c45a210b05113da03f3f3e5c894edc810d361a",
        0.85, command=(0.55, 0, 0), scale=0.8,
    ),
    "happy_hop": Model(
        "happy-hop", "joanfox/microduck-happy-hop",
        "c0447da668255436eea070e862ad8eb89bad2ba1",
        "abd6db1bca2f2a583508cfd9a6fd144a7cce65b302827b9b9a0c5227fc2acae9",
        2.1,
    ),
}
SKILLS = {
    "kick_left": ("kick_left", 0.5),
    "kick_right": ("kick_right", 0.5),
    "ground_pick": ("ground_pick", 2.8),
    **{key: (model.name, model.duration + model.unwind) for key, model in MODELS.items()},
}


def ensure_model(model, path):
    cached = path.is_file()
    if cached:
        data = path.read_bytes()
    else:
        print(f"Downloading {model.repo} from Hugging Face", flush=True)
        url = f"https://huggingface.co/{model.repo}/resolve/{model.revision}/policy.onnx"
        with urlopen(url, timeout=20) as response:
            data = response.read(2_000_000)
    if sha256(data).hexdigest() != model.sha256:
        raise RuntimeError(f"{model.name} checksum mismatch. Check the download or remove {path}")
    if not cached:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)


def installed():
    with channel(SIM_SOCKET) as states:
        info = send(states, "robot.subscribe", {"hz": 1})
        return set(info["skills"])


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
    raise RuntimeError("Microduck did not balance after loading skills")


def prepare():
    cache = Path.home() / ".cache/microduck-adapter"
    loaded = installed()
    missing = {}
    for model in MODELS.values():
        path = cache / f"{model.name}.onnx"
        ensure_model(model, path)
        if model.name not in loaded:
            missing[model.name] = {
                "name": model.name, "path": str(path), "duration": model.duration,
                "action_scale": model.scale, "entry_pose": "standing", "command": model.command,
                "unwind_s": model.unwind, "unwind": (0, 0, 0),
            }
    if not missing:
        return
    with channel(SIM_SOCKET) as commands:
        for params in missing.values():
            send(commands, "robot.setSkill", params)

    # robotd persists every edit but coalesces reloads while a previous one is running.
    # Once the first batch goes live, a single reload picks up any remaining entries.
    deadline = monotonic() + 15
    reloaded = False
    while remaining := missing.keys() - installed():
        if monotonic() > deadline:
            raise RuntimeError(f"Microduck did not load {sorted(remaining)}")
        if not reloaded and len(remaining) < len(missing):
            with channel(SIM_SOCKET) as commands:
                send(commands, "robot.reloadPolicies", {})
            reloaded = True
        sleep(0.1)
    with connect() as current:
        wait_for_balance(current(), deadline)
