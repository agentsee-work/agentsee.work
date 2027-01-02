#!/usr/bin/env python3
"""Every layer the page can play, checked as data (AGE-173, round three): for each voice on the page and
both lines, the 26 layers in page-data/ decode, are all the same length as the voice's dry stem, none is
silent, and the stems they were made from are the same length too. Writes check/layers-check.json.

    ../../venv-voice/bin/python check_layers.py
"""

import base64
import json
import subprocess
import sys

import numpy as np
import soundfile as sf
from r3lib import HERE, NOTES, STEMS, TAGS, WAVES


def main():
    bases = [b["name"] for b in json.loads((HERE / "page_bases.json").read_text())]
    want = {"dry", "lens"} | {f"{n} {w}" for n in NOTES for w in WAVES}
    bad, n = [], 0
    for base in bases:
        for tag in TAGS:
            frames = {p.name: sf.info(p).frames for p in (STEMS / base / tag).glob("*.wav")}
            if len(set(frames.values())) != 1:
                bad.append(f"{base}/{tag}: stems differ in length {sorted(set(frames.values()))}")
            text = (HERE / "page-data" / f"{base}__{tag}.js").read_text()
            blob = json.loads(text[text.index("{") : text.rindex("}") + 1])
            if set(blob) != want:
                bad.append(f"{base}/{tag}: layers {sorted(set(blob) ^ want)} missing or extra")
            dry = frames["dry.wav"] / 48000
            for name, b64 in blob.items():
                # a FLAC written to a pipe does not say how long it is, so it is decoded, as the browser does
                pcm = subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-i", "-", "-f", "f32le", "-ac", "1", "-"],
                                     input=base64.b64decode(b64), capture_output=True, check=True).stdout  # fmt: skip
                x, sr = np.frombuffer(pcm, dtype=np.float32), 24000
                n += 1
                if abs(len(x) / sr - dry) > 0.001:
                    bad.append(f"{base}/{tag}/{name}: {len(x) / sr:.3f}s against {dry:.3f}s")
                if float(np.sqrt((x**2).mean())) < 0.01:
                    bad.append(f"{base}/{tag}/{name}: silent")
    (HERE / "check").mkdir(exist_ok=True)
    (HERE / "check" / "layers-check.json").write_text(
        json.dumps(dict(voices=len(bases), layers_decoded=n, problems=bad, ok=not bad), indent=1) + "\n"
    )
    print(f"{len(bases)} voices, {n} layers decoded, {len(bad)} problems")
    for b in bad:
        print("  " + b)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
