#!/usr/bin/env python3
"""Test renders of Seymour's seam for episode 11 (AGE-173): a prototype, not pipeline code.

    build/venv-voice/bin/python build/seymour-voice/seam_render.py spoken --voice 10-kokoro-george
    build/venv-voice/bin/python build/seymour-voice/seam_render.py caption
    build/venv-voice/bin/python build/seymour-voice/seam_render.py tones
    ... --face pose:wry        the eye a guest holds, as episode.json's "seymour" would carry it
    ... --only close|open      one half

Each treatment makes two films under renders/: the last ten seconds of part 1 and Seymour's close
as part 1 would end, and the title card, Seymour's opening and the first ten seconds of part 2.
Beside each, under renders/<treatment>/<line>/, is the seam on its own as AGE-169 would be handed
it: card.mp4 (the picture, silent), voice.wav (dry, at the dialogue level), captions.vtt and
seam.json (the words, who says them, that it is generated, the timings and what was measured).

What is new here is only the link between sound and the eye. The eye is tools/eye.py's mark and
poses, moved with tools/eyeanim.py's easing, blink and chains, on tools/show.py's page, and the
card is the end card's own place for him, so he does not move when the end card takes over.

  the phrase    each sentence of the line has a pose or a named chain (PLAN); he turns into it
                just ahead of the sentence, as a listener's eye does
  the loudness  the line's loudness, frame by frame, opens the pupil, lifts the lower lid and the
                hat a little, and brightens the glint and the glow the cards already give him
  the corner    when the opening ends he leaves the card for the top left corner over the talk,
                the way a guest's eye leaves the title card (tools/cards.py, TRAVEL)

It reads build/episodes/ep11 and writes nothing there."""

import argparse
import json
import math
import re
import subprocess
import sys
import time
import zlib
from concurrent.futures import ThreadPoolExecutor

import numpy as np
import soundfile as sf
from PIL import Image
from seamlib import HERE, RATE, RENDERS, ROOT, VOICES, WORK, lines, measure

sys.path.insert(0, str(ROOT / "tools"))
from banner import THEMES  # noqa: E402
from eye import font_b64, mark_css  # noqa: E402
from eye import axes as pose_axes  # noqa: E402
from eyeanim import CHAINS, TRANS, blink_shape, ease, lerp, merge, render_alpha, step_axes  # noqa: E402
from show import _mark, face, page  # noqa: E402

FPS, W, H = 24, 1920, 1080
T = THEMES["noir"]
U = 620 / 500  # the cards' type scale at 1080 (tools/show.py ASSETS)
MARK_W = round(280 * U)  # the end card's eye: its width, and where cards/end.png draws it
MARK_X, MARK_TOP = 960, 157
CELL = 2 * MARK_W
CAP_Y, CAP_H = 560, 330  # where the words sit
EP = ROOT / "build" / "episodes" / "ep11"
CUE = ROOT / "build" / "audio" / "delivery"
# In the render's own time (out/captions.srt, out/chapters.json): the last word of part 1 ends at
# 2406.345, the "App attestation" card runs 2406.45 to 2409.15, part 2's first word is at 2409.23.
PART1_END, PART2_START, EXCERPT = 2406.40, 2409.15, 10.0
XF_IN, XF_END, OUTRO_GAP = 0.6, 1.0, 0.5  # tools/assemble.py's own crossfades and gap
TRAVEL = dict(glide=0.6, hold=1.0, fade=0.5, width=130, at=(128, 124), solid=0.55, edge=0.95, dark=0.88)  # cards.py

# What he does with each sentence: a pose, "chain:<name>" played across the sentence, or GUEST,
# the pose (or chain) the episode's guest holds, which is where he names them; attentive when the
# guest holds none. "+wink" closes the eye once on the sentence's last word.
PLAN = {
    "A1-close": ["attentive", "chain:consider", "thinking", "alert", "amused+wink"],
    "A2-open": ["alert", "chain:consider", "GUEST", "chain:scrutinise", "chain:listen"],
}
PART = {"A1-close": "Part 1 of 2", "A2-open": "Part 2 of 2"}

# E minor pentatonic over the bed's bass (it walks E, D sharp, D, C sharp, G, F sharp: measured),
# and the bed's own eighth note (two bars are 3.636 s, so 132 to the minute).
SCALE = [329.63, 392.00, 440.00, 493.88, 587.33, 659.26]
EIGHTH = 3.636354 / 16


# ── the words ────────────────────────────────────────────────────────────────


def sentences(text):
    """[(first word, one past the last)] for each sentence of the line."""
    out, i = [], 0
    for s in re.split(r"(?<=[.?!])\s+", text.strip()):
        n = len(s.split())
        out.append((i, i + n))
        i += n
    return out


def cues_of(text, limit=78):
    """Caption cues as word ranges: a sentence, or a long one broken at its commas."""
    words = text.split()
    out = []
    for a, b in sentences(text):
        start = a
        for k in range(a, b):
            last = k == b - 1
            if last or (words[k].endswith(",") and len(" ".join(words[start:b])) > limit and k - start >= 3):
                if not last and len(" ".join(words[k + 1 : b])) < 12:
                    continue
                out.append((start, k + 1))
                start = k + 1
    return out


