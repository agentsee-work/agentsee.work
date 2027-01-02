"""Round four of Seymour's voice (AGE-173): ONE voice that says any text, the same from episode to episode.

This is round three's library (../round3/r3lib.py, itself round two's) pointed at this folder. Nothing in
round3/ or above it is written to: stems, work files and the voice's fixed files all live here.

Import this BEFORE anything that imports r2lib or r3lib's names: it is the same module object, repointed.
"""

import pathlib
import sys

HERE = pathlib.Path(__file__).resolve().parent
ROUND3 = HERE.parent / "round3"
sys.path.insert(0, str(ROUND3))

import r3lib  # noqa: E402
import seamlib  # noqa: E402

R3_STEMS = r3lib.STEMS  # round three's stems: read only
R2_STEMS = r3lib.R2_STEMS
ROUND2 = r3lib.ROUND2
STEMS = HERE / "stems"
WORK = HERE / "work"
WORK.mkdir(exist_ok=True)
VOICE = HERE / "voice"  # the fixed files that ARE Seymour's voice
seamlib.WORK = WORK
r3lib.r2lib.HERE = HERE
r3lib.r2lib.STEMS = STEMS
r3lib.r2lib.WORK = WORK

from r3lib import PY_OFFSET, RATE, align_lag, level, lufs, mixed, parse, show, to16k, to_level, true_peak_db  # noqa: E402, F401

MODEL = "Qwen/Qwen3-TTS-12Hz-1.7B-Base"
CHOSEN = "noir-cool-up4.5-f12"  # the voice James chose (round three), speaking seam A
ORIGINAL = "noir-cool"  # the same takes before they were moved
ROBOT = "carrier E2+B2 soft · wet 0.20 · lens off"  # the mix James chose
SEMIS, PCT = 4.5, 12  # the move: semitones up, formants % up (Praat, make_shifted.py's own code)
CLOSE = "We'll stop there, at passkeys. This was part one of two, with Marcus Ramsden. Part two: app attestation, where the holes will be, and the next generation. I'm Seymour, the eye. I'll keep watch until then."  # fmt: skip
OPEN = "Part two. I'm Seymour, the eye. Marcus Ramsden is a software engineer on native mobile apps and the backends behind them, now in health tech. In part one: a rack of PlayStations, what it costs to break a key, relentless agents, and passkeys. Now, app attestation."  # fmt: skip
THIRD = "Part three. I'm Seymour, the eye. Last time: the budget, the deadline, and the argument about the database. This time, what happened when it went live. I'll keep watch."  # fmt: skip
TEXTS = {"D1-close": CLOSE, "D2-open": OPEN, "T3-third": THIRD}
