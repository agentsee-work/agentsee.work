#!/usr/bin/env python3
"""
An episode's cards, rendered — the animated ones as video, the rest as PNG.

    ./tools/cards.py ep0 --title "Introductions and the premise" --number 0
    ./tools/cards.py ep0 --chapter 2 "The evolution of software agencies"
    ./tools/cards.py ep0 --preview            # fast, for checking the words

The title card opens the episode over the sting and the end card closes it
under the outro. Both are show.py layouts with the mark animated through one
of eyeanim.py's chains — `intro` wakes the eye as the music starts, `signoff`
closes it at the end — so there is one copy of the layout and one model of
how the eye moves, and this file only joins them.

Chapter cards are static. They sit between segments for the length of the
button cue, and assemble.py asks for them as it needs them.

On a guest's episode the eye is the guest's (AGE-159; show.face reads the
claim from episode.json). The waking and the closing stay the show's: the
title card wakes through `intro` and lands on the guest's pose where it
would land on `alert`, or plays the guest's chain once awake; the end card
holds the guest's pose, or plays their chain twice, and then he goes to
sleep. A chapter card holds the pose, or the chain's last step, and when
the title card or a chapter card ends the eye leaves it for the corner of
the picture and plays there over the talk (travellers(), which assemble.py
asks for). An episode with no claim renders exactly as before.

One part of a split recording (episode.json "split", AGE-164) says so on its
title card: "Part 1 of 2" on a line of its own under the title, beside the
guest's Seymour like any card of theirs. The chapter cards and the end card
name no episode and are the same for a part.

Output lands in build/episodes/<slug>/cards/:
  title.mp4, title.png      the opening card, held to --title-dur seconds
  end.mp4, end.png          the closing card, held to --end-dur seconds
  chapter-NN.png            one per chapter boundary

Rendering follows eyeanim.py's rules, learned the hard way there: one Chrome
launch per distinct frame, never a grid; supersample anything that moves;
average sub-frames so edges do not crawl. A card is 95% hold, so the distinct
frames are few and the cost is small.
"""

import argparse
import pathlib
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor

from banner import THEMES
from eplib import ROOT, ep_dir, load_json, need, part_mark, run, save_json
from eye import mark_css
from eyeanim import CHAINS, HOLD, TRANS, ease, frame_key, lerp, merge, render_alpha, step_axes, timeline
from show import ASSETS, _mark, build, credits, face, face_key

CARDS = {
    # name: (layout, chain, note)
    "title": ("titlecard", "intro", "wakes as the sting starts, holds alert"),
    "end": ("endcard", "signoff", "warm, then closed, held under the outro"),
}


# How long the end card holds the guest's eye still before it moves: assemble.py fades the card in over a
# second (XF_END), and a chain played under that fade is not seen.
END_LEAD = 1.4

# The traveller: where a card's eye goes when the card ends (seconds, and pixels of the 1920x1080 picture).
# He leaves the card's place for the top left corner in `glide`, plays there, holds `hold` and is gone in
# `fade`. A pose turns to attentive on the way (`settle` there) and back into the pose in `turn`. Behind him
# is a roundel of the card's paper, `dark` at its middle, whole out to `solid` mark-widths and gone by `edge`.
TRAVEL = dict(
    glide=0.6, settle=0.3, turn=0.4, hold=1.0, fade=0.5, width=130, at=(128, 124), solid=0.55, edge=0.95, dark=0.88
)
# Where each card's layout puts the mark (show.py lay_chapter, lay_titlecard): its width, and the x of its
# middle. How far down it sits depends on how the title wrapped, so that is read off the card as drawn. The
# third number is how many frames he waits before he moves: a chapter card ends on a cut, and the title card
# fades out under him for 0.6 s (assemble.py XF_IN), where an eye already moving was seen twice.
LEAVES = {"chapter": (211, 960, 0), "title": (186, 267, 15)}


