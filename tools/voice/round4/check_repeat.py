#!/usr/bin/env python3
"""say.py run again on one text: is it the same piece? Writes check/repeat.json.

  ../../venv-voice/bin/python check_repeat.py

the_model_twice   work/say/repeat-a...wav and repeat-b...wav: the model said the text twice with the same
                  seed, in two processes (before said/ existed): what it gave, before anything was done to it
kept              renders/repeat-c and repeat-d: two runs of say.py that both read the kept take from said/"""

import json
import pathlib
import sys

import numpy as np
import soundfile as sf

HERE = pathlib.Path(__file__).resolve().parent


def pair(m, n):
    a, b = (HERE / "renders" / f"repeat-{k}" / "S2-open" for k in (m, n))
    x, sr = sf.read(a / "sound.wav", dtype="float32")
    y, _ = sf.read(b / "sound.wav", dtype="float32")
    ca, cb = (json.loads((p / "cues.json").read_text()) for p in (a, b))
    sa, sb = (json.loads((p / "seam.json").read_text())["seymour"]["kept"] for p in (a, b))
    k = min(len(x), len(y))
    d = x[:k] - y[:k]
    return dict(seeds=[sa["seed"], sb["seed"]], samples=[len(x), len(y)], sound_bit_for_bit=bool(len(x) == len(y) and np.array_equal(x, y)),
                difference_against_the_sound_db=round(float(10 * np.log10((d**2).mean() / (x[:k] ** 2).mean() + 1e-20)), 1),
                correlation=round(float(np.corrcoef(x[:k, 0], y[:k, 0])[0, 1]), 6),
                cues_identical=ca == cb, largest_cue_time_difference_s=round(max(max(abs(p["t0"] - q["t0"]), abs(p["t1"] - q["t1"])) for p, q in zip(ca, cb, strict=True)), 3),
                cosine_against_chosen=[sa["cosine_against_chosen"], sb["cosine_against_chosen"]], f0_hz=[sa["f0_hz"], sb["f0_hz"]])  # fmt: skip


def main():
    x, _ = sf.read(HERE / "work" / "say" / "repeat-a__S2-open-s1.wav", dtype="float32")
    y, _ = sf.read(HERE / "work" / "say" / "repeat-b__S2-open-s1.wav", dtype="float32")
    twice = dict(samples=[len(x), len(y)], bit_for_bit=bool(len(x) == len(y) and np.array_equal(x, y)), largest_difference=round(float(np.abs(x - y).max()), 5),
                 difference_against_the_sound_db=round(float(10 * np.log10(((x - y) ** 2).mean() / (x**2).mean())), 1)) if len(x) == len(y) else dict(samples=[len(x), len(y)])  # fmt: skip
    res = dict(the_model_twice=twice, kept=pair("c", "d"))
    (HERE / "check" / "repeat.json").write_text(json.dumps(res, indent=1) + "\n")
    print(json.dumps(res, indent=1))
    return 0 if res["kept"]["sound_bit_for_bit"] and res["kept"]["cues_identical"] else 1


if __name__ == "__main__":
    sys.exit(main())
