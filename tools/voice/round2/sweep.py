#!/usr/bin/env python3
"""Where the robot starts losing words (AGE-173, round two).

Two speech recognisers, given no hint of the script, write down each variant on the GPU:

  medium   Whisper medium.en, the listener used for everything in round one. It turned out to be
           very forgiving of a vocoder: it follows a robot alone on eight bands without losing a word.
  tiny     Whisper tiny.en, a much weaker model, used here as a strict listener: it loses words
           sooner, so it says which settings are *clearer than others* even where medium hears all.

What a variant "lost" is the script words a listener heard differently that it did NOT already
hear differently in the same base's untreated voice (so "Abra" for Abrar is not held against the
robot). `score` is the listener's own average log-probability for what it wrote: nearer 0 is surer.

    HF_HOME=../models/hf ../../venv-voice/bin/python sweep.py [group ...]

Groups: carriers (every note and kind, robot alone), bands (how many and how sharp, robot alone),
wet (the mix, for a few carriers), lens (lens with and without the robot) on two bases; grid (every
base on the page, every carrier, five places on the slider). Writes sweep.json; run again to add."""

import difflib
import functools
import json
import sys

import numpy as np
import soundfile as sf
from r2lib import BANDS, HERE, NOTES, SHARP, TAGS, WAVES, lens_stem, robot_stem, show, stem, texts, to16k

sys.path.insert(0, str(HERE.parent))
from check_voices import norm, same  # noqa: E402

SWEEP_BASES = ("lewis", "george+emma-0.6")
GRID_WETS = (0.35, 0.5, 0.65, 0.8, 0.9, 1.0)
LISTENERS = {"medium": "openai/whisper-medium.en", "tiny": "openai/whisper-tiny.en"}
_asr = {}


def hear(batch, which):
    """[(text, score)] for a list of 16 kHz arrays."""
    import torch
    from transformers import WhisperForConditionalGeneration, WhisperProcessor

    if which not in _asr:
        proc = WhisperProcessor.from_pretrained(LISTENERS[which])
        model = (
            WhisperForConditionalGeneration.from_pretrained(LISTENERS[which], dtype=torch.float16).to("cuda:0").eval()
        )
        _asr[which] = (proc, model)
    proc, model = _asr[which]
    out = []
    step = 6 if which == "medium" else 16  # five beams each: medium at 16 a batch does not fit in 11 GB
    for i in range(0, len(batch), step):
        feats = proc(batch[i : i + step], sampling_rate=16000, return_tensors="pt").input_features.to(
            "cuda:0", torch.float16
        )
        with torch.no_grad():
            g = model.generate(feats, num_beams=5, max_new_tokens=220, return_dict_in_generate=True, output_scores=True)
        texts_ = [s.strip() for s in proc.batch_decode(g.sequences, skip_special_tokens=True)]
        out += list(zip(texts_, [round(float(x), 3) for x in g.sequences_scores], strict=True))
        del g, feats
        torch.cuda.empty_cache()
    return out


def differing(script, heard_text):
    """{index of script word: what was heard there} for every word not heard as written."""
    a = [norm(w) for w in script]
    b = [w for w in (norm(w) for w in heard_text.split()) if w]
    out = {}
    for op, i0, i1, j0, j1 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if op == "equal":
            continue
        was, got = " ".join(a[i0:i1]), " ".join(b[j0:j1])
        if same(was, got):
            continue
        for i in range(i0, i1):
            out[i] = got
    return out


@functools.lru_cache(maxsize=96)
def layer16(path):
    x, sr = sf.read(path, dtype="float32")
    return to16k(x, sr)


def quick(s, tag):
    """The mix at 16 kHz for a listener: the layers are each at the show's level already, and a
    recogniser does not care about the last decibel."""
    voice = layer16(lens_stem(s["base"], tag) if s["lens"] else stem(s["base"], tag, "dry"))
    if s["wet"] == 0:
        return voice
    rob = layer16(robot_stem(s["base"], tag, s["note"], s["wave"], s["bands"], s["sharp"]))
    return (np.cos(s["wet"] * np.pi / 2) * voice + np.sin(s["wet"] * np.pi / 2) * rob).astype(np.float32)


