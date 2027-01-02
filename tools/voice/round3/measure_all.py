#!/usr/bin/env python3
"""Measure every round-three candidate, both halves (AGE-173). Kept in measured.json, so a voice is
measured once; run again after making more.

    ../../venv-voice/bin/python measure_all.py acoustic       pitch, formants, level, length (CPU)
    HF_HOME=../models/hf ../../venv-voice/bin/python measure_all.py heard    the two recognisers (GPU)

A candidate is every folder under stems/ that has a dry.wav for both lines."""

import json
import sys
from multiprocessing import Pool

import numpy as np
from r3lib import HERE, STEMS, TAGS

PATH = HERE / "measured.json"


def load():
    return json.loads(PATH.read_text()) if PATH.exists() else {}


def names():
    return sorted(d.name for d in STEMS.iterdir() if all((d / t / "dry.wav").exists() for t in TAGS))


def _ac(job):
    from m3 import acoustic

    name, tag = job
    return name, tag, acoustic(STEMS / name / tag / "dry.wav", tag)


def main():
    what = sys.argv[1]
    only = sys.argv[2:]
    done = load()
    todo = [n for n in names() if not only or any(o in n for o in only)]
    if what == "acoustic":
        from m3 import anchors

        anchors()
        jobs = [(n, t) for n in todo for t in TAGS if "f0_hz" not in done.get(n, {}).get(t, {})]
        with Pool(10) as pool:
            for k, (name, tag, m) in enumerate(pool.imap_unordered(_ac, jobs)):
                done.setdefault(name, {}).setdefault(tag, {}).update(m)
                if k % 10 == 9:
                    PATH.write_text(json.dumps(done, indent=1, sort_keys=True) + "\n")
        PATH.write_text(json.dumps(done, indent=1, sort_keys=True) + "\n")
        for n in todo:
            print(f"  {n:<32} " + "   ".join(f"{done[n][t]['f0_hz']} Hz sd {done[n][t]['f0_sd_st']} st  dF {done[n][t]['dF']} "
                  f"between {done[n][t]['between']:+.2f}" for t in TAGS))  # fmt: skip
    elif what == "heard":
        from m3 import words_wrong

        jobs = [(n, t) for n in todo for t in TAGS if "medium" not in done.get(n, {}).get(t, {})]
        for i in range(0, len(jobs), 24):
            part = jobs[i : i + 24]
            got = words_wrong([(STEMS / n / t / "dry.wav", t) for n, t in part])
            for (n, t), g in zip(part, got, strict=True):
                done.setdefault(n, {}).setdefault(t, {}).update(g)
                print(f"  {n:<32} {t}  medium {g['medium']['wrong']}  tiny {g['tiny']['wrong']}", flush=True)
            PATH.write_text(json.dumps(done, indent=1, sort_keys=True) + "\n")
    return 0


if __name__ == "__main__":
    np.seterr(all="ignore")
    sys.exit(main())