def syllables(word):
    w = re.sub(r"[^a-z]", "", word.lower())
    n = len(re.findall(r"[aeiouy]+", w))
    if w.endswith("e") and not w.endswith(("le", "ee")) and n > 1:
        n -= 1
    return max(1, n)


def read_times(text):
    """Word times for a line nobody speaks: a reader's pace, a beat at each sentence end."""
    out, t = [], 0.0
    for w in text.split():
        d = 0.10 + 0.04 * len(re.sub(r"\W", "", w))
        out.append(dict(w=w, t0=round(t, 3), t1=round(t + d, 3)))
        t += d + (0.45 if w[-1] in ".?!" else 0.12 if w[-1] in ",:" else 0.0)
    return out


def tone_times(text):
    """Word times and notes for the line in tones, on the bed's grid: a word's first syllable
    takes an eighth note, each further one a sixteenth, a comma rests an eighth and a full stop
    three. The tune walks the scale from the words themselves (so it is the same every time),
    rises at a comma and comes home at a full stop; his own name is always the same rising fifth."""
    out, notes, t, deg = [], [], 0.0, 2
    for w in text.split():
        t0 = t
        bare = re.sub(r"\W", "", w.lower())
        n = syllables(w)
        for s in range(n):
            if bare == "seymour":
                deg = (0, 3)[min(s, 1)]
            elif w[-1] in ".?!" and s == n - 1:
                deg = 0
            elif w[-1] in ",:" and s == n - 1:
                deg = min(len(SCALE) - 1, deg + 1)
            else:
                step = (zlib.crc32(f"{bare}{s}".encode()) % 5) - 2
                deg = max(0, min(len(SCALE) - 1, deg + (step if step else 1)))
            d = EIGHTH if s == 0 else EIGHTH / 2
            notes.append((t, SCALE[deg], d))
            t += d
        out.append(dict(w=w, t0=round(t0, 3), t1=round(t, 3)))
        t += EIGHTH * 3 if w[-1] in ".?!" else EIGHTH if w[-1] in ",:" else 0.0
        t = round(t / (EIGHTH / 2)) * (EIGHTH / 2)
    return out, notes


def tones_audio(notes, total):
    """The notes as sound: a soft struck tone, a sine with a little second and third harmonic."""
    x = np.zeros(int(total * RATE) + RATE)
    for t0, hz, d in notes:
        n = int(min(0.34, d * 1.7) * RATE)
        tt = np.arange(n) / RATE
        env = np.minimum(1.0, tt / 0.006) * np.exp(-tt / 0.075)
        y = np.sin(2 * math.pi * hz * tt) + 0.28 * np.sin(4 * math.pi * hz * tt) + 0.10 * np.sin(6 * math.pi * hz * tt)
        a = int(t0 * RATE)
        x[a : a + n] += 0.25 * env * y
    return x[: int(total * RATE)]


# ── the eye ──────────────────────────────────────────────────────────────────


def envelope(x, sr, n, rate):
    """Loudness per frame, 0 to 1: the line's own top 30 dB, quick to rise and slower to fall, as a
    lid or a pupil is."""
    hop = sr / rate
    rms = np.array([np.sqrt(np.mean(x[int(i * hop) : int((i + 2) * hop)] ** 2) + 1e-12) for i in range(n)])
    db = 20 * np.log10(rms + 1e-9)
    top = np.percentile(db, 97)
    e = np.clip((db - (top - 30)) / 26, 0, 1)
    up, down = 1 - math.exp(-1 / (0.03 * rate)), 1 - math.exp(-1 / (0.14 * rate))
    out, v = [], 0.0
    for a in e:
        v += (a - v) * (up if a > v else down)
        out.append(v)
    return np.array(out)


def keys_for(tag, words, guest, lead):
    """[(when he should be there, axes, seconds to turn)] from the plan and the words' times."""
    plan, text = PLAN[tag], " ".join(w["w"] for w in words)
    keys, winks = [], []
    for (a, b), what in zip(sentences(text), plan, strict=True):
        t0, t1 = words[a]["t0"] + lead, words[b - 1]["t1"] + lead
        if what.endswith("+wink"):
            what = what[:-5]
            winks.append(words[b - 1]["t0"] + lead + 0.05)
        if what == "GUEST":
            what = (f"chain:{guest['chain']}" if guest["chain"] else guest["pose"]) if guest else "attentive"
        if isinstance(what, str) and what.startswith("chain:"):
            c = CHAINS[what[6:]]
            seq = c["seq"]
            for i, step in enumerate(seq):
                keys.append((t0 + (t1 - t0) * i / len(seq), step_axes(step), c.get("trans", TRANS)))
        else:
            keys.append((t0, step_axes(what), TRANS))
    return keys, winks


