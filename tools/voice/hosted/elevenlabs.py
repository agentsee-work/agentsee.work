#!/usr/bin/env python3
"""Seymour's lines from ElevenLabs. NOT RUN: written from the public docs as read on 1 January 2027.

    ELEVENLABS_API_KEY in the environment, then:
    build/venv-voice/bin/python build/seymour-voice/hosted/elevenlabs.py --dry-run
    build/venv-voice/bin/python build/seymour-voice/hosted/elevenlabs.py --design "A dry, warm British voice ..."
    build/venv-voice/bin/python build/seymour-voice/hosted/elevenlabs.py --keep <generated_voice_id>
    build/venv-voice/bin/python build/seymour-voice/hosted/elevenlabs.py --voice seymour=<voice_id>

Three steps, because no stock British voice id could be read from the public pages (they answered
403, and the help centre says the old default voices may stop working during 2027). --design asks
Voice Design for previews of a voice made from a description, speaking the close of seam A, and
writes each preview to voices/ to be listened to; --keep turns the one chosen into a voice of the
account and prints its voice_id; --voice then speaks every line in it. No cloning at any step.

Terms (see comparison.md): the free plan is non-commercial, so this needs a paid plan (Starter).
Docs: https://elevenlabs.io/docs/api-reference/text-to-speech/convert and .../text-to-voice/design"""

import base64
import json
import sys

from _common import RAW, VOICES, Request, level, line_items, need, run

API = "https://api.elevenlabs.io"
DESIGN_ID = 60


def build(text, voice, keys, a):
    return Request(
        f"{API}/v1/text-to-speech/{voice}?output_format=mp3_44100_128",
        {"xi-api-key": keys[0], "Content-Type": "application/json"},
        {"text": text, "model_id": a.model, "language_code": "en"},
        secret=["xi-api-key"],
    )


def extra(ap):
    ap.add_argument(
        "--model",
        default="eleven_multilingual_v2",
        help="the docs' default; eleven_v3 and eleven_v4 are the expressive ones",
    )
    ap.add_argument(
        "--design", metavar="DESCRIPTION", help="previews of a new voice from this description (no cloning)"
    )
    ap.add_argument(
        "--keep", metavar="GENERATED_VOICE_ID", help="make a preview a voice of the account; prints its voice_id"
    )


def design(description, dry):
    tag, text = line_items(["A"])[0]
    key = "<key>" if dry else need("ELEVENLABS_API_KEY")[0]
    req = Request(f"{API}/v1/text-to-voice/design", {"xi-api-key": key, "Content-Type": "application/json"},
                  {"voice_description": description, "model_id": "eleven_ttv_v3", "text": text}, secret=["xi-api-key"])  # fmt: skip
    if dry:
        print(req.shown())
        return 0
    RAW.mkdir(parents=True, exist_ok=True)
    for i, p in enumerate(json.loads(req.send())["previews"]):
        raw = RAW / f"{DESIGN_ID + i}-elevenlabs-design{i + 1}__{tag}.mp3"
        raw.write_bytes(base64.b64decode(p["audio_base_64"]))
        name = f"{DESIGN_ID + i}-elevenlabs-design{i + 1}__{tag}.wav"
        m = level(raw, VOICES / name)
        print(f"  {name:<52} {m['seconds']:5.2f}s  {m['lufs']:6.1f} LUFS  generated_voice_id {p['generated_voice_id']}")
    return 0


def keep(generated_voice_id, description):
    key = need("ELEVENLABS_API_KEY")[0]
    req = Request(f"{API}/v1/text-to-voice", {"xi-api-key": key, "Content-Type": "application/json"},
                  {"voice_name": "Seymour (draft)", "voice_description": description or "Seymour, the show's eye: a designed voice, nobody's.",
                   "generated_voice_id": generated_voice_id}, secret=["xi-api-key"])  # fmt: skip
    print("voice_id", json.loads(req.send())["voice_id"])
    return 0


if __name__ == "__main__":
    if "--design" in sys.argv:
        sys.exit(design(sys.argv[sys.argv.index("--design") + 1], "--dry-run" in sys.argv))
    if "--keep" in sys.argv:
        sys.exit(keep(sys.argv[sys.argv.index("--keep") + 1], None))
    if not any(x.startswith("--voice") for x in sys.argv) and "--dry-run" not in sys.argv:
        sys.exit(
            "Give --voice slug=<voice_id> (from --keep, or a voice in the account), or --design first. Nothing was sent."
        )
    sys.exit(run("elevenlabs", 63, {"voice": "<voice_id>"}, ["ELEVENLABS_API_KEY"], build, lambda b: b, "mp3",
                 "ElevenLabs: commercial use on a paid plan only (Terms 1(c)); you keep the rights in the output (4(c)(ii)).",
                 0.08 / 1000, extra))  # fmt: skip
