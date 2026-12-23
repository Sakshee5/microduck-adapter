"""Voiced timelines shipped in the pinned robotd/emotions directory."""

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
