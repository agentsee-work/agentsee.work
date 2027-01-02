#!/usr/bin/env python3
"""Takes of the confirmed words in noir-cool's voice (AGE-173, round three). James chose
"noir-cool-up4.5-f12 · carrier E2+B2 soft · wet 0.20 · lens off", but that voice speaks seam A, and a
described voice cannot be made to say other words without being made again. So the words he confirmed
(takes_lines.json) are spoken with noir-cool's exact description, once per seed, the first being the seed
that made noir-cool (19); each is the close and the opening in one generation, cut at the pause where the
recogniser finds it, as round two did. Each take is then moved exactly as the chosen voice was (4.5
semitones up, formants 12% up, Praat, make_shifted.py's own code).

    HF_HOME=../models/hf ../../venv-voice/bin/python make_takes.py 19 5 7 ...

Writes stems/take<seed>-asmade/<line>/ (as the model gave it) and stems/take<seed>/<line>/ (moved), each
with dry.wav and words.json, and takes.json. Raw sound is written before anything is measured."""

import json
import math
import shutil
import sys
import time

import numpy as np
import parselmouth
import soundfile as sf
from make_shifted import CEIL, FLOOR, fit, praat
from r3lib import HERE, RATE, ROUND2, STEMS, WORK, align_lag, level, to16k, to_level
from scipy.signal import resample_poly

from check_voices import place  # noqa: E402
from make_bases import compare, listen  # noqa: E402
from measure_voices import one as measure_sound  # noqa: E402

MODEL = "Qwen/Qwen3-TTS-12Hz-1.7B-VoiceDesign"
RAW = WORK / "raw"
LINE_TAGS = ("D1-close", "D2-open")
SEMIS, PCT = 4.5, 12


def texts():
    seam = json.loads((HERE / "takes_lines.json").read_text())["seams"]["D"]
    return {"D1-close": seam["close"], "D2-open": seam["open"]}


def main():
    seeds = [int(s) for s in sys.argv[1:]]
    import torch
    from qwen_tts import Qwen3TTSModel

    instruct = json.loads((ROUND2 / "described.json").read_text())["noir-cool seed 19"]["instruct"]
    RAW.mkdir(parents=True, exist_ok=True)
    path = HERE / "takes.json"
    t = texts()
    close, opening = t["D1-close"], t["D2-open"]
    script = close.split() + opening.split()
    n_close = len(close.split())
    model = Qwen3TTSModel.from_pretrained(MODEL, device_map="cuda:0", dtype=torch.float16)
    raws = []
    for seed in seeds:
        t0 = time.time()
        torch.manual_seed(seed)  # one voice a call, as round two made noir-cool
        wavs, sr = model.generate_voice_design(
            text=f"{close}\n\n...\n\n{opening}", instruct=instruct, language="English", max_new_tokens=900
        )
        x = np.asarray(wavs[0], dtype=np.float32)
        sf.write(RAW / f"r3-take{seed}__both.wav", x, sr, subtype="PCM_16")
        raws.append((seed, x, sr))
        print(f"seed {seed}: {len(x) / sr:.1f}s of sound in {time.time() - t0:.0f}s", flush=True)
    del model
    torch.cuda.empty_cache()

    for seed, x, sr in raws:
        rec = dict(instruct=instruct, seed=seed, whole_seconds=round(len(x) / sr, 2), halves={})
        try:
            x16 = resample_poly(x, 16000, sr).astype(np.float32) if sr != 16000 else x
            placed = place(script, listen(x16))
            cut_t = (placed[n_close - 1]["t1"] + placed[n_close]["t0"]) / 2
            gap = placed[n_close]["t0"] - placed[n_close - 1]["t1"]
            cut = int(cut_t * sr)
            rec.update(cut_at=round(cut_t, 2), gap=round(gap, 2))
            rec["cut_found"] = bool(
                gap >= 0.25 and not placed[n_close - 1].get("guessed") and not placed[n_close].get("guessed")
            )
            for tag, part in zip(LINE_TAGS, (x[:cut], x[cut:]), strict=True):
                d = STEMS / f"take{seed}-asmade" / tag
                d.mkdir(parents=True, exist_ok=True)
                raw = RAW / f"r3-take{seed}__{tag}.wav"
                sf.write(raw, part, sr, subtype="PCM_16")
                m = level(raw, d / "dry.wav")
                y, ysr = sf.read(d / "dry.wav", dtype="float32")
                heard = listen(to16k(y, ysr))
                wrong, names = compare(t[tag].split(), heard)
                words = place(t[tag].split(), heard)
                (d / "words.json").write_text(json.dumps(words, indent=0) + "\n")
                s = measure_sound(d / "dry.wav", len(t[tag].split()))
                # moved exactly as the chosen voice was: make_shifted.py's praat(), fit, back in time, to level
                f = (
                    parselmouth.Sound(y.astype(np.float64), sampling_frequency=ysr)
                    .to_pitch(pitch_floor=FLOOR, pitch_ceiling=CEIL)
                    .selected_array["frequency"]
                )
                z = fit(praat(y, ysr, SEMIS, PCT, float(np.median(f[f > 0]))), len(y))
                lag = align_lag(y, z, ysr)
                if lag:
                    z = fit(np.concatenate([np.zeros(max(0, -lag), dtype=np.float32), z[max(0, lag) :]]), len(y))
                z, zm = to_level(z, ysr)
                md = STEMS / f"take{seed}" / tag
                md.mkdir(parents=True, exist_ok=True)
                assert ysr == RATE
                sf.write(md / "dry.wav", z, ysr, subtype="PCM_16")
                shutil.copyfile(d / "words.json", md / "words.json")
                rec["halves"][tag] = {**m, **s, "words_wrong": wrong, "names_heard_as": names, "words_timed_by_guess": sum(1 for w in words if w.get("guessed")),
                                      "moved": dict(moved_samples=int(lag), **zm)}  # fmt: skip
            p = [rec["halves"][tag]["pitch_hz"] for tag in LINE_TAGS]
            rec["pitch_moves_semitones"] = round(abs(12 * math.log2(p[1] / p[0])), 2)
            print(f"  take{seed:<4} as made {p[0]} -> {p[1]} Hz ({rec['pitch_moves_semitones']} st)  "
                  f"{rec['halves']['D1-close']['seconds']}s / {rec['halves']['D2-open']['seconds']}s  gap {rec['gap']}s  "
                  f"wrong {[h['words_wrong'] for h in rec['halves'].values()]} names {[h['names_heard_as'] for h in rec['halves'].values()]}", flush=True)  # fmt: skip
        except Exception as err:
            rec["error"] = f"{type(err).__name__}: {err}"
            print(f"  take{seed} FAILED {rec['error']}", flush=True)
        report = json.loads(path.read_text()) if path.exists() else {}
        report[f"take{seed}"] = rec
        path.write_text(json.dumps(report, indent=1) + "\n")
    return 0


if __name__ == "__main__":
    np.seterr(all="ignore")
    sys.exit(main())
