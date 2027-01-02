#!/usr/bin/env python3
"""Seymour's lines from Amazon Polly (generative voices). NOT RUN: from the public docs as read on 1 January 2027.

    AWS_ACCESS_KEY_ID, AWS_SECRET_ACCESS_KEY and AWS_REGION (for example eu-west-2) in the environment
    (and AWS_SESSION_TOKEN when the credentials are temporary), then:
    build/venv-voice/bin/python build/seymour-voice/hosted/polly.py --dry-run
    build/venv-voice/bin/python build/seymour-voice/hosted/polly.py

The two en-GB voices with a generative engine. No voice from a description. "As between you and
AWS, your Polly output belongs to you" (its FAQ). The request is signed here by hand (AWS
Signature Version 4), written from general knowledge of that scheme and not from a page read on
the day; the generative engine is not in every region, so a refusal may be the region.
Docs: https://docs.aws.amazon.com/polly/latest/dg/API_SynthesizeSpeech.html"""

import datetime as dt
import hashlib
import hmac
import json
import os
import sys

from _common import Request, run

VOICES = {"brian": "Brian", "amy": "Amy"}


def sign(key, msg):
    return hmac.new(key, msg.encode(), hashlib.sha256).digest()


def build(text, voice, keys, a):
    access, secret, region = keys
    region = region if region != "<key>" else "eu-west-2"
    host = f"polly.{region}.amazonaws.com"
    body = json.dumps({"Engine": "generative", "LanguageCode": "en-GB", "OutputFormat": "mp3", "SampleRate": "24000",
                       "Text": text, "TextType": "text", "VoiceId": voice})  # fmt: skip
    now = dt.datetime.now(dt.UTC)
    amz, day = now.strftime("%Y%m%dT%H%M%SZ"), now.strftime("%Y%m%d")
    token = os.environ.get("AWS_SESSION_TOKEN")
    heads = {"content-type": "application/json", "host": host, "x-amz-date": amz}
    if token and access != "<key>":
        heads["x-amz-security-token"] = token
    signed = ";".join(sorted(heads))
    canonical = "\n".join(["POST", "/v1/speech", "", *[f"{k}:{heads[k]}" for k in sorted(heads)], "", signed,
                           hashlib.sha256(body.encode()).hexdigest()])  # fmt: skip
    scope = f"{day}/{region}/polly/aws4_request"
    to_sign = "\n".join(["AWS4-HMAC-SHA256", amz, scope, hashlib.sha256(canonical.encode()).hexdigest()])
    k = sign(sign(sign(sign(("AWS4" + secret).encode(), day), region), "polly"), "aws4_request")
    sig = hmac.new(k, to_sign.encode(), hashlib.sha256).hexdigest()
    heads["Authorization"] = f"AWS4-HMAC-SHA256 Credential={access}/{scope}, SignedHeaders={signed}, Signature={sig}"
    del heads["host"]
    return Request(f"https://{host}/v1/speech", heads, body.encode(), secret=["Authorization", "x-amz-security-token"])


if __name__ == "__main__":
    sys.exit(run("polly", 80, VOICES, ["AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_REGION"], build, lambda b: b, "mp3",
                 "Amazon Polly: 'your Polly output belongs to you' (FAQ); no disclosure rule found; pay as you go.",
                 30 / 1_000_000))  # fmt: skip
