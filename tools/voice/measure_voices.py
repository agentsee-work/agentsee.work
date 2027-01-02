#!/usr/bin/env python3
"""What can be said about how each voice sounds without hearing it (AGE-173).

For every file in voices/: the pitch it speaks at and how far it moves, how fast it speaks, how much of
the line is silence, and where its energy sits. Numbers, not taste: they tell a low voice from a high one
and a flat reading from a lively one, and nothing about whether it is pleasant. Writes voices/measured.json.

    ../venv-voice/bin/python measure_voices.py            every voice in the catalogue
    ../venv-voice/bin/python measure_voices.py 6 7        only ids that start with 6 or 7
"""

import json
import sys
import warnings

import librosa
import numpy as np

from seamlib import VOICES, lines

warnings.filterwarnings("ignore")


def one(path, words):
    y, sr = librosa.load(path, sr=16000, mono=True)
    f0, voiced, _ = librosa.pyin(y, fmin=55, fmax=420, sr=sr, frame_length=1024, hop_length=256)
    f = f0[voiced & ~np.isnan(f0)]
    rms = librosa.feature.rms(y=y, frame_length=1024, hop_length=256)[0]
    quiet = rms < (rms.max() * 10 ** (-35 / 20))
    cent = librosa.feature.spectral_centroid(y=y, sr=sr, n_fft=1024, hop_length=256)[0]
    secs = len(y) / sr
    out = {
        "seconds": round(secs, 2),
        "words_per_minute": round(words / secs * 60),
        "silence_share": round(float(quiet.mean()), 2),
        "brightness_hz": round(float(np.median(cent[~quiet]))),
        "voiced_share": round(float(len(f) / max(1, len(f0))), 2),
    }
    if len(f) > 20:
        semis = 12 * np.log2(f / np.median(f))
        lo, hi = np.percentile(semis, [5, 95])
        out.update(
            pitch_hz=round(float(np.median(f))),
            pitch_span_semitones=round(float(hi - lo), 1),
            pitch_sd_semitones=round(float(semis.std()), 1),
        )
    else:
        out.update(pitch_hz=None, pitch_span_semitones=None, pitch_sd_semitones=None)
    return out


def main():
    want = sys.argv[1:]
    cat = json.loads((VOICES / "catalog.json").read_text())
    path = VOICES / "measured.json"
    done = json.loads(path.read_text()) if path.exists() else {}
    seams = lines()["seams"]
    for vid, v in sorted(cat.items()):
        if want and not any(vid.startswith(w) for w in want):
            continue
        for tag, f in v["files"].items():
            text = seams[tag[0]]["close" if tag.endswith("close") else "open"]
            done[f["file"]] = m = one(VOICES / f["file"], len(text.split()))
            print(f"  {f['file']:52s} {m['pitch_hz']} Hz  span {m['pitch_span_semitones']} st  {m['words_per_minute']} wpm  "
                  f"silence {m['silence_share']:.2f}  bright {m['brightness_hz']} Hz", flush=True)  # fmt: skip
    path.write_text(json.dumps(dict(sorted(done.items())), indent=1) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
