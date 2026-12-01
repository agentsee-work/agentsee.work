#!/usr/bin/env python3
"""
Where each person's face is in their camera, and where their panel of the
picture should look.

    ./tools/frame.py ep7              # find the faces (kept; a few minutes), print the framing
    ./tools/frame.py ep7 --force      # find them again
    ./tools/frame.py ep7 --sheet      # also a sheet of frames with each framing drawn, under mix/

A panel of the episode is a slice of one person's camera: the middle third
of it, when three people sit side by side. Cut from the middle it was right
for someone who sits in the middle and stays there, and episode 7's guest
did neither: half his face was outside his panel for minutes at a time.

So the panel looks where the face is. Faces are found twice a second in
each camera (YuNet, in OpenCV; its own venv, build/venv-frame, which this
script re-runs itself under) and kept in mix/faces.json, since they depend
on the recording alone. From them plan() chooses, for each person, where
the slice sits through the episode:

  One place per section. A section is what runs between two cards, so a
  change of framing happens behind a card, where nobody sees it. A passage
  cut.py moved is a section of its own. The place is the middle of where
  the face was over the section's kept time, not counting what was cut.

  Still within a section, unless the face leaves. A slice has little room
  either side of a head, and someone who settles somewhere else for the
  rest of a chapter would sit half out of it. When the face is cut by the
  edge of the slice for longer than a lean, the section is divided there
  and each part gets its own place, with a slow glide between them. A lean
  and back is left alone: following it would be two moves in ten seconds.

assemble.py asks for the plan when it builds the two-up, and clips.py for
where a clip's panels look. Without the venv, or with no face found, the
slice is cut from the middle as before, and the render says so.
"""

import argparse
import hashlib
import os
import pathlib
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor

from eplib import ROOT, die, ep_dir, load_json, save_json

VENV = ROOT / "build" / "venv-frame" / "bin" / "python"
MODEL = ROOT / "build" / "models" / "face_detection_yunet_2023mar.onnx"
MODEL_URL = (
    "https://github.com/opencv/opencv_zoo/raw/main/models/face_detection_yunet/face_detection_yunet_2023mar.onnx"
)
MODEL_SHA = "8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4"
RATE = 2  # faces looked for per second
SEE = (640, 360)  # the size a frame is looked at; a face on a webcam is a hundred pixels wide at this


def video_sig(path):
    st = pathlib.Path(path).stat()
    return [st.st_size, int(st.st_mtime)]


def find_faces(path, width, height):
    """One camera's faces, RATE a second: [cx, cy, w, h, score] in the camera's own pixels, or None where no
    face was found. Of several, the one that is largest and surest: a picture on the wall has a face too."""
    import cv2
    import numpy as np

    w, h = SEE
    det = cv2.FaceDetectorYN.create(str(MODEL), "", (w, h), 0.6, 0.3, 50)
    proc = subprocess.Popen(
        ["ffmpeg", "-nostdin", "-v", "error", "-i", str(path), "-vf", f"fps={RATE},scale={w}:{h}"]
        + ["-f", "rawvideo", "-pix_fmt", "bgr24", "-"],
        stdout=subprocess.PIPE,
    )
    out, sx, sy = [], width / w, height / h
    while True:
        buf = proc.stdout.read(w * h * 3)
        if len(buf) < w * h * 3:
            break
        _, faces = det.detect(np.frombuffer(buf, dtype=np.uint8).reshape(h, w, 3))
        if faces is None or not len(faces):
            out.append(None)
            continue
        f = max(faces, key=lambda f: f[2] * f[3] * f[14])
        out.append(
            [
                round(float(f[0] + f[2] / 2) * sx, 1),
                round(float(f[1] + f[3] / 2) * sy, 1),
                round(float(f[2]) * sx, 1),
                round(float(f[3]) * sy, 1),
                round(float(f[14]), 3),
            ]
        )
    proc.wait()
    return out


