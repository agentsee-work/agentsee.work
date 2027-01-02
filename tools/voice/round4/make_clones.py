#!/usr/bin/env python3
"""Route A (AGE-173, round four): the chosen voice cloned by Qwen3-TTS Base, the cloning model of the
family that made it, so that it can say any text.

    HF_HOME=../models/hf ../../venv-voice/bin/python make_clones.py prompts
    HF_HOME=../models/hf ../../venv-voice/bin/python make_clones.py gen <variant> <seed> [<seed> ...] [--only TAG]

Four ways of giving it the voice (the variants):

  icl-orig   the reference is noir-cool as it was made (the close, a pause, the opening of seam A) with
             its exact words; the model carries on from it ("in-context"). Moved after (4.5 st, 12%).
  icl-moved  the reference is the chosen sound itself (noir-cool-up4.5-f12), with the words. No move after.
  xv-orig    only the speaker embedding of the unmoved reference; no words, no codes. Moved after.
  xv-moved   only the speaker embedding of the chosen sound. No move after.

`prompts` writes work/prompts/<variant>.pt (what the model is given: the reference's codes, its speaker
embedding, its words) and the reference sound beside them. `gen` says the three texts once per seed, one
text a call (torch.manual_seed(seed) before each), and writes work/raw/<variant>-s<seed>__<tag>.wav at
once; a file that is there is not made again."""

import json
import re
import sys
import time

import numpy as np
import soundfile as sf
from r4lib import CHOSEN, HERE, MODEL, ORIGINAL, R3_STEMS, TEXTS, WORK

PROMPTS = WORK / "prompts"
RAW = WORK / "raw"
VARIANTS = {
    "icl-orig": (ORIGINAL, False),
    "icl-moved": (CHOSEN, False),
    "xv-orig": (ORIGINAL, True),
    "xv-moved": (CHOSEN, True),
}
GAP = 0.6  # seconds of quiet between the close and the opening in the reference


def reference(voice):
    a_lines = json.loads((HERE.parent / "lines.json").read_text())["seams"]["A"]
    parts = []
    for tag in ("A1-close", "A2-open"):
        x, sr = sf.read(R3_STEMS / voice / tag / "dry.wav", dtype="float32")
        parts += [x, np.zeros(int(GAP * sr), dtype=np.float32)]
    return np.concatenate(parts[:-1]), sr, f"{a_lines['close']} {a_lines['open']}"


def load():
    import torch
    from qwen_tts import Qwen3TTSModel

    return torch, Qwen3TTSModel.from_pretrained(MODEL, device_map="cuda:0", dtype=torch.float16)


def main():
    what = sys.argv[1]
    PROMPTS.mkdir(parents=True, exist_ok=True)
    RAW.mkdir(parents=True, exist_ok=True)
    torch, model = load()
    if what == "prompts":
        for name, (voice, xv) in VARIANTS.items():
            x, sr, text = reference(voice)
            sf.write(PROMPTS / f"ref-{voice}.wav", x, sr, subtype="PCM_16")
            (PROMPTS / f"ref-{voice}.txt").write_text(text + "\n")
            item = model.create_voice_clone_prompt(ref_audio=(x, sr), ref_text=text, x_vector_only_mode=xv)[0]
            torch.save(dict(ref_code=None if item.ref_code is None else item.ref_code.cpu(), ref_spk_embedding=item.ref_spk_embedding.float().cpu(),
                            x_vector_only_mode=item.x_vector_only_mode, icl_mode=item.icl_mode, ref_text=item.ref_text), PROMPTS / f"{name}.pt")  # fmt: skip
            print(
                name,
                "codes",
                None if item.ref_code is None else tuple(item.ref_code.shape),
                "embedding",
                tuple(item.ref_spk_embedding.shape),
                flush=True,
            )
        return 0
    from qwen_tts.inference.qwen3_tts_model import VoiceClonePromptItem

    args = sys.argv[2:]
    only = None
    if "--only" in args:
        only = args[args.index("--only") + 1]
        args = args[: args.index("--only")]
    variant, seeds = args[0], [int(s) for s in args[1:]]
    # "<variant>-t6": the same prompt, sampled cooler (temperature 0.6 for both of the model's samplers; its default is 0.9)
    cool = re.fullmatch(r"(.+)-t(\d)", variant)
    extra = dict(temperature=int(cool.group(2)) / 10, subtalker_temperature=int(cool.group(2)) / 10) if cool else {}
    item = VoiceClonePromptItem(**torch.load(PROMPTS / f"{cool.group(1) if cool else variant}.pt"))
    for seed in seeds:
        for tag, text in TEXTS.items():
            out = RAW / f"{variant}-s{seed}__{tag}.wav"
            if out.exists() or (only and tag != only):
                continue
            t0 = time.time()
            torch.manual_seed(seed)
            wavs, sr = model.generate_voice_clone(
                text=text, language="English", voice_clone_prompt=[item], max_new_tokens=700, **extra
            )
            x = np.asarray(wavs[0], dtype=np.float32)
            sf.write(out, x, sr, subtype="PCM_16")
            print(
                f"{out.name}: {len(x) / sr:.1f}s of sound in {time.time() - t0:.0f}s  gpu peak {torch.cuda.max_memory_allocated() / 2**30:.1f} GB",
                flush=True,
            )
    return 0


if __name__ == "__main__":
    sys.exit(main())
