#!/usr/bin/env python3
"""Round three's described voices (AGE-173): Qwen3-TTS VoiceDesign on the local GPU, asked from the
other side. Round two asked for "neither male nor female" three times and got a man's pitch each time,
so these descriptions ask for a woman with a low, dark contralto, or name no gender at all and describe
pitch and timbre. The delivery asked for is round two's: a dry, unhurried, level British narrator.

    HF_HOME=../models/hf ../../venv-voice/bin/python make_described3.py --seed 5 name [name ...]

Several descriptions are spoken in ONE batch (one seed for the batch; what came out of a description
depends on the seed AND on which others were in the batch with it, so both are recorded). As in round
two, each is the close and the opening in one generation, cut between the last word of the close and
the first of the opening where the recogniser found them. Raw sound is written before anything is
measured, and described3.json after every voice, so a run that is stopped loses nothing finished.
Nothing leaves the machine."""

import argparse
import json
import math
import sys
import time

import numpy as np
import r3lib
import soundfile as sf
from r3lib import HERE, STEMS, TAGS, WORK, level, texts, to16k
from scipy.signal import resample_poly

from check_voices import place  # noqa: E402
from make_bases import compare, listen  # noqa: E402
from measure_voices import one as measure_sound  # noqa: E402

assert r3lib.STEMS == STEMS and STEMS.parent == HERE

MODEL = "Qwen/Qwen3-TTS-12Hz-1.7B-VoiceDesign"
RAW = WORK / "raw"
HOLD = 1.5  # semitones between the halves' median pitch, as round two

D = {
    # a woman, low and dark, in several wordings and ages
    "contralto-radio": "A woman in her fifties with a low, dark contralto voice, British, Received Pronunciation. She reads like a "
    "late-night radio announcer: dry, unhurried, level, slightly husky, every word clear. No excitement and no sing-song.",
    "contralto-noir": "A British woman with a very low, smoky contralto voice, narrating an old detective film. Slow, dry and "
    "understated, deadpan, with the trace of a smile. Steady low pitch, Received Pronunciation.",
    "contralto-older": "An older British woman, around sixty, with a deep, husky voice worn low by years of late nights. Calm, dry, "
    "unhurried narration, flat and level, with precise consonants.",
    "contralto-young": "A British woman in her thirties with an unusually deep, dark alto voice. Cool, deadpan and quiet, like the "
    "narrator of a film noir. Slow and even, low in pitch throughout, never bright or cheerful.",
    "contralto-phone": "A woman's voice, but deep: a husky British contralto that could be mistaken for a man's on the telephone. "
    "Late-night radio delivery, dry, slow, level and wry. Received Pronunciation.",
    "contralto-announcer": "Female, low-pitched, dark contralto voice. A middle-aged British continuity announcer at midnight: "
    "measured, dry, low-key, unhurried, clear diction, steady low pitch, no warmth laid on.",
    "detective-actress": "A tired private detective narrating late at night, played by a British actress with a deep, husky voice. "
    "Slow, dry and understated, with the trace of a smile. Low steady pitch, Received Pronunciation.",
    # no gender word at all: pitch and timbre only
    "alto-160": "A low alto voice, around 160 Hz, smoky and dry. British accent, Received Pronunciation. Unhurried, level, deadpan "
    "narration like late-night radio. Slightly husky, every word clear.",
    "alto-dark": "Speaker with a low-pitched alto voice, dark timbre, soft chest resonance and a slight husky breathiness. British "
    "English. Slow, calm, dry film-noir narration with a narrow pitch range.",
    "midpitch-smoke": "A voice pitched between 150 and 170 Hz, smoky, dry and quiet, with a dark tone. British, Received "
    "Pronunciation. A film-noir narrator late at night: slow, level, understated, precise.",
    # from the man's side, but light
    "tenor-light": "A light, soft, high tenor voice, smooth, pitch around 160 Hz, British. Dry, calm, unhurried narration like an "
    "old detective film, level and precise, slightly husky.",
    "countertenor": "A British countertenor speaking quietly: a high, soft, breathy voice with a dark, dry tone. Deadpan and "
    "unhurried like the narrator of a film noir, level pitch, every word clear.",
    # second wave, after seed 5: the light man's voice landed in the aim and the low woman's mostly over it
    "tenor-noir": "A soft, light tenor voice, pitch around 165 Hz, smooth but dry. British, Received Pronunciation. A film-noir "
    "narrator late at night: slow, deadpan, understated, level, slightly husky, every word clear.",
    "countertenor-husky": "A British countertenor with a husky, smoky speaking voice, soft and high for a man, dark in tone. "
    "Late-night radio narration: dry, slow, level and wry, every word clear.",
    "contralto-deepest": "An elderly British woman with an exceptionally deep, gravelly voice, almost a baritone, worn by decades "
    "of smoking. Dry, slow, level film-noir narration, deadpan and precise.",
    "meet-160": "A voice that sits exactly where a deep woman's voice and a light man's voice meet, pitch about 160 Hz. Soft, "
    "smoky and dry. British, Received Pronunciation. Unhurried film-noir narration, level and precise.",
}


