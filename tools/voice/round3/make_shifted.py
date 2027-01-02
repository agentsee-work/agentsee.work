#!/usr/bin/env python3
"""Round two's noir voices, moved (AGE-173, round three): the three described voices James liked,
exactly as they were spoken, with the pitch raised and the formants (the resonances that say how long
the vocal tract is) raised separately and by less. Length and pauses are kept sample for sample, so the
original's word times still hold and the A/B button can switch at the same instant.

    ../../venv-voice/bin/python make_shifted.py

Two ways of doing it, so they can be compared by measurement and by ear:

  praat   Praat's "Change gender" (through praat-parselmouth): formants moved by resampling, pitch and
          length put right by overlap-add (PSOLA). Works on the waveform itself.
  world   the WORLD vocoder (pyworld): the voice is taken apart into pitch, spectral envelope and
          breathiness, the pitch multiplied, the envelope stretched along frequency, and put back together.

Writes stems/<name>/<line>/dry.wav (+ words.json copied from the original) and shifted.json.
Names: noir-narrator-up4.5-f12 is 4.5 semitones up with formants 12% up by praat; ...-w is WORLD's."""

import json
import shutil
import sys

import numpy as np
import parselmouth
import pyworld as pw
import soundfile as sf
from parselmouth.praat import call
from r3lib import HERE, ORIGINALS, R2_STEMS, RATE, STEMS, TAGS, align_lag, to_level

STEPS = ((1.5, 4), (3.0, 8), (4.5, 12), (6.0, 10), (7.5, 12), (6.0, 6))  # semitones up, formants % up
FLOOR, CEIL = 60.0, 420.0


def praat(x, sr, semis, formant_pct, median_hz):
    snd = parselmouth.Sound(x.astype(np.float64), sampling_frequency=sr)
    # formant ratio, new pitch median (Hz), pitch range factor (1: every pitch multiplied alike), duration factor
    out = call(snd, "Change gender", FLOOR, CEIL, 1 + formant_pct / 100, median_hz * 2 ** (semis / 12), 1.0, 1.0)
    return out.values[0].astype(np.float32)


def world(x, sr, semis, formant_pct):
    x64 = x.astype(np.float64)
    f0, t = pw.harvest(x64, sr, f0_floor=FLOOR, f0_ceil=CEIL, frame_period=5.0)
    sp = pw.cheaptrick(x64, f0, t, sr)
    ap = pw.d4c(x64, f0, t, sr)
    a = 1 + formant_pct / 100
    bins = np.arange(sp.shape[1])
    src = bins / a  # what is at frequency f comes from f / a: everything moves up by a
    sp2 = np.empty_like(sp)
    ap2 = np.empty_like(ap)
    for i in range(len(sp)):
        sp2[i] = np.exp(np.interp(src, bins, np.log(sp[i])))
        ap2[i] = np.interp(src, bins, ap[i])
    y = pw.synthesize(f0 * 2 ** (semis / 12), sp2, ap2, sr, frame_period=5.0)
    return y.astype(np.float32)


def fit(y, n):
    return np.concatenate([y, np.zeros(max(0, n - len(y)), dtype=np.float32)])[:n]


def main():
    report = {}
    for orig in ORIGINALS:
        # the original itself, copied so that it can be chosen and A/B'd in this round's mixer
        for tag in TAGS:
            d = STEMS / orig / tag
            d.mkdir(parents=True, exist_ok=True)
            for f in ("dry.wav", "words.json"):
                shutil.copyfile(R2_STEMS / orig / tag / f, d / f)
        for semis, pct in STEPS:
            for how in ("praat", "world"):
                name = f"{orig}-up{semis:g}-f{pct}" + ("-w" if how == "world" else "")
                rec = dict(of=orig, method=how, semitones=semis, formants_pct=pct, halves={})
                for tag in TAGS:
                    x, sr = sf.read(R2_STEMS / orig / tag / "dry.wav", dtype="float32")
                    assert sr == RATE
                    if how == "praat":
                        pitch = parselmouth.Sound(x.astype(np.float64), sampling_frequency=sr).to_pitch(
                            pitch_floor=FLOOR, pitch_ceiling=CEIL
                        )
                        f = pitch.selected_array["frequency"]
                        y = praat(x, sr, semis, pct, float(np.median(f[f > 0])))
                    else:
                        y = world(x, sr, semis, pct)
                    drift = len(y) - len(x)
                    y = fit(y, len(x))
                    lag = align_lag(x, y, sr)
                    if lag:  # bring it back into time with the original, as the lens is
                        y = fit(np.concatenate([np.zeros(max(0, -lag), dtype=np.float32), y[max(0, lag) :]]), len(x))
                    y, m = to_level(y, sr)
                    d = STEMS / name / tag
                    d.mkdir(parents=True, exist_ok=True)
                    sf.write(d / "dry.wav", y, sr, subtype="PCM_16")
                    shutil.copyfile(R2_STEMS / orig / tag / "words.json", d / "words.json")
                    rec["halves"][tag] = dict(
                        length_drift_samples=int(drift), moved_samples=int(lag), lag_after=int(align_lag(x, y, sr)), **m
                    )
                report[name] = rec
                print(f"  {name:<32} " + "  ".join(f"{t}: drift {h['length_drift_samples']:+d} moved {h['moved_samples']:+d} "
                      f"{h['lufs']:.1f} LUFS {h['tp']:.1f} dBTP" for t, h in rec["halves"].items()), flush=True)  # fmt: skip
                (HERE / "shifted.json").write_text(json.dumps(report, indent=1) + "\n")
    return 0


if __name__ == "__main__":
    np.seterr(all="ignore")
    sys.exit(main())
