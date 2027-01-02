#!/usr/bin/env python3
"""../seam_render.py for a round-three voice (AGE-173). seam_render.py itself is not changed: this loads
round three's library in the place of round two's, so the settings line may name a round-three voice
(anything under round3/stems/) and the robot's note may be B3 or E4, and then runs it as it is.

    cd build/seymour-voice
    HF_HOME=models/hf ../venv-voice/bin/python round3/seam_render3.py spoken \\
        --setting 'noir-cool-up4.5-f12 · carrier E3 saw · wet 0.35 · lens off'

Every other argument is seam_render.py's. The films and their folders go to round3/renders/, the scratch
files to round3/work/. A round-two voice that is not in round3/stems/ (lewis, george+emma-0.5, ...) is
refused here: use ../seam_render.py for those, as before.

Two things in the environment change where it reads and writes, for the takes of the confirmed words:

    SEAM_LINES=round3/takes_lines.json   the seams' words come from this file instead of ../lines.json
                                         (then --seam D; the voice's stems are under stems/<voice>/D1-close, D2-open)
    SEAM_RENDERS=renders                 the films and folders go here instead of round3/renders/
"""

import json
import os
import pathlib
import sys

import r3lib  # first: `import r2lib` inside seam_render.py now finds the module r3lib has repointed
import seamlib

seamlib.RENDERS = (
    pathlib.Path(os.environ["SEAM_RENDERS"]).resolve() if os.environ.get("SEAM_RENDERS") else r3lib.HERE / "renders"
)

_parse = r3lib.r2lib.parse


def parse(setting):
    s = _parse(setting)
    if not (r3lib.STEMS / s["base"]).is_dir():
        raise SystemExit(f"{s['base']!r} is not a round-three voice (nothing at round3/stems/{s['base']}). "
                         "For a round-two voice use ../seam_render.py.")  # fmt: skip
    return s


r3lib.r2lib.parse = parse
assert sys.modules["r2lib"] is r3lib.r2lib

import seam_render  # noqa: E402

assert seam_render.RENDERS == seamlib.RENDERS and seam_render.WORK == r3lib.WORK

if os.environ.get("SEAM_LINES"):
    _lines = json.loads(pathlib.Path(os.environ["SEAM_LINES"]).read_text(encoding="utf-8"))
    seam_render.lines = lambda: _lines
    # seam_render.py keeps two things about each line by its tag: which part the card names, and what the
    # eye does with each sentence. The file gives the second ("plan", one entry a sentence).
    for key, seam in _lines["seams"].items():
        for n, half in ((1, "close"), (2, "open")):
            seam_render.PART[f"{key}{n}-{half}"] = f"Part {n} of 2"
            seam_render.PLAN[f"{key}{n}-{half}"] = seam["plan"][half]

if __name__ == "__main__":
    sys.exit(seam_render.main())
