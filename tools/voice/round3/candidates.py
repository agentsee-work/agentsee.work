#!/usr/bin/env python3
"""Everything round three tried, in one file (AGE-173): candidates.json.

    ../../venv-voice/bin/python candidates.py

Put together from described3.json (what was asked of the model, seed, how it was cut), shifted.json (how a
round-two voice was moved), measured.json (pitch, formants, level, length, the two recognisers) and
decisions.json (which are kept, and why, written by hand after looking at the numbers). A candidate with
no decision of its own gets the reason the rules below give. Nobody has listened to any of them."""

import json
import math
import sys

from r3lib import HERE, ORIGINALS, TAGS

AIM = (145, 175)  # Hz
NAMES = ("seymour", "marcus", "ramsden", "abrar", "james")


def is_name(word):
    w = word.lower().strip(".,")
    return w in NAMES or w.removesuffix("'s") in NAMES


def read(name, default=None):
    p = HERE / name
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else default


def halves(m):
    out = {}
    for tag in TAGS:
        h = m[tag]
        out[tag] = {
            k: h.get(k)
            for k in (
                "f0_hz",
                "f0_sd_st",
                "f0_span_st",
                "F1",
                "F2",
                "F3",
                "F4",
                "F123_mean",
                "dF",
                "vtl_cm",
                "formant_ceiling",
                "between",
                "lufs",
                "tp",
                "seconds",
                "words_per_minute",
                "voiced_share",
                "brightness_hz",
            )  # fmt: skip
        }
        for who, label in (("medium", "forgiving"), ("tiny", "strict")):
            if who in h:
                out[tag][f"words_wrong_{label}"] = h[who]["wrong"]
                out[tag][f"heard_{label}"] = h[who]["heard"]
    return out


def summary(h):
    f0 = [h[t]["f0_hz"] for t in TAGS]
    return dict(
        f0_hz=f0, f0_in_aim=[AIM[0] <= f <= AIM[1] for f in f0],
        pitch_moves_semitones=round(abs(12 * math.log2(f0[1] / f0[0])), 2),
        between=[h[t]["between"] for t in TAGS],
        # ordinary words and names apart, both halves together: [forgiving, strict]
        words_wrong=[sum(1 for t in TAGS for a, _ in h[t].get(f"words_wrong_{w}", []) if not is_name(a)) for w in ("forgiving", "strict")],
        names_wrong=[sum(1 for t in TAGS for a, _ in h[t].get(f"words_wrong_{w}", []) if is_name(a)) for w in ("forgiving", "strict")],
    )  # fmt: skip


def auto_reason(c):
    s = c["summary"]
    why = []
    if "generation" in c:
        d = c["generation"]
        if d.get("error"):
            return f"Could not be cut or measured: {d['error']}."
        if not d.get("cut_found", True):
            why.append(f"no clean pause between the close and the opening (gap {d.get('gap')} s)")
    if s["words_wrong"][0] >= 2 or s["words_wrong"][1] >= 5:
        why.append(
            f"loses more words than the others ({s['words_wrong'][0]} by the forgiving recogniser, {s['words_wrong'][1]} by the strict one)"
        )
    if s["pitch_moves_semitones"] > 1.5:
        why.append(
            f"the pitch moves {s['pitch_moves_semitones']} semitones between the close and the opening ({s['f0_hz'][0]} and {s['f0_hz'][1]} Hz)"
        )
    lo, hi = min(s["f0_hz"]), max(s["f0_hz"])
    if hi < AIM[0]:
        why.append(f"pitch under the aim ({s['f0_hz'][0]} and {s['f0_hz'][1]} Hz; the aim is {AIM[0]} to {AIM[1]})")
    elif lo > AIM[1]:
        why.append(f"pitch over the aim ({s['f0_hz'][0]} and {s['f0_hz'][1]} Hz; the aim is {AIM[0]} to {AIM[1]})")
    elif not all(s["f0_in_aim"]):
        why.append(f"one half is outside the aim ({s['f0_hz'][0]} and {s['f0_hz'][1]} Hz)")
    b = sum(s["between"]) / 2
    if b > 0.8:
        why.append(f"formants at this machine's women's ({b:.2f} of the way from its men to its women)")
    elif b < 0.15:
        why.append(f"formants at this machine's men's ({b:.2f} of the way to its women)")
    if not why:
        return "Inside the aim on every measure, but another candidate of the same kind measured nearer the middle or cleaner; not on the page to keep it to a dozen."
    return "Dropped: " + "; ".join(why) + "."