def faces(d, m, force=False, quiet=False):
    """mix/faces.json for an episode, found if it is not there or the recordings changed. From a python
    without OpenCV the finding is run under build/venv-frame; None when there is no such venv."""
    rec = d / "mix" / "faces.json"
    want = {p["short"]: [p["video"]["file"], *video_sig(d / p["video"]["file"])] for p in m["participants"]}
    if rec.exists() and not force:
        got = load_json(rec)
        if got.get("videos") == want and got.get("rate") == RATE and got.get("model") == MODEL_SHA:
            return got
    try:
        import cv2  # noqa: F401
    except ImportError:
        if not VENV.exists():
            return None
        r = subprocess.run([str(VENV), str(pathlib.Path(__file__).resolve()), d.name, "--find-only"])
        return load_json(rec) if r.returncode == 0 and rec.exists() else None
    if not MODEL.exists():
        import urllib.request

        MODEL.parent.mkdir(parents=True, exist_ok=True)
        urllib.request.urlretrieve(MODEL_URL, MODEL)  # noqa: S310
    if hashlib.sha256(MODEL.read_bytes()).hexdigest() != MODEL_SHA:
        die(f"{MODEL.relative_to(ROOT)} is not the model this was written against; remove it to fetch it again")
    if not quiet:
        print(f"  finding faces in {len(m['participants'])} cameras, {RATE} a second")
    with ThreadPoolExecutor(max_workers=len(m["participants"])) as ex:
        found = list(
            ex.map(
                lambda p: find_faces(d / p["video"]["file"], p["video"]["width"], p["video"]["height"]),
                m["participants"],
            )
        )
    got = {
        "rate": RATE,
        "model": MODEL_SHA,
        "videos": want,
        "people": {p["short"]: f for p, f in zip(m["participants"], found)},
    }
    (d / "mix").mkdir(exist_ok=True)
    save_json(rec, got)
    return got


# Seconds a face may be cut by the edge before it counts as having moved, not leant. On episode 7 the guest's
# face was whole in his slice for 70.1% of the kept time from the middle of the camera, 97.9% with a place per
# section and no glides at all, 99.4% with the two glides this allows and 99.7% with the nine that 6 s did.
LEAN = 15.0
GLIDE = 2.0  # seconds the slice takes to follow, half before the moment and half after
ROOM = 0.02  # of the slice's width: how near the edge a face may come
SAME = 0.06  # of the slice's width: two places nearer than this are one place
JUMP = 30.0  # seconds of recording an edit may skip and stay one section (assemble.episode_video's rule)


def sections(edl):
    """The edit as stretches of the recording that play on from one another: (t0, t1) in recording time, in
    the order they are heard. A card ends one, and so does the edit going back or far ahead in the recording,
    which is how a passage cut.py moved comes to be its own."""
    out, cur = [], None
    for it in edl["items"]:
        if it["type"] != "src":
            cur = None
            continue
        if cur is None or not (cur[1][-1][0] <= it["t0"] <= cur[1][-1][1] + JUMP):
            cur = (len(out), [])
            out.append(cur[1])
        cur[1].append((it["t0"], it["t1"]))
    return out


