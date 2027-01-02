#!/usr/bin/env python3
"""Round three's fixed picks as plain files (AGE-173): round two's make_picks.py, run on this folder.

    HF_HOME=../models/hf ../../venv-voice/bin/python make_picks3.py

Reads picks_spec.json here; writes picks/<n>-<setting>__A1-close.wav and __A2-open.wav (48 kHz mono,
-16 LUFS, peaks under -1 dBTP), each heard by both recognisers, and picks/picks.json and picks/picks.md."""

import json
import sys

import r3lib  # noqa: F401  (first: it repoints round two's library at this folder)
import make_picks

assert make_picks.HERE == r3lib.HERE and make_picks.OUT.parent == r3lib.HERE

if __name__ == "__main__":
    make_picks.np.seterr(all="ignore")
    rc = make_picks.main()
    rows = json.loads((make_picks.OUT / "picks.json").read_text())
    md = ["# Seymour's voice, round three: the picks (AGE-173)", "",
          "Each is two files, the close of part 1 and the opening of part 2, at -16 LUFS with peaks under -1 dBTP.",
          "Nobody has listened to these: they were chosen by measurement. Best guess first.", ""]  # fmt: skip
    for r in rows:
        f = r["files"]
        md.append(
            f"{r['rank']}. `{f['A1-close']['file']}` and `{f['A2-open']['file']}`: {r['why']} Setting: `{r['setting']}`."
        )
    (make_picks.OUT / "picks.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    sys.exit(rc)
