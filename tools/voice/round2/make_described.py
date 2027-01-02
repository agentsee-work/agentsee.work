#!/usr/bin/env python3
"""Round two's described voices (AGE-173): Qwen3-TTS VoiceDesign (Apache-2.0) on the GPU, given a
sentence describing the speaker and no recording of anyone. Aimed where James pointed: androgynous,
dry, a noir narrator, unhurried, British. The words stay seam A's.

    HF_HOME=../models/hf ../../venv-voice/bin/python make_described.py [name ...]

Both lines are spoken in ONE generation and cut between the last word of the close and the first
of the opening (found by the recogniser, not by guessing at a pause). A voice is KEPT only if its
pitch holds between the two halves (medians within 1.5 semitones) and the recogniser loses no
ordinary word; otherwise the next seed is tried, two in all (a generation takes about five minutes). The words go to
this model as written: the respellings in lines.json are for espeak-ng's phonemes, which it does not use, and
the first try with them came out as "at test station". Kept voices become bases like the
Kokoro ones: stems/<name>/<line>/dry.wav and words.json. Everything tried is in described.json."""

import json
import math
import sys

import numpy as np
import soundfile as sf
import torch
from make_bases import compare, listen
from r2lib import HERE, STEMS, TAGS, WORK, level, texts, to16k
from scipy.signal import resample_poly

sys.path.insert(0, str(HERE.parent))
from check_voices import place  # noqa: E402
from measure_voices import one as measure_sound  # noqa: E402

MODEL = "Qwen/Qwen3-TTS-12Hz-1.7B-VoiceDesign"
RAW = WORK / "raw"
HOLD = 1.5  # semitones between the halves' median pitch

D = {
    "noir-narrator": "An androgynous British narrator, neither clearly male nor female, mid-pitched. Dry, low-key and "
    "unhurried, like the voice-over of an old detective film. Calm, level, slightly husky, every word clear.",
    "noir-husky": "A husky, low British voice of indeterminate gender: a tired private detective narrating late at night. "
    "Slow, dry and understated, with the trace of a smile. Received Pronunciation, steady pitch.",
    "noir-cool": "A cool, even, androgynous British voice, between a contralto and a light tenor. Deadpan and precise, "
    "speaking slowly and quietly like the narrator of a film noir. No excitement and no sing-song.",
}
SEEDS = (5, 19)


def main():
    only = sys.argv[1:]
    from qwen_tts import Qwen3TTSModel

    model = Qwen3TTSModel.from_pretrained(MODEL, device_map="cuda:0", dtype=torch.float16)
    RAW.mkdir(parents=True, exist_ok=True)
    path = HERE / "described.json"
    report = json.loads(path.read_text()) if path.exists() else {}
    t = texts()
    close, opening = t["A1-close"], t["A2-open"]
    script = close.split() + opening.split()
    n_close = len(close.split())
    for name, instruct in D.items():
        if only and name not in only:
            continue
        for seed in SEEDS:
            torch.manual_seed(seed)
            wavs, sr = model.generate_voice_design(
                text=f"{close}\n\n...\n\n{opening}", instruct=instruct, language="English"
            )
            x = np.asarray(wavs[0], dtype=np.float32)
            x16 = resample_poly(x, 16000, sr).astype(np.float32) if sr != 16000 else x
            placed = place(script, listen(x16))
            cut_t = (placed[n_close - 1]["t1"] + placed[n_close]["t0"]) / 2
            gap = placed[n_close]["t0"] - placed[n_close - 1]["t1"]
            cut = int(cut_t * sr)
            rec = dict(instruct=instruct, seed=seed, cut_at=round(cut_t, 2), gap=round(gap, 2), halves={})
            ok = gap >= 0.25 and not placed[n_close - 1].get("guessed") and not placed[n_close].get("guessed")
            for tag, part in zip(TAGS, (x[:cut], x[cut:]), strict=True):
                d = STEMS / name / tag
                d.mkdir(parents=True, exist_ok=True)
                raw = RAW / f"r2-{name}-s{seed}__{tag}.wav"
                sf.write(raw, part, sr, subtype="PCM_16")
                m = level(raw, d / "dry.wav")
                y, ysr = sf.read(d / "dry.wav", dtype="float32")
                heard = listen(to16k(y, ysr))
                wrong, names = compare(t[tag].split(), heard)
                (d / "words.json").write_text(json.dumps(place(t[tag].split(), heard), indent=0) + "\n")
                s = measure_sound(d / "dry.wav", len(t[tag].split()))
                rec["halves"][tag] = {**m, **s, "words_wrong": wrong, "names_heard_as": names}
                ok = ok and not wrong
            p = [rec["halves"][tag]["pitch_hz"] for tag in TAGS]
            rec["pitch_moves_semitones"] = round(abs(12 * math.log2(p[1] / p[0])), 2) if all(p) else None
            rec["kept"] = bool(ok and rec["pitch_moves_semitones"] is not None and rec["pitch_moves_semitones"] <= HOLD)
            report[f"{name} seed {seed}"] = rec
            path.write_text(json.dumps(report, indent=1) + "\n")
            print(f"  {name:<14} seed {seed:<3} pitch {p[0]} → {p[1]} Hz ({rec['pitch_moves_semitones']} st)  "
                  f"{rec['halves']['A1-close']['seconds']}s / {rec['halves']['A2-open']['seconds']}s  cut {rec['cut_at']}s gap {rec['gap']}s  "
                  f"wrong {[h['words_wrong'] for h in rec['halves'].values()]}  {'KEPT' if rec['kept'] else 'rejected'}", flush=True)  # fmt: skip
            if rec["kept"]:
                break
        else:
            for tag in TAGS:  # nothing held: leave no stems behind under this name
                for f in (STEMS / name / tag).glob("*"):
                    f.unlink()
                (STEMS / name / tag).rmdir()
            (STEMS / name).rmdir()
    return 0


if __name__ == "__main__":
    np.seterr(all="ignore")
    sys.exit(main())
