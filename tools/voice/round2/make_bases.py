#!/usr/bin/env python3
"""Round two's base voices (AGE-173): every base in r2lib.BASES speaks seam A's close and opening,
slower than round one, and each is measured and listened to by the recogniser.

    ../../venv-voice/bin/python make_bases.py [base ...]      # from build/seymour-voice/round2
    ../../venv-voice/bin/python make_bases.py --pace          # Lewis and the George+Emma mix at five speeds

Writes stems/<base>/<line>/dry.wav (48 kHz mono, -16 LUFS, peaks under -1 dBTP: the time reference
for every other layer of that base), stems/<base>/<line>/words.json (the script's words with the
times the recogniser placed them at) and bases.json (pitch, pace, level, what was heard)."""

import difflib
import json
import sys

import numpy as np
import soundfile as sf
from r2lib import BASES, HERE, STEMS, TAGS, WORK, level, say, texts, to16k

sys.path.insert(0, str(HERE.parent))
from check_voices import NAMES, norm, place, same  # noqa: E402
from measure_voices import one as measure_sound  # noqa: E402

RAW = WORK / "raw"
PACE = HERE / "pace"
_model = None


def listen(x16k, times=True):
    """What the recogniser writes down, given no hint of the script: [{w, t0, t1}]."""
    global _model
    if _model is None:
        from faster_whisper import WhisperModel

        _model = WhisperModel("medium.en", device="cpu", compute_type="int8", cpu_threads=8)
    segs, _ = _model.transcribe(x16k, word_timestamps=times, condition_on_previous_text=False, beam_size=5)
    if times:
        return [dict(w=w.word.strip(), t0=round(w.start, 3), t1=round(w.end, 3)) for s in segs for w in s.words]
    return [dict(w=w) for s in segs for w in s.text.split()]


def compare(script, heard):
    """(ordinary words misheard, names misheard) between the script and what was heard."""
    a, b = [norm(w) for w in script], [norm(h["w"]) for h in heard]
    wrong, names = [], {}
    for op, i0, i1, j0, j1 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if op == "equal":
            continue
        was, got = " ".join(a[i0:i1]), " ".join(b[j0:j1])
        if any(n in was.split() for n in NAMES):
            names[was] = got
        elif not same(was, got):
            wrong.append([was, got])
    return wrong, names


def main():
    args = sys.argv[1:]
    RAW.mkdir(parents=True, exist_ok=True)
    if args and args[0] == "--pace":
        PACE.mkdir(exist_ok=True)
        text = texts()["A1-close"]
        rows = {}
        for base in ("lewis", "george+emma-0.6"):
            for speed in (0.8, 0.85, 0.9, 0.95, 1.0):
                name = f"{base}__speed{round(speed * 100):03d}__A1-close.wav"
                raw = RAW / f"r2-pace-{name}"
                say(base, text, raw, speed=speed)
                m = level(raw, PACE / name)
                rows[name] = {**m, "words_per_minute": round(len(text.split()) / m["seconds"] * 60)}
                print(f"  {name:<52} {m['seconds']:5.2f}s  {rows[name]['words_per_minute']} wpm  {m['lufs']:.1f} LUFS")
        (PACE / "pace.json").write_text(json.dumps(rows, indent=1) + "\n")
        return 0

    path = HERE / "bases.json"
    report = json.loads(path.read_text()) if path.exists() else {}
    for base in BASES:
        if args and base not in args:
            continue
        for tag in TAGS:
            text = texts()[tag]
            script = text.split()
            d = STEMS / base / tag
            d.mkdir(parents=True, exist_ok=True)
            raw = RAW / f"r2-{base}__{tag}.wav"
            say(base, text, raw)
            m = level(raw, d / "dry.wav")
            x, sr = sf.read(d / "dry.wav", dtype="float32")
            heard = listen(to16k(x, sr))
            wrong, names = compare(script, heard)
            placed = place(script, heard)
            (d / "words.json").write_text(json.dumps(placed, indent=0) + "\n")
            s = measure_sound(d / "dry.wav", len(script))
            report[f"{base}/{tag}"] = {
                **m, **s, "speed": BASES[base]["speed"], "words_wrong": wrong, "names_heard_as": names,
                "words_timed_by_guess": sum(1 for p in placed if p.get("guessed")),
            }  # fmt: skip
            print(f"  {base:<22} {tag}  {m['seconds']:5.2f}s  {s['pitch_hz']} Hz  span {s['pitch_span_semitones']} st  "
                  f"{s['words_per_minute']} wpm  bright {s['brightness_hz']} Hz  {m['lufs']:.1f} LUFS {m['tp']:.1f} dBTP  "
                  f"{'names ' + str(names) if names else ''} {'WRONG ' + str(wrong) if wrong else ''}", flush=True)  # fmt: skip
            path.write_text(json.dumps(report, indent=1) + "\n")
    return 0


if __name__ == "__main__":
    np.seterr(all="ignore")
    sys.exit(main())
