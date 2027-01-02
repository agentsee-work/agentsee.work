#!/usr/bin/env python3
"""What can be seen, not heard, of what moving a voice did to it (AGE-173, round three): the moved voice
against its original, frame by frame. Writes check/artefacts-<name>.json.

    ../../venv-voice/bin/python artefacts.py noir-cool-up4.5-f12
"""

import json
import sys

import numpy as np
import parselmouth
import soundfile as sf
from r3lib import HERE, PY_OFFSET, STEMS, TAGS, lufs, true_peak_db


def track(path):
    s = parselmouth.Sound(str(path))
    p = s.to_pitch(time_step=0.01, pitch_floor=60, pitch_ceiling=420)
    h = s.to_harmonicity_cc(time_step=0.01, minimum_pitch=60)
    return p.selected_array["frequency"], np.array([h.get_value(t) or np.nan for t in p.xs()])


def main():
    name = sys.argv[1]
    cand = json.loads((HERE / "candidates.json").read_text())
    c = next(x for x in cand["candidates"] if x["name"] == name)
    want = 2 ** (c["semitones_up"] / 12)
    out = dict(
        name=name,
        of=c["of"],
        asked=dict(pitch_ratio=round(want, 4), formant_ratio=1 + c["formants_up_pct"] / 100),
        halves={},
    )
    for tag in TAGS:
        a, sr = sf.read(STEMS / c["of"] / tag / "dry.wav", dtype="float64")
        b, _ = sf.read(STEMS / name / tag / "dry.wav", dtype="float64")
        fa, ha = track(STEMS / c["of"] / tag / "dry.wav")
        fb, hb = track(STEMS / name / tag / "dry.wav")
        n = min(len(fa), len(fb))
        fa, fb, ha, hb = fa[:n], fb[:n], ha[:n], hb[:n]
        both = (fa > 0) & (fb > 0)
        r = fb[both] / fa[both]
        off = np.abs(12 * np.log2(r / want))
        octave = (np.abs(12 * np.log2(r / want)) > 9).sum()
        env = lambda x: np.sqrt((x[: len(x) // 480 * 480].reshape(-1, 480) ** 2).mean(axis=1))  # noqa: E731
        ea, eb = env(a), env(b)
        loud = ea > ea.max() * 10 ** (-40 / 20)
        spec = lambda x: np.abs(np.fft.rfft(x * np.hanning(len(x)))) ** 2  # noqa: E731
        f = np.fft.rfftfreq(len(a), 1 / sr)
        sa, sb = spec(a), spec(b)
        share = lambda s, lo, hi: float(10 * np.log10(s[(f >= lo) & (f < hi)].sum() / s.sum()))  # noqa: E731, B023
        out["halves"][tag] = dict(
            frames_voiced_in_original=int((fa > 0).sum()), frames_voiced_in_moved=int((fb > 0).sum()),
            voiced_only_in_original=int(((fa > 0) & (fb == 0)).sum()), voiced_only_in_moved=int(((fa == 0) & (fb > 0)).sum()),
            pitch_ratio_median=round(float(np.median(r)), 4),
            frames_more_than_half_a_semitone_off_pct=round(float(100 * (off > 0.5).mean()), 1),
            frames_more_than_two_semitones_off_pct=round(float(100 * (off > 2).mean()), 1),
            frames_an_octave_off=int(octave),
            harmonics_to_noise_db_original=round(float(np.nanmedian(ha[both])), 1), harmonics_to_noise_db_moved=round(float(np.nanmedian(hb[both])), 1),
            loudness_envelope_correlation=round(float(np.corrcoef(ea[loud], eb[loud])[0, 1]), 3),
            envelope_db_difference_p95=round(float(np.percentile(np.abs(20 * np.log10((eb[loud] + 1e-6) / (ea[loud] + 1e-6))), 95)), 1),
            energy_db_of_whole={band: [round(share(sa, lo, hi), 1), round(share(sb, lo, hi), 1)] for band, (lo, hi) in
                                {"under 100 Hz": (0, 100), "4 to 8 kHz": (4000, 8000), "8 to 12 kHz": (8000, 12000), "over 12 kHz": (12000, 24000)}.items()},
            lufs=[round(lufs(a.astype(np.float32), sr) - PY_OFFSET, 2), round(lufs(b.astype(np.float32), sr) - PY_OFFSET, 2)],
            true_peak_db=[round(true_peak_db(a.astype(np.float32)), 2), round(true_peak_db(b.astype(np.float32)), 2)],
            crest_db=[round(float(20 * np.log10(np.abs(x).max() / np.sqrt((x**2).mean()))), 1) for x in (a, b)],
        )  # fmt: skip
    (HERE / "check").mkdir(exist_ok=True)
    (HERE / "check" / f"artefacts-{name}.json").write_text(json.dumps(out, indent=1) + "\n")
    print(json.dumps(out, indent=1))
    return 0


if __name__ == "__main__":
    np.seterr(all="ignore")
    sys.exit(main())
