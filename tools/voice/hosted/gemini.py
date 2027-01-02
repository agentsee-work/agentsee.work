#!/usr/bin/env python3
"""Seymour's lines from Google's Gemini text-to-speech. NOT RUN: from the public docs as read on 1 January 2027.

    GEMINI_API_KEY in the environment, then:
    build/venv-voice/bin/python build/seymour-voice/hosted/gemini.py --dry-run
    build/venv-voice/bin/python build/seymour-voice/hosted/gemini.py
    build/venv-voice/bin/python build/seymour-voice/hosted/gemini.py --design "A dry, warm British voice ..."   # prints a voice id
    build/venv-voice/bin/python build/seymour-voice/hosted/gemini.py --voice seymour=voice_...

The prebuilt voices carry no accent, and the docs say a style prompt does not set one, so the
defaults here are only a first listen; a British voice is one made with --design (language en-GB)
or found with GET /v1beta/voices?language_code=en-GB. The API shape (the Interactions API) was new
and its models previews when this was written. Use a PAID key: on the free tier Google uses what is
sent to improve its products, and these lines name a guest.
Docs: https://aistudio.google.com/docs/speech-generation and https://aistudio.google.com/docs/voice-design"""

import base64
import json
import sys

from _common import Request, need, run

API = "https://generativelanguage.googleapis.com/v1beta"
STYLE = "plain, dry and warm; unhurried; British English"


def build(text, voice, keys, a):
    body = {
        "model": a.model,
        "input": [
            {
                "type": "user_input",
                "content": [
                    {"type": "text", "text": text, "annotations": [{"type": "speech_metadata", "style": STYLE}]}
                ],
            }
        ],
        "response_format": {"type": "audio"},
        "generation_config": {"speech_config": [{"voice": voice}]},
    }
    return Request(
        f"{API}/interactions",
        {"x-goog-api-key": keys[0], "Content-Type": "application/json"},
        body,
        secret=["x-goog-api-key"],
    )


def unpack(answer):
    """The audio is base64 in the last audio item of the model's output step (a WAV, 24 kHz mono)."""
    steps = [s for s in json.loads(answer)["steps"] if s.get("type") == "model_output"]
    audio = [c for s in steps for c in s.get("content", []) if c.get("type") == "audio"]
    return base64.b64decode(audio[-1]["data"])


def extra(ap):
    ap.add_argument("--model", default="gemini-3.8-flash-tts")
    ap.add_argument(
        "--design", metavar="DESCRIPTION", help="store a new en-GB voice made from this description; prints its id"
    )


def design(description, dry):
    key = "<key>" if dry else need("GEMINI_API_KEY")[0]
    body = {"store": True, "voice": {"type": "prompted", "display_name": "Seymour (draft)", "language_code": "en-GB",
                                     "model": "gemini-3.8-flash-tts", "prompted": {"input": description}}}  # fmt: skip
    req = Request(
        f"{API}/voices", {"x-goog-api-key": key, "Content-Type": "application/json"}, body, secret=["x-goog-api-key"]
    )
    if dry:
        print(req.shown())
        return 0
    got = json.loads(req.send())
    print("voice id:", got.get("id") or got.get("name") or json.dumps(got)[:400])
    return 0


if __name__ == "__main__":
    if "--design" in sys.argv:
        sys.exit(design(sys.argv[sys.argv.index("--design") + 1], "--dry-run" in sys.argv))
    sys.exit(run("gemini", 66, {"charon": "Charon", "kore": "Kore", "algieba": "Algieba"}, ["GEMINI_API_KEY"], build, unpack, "wav",
                 "Google Gemini API terms: Google does not claim the output; no general labelling rule; paid tier so the text is not used for training.",
                 0.0068 / 250, extra))  # fmt: skip
