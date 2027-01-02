#!/usr/bin/env python3
"""Seymour's candidate voices for the seam (AGE-173), made on this machine with open models.

    build/venv-voice/bin/python build/seymour-voice/make_voices.py            # every voice
    build/venv-voice/bin/python build/seymour-voice/make_voices.py 10 40      # only ids starting so

Writes voices/<id>-<slug>__<line>.wav at the show's dialogue level (-16 LUFS, under -1 dBTP,
48 kHz mono), the untreated synthesis under work/raw/, and voices/catalog.json: what each voice
is, its licence, and what each file measured. No voice here is a clone of anybody, and no text
leaves the machine."""

import ctypes
import json
import sys
import wave

import numpy as np
import soundfile as sf
from seamlib import MODELS, VOICES, WORK, level, line_items, spoken

RAW = WORK / "raw"

KOKORO_LICENCE = (
    "Kokoro-82M weights Apache-2.0 (hexgrad/Kokoro-82M); run through kokoro-onnx (MIT). Phonemes by "
    "espeak-ng (GPL-3.0-or-later, a separate program; its output is not a covered work)."
)
PIPER_ENGINE = "Piper engine GPL-3.0-or-later (OHF-Voice/piper1-gpl); the voice's own licence follows its recordings: "
ESPEAK_LICENCE = (
    "espeak-ng, GPL-3.0-or-later; formant synthesis, no recordings of anybody. Output is not a covered work."
)

# The processed voices: a natural-sounding base pushed towards a character. Each is an ffmpeg
# chain (or "complex:" for a graph from [0:a] to [fx]); tools needed: ffmpeg with librubberband.
FX = {
    # Two semitones down with the formants kept where they were, a close double and a short
    # slap: larger than a person and a little way inside something, but every word still plain.
    "lens": "rubberband=pitch=0.891:formant=preserved,chorus=0.7:0.85:28|41:0.22|0.16:0.25|0.31:1.1|0.7,"
    "aecho=0.85:0.6:14:0.18,highpass=f=100,lowpass=f=8000",
    # Four semitones up with the formants going up too: a smaller creature than a man.
    "small": "rubberband=pitch=1.26:formant=shifted,highpass=f=140",
    # Phase thrown away in every FFT frame (the classic robot), under the untreated voice so the
    # consonants survive.
    "vocoder": "complex:[0:a]asplit[d][w];[w]afftfilt=real='hypot(re,im)*cos(0)':imag='hypot(re,im)*sin(0)'"
    ":win_size=1024:overlap=0.75[r];[d][r]amix=inputs=2:weights='0.45 0.9':normalize=0[fx]",
    # A 58 Hz ring modulator mixed under the voice, and a touch of bit reduction: a machine that
    # is not pretending. Kept well short of the fully ring-modulated sound everybody knows.
    "ring": "complex:[0:a]asplit[d][w];sine=frequency=58:sample_rate=48000[s];[w]aresample=48000[w2];"
    "[w2][s]amultiply[r];[d][r]amix=inputs=2:weights='0.8 0.75':normalize=0:duration=first,"
    "acrusher=bits=11:mix=0.25:samples=2[fx]",
}

