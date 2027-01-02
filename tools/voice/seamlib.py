"""Shared by the AGE-173 prototype scripts in this folder: where things are, the show's level, and
measuring a file the way tools/eplib.py does (loudnorm's first pass as the scanner).

Nothing here writes outside build/seymour-voice/."""

import json
import pathlib
import re
import subprocess

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parent.parent  # the main checkout; build/ is untracked
VOICES = HERE / "voices"
WORK = HERE / "work"
MODELS = HERE / "models"
RENDERS = HERE / "renders"

RATE = 48000  # the show's sample rate
# tools/assemble.py: the dialogue bus and the whole mix are normalised to -16 LUFS, peaks under -1 dBTP.
TARGET_LUFS, TARGET_TP = -16.0, -1.0


def lines():
    return json.loads((HERE / "lines.json").read_text(encoding="utf-8"))


def line_items(seams=None):
    """[(tag, text)] in the order the files sort: A1-close, A2-open, B1-close, ..."""
    out = []
    for key, seam in lines()["seams"].items():
        if seams and key not in seams:
            continue
        out.append((f"{key}1-close", seam["close"]))
        out.append((f"{key}2-open", seam["open"]))
    return out


def spoken(text):
    """The words as the local engines are given them: lines.json "say" respells the few that
    espeak-ng's phonemes get wrong. What is shown and captioned is always the line as written."""
    for was, now in lines().get("say", {}).items():
        if was != "note":
            text = text.replace(was, now)
    return text


def measure(path):
    """Integrated loudness, true peak and range of a file, by scanning it."""
    r = subprocess.run(
        [
            "ffmpeg",
            "-nostdin",
            "-i",
            str(path),
            "-af",
            "loudnorm=I=-16:TP=-1:LRA=11:print_format=json",
            "-f",
            "null",
            "-",
        ],
        capture_output=True,
        text=True,
    )
    blocks = re.findall(r"\{[^{}]*\"input_i\"[^{}]*\}", r.stderr, re.S)
    if not blocks:
        return None
    m = json.loads(blocks[-1])
    return {"lufs": float(m["input_i"]), "tp": float(m["input_tp"]), "lra": float(m["input_lra"])}


def duration(path):
    r = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
        capture_output=True,
        text=True,
    )
    return float(r.stdout.strip())


def ff(*args):
    r = subprocess.run(
        ["ffmpeg", "-nostdin", "-y", "-loglevel", "error", *map(str, args)], capture_output=True, text=True
    )
    if r.returncode != 0:
        raise RuntimeError(f"ffmpeg failed: {r.stderr[-800:]}")


def level(src, dst, fx=None):
    """`src` as 48 kHz mono 16-bit at the show's dialogue level, silence trimmed to a short pad at
    each end, with an optional effect chain first. Gain is linear; only a file whose peaks the gain
    would push past the ceiling takes a limiter, and the result is measured again either way."""
    tmp = WORK / f"_lvl_{dst.stem}.wav"
    trim = (
        "silenceremove=start_periods=1:start_threshold=-50dB:start_silence=0.12,"
        "areverse,silenceremove=start_periods=1:start_threshold=-50dB:start_silence=0.2,areverse"
    )
    chain = f"aresample={RATE},highpass=f=70,{trim}"
    if fx and fx.startswith("complex:"):
        # a filter graph that takes [0:a] and ends in [fx]
        ff("-i", src, "-filter_complex", f"{fx[8:]};[fx]{chain}[out]", "-map", "[out]", "-ac", 1, "-ar", RATE, tmp)
    else:
        ff("-i", src, "-af", f"{fx},{chain}" if fx else chain, "-ac", 1, "-ar", RATE, tmp)
    m = measure(tmp)
    gain = TARGET_LUFS - m["lufs"]
    limited = m["tp"] + gain > TARGET_TP
    # The limiter works at four times the rate, so the peaks it holds are the ones a true-peak
    # meter reads; what it takes off the loudness is put back before it, and measured again.
    limit = f",aresample={RATE * 4},alimiter=limit={10 ** ((TARGET_TP - 0.4) / 20):.4f}:attack=2:release=40:level=false"
    for _ in range(5):
        af = f"volume={gain:.2f}dB" + (limit if limited else "")
        ff("-i", tmp, "-af", af, "-ac", 1, "-ar", RATE, "-c:a", "pcm_s16le", dst)
        got = measure(dst)
        if abs(got["lufs"] - TARGET_LUFS) <= 0.15 and got["tp"] <= TARGET_TP:
            break
        limited = limited or got["tp"] > TARGET_TP
        gain += TARGET_LUFS - got["lufs"]
    got["limited"] = limited
    tmp.unlink(missing_ok=True)
    got["seconds"] = round(duration(dst), 2)
    return got
