#!/usr/bin/env python3
"""Route C (AGE-173, round four), for comparison only: the Kokoro blend nearest the chosen sound
(kokoro_search.json: bm_lewis 0.7 + bf_lily 0.3, moved as the chosen voice was) says the three texts.

    ../../venv-voice/bin/python make_kokoro.py

Kokoro does not sample, so "two seeds" are two runs: work/raw/kokoro-orig-s1__<tag>.wav and ...-s2...,
and it prints whether the two are the same samples. "-orig" in the name: make_stems4.py moves it after."""

import sys

import numpy as np
import soundfile as sf
from r4lib import TEXTS, WORK

import r2lib

BLEND = ("bm_lewis", "bf_lily", 0.7)


def main():
    k = r2lib.kokoro()
    style = (k.get_voice_style(BLEND[0]) * BLEND[2] + k.get_voice_style(BLEND[1]) * (1 - BLEND[2])).astype(np.float32)
    (WORK / "raw").mkdir(parents=True, exist_ok=True)
    for tag, text in TEXTS.items():
        runs = []
        for run in (1, 2):
            samples, sr = k.create(r2lib.spoken(text), voice=style, speed=0.9, lang="en-gb", **r2lib.PAUSE)
            sf.write(WORK / "raw" / f"kokoro-orig-s{run}__{tag}.wav", samples, sr, subtype="PCM_16")
            runs.append(samples)
        same = len(runs[0]) == len(runs[1]) and bool(np.array_equal(runs[0], runs[1]))
        print(
            tag,
            f"{len(samples) / sr:.1f}s",
            "two runs identical:",
            same,
            "max difference",
            float(np.abs(runs[0][: len(runs[1])] - runs[1][: len(runs[0])]).max()),
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
