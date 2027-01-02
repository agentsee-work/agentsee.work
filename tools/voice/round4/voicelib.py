"""What is done to a sound after the model has said it (AGE-173, round four): brought to the show's level,
its words found, and, when the voice was cloned from the unmoved reference, moved exactly as the chosen
voice was. Used by make_stems4.py (the comparison) and say.py (the one command), so both take one path."""

import json

import numpy as np
import parselmouth
import soundfile as sf
from r4lib import PCT, RATE, SEMIS, align_lag, level, to16k, to_level

from check_voices import place
from make_bases import compare, listen
from make_shifted import CEIL, FLOOR, fit, praat


def praat_median(y, sr=RATE):
    f = (
        parselmouth.Sound(y.astype(np.float64), sampling_frequency=sr)
        .to_pitch(pitch_floor=FLOOR, pitch_ceiling=CEIL)
        .selected_array["frequency"]
    )
    return float(np.median(f[f > 0]))


def move(y, sr=RATE, semis=SEMIS, pct=PCT, pin_hz=None):
    """make_shifted.py's own move: Praat's "Change gender", formants up by pct, every pitch up by semis, the
    length kept sample for sample; then back in time with the original and to the show's level.
    With pin_hz the take's median pitch is put AT pin_hz instead of semis above where it was: the same
    operation, but every take lands on one pitch however high or low the model happened to say it."""
    # Praat's overlap-add draws on its random numbers (two runs on one sound differed at 20 dB below it,
    # measured), so they are set to a fixed start first: the same take then moves to the same samples.
    parselmouth.praat.run("random_initializeWithSeedUnsafelyButPredictably (1973)")
    was = praat_median(y, sr)
    z = fit(praat(y, sr, 12 * np.log2(pin_hz / was) if pin_hz else semis, pct, was), len(y))
    lag = align_lag(y, z, sr)
    if lag:
        z = fit(np.concatenate([np.zeros(max(0, -lag), dtype=np.float32), z[max(0, lag) :]]), len(y))
    z, _ = to_level(z, sr)
    return z


def stem(raw, text, folder, moved, asmade_folder=None, pin_hz=None):
    """raw (as the model gave it) -> folder/dry.wav + words.json. Returns what the forgiving recogniser made
    of it before any move: (ordinary words wrong, names wrong, words whose times are guesses)."""
    first = asmade_folder if (moved and asmade_folder) else folder
    first.mkdir(parents=True, exist_ok=True)
    level(raw, first / "dry.wav")
    y, sr = sf.read(first / "dry.wav", dtype="float32")
    assert sr == RATE
    heard = listen(to16k(y, sr))
    wrong, names = compare(text.split(), heard)
    words = place(text.split(), heard)
    (first / "words.json").write_text(json.dumps(words, indent=0) + "\n")
    if moved:
        folder.mkdir(parents=True, exist_ok=True)
        sf.write(folder / "dry.wav", move(y, sr, pin_hz=pin_hz), sr, subtype="PCM_16")
        (folder / "words.json").write_text(json.dumps(words, indent=0) + "\n")
    elif first is not folder:
        raise ValueError("an unmoved voice has one folder")
    return dict(words_wrong=wrong, names_heard_as=names, words_timed_by_guess=sum(1 for w in words if w.get("guessed")), seconds=round(len(y) / sr, 2),
                heard=" ".join(h["w"] for h in heard))  # fmt: skip
