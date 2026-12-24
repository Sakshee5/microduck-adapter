"""Preload community policies before duck-sim enables the standing controller."""

import json
import os
from pathlib import Path
from shlex import quote
import sys

from .skills import MODELS, ensure_model


def policy_config(cache):
    lines = [""]
    for model in MODELS.values():
        path = cache / f"{model.name}.onnx"
        ensure_model(model, path)
        lines.extend((
            "[[policy.skill]]",
            f"name = {json.dumps(model.name)}",
            f"path = {json.dumps(str(path), ensure_ascii=False)}",
            f"duration = {model.duration}",
            f"command = {json.dumps(model.command)}",
            "unwind = [0, 0, 0]",
            f"unwind_s = {model.unwind}",
            "[policy.skill.params]",
            f"action_scale = {model.scale}",
        ))
    return "\n".join(lines)


def start(sim):
    # The pinned launcher overwrites the per-duck TOML and has no config hook.
    # Extend the in-memory script only. A later robot.setSkill reload takes the
    # walker offline and can topple the duck, changing its starting heading.
    script = sim.read_text()
    marker = '            "$STATE/robotd.toml" > "$STATE/robotd-$name.toml"'
    if script.count(marker) != 1:
        raise RuntimeError("Unexpected duck-sim launcher. Check the pinned Microduck revision.")
    config = policy_config(Path.home() / ".cache/microduck-adapter")
    append = f'printf "%s\\n" {quote(config)} >> "$STATE/robotd-$name.toml"'
    script = script.replace(marker, marker + "\n" + append)
    os.execl("/bin/sh", "sh", "-c", script, str(sim), "up")


if __name__ == "__main__":
    start(Path(sys.argv[1]))
