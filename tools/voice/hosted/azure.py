#!/usr/bin/env python3
"""Seymour's lines from Microsoft Azure AI Speech. NOT RUN: from the public docs as read on 1 January 2027.

    SPEECH_KEY and SPEECH_REGION (for example uksouth) in the environment, then:
    build/venv-voice/bin/python build/seymour-voice/hosted/azure.py --dry-run
    build/venv-voice/bin/python build/seymour-voice/hosted/azure.py

Stock en-GB voices only: Azure cannot make a voice from a description. Its Code of Conduct requires
that the synthetic nature of a generated voice is disclosed. Prices and the ownership terms could
not be read on 1 January 2027 (the pricing page showed no figures): check before relying on it.
Docs: https://learn.microsoft.com/en-us/azure/ai-services/speech-service/rest-text-to-speech"""

import os
import sys
from xml.sax.saxutils import escape

from _common import Request, run

VOICES = {
    "ryan": "en-GB-RyanNeural",
    "thomas": "en-GB-ThomasNeural",
    "sonia": "en-GB-SoniaNeural",
    "ollie-hd": "en-GB-Ollie:DragonHDLatestNeural",
}


def build(text, voice, keys, a):
    region = keys[1] if keys[1] != "<key>" else os.environ.get("SPEECH_REGION", "uksouth")
    ssml = (
        f"<speak version='1.0' xml:lang='en-GB'><voice xml:lang='en-GB' name='{voice}'>{escape(text)}</voice></speak>"
    )
    heads = {
        "Ocp-Apim-Subscription-Key": keys[0],
        "Content-Type": "application/ssml+xml",
        "X-Microsoft-OutputFormat": "riff-48khz-16bit-mono-pcm",
        "User-Agent": "seam-voice-test",
    }
    return Request(
        f"https://{region}.tts.speech.microsoft.com/cognitiveservices/v1",
        heads,
        ssml.encode(),
        secret=["Ocp-Apim-Subscription-Key"],
    )


if __name__ == "__main__":
    sys.exit(run("azure", 70, VOICES, ["SPEECH_KEY", "SPEECH_REGION"], build, lambda b: b, "wav",
                 "Azure AI Speech: disclosure of the synthetic voice required (AI Code of Conduct); ownership and commercial terms NOT verified.",
                 15 / 1_000_000))  # fmt: skip