def render_ss(html, out, w, h, ss=2):
    """Opaque page at ss x resolution, downsampled. banner.render() is pinned
    to scale 1, which is right for a still and wrong for a frame that moves:
    on a shallow curve a one-pixel antialiasing ramp still stair-steps."""
    from PIL import Image

    with tempfile.NamedTemporaryFile("w", suffix=".html", delete=False) as f:
        f.write(html)
        src = f.name
    try:
        subprocess.run(
            [
                "google-chrome",
                "--headless=new",
                "--disable-gpu",
                "--hide-scrollbars",
                f"--force-device-scale-factor={ss}",
                f"--window-size={w},{h}",
                f"--screenshot={out}",
                f"file://{src}",
            ],
            check=True,
            capture_output=True,
        )
    finally:
        pathlib.Path(src).unlink(missing_ok=True)
    im = Image.open(out).convert("RGB")
    if im.size != (w, h):
        im = im.resize((w, h), Image.LANCZOS)
    return im


def average(ims):
    import numpy as np
    from PIL import Image

    acc = sum(np.asarray(im, dtype=np.float64) for im in ims) / len(ims)
    return Image.fromarray(np.clip(acc + 0.5, 0, 255).astype("uint8"), "RGB")


def chain_frames(name, rate):
    """A named chain's frames at its own pace."""
    c = CHAINS[name]
    return timeline(
        c["seq"],
        rate,
        c.get("hold", HOLD),
        c.get("trans", TRANS),
        blink=False,
        jitter=c.get("jitter", 0.0),
        roll=c.get("roll"),
    )


def card_frames(card, chain, rate, guest=None, room=None):
    """Every sub-frame of an animated card's motion, before the hold.

    Without a guest's face it is the card's chain as CARDS names it. With one
    (show.face), the show's chain wraps the guest's:

      title   `intro` up to its last step, which becomes the guest's pose; or,
              for a guest's chain, the wake to attentive and then the chain,
              eased into from attentive (a chain that itself starts asleep
              is the waking). He ends where the chain ends, and holds there
              under the title.
      end     the guest's pose held, or their chain played twice, once the
              card has faded in; then he goes to sleep.

    `room` is how many sub-frames the card runs for. A chain that would not
    fit with a second to spare gives way to its last pose, so the card never
    cuts a movement off half way."""
    show = CHAINS[chain]
    pace = (show.get("hold", HOLD), show.get("trans", TRANS))
    if not guest:
        return chain_frames(chain, rate)

    def steps(seq):
        return timeline(seq, rate, *pace, blink=False)

    hold_n = max(1, round(pace[0] * rate))
    if card == "title":
        wake = show["seq"][:-1]  # asleep, attentive: the waking is the show's
        if guest["chain"]:
            played = chain_frames(guest["chain"], rate)
            # A chain that opens where `intro` does (startle, from asleep) is a waking of its own.
            opens_asleep = CHAINS[guest["chain"]]["seq"][0] == show["seq"][0]
            lead = [] if opens_asleep else steps([*wake, played[0]])[:-hold_n]  # the chain brings its own first hold
            if room is None or len(lead) + len(played) + rate <= room:
                return lead + played
        return steps([*wake, guest["pose"]])
    # The end card: the guest's pose or chain, and then he goes to sleep, at the pace of the show's `sleep`.
    # The card fades in over the last of the talk, so he waits until it is there to be seen; a chain is played
    # twice, the card having the room, and once when it has not.
    sleep = CHAINS["sleep"]
    lead = round(END_LEAD * rate)

    def to_sleep(last):
        return timeline([last, sleep["seq"][-1]], rate, pace[0], sleep.get("trans", TRANS), blink=False)

    if guest["chain"]:
        played = chain_frames(guest["chain"], rate)
        close = to_sleep(played[-1])[hold_n:]
        again = steps([played[-1], played[0]])[hold_n:-hold_n] + played
        for body in (played + again, played):
            if room is None or lead + len(body) + len(close) + rate <= room:
                return [dict(body[0]) for _ in range(lead)] + body + close
    out = to_sleep(guest["pose"])
    return [dict(out[0]) for _ in range(lead)] + out