# id, slug, engine, settings, which part of the range it covers, licence, lines it speaks
ALL = ("A", "B", "C")
V = [
    dict(
        id="10",
        slug="kokoro-george",
        engine="kokoro",
        voice="bm_george",
        speed=1.0,
        range="warm and plain (male)",
        seams=ALL,
    ),
    dict(
        id="11",
        slug="kokoro-fable",
        engine="kokoro",
        voice="bm_fable",
        speed=1.0,
        range="warm, lighter (male)",
        seams=("A",),
    ),
    dict(
        id="12",
        slug="kokoro-lewis",
        engine="kokoro",
        voice="bm_lewis",
        speed=0.98,
        range="dry, low (male)",
        seams=("A", "B"),
    ),
    dict(
        id="13", slug="kokoro-daniel", engine="kokoro", voice="bm_daniel", speed=1.0, range="plain (male)", seams=("A",)
    ),
    dict(
        id="14",
        slug="kokoro-emma",
        engine="kokoro",
        voice="bf_emma",
        speed=1.0,
        range="warm and plain (female)",
        seams=("A",),
    ),
    dict(
        id="15",
        slug="kokoro-isabella",
        engine="kokoro",
        voice="bf_isabella",
        speed=1.0,
        range="plain (female)",
        seams=("A",),
    ),
    # A mix of two of the model's voices is nobody's voice: the nearest thing here to one made for him.
    dict(
        id="16",
        slug="kokoro-blend-george-emma",
        engine="kokoro",
        voice=("bm_george", "bf_emma", 0.6),
        speed=1.0,
        range="neither a man's nor a woman's: two voices mixed",
        seams=("A", "B"),
    ),
    dict(
        id="17",
        slug="kokoro-blend-lewis-fable",
        engine="kokoro",
        voice=("bm_lewis", "bm_fable", 0.5),
        speed=0.98,
        range="dry, mixed (male)",
        seams=("A",),
    ),
    dict(
        id="20",
        slug="piper-northern-male",
        engine="piper",
        model="en_GB-northern_english_male-medium",
        length=1.05,
        range="plain, regional (male, Northern English)",
        seams=("A",),
        licence=PIPER_ENGINE + "OpenSLR 83, CC BY-SA 4.0 (credit and share-alike); fine-tuned from rdh (CC0).",
    ),
    dict(
        id="21",
        slug="piper-vctk-p227",
        engine="piper",
        model="en_GB-vctk-medium",
        speaker="p227",
        length=1.05,
        range="dry (male)",
        seams=("A",),
        licence=PIPER_ENGINE + "VCTK 0.92, CC BY 4.0 (credit); fine-tuned from hifi_tts_92 (CC BY 4.0).",
    ),
    dict(
        id="22",
        slug="piper-aru-09",
        engine="piper",
        model="en_GB-aru-medium",
        speaker="09",
        length=1.05,
        range="plain (one of twelve speakers)",
        seams=("A",),
        licence=PIPER_ENGINE
        + "University of Liverpool ARU speech corpus, CC BY 4.0 (credit); fine-tuned from hifi_tts_92 (CC BY 4.0).",
    ),
    dict(
        id="30",
        slug="espeak-rp",
        engine="espeak",
        voice="en-gb-x-rp",
        rate=150,
        pitch=38,
        prange=45,
        range="clearly synthetic on purpose",
        seams=("A", "B"),
    ),
    dict(
        id="31",
        slug="espeak-rp-low-slow",
        engine="espeak",
        voice="en-gb-x-rp+m3",
        rate=138,
        pitch=28,
        prange=35,
        range="clearly synthetic on purpose, lower and slower",
        seams=("A",),
    ),
    dict(
        id="40",
        slug="george-lens",
        engine="fx",
        base="10",
        fx="lens",
        range="processed natural voice: larger, doubled",
        seams=ALL,
    ),
    dict(
        id="41",
        slug="george-small",
        engine="fx",
        base="10",
        fx="small",
        range="processed natural voice: smaller creature",
        seams=("A",),
    ),
    dict(
        id="42",
        slug="george-vocoder",
        engine="fx",
        base="10",
        fx="vocoder",
        range="processed natural voice: monotone robot under the voice",
        seams=("A",),
    ),
    dict(
        id="43",
        slug="george-ring",
        engine="fx",
        base="10",
        fx="ring",
        range="processed natural voice: ring modulator under the voice",
        seams=("A",),
    ),
    dict(
        id="44",
        slug="blend-lens",
        engine="fx",
        base="16",
        fx="lens",
        range="processed mixed voice: larger, doubled",
        seams=("A", "B"),
    ),
    dict(
        id="45",
        slug="lewis-vocoder",
        engine="fx",
        base="12",
        fx="vocoder",
        range="processed dry voice: monotone robot under the voice",
        seams=("A",),
    ),
    dict(
        id="46",
        slug="espeak-lens",
        engine="fx",
        base="30",
        fx="lens",
        range="synthetic on purpose, softened",
        seams=("A",),
    ),
]
for v in V:
    if v["engine"] == "kokoro":
        v["licence"] = KOKORO_LICENCE
    elif v["engine"] == "espeak":
        v["licence"] = ESPEAK_LICENCE
BY_ID = {v["id"]: v for v in V}
for v in V:
    if v["engine"] == "fx":
        v["licence"] = BY_ID[v["base"]]["licence"] + " Processed with ffmpeg (rubberband, afftfilt, amultiply)."


_kokoro = None


def kokoro():
    global _kokoro
    if _kokoro is None:
        from kokoro_onnx import Kokoro

        _kokoro = Kokoro(str(MODELS / "kokoro-v1.0.onnx"), str(MODELS / "voices-v1.0.bin"))
    return _kokoro


def say_kokoro(v, text, out):
    k = kokoro()
    voice = v["voice"]
    if isinstance(voice, tuple):
        a, b, w = voice
        voice = (k.get_voice_style(a) * w + k.get_voice_style(b) * (1 - w)).astype(np.float32)
    samples, sr = k.create(
        text, voice=voice, speed=v.get("speed", 1.0), lang="en-gb", sentence_pause=0.38, clause_pause=0.12
    )
    sf.write(out, samples, sr, subtype="PCM_16")


