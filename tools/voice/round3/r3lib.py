"""Round three of Seymour's voice (AGE-173): the noir voices, of no clear gender.

This is round two's library (../round2/r2lib.py) pointed at this folder, with two more notes for the
robot. Nothing in round2/ or above it is written to: stems, work files and page data all live here.
Everything else (the robot, the lens, the settings line, the mix) is round two's code, unchanged, so a
settings line means here exactly what it means there.

A voice at about 160 Hz sits on E3 (164.8 Hz), so the robot's note can also be B3 or E4: the next two
notes up in the bed's key.

Import this BEFORE anything that imports r2lib: it is the same module object, repointed.
"""

import pathlib
import sys

HERE = pathlib.Path(__file__).resolve().parent
ROUND2 = HERE.parent / "round2"
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(ROUND2))

import seamlib  # noqa: E402

WORK = HERE / "work"
WORK.mkdir(exist_ok=True)
seamlib.WORK = WORK  # level() keeps its scratch file here

import r2lib  # noqa: E402

R2_STEMS = r2lib.STEMS  # round two's own stems: read only
STEMS = HERE / "stems"
r2lib.HERE = HERE
r2lib.STEMS = STEMS
r2lib.WORK = WORK
r2lib.NOTES.update({"B3": [246.94], "E4": [329.63]})

from r2lib import *  # noqa: E402, F403
from r2lib import (  # noqa: E402, F401
    BANDS,
    NOTES,
    PY_OFFSET,
    RATE,
    SHARP,
    TAGS,
    WAVES,
    align_lag,
    analyse,
    true_peak_db,
    lens_stem,
    level,
    lufs,
    mixed,
    parse,
    robot,
    robot_name,
    robot_stem,
    show,
    slug,
    stem,
    texts,
    to16k,
    to_level,
    words,
)

NOTE_WORDS = {
    "E2": "E, low",
    "B2": "B, a fifth above",
    "E2+B2": "E and B together",
    "E3": "E, an octave up",
    "B3": "B, above a 160 Hz voice",
    "E4": "E, two octaves up",
}
ORIGINALS = ("noir-narrator", "noir-husky", "noir-cool")  # round two's described voices, as James heard them
