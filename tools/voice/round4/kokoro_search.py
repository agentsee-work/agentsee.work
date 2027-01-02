#!/usr/bin/env python3
"""Route C, first step (AGE-173, round four): which Kokoro voice or blend is nearest the chosen sound.

    ../../venv-voice/bin/python kokoro_search.py

Kokoro-82M is fully repeatable (no sampling: the same text gives the same samples), so it is the fallback.
Every man's voice it has (British and American), and blends of the British men with a woman's voice, say
seam A's close (the words the chosen voice says, so the formants can be compared fairly) at round two's
speed. Each is then measured twice: as it is, and moved as the chosen voice was (4.5 st, 12%). Nearness to
the chosen voice's close: the speaker-embedding cosine (embed.py), median pitch, formant spacing.

Writes work/kokoro/<name>[-moved]__A1-close.wav and kokoro_search.json, nearest first."""

import json
import sys

import numpy as np
import parselmouth
import soundfile as sf
from r4lib import CHOSEN, HERE, PCT, R3_STEMS, SEMIS, WORK, level, to_level

import embed
import r2lib
from m3 import formants
from make_shifted import CEIL, FLOOR, fit, praat
from measure_voices import one as measure_sound

OUT = WORK / "kokoro"
MEN = [
    "bm_george",
    "bm_lewis",
    "bm_daniel",
    "bm_fable",
    "am_adam",
    "am_michael",
    "am_eric",
    "am_liam",
    "am_onyx",
    "am_puck",
    "am_echo",
    "am_fenrir",
]
WOMEN = ["bf_emma", "bf_isabella", "bf_alice", "bf_lily"]


def moved(y, sr):
    f = (
        parselmouth.Sound(y.astype(np.float64), sampling_frequency=sr)
        .to_pitch(pitch_floor=FLOOR, pitch_ceiling=CEIL)
        .selected_array["frequency"]
    )
    z = fit(praat(y, sr, SEMIS, PCT, float(np.median(f[f > 0]))), len(y))
    return to_level(z, sr)[0]


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    text = json.loads((HERE.parent / "lines.json").read_text())["seams"]["A"]["close"]
    k = r2lib.kokoro()
    have = set(k.get_voices())
    cands = {v: v for v in MEN if v in have}
    for m in ("bm_george", "bm_lewis", "bm_daniel", "bm_fable"):
        for w in WOMEN:
            for share in (0.7, 0.5):
                if m in have and w in have:
                    cands[f"{m}+{w}-{share}"] = (m, w, share)
    ref_path = R3_STEMS / CHOSEN / "A1-close" / "dry.wav"
    ref_e, ref_s, ref_f = embed.wespeaker(ref_path), measure_sound(ref_path, len(text.split())), formants(ref_path)
    rows = []
    for name, v in cands.items():
        style = (
            v
            if isinstance(v, str)
            else (k.get_voice_style(v[0]) * v[2] + k.get_voice_style(v[1]) * (1 - v[2])).astype(np.float32)
        )
        lang = "en-us" if name.startswith("am_") else "en-gb"
        samples, sr = k.create(r2lib.spoken(text), voice=style, speed=0.9, lang=lang, **r2lib.PAUSE)
        raw = OUT / f"_{name}.wav"
        sf.write(raw, samples, sr, subtype="PCM_16")
        dry = OUT / f"{name}__A1-close.wav"
        level(raw, dry)
        raw.unlink()
        y, ysr = sf.read(dry, dtype="float32")
        mv = OUT / f"{name}-moved__A1-close.wav"
        sf.write(mv, moved(y, ysr), ysr, subtype="PCM_16")
        for how, p in (("as it is", dry), ("moved", mv)):
            s, f = measure_sound(p, len(text.split())), formants(p)
            rows.append(dict(name=name, how=how, cosine=embed.cos(embed.wespeaker(p), ref_e), f0_hz=s["pitch_hz"], f0_sd_st=s["pitch_sd_semitones"], dF=f["dF"],
                             pitch_st=round(12 * np.log2(s["pitch_hz"] / ref_s["pitch_hz"]), 2), formant_hz=f["dF"] - ref_f["dF"], seconds=s["seconds"]))  # fmt: skip
        print(name, rows[-2]["cosine"], rows[-1]["cosine"], flush=True)
    rows.sort(key=lambda r: -r["cosine"])
    (HERE / "kokoro_search.json").write_text(
        json.dumps(
            dict(chosen=dict(f0_hz=ref_s["pitch_hz"], f0_sd_st=ref_s["pitch_sd_semitones"], dF=ref_f["dF"]), rows=rows),
            indent=1,
        )
        + "\n"
    )
    for r in rows[:12]:
        print(r)
    return 0


if __name__ == "__main__":
    np.seterr(all="ignore")
    sys.exit(main())
