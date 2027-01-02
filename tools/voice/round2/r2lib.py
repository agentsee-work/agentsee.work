"""Round two of Seymour's voice (AGE-173): the bases, the robot under the voice, the lens, and the
settings string that names one combination. Shared by the scripts in this folder and by
../seam_render.py. Nothing here writes outside build/seymour-voice/, and nothing leaves the machine.

A voice in round two is three time-aligned layers of the same line:

  dry     a Kokoro voice (or a mix of two), spoken slower than round one, untreated
  lens    the dry layer through round one's "lens" (two semitones down, formants kept, doubled)
  robot   a channel vocoder: the dry layer's spectral shape, band by band, imposed on a fixed note

and a setting says which of the first two is heard, which robot, and how much of it:

  lewis+emma-0.6 · carrier E2 saw · wet 0.55 · lens off

`wet` is an equal-power mix: the voice layer is multiplied by cos(wet·π/2), the robot by
sin(wet·π/2). `bands N` and `sharp N` may follow when they are not the defaults.
"""

import json
import pathlib
import re
import subprocess
import sys

import numpy as np
import soundfile as sf
from scipy.ndimage import minimum_filter1d, uniform_filter1d
from scipy.signal import butter, correlate, resample_poly, sosfiltfilt

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from seamlib import MODELS, RATE, WORK, ff, level, lines, spoken  # noqa: E402

STEMS = HERE / "stems"
TARGET = -16.0
PY_OFFSET = 0.18  # pyloudnorm reads this much higher than ffmpeg's loudnorm scan on these files (measured)
CEILING = -1.4  # dBTP, as round one's files
SEP = " · "

# ── the bases ────────────────────────────────────────────────────────────────
# Kokoro-82M's British voices, alone or mixed (the number is the share of the first voice in the
# mix of the two style vectors). Round one spoke at speed 1.0 (Lewis 0.98) with 0.38 s between
# sentences; round two is slower and leaves longer pauses: the "noir" delivery, as far as this
# engine has one. It has no control of pitch or mood.
PAUSE = dict(sentence_pause=0.5, clause_pause=0.16)
BASES = {
    "lewis": dict(voice="bm_lewis", speed=0.9),
    "george": dict(voice="bm_george", speed=0.9),
    "daniel": dict(voice="bm_daniel", speed=0.85),
    "george+emma-0.7": dict(voice=("bm_george", "bf_emma", 0.7), speed=0.9),
    "george+emma-0.6": dict(voice=("bm_george", "bf_emma", 0.6), speed=0.9),
    "george+emma-0.5": dict(voice=("bm_george", "bf_emma", 0.5), speed=0.9),
    "lewis+emma-0.6": dict(voice=("bm_lewis", "bf_emma", 0.6), speed=0.9),
    "lewis+emma-0.5": dict(voice=("bm_lewis", "bf_emma", 0.5), speed=0.9),
    "lewis+emma-0.4": dict(voice=("bm_lewis", "bf_emma", 0.4), speed=0.9),
    "daniel+emma-0.6": dict(voice=("bm_daniel", "bf_emma", 0.6), speed=0.86),
    "daniel+emma-0.5": dict(voice=("bm_daniel", "bf_emma", 0.5), speed=0.86),
    "daniel+isabella-0.5": dict(voice=("bm_daniel", "bf_isabella", 0.5), speed=0.86),
    "george+isabella-0.6": dict(voice=("bm_george", "bf_isabella", 0.6), speed=0.9),
    "lewis+isabella-0.5": dict(voice=("bm_lewis", "bf_isabella", 0.5), speed=0.9),
    "george+lily-0.6": dict(voice=("bm_george", "bf_lily", 0.6), speed=0.9),
    "lewis+alice-0.5": dict(voice=("bm_lewis", "bf_alice", 0.5), speed=0.9),
}
TAGS = ("A1-close", "A2-open")