def save(report):
    (HERE / "described3.json").write_text(json.dumps(report, indent=1) + "\n")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seed", type=int, required=True)
    ap.add_argument("names", nargs="+")
    a = ap.parse_args()
    import torch
    from qwen_tts import Qwen3TTSModel

    RAW.mkdir(parents=True, exist_ok=True)
    path = HERE / "described3.json"
    report = json.loads(path.read_text()) if path.exists() else {}
    t = texts()
    close, opening = t["A1-close"], t["A2-open"]
    script = close.split() + opening.split()
    n_close = len(close.split())

    t0 = time.time()
    model = Qwen3TTSModel.from_pretrained(MODEL, device_map="cuda:0", dtype=torch.float16)
    print(f"model loaded in {time.time() - t0:.0f}s", flush=True)
    torch.manual_seed(a.seed)
    t0 = time.time()
    wavs, sr = model.generate_voice_design(
        text=[f"{close}\n\n...\n\n{opening}"] * len(a.names),
        instruct=[D[n] for n in a.names],
        language=["English"] * len(a.names),
        max_new_tokens=900,
    )
    took = time.time() - t0
    print(f"{len(a.names)} voices generated in {took:.0f}s", flush=True)
    raws = []
    for name, w in zip(a.names, wavs, strict=True):
        x = np.asarray(w, dtype=np.float32)
        p = RAW / f"r3-{name}-s{a.seed}__both.wav"
        sf.write(p, x, sr, subtype="PCM_16")
        raws.append((name, x))
    del model
    torch.cuda.empty_cache()

    for name, x in raws:
        key = f"{name}-s{a.seed}"
        rec = dict(instruct=D[name], seed=a.seed, batch=a.names, batch_seconds=round(took), halves={})
        try:
            x16 = resample_poly(x, 16000, sr).astype(np.float32) if sr != 16000 else x
            placed = place(script, listen(x16))
            cut_t = (placed[n_close - 1]["t1"] + placed[n_close]["t0"]) / 2
            gap = placed[n_close]["t0"] - placed[n_close - 1]["t1"]
            cut = int(cut_t * sr)
            rec.update(cut_at=round(cut_t, 2), gap=round(gap, 2), whole_seconds=round(len(x) / sr, 2))
            ok = gap >= 0.25 and not placed[n_close - 1].get("guessed") and not placed[n_close].get("guessed")
            rec["cut_found"] = bool(ok)
            for tag, part in zip(TAGS, (x[:cut], x[cut:]), strict=True):
                d = STEMS / key / tag
                d.mkdir(parents=True, exist_ok=True)
                raw = RAW / f"r3-{key}__{tag}.wav"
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
            rec["holds"] = bool(
                ok and rec["pitch_moves_semitones"] is not None and rec["pitch_moves_semitones"] <= HOLD
            )
            print(f"  {key:<26} pitch {p[0]} -> {p[1]} Hz ({rec['pitch_moves_semitones']} st)  "
                  f"{rec['halves']['A1-close']['seconds']}s / {rec['halves']['A2-open']['seconds']}s  gap {rec['gap']}s  "
                  f"wrong {[h['words_wrong'] for h in rec['halves'].values()]}  {'holds' if rec['holds'] else 'does not hold'}", flush=True)  # fmt: skip
        except Exception as err:  # one voice that cannot be cut or measured must not lose the others
            rec["error"] = f"{type(err).__name__}: {err}"
            rec["holds"] = False
            print(f"  {key:<26} FAILED {rec['error']}", flush=True)
        report = json.loads(path.read_text()) if path.exists() else {}
        report[key] = rec
        save(report)
    return 0


if __name__ == "__main__":
    np.seterr(all="ignore")
    sys.exit(main())