def animate(layout, chain, theme, dur, fps, blur, ss, jobs, fields, out_dir, slug, guest=None):
    """Frames for a card: the chain's motion, then a hold to `dur`. `guest` is
    the episode's face (show.face), when a guest's Seymour is its eye."""
    frames = card_frames(slug, chain, fps * blur, guest, round(dur * fps) * blur)
    n_total = round(dur * fps) * blur
    if len(frames) < n_total:
        frames += [dict(frames[-1]) for _ in range(n_total - len(frames))]
    frames = frames[:n_total]

    w, h = ASSETS[layout][0], ASSETS[layout][1]
    uniq = {}
    for fr in frames:
        uniq.setdefault(frame_key(fr), fr)
    tmp = out_dir / f"_{slug}_tmp"
    tmp.mkdir(parents=True, exist_ok=True)

    def one(item):
        k, fr = item
        html, _, _ = build(
            layout, theme, fields.get("title", ""), fr, **{x: y for x, y in fields.items() if x != "title"}
        )
        return k, render_ss(html, tmp / f"u_{abs(hash(k)) % 10**9:09d}.png", w, h, ss)

    cache = {}
    with ThreadPoolExecutor(max_workers=jobs) as ex:
        for k, im in ex.map(one, uniq.items()):
            cache[k] = im
    seq = tmp / "frames"
    seq.mkdir(exist_ok=True)
    n = 0
    for start in range(0, len(frames) - blur + 1, blur):
        group = [cache[frame_key(frames[start + j])] for j in range(blur)]
        (group[0] if blur == 1 else average(group)).save(seq / f"f_{n:04d}.png")
        n += 1
    mp4 = out_dir / f"{slug}.mp4"
    run(
        [
            "ffmpeg",
            "-nostdin",
            "-y",
            "-framerate",
            fps,
            "-i",
            seq / "f_%04d.png",
            "-c:v",
            "libx264",
            "-preset",
            "slow",
            "-crf",
            "15",
            "-pix_fmt",
            "yuv420p",
            "-r",
            fps,
            mp4,
        ]
    )
    shutil.copyfile(seq / f"f_{n - 1:04d}.png", out_dir / f"{slug}.png")
    shutil.rmtree(tmp)
    return mp4, n, len(uniq)


def static(layout, theme, out, expr=None, **fields):
    """A still card. `expr` is the eye's expression when it is not the layout's own: the guest's pose."""
    from banner import render

    html, w, h = build(layout, theme, fields.pop("title", ""), expr, **fields)
    out.parent.mkdir(parents=True, exist_ok=True)
    render(html, out, w, h)
    return out


def off_the_card(png, theme, edge=16):
    """Whether a card's words run off its top or its foot: anything but the card's paper in the `edge`
    rows at either end of the picture. A layout centres what it is given, so a title too long for the
    card pushes the mark off the top and the strip off the foot, and nothing else says so."""
    import numpy as np
    from PIL import Image

    paper = np.array([int(THEMES[theme]["paper"][i : i + 2], 16) for i in (1, 3, 5)], dtype=np.int16)
    a = np.asarray(Image.open(png).convert("RGB"), dtype=np.int16)
    ends = np.concatenate([a[:edge], a[-edge:]])
    return bool((np.abs(ends - paper).max(axis=2) > 120).any())


def same_face(d, guest):
    """The stills under cards/ are kept from render to render (assemble.py and
    clips.py make one only when it is missing), so they would keep the eye
    they were first drawn with. cards/face.json says whose eye that was; when
    the episode's is another, the chapter cards and the clip plate go, and
    the tools that want them draw them again. Returns what was removed."""
    cards = d / "cards"
    rec = cards / "face.json"
    was = load_json(rec).get("face") if rec.exists() else None
    now = face_key(guest)
    gone = []
    if was != now:
        for p in [*sorted(cards.glob("chapter-*.png")), cards / "clip-plate.png"]:
            if p.exists():
                p.unlink()
                gone.append(p.name)
    if was != now or not rec.exists():
        cards.mkdir(exist_ok=True)
        save_json(rec, {"face": now})
    return gone


