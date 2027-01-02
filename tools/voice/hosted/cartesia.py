#!/usr/bin/env python3
"""Seymour's lines from Cartesia (Sonic). NOT RUN: from the public docs as read on 1 January 2027.

    CARTESIA_API_KEY in the environment, then:
    build/venv-voice/bin/python build/seymour-voice/hosted/cartesia.py --dry-run
    build/venv-voice/bin/python build/seymour-voice/hosted/cartesia.py

The two en-GB voices its docs recommend. Others: GET https://api.cartesia.ai/voices?language=en-GB
lists each with a description; pass one as --voice slug=<id>. No voice from a description. The free
tier is non-commercial; commercial use is from the Pro plan. The header form `Authorization: Bearer`
is inferred from the docs' "bearer token": if it answers 401, that is the first thing to check.
Docs: https://docs.cartesia.ai/api-reference/tts/bytes"""

import sys

from _common import Request, run

VOICES = {"archie": "ef191366-f52f-447a-a398-ed8c0f2943a1", "gemma": "62ae83ad-4f6a-430b-af41-a9bede9286ca"}


def build(text, voice, keys, a):
    body = {
        "model_id": "sonic-3.6",
        "transcript": text,
        "voice": {"id": voice},
        "locale": "en-GB",
        "output_format": {"container": "wav", "encoding": "pcm_s16le", "sample_rate": 48000},
    }
    heads = {"Authorization": f"Bearer {keys[0]}", "Cartesia-Version": "2026-08-14", "Content-Type": "application/json"}
    return Request("https://api.cartesia.ai/tts/bytes", heads, body, secret=["Authorization"])


if __name__ == "__main__":
    sys.exit(run("cartesia", 74, VOICES, ["CARTESIA_API_KEY"], build, lambda b: b, "wav",
                 "Cartesia: commercial use needs a paid plan (Pro); no listener-disclosure rule for published audio found.",
                 5 / 100_000))  # fmt: skip
