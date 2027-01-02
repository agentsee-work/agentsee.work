#!/usr/bin/env python3
"""Seymour's lines from Inworld (TTS-2). NOT RUN: from the public docs as read on 1 January 2027.

    INWORLD_API_KEY in the environment (the Base64 credential the portal shows, used as it is), then:
    build/venv-voice/bin/python build/seymour-voice/hosted/inworld.py --dry-run
    build/venv-voice/bin/python build/seymour-voice/hosted/inworld.py
    build/venv-voice/bin/python build/seymour-voice/hosted/inworld.py --voice designed="design:A dry, warm British voice ..."

A voice whose id starts `design:` is made from the description on each call (the docs: repeated
descriptions may not sound the same, so the close and the opening can differ; a kept voice needs
their Voices API). Its terms say "internal business purposes" in one place and assign the output
and list a commercial licence in others: ask them in writing before anything is published.
Docs: https://docs.inworld.ai/api-reference/ttsAPI/texttospeech/synthesize-speech.md"""

import base64
import json
import sys

from _common import Request, run

VOICES = {"duncan": "Duncan", "nigel": "Nigel"}


def build(text, voice, keys, a):
    body = {"text": text, "modelId": "inworld-tts-2", "language": "en-GB",
            "audioConfig": {"audioEncoding": "LINEAR16", "sampleRateHertz": 48000}}  # fmt: skip
    if voice.startswith("design:"):
        body["voiceDesign"] = {"designPrompt": voice[7:]}
    else:
        body["voiceId"] = voice
    heads = {"Authorization": f"Basic {keys[0]}", "Content-Type": "application/json"}
    return Request("https://api.inworld.ai/tts/v1/voice", heads, body, secret=["Authorization"])


if __name__ == "__main__":
    sys.exit(run("inworld", 77, VOICES, ["INWORLD_API_KEY"], build, lambda b: base64.b64decode(json.loads(b)["audioContent"]), "wav",
                 "Inworld: output assigned to you (Terms 4) but 'internal business purposes' (Terms 3): confirm in writing before publishing.",
                 20 / 1_000_000))  # fmt: skip