def track(n, rate, keys, first, last, end_at, winks=(), blinks=()):
    """The eye's axes for every sub-frame: he holds a pose and turns into the next just ahead of
    its moment (most of the turn is done when the sentence starts), blinking where asked."""
    keys = [(-9.0, first, TRANS), *keys, (end_at, last, TRANS)]
    out = []
    for f in range(n):
        t = f / rate
        i = max(k for k in range(len(keys)) if keys[k][0] - 0.8 * keys[k][2] <= t or k == 0)
        at, b, trans = keys[i]
        a = keys[i - 1][1] if i else b
        p = min(1.0, max(0.0, (t - (at - 0.8 * trans)) / trans))
        fr = lerp(a, b, ease(p))
        for bt, dur in [*[(w, 0.30) for w in winks], *[(x, 0.22) for x in blinks]]:
            if bt <= t < bt + dur:
                s = blink_shape((t - bt) / dur)
                fr["lt"] = fr["lt"] * (1 - s) + 1.0 * s
        out.append(fr)
    return out


def voiced(frames, env, slow):
    """The loudness laid on the pose: the pupil opens with it (tools/eye.py: over 1 reads as
    warmth, eagerness), the lower lid and the hat lift a little, the glint and the glow brighten."""
    out = []
    for fr, e, s in zip(frames, env, slow, strict=True):
        e = round(e * 24) / 24  # what a pixel can show; it also lets repeated frames be drawn once
        fr = dict(fr)
        fr["ps"] *= 1 + 0.26 * e
        fr["gl"] += 0.35 * e
        fr["lb"] += 0.07 * e
        fr["hat"] += 1.4 * round(s * 12) / 12
        fr["_glow"] = round(0.30 + 0.50 * e, 3)
        out.append(fr)
    return out


def reading(frames, words, cues, lead, rate):
    """For the line nobody speaks: he reads it, his iris crossing each caption as its words come
    and dropping towards the text."""
    out = []
    for f, fr in enumerate(frames):
        t = f / rate - lead
        fr = dict(fr)
        for a, b in cues:
            t0, t1 = words[a]["t0"], words[b - 1]["t1"]
            if t0 - 0.2 <= t <= t1 + 0.3:
                p = min(1.0, max(0.0, (t - t0) / max(0.2, t1 - t0)))
                fr["ix"] += round((-11 + 22 * ease(p) if p < 1 else 11) * 2) / 2  # half a unit is under a pixel here
                fr["iy"] += 5
        fr["_glow"] = 0.34
        out.append(fr)
    return out


def shot(html, out, w, h, ss):
    """eyeanim's Chrome call, asked again when it comes back with no picture: on a busy machine a
    launch now and then writes nothing and raises nothing (seen once in several thousand launches)."""
    for again in range(4):
        render_alpha(html, out, w, h, ss)
        if out.exists() and out.stat().st_size:
            return
        time.sleep(1.0 + again)
    raise RuntimeError(f"Chrome drew nothing for {out.name} in four tries")


def sprite_key(fr):
    return tuple(round(float(fr[k]), 3) for k in sorted(fr))


def sprites(frames, blur, ss, jobs, tmp):
    """The eye alone on transparency, one per frame: one Chrome launch per distinct sub-frame
    (eyeanim's rule), averaged down through premultiplied alpha (eyeanim.merge)."""
    mh = MARK_W * 210 / 240
    uniq = {}
    for fr in frames:
        uniq.setdefault(sprite_key(fr), fr)
    tmp.mkdir(parents=True, exist_ok=True)

    def one(item):
        k, fr = item
        glow = T["glow"].replace(".34)", f"{fr.get('_glow', 0.34)})")
        css = (
            "html,body { margin:0; background:transparent; }\n"
            f".mark {{ --mark-w:{MARK_W}px; width:{MARK_W}px; position:absolute; left:{(CELL - MARK_W) / 2}px;"
            f" top:{(CELL - mh) / 2:.2f}px; filter: drop-shadow(0 0 {round(34 * U)}px {glow}); }}\n" + mark_css(T)
        )
        out = tmp / f"u_{abs(hash(k)) % 10**10:010d}.png"
        shot(f'<!doctype html><meta charset="utf-8"><style>{css}</style>{_mark(fr)}', out, CELL, CELL, ss)
        im = Image.open(out).convert("RGBA")
        im = im.resize((CELL, CELL), Image.LANCZOS) if im.size != (CELL, CELL) else im
        im.load()
        out.unlink(missing_ok=True)
        return k, im

    with ThreadPoolExecutor(max_workers=jobs) as ex:
        cache = dict(ex.map(one, uniq.items()))
    out = []
    for i in range(0, len(frames) - blur + 1, blur):
        group = [cache[sprite_key(frames[i + j])] for j in range(blur)]
        out.append(group[0] if blur == 1 or all(g is group[0] for g in group) else merge(group))
    return out, len(uniq)


# ── the card ─────────────────────────────────────────────────────────────────


def chrome(html, out, w, h, ss=2, alpha=False):
    """A page as a picture, through eyeanim's own Chrome call, at `ss` times the size and brought down."""
    if alpha:
        shot(html, out, w, h, ss)
    else:
        shot(html.replace("</style>", "html{background:" + T["paper"] + "}</style>", 1), out, w, h, ss)
    im = Image.open(out).convert("RGBA" if alpha else "RGB")
    im = im.resize((w, h), Image.LANCZOS) if im.size != (w, h) else im
    im.load()
    out.unlink(missing_ok=True)
    return im


