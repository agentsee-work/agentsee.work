#!/usr/bin/env python3
"""The fixed picks of round two as plain files (AGE-173), for listening away from the page.

    HF_HOME=../models/hf ../../venv-voice/bin/python make_picks.py

Reads picks_spec.json ([{"setting", "why"}], best first). Writes picks/<n>-<setting>__A1-close.wav and
__A2-open.wav (48 kHz mono, -16 LUFS by the show's own meter, peaks under -1 dBTP), each put through
both recognisers, and picks/picks.json."""

import json
import sys

import numpy as np
import soundfile as sf
from r2lib import HERE, TAGS, mixed, parse, show, slug, stem, texts, to16k
from sweep import differing, hear

sys.path.insert(0, str(HERE.parent))
from measure_voices import one as measure_sound  # noqa: E402
from seamlib import measure  # noqa: E402

OUT = HERE / "picks"


def main():
    spec = json.loads((HERE / "picks_spec.json").read_text())
    OUT.mkdir(exist_ok=True)
    for old in OUT.glob("*.wav"):
        old.unlink()
    rows, audio, where = [], [], []
    for n, p in enumerate(spec, 1):
        s = parse(p["setting"])
        row = dict(rank=n, setting=show(s), why=p["why"], files={})
        for tag in TAGS:
            x, _ = mixed(s, tag)
            name = f"{n}-{slug(s)}__{tag}.wav"
            sf.write(OUT / name, x, 48000, subtype="PCM_16")
            m = measure(OUT / name)
            snd = measure_sound(OUT / name, len(texts()[tag].split()))
            row["files"][tag] = dict(
                file=name,
                seconds=round(len(x) / 48000, 2),
                lufs=m["lufs"],
                tp=m["tp"],
                words_per_minute=snd["words_per_minute"],
            )
            audio.append(to16k(x))
            where.append((row, tag))
            # the same voice with no robot and no lens, so that what the robot changed can be told from what was there already
            dry, sr = sf.read(stem(s["base"], tag, "dry"), dtype="float32")
            audio.append(to16k(dry, sr))
        rows.append(row)
    heard = {w: hear(audio, w) for w in ("medium", "tiny")}
    for i, (row, tag) in enumerate(where):
        script = texts()[tag].split()
        f = row["files"][tag]
        f["heard"] = {w: heard[w][2 * i][0] for w in heard}
        f["heard_voice_alone"] = {w: heard[w][2 * i + 1][0] for w in heard}
        f["differs"], f["new_with_the_treatment"] = {}, {}
        note = []
        for w, label in (("medium", "forgiving"), ("tiny", "strict")):
            mix, alone = differing(script, heard[w][2 * i][0]), differing(script, heard[w][2 * i + 1][0])
            f["differs"][w] = sorted({script[j]: g for j, g in mix.items()}.items())
            new = [[script[j].strip(".,"), g] for j, g in sorted(mix.items()) if j not in alone]
            new = [
                x for k, x in enumerate(new) if k == 0 or x[1] != new[k - 1][1]
            ]  # one mishearing over two words is said once
            f["new_with_the_treatment"][w] = new
            note.append(
                f"{label} recogniser, against the voice alone: "
                + (
                    "nothing new"
                    if not new
                    else "new, " + ", ".join(f"\u201c{g}\u201d at \u201c{a}\u201d" for a, g in new)
                )
            )
        f["heard_note"] = "; ".join(note)
        print(f"  {f['file']:<64} {f['seconds']:5.2f}s  {f['lufs']:.1f} LUFS  {f['tp']:.1f} dBTP  {f['heard_note']}")
    (OUT / "picks.json").write_text(json.dumps(rows, indent=1, ensure_ascii=False) + "\n")
    return 0


if __name__ == "__main__":
    np.seterr(all="ignore")
    sys.exit(main())