def plan(groups, page_bases):
    rows = []

    def add(group, s):
        rows.append((group, {**dict(note="E2", wave="saw", wet=1.0, lens=False, bands=BANDS, sharp=SHARP), **s}))

    for base in SWEEP_BASES:
        add("dry", dict(base=base, wet=0.0))
        if "carriers" in groups:
            for note in NOTES:
                for wave in WAVES:
                    add("carriers", dict(base=base, note=note, wave=wave))
        if "bands" in groups:
            for bands in (2, 3, 4, 6, 8, 12, 16, 20, 24, 32):
                for sharp in (2, 4):
                    add("bands", dict(base=base, bands=bands, sharp=sharp))
        if "wet" in groups:
            for note, wave in (
                ("E2", "saw"),
                ("E2+B2", "saw"),
                ("E3", "saw"),
                ("E2", "pulse"),
                ("E3", "phase"),
                ("E2", "phase"),
            ):
                for wet in (0.3, 0.45, 0.6, 0.75, 0.9):
                    add("wet", dict(base=base, note=note, wave=wave, wet=wet))
        if "lens" in groups:
            for wet in (0.0, 0.3, 0.45, 0.6, 0.75, 0.9):
                add("lens", dict(base=base, wet=wet, lens=True))
    if "grid" in groups:
        for base in page_bases:
            add("dry", dict(base=base, wet=0.0))
            add("grid", dict(base=base, wet=0.0, lens=True))
            for note in NOTES:
                for wave in WAVES:
                    for wet in GRID_WETS:
                        add("grid", dict(base=base, note=note, wave=wave, wet=wet))
            for note, wave in (("E2", "saw"), ("E3", "phase")):
                for wet in GRID_WETS[:-1]:
                    add("grid", dict(base=base, note=note, wave=wave, wet=wet, lens=True))
    return rows


def main():
    groups = sys.argv[1:] or ["carriers", "bands", "wet", "lens"]
    page = [b["name"] for b in json.loads((HERE / "page_bases.json").read_text())]
    path = HERE / "sweep.json"
    done = json.loads(path.read_text()) if path.exists() else {}
    script = {tag: texts()[tag].split() for tag in TAGS}
    todo = []
    for group, s in plan(groups, page):
        for tag in TAGS:
            key = f"{show(s)} | {tag}"
            if key in done:
                if group not in done[key]["groups"]:
                    done[key]["groups"].append(group)
            elif not any(k == key for k, *_ in todo):
                todo.append((key, group, s, tag))
    print(f"{len(todo)} to hear", flush=True)
    for i in range(0, len(todo), 64):
        chunk = todo[i : i + 64]
        audio = [quick(s, tag) for _, _, s, tag in chunk]
        heard = {which: hear(audio, which) for which in LISTENERS}
        for n, (key, group, s, tag) in enumerate(chunk):
            done[key] = dict(
                groups=[group], setting=s, line=tag,
                heard={w: heard[w][n][0] for w in LISTENERS}, score={w: heard[w][n][1] for w in LISTENERS},
                differs={w: differing(script[tag], heard[w][n][0]) for w in LISTENERS},
            )  # fmt: skip
        print(f"  heard {min(i + 64, len(todo))}", flush=True)
        path.write_text(json.dumps(done, indent=1, ensure_ascii=False) + "\n")
    # what each lost against its own base's untreated voice
    for rec in done.values():
        s = rec["setting"]
        dry = done.get(
            f"{show({**s, 'note': 'E2', 'wave': 'saw', 'wet': 0.0, 'lens': False, 'bands': BANDS, 'sharp': SHARP})} | {rec['line']}"
        )
        rec["lost"], rec["lost_n"] = {}, {}
        for w in LISTENERS:
            base_diff = {str(i) for i in dry["differs"][w]} if dry else set()
            lost = {int(i): g for i, g in rec["differs"][w].items() if str(i) not in base_diff}
            rec["lost"][w] = [[script[rec["line"]][i], g] for i, g in sorted(lost.items())]
            rec["lost_n"][w] = len(lost)
    path.write_text(json.dumps(done, indent=1, ensure_ascii=False) + "\n")
    for key, rec in done.items():
        if any(g in rec["groups"] for g in groups) and "grid" not in groups:
            print(f"  medium {rec['lost_n']['medium']:2d} ({rec['score']['medium']:6.3f})  tiny {rec['lost_n']['tiny']:2d} ({rec['score']['tiny']:6.3f})  {key:<74} "
                  f"{'; '.join(f'{a}→{b}' for a, b in rec['lost']['tiny'])[:90]}")  # fmt: skip
    return 0


if __name__ == "__main__":
    np.seterr(all="ignore")
    sys.exit(main())
