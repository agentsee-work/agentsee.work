"""Round three's measurements (AGE-173): what can be said about whether a voice reads as a man's or a
woman's without hearing it. Two things carry most of that: the pitch (F0) and the resonances of the
vocal tract (formants), which say how long the tract is. Neither is an ear.

  f0_hz          median pitch over voiced frames (pYIN, as round two measured it)
  f0_sd_st       its spread, in semitones; f0_span_st is the 5th to 95th percentile
  F1..F4         median formants over voiced, loud frames (Praat's Burg method, 5 formants under a
                 ceiling chosen per file: the one that gives the smoothest tracks, see formants())
  dF             formant spacing, fitted to F1..F4 as F_i = dF * (2i - 1) / 2
  vtl_cm         the tract length that spacing implies: 35000 / (2 * dF)
  between        where dF sits between this machine's own men (0.0: Kokoro's Lewis, George and Daniel
                 saying the same two lines) and women (1.0: Emma and Isabella). 0.5 is half way.

The anchors are measured, not taken from a textbook, because formant medians depend on the words said,
and these are the same words."""

import json
import warnings

import numpy as np
import parselmouth
import r3lib
import soundfile as sf
from r3lib import HERE, PY_OFFSET, TAGS, lufs, texts, to16k
from r3lib import true_peak_db as tp_db

from measure_voices import one as measure_sound  # noqa: E402

warnings.filterwarnings("ignore")
CEILINGS = range(4000, 6501, 125)
ANCHORS = HERE / "anchors.json"
MEN = ("12-kokoro-lewis", "10-kokoro-george", "13-kokoro-daniel")
WOMEN = ("14-kokoro-emma", "15-kokoro-isabella")


def formants(path):
    """Median formants over voiced, loud frames. A formant tracker has to be told where the fifth formant
    ends (the "ceiling"), and the answer it gives leans on what it is told: with one ceiling for every
    voice, a voice whose formants had been raised 12% read as 3% up. So the ceiling is tried every 125 Hz
    from 4000 to 6500 and the one that gives the smoothest tracks is taken (the idea of Praat's FastTrack:
    a wrong ceiling makes the tracks jump between formants). With that, this machine's Kokoro men come out
    near 950 Hz spacing and its women near 1180, and a voice raised 12% reads 10% up."""
    snd = parselmouth.Sound(str(path))
    pitch = snd.to_pitch(time_step=0.01, pitch_floor=60, pitch_ceiling=420)
    inten = snd.to_intensity(time_step=0.01, minimum_pitch=60)
    ts = pitch.xs()
    f0 = pitch.selected_array["frequency"]
    db = np.array([inten.get_value(t) or np.nan for t in ts])
    ok = (f0 > 0) & (db > (np.nanmax(db) - 15))
    k = np.array([0.5, 1.5, 2.5, 3.5])
    best = None
    for ceiling in CEILINGS:
        fm = snd.to_formant_burg(time_step=0.01, max_number_of_formants=5, maximum_formant=float(ceiling))
        F = np.array([[fm.get_value_at_time(i, t) for i in (1, 2, 3, 4)] for t in ts])
        L = np.log(F[:, :3])
        d2 = np.abs(L[2:] - 2 * L[1:-1] + L[:-2])
        rough = float(np.nanmean(d2[ok[2:] & ok[1:-1] & ok[:-2]]))
        if best is None or rough < best[0]:
            best = (rough, ceiling, np.nanmedian(F[ok], axis=0))
    rough, ceiling, med = best
    dF = float((med * k).sum() / (k * k).sum())
    return dict(F1=round(float(med[0])), F2=round(float(med[1])), F3=round(float(med[2])), F4=round(float(med[3])),
                F123_mean=round(float(med[:3].mean())), dF=round(dF), vtl_cm=round(35000 / (2 * dF), 2),
                formant_ceiling=int(ceiling), formant_frames=int(ok.sum()))  # fmt: skip


def anchors():
    """dF of this machine's own men and women saying seam A (round one's Kokoro files), measured once."""
    if ANCHORS.exists():
        return json.loads(ANCHORS.read_text())
    voices = HERE.parent / "voices"
    out = {"men": {}, "women": {}}
    for group, ids in (("men", MEN), ("women", WOMEN)):
        for v in ids:
            for tag in TAGS:
                p = voices / f"{v}__{tag}.wav"
                out[group][f"{v}/{tag}"] = {
                    **formants(p),
                    "f0_hz": measure_sound(p, len(texts()[tag].split()))["pitch_hz"],
                }
    for tag in TAGS:
        out[tag] = {
            g: {
                "dF": round(float(np.mean([m["dF"] for k, m in out[g].items() if k.endswith(tag)]))),
                "F123_mean": round(float(np.mean([m["F123_mean"] for k, m in out[g].items() if k.endswith(tag)]))),
                "f0_hz": round(float(np.mean([m["f0_hz"] for k, m in out[g].items() if k.endswith(tag)]))),
            }
            for g in ("men", "women")
        }
    ANCHORS.write_text(json.dumps(out, indent=1) + "\n")
    return out


def acoustic(path, tag):
    """Everything measured of one file that needs no recogniser."""
    x, sr = sf.read(path, dtype="float32")
    s = measure_sound(path, len(texts()[tag].split()))
    f = formants(path)
    a = anchors()[tag]
    return dict(
        seconds=round(len(x) / sr, 3), lufs=round(lufs(x, sr) - PY_OFFSET, 2), tp=round(tp_db(x), 2),
        f0_hz=s["pitch_hz"], f0_sd_st=s["pitch_sd_semitones"], f0_span_st=s["pitch_span_semitones"],
        words_per_minute=s["words_per_minute"], voiced_share=s["voiced_share"], brightness_hz=s["brightness_hz"],
        **f, between=round((f["dF"] - a["men"]["dF"]) / (a["women"]["dF"] - a["men"]["dF"]), 2),
    )  # fmt: skip


def words_wrong(paths_tags):
    """For [(path, tag)]: what each of round two's two recognisers (Whisper medium.en the forgiving one,
    tiny.en the strict one, neither given the script) wrote differently from the line.
    [{medium: {heard, score, wrong: [[word, heard as]]}, tiny: {...}}], spellings of the same sounds not counted."""
    from build_page import lost_words
    from sweep import differing, hear

    audio = []
    for p, _ in paths_tags:
        x, sr = sf.read(p, dtype="float32")
        audio.append(to16k(x, sr))
    out = [{} for _ in paths_tags]
    for who in ("medium", "tiny"):
        for i, (text, score) in enumerate(hear(audio, who)):
            script = texts()[paths_tags[i][1]].split()
            d = differing(script, text)
            lost = lost_words({"lost": {who: [[script[j], g] for j, g in sorted(d.items())]}}, who)
            out[i][who] = dict(heard=text, score=score, wrong=lost)
    return out


assert r3lib.STEMS.parent == HERE
