#!/usr/bin/env python3
"""The layers the page mixes (AGE-173, round two): for every base on the page and both lines, the
lens layer and a robot layer for every carrier, all the length of the dry layer and in time with it,
each at the show's dialogue level on its own.

    ../../venv-voice/bin/python make_stems.py [base ...]

Reads page_bases.json (which bases, in what order). Writes stems/<base>/<line>/{lens,robot-<note>-<wave>}.wav,
stems.json (what each layer measured, and the loudness of the mix at five places on the slider for
every carrier, lens off and on), and page-data/<base>__<line>.js: the layers as 24 kHz FLAC in
base64, which a page opened from file:// can load with a script tag (it may not fetch files).
Nothing above 11 kHz is in any layer (Kokoro speaks at 24 kHz; the carriers stop at 11 kHz)."""

import base64
import json
import subprocess
import sys

import numpy as np
import soundfile as sf
from r2lib import HERE, NOTES, RATE, STEMS, TAGS, WAVES, analyse, lens_stem, lufs, robot, robot_name, to_level

DATA = HERE / "page-data"
WETS = (0.0, 0.25, 0.5, 0.75, 1.0)
PY_OFFSET = 0.18


def flac_b64(path):
    out = subprocess.run(
        ["ffmpeg", "-nostdin", "-loglevel", "error", "-i", str(path), "-ar", "24000", "-ac", "1", "-sample_fmt", "s16",
         "-compression_level", "8", "-f", "flac", "-"],
        capture_output=True, check=True,
    ).stdout  # fmt: skip
    return base64.b64encode(out).decode("ascii"), len(out)


def main():
    only = sys.argv[1:]
    bases = [b["name"] for b in json.loads((HERE / "page_bases.json").read_text())]
    DATA.mkdir(exist_ok=True)
    path = HERE / "stems.json"
    report = json.loads(path.read_text()) if path.exists() else {}
    for base in bases:
        if only and base not in only:
            continue
        for tag in TAGS:
            d = STEMS / base / tag
            dry, sr = sf.read(d / "dry.wav", dtype="float32")
            assert sr == RATE
            lens_path = lens_stem(base, tag)
            lens, _ = sf.read(lens_path, dtype="float32")
            envs = analyse(dry)
            rec = {"seconds": round(len(dry) / sr, 3), "layers": {}, "slider_lufs": {}}
            rec["layers"]["dry"] = {"lufs": round(lufs(dry) - PY_OFFSET, 2)}
            rec["layers"]["lens"] = {
                "lufs": round(lufs(lens) - PY_OFFSET, 2),
                **json.loads((d / "lens.json").read_text()),
            }
            blob = {}
            blob["dry"], n = flac_b64(d / "dry.wav")
            blob["lens"], _ = flac_b64(lens_path)
            size = n
            for note in NOTES:
                for wave in WAVES:
                    name = robot_name(note, wave)
                    p = d / f"{name}.wav"
                    if not p.exists():
                        y, m = to_level(robot(dry, note, wave, envs=envs), sr)
                        sf.write(p, y, sr, subtype="PCM_16")
                    y, _ = sf.read(p, dtype="float32")
                    rec["layers"][f"{note} {wave}"] = {"lufs": round(lufs(y) - PY_OFFSET, 2)}
                    for voice_name, voice in (("dry", dry), ("lens", lens)):
                        rec["slider_lufs"][f"{note} {wave} | {voice_name}"] = [
                            round(lufs(np.cos(w * np.pi / 2) * voice + np.sin(w * np.pi / 2) * y) - PY_OFFSET, 2)
                            for w in WETS
                        ]
                    blob[f"{note} {wave}"], n = flac_b64(p)
                    size += n
            (DATA / f"{base}__{tag}.js").write_text(
                f"R2.loaded({json.dumps(base)}, {json.dumps(tag)}, {json.dumps(blob)});\n", encoding="utf-8"
            )
            report[f"{base}/{tag}"] = rec
            allv = [v for row in rec["slider_lufs"].values() for v in row]
            print(f"  {base:<22} {tag}  {rec['seconds']:6.2f}s  lens moved {rec['layers']['lens']['moved_samples']:+d} samples  "
                  f"slider {min(allv):.1f} to {max(allv):.1f} LUFS  data {size / 1e6:.1f} MB", flush=True)  # fmt: skip
            path.write_text(json.dumps(report, indent=1) + "\n")
    return 0


if __name__ == "__main__":
    np.seterr(all="ignore")
    sys.exit(main())
