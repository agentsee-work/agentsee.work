#!/usr/bin/env python3
"""Does a route hold ONE voice? (AGE-173, round four)

    HF_HOME=../models/hf ../../venv-voice/bin/python compare.py

Every voice in stems.json is a route and a seed ("icl-orig-s2": route icl-orig, seed 2) that has said the
three texts. Each clip is measured dry (median pitch, pitch spread, formant spacing, speaking rate, a
speaker embedding), mixed in the chosen setting (mixes/<voice>__<tag>.wav, -16 LUFS) and heard in that
mix by both recognisers. Then, per route, how far the clips sit from each other and from the chosen voice
(noir-cool-up4.5-f12's seam A stems; mixes/reference__A1-close.wav, __A2-open.wav are those in the mix).

The measure that carries the verdict is the speaker-embedding cosine (embed.py), because it does not
depend on the words: two halves of one take score about 0.90 to 0.96 on it, and two different voices
under 0.7 (the scale is measured here and written beside the results). A route PASSES if its worst pair
of clips (different texts, different seeds) is no worse than two halves of one take, its median pitch
stays within the spread two halves of one take show, and it sits close to the chosen stems.

Writes compare.json."""

import itertools
import json
import math
import re
import sys

import numpy as np
import soundfile as sf
from r4lib import CHOSEN, HERE, PY_OFFSET, R3_STEMS, ROBOT, STEMS, TEXTS, lufs, mixed, to16k, true_peak_db

import embed
import r3lib
from build_page import lost_words
from m3 import formants
from measure_voices import one as measure_sound
from seam_render import syllables
from sweep import differing, hear

OUT = HERE / "mixes"
REF = ("A1-close", "A2-open")
# other voices, for the scale: (name, where its stems are, its two lines)
SCALE = [("noir-cool (the same takes, unmoved)", "noir-cool", REF), ("noir-cool-up6-f10 (same takes, moved further)", "noir-cool-up6-f10", REF),
         ("noir-husky-up4.5-f12 (another described voice, same move)", "noir-husky-up4.5-f12", REF),
         ("noir-narrator-up4.5-f12", "noir-narrator-up4.5-f12", REF), ("take5 (round three's nearest take)", "take5", ("D1-close", "D2-open")),
         ("take47", "take47", ("D1-close", "D2-open")), ("take11", "take11", ("D1-close", "D2-open"))]  # fmt: skip


def measure(path, text):
    s, f = measure_sound(path, len(text.split())), formants(path)
    syl = sum(syllables(w) for w in text.split())
    return dict(f0_hz=s["pitch_hz"], f0_sd_st=s["pitch_sd_semitones"], dF=f["dF"], seconds=s["seconds"], silence_share=s["silence_share"],
                syllables_per_second_speaking=round(syl / (s["seconds"] * (1 - s["silence_share"])), 2))  # fmt: skip


def st(a, b):
    return 12 * math.log2(a / b)


def stats(v):
    return (
        dict(mean=round(float(np.mean(v)), 3), min=round(float(np.min(v)), 3), max=round(float(np.max(v)), 3), n=len(v))
        if len(v)
        else None
    )