def card_background(label, part, tmp):
    """The seam's card without its eye or its words: the cards' page (paper, the spotlight), who is
    speaking and that the voice is generated, and which part this is."""
    css = f"""
.who {{ position:absolute; left:0; right:0; top:{CAP_Y - 58}px; text-align:center; font-size:{round(24 * U)}px; }}
.foot {{ position:absolute; left:0; right:0; top:{H - 92}px; text-align:center; font-size:{round(22 * U)}px; }}
"""
    body = f'<p class="strip who">{label}</p>\n<p class="strip foot"><b>{part}</b> &nbsp;·&nbsp; agentsee.work</p>'
    return chrome(page("seam", "noir", W, H, 620, None, css, body), tmp / "_bg.png", W, H)


def caption_layers(text, cues, mode, tmp, jobs):
    """Every state of the words as a transparent layer: {(cue, lit word or None): image}. In the
    cards' own face and weight. `lit` words: said already in ink, the one being said in the
    signal colour, those to come dimmer; with no voice the whole cue is in ink at once."""
    words = text.split()
    head = f"""<!doctype html><meta charset="utf-8"><style>
@font-face {{ font-family:'Newsreader'; src:url('data:font/woff2;base64,{font_b64()}') format('woff2'); font-weight:300 700; }}
html,body {{ margin:0; background:transparent; width:{W}px; height:{CAP_H}px; overflow:hidden; }}
.c {{ position:absolute; left:230px; right:230px; top:0; height:{CAP_H}px; display:flex; align-items:center;
      justify-content:center; text-align:center; }}
p {{ margin:0; font-family:'Newsreader',Georgia,serif; font-weight:300; font-size:{round(50 * U)}px; line-height:1.2;
     letter-spacing:-.014em; color:{T["ink_3"]}; text-wrap:balance; }}
.d {{ color:{T["ink"]}; }} .n {{ color:{T["signal"]}; }}
</style>"""
    states = []
    for c, (a, b) in enumerate(cues):
        states += [(c, None)] if mode == "whole" else [(c, k) for k in range(a, b)]

    def one(state):
        c, lit = state
        a, b = cues[c]
        spans = []
        for k in range(a, b):
            cls = "d" if mode == "whole" or k < lit else "n" if k == lit else ""
            w = words[k].replace("&", "&amp;").replace("<", "&lt;")
            spans.append(f'<span class="{cls}">{w}</span>' if cls else w)
        html = head + f'<div class="c"><p>{" ".join(spans)}</p></div>'
        return state, chrome(html, tmp / f"_cap_{c}_{lit}.png", W, CAP_H, 2, alpha=True)

    with ThreadPoolExecutor(max_workers=jobs) as ex:
        return dict(ex.map(one, states))


def seam_frames(bg, eye, caps, cues, words, mode, lead, n, eye_until=None):
    """The card's frames as arrays: the background, the eye where the end card has him, the words.
    `eye_until` leaves him out from that frame on (he has left for the corner)."""
    y0 = round(MARK_TOP - (CELL - MARK_W * 210 / 240) / 2)
    x0 = MARK_X - CELL // 2
    out = []
    for f in range(n):
        t = f / FPS - lead
        im = bg.copy().convert("RGBA")
        if eye_until is None or f < eye_until:
            im.alpha_composite(eye[min(f, len(eye) - 1)], (x0, y0))
        for c, (a, b) in enumerate(cues):
            start = words[a]["t0"] - 0.12
            end = words[cues[c + 1][0]]["t0"] - 0.12 if c + 1 < len(cues) else words[b - 1]["t1"] + 0.7
            if start <= t < end:
                if mode == "whole":
                    lit = None
                else:
                    lit = max([k for k in range(a, b) if words[k]["t0"] <= t] or [a])
                    if t > words[b - 1]["t1"] + 0.15:
                        lit = b  # the cue's last word has been said
                layer = caps.get((c, lit)) or caps[(c, b - 1)]
                if lit == b:
                    layer = caps[(c, "done")]
                im.alpha_composite(layer, (0, CAP_Y))
        out.append(np.asarray(im.convert("RGB")))
    return out


# ── films ────────────────────────────────────────────────────────────────────


