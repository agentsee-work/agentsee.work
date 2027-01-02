#!/usr/bin/env python3
"""Where the robot starts losing words, for round three's voices (AGE-173). Round two's two recognisers
and its way of counting (sweep.py), on a smaller plan: for every voice on the page, a few robots at a
few places on the slider, lens off. Writes sweep.json here in round two's shape; run again to carry on.

    HF_HOME=../models/hf ../../venv-voice/bin/python sweep3.py [base ...]
"""

import json
import sys
import time

import r3lib  # noqa: F401
import sweep
from r3lib import BANDS, HERE, SHARP, TAGS, show, texts

ROBOTS = (("E3", "saw"), ("E3", "phase"), ("B3", "saw"), ("E4", "saw"), ("E4", "phase"), ("E2", "saw"))
WETS = (0.35, 0.5, 0.75, 1.0)
BUDGET = 17 * 60  # seconds: stop cleanly before this machine's limit on a job


def main():
    t0 = time.time()
    only = sys.argv[1:]
    page = [b["name"] for b in json.loads((HERE / "page_bases.json").read_text())]
    path = HERE / "sweep.json"
    done = json.loads(path.read_text()) if path.exists() else {}
    script = {tag: texts()[tag].split() for tag in TAGS}
    todo = []
    for base in page:
        if only and base not in only:
            continue
        plan = [dict(base=base, note="E2", wave="saw", wet=0.0)]
        plan += [dict(base=base, note=n, wave=w, wet=wet) for n, w in ROBOTS for wet in WETS]
        for s in plan:
            s = {**dict(lens=False, bands=BANDS, sharp=SHARP), **s}
            for tag in TAGS:
                key = f"{show(s)} | {tag}"
                if key not in done:
                    todo.append((key, s, tag))
    print(f"{len(todo)} to hear", flush=True)
    for i in range(0, len(todo), 48):
        if time.time() - t0 > BUDGET:
            print(f"stopped by its own clock with {len(todo) - i} left; run again to carry on", flush=True)
            break
        chunk = todo[i : i + 48]
        audio = [sweep.quick(s, tag) for _, s, tag in chunk]
        heard = {which: sweep.hear(audio, which) for which in sweep.LISTENERS}
        for n, (key, s, tag) in enumerate(chunk):
            done[key] = dict(
                groups=["grid3"], setting=s, line=tag,
                heard={w: heard[w][n][0] for w in heard}, score={w: heard[w][n][1] for w in heard},
                differs={w: sweep.differing(script[tag], heard[w][n][0]) for w in heard},
            )  # fmt: skip
        print(f"  heard {min(i + 48, len(todo))} at {time.time() - t0:.0f}s", flush=True)
        path.write_text(json.dumps(done, indent=1, ensure_ascii=False) + "\n")
    for rec in done.values():  # what each lost against its own voice with no robot
        s = rec["setting"]
        dry = done.get(
            f"{show({**s, 'note': 'E2', 'wave': 'saw', 'wet': 0.0, 'lens': False, 'bands': BANDS, 'sharp': SHARP})} | {rec['line']}"
        )
        rec["lost"], rec["lost_n"] = {}, {}
        for w in sweep.LISTENERS:
            base_diff = {str(i) for i in dry["differs"][w]} if dry else set()
            lost = {int(i): g for i, g in rec["differs"][w].items() if str(i) not in base_diff}
            rec["lost"][w] = [[script[rec["line"]][i], g] for i, g in sorted(lost.items())]
            rec["lost_n"][w] = len(lost)
    path.write_text(json.dumps(done, indent=1, ensure_ascii=False) + "\n")
    return 0


if __name__ == "__main__":
    sweep.np.seterr(all="ignore")
    sys.exit(main())
