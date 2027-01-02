#!/usr/bin/env python3
"""Seymour's lines from Deepgram (Aura-2). NOT RUN: from the public docs as read on 1 January 2027.

    DEEPGRAM_API_KEY in the environment, then:
    build/venv-voice/bin/python build/seymour-voice/hosted/deepgram.py --dry-run
    build/venv-voice/bin/python build/seymour-voice/hosted/deepgram.py

The two British voices its docs list. No voice from a description. Its terms and pricing pages
would not load on 1 January 2027 (HTTP 429), so who owns the output and whether it may be
published commercially are NOT verified: read its terms before using anything it makes.
Docs: https://developers.deepgram.com/reference/text-to-speech/speak-request"""

import sys

from _common import Request, run

VOICES = {"draco": "aura-2-draco-en", "pandora": "aura-2-pandora-en"}


def build(text, voice, keys, a):
    url = f"https://api.deepgram.com/v1/speak?model={voice}&encoding=linear16&container=wav&sample_rate=48000"
    return Request(
        url,
        {"Authorization": f"Token {keys[0]}", "Content-Type": "application/json"},
        {"text": text},
        secret=["Authorization"],
    )


if __name__ == "__main__":
    sys.exit(run("deepgram", 83, VOICES, ["DEEPGRAM_API_KEY"], build, lambda b: b, "wav",
                 "Deepgram: terms NOT verified (pages would not load).", 0.030 / 1000))  # fmt: skip
