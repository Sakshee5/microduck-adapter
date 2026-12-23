"""Voiced timelines shipped in the pinned robotd/emotions directory."""

from pathlib import Path
from time import monotonic

from .ipc import SIM_SOCKET

# Seconds to the final keyframe. robotd reports the balancing policy throughout
# an emotion and drops a second request until the first timeline ends.
EXPRESSIONS = {
    "angry": ("angry", 2.5),
    "cheer": ("excited", 3.3),
    "curious_chirp": ("curious", 2.9),
    "defiant": ("defiant", 2.1),
    "devastated": ("devastated", 8.5),
    "impatient": ("impatient", 2.5),
    "laugh": ("laugh", 2.9),
    "mock": ("mock", 2.5),
    "nod": ("yes", 1.4),
    "nod_fast": ("yes_fast", 1.4),
    "ponder": ("mmh", 1.9),
    "sad": ("sad", 7.5),
    "shake_head": ("no", 1.7),
}


def sound_path(name):
    clip, _ = EXPRESSIONS[name]
    root = SIM_SOCKET.parent
    seed = (root / "sounds/duck-a/.seed").read_text().split(":")[0].strip()
    voice = root / "robotd/emotion-voice" / seed / f"{clip}.wav"
    if seed.isdecimal() and voice.is_file():
        return voice
    return Path(__file__).resolve().parents[3] / "microduck/robotd/emotions" / f"{clip}.wav"


class Voice:
    """Share one robotd playback window across sessions and the read-only viewer."""

    def __init__(self):
        self.cue = None

    def started(self, name):
        self.cue = name, monotonic()

    def current(self):
        if self.cue:
            name, start = self.cue
            elapsed = monotonic() - start
            if elapsed < EXPRESSIONS[name][1] + 0.1:
                return name, start, elapsed
