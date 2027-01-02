#!/usr/bin/env python3
"""Listen to every sample by measurement (AGE-173): a speech recogniser, given no hint of the
script, writes down what each file says, and that is compared with the words it was made from.

    build/venv-voice/bin/python build/seymour-voice/check_voices.py [id-prefix ...]

Writes voices/heard.json (per file: what was heard, how many of the script's words were missed,
how each name came out) and voices/words/<file>.json (the script's own words with the times the
recogniser placed them at, which is what the renders' captions are timed from). A recogniser is
not an ear: it says whether the words are there, not whether the voice is pleasant."""

import difflib
import json
import re
import subprocess
import sys

import numpy as np

from seamlib import VOICES, line_items

NAMES = ("seymour", "marcus", "ramsden", "abrar", "james")
# What a recogniser writes differently without having heard differently.
SAME = {
    "1": "one",
    "2": "two",
    "i": "eye",
    "backends": "back ends",
    "playstations": "play stations",
    "pass keys": "passkeys",
}


def same(was, got):
    a, b = (" ".join(SAME.get(w, w) for w in x.split()) for x in (was, got))
    a, b = SAME.get(a, a), SAME.get(b, b)
    return a.replace(" ", "") == b.replace(" ", "")


def norm(w):
    return re.sub(r"[^a-z0-9']", "", w.lower().replace("’", "'"))


def place(script_words, heard):
    """The script's words with times: the recogniser's where the two agree, spread evenly across
    the gap where they do not."""
    a = [norm(w) for w in script_words]
    b = [norm(h["w"]) for h in heard]
    out = [dict(w=w, t0=None, t1=None) for w in script_words]
    for tag, i0, i1, j0, _j1 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if tag == "equal":
            for k in range(i1 - i0):
                out[i0 + k]["t0"], out[i0 + k]["t1"] = heard[j0 + k]["t0"], heard[j0 + k]["t1"]
    end = heard[-1]["t1"] if heard else 0.0
    i = 0
    while i < len(out):
        if out[i]["t0"] is None:
            j = i
            while j < len(out) and out[j]["t0"] is None:
                j += 1
            left = out[i - 1]["t1"] if i else (heard[0]["t0"] if heard else 0.0)
            right = out[j]["t0"] if j < len(out) else end
            step = (right - left) / (j - i)
            for k in range(i, j):
                out[k]["t0"], out[k]["t1"] = round(left + step * (k - i), 3), round(left + step * (k - i + 1), 3)
                out[k]["guessed"] = True
            i = j
        else:
            i += 1
    return out


def main():
    from faster_whisper import WhisperModel

    only = sys.argv[1:]
    model = WhisperModel("medium.en", device="cpu", compute_type="int8", cpu_threads=8)
    texts = dict(line_items())
    heard_path = VOICES / "heard.json"
    report = json.loads(heard_path.read_text()) if heard_path.exists() else {}
    (VOICES / "words").mkdir(exist_ok=True)
    for wav in sorted(VOICES.glob("*.wav")):
        if only and not any(wav.name.startswith(o) for o in only):
            continue
        tag = wav.stem.split("__")[1]
        script = texts[tag].split()
        # decoded here: this faster-whisper and the PyAV that came with it disagree about av.open()
        pcm = subprocess.run(
            [
                "ffmpeg",
                "-nostdin",
                "-loglevel",
                "error",
                "-i",
                str(wav),
                "-ac",
                "1",
                "-ar",
                "16000",
                "-f",
                "f32le",
                "-",
            ],
            capture_output=True,
            check=True,
        ).stdout
        audio = np.frombuffer(pcm, dtype=np.float32)
        segs, _ = model.transcribe(audio, word_timestamps=True, condition_on_previous_text=False, beam_size=5)
        heard = [dict(w=w.word.strip(), t0=round(w.start, 3), t1=round(w.end, 3)) for s in segs for w in s.words]
        a, b = [norm(w) for w in script], [norm(h["w"]) for h in heard]
        sm = difflib.SequenceMatcher(None, a, b, autojunk=False)
        wrong, names = [], {}
        for op, i0, i1, j0, j1 in sm.get_opcodes():
            if op == "equal":
                continue
            was, got = " ".join(a[i0:i1]), " ".join(b[j0:j1])
            if any(n in was.split() for n in NAMES):
                names[was] = got
            elif not same(was, got):
                wrong.append([was, got])
        placed = place(script, heard)
        (VOICES / "words" / f"{wav.stem}.json").write_text(json.dumps(placed, indent=0) + "\n")
        report[wav.name] = {
            "heard": " ".join(h["w"] for h in heard),
            "script_words": len(script),
            "words_wrong": wrong,
            "names_heard_as": names,
            "words_timed_by_guess": sum(1 for p in placed if p.get("guessed")),
        }
        flag = "" if not wrong else f"  WRONG {wrong}"
        print(f"  {wav.name:<52} names {names or 'as written'}{flag}")
    heard_path.write_text(json.dumps(dict(sorted(report.items())), indent=1) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
