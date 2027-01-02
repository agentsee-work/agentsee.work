#!/usr/bin/env python3
"""Round three's own described voices, moved (AGE-173): the third route. A described voice that came out
with the right pitch but a woman's formants has its formants lowered; one with a woman's formants and a
low pitch has its pitch raised a little as well. The same tool as make_shifted.py (Praat's "Change
gender"), on sources under round3/stems/ instead of round two's.

    ../../venv-voice/bin/python make_moved.py

MOVES says what is moved and by how much; the numbers were chosen from the measurements of each source
(measured.json) to bring it to about 150 to 165 Hz and half way between this machine's men and women.
Writes stems/<name>/<line>/dry.wav (+ the source's words.json: length is kept) and moved.json.
Names: tenor-light-s5-up0-fdn8 is tenor-light-s5 with the pitch left and the formants 8% down."""

import json
import shutil
import sys

import numpy as np
import parselmouth
import soundfile as sf
from make_shifted import CEIL, FLOOR, fit, praat
from r3lib import HERE, RATE, STEMS, TAGS, align_lag, to_level

MOVES = json.loads((HERE / "moves.json").read_text()) if (HERE / "moves.json").exists() else []


def label(src, semis, pct):
    return f"{src}-{'up' if semis >= 0 else 'dn'}{abs(semis):g}-f{'dn' if pct < 0 else ''}{abs(pct):g}"


def main():
    path = HERE / "moved.json"
    report = json.loads(path.read_text()) if path.exists() else {}
    for src, semis, pct in MOVES:
        name = label(src, semis, pct)
        if name in report:
            continue
        rec = dict(of=src, method="praat", semitones=semis, formants_pct=pct, halves={})
        for tag in TAGS:
            x, sr = sf.read(STEMS / src / tag / "dry.wav", dtype="float32")
            assert sr == RATE
            f = (
                parselmouth.Sound(x.astype(np.float64), sampling_frequency=sr)
                .to_pitch(pitch_floor=FLOOR, pitch_ceiling=CEIL)
                .selected_array["frequency"]
            )
            y = fit(praat(x, sr, semis, pct, float(np.median(f[f > 0]))), len(x))
            lag = align_lag(x, y, sr)
            if lag:
                y = fit(np.concatenate([np.zeros(max(0, -lag), dtype=np.float32), y[max(0, lag) :]]), len(x))
            y, m = to_level(y, sr)
            d = STEMS / name / tag
            d.mkdir(parents=True, exist_ok=True)
            sf.write(d / "dry.wav", y, sr, subtype="PCM_16")
            shutil.copyfile(STEMS / src / tag / "words.json", d / "words.json")
            rec["halves"][tag] = dict(moved_samples=int(lag), lag_after=int(align_lag(x, y, sr)), **m)
        report[name] = rec
        print(
            f"  {name:<36} "
            + "  ".join(
                f"{t}: moved {h['moved_samples']:+d} {h['lufs']:.1f} LUFS {h['tp']:.1f} dBTP"
                for t, h in rec["halves"].items()
            ),
            flush=True,
        )
        path.write_text(json.dumps(report, indent=1) + "\n")
    return 0


if __name__ == "__main__":
    np.seterr(all="ignore")
    sys.exit(main())