def video_frames(path, ss, n):
    """`n` frames of a film from `ss` seconds in, as arrays, decoded exactly."""
    cmd = ["ffmpeg", "-nostdin", "-loglevel", "error", "-ss", f"{ss:.3f}", "-i", str(path), "-frames:v", str(n),
           "-vf", f"fps={FPS},scale={W}:{H}", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"]  # fmt: skip
    raw = subprocess.run(cmd, capture_output=True, check=True).stdout
    a = np.frombuffer(raw, dtype=np.uint8).reshape(-1, H, W, 3)
    return [a[min(i, len(a) - 1)] for i in range(n)]


def audio(path, ss=0.0, t=None):
    cmd = ["ffmpeg", "-nostdin", "-loglevel", "error", "-ss", f"{ss:.3f}", "-i", str(path)]
    cmd += (["-t", f"{t:.3f}"] if t else []) + ["-ac", "2", "-ar", str(RATE), "-f", "f32le", "-"]
    return (
        np.frombuffer(subprocess.run(cmd, capture_output=True, check=True).stdout, dtype=np.float32)
        .reshape(-1, 2)
        .copy()
    )


def fade(x, secs, start):
    n = min(len(x), int(secs * RATE))
    ramp = np.linspace(0, 1, n)[:, None] ** 2
    if start:
        x[:n] *= ramp
    else:
        x[-n:] *= ramp[::-1]
    return x


def put(mix, x, at, gain_db=0.0):
    a = int(at * RATE)
    x = x[: max(0, len(mix) - a)]
    mix[a : a + len(x)] += x * 10 ** (gain_db / 20)


def bed(secs, gain_db, fade_in=0.5, fade_out=1.2):
    loop = audio(CUE / "bed-loop.wav")
    x = np.tile(loop, (int(secs / (len(loop) / RATE)) + 2, 1))[: int(secs * RATE)].copy()
    return fade(fade(x, fade_in, True), fade_out, False) * 10 ** (gain_db / 20)


def blend(a, b, p):
    if p <= 0:
        return a
    if p >= 1:
        return b
    return (a.astype(np.float32) * (1 - p) + b.astype(np.float32) * p + 0.5).astype(np.uint8)


def write_film(frames, mix, out):
    """Frames and the mix as an mp4 at the episode's own settings; the audio is held under -1 dBTP."""
    peak = float(np.abs(mix).max())
    wav = WORK / f"_{out.stem}.wav"
    sf.write(wav, mix if peak < 0.89 else mix * (0.89 / peak), RATE, subtype="PCM_24")
    cmd = ["ffmpeg", "-nostdin", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}",
           "-r", str(FPS), "-i", "-", "-i", str(wav), "-c:v", "libx264", "-preset", "medium", "-crf", "17",
           "-pix_fmt", "yuv420p", "-af", f"aresample={RATE * 4},alimiter=limit=0.84:attack=2:release=40:level=false,aresample={RATE}",
           "-c:a", "aac", "-b:a", "192k", "-shortest", "-movflags", "+faststart", str(out)]  # fmt: skip
    p = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    for fr in frames:
        p.stdin.write(np.ascontiguousarray(fr).tobytes())
    p.stdin.close()
    if p.wait() != 0:
        raise RuntimeError(f"ffmpeg could not write {out}")
    wav.unlink(missing_ok=True)


def traveller(eye_frames, n):
    """He leaves the card for the corner (tools/cards.py travellers(), its numbers): `n` layers
    with alpha, a roundel of the card's paper behind him so his lines read over a wall."""
    tv = TRAVEL
    paper = tuple(int(T["paper"][i : i + 2], 16) for i in (1, 3, 5))
    cx0, cy0 = MARK_X, MARK_TOP + MARK_W * 210 / 240 / 2
    yy, xx = np.mgrid[0:H, 0:W]
    out = []
    for f in range(n):
        at = f / FPS
        p = ease(min(1.0, at / tv["glide"]))
        wf = MARK_W + (tv["width"] - MARK_W) * p
        x, y = cx0 + (tv["at"][0] - cx0) * p, cy0 + (tv["at"][1] - cy0) * p
        gone = ease(min(1.0, max(0.0, (at - (n / FPS - tv["fade"])) / tv["fade"])))
        r = np.hypot(xx - x, yy - y) / wf
        soft = np.clip((tv["edge"] - r) / (tv["edge"] - tv["solid"]), 0.0, 1.0)
        plate = np.zeros((H, W, 4), dtype=np.uint8)
        plate[..., :3] = paper
        plate[..., 3] = np.round(255 * tv["dark"] * soft * soft * (3 - 2 * soft))
        im = Image.fromarray(plate, "RGBA")
        size = max(2, round(CELL * wf / MARK_W))
        layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        layer.paste(
            eye_frames[min(f, len(eye_frames) - 1)].resize((size, size), Image.LANCZOS),
            (round(x - size / 2), round(y - size / 2)),
        )
        im.alpha_composite(layer)
        a = np.asarray(im).copy()
        if gone > 0:
            a[..., 3] = np.round(a[..., 3] * (1 - gone))
        out.append(a)
    return out


def over(frame, layer):
    a = layer[..., 3:4].astype(np.float32) / 255
    return (frame.astype(np.float32) * (1 - a) + layer[..., :3].astype(np.float32) * a + 0.5).astype(np.uint8)


def cue_times(words, cues, lead, until):
    """The cues on the seam's own clock: each from its first word until just before the next begins
    (the last, half a second past its last word, and never past the seam's end), in Seymour's name."""
    out = []
    for c, (a, b) in enumerate(cues):
        end = words[cues[c + 1][0]]["t0"] - 0.05 if c + 1 < len(cues) else words[b - 1]["t1"] + 0.5
        out.append({"t0": round(words[a]["t0"] + lead, 3), "t1": round(min(end + lead, until), 3), "speaker": "Seymour",
                    "text": " ".join(w["w"] for w in words[a:b])})  # fmt: skip
    return out