# ── the robot ────────────────────────────────────────────────────────────────
# The carrier is a held note. The bed is in E (its bass walks down from E2), so E and B sit in it.
NOTES = {
    "E2": [82.41],
    "B2": [123.47],
    "E2+B2": [82.41, 123.47],  # a fifth
    "E3": [164.81],  # an octave up: where the mixed voices' own pitch sits
}
# Three waves for the channel vocoder, and "phase": round one's robot (the one under voices 42 and
# 45), which is not a vocoder at all. It throws away the phase of every short-time spectrum, so each
# frame becomes one click shaped like the voice's whole spectrum, and the clicks come at a fixed
# rate: that rate is the note. Round one's came 187.5 times a second (between F sharp and G); here
# they are retuned to the bed's key. It keeps much finer detail of the voice than twenty bands do.
WAVES = ("saw", "pulse", "soft", "phase")
BANDS = 20  # the default number of bands (see sweep.json for why)
SHARP = 2  # Butterworth order of each band filter, run forwards and backwards (so 24 dB an octave)
F_LO, F_HI = 90.0, 9500.0
HISS_FROM = 3000.0  # bands centred above this also carry noise, so s, sh, t and k survive

_kokoro = None
_carriers = {}


def kokoro():
    global _kokoro
    if _kokoro is None:
        from kokoro_onnx import Kokoro

        _kokoro = Kokoro(str(MODELS / "kokoro-v1.0.onnx"), str(MODELS / "voices-v1.0.bin"))
    return _kokoro


def say(base, text, out, speed=None):
    """One line in a base voice, untreated, as Kokoro gives it (24 kHz)."""
    b = BASES[base]
    k = kokoro()
    voice = b["voice"]
    if isinstance(voice, tuple):
        a, c, w = voice
        voice = (k.get_voice_style(a) * w + k.get_voice_style(c) * (1 - w)).astype(np.float32)
    samples, sr = k.create(spoken(text), voice=voice, speed=speed or b["speed"], lang="en-gb", **PAUSE)
    sf.write(out, samples, sr, subtype="PCM_16")


# ── loudness, measured here so nothing is trimmed or moved in time ───────────

_meter = None


def lufs(x, sr=RATE):
    global _meter
    import pyloudnorm

    if _meter is None:
        _meter = pyloudnorm.Meter(sr)
    return float(_meter.integrated_loudness(x.astype(np.float64)))


def true_peak_db(x):
    up = resample_poly(x, 4, 1)
    return float(20 * np.log10(max(1e-9, np.abs(up).max())))


def limit(x, sr=RATE, ceiling_db=CEILING):
    """A look-ahead limiter with no delay: the gain dips around each peak over 4 ms and the file
    stays sample for sample where it was."""
    c = 10 ** (ceiling_db / 20)
    up = np.abs(resample_poly(x, 4, 1))
    peak = up[: len(x) * 4].reshape(-1, 4).max(axis=1)
    need = np.minimum(1.0, c / np.maximum(peak, 1e-9))
    w = int(sr * 0.004) | 1
    g = uniform_filter1d(minimum_filter1d(need, size=w), size=w)
    return (x * g).astype(np.float32)


def to_level(x, sr=RATE, target=TARGET):
    """`x` at the show's dialogue level with peaks under the ceiling, not moved in time.
    Returns (samples, {lufs, tp})."""
    x = x.astype(np.float32)
    for _ in range(4):
        x = x * 10 ** ((target + PY_OFFSET - lufs(x, sr)) / 20)
        if true_peak_db(x) > CEILING:
            x = limit(x, sr)
        got = lufs(x, sr)
        if abs(got - target - PY_OFFSET) <= 0.1 and true_peak_db(x) <= CEILING + 0.05:
            break
    return x, {"lufs": round(lufs(x, sr) - PY_OFFSET, 2), "tp": round(true_peak_db(x), 2)}


# ── the robot layer ──────────────────────────────────────────────────────────


