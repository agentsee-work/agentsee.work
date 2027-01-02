#!/usr/bin/env python3
"""Every raw take in work/raw/ as a stem (AGE-173, round four).

    HF_HOME=../models/hf ../../venv-voice/bin/python make_stems4.py

work/raw/<voice>__<tag>.wav -> stems/<voice>/<tag>/dry.wav + words.json. A voice whose name has "-orig" in
it was cloned from the unmoved reference (or is an unmoved Kokoro voice, "kokoro-...-orig"): it is kept as
made under stems/<voice>-asmade/ and moved (4.5 st, 12%) into stems/<voice>/. Writes stems.json. A stem
that is there is not made again."""

import functools
import json
import sys

import numpy as np
import soundfile as sf
from r4lib import CHOSEN, HERE, R3_STEMS, STEMS, TEXTS, WORK

import voicelib


PINNED = ("icl-orig-t6", "icl-orig", "xv-orig")


@functools.cache
def pin_hz():
    """The chosen voice's own median pitch, as Praat reads it over both of its lines together."""
    x = np.concatenate(
        [sf.read(R3_STEMS / CHOSEN / t / "dry.wav", dtype="float32")[0] for t in ("A1-close", "A2-open")]
    )
    return round(voicelib.praat_median(x), 1)


def main():
    path = HERE / "stems.json"
    report = json.loads(path.read_text()) if path.exists() else {}
    todo = []
    for raw in sorted((WORK / "raw").glob("*__*.wav")):
        voice, tag = raw.stem.split("__")
        todo.append((raw, voice, tag, None))
        route, seed = voice.rsplit("-s", 1)
        if route in PINNED:  # the same takes again, moved to one fixed median pitch: "<route>-pin-s<seed>"
            todo.append((raw, f"{route}-pin-s{seed}", tag, pin_hz()))
    for raw, voice, tag, pin in todo:
        if (STEMS / voice / tag / "dry.wav").exists() and tag in report.get(voice, {}):
            continue
        moved = "-orig" in voice
        rec = voicelib.stem(raw, TEXTS[tag], STEMS / voice / tag, moved, STEMS / f"{voice}-asmade" / tag, pin_hz=pin)
        rec["pinned_to_hz"] = pin
        report.setdefault(voice, {})[tag] = rec
        path.write_text(json.dumps(report, indent=1) + "\n")
        print(
            voice,
            tag,
            rec["seconds"],
            "wrong",
            rec["words_wrong"],
            rec["names_heard_as"],
            "guessed",
            rec["words_timed_by_guess"],
            flush=True,
        )
    return 0


if __name__ == "__main__":
    np.seterr(all="ignore")
    sys.exit(main())
