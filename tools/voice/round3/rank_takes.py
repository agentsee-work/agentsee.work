#!/usr/bin/env python3
"""Which take of the confirmed words is nearest the voice James chose (AGE-173, round three).

    HF_HOME=../models/hf ../../venv-voice/bin/python rank_takes.py

Every take in takes.json (moved as the chosen voice was) is measured as the chosen voice was, mixed in
the chosen setting, and heard by both recognisers, alone and in the mix. A take is DROPPED if the
forgiving recogniser writes any word of either line differently, names included, in the voice alone or in
the mix, with one exception that is marked and not hidden: "passkeys" at the end of the close's first
sentence, which that recogniser wrote as "paskey's" or "pasqui's" in seven of the nine takes. Those are
spellings of much the same sounds, and a recogniser cannot say whether the word was said rightly; a take
whose ONLY difference is that is kept as `passkeys_to_check` for an ear to settle. The rest are ranked by
how far they sit from noir-cool-up4.5-f12 (its seam A stems):

  distance = mean over the two lines of
             |median pitch, semitones| + |pitch spread (sd), semitones| + |formant spacing, Hz| / 25
             + |speaking rate, %| / 5

so one semitone of pitch, one semitone of spread, 25 Hz of formant spacing (about a tenth of the way
from this machine's men to its women) and 5% of pace each count as one. The weights are a judgement.
Formant medians depend on the words said, and the takes say different words from the chosen voice (the
new opening reads about 110 Hz wider than seam A's in nearly every take). So the formant term is NOT
taken against the chosen voice: it is each take's distance from the middle (median) of the man's-range
takes on the same line, which only says which takes are unlike the others. The figures against the
chosen voice are kept beside it (`against_chosen.formant_hz`), not counted.
The speaking rate is syllables a second while sound is being made (pauses left out), because the takes
say different words from the chosen voice. No speaker-embedding model is on this machine (the model's
own speaker encoder ships only with its cloning sibling), so `timbre_cosine` is a stand-in, not that:
the cosine between the two voices' average MFCCs (1 to 19) over voiced frames, with other voices'
values against the chosen one beside it for scale. It is not in the distance.

Writes takes/<take>__<line>.wav (the final mix, 48 kHz mono, -16 LUFS), takes/reference__A1-close.wav and
__A2-open.wav (the chosen voice, seam A, same mix) and takes_ranked.json."""

import json
import math
import sys

import librosa
import numpy as np
import soundfile as sf
from m3 import anchors, formants
from r3lib import HERE, PY_OFFSET, STEMS, lufs, mixed, show, parse, to16k, true_peak_db

from build_page import lost_words  # noqa: E402
from measure_voices import one as measure_sound  # noqa: E402
from seam_render import syllables  # noqa: E402
from sweep import differing, hear  # noqa: E402

CHOSEN = "noir-cool-up4.5-f12"
ROBOT = "carrier E2+B2 soft · wet 0.20 · lens off"
PAIRS = (
    ("D1-close", "A1-close"),
    ("D2-open", "A2-open"),
)  # a take's line, and the chosen voice's line it is set against
OUT = HERE / "takes"
SCALE_VOICES = (
    "noir-cool",
    "noir-narrator-up7.5-f12",
    "noir-husky-up7.5-f12",
    "countertenor-s5",
    "contralto-announcer-s19",
)


def mfcc_mean(path):
    y, sr = librosa.load(path, sr=16000, mono=True)
    m = librosa.feature.mfcc(y=y, sr=sr, n_mfcc=20, n_fft=400, hop_length=160)[1:]
    f0, voiced, _ = librosa.pyin(y, fmin=55, fmax=420, sr=sr, frame_length=1024, hop_length=160)
    n = min(m.shape[1], len(voiced))
    return m[:, :n][:, voiced[:n]].mean(axis=1)


def cos(a, b):
    return round(float(a @ b / (np.linalg.norm(a) * np.linalg.norm(b))), 4)


