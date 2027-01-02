#!/usr/bin/env python3
"""../seam_render.py for Seymour's fixed voice (AGE-173, round four). seam_render.py itself is not changed:
this loads round four's library in the place of round two's and then runs it as it is, with one change to
what is drawn: the card's label reads "SEYMOUR · THE SHOW'S EYE" and no longer "· GENERATED VOICE".

    cd build/seymour-voice
    SEAM_LINES=<file> SEAM_RENDERS=renders ../venv-voice/bin/python round4/seam_render4.py spoken \\
        --seam D --name R4-x --setting '<voice under round4/stems> · carrier E2+B2 soft · wet 0.20 · lens off'

say.py runs this; there is seldom a reason to run it by hand. From the environment:

    SEAM_LINES=<file>     the seams' words and the eye's plan come from this file instead of ../lines.json:
                          {"seams": {KEY: {"close": ..., "open": ..., "plan": {"close": [...], "open": [...]},
                          "part": {"close": "Part 1 of 2", "open": "Part 2 of 2"}}}}
    SEAM_RENDERS=<dir>    the pieces (and films) go here instead of round4/renders/
    SEAM_EPISODE=<ep>     the episode whose episode.json gives the guest's eye (default ep11); read only
    SEAM_PIECE_ONLY=1     stop once the seam piece is written (card.mp4, sound.wav, voice.wav, cues.json,
                          captions.vtt), without the test film of the episode around it; needs --only,
                          and seam.json is then written by the caller (say.py)
"""

import json
import os
import pathlib
import sys

import r4lib  # first: `import r2lib` inside seam_render.py finds the module this has repointed
import seamlib

seamlib.RENDERS = (
    pathlib.Path(os.environ["SEAM_RENDERS"]).resolve() if os.environ.get("SEAM_RENDERS") else r4lib.HERE / "renders"
)
r2lib = r4lib.r3lib.r2lib
_parse = r2lib.parse


def parse(setting):
    s = _parse(setting)
    if not (r4lib.STEMS / s["base"]).is_dir():
        raise SystemExit(f"{s['base']!r} is not a round-four voice (nothing at round4/stems/{s['base']}).")
    return s


r2lib.parse = parse
assert sys.modules["r2lib"] is r2lib

import seam_render  # noqa: E402

assert seam_render.RENDERS == seamlib.RENDERS and seam_render.WORK == r4lib.WORK

# The card says who is speaking. That the voice is generated is told to the guest elsewhere and is kept in
# seam.json ("generated": true); the listener's card does not say it.
_card = seam_render.card_background
GENERATED = " &nbsp;·&nbsp; generated voice"


def card_background(label, part, tmp):
    assert GENERATED in label or "generated" not in label.lower()
    return _card(label.replace(GENERATED, ""), part, tmp)


seam_render.card_background = card_background

if os.environ.get("SEAM_EPISODE"):
    seam_render.EP = seam_render.ROOT / "build" / "episodes" / os.environ["SEAM_EPISODE"]

if os.environ.get("SEAM_LINES"):
    _lines = json.loads(pathlib.Path(os.environ["SEAM_LINES"]).read_text(encoding="utf-8"))
    seam_render.lines = lambda: _lines
    for key, seam in _lines["seams"].items():
        for n, half in ((1, "close"), (2, "open")):
            if half in seam.get("plan", {}):
                seam_render.PART[f"{key}{n}-{half}"] = seam.get("part", {}).get(half, f"Part {n} of 2")
                seam_render.PLAN[f"{key}{n}-{half}"] = seam["plan"][half]


# A Chrome launch now and then never returns (seen once here: one of some 400 launches sat for six minutes
# and held the whole render). eyeanim's call has no time limit, so one is given to it here: a launch is
# stopped after 90 s, and seam_render's shot() then finds no picture and asks again, as it already does.
import subprocess  # noqa: E402

_run = subprocess.run


def run(cmd, *args, **kw):
    if isinstance(cmd, (list, tuple)) and cmd and cmd[0] == "google-chrome" and "timeout" not in kw:
        try:
            return _run(cmd, *args, timeout=90, **{k: v for k, v in kw.items() if k != "check"})
        except subprocess.TimeoutExpired:
            print("  a Chrome launch did not return in 90 s; asked again", file=sys.stderr)
            return subprocess.CompletedProcess(cmd, 1)
    return _run(cmd, *args, **kw)


subprocess.run = run


class PieceDone(Exception):
    pass


if os.environ.get("SEAM_PIECE_ONLY"):
    _vtt = seam_render.vtt

    def vtt(*args, **kw):  # the last thing written to the piece's folder before the test film is begun
        _vtt(*args, **kw)
        raise PieceDone

    seam_render.vtt = vtt

if __name__ == "__main__":
    if os.environ.get("SEAM_PIECE_ONLY") and "--only" not in sys.argv:
        raise SystemExit("SEAM_PIECE_ONLY needs --only close|open")
    try:
        sys.exit(seam_render.main())
    except PieceDone:
        sys.exit(0)