def vtt(words, cues, lead, until, path):
    def ts(x):
        return f"{int(x // 3600):02d}:{int(x % 3600 // 60):02d}:{x % 60:06.3f}"

    rows = ["WEBVTT", ""]
    for q in cue_times(words, cues, lead, until):
        rows += [f"{ts(q['t0'])} --> {ts(q['t1'])}", f"<v Seymour>{q['text']}", ""]
    path.write_text("\n".join(rows))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("treatment", choices=["spoken", "caption", "tones"])
    ap.add_argument("--voice", default="10-kokoro-george", help="a voice under voices/, for the spoken treatment")
    ap.add_argument(
        "--setting",
        help="a round-two voice instead, as the mixer's line: 'lewis · carrier E3 phase · wet 0.60 · lens off'",
    )
    ap.add_argument("--seam", default="A")
    ap.add_argument(
        "--face", help="the guest's Seymour as kind:name (pose:wry, chain:doubt); default is episode.json's"
    )
    ap.add_argument("--only", choices=["close", "open"])
    ap.add_argument("--name", help="what to call the films (default: the treatment, and the voice)")
    ap.add_argument("--blur", type=int, default=2)
    ap.add_argument("--ss", type=int, default=2)
    ap.add_argument("--jobs", type=int, default=10)
    ap.add_argument(
        "--bed-gain", type=float, default=None, help="dB on the bed's -30 LUFS (default 0 under a voice, +8 alone)"
    )
    a = ap.parse_args()

    cfg = json.loads((EP / "episode.json").read_text())
    if a.face:
        kind, name = a.face.split(":")
        cfg = {**cfg, "seymour": {"kind": kind, "name": name}}
    guest = face(cfg, lambda m: print(f"  warning: {m}", file=sys.stderr))
    setting = None
    if a.setting:
        sys.path.insert(0, str(HERE / "round2"))
        import r2lib

        setting = r2lib.parse(a.setting)
        a.voice = r2lib.show(setting)
    name = (
        a.name
        or {
            "spoken": f"R2-spoken-{r2lib.slug(setting)}" if setting else f"T1-spoken-{a.voice}",
            "caption": "T2-caption-only",
            "tones": "T3-tones",
        }[a.treatment]
    )
    if a.face and not a.name:
        name += "-face-" + a.face.replace(":", "-")
    seam = lines()["seams"][a.seam]
    RENDERS.mkdir(exist_ok=True)
    tmp = WORK / f"_render_{name}"
    rate = FPS * a.blur
    bed_gain = a.bed_gain if a.bed_gain is not None else (0.0 if a.treatment == "spoken" else 8.0)
    label = {
        "spoken": "<b>Seymour</b> &nbsp;·&nbsp; the show's eye &nbsp;·&nbsp; generated voice",
        "caption": "<b>Seymour</b> &nbsp;·&nbsp; the show's eye",
        "tones": "<b>Seymour</b> &nbsp;·&nbsp; the show's eye &nbsp;·&nbsp; in his own words, more or less",
    }[a.treatment]

    for half in ("close", "open"):
        if a.only and a.only != half:
            continue
        tag = f"{a.seam}{1 if half == 'close' else 2}-{half}"
        # With nothing spoken there is no voice to own up to: the silent treatments show the seam without that sentence.
        text = seam[half] if a.treatment == "spoken" else seam.get(f"{half}_silent", seam[half])
        cues = cues_of(text)
        notes = None
        if a.treatment == "spoken" and setting:
            # the layers of a round-two voice are in time with its untreated base, so the base's word times serve
            words = r2lib.words(setting["base"], tag)
            stem, _ = r2lib.mixed(setting, tag)
            sr = RATE
        elif a.treatment == "spoken":
            wav = VOICES / f"{a.voice}__{tag}.wav"
            words = json.loads((VOICES / "words" / f"{wav.stem}.json").read_text())
            stem, sr = sf.read(wav, dtype="float32")
        elif a.treatment == "tones":
            words, notes = tone_times(text)
            stem, sr = tones_audio(notes, words[-1]["t1"] + 0.5).astype(np.float32), RATE
            raw = WORK / f"_tones_{tag}.wav"
            sf.write(raw, stem, RATE, subtype="PCM_24")
            m = measure(raw)
            stem *= 10 ** ((-19.0 - m["lufs"]) / 20)  # a pure tone carries further than a voice at the same reading
        else:
            words = read_times(text)
            stem, sr = None, RATE
        assert len(words) == len(text.split()), "the word times do not match the line"
        line_len = (len(stem) / sr) if stem is not None else words[-1]["t1"] + 0.4

        # The seam's own clock: the card is in by `lead`, the line runs, and he has `tail` after it.
        lead = 0.9 if half == "close" else 0.8
        tail = 0.9 if half == "close" else 0.35
        seam_len = lead + line_len + tail
        n_seam = math.ceil((seam_len + (XF_END if half == "close" else XF_IN)) * FPS)  # frames, through the fade out
        n_sub = n_seam * a.blur

        # the eye
        keys, winks = keys_for(tag, words, guest, lead)
        first = pose_axes("attentive" if half == "close" else "alert")
        blinks = [k[0] + 1.9 for k in keys if k[0] + 1.9 < seam_len - 1.0][::2]
        frames = track(n_sub, rate, keys, first, pose_axes("attentive"), lead + line_len + 0.15, winks, blinks)
        if stem is not None:
            mono = stem if stem.ndim == 1 else stem.mean(axis=1)
            both = np.repeat(mono[:, None], 2, axis=1) * 10 ** (-3.01 / 20)
            pad = np.concatenate(
                [np.zeros(int(lead * sr), dtype=np.float32), mono, np.zeros(int((n_seam / FPS) * sr), dtype=np.float32)]
            )
            env = envelope(pad, sr, n_sub, rate)
            k = max(1, int(0.4 * rate))
            slow = np.convolve(env, np.ones(k) / k, mode="same")
            frames = voiced(frames, env, slow)
        else:
            env = None
            frames = reading(frames, words, cues, lead, rate)
        eye, distinct = sprites(frames, a.blur, a.ss, a.jobs, tmp)

        # the words and the card
        mode = "whole" if a.treatment == "caption" else "lit"
        caps = caption_layers(text, cues, mode, tmp, a.jobs)
        if mode == "lit":
            for c, (ca, cb) in enumerate(cues):  # the cue with every word said
                done = caption_layers(" ".join(text.split()[ca:cb]), [(0, cb - ca)], "whole", tmp, 1)[(0, None)]
                caps[(c, "done")] = done
        bg = card_background(label, PART[tag], tmp)
        n_hand = round((lead + line_len + tail) * FPS)  # the frame the seam hands over at
        card = seam_frames(bg, eye, caps, cues, words, mode, lead, n_seam, eye_until=n_hand if half == "open" else None)

        # the seam on its own, as AGE-169 would be handed it
        piece = RENDERS / name / tag
        piece.mkdir(parents=True, exist_ok=True)
        if stem is not None:
            # In both channels, 3 dB down: a mono file that reads -16 LUFS reads -13 once it is in the middle
            # of a stereo mix (measured on the first trial), and the episode's dialogue is -16 as stereo.
            assert sr == RATE
            mono = stem if stem.ndim == 1 else stem.mean(axis=1)
            both = np.repeat(mono[:, None], 2, axis=1) * 10 ** (-3.01 / 20)
            sf.write(piece / "voice.wav", both, RATE, subtype="PCM_16")
            # What `episode.py seam --audio ... --cues ...` (AGE-169) takes: ONE sound file as long as the picture,
            # the lead before the first word and the tail after the last included, and the words timed in
            # seconds from the start of that file.
            whole = np.zeros((round(n_hand / FPS * RATE), 2), dtype=np.float32)
            at = int(lead * RATE)
            whole[at : at + len(both)] = both[: len(whole) - at]
            sf.write(piece / "sound.wav", whole, RATE, subtype="PCM_16")
            (piece / "cues.json").write_text(
                json.dumps(
                    [{"w": w["w"], "t0": round(w["t0"] + lead, 3), "t1": round(w["t1"] + lead, 3)} for w in words],
                    indent=0,
                )
                + "\n"
            )
        silent = np.zeros((int(n_hand / FPS * RATE), 2), dtype=np.float32)
        write_film(card[:n_hand], silent, piece / "card.mp4")
        vtt(words, cues, lead, n_hand / FPS, piece / "captions.vtt")

        if half == "close":
            # part 1's last ten seconds, the card over the last frame, the line on the bed, then the outro and the end card
            n_a = round(EXCERPT * FPS)
            talk = video_frames(EP / "out" / "episode.mp4", PART1_END - EXCERPT, n_a)
            t_seam = EXCERPT
            t_voice = t_seam + lead
            t_out = t_voice + line_len + OUTRO_GAP
            total = t_out + 7.0
            n_total = round(total * FPS)
            end = video_frames(EP / "cards" / "end.mp4", 0.0, n_total - round(t_out * FPS))
            film = []
            for f in range(n_total):
                t = f / FPS
                fr = talk[min(f, n_a - 1)]
                g = f - round(t_seam * FPS)
                if g >= 0:
                    fr = blend(fr, card[min(g, len(card) - 1)], (t - t_seam) / XF_IN)
                h = f - round(t_out * FPS)
                if h >= 0:
                    fr = blend(fr, end[h], (t - t_out) / XF_END)
                film.append(fr)
            mix = np.zeros((int(total * RATE), 2), dtype=np.float32)
            put(mix, fade(audio(EP / "out" / "episode.mp4", PART1_END - EXCERPT, EXCERPT), 0.04, False), 0.0)
            put(mix, bed(t_out + 0.6 - t_seam - 0.3, bed_gain), t_seam + 0.3)
            if stem is not None:
                put(mix, both, t_voice)
            put(mix, fade(audio(CUE / "02-outro.wav", 0.0, 7.0), 1.2, False), t_out)
            marks = {"talk_ends": EXCERPT, "card_in": t_seam, "line": [t_voice, t_voice + line_len], "outro": t_out}
        else:
            # the title card and the sting's landing, the card, the line on the bed, then part 2's first ten seconds
            t_seam, t_voice = 3.6, 3.6 + lead
            t_hand = t_voice + line_len + tail
            total = t_hand + EXCERPT
            n_total = round(total * FPS)
            title = video_frames(EP / "cards" / "title.mp4", 2.8, round((t_seam + XF_IN) * FPS))
            talk = video_frames(EP / "out" / "episode.mp4", PART2_START, round(EXCERPT * FPS))
            tv = TRAVEL
            n_tr = round((tv["glide"] + tv["hold"] + tv["fade"]) * FPS)
            home = pose_axes("attentive")
            last_pose = {k: v for k, v in frames[min(len(frames) - 1, n_hand * a.blur)].items()}
            away = [
                lerp({**last_pose, "_glow": 0}, {**home, "_glow": 0}, ease(min(1.0, i / (tv["glide"] * rate))))
                for i in range(n_tr * a.blur)
            ]
            for fr in away:
                fr["_glow"] = 0.34
            if guest:  # the guest's eye turns back into their pose in the corner, as it does off a chapter card
                gp = step_axes(guest["pose"])
                for i, fr in enumerate(away):
                    p = ease(min(1.0, max(0.0, (i / rate - tv["glide"]) / 0.4)))
                    fr.update({**lerp(home, gp, p), "_glow": 0.34})
            away_eye, _ = sprites(away, a.blur, a.ss, a.jobs, tmp)
            layers = traveller(away_eye, n_tr)
            film = []
            for f in range(n_total):
                t = f / FPS
                fr = title[min(f, len(title) - 1)]
                g = f - round(t_seam * FPS)
                if g >= 0:
                    fr = blend(fr, card[min(g, len(card) - 1)], (t - t_seam) / XF_IN)
                h = f - round(t_hand * FPS)
                if h >= 0:
                    fr = blend(fr, talk[min(h, len(talk) - 1)], (t - t_hand) / XF_IN)
                    if h < n_tr:
                        fr = over(fr, layers[h])
                film.append(fr)
            mix = np.zeros((int(total * RATE), 2), dtype=np.float32)
            put(mix, audio(CUE / "01-sting.wav", 2.4), 0.0)  # the sting lands on its tonic at 6.4 s: here at 4.0
            put(mix, bed(t_hand + 6.0 - 4.0, bed_gain, fade_out=5.0), 4.0)
            if stem is not None:
                put(mix, both, t_voice)
            put(mix, fade(audio(EP / "out" / "episode.mp4", PART2_START, EXCERPT), 0.6, False), t_hand)
            marks = {"title_card": 0.0, "card_in": t_seam, "line": [t_voice, t_voice + line_len], "talk_starts": t_hand}

        out = RENDERS / f"{name}__{half}.mp4"
        write_film(film, mix, out)
        got = measure(out)
        a0, a1 = marks["line"]
        seg = WORK / f"_seg_{name}_{half}.wav"
        subprocess.run(
            [
                "ffmpeg",
                "-nostdin",
                "-y",
                "-loglevel",
                "error",
                "-ss",
                f"{a0:.2f}",
                "-t",
                f"{a1 - a0:.2f}",
                "-i",
                str(out),
                str(seg),
            ],
            check=True,
        )
        line_m = measure(seg)
        seg.unlink(missing_ok=True)
        record = {
            "treatment": a.treatment,
            "line": tag,
            "part": PART[tag],
            "speaker": "Seymour",
            "generated": a.treatment == "spoken",
            "voice": a.voice if a.treatment == "spoken" else None,
            "words": text,
            "guest_face": (f"{guest['kind']}:{guest['name']}" if guest else None),
            "plan": PLAN[tag],
            "seam_seconds": round(n_hand / FPS, 3),
            "lead_seconds": lead,
            "line_seconds": round(line_len, 3),
            "frames": n_hand,
            "fps": FPS,
            "size": [W, H],
            "bed_gain_db": bed_gain,
            "voice_file": "voice.wav" if stem is not None else None,
            "sound_file": "sound.wav" if stem is not None else None,
            "cues_file": "cues.json" if stem is not None else None,
            "voice_setting": r2lib.show(setting) if setting else None,
            "voice_measured": measure(piece / "voice.wav") if stem is not None else None,
            "cues": cue_times(words, cues, lead, n_hand / FPS),
            "words_timed": [
                {"w": w["w"], "t0": round(w["t0"] + lead, 3), "t1": round(w["t1"] + lead, 3)} for w in words
            ],
            "film": {
                "file": out.name,
                "seconds": round(len(film) / FPS, 2),
                "marks": marks,
                "measured": got,
                "line_window_measured": line_m,
            },
            "eye_frames_drawn": distinct,
        }
        if env is not None:
            ps = np.array([fr["ps"] for fr in frames])
            record["eye_follows_sound"] = {"pupil_min": round(float(ps.min()), 3), "pupil_max": round(float(ps.max()), 3),
                                          "correlation_loudness_pupil": round(float(np.corrcoef(env, ps)[0, 1]), 3)}  # fmt: skip
        (piece / "seam.json").write_text(json.dumps(record, indent=1) + "\n")
        print(f"{out.relative_to(HERE)}  {len(film) / FPS:.1f}s  {got['lufs']:.1f} LUFS  {got['tp']:.1f} dBTP  "
              f"line {line_m['lufs']:.1f} LUFS  {distinct} eye frames drawn  marks {marks}")  # fmt: skip
    return 0


if __name__ == "__main__":
    sys.exit(main())