def travel_axes(guest, rate):
    """The eye's axes for every sub-frame of the traveller: from the pose the card held, into the guest's chain
    at its own pace or round to attentive and back into their pose, then still to the end of the fade."""
    T = TRAVEL
    pose = step_axes(guest["pose"])

    def ramp(a, b, secs):
        n = max(2, round(secs * rate))
        return [lerp(a, b, ease(f / n)) for f in range(1, n)] + [dict(b)]

    if guest["chain"]:
        played = chain_frames(guest["chain"], rate)
        frames = ramp(pose, played[0], T["glide"]) + played
    else:
        rest = step_axes("attentive")
        frames = ramp(pose, rest, T["glide"])
        frames += [dict(rest) for _ in range(round(T["settle"] * rate))] + ramp(rest, pose, T["turn"])
    return frames + [dict(frames[-1]) for _ in range(round((T["hold"] + T["fade"]) * rate))]


def travellers(d, guest, theme, fps, names, blur=2, ss=2, jobs=24):
    """The guest's eye leaving each card for the corner of the picture, as PNG sequences with alpha that
    assemble.py lays over the talk where the card ends: {card name: (ffmpeg pattern, frames, how well the first
    frame sits on the card's own eye)}.

    A card shows the eye for under three seconds and holds it still, and a guest who claimed a chain saw it
    move twice in an episode. So when a card ends the eye stays: he glides from where the card drew him to the
    top left, plays the chain (or turns into the pose) over the talk, holds and fades. The sclera is filled, as
    the mark always draws it, and a roundel of the card's paper travels behind him, because his lines are cream
    and a wall can be too.

    The eye is rendered once, at the chapter card's size, one Chrome launch per distinct frame (eyeanim's
    rule), and placed per sequence here. Cards whose eye sits in the same place share a sequence. Kept under
    cards/travel/ with what they were made from, and made again when that changes."""
    import numpy as np
    from PIL import Image

    T = TRAVEL
    t = THEMES[theme]
    cards = d / "cards"
    home = cards / "travel"
    w0 = LEAVES["chapter"][0]
    cell = 2 * w0
    paper = tuple(int(t["paper"][i : i + 2], 16) for i in (1, 3, 5))

    def differs(im):  # how far each pixel is from the card's paper: the mark, wherever it is
        a = np.asarray(im.convert("RGB"), dtype=np.int16)
        return np.abs(a - np.array(paper, dtype=np.int16)).max(axis=2)

    def on_paper(sprite):
        im = Image.new("RGBA", sprite.size, (*paper, 255))
        im.alpha_composite(sprite)
        return im

    # where each card's eye is
    starts = {}
    for name in names:
        png = cards / f"{name}.png"
        w, cx, wait = LEAVES["title" if name == "title" else "chapter"]
        if not png.exists():
            continue
        rows = np.flatnonzero((differs(Image.open(png))[:, cx - w // 2 : cx + w // 2] > 120).sum(axis=1) >= 3)
        if len(rows):
            starts[name] = (w, cx, int(rows[0]), wait)
    sig = {"face": face_key(guest), "theme": theme, "fps": fps, "blur": blur, "travel": T, "leaves": LEAVES}
    rec = home / "made.json"
    made = load_json(rec) if rec.exists() else {}
    if made.get("sig") != sig:
        shutil.rmtree(home, ignore_errors=True)
        made = {"sig": sig, "seqs": {}}
    home.mkdir(parents=True, exist_ok=True)
    key = {name: f"{w}-{cx}-{top}-{wait}" for name, (w, cx, top, wait) in starts.items()}
    todo = sorted({k for k in key.values() if k not in made["seqs"]})
    if todo:
        frames = travel_axes(guest, fps * blur)
        pose = step_axes(guest["pose"])
        uniq = {frame_key(pose): pose}
        for fr in frames:
            uniq.setdefault(frame_key(fr), fr)
        mh = w0 * 210 / 240
        css = (
            f"html,body {{ margin:0; background:transparent; }}\n"
            f".mark {{ --mark-w:{w0}px; width:{w0}px; position:absolute; left:{(cell - w0) / 2}px;"
            f" top:{(cell - mh) / 2:.2f}px; filter: drop-shadow(0 0 {round(w0 * 0.2)}px {t['glow']}); }}\n"
            + mark_css(t)
        )
        tmp = home / "_tmp"
        tmp.mkdir(exist_ok=True)

        def one(item):
            k, fr = item
            out = tmp / f"u_{abs(hash(k)) % 10**9:09d}.png"
            render_alpha(f'<!doctype html><meta charset="utf-8"><style>{css}</style>{_mark(fr)}', out, cell, cell, ss)
            im = Image.open(out).convert("RGBA")
            return k, im.resize((cell, cell), Image.LANCZOS) if im.size != (cell, cell) else im

        with ThreadPoolExecutor(max_workers=jobs) as ex:
            cache = dict(ex.map(one, uniq.items()))
        shutil.rmtree(tmp)
        sprites = [
            merge([cache[frame_key(frames[i + j])] for j in range(blur)]) if blur > 1 else cache[frame_key(frames[i])]
            for i in range(0, len(frames) - blur + 1, blur)
        ]
        still = cache[frame_key(pose)]
        still_top = int(np.flatnonzero((differs(on_paper(still)) > 120).sum(axis=1) >= 3)[0])
        for k in todo:
            w, cx, top, wait = (int(x) for x in k.split("-"))
            n = wait + len(sprites)
            card = Image.open(cards / f"{next(nm for nm in key if key[nm] == k)}.png").convert("RGB")
            # The middle of the eye's cell on the card, from the top of the hat, then the few pixels either way
            # that sit the still best on the card's own eye.
            s0 = w / w0
            size0 = round(cell * s0)
            small = still.resize((size0, size0), Image.LANCZOS)
            cy = top + (cell / 2 - still_top) * s0

            def misfit(x, y, card=card, small=small, size0=size0):
                box = (round(x - size0 / 2), round(y - size0 / 2))
                was = card.crop((*box, box[0] + size0, box[1] + size0))
                now = was.convert("RGBA")
                now.alpha_composite(small)
                a, b = np.asarray(was, dtype=np.int16), np.asarray(now.convert("RGB"), dtype=np.int16)
                return float(np.abs(a - b).mean())

            fit, cx, cy = min(
                (misfit(cx + dx, cy + dy), cx + dx, cy + dy) for dx in range(-3, 4) for dy in range(-4, 5)
            )
            x1 = min(1920, 2 * round((max(cx + T["edge"] * w, T["at"][0] + T["edge"] * T["width"]) + 2) / 2))
            y1 = min(1080, 2 * round((max(cy + T["edge"] * w, T["at"][1] + T["edge"] * T["width"]) + 2) / 2))
            yy, xx = np.mgrid[0:y1, 0:x1]
            seq = home / k
            seq.mkdir(exist_ok=True)
            for f, sprite in enumerate([still] * wait + sprites):
                at = max(0, f - wait) / fps
                p = ease(min(1.0, at / T["glide"]))
                wf = w + (T["width"] - w) * p
                x, y = cx + (T["at"][0] - cx) * p, cy + (T["at"][1] - cy) * p
                gone = ease(min(1.0, max(0.0, (f / fps - (n / fps - T["fade"])) / T["fade"])))
                r = np.hypot(xx - x, yy - y) / wf
                soft = np.clip((T["edge"] - r) / (T["edge"] - T["solid"]), 0.0, 1.0)
                plate = np.zeros((y1, x1, 4), dtype=np.uint8)
                plate[..., :3] = paper
                plate[..., 3] = np.round(255 * T["dark"] * soft * soft * (3 - 2 * soft))
                im = Image.fromarray(plate, "RGBA")
                size = max(2, round(cell * wf / w0))
                layer = Image.new("RGBA", (x1, y1), (0, 0, 0, 0))
                layer.paste(sprite.resize((size, size), Image.LANCZOS), (round(x - size / 2), round(y - size / 2)))
                im.alpha_composite(layer)
                if gone > 0:
                    a = np.asarray(im).copy()
                    a[..., 3] = np.round(a[..., 3] * (1 - gone))
                    im = Image.fromarray(a, "RGBA")
                im.save(seq / f"f_{f:04d}.png")
            made["seqs"][k] = {"frames": n, "fit": round(fit, 2)}
        save_json(rec, made)
    return {
        name: (home / k / "f_%04d.png", made["seqs"][k]["frames"], made["seqs"][k]["fit"]) for name, k in key.items()
    }


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("slug")
    ap.add_argument("--title", default=None)
    ap.add_argument("--number", default=None, help="episode number")
    ap.add_argument("--hosts", default=None)
    ap.add_argument(
        "--chapter", nargs=2, metavar=("N", "TITLE"), action="append", help="render one chapter card (repeatable)"
    )
    ap.add_argument("--only", choices=sorted(CARDS), help="one animated card")
    ap.add_argument(
        "--title-dur", type=float, default=7.0, help="seconds the opening card runs; the sting lands at 6.4"
    )
    ap.add_argument("--end-dur", type=float, default=19.0, help="seconds the closing card runs; the outro is 17.6")
    ap.add_argument("--fps", type=int, default=24)
    ap.add_argument("--blur", type=int, default=2, help="sub-frames averaged per frame")
    ap.add_argument("--ss", type=int, default=2, choices=[1, 2, 3])
    ap.add_argument("--jobs", type=int, default=24, help="frames rendered at once (one Chrome each)")
    ap.add_argument("--preview", action="store_true", help="ss 1, blur 1, fast")
    ap.add_argument("--newsprint", action="store_true")
    a = ap.parse_args()
    need("ffmpeg", "google-chrome")

    d = ep_dir(a.slug)
    cfg = load_json(d / "episode.json") if (d / "episode.json").exists() else {}
    # The credits are the hosts who are on the tracks: one of them alone with a guest is credited alone.
    on = (
        {p["short"] for p in load_json(d / "manifest.json")["participants"]} if (d / "manifest.json").exists() else None
    )
    fields = {
        "title": a.title if a.title is not None else cfg.get("title", ""),
        "number": a.number if a.number is not None else cfg.get("number"),
        "hosts": a.hosts if a.hosts is not None else cfg.get("hosts") or credits(on),
    }
    if cfg.get("split"):  # one part of a split recording says which, under its title
        fields["part"] = part_mark(cfg["split"])
    fields = {k: v for k, v in fields.items() if v is not None}
    theme = "newsprint" if a.newsprint else "noir"
    out_dir = d / "cards"
    out_dir.mkdir(exist_ok=True)
    if a.preview:
        a.ss, a.blur = 1, 1
    guest = face(cfg, lambda msg: print(f"  warning: {msg}", file=sys.stderr))
    gone = same_face(d, guest)
    if guest:
        whose = (guest.get("owner") or {}).get("name") or "a guest"
        print(f"  the eye is {whose}'s: the {guest['kind']} {guest['name']}")
    if gone:
        print(f"  drawn with another eye, removed to be drawn again: {', '.join(gone)}")

    if a.chapter:
        for n, title in a.chapter:
            out = static(
                "chapter",
                theme,
                out_dir / f"chapter-{int(n):02d}.png",
                expr=guest["pose"] if guest else None,
                title=title,
                number=n,
            )
            print(f"{out.relative_to(ROOT)}")
        if not a.only:
            return 0

    for slug, (layout, chain, _note) in CARDS.items():
        if a.only and slug != a.only:
            continue
        dur = a.title_dur if slug == "title" else a.end_dur
        f = dict(fields) if slug == "title" else {}
        mp4, n, uniq = animate(layout, chain, theme, dur, a.fps, a.blur, a.ss, a.jobs, f, out_dir, slug, guest)
        print(
            f"{mp4.relative_to(ROOT)}  {n} frames  {n / a.fps:.2f}s  {uniq} distinct renders  chain {chain}"
            + (f", around the {guest['kind']} {guest['name']}" if guest else "")
        )
        if off_the_card(out_dir / f"{slug}.png", theme):
            print(
                f"  warning: the {slug} card's words run off the card ({(out_dir / f'{slug}.png').relative_to(ROOT)}): "
                "the title is too long for it; shorten the title, or give it a subtitle after a colon",
                file=sys.stderr,
            )
    return 0


if __name__ == "__main__":
    sys.exit(main())
