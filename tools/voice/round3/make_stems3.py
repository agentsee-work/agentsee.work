#!/usr/bin/env python3
"""The layers round three's page mixes (AGE-173): round two's make_stems.py, run on this folder.

    ../../venv-voice/bin/python make_stems3.py [base ...]

Reads page_bases.json here; writes stems/<base>/<line>/{lens,robot-<note>-<wave>}.wav, stems.json and
page-data/<base>__<line>.js, all in round3/. The robot now has six notes (B3 and E4 added), so every
base has 24 robot layers. Round two's code does the work; r3lib points it here."""

import sys

import r3lib  # noqa: F401  (first: it repoints round two's library at this folder)
import make_stems

assert make_stems.HERE == r3lib.HERE and make_stems.STEMS == r3lib.STEMS and make_stems.DATA.parent == r3lib.HERE
assert {"B3", "E4"} <= set(make_stems.NOTES)

if __name__ == "__main__":
    make_stems.np.seterr(all="ignore")
    sys.exit(make_stems.main())