def measure(path, text, anchor):
    s = measure_sound(path, len(text.split()))
    f = formants(path)
    syl = sum(syllables(w) for w in text.split())
    return dict(
        f0_hz=s["pitch_hz"], f0_sd_st=s["pitch_sd_semitones"], f0_span_st=s["pitch_span_semitones"], dF=f["dF"], vtl_cm=f["vtl_cm"],
        F1=f["F1"], F2=f["F2"], F3=f["F3"], F4=f["F4"],
        between=round((f["dF"] - anchor["men"]["dF"]) / (anchor["women"]["dF"] - anchor["men"]["dF"]), 2),
        seconds=s["seconds"], words_per_minute=s["words_per_minute"], silence_share=s["silence_share"],
        syllables_per_second_speaking=round(syl / (s["seconds"] * (1 - s["silence_share"])), 2),
    )  # fmt: skip


def main():
    takes = json.loads((HERE / "takes.json").read_text())
    lines = json.loads((HERE / "takes_lines.json").read_text())["seams"]["D"]
    a_lines = json.loads((HERE.parent / "lines.json").read_text())["seams"]["A"]
    text = {
        "D1-close": lines["close"],
        "D2-open": lines["open"],
        "A1-close": a_lines["close"],
        "A2-open": a_lines["open"],
    }
    anc = anchors()
    OUT.mkdir(exist_ok=True)
    ref = {}
    for _, at in PAIRS:
        p = STEMS / CHOSEN / at / "dry.wav"
        ref[at] = dict(**measure(p, text[at], anc[at]), mfcc=mfcc_mean(p))
        x, _ = mixed(f"{CHOSEN} · {ROBOT}", at)
        sf.write(OUT / f"reference__{at}.wav", x, 48000, subtype="PCM_16")
    scale = {v: [cos(mfcc_mean(STEMS / v / at / "dry.wav"), ref[at]["mfcc"]) for _, at in PAIRS] for v in SCALE_VOICES}

    rows, audio, where = {}, [], []
    for name, rec in takes.items():
        if rec.get("error"):
            rows[name] = dict(seed=rec["seed"], dropped=True, why=f"could not be cut: {rec['error']}")
            continue
        row = dict(
            seed=rec["seed"],
            setting=show(parse(f"{name} · {ROBOT}")),
            gap_seconds=rec["gap"],
            cut_found=rec["cut_found"],
            halves={},
            distance_parts={},
        )
        for tag, at in PAIRS:
            dry = STEMS / name / tag / "dry.wav"
            m = measure(dry, text[tag], anc[at])
            r = ref[at]
            parts = dict(
                pitch_st=round(12 * math.log2(m["f0_hz"] / r["f0_hz"]), 2), spread_st=round(m["f0_sd_st"] - r["f0_sd_st"], 2),
                formant_hz=m["dF"] - r["dF"], rate_pct=round(100 * (m["syllables_per_second_speaking"] / r["syllables_per_second_speaking"] - 1), 1),
            )  # fmt: skip
            m["timbre_cosine"] = cos(mfcc_mean(dry), r["mfcc"])
            m["against_chosen"] = parts
            x, _ = mixed(row["setting"], tag)
            f = OUT / f"{name}__{tag}.wav"
            sf.write(f, x, 48000, subtype="PCM_16")
            m["mix"] = dict(
                file=f.name,
                seconds=round(len(x) / 48000, 3),
                lufs=round(lufs(x) - PY_OFFSET, 2),
                tp=round(true_peak_db(x), 2),
            )
            d, _ = sf.read(dry, dtype="float32")
            audio += [to16k(d), to16k(x)]
            where.append((name, tag))
            row["halves"][tag] = m
        f0 = [row["halves"][t]["f0_hz"] for t, _ in PAIRS]
        row["pitch_moves_semitones"] = round(abs(12 * math.log2(f0[1] / f0[0])), 2)
        rows[name] = row
    mid = {
        t: float(
            np.median([r["halves"][t]["dF"] for r in rows.values() if "halves" in r and r["halves"][t]["f0_hz"] < 200])
        )
        for t, _ in PAIRS
    }
    for row in rows.values():
        if "halves" not in row:
            continue
        for t, _ in PAIRS:
            m = row["halves"][t]
            parts = m["against_chosen"]
            parts["formant_hz_from_the_takes_median"] = round(m["dF"] - mid[t])
            m["distance"] = round(
                abs(parts["pitch_st"])
                + abs(parts["spread_st"])
                + abs(m["dF"] - mid[t]) / 25
                + abs(parts["rate_pct"]) / 5,
                2,
            )
        row["distance"] = round(sum(row["halves"][t]["distance"] for t, _ in PAIRS) / 2, 2)
    heard = {w: hear(audio, w) for w in ("medium", "tiny")}
    for i, (name, tag) in enumerate(where):
        script = text[tag].split()
        h = rows[name]["halves"][tag]
        for j, what in ((0, "voice_alone"), (1, "mix")):
            h[f"heard_{what}"] = {}
            for w, label in (("medium", "forgiving"), ("tiny", "strict")):
                got = heard[w][2 * i + j][0]
                d = differing(script, got)
                h[f"heard_{what}"][label] = dict(
                    heard=got, wrong=lost_words({"lost": {w: [[script[k], g] for k, g in sorted(d.items())]}}, w)
                )
    for name, row in rows.items():
        if row.get("dropped"):
            continue
        diffs = [
            (t, what, a, b)
            for t, _ in PAIRS
            for what in ("voice_alone", "mix")
            for a, b in row["halves"][t][f"heard_{what}"]["forgiving"]["wrong"]
        ]
        pk = [
            d
            for d in diffs
            if d[2].lower().strip(".,") == "passkeys"
            and d[3].replace("’", "'") in ("paskey's", "pasqui's", "paskeys", "pasquies", "paskies")
        ]
        bad = [
            f"{t} ({what.replace('_', ' ')}): “{b}” for “{a}”" for t, what, a, b in diffs if (t, what, a, b) not in pk
        ]
        if not row["cut_found"]:
            bad.append(f"no clean pause between the close and the opening (gap {row['gap_seconds']} s)")
        if row["halves"]["D1-close"]["f0_hz"] > 200:
            bad.insert(0, "came out as a woman's voice, and moved up with the rest it is far above the aim")
        row["dropped"] = bool(bad)
        row["passkeys_to_check"] = sorted({b for _, _, _, b in pk})
        row["why"] = "; ".join(
            bad + ([f"also “{'”, “'.join(row['passkeys_to_check'])}” for passkeys"] if bad and pk else [])
        )
    order = sorted((n for n, r in rows.items() if not r["dropped"]), key=lambda n: rows[n]["distance"])
    for k, n in enumerate(order, 1):
        rows[n]["rank"] = k
    out = dict(
        chosen=f"{CHOSEN} · {ROBOT}", words={"close": lines["close"], "open": lines["open"]},
        reference={at: {k: v for k, v in ref[at].items() if k != "mfcc"} for _, at in PAIRS},
        timbre_cosine_of_other_voices_against_chosen=scale, formant_spacing_middle_of_the_takes=mid, order=order, takes=rows,
    )  # fmt: skip
    (HERE / "takes_ranked.json").write_text(json.dumps(out, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    for n, r in sorted(rows.items(), key=lambda kv: kv[1].get("rank", 99)):
        if "halves" not in r:
            print(f"{n}: {r['why']}")
            continue
        c, o = (r["halves"][t] for t, _ in PAIRS)
        print(f"{n:<8} {'DROPPED' if r['dropped'] else 'rank ' + str(r['rank']):<8} dist {r['distance']:5.2f}  F0 {c['f0_hz']}/{o['f0_hz']} sd {c['f0_sd_st']}/{o['f0_sd_st']} "
              f"dF {c['dF']}/{o['dF']} rate {c['syllables_per_second_speaking']}/{o['syllables_per_second_speaking']} cos {c['timbre_cosine']}/{o['timbre_cosine']} "
              f"{c['seconds']}/{o['seconds']}s  passkeys {r['passkeys_to_check']}  strict mix {[len(r['halves'][t]['heard_mix']['strict']['wrong']) for t, _ in PAIRS]}  {r['why'][:150]}")  # fmt: skip
    rr = out["reference"]
    print(
        "chosen   ",
        [(rr[a]["f0_hz"], rr[a]["f0_sd_st"], rr[a]["dF"], rr[a]["syllables_per_second_speaking"]) for _, a in PAIRS],
        "cos of others",
        scale,
    )
    return 0


if __name__ == "__main__":
    np.seterr(all="ignore")
    sys.exit(main())
