#!/usr/bin/env python3
"""Check every test render by measurement (AGE-173). Writes renders/checks.json and prints a line a film.

For each renders/<name>/<line>/seam.json:

  picture   the film is 1920x1080 at 24 frames a second with 48 kHz stereo sound; card.mp4 lasts what seam.json says
  captions  captions.vtt holds the same cues as seam.json, each in Seymour's voice tag, in order, none overlapping,
            and together they are the line word for word
  timing    (spoken) every sentence's first word is captioned where the sound of it starts: the cue time against the
            nearest rise out of silence in voice.wav, found from the sound alone
  placing   (spoken) the voice sits in the film where seam.json says: found by sliding voice.wav along the film's sound
  levels    the talk beside the seam and Seymour's line, each measured in the film

    ../venv-voice/bin/python check_renders.py
"""

import json
import re
import subprocess
import sys

import numpy as np
import soundfile as sf
from scipy.signal import correlate

from seamlib import RENDERS, WORK, measure


def probe(path):
    r = subprocess.run(
        ["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)],
        capture_output=True,
        text=True,
        check=True,
    )
    d = json.loads(r.stdout)
    v = next((s for s in d["streams"] if s["codec_type"] == "video"), None)
    a = next((s for s in d["streams"] if s["codec_type"] == "audio"), None)
    return dict(
        seconds=round(float(d["format"]["duration"]), 2),
        size=[v["width"], v["height"]] if v else None,
        fps=v["r_frame_rate"] if v else None,
        audio=[int(a["sample_rate"]), a["channels"]] if a else None,
    )


def sound(path, ss=None, t=None, rate=8000):
    cmd = ["ffmpeg", "-nostdin", "-loglevel", "error"]
    if ss is not None:
        cmd += ["-ss", f"{ss:.3f}"]
    if t is not None:
        cmd += ["-t", f"{t:.3f}"]
    cmd += ["-i", str(path), "-ac", "1", "-ar", str(rate), "-f", "f32le", "-"]
    return np.frombuffer(subprocess.run(cmd, capture_output=True, check=True).stdout, dtype=np.float32)


def window_lufs(path, ss, t, name):
    seg = WORK / f"_chk_{name}.wav"
    subprocess.run(
        [
            "ffmpeg",
            "-nostdin",
            "-y",
            "-loglevel",
            "error",
            "-ss",
            f"{ss:.2f}",
            "-t",
            f"{t:.2f}",
            "-i",
            str(path),
            str(seg),
        ],
        check=True,
    )
    m = measure(seg)
    seg.unlink(missing_ok=True)
    return m["lufs"] if m else None


def vtt_cues(path):
    out = []
    for a, b, body in re.findall(
        r"(\d\d:\d\d:\d\d\.\d\d\d) --> (\d\d:\d\d:\d\d\.\d\d\d)\n(.+?)(?:\n\n|\Z)",
        path.read_text(encoding="utf-8"),
        re.S,
    ):
        secs = [sum(float(x) * m for x, m in zip(t.split(":"), (3600, 60, 1), strict=True)) for t in (a, b)]
        out.append(
            dict(
                t0=secs[0], t1=secs[1], voiced=body.startswith("<v Seymour>"), text=re.sub(r"<[^>]+>", "", body).strip()
            )
        )
    return out


def onsets(x, rate):
    """Times at which the sound rises out of at least 0.18 s of quiet."""
    hop = rate // 100
    rms = np.array([np.sqrt((x[i : i + hop] ** 2).mean()) for i in range(0, len(x) - hop, hop)])
    loud = rms > rms.max() * 10 ** (-32 / 20)
    out, quiet = [], 18
    for i, on in enumerate(loud):
        if on and quiet >= 18:
            out.append(i / 100)
        quiet = 0 if on else quiet + 1
    return out


def main():
    report = {}
    for sj in sorted(RENDERS.glob("*/*/seam.json")):
        s = json.loads(sj.read_text())
        piece = sj.parent
        name = f"{piece.parent.name}/{piece.name}"
        film = RENDERS / s["film"]["file"]
        marks = s["film"]["marks"]
        c = {}
        p = probe(film)
        c["film"] = p
        c["picture_ok"] = p["size"] == [1920, 1080] and p["fps"] == "24/1" and p["audio"] == [48000, 2]
        card = probe(piece / "card.mp4")
        c["card_seconds"] = card["seconds"]
        c["card_ok"] = abs(card["seconds"] - s["seam_seconds"]) <= 0.05 and card["size"] == [1920, 1080]

        cues = vtt_cues(piece / "captions.vtt")
        same_times = len(cues) == len(s["cues"]) and all(
            abs(a["t0"] - b["t0"]) < 0.002 and abs(a["t1"] - b["t1"]) < 0.002
            for a, b in zip(cues, s["cues"], strict=False)
        )
        in_order = all(a["t1"] <= b["t0"] + 1e-6 for a, b in zip(cues, cues[1:], strict=False))
        inside = cues[0]["t0"] >= s["lead_seconds"] - 0.01 and cues[-1]["t1"] <= s["seam_seconds"] + 0.001
        c["captions"] = dict(
            cues=len(cues),
            same_as_seam_json=same_times,
            all_in_seymours_voice=all(q["voiced"] for q in cues),
            in_order_no_overlap=in_order,
            inside_the_seam=inside,
            word_for_word=" ".join(q["text"] for q in cues) == s["words"],
            longest_cue_chars=max(len(q["text"]) for q in cues),
            shortest_cue_seconds=round(min(q["t1"] - q["t0"] for q in cues), 2),
        )
        c["captions_ok"] = all(v for k, v in c["captions"].items() if isinstance(v, bool))

        a0, a1 = marks["line"]
        if s.get("voice_file"):
            v48, sr = sf.read(piece / "voice.wav", dtype="float32")
            mono = v48.mean(axis=1)
            found = onsets(mono, sr)
            starts = [w for i, w in enumerate(s["words_timed"]) if i == 0 or s["words_timed"][i - 1]["w"][-1] in ".?!"]
            diffs = [min(abs((w["t0"] - s["lead_seconds"]) - o) for o in found) for w in starts]
            c["timing"] = dict(
                sentences=len(starts), worst_ms=round(max(diffs) * 1000), mean_ms=round(float(np.mean(diffs)) * 1000)
            )
            c["timing_ok"] = max(diffs) <= 0.12
            v8 = sound(piece / "voice.wav")
            f8 = sound(film, a0 - 1.0, (a1 - a0) + 2.0)
            lag = (int(np.argmax(correlate(f8, v8, mode="valid", method="fft"))) / 8000) - 1.0
            c["placing_ms"] = round(lag * 1000)
            c["placing_ok"] = abs(lag) <= 0.03
        if (piece / "sound.wav").exists():
            # what AGE-169's `episode.py seam` is handed: one sound file as long as the picture, and the words
            # timed from the start of that file
            snd, ssr = sf.read(piece / "sound.wav", dtype="float32")
            cj = json.loads((piece / "cues.json").read_text())
            found = onsets(snd.mean(axis=1), ssr)
            starts = [w for i, w in enumerate(cj) if i == 0 or cj[i - 1]["w"][-1] in ".?!"]
            worst = max(min(abs(w["t0"] - o) for o in found) for w in starts)
            c["sound"] = dict(
                seconds=round(len(snd) / ssr, 3),
                as_long_as_the_picture=abs(len(snd) / ssr - card["seconds"]) <= 0.05,
                rate_and_channels=[ssr, snd.shape[1]],
                cues_say_the_words=" ".join(w["w"] for w in cj) == s["words"],
                cues_inside_the_sound=cj[0]["t0"] >= 0 and cj[-1]["t1"] <= len(snd) / ssr,
                cues_in_order=all(x["t0"] <= x["t1"] <= y["t0"] + 1e-6 for x, y in zip(cj, cj[1:], strict=False)),
                sentence_starts_within_ms=round(worst * 1000),
                lufs=measure(piece / "sound.wav")["lufs"],
            )
            c["sound_ok"] = all(v for v in c["sound"].values() if isinstance(v, bool)) and worst <= 0.12
        talk = (
            (0.0, marks["talk_ends"])
            if "talk_ends" in marks
            else (marks["talk_starts"] + 0.6, p["seconds"] - marks["talk_starts"] - 0.6)
        )
        c["levels"] = dict(
            talk_lufs=window_lufs(film, talk[0], talk[1], "talk"),
            seymour_lufs=s["film"]["line_window_measured"]["lufs"],
            whole_film_lufs=s["film"]["measured"]["lufs"],
            whole_film_peak_dbtp=s["film"]["measured"]["tp"],
        )
        c["peak_ok"] = c["levels"]["whole_film_peak_dbtp"] <= -1.0
        report[name] = c
        oks = {k: v for k, v in c.items() if k.endswith("_ok")}
        print(f"{name:52s} {'ok ' if all(oks.values()) else 'LOOK'}  {p['seconds']:5.1f}s  talk {c['levels']['talk_lufs']} LUFS  "
              f"Seymour {c['levels']['seymour_lufs']} LUFS  peak {c['levels']['whole_film_peak_dbtp']} dBTP  "
              + (f"sentence starts within {c['timing']['worst_ms']} ms  voice placed {c['placing_ms']:+d} ms  " if "timing" in c else "")
              + " ".join(k for k, v in oks.items() if not v))  # fmt: skip
    (RENDERS / "checks.json").write_text(json.dumps(report, indent=1) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