def main():
    measured = read("measured.json", {})
    described = read("described3.json", {})
    shifted = read("shifted.json", {})
    moved = read("moved.json", {})
    decisions = read("decisions.json", {})
    r2 = json.loads((HERE.parent / "round2" / "described.json").read_text())
    out = dict(
        note="Seymour's voice, round three (AGE-173). Everything tried to make round two's noir voices come out of no clear gender. "
        "Nobody has listened to any of these: kept or dropped is by measurement only.",
        aim=dict(f0_hz=list(AIM), formants="between this machine's men (between 0.0) and women (1.0)"),
        how_measured=dict(
            f0="median over voiced frames, pYIN 55 to 420 Hz (round two's measure); sd and 5th-to-95th span in semitones",
            formants="Praat Burg, 5 formants, ceiling chosen per file for the smoothest tracks (4000 to 6500 Hz); medians over voiced, loud frames; "
            "dF is the spacing fitted to F1..F4, vtl_cm the tract length it implies; between = (dF - men) / (women - men). Rough: about +-0.1.",
            words="Whisper medium.en (forgiving) and tiny.en (strict), given no script; spellings of the same sounds not counted "
            "(see more = Seymour, shows I = show's eye, pass keys = passkeys). The strict one writes 'past keys' for passkeys in nearly every "
            "voice here, round two's originals included: two of every voice's strict count are that.",
            level="integrated loudness as round two measured it (pyloudnorm less 0.18), true peak by 4x oversampling",
        ),
        anchors=read("anchors.json"),
        round_two_originals={},
        candidates=[],
    )
    for o in ORIGINALS:
        h = halves(measured[o])
        rec = next(r for k, r in r2.items() if k.startswith(o + " seed") and r["kept"])
        out["round_two_originals"][o] = dict(
            description=rec["instruct"], seed=rec["seed"], halves=h, summary=summary(h)
        )
    noir_len = {t: [out["round_two_originals"][o]["halves"][t]["seconds"] for o in ORIGINALS] for t in TAGS}
    out["round_two_noir_seconds"] = {t: dict(shortest=min(v), longest=max(v)) for t, v in noir_len.items()}
    for name in sorted(measured):
        if name in ORIGINALS:
            continue
        h = halves(measured[name])
        c = dict(name=name)
        if name in shifted:
            sh = shifted[name]
            c.update(
                approach="shifted", of=sh["of"], method="Praat Change gender (PSOLA)" if sh["method"] == "praat" else "WORLD vocoder (pyworld)",
                semitones_up=sh["semitones"], formants_up_pct=sh["formants_pct"], seed=None,
                kept_in_time=dict(moved_samples={t: sh["halves"][t]["moved_samples"] for t in TAGS}, lag_after_samples={t: sh["halves"][t]["lag_after"] for t in TAGS}),
                seconds_against_original={t: round(h[t]["seconds"] - out["round_two_originals"][sh["of"]]["halves"][t]["seconds"], 3) for t in TAGS},
            )  # fmt: skip
        elif name in moved:
            mv = moved[name]
            c.update(
                approach="described, then moved", of=mv["of"], description=described[mv["of"]]["instruct"], seed=described[mv["of"]]["seed"],
                method="Praat Change gender (PSOLA)", semitones_up=mv["semitones"], formants_up_pct=mv["formants_pct"],
                kept_in_time=dict(moved_samples={t: mv["halves"][t]["moved_samples"] for t in TAGS}, lag_after_samples={t: mv["halves"][t]["lag_after"] for t in TAGS}),
                seconds_against_round_two_noir={t: [round(h[t]["seconds"] - min(noir_len[t]), 2), round(h[t]["seconds"] - max(noir_len[t]), 2)] for t in TAGS},
            )  # fmt: skip
        elif name in described:
            d = described[name]
            c.update(approach="described", description=d["instruct"], seed=d["seed"], batch=d["batch"], generation=d,
                     seconds_against_round_two_noir={t: [round(h[t]["seconds"] - min(noir_len[t]), 2), round(h[t]["seconds"] - max(noir_len[t]), 2)] for t in TAGS})  # fmt: skip
        else:
            continue
        c["halves"] = h
        c["summary"] = summary(h)
        dec = decisions.get(name)
        c["kept"] = bool(dec and dec.get("kept"))
        c["on_page"] = bool(dec and dec.get("kept"))
        c["why"] = dec["why"] if dec and dec.get("why") else auto_reason(c)
        if "generation" in c:
            c["generation"] = {k: v for k, v in c["generation"].items() if k not in ("instruct", "halves")}
        out["candidates"].append(c)
    for d in described:  # generated but never measured (an error before the files were written)
        if d not in measured:
            out["candidates"].append(dict(name=d, approach="described", description=described[d]["instruct"], seed=described[d]["seed"],
                                          kept=False, on_page=False, why=f"Could not be cut or measured: {described[d].get('error')}."))  # fmt: skip
    for c in out["candidates"]:
        forms = [k["name"] for k in out["candidates"] if k.get("kept") and k.get("of") == c["name"]]
        if forms and not c["kept"]:
            c["why"] += " Kept in a moved form: " + ", ".join(forms) + "."
        twin = c["name"].removesuffix("-w")
        if (
            c["name"].endswith("-w")
            and not c["kept"]
            and any(k["name"] == twin and k.get("kept") for k in out["candidates"])
        ):
            c["why"] = f"Not on the page: the WORLD twin of {twin}, which is kept; the two measure alike."
    (HERE / "candidates.json").write_text(json.dumps(out, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    kept = [c for c in out["candidates"] if c["kept"]]
    print(f"candidates.json: {len(out['candidates'])} tried, {len(kept)} kept")
    return 0


if __name__ == "__main__":
    sys.exit(main())