def main():
    stems = json.loads((HERE / "stems.json").read_text())
    a_lines = json.loads((HERE.parent / "lines.json").read_text())["seams"]["A"]
    a_text = {"A1-close": a_lines["close"], "A2-open": a_lines["open"]}
    OUT.mkdir(exist_ok=True)

    # the chosen voice, and the scale
    ref, ref_e = {}, {}
    r3lib.r2lib.STEMS = (
        R3_STEMS  # the chosen voice's stems are round three's; mixed() reads (never writes: its layers exist)
    )
    for at in REF:
        p = R3_STEMS / CHOSEN / at / "dry.wav"
        ref[at] = measure(p, a_text[at])
        ref_e[at] = embed.wespeaker(p)
        x, _ = mixed(f"{CHOSEN} · {ROBOT}", at)
        sf.write(OUT / f"reference__{at}.wav", x, 48000, subtype="PCM_16")
        ref[at]["mix"] = dict(
            file=f"reference__{at}.wav",
            lufs=round(lufs(x) - PY_OFFSET, 2),
            tp=round(true_peak_db(x), 2),
            seconds=round(len(x) / 48000, 2),
        )
    r3lib.r2lib.STEMS = STEMS
    scale = {"the chosen voice's two halves": dict(own_halves=embed.cos(ref_e["A1-close"], ref_e["A2-open"]))}
    for label, v, tags in SCALE:
        e = [embed.wespeaker(R3_STEMS / v / t / "dry.wav") for t in tags]
        scale[label] = dict(
            own_halves=embed.cos(e[0], e[1]),
            against_chosen=round(float(np.mean([embed.cos(a, b) for a in e for b in ref_e.values()])), 3),
        )

    clips, audio, where = {}, [], []
    for voice in sorted(stems):
        route, seed = re.fullmatch(r"(.+)-s(\d+)", voice).groups()
        for tag, text in TEXTS.items():
            dry = STEMS / voice / tag / "dry.wav"
            if not dry.exists():
                continue
            m = measure(dry, text)
            x, _ = mixed(f"{voice} · {ROBOT}", tag)
            f = OUT / f"{voice}__{tag}.wav"
            sf.write(f, x, 48000, subtype="PCM_16")
            m.update(route=route, seed=int(seed), voice=voice, tag=tag, e=embed.wespeaker(dry), e_mix=embed.wespeaker(x, 48000),
                     mix=dict(file=f.name, lufs=round(lufs(x) - PY_OFFSET, 2), tp=round(true_peak_db(x), 2), seconds=round(len(x) / 48000, 2)),
                     as_made=stems[voice][tag])  # fmt: skip
            m["cos_chosen"] = round(float(np.mean([embed.cos(m["e"], r) for r in ref_e.values()])), 3)
            clips[(voice, tag)] = m
            audio.append(to16k(x))
            where.append((voice, tag))
    heard = {w: hear(audio, w) for w in ("medium", "tiny")}
    for i, key in enumerate(where):
        script = TEXTS[key[1]].split()
        clips[key]["heard_mix"] = {}
        for w, label in (("medium", "forgiving"), ("tiny", "strict")):
            got = heard[w][i][0]
            d = differing(script, got)
            clips[key]["heard_mix"][label] = dict(
                heard=got, wrong=lost_words({"lost": {w: [[script[k], g] for k, g in sorted(d.items())]}}, w)
            )

    ref_f0 = float(np.mean([ref[a]["f0_hz"] for a in REF]))
    routes = {}
    for route in sorted({c["route"] for c in clips.values()}):
        mine = [c for c in clips.values() if c["route"] == route]
        pairs = dict(same_text_other_seed=[], other_text_same_seed=[], other_text_other_seed=[])
        for a, b in itertools.combinations(mine, 2):
            k = (
                "same_text_other_seed"
                if a["tag"] == b["tag"]
                else ("other_text_same_seed" if a["seed"] == b["seed"] else "other_text_other_seed")
            )
            pairs[k].append(embed.cos(a["e"], b["e"]))
        allp = [v for p in pairs.values() for v in p]
        f0 = [c["f0_hz"] for c in mine]
        routes[route] = dict(
            clips=len(mine), seeds=sorted({c["seed"] for c in mine}),
            cosine_between_clips=dict(all=stats(allp), **{k: stats(v) for k, v in pairs.items()}),
            cosine_between_clips_in_the_mix=stats([embed.cos(a["e_mix"], b["e_mix"]) for a, b in itertools.combinations(mine, 2)]),
            cosine_against_chosen=stats([c["cos_chosen"] for c in mine]),
            f0_hz=dict(min=min(f0), max=max(f0), median=float(np.median(f0)), range_st=round(st(max(f0), min(f0)), 2), against_chosen_st=round(st(float(np.median(f0)), ref_f0), 2)),
            f0_sd_st=stats([c["f0_sd_st"] for c in mine]),
            dF_by_text={t: stats([c["dF"] for c in mine if c["tag"] == t]) for t in TEXTS},
            rate_by_text={t: stats([c["syllables_per_second_speaking"] for c in mine if c["tag"] == t]) for t in TEXTS},
            seconds_by_text={t: stats([c["seconds"] for c in mine if c["tag"] == t]) for t in TEXTS},
            forgiving_wrong=sum(len(c["heard_mix"]["forgiving"]["wrong"]) for c in mine),
            strict_wrong=sum(len(c["heard_mix"]["strict"]["wrong"]) for c in mine),
            clips_with_a_forgiving_miss=[f"{c['voice']} {c['tag']}: {c['heard_mix']['forgiving']['wrong']}" for c in mine if c["heard_mix"]["forgiving"]["wrong"]],
        )  # fmt: skip
    for c in clips.values():
        del c["e"], c["e_mix"]
    out = dict(
        chosen=f"{CHOSEN} · {ROBOT}",
        texts=TEXTS,
        reference=ref,
        scale=scale,
        routes=routes,
        clips={f"{v}__{t}": c for (v, t), c in clips.items()},
    )
    (HERE / "compare.json").write_text(json.dumps(out, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    print("scale", json.dumps(scale))
    print(
        "chosen",
        [(ref[a]["f0_hz"], ref[a]["f0_sd_st"], ref[a]["dF"], ref[a]["syllables_per_second_speaking"]) for a in REF],
    )
    for r, v in routes.items():
        c = v["cosine_between_clips"]
        print(f"{r:<22} n={v['clips']} cos all {c['all']['mean']} (min {c['all']['min']})  same text {c['same_text_other_seed'] and c['same_text_other_seed']['min']}  "
              f"vs chosen {v['cosine_against_chosen']['mean']} (min {v['cosine_against_chosen']['min']})  F0 {v['f0_hz']['min']}..{v['f0_hz']['max']} ({v['f0_hz']['range_st']} st, {v['f0_hz']['against_chosen_st']:+} vs chosen)  "
              f"sd {v['f0_sd_st']['min']}..{v['f0_sd_st']['max']}  dF {[(x['min'], x['max']) for x in v['dF_by_text'].values() if x]}  rate {[(x['min'], x['max']) for x in v['rate_by_text'].values() if x]}  "
              f"wrong forgiving {v['forgiving_wrong']} strict {v['strict_wrong']}")  # fmt: skip
    return 0


if __name__ == "__main__":
    np.seterr(all="ignore")
    sys.exit(main())
