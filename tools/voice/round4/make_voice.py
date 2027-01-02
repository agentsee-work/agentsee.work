#!/usr/bin/env python3
"""Writes voice/: the fixed files that ARE Seymour's voice (AGE-173, round four). Run once; say.py refuses
to run if any of them changes afterwards.

    ../../venv-voice/bin/python make_voice.py

The route is the one compare.json shows holding the voice best (see index.html): Qwen3-TTS Base, given
noir-cool as it was made with its exact words, sampled at temperature 0.6, then moved as the chosen voice
was, with the median pitch put at the chosen voice's own."""

import glob
import hashlib
import json
import shutil
import sys

import numpy as np
from r4lib import CHOSEN, HERE, MODEL, PCT, R3_STEMS, ROBOT, SEMIS, VOICE, WORK

import embed
from make_stems4 import pin_hz

ROUTE = "icl-orig-t6-pin"


def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def main():
    VOICE.mkdir(exist_ok=True)
    shutil.copyfile(WORK / "prompts" / "icl-orig.pt", VOICE / "prompt.pt")
    shutil.copyfile(WORK / "prompts" / "ref-noir-cool.wav", VOICE / "reference.wav")
    shutil.copyfile(WORK / "prompts" / "ref-noir-cool.txt", VOICE / "reference.txt")
    e = np.mean([embed.wespeaker(R3_STEMS / CHOSEN / t / "dry.wav") for t in ("A1-close", "A2-open")], axis=0)
    np.save(VOICE / "chosen.npy", (e / np.linalg.norm(e)).astype(np.float32))
    (VOICE / "spellings.json").write_text(
        json.dumps({"passkeys": ["pasqui's", "paskey's", "paskeys", "pasquis", "pass keys"]}, indent=1) + "\n"
    )
    (snap,) = glob.glob(
        str(HERE.parent / "models/hf/hub" / ("models--" + MODEL.replace("/", "--")) / "snapshots" / "*")
    )
    c = json.loads((HERE / "compare.json").read_text())["routes"][ROUTE]
    v = dict(
        what="Seymour's voice, fixed. Nothing here is to be changed: a change is a different voice. See ../say.py.",
        chosen_sound=f"{CHOSEN} · {ROBOT} (round three; James's choice)",
        route=ROUTE,
        route_in_words="Qwen3-TTS Base clones noir-cool as it was made (reference.wav, 45 s: seam A's close and opening) from its codes, its speaker embedding "
                       "and its exact words (reference.txt), all in prompt.pt. The take is brought to -16 LUFS, then moved with Praat's Change gender: formants up "
                       f"{PCT}%, median pitch put at {pin_hz()} Hz (the chosen voice's own; about {SEMIS} semitones above the reference). Then the robot mix.",
        model=MODEL, snapshot=snap.rsplit("/", 1)[1], dtype="float16", language="English",
        generation=dict(max_new_tokens=700, temperature=0.6, subtalker_temperature=0.6),
        moved_after=True, formants_pct=PCT, pin_hz=pin_hz(), robot=ROBOT,
        seeds=[1, 2, 3, 4, 5, 6, 7, 8],
        identity=dict(min_cosine=0.82, f0_hz=[143, 167], moved_up_semitones=[3.5, 6.5],
                      why="WeSpeaker cosine against chosen.npy: this route's clips measured "
                          f"{c['cosine_against_chosen']['min']} to {c['cosine_against_chosen']['max']} against the chosen voice's two lines (a different voice is under 0.7); "
                          f"median pitch (pYIN) measured {c['f0_hz']['min']} to {c['f0_hz']['max']} Hz with the pitch pinned. They were moved up 4.6 to 7.2 semitones to get there; a take that needs more than 6.5 or less than 3.5 was said unusually low or high, and the next seed is tried."),
        files={n: sha(VOICE / n) for n in ("prompt.pt", "reference.wav", "reference.txt", "chosen.npy", "spellings.json")},
    )  # fmt: skip
    (VOICE / "voice.json").write_text(json.dumps(v, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps(v, indent=1, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