def carrier(n, note, wave, sr=RATE):
    """`n` samples of the held note: harmonics added up to 11 kHz, so nothing folds back.
    saw: every harmonic at 1/k. pulse: a quarter-width pulse (every fourth harmonic missing, hollow).
    soft: harmonics at 1/k^1.6, rounder and darker than the saw."""
    key = (note, wave)
    if key not in _carriers or len(_carriers[key]) < n:
        m = max(n, 34 * sr)
        t = np.arange(m) / sr
        out = np.zeros(m)
        for i, f in enumerate(NOTES[note]):
            ph = 2 * np.pi * f * t + 0.7 * i
            for k in range(1, int(11000 // f) + 1):
                amp = {"saw": 1 / k, "pulse": np.sin(np.pi * k * 0.25) / k * 1.3, "soft": 1 / k**1.6}[wave]
                if abs(amp) > 1e-6:
                    out += amp * np.sin(k * ph)
        _carriers[key] = (out / len(NOTES[note])).astype(np.float32)
    return _carriers[key][:n]


def _edges(bands):
    return np.geomspace(F_LO, F_HI, bands + 1)


_bandcar = {}
N_MAX = 34 * RATE  # no line here is longer


def analyse(x, bands=BANDS, sharp=SHARP, sr=RATE):
    """The voice's loudness in each band, followed 35 times a second: (bands, samples)."""
    x = x.astype(np.float64)
    env_lp = butter(2, 35.0, btype="low", fs=sr, output="sos")
    edges = _edges(bands)
    out = np.zeros((bands, len(x)), dtype=np.float32)
    for b, (lo, hi) in enumerate(zip(edges[:-1], edges[1:], strict=True)):
        sos = butter(sharp, [lo, hi], btype="band", fs=sr, output="sos")
        out[b] = np.maximum(sosfiltfilt(env_lp, np.abs(sosfiltfilt(sos, x))), 0.0)
    return out


def band_carrier(note, wave, bands=BANDS, sharp=SHARP, sr=RATE):
    """The held note split into the same bands, each evened out against a saw's own level in that
    band (so a saw comes out with the voice's spectral shape and the other waves keep their own
    colour on top of it), with noise added in the top bands: (bands, N_MAX)."""
    key = (note, wave, bands, sharp)
    if key not in _bandcar:
        car = carrier(N_MAX, note, wave, sr).astype(np.float64)
        ref = carrier(N_MAX, note, "saw", sr).astype(np.float64)
        noise = np.random.default_rng(1973).standard_normal(N_MAX)
        edges = _edges(bands)
        out = np.zeros((bands, N_MAX), dtype=np.float32)
        for b, (lo, hi) in enumerate(zip(edges[:-1], edges[1:], strict=True)):
            if hi < NOTES[note][0] * 0.9:
                continue  # below the note there is nothing to shape
            sos = butter(sharp, [lo, hi], btype="band", fs=sr, output="sos")
            c = sosfiltfilt(sos, car)
            r = np.sqrt(np.mean(sosfiltfilt(sos, ref) ** 2)) + 1e-9
            if np.sqrt(lo * hi) >= HISS_FROM:
                nz = sosfiltfilt(sos, noise)
                c = 0.5 * c + r * nz / (np.sqrt(np.mean(nz**2)) + 1e-9)
            out[b] = c / r
        if len(_bandcar) >= 14:
            _bandcar.pop(next(iter(_bandcar)))  # 130 MB each at 20 bands
        _bandcar[key] = out
    return _bandcar[key]


def robot_phase(x, note="E3", sr=RATE):
    """Round one's robot at a chosen note: frames one period of the note apart, each rebuilt from
    its magnitudes alone (so it collapses to a click at the frame's centre), overlapped and added.
    In time with `x`: every frame is centred where it was taken."""
    x = x.astype(np.float64)
    out = np.zeros(len(x))
    for f in NOTES[note]:
        hop = int(round(sr / f))
        n = max(1024, 2 * hop)
        n += n % 2
        win = np.hanning(n + 1)[:-1]
        pad = np.concatenate([np.zeros(n), x, np.zeros(n)])
        y = np.zeros(len(pad))
        norm = np.zeros(len(pad))
        for i in range(0, len(pad) - n, hop):
            frame = np.fft.fftshift(np.fft.irfft(np.abs(np.fft.rfft(pad[i : i + n] * win)), n))
            y[i : i + n] += frame * win
            norm[i : i + n] += win * win
        out += (y / np.maximum(norm, 1e-3))[n : n + len(x)]
    return (out / len(NOTES[note])).astype(np.float32)


def robot(x, note="E2", wave="saw", bands=BANDS, sharp=SHARP, sr=RATE, envs=None):
    """The voice `x` as a channel vocoder hears it: its loudness in each of `bands` bands imposed on
    the held note. Every filter runs forwards and backwards, so the result is exactly in time with
    `x`. Pass `envs` (from analyse) when making several robots of one voice."""
    if wave == "phase":
        return robot_phase(x, note, sr)
    envs = analyse(x, bands, sharp, sr) if envs is None else envs
    n = envs.shape[1]
    return np.einsum("bn,bn->n", envs, band_carrier(note, wave, bands, sharp, sr)[:, :n]).astype(np.float32)


# ── the lens ─────────────────────────────────────────────────────────────────
LENS = (
    "rubberband=pitch=0.891:formant=preserved,chorus=0.7:0.85:28|41:0.22|0.16:0.25|0.31:1.1|0.7,"
    "aecho=0.85:0.6:14:0.18,highpass=f=100,lowpass=f=8000"
)


def lens(dry_path, sr=RATE):
    """Round one's lens on a dry stem, brought back into time with it (the pitch shifter and the
    resampler each move the sound by a few milliseconds)."""
    tmp = WORK / f"_lens_{dry_path.parent.parent.name}_{dry_path.parent.name}.wav"
    ff("-i", dry_path, "-af", LENS, "-ac", 1, "-ar", sr, "-c:a", "pcm_s16le", tmp)
    y, _ = sf.read(tmp, dtype="float32")
    x, _ = sf.read(dry_path, dtype="float32")
    tmp.unlink(missing_ok=True)
    lag = align_lag(x, y, sr)
    y = np.concatenate([np.zeros(max(0, -lag), dtype=np.float32), y[max(0, lag) :]])
    y = np.concatenate([y, np.zeros(max(0, len(x) - len(y)), dtype=np.float32)])[: len(x)]
    return y, lag


def align_lag(x, y, sr=RATE):
    """How many samples `y` is late against `x` (negative: early), from their loudness envelopes."""

    def env(s):
        e = np.abs(s[: len(s) // 48 * 48]).reshape(-1, 48).mean(axis=1)  # 1 ms steps
        return e - e.mean()

    a, b = env(x), env(y)
    m = min(len(a), len(b))
    c = correlate(b[:m], a[:m], mode="full", method="fft")
    mid = m - 1
    span = 200  # look within 200 ms
    k = int(np.argmax(c[mid - span : mid + span + 1])) - span
    return k * 48


# ── settings ─────────────────────────────────────────────────────────────────


def parse(setting):
    """'lewis+emma-0.6 · carrier E2 saw · wet 0.55 · lens off' → a dict. Dots, commas, bars or
    semicolons may separate the parts; anything left out takes its default."""
    parts = [p.strip() for p in re.split(r"\s*[·•|;,]\s*", setting.strip()) if p.strip()]
    s = dict(base=parts[0], note="E2", wave="saw", wet=0.5, lens=False, bands=BANDS, sharp=SHARP)
    for p in parts[1:]:
        w = p.split()
        if w[0] == "carrier":
            s["note"], s["wave"] = w[1], (w[2] if len(w) > 2 else "saw")
        elif w[0] == "wet":
            s["wet"] = float(w[1])
        elif w[0] == "lens":
            s["lens"] = w[1] == "on"
        elif w[0] == "bands":
            s["bands"] = int(w[1])
        elif w[0] == "sharp":
            s["sharp"] = int(w[1])
        else:
            raise ValueError(f"not understood in a voice setting: {p!r}")
    if s["note"] not in NOTES or s["wave"] not in WAVES:
        raise ValueError(f"carrier is one of {', '.join(NOTES)} and {', '.join(WAVES)}")
    if not 0 <= s["wet"] <= 1:
        raise ValueError("wet is between 0 and 1")
    return s


def show(s):
    out = [s["base"], f"carrier {s['note']} {s['wave']}", f"wet {s['wet']:.2f}", f"lens {'on' if s['lens'] else 'off'}"]
    if s.get("bands", BANDS) != BANDS:
        out.append(f"bands {s['bands']}")
    if s.get("sharp", SHARP) != SHARP:
        out.append(f"sharp {s['sharp']}")
    return SEP.join(out)


def slug(s):
    """A setting as a file name."""
    out = f"{s['base']}_{s['note']}-{s['wave']}_wet{round(s['wet'] * 100):03d}" + ("_lens" if s["lens"] else "")
    if s.get("bands", BANDS) != BANDS:
        out += f"_b{s['bands']}"
    if s.get("sharp", SHARP) != SHARP:
        out += f"_s{s['sharp']}"
    return out


def robot_name(note, wave, bands=BANDS, sharp=SHARP):
    return f"robot-{note}-{wave}" + (f"-b{bands}" if bands != BANDS else "") + (f"-s{sharp}" if sharp != SHARP else "")


def stem(base, tag, name):
    return STEMS / base / tag / f"{name}.wav"


def robot_stem(base, tag, note, wave, bands=BANDS, sharp=SHARP):
    """The robot layer for one base and line, made on first asking and kept."""
    p = stem(base, tag, robot_name(note, wave, bands, sharp))
    if not p.exists():
        x, sr = sf.read(stem(base, tag, "dry"), dtype="float32")
        y, _ = to_level(robot(x, note, wave, bands, sharp, sr), sr)
        sf.write(p, y, sr, subtype="PCM_16")
    return p


def lens_stem(base, tag):
    """The lens layer for one base and line, made on first asking and kept."""
    p = stem(base, tag, "lens")
    if not p.exists():
        y, lag = lens(stem(base, tag, "dry"))
        y, _ = to_level(y)
        sf.write(p, y, RATE, subtype="PCM_16")
        (p.parent / "lens.json").write_text(json.dumps({"moved_samples": int(lag)}) + "\n")
    return p


def mixed(setting, tag):
    """One line in a setting: (samples at the show's level, what it measured). In time with the
    base's dry stem, so the base's word times are the mix's word times."""
    s = parse(setting) if isinstance(setting, str) else setting
    voice, sr = sf.read(lens_stem(s["base"], tag) if s["lens"] else stem(s["base"], tag, "dry"), dtype="float32")
    if s["wet"] > 0:
        rob, _ = sf.read(robot_stem(s["base"], tag, s["note"], s["wave"], s["bands"], s["sharp"]), dtype="float32")
        x = np.cos(s["wet"] * np.pi / 2) * voice + np.sin(s["wet"] * np.pi / 2) * rob
    else:
        x = voice
    return to_level(x, sr)


def onsets(x, sr):
    """Times at which the sound rises out of at least 0.18 s of quiet."""
    hop = sr // 100
    rms = np.array([np.sqrt((x[i : i + hop] ** 2).mean()) for i in range(0, len(x) - hop, hop)])
    loud = rms > rms.max() * 10 ** (-32 / 20)
    out, quiet = [], 18
    for i, on in enumerate(loud):
        if on and quiet >= 18:
            out.append(i / 100)
        quiet = 0 if on else quiet + 1
    return out


def words(base, tag):
    """The base's words with times. A recogniser puts the first word after a pause up to 130 ms late
    (measured against the sound), so each sentence's first word starts where the sound itself rises, when
    that is within a quarter of a second of where the recogniser put it."""
    w = json.loads((STEMS / base / tag / "words.json").read_text())
    x, sr = sf.read(stem(base, tag, "dry"), dtype="float32")
    found = onsets(x, sr)
    for i, q in enumerate(w):
        if found and (i == 0 or w[i - 1]["w"][-1] in ".?!"):
            o = min(found, key=lambda t: abs(t - q["t0"]))
            if abs(o - q["t0"]) <= 0.25 and o < q["t1"] and (i == 0 or o > w[i - 1]["t0"]):
                q["t0"] = round(o, 3)
                if i and w[i - 1]["t1"] > o:  # the word before was given the pause as well
                    w[i - 1]["t1"] = round(o, 3)
    return w


def texts():
    seam = lines()["seams"]["A"]
    return {"A1-close": seam["close"], "A2-open": seam["open"]}


def to16k(x, sr=RATE):
    return resample_poly(x, 1, sr // 16000).astype(np.float32)


def run(*cmd):
    return subprocess.run(list(map(str, cmd)), capture_output=True, text=True, check=True).stdout


__all__ = ["BASES", "NOTES", "WAVES", "TAGS", "STEMS", "level"]