_piper = {}


def say_piper(v, text, out):
    from piper_tts import PiperVoice, SynthesisConfig

    if v["model"] not in _piper:
        _piper[v["model"]] = PiperVoice.load(MODELS / "piper" / f"{v['model']}.onnx")
    voice = _piper[v["model"]]
    sid = None
    if v.get("speaker"):
        cfg = json.loads((MODELS / "piper" / f"{v['model']}.onnx.json").read_text())
        sid = cfg["speaker_id_map"][v["speaker"]]
    conf = SynthesisConfig(speaker_id=sid, length_scale=v.get("length"), sentence_silence=0.32)
    with wave.open(str(out), "wb") as w:
        first = True
        for chunk in voice.synthesize(text, conf):
            if first:
                w.setnchannels(chunk.sample_channels)
                w.setsampwidth(chunk.sample_width)
                w.setframerate(chunk.sample_rate)
                first = False
            w.writeframes(chunk.audio_int16_bytes)


class Espeak:
    """espeak-ng through its library (the wheel espeakng-loader carries it; there is no sudo here
    to install the command). Synchronous synthesis into a callback."""

    def __init__(self):
        import espeakng_loader

        self.lib = ctypes.CDLL(espeakng_loader.get_library_path())
        self.lib.espeak_Initialize.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_char_p, ctypes.c_int]
        self.rate = self.lib.espeak_Initialize(2, 0, espeakng_loader.get_data_path().encode(), 0)
        if self.rate <= 0:
            raise RuntimeError("espeak-ng would not initialise")
        self.CB = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.POINTER(ctypes.c_short), ctypes.c_int, ctypes.c_void_p)
        self.buf = []

        def cb(wav, n, _events):
            if wav and n > 0:
                self.buf.append(np.ctypeslib.as_array(wav, shape=(n,)).copy())
            return 0

        self._cb = self.CB(cb)
        self.lib.espeak_SetSynthCallback(self._cb)
        self.lib.espeak_Synth.argtypes = [
            ctypes.c_char_p, ctypes.c_size_t, ctypes.c_uint, ctypes.c_int, ctypes.c_uint, ctypes.c_uint,
            ctypes.c_void_p, ctypes.c_void_p,
        ]  # fmt: skip

    def say(self, v, text, out):
        if self.lib.espeak_SetVoiceByName(v["voice"].encode()) != 0:
            raise RuntimeError(f"espeak-ng has no voice {v['voice']}")
        for param, key in ((1, "rate"), (3, "pitch"), (4, "prange")):
            self.lib.espeak_SetParameter(param, int(v[key]), 0)
        self.buf = []
        data = text.encode("utf-8")
        self.lib.espeak_Synth(data, len(data) + 1, 0, 1, 0, 1, None, None)
        self.lib.espeak_Synchronize()
        sf.write(out, np.concatenate(self.buf), self.rate, subtype="PCM_16")


_espeak = None


def say_espeak(v, text, out):
    global _espeak
    if _espeak is None:
        _espeak = Espeak()
    _espeak.say(v, text, out)


def main():
    only = sys.argv[1:]
    RAW.mkdir(parents=True, exist_ok=True)
    VOICES.mkdir(exist_ok=True)
    cat_path = VOICES / "catalog.json"
    catalog = json.loads(cat_path.read_text()) if cat_path.exists() else {}
    for v in V:
        if only and not any(v["id"].startswith(o) for o in only):
            continue
        entry = {k: v[k] for k in ("id", "slug", "engine", "range", "licence")}
        entry["made_here"] = True
        entry["settings"] = {k: v[k] for k in v if k not in entry and k != "seams"}
        entry["files"] = {}
        for tag, text in line_items(v["seams"]):
            name = f"{v['id']}-{v['slug']}__{tag}.wav"
            raw = RAW / name
            fx = None
            if v["engine"] == "fx":
                base = BY_ID[v["base"]]
                raw = RAW / f"{base['id']}-{base['slug']}__{tag}.wav"
                if not raw.exists():
                    print(f"  {name}: the base voice has no {tag}, skipped")
                    continue
                fx = FX[v["fx"]]
            else:
                {"kokoro": say_kokoro, "piper": say_piper, "espeak": say_espeak}[v["engine"]](v, spoken(text), raw)
            m = level(raw, VOICES / name, fx)
            entry["files"][tag] = {"file": name, **m}
            print(f"  {name:<52} {m['seconds']:5.2f}s  {m['lufs']:6.1f} LUFS  {m['tp']:5.1f} dBTP  LRA {m['lra']:.1f}")
        catalog[v["id"]] = entry
    cat_path.write_text(json.dumps(dict(sorted(catalog.items())), indent=1) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
