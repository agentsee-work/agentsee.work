#!/usr/bin/env python3
"""Voices made from a written description, on this machine (AGE-173): nobody's voice, no
reference recording, nothing cloned. Qwen3-TTS VoiceDesign (Apache-2.0) on the GPU.

    HF_HOME=build/seymour-voice/models/hf build/venv-voice/bin/python build/seymour-voice/make_designed.py [id ...]

A described voice comes out a little different on every run, so a seam's close and opening are
spoken in ONE generation (close, a pause, opening) and cut apart afterwards at the silence: that
is the only way here to be sure both halves are the same voice. Writes the same files and
catalogue entries as make_voices.py."""

import json
import sys

import numpy as np
import soundfile as sf
import torch
from seamlib import VOICES, WORK, level, lines, spoken

RAW = WORK / "raw"
MODEL = "Qwen/Qwen3-TTS-12Hz-1.7B-VoiceDesign"
LICENCE = (
    "Qwen3-TTS-12Hz-1.7B-VoiceDesign, Apache-2.0 (weights and code, QwenLM/Qwen3-TTS). The voice is made from the "
    "description below; no recording of any person is given to it."
)

D = [
    dict(
        id="50",
        slug="designed-warm-plain",
        range="designed from a description: warm and plain",
        instruct="A calm, warm British man in his fifties with a gentle Southern English accent. Plain and unhurried, "
        "quietly amused, like a late-night radio announcer. Natural, conversational, no drama.",
        seed=11,
    ),
    dict(
        id="51",
        slug="designed-dry",
        range="designed from a description: dry",
        instruct="A dry, deadpan British voice with a Received Pronunciation accent. Mid-pitched, precise and level, "
        "with understated wit. Measured pace, matter-of-fact, never excited.",
        seed=23,
    ),
    dict(
        id="52",
        slug="designed-character",
        range="designed from a description: a character, not a person",
        instruct="A small, curious, gentle character with a British accent, neither clearly male nor female. Light and "
        "slightly reedy, friendly and dry, speaking clearly at an even pace. A thoughtful animated creature, not an announcer.",
        seed=37,
    ),
]


def split_at_pause(x, sr, expect):
    """Where the close ends and the opening begins: the longest quiet stretch near where the
    words say it should be (`expect`, a fraction of the whole)."""
    hop = int(sr * 0.02)
    rms = np.array([np.sqrt((x[i : i + hop] ** 2).mean()) for i in range(0, len(x) - hop, hop)])
    quiet = rms < max(1e-4, rms.max() * 0.02)
    best, run = None, None
    for i, q in enumerate([*quiet, False]):
        if q and run is None:
            run = i
        elif not q and run is not None:
            mid = (run + i) / 2 / len(quiet)
            score = (i - run) - 400 * abs(mid - expect)  # long, and near where it should be
            if best is None or score > best[0]:
                best = (score, run, i)
            run = None
    _, a, b = best
    return int((a + b) / 2 * hop), (b - a) * 0.02


# Where the recogniser showed the pause-finder had cut in the wrong place, the right cut in seconds
# (51: the longest pause near the middle fell before "See you there.", which landed in the opening).
CUT_AT = {"51": 20.35}


def recut(ids):
    """Cut a voice again from what was generated, without generating it again."""
    cat_path = VOICES / "catalog.json"
    catalog = json.loads(cat_path.read_text())
    for d in D:
        if d["id"] not in ids:
            continue
        names = [f"{d['id']}-{d['slug']}__{tag}.wav" for tag in ("A1-close", "A2-open")]
        a, sr = sf.read(RAW / names[0], dtype="float32")
        b, _ = sf.read(RAW / names[1], dtype="float32")
        x = np.concatenate([a, b])
        cut = int(CUT_AT[d["id"]] * sr)
        entry = catalog[d["id"]]
        entry["settings"]["cut_by_hand_at"] = CUT_AT[d["id"]]
        for name, tag, part in ((names[0], "A1-close", x[:cut]), (names[1], "A2-open", x[cut:])):
            sf.write(RAW / name, part, sr, subtype="PCM_16")
            m = level(RAW / name, VOICES / name)
            entry["files"][tag] = {"file": name, **m}
            print(
                f"  {name:<52} {m['seconds']:5.2f}s  {m['lufs']:6.1f} LUFS  {m['tp']:5.1f} dBTP  (cut again at {CUT_AT[d['id']]}s)"
            )
        cat_path.write_text(json.dumps(dict(sorted(catalog.items())), indent=1) + "\n")
    return 0


def main():
    only = sys.argv[1:]
    if only and only[0] == "--recut":
        return recut(only[1:])
    from qwen_tts import Qwen3TTSModel

    model = Qwen3TTSModel.from_pretrained(MODEL, device_map="cuda:0", dtype=torch.float16)
    RAW.mkdir(parents=True, exist_ok=True)
    cat_path = VOICES / "catalog.json"
    seam = lines()["seams"]["A"]
    close, opening = spoken(seam["close"]), spoken(seam["open"])
    for d in D:
        if only and d["id"] not in only:
            continue
        torch.manual_seed(d["seed"])
        wavs, sr = model.generate_voice_design(
            text=f"{close}\n\n...\n\n{opening}", instruct=d["instruct"], language="English"
        )
        x = np.asarray(wavs[0], dtype=np.float32)
        cut, gap = split_at_pause(x, sr, len(close) / (len(close) + len(opening)))
        if d["id"] in CUT_AT:
            cut = int(CUT_AT[d["id"]] * sr)
        entry = dict(
            id=d["id"], slug=d["slug"], engine="qwen3-tts-voicedesign", range=d["range"], licence=LICENCE,
            made_here=True, settings={"instruct": d["instruct"], "seed": d["seed"], "pause_found": round(gap, 2)}, files={},
        )  # fmt: skip
        for tag, part in (("A1-close", x[:cut]), ("A2-open", x[cut:])):
            name = f"{d['id']}-{d['slug']}__{tag}.wav"
            sf.write(RAW / name, part, sr, subtype="PCM_16")
            m = level(RAW / name, VOICES / name)
            entry["files"][tag] = {"file": name, **m}
            print(f"  {name:<52} {m['seconds']:5.2f}s  {m['lufs']:6.1f} LUFS  {m['tp']:5.1f} dBTP  (pause {gap:.2f}s)")
        catalog = json.loads(cat_path.read_text()) if cat_path.exists() else {}
        catalog[d["id"]] = entry
        cat_path.write_text(json.dumps(dict(sorted(catalog.items())), indent=1) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