def plan(found, people, edl, panels):
    """Where each person's slice sits through the episode. `people` is the manifest's participants, `panels`
    how many share the picture's width. For each short name:

      {"slice": its width in the camera's pixels, "x0": its middle before anything moves,
       "moves": [{"t", "secs", "to"}]   recording time; secs 0 is a change behind a card or at a cut,
       "sections", "glides", "whole_before", "whole_after"}

    whole_* is the share of the kept looks in which the face is not cut by the slice's edge: from the middle
    of the camera, as it used to be, and as planned."""
    import numpy as np

    from eplib import video_offset

    secs_ = sections(edl)
    spans = sorted((s[0][0], s[-1][1], i) for i, s in enumerate(secs_))
    rate = found["rate"]
    out = {}
    for p in people:
        looks = found["people"].get(p["short"]) or []
        w_cam, h_cam = p["video"]["width"], p["video"]["height"]
        cw = min(w_cam, int(h_cam * (1920 // panels) / 1080))
        mid = w_cam / 2
        if not any(looks) or cw >= w_cam:
            out[p["short"]] = {"slice": cw, "x0": mid, "moves": [], "sections": len(secs_), "glides": 0}
            continue
        t = np.arange(len(looks)) / rate + video_offset(p)
        have = np.array([x is not None for x in looks])
        cx = np.interp(t, t[have], np.array([x[0] for x in looks if x]))
        fw = np.interp(t, t[have], np.array([x[2] for x in looks if x]))
        # two seconds' middle value: a look that found the wrong face, or half of one, is not a move
        pad = np.pad(cx, 2, mode="edge")
        cx = np.median(np.stack([pad[i : i + len(cx)] for i in range(5)]), axis=0)
        tol = np.maximum(cw / 2 - 0.55 * fw - ROOM * cw, 0.08 * cw)
        lo, hi = cw / 2, w_cam - cw / 2

        def place(idx, cx=cx, lo=lo, hi=hi):
            # to eight pixels, so a re-cut that drops a few looks does not shift every place and rebuild the two-up
            return float(min(hi, max(lo, 8 * round(float(np.median(cx[idx])) / 8))))

        def fit(idx, cx=cx, tol=tol, place=place):
            """idx: the kept looks of one stretch, in order. [(first look, place)], one or more."""
            c = place(idx)
            gone = np.abs(cx[idx] - c) > tol[idx]
            best, a = None, None
            for k, g in enumerate([*gone, False]):
                if g and a is None:
                    a = k
                elif not g and a is not None:
                    if k - a >= LEAN * rate and (best is None or k - a > best[1] - best[0]):
                        best = (a, k)
                    a = None
            if best is None:
                return [(idx[0], c)]
            parts = [idx[: best[0]], idx[best[0] : best[1]], idx[best[1] :]]
            return [x for part in parts if len(part) for x in fit(part)]

        moves, x0, glides, at, kept_all = [], None, 0, {}, []
        for i, sec in enumerate(secs_):
            kept = np.flatnonzero(np.any([(t >= a) & (t < b) for a, b in sec], axis=0))
            if not len(kept):
                kept = np.flatnonzero((t >= sec[0][0] - 1) & (t <= sec[-1][1] + 1))
            if not len(kept):
                continue
            kept_all.append(kept)
            pieces = fit(kept)
            # a part too short to be worth a move of its own, or as good as where the slice already is, stays
            merged = []
            for j, (first, c) in enumerate(pieces):
                end = pieces[j + 1][0] if j + 1 < len(pieces) else kept[-1] + 1
                n_ = int(((kept >= first) & (kept < end)).sum())
                if merged and (n_ < LEAN * rate or abs(c - merged[-1][1]) < SAME * cw):
                    continue
                merged.append((first, c))
            at[i] = merged
        for k, (a, _b, i) in enumerate(spans):
            if i not in at:
                continue
            for j, (first, c) in enumerate(at[i]):
                if x0 is None:
                    x0, here = c, c
                    continue
                if c == here:
                    continue
                if j == 0:
                    # between two stretches of the recording: behind a card, or where the edit jumps
                    moves.append({"t": round((spans[k - 1][1] + a) / 2, 3), "secs": 0, "to": c})
                else:
                    moves.append({"t": round(float(t[first]) - GLIDE / 2, 3), "secs": GLIDE, "to": c})
                    glides += 1
                here = c
        kept = np.concatenate(kept_all) if kept_all else np.arange(0)
        where = np.full(len(t), x0 if x0 is not None else mid)
        here = x0
        for mv in moves:
            u = np.clip((t - mv["t"]) / mv["secs"], 0, 1) if mv["secs"] else (t >= mv["t"]).astype(float)
            where += (mv["to"] - here) * u * u * (3 - 2 * u)
            here = mv["to"]

        def whole(c, kept=kept, cx=cx, fw=fw, cw=cw):
            c = c[kept] if hasattr(c, "__len__") else c
            return round(float((np.abs(cx[kept] - c) + 0.5 * fw[kept] <= cw / 2).mean()), 4) if len(kept) else None

        out[p["short"]] = {
            "slice": cw,
            "x0": x0 if x0 is not None else mid,
            "moves": moves,
            "sections": len(at),
            "glides": glides,
            "whole_before": whole(mid),
            "whole_after": whole(where),
        }
    return out


def clip_place(found, p, kept, cw, ch, level=0.45):
    """Where a clip's panel is cut from one person's camera: the left and top of a cw x ch piece, the same for
    the whole clip, with the face's middle across it and `level` of the way down it. `kept` is the clip's
    stretches of the recording. The middle of the camera when no face was found."""
    from eplib import video_offset

    w, h = p["video"]["width"], p["video"]["height"]
    looks = (found or {}).get("people", {}).get(p["short"]) or []
    off, rate = video_offset(p), (found or {}).get("rate", RATE)
    seen = [x for i, x in enumerate(looks) if x and any(a <= i / rate + off < b for a, b in kept)]
    if not seen:
        return (w - cw) // 2, (h - ch) // 2
    cx = sorted(x[0] for x in seen)[len(seen) // 2]
    cy = sorted(x[1] for x in seen)[len(seen) // 2]
    return (
        int(min(w - cw, max(0, 2 * round((cx - cw / 2) / 2)))),
        int(min(h - ch, max(0, 2 * round((cy - level * ch) / 2)))),
    )


def middle_at(pl, t):
    """The middle of a person's slice at recording time t: the plan as crop_x() gives it to ffmpeg."""
    c = here = pl["x0"]
    for mv in pl["moves"]:
        u = min(1.0, max(0.0, (t - mv["t"]) / mv["secs"])) if mv["secs"] else float(t >= mv["t"])
        c += (mv["to"] - here) * u * u * (3 - 2 * u)
        here = mv["to"]
    return c


def sheet(d, m, edl, pl, out, across=8):
    """A sheet to look at: each person's camera at moments spread over the kept time, the slice from the
    middle of the camera in red and the planned one in green."""
    import cv2
    import numpy as np

    from eplib import video_offset

    kept = [(a, b) for sec in sections(edl) for a, b in sec if b - a > 1.0]
    picks = [kept[round(i * (len(kept) - 1) / (across - 1))] for i in range(across)]
    rows = []
    for p in m["participants"]:
        x, row = pl[p["short"]], []
        for a, b in picks:
            t = (a + b) / 2
            r = subprocess.run(
                ["ffmpeg", "-nostdin", "-v", "error", "-ss", f"{max(0.0, t - video_offset(p)):.3f}"]
                + ["-i", str(d / p["video"]["file"]), "-frames:v", "1", "-vf", "scale=480:270"]
                + ["-f", "rawvideo", "-pix_fmt", "bgr24", "-"],
                capture_output=True,
            )
            if len(r.stdout) != 480 * 270 * 3:
                row.append(np.zeros((270, 480, 3), dtype=np.uint8))
                continue
            im = np.frombuffer(r.stdout, dtype=np.uint8).reshape(270, 480, 3).copy()
            k = 480 / p["video"]["width"]
            half = x["slice"] / 2
            for mid, colour in ((p["video"]["width"] / 2, (0, 0, 255)), (middle_at(x, t), (0, 220, 0))):
                cv2.rectangle(im, (round((mid - half) * k), 1), (round((mid + half) * k) - 1, 268), colour, 2)
            cv2.putText(im, f"{int(t // 60)}:{int(t % 60):02d}", (6, 18), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (255,) * 3, 1)
            row.append(im)
        rows.append(np.hstack(row))
    cv2.imwrite(str(out), np.vstack(rows))
    return out


def crop_x(pl, width):
    """ffmpeg's expression for the left edge of a person's slice at time t, from their plan: a sum of steps
    and eased glides. `width` is the camera's, to keep the slice inside it."""
    half = pl["slice"] / 2
    terms, here = [f"st(1,{pl['x0'] - half:.0f})"], pl["x0"]
    for mv in pl["moves"]:
        d = mv["to"] - here
        if mv["secs"]:
            terms.append(f"st(0,clip((t-{mv['t']:.3f})/{mv['secs']:.3f},0,1))")
            terms.append(f"st(1,ld(1)+{d:.0f}*ld(0)*ld(0)*(3-2*ld(0)))")
        else:
            terms.append(f"st(1,ld(1)+{d:.0f}*gte(t,{mv['t']:.3f}))")
        here = mv["to"]
    return ";".join(terms) + f";clip(ld(1),0,{width - pl['slice']})"


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("slug")
    ap.add_argument("--force", action="store_true", help="find the faces again")
    ap.add_argument("--find-only", action="store_true", help="find the faces and stop")
    ap.add_argument("--sheet", action="store_true", help="mix/framing.png: each camera with both slices drawn")
    a = ap.parse_args()
    if sys.prefix == sys.base_prefix and VENV.exists() and pathlib.Path(sys.prefix) != VENV.parent.parent:
        os.execv(str(VENV), [str(VENV), *sys.argv])  # noqa: S606
    d = ep_dir(a.slug)
    m = load_json(d / "manifest.json")
    got = faces(d, m, force=a.force)
    if got is None:
        die("no build/venv-frame: python3 -m venv build/venv-frame, then pip install -r tools/requirements/frame.txt")
    for short, f in got["people"].items():
        seen = [x for x in f if x]
        print(f"  {short}: a face in {len(seen)} of {len(f)} looks")
    if a.find_only or not (d / "edl.json").exists():
        return 0
    pl = plan(got, m["participants"], load_json(d / "edl.json"), len(m["participants"]))
    for short, x in pl.items():
        print(
            f"  {short}: {x['sections']} sections, {len(x['moves']) - x['glides']} changes behind a card,"
            f" {x['glides']} glides; face whole in the slice"
            f" {100 * (x.get('whole_before') or 0):.1f}% -> {100 * (x.get('whole_after') or 0):.1f}%"
        )
        for mv in x["moves"]:
            if mv["secs"]:
                print(f"      glide at {mv['t']:.1f}s of the recording, to {mv['to']:.0f}")
    if a.sheet:
        print(f"  {sheet(d, m, load_json(d / 'edl.json'), pl, d / 'mix' / 'framing.png').relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
