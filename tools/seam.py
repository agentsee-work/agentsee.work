#!/usr/bin/env python3
"""
A seam: what is heard and seen where one part of a split recording ends and the next begins.

    ./tools/episode.py seam ep11-1 --at end --audio close.wav --video close.mp4 \\
        --words "That is where part one ends. ..." --cues close.words.json \\
        --generated --voice "<the model, the voice>"
    ./tools/episode.py seam ep11-2 --at start --audio open.wav --words "This is part two. ..."
    ./tools/episode.py seam ep11-2                    # what is laid, and what the proof says of it
    ./tools/episode.py seam ep11-2 --remove start

A long recording goes out as several episodes (split.py, AGE-164), and something has to close one part and
open the next. A seam is that: a short piece of sound and picture made outside the recording. The first
kind is Seymour's, the show's eye speaking a line in a generated voice over a rendered animation (AGE-173);
a close and an opening recorded by the hosts would come in by the same door. This tool does not make a
seam. It lays a made one into a part and keeps it there (AGE-169).

Where. At the end of a part that is not the last: after its last words, before the outro and the end card.
At the start of a part that is not the first: after the title card, where the first words would have come
in, with the bed under it. Nowhere else: those are the only places the slice proof allows anything that is
not the recording (split.additions), so a seam at the start of part 1, at the end of the last part, or on an
episode that is not a part is refused here and not left for the proof to find.

What is kept. The made files are brought to what the render needs and kept in the part's own folder:

  seams/<name>.wav    the sound at 48 kHz, one channel or two as it was made
  seams/<name>.mp4    the picture at 1920x1080 and the episode's frame rate, no sound, exactly as long as
                      the sound. None when no picture was given: assemble.py then shows the words on cards in
                      the show's style, one per caption, the eye above them (seams/<name>.card.mp4).
  seams.json          one record per seam: where, the files and their hashes, how long, what is said and by
                      whom, the timing of the words when it was given, whether the voice is generated and by
                      what, and the chapter it is marked as, if any.

and the seam goes into the part's edl.json as an item of type "seam", first or last, which is where every
other stage finds it: the edit's times run through it (eplib.edl_finalise), so the captions, the chapters,
the clips' places in the episode and the picture all move with it and none of them is told. seams.json is
the record the item is written from. `cut` writes a part's edit afresh and lays its seams into it again
(into_edl), so cutting a part again does not lose them; removing one takes `--remove`.

What assemble.py does with one is said there: the sound brought to the dialogue's level and measured in the
finished mix, the picture cut in between the title card and the talk or between the talk and the end card,
the words in the captions and the transcript under the speaker's name.

The words. `--words` is what is said, as it should be read: it is what the guest is shown and approves, and
what the captions carry. `--cues` times it: a JSON list of {"w", "t0", "t1"} in seconds from the start of
the seam's sound (words, or phrases that are spread over their own stretch), or an .srt or .vtt. Without
cues the words are spread over the stretch of the file that has sound in it, a word's share by its length.
Cues that do not say what `--words` says are refused.

A generated voice is said to be one (`--generated --voice "<what made it>"`): the proof lists it so, the
guest's page says so, and the notes tell listeners in a sentence (note()).
"""

import argparse
import datetime as dt
import hashlib
import json
import math
import pathlib
import re
import shutil
import sys

from eplib import (
    EPISODES,
    RATE,
    ROOT,
    caption_cues,
    die,
    edl_finalise,
    ffprobe,
    hms,
    load_json,
    measure,
    need,
    run,
    save_json,
    tok,
)

FILE = "seams.json"
FOLDER = "seams"
SIZE = (1920, 1080)
SHORTEST = 1.0  # seconds: under this there is nothing to measure a level on
TOLERANCE = 0.5  # seconds a seam's picture may run longer or shorter than its sound
CHAPTER = "Previously"  # what a seam at the start of a part is called in the chapters, unless told otherwise
# What of a seam's record goes into the edit, beside where it is and how long: what the proof, the guest's
# page and the release list it with (split.additions), its chapter, and the hashes of its files, so the
# edit a review round hashes changes when the seam's sound or picture does.
IN_THE_EDIT = ("words", "speaker", "generated", "voice", "chapter", "sha256")


def sha256_of(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def mmss(t):
    return hms(t, frac=False).removeprefix("00:")


# ── the record and the edit ───────────────────────────────────────────────────


def load(d):
    """The seams laid into the episode at `d`, start before end: seams.json, or none."""
    p = pathlib.Path(d) / FILE
    return load_json(p) if p.exists() else []


def refusal(slug, cfg, at):
    """Why a seam cannot go at this end of this episode, as a sentence; None when it can. The proof's own
    rule (split.additions), asked before anything is copied."""
    part = (cfg or {}).get("split")
    if not part:
        return (
            f"{slug} is not a part of a split recording: a seam goes only where two parts join. "
            "`episode.py split` makes the parts"
        )
    k, n = int(part["part"]), int(part["parts"])
    if at == "start" and k == 1:
        return (
            f"{slug} is part 1 of {n}: its start is the start of the recording, not a seam. "
            f"An opening goes into {part['of']}-2"
        )
    if at == "end" and k == n:
        return (
            f"{slug} is the last part of {n}: its end is the end of the recording, not a seam. "
            f"A close goes into {part['of']}-{n - 1} or earlier"
        )
    return None


def item(rec):
    """A seam's item in the edit, from its record. `out` is written by eplib.edl_finalise."""
    it = {"type": "seam", "at": rec["at"], "name": rec["name"], "dur": rec["dur"]}
    for key in IN_THE_EDIT:
        if rec.get(key) is not None:
            it[key] = rec[key]
    return it


def lead(items):
    """The seconds of seam before an edit's first words."""
    secs = 0.0
    for it in items:
        if it.get("type") == "src":
            break
        if it.get("type") == "seam":
            secs += float(it.get("dur") or 0.0)
    return secs


def into_edl(edl, records):
    """An edit with these seams laid into it, and no others: a seam at the start goes first, one at the end
    last, every item's `out` is worked out again and the chapters after the first move with the words they
    mark. The recording's own items are not touched, so a part stays the slice it was. Run over an edit
    that already has its seams it changes nothing, which is how `cut` puts them back. The edit's `duration`
    counts the seams: it is the length of everything between the title card and the outro."""
    items = edl.get("items") or []
    if not records and not any(it.get("type") == "seam" for it in items):
        return edl
    chapters = edl.get("chapters") or []
    # a chapter that has a card starts where its card does, to the figure; the rest move by what was added
    tied = {}
    for i, c in enumerate(chapters):
        card = next(
            (it for it in items if it.get("type") == "card" and abs(it.get("out", -1.0) - c["out"]) < 0.002), None
        )
        if i and card is not None:
            tied[i] = card
    was = lead(items)
    body = [it for it in items if it.get("type") != "seam"]
    first = [item(r) for r in records if r["at"] == "start"]
    last = [item(r) for r in records if r["at"] == "end"]
    edl["items"] = first + body + last
    edl["duration"] = edl_finalise(edl["items"])
    shift = lead(edl["items"]) - was
    for i, c in enumerate(chapters):
        if i in tied:
            c["out"] = tied[i]["out"]
        elif i and shift:
            c["out"] = round(c["out"] + shift, 3)
    return edl


def chapter_marks(edl, title, din, outro):
    """An episode's chapters in its own time, [{"title", "t"}]: the first at nought, each of the edit's
    where its card or its first words are, the outro last. A seam that is marked (its "chapter") is one
    too. At the start of a part it takes nought, and the part's first chapter then begins at its first
    words, so a listener who has just heard the part before can step over the recap. At the end it begins
    where the seam does."""
    listed = edl.get("chapters") or []
    first = listed[0]["title"] if listed else title
    seams = [it for it in edl["items"] if it.get("type") == "seam" and it.get("chapter")]
    opening = next((it for it in seams if it.get("at") == "start"), None)
    if opening:
        marks = [
            {"title": opening["chapter"], "t": 0.0},
            {"title": first, "t": round(din + opening["out"] + opening["dur"], 3)},
        ]
    else:
        marks = [{"title": first, "t": 0.0}]
    marks += [{"title": c["title"], "t": round(din + c["out"], 3)} for c in listed[1:]]
    marks += [{"title": it["chapter"], "t": round(din + it["out"], 3)} for it in seams if it.get("at") == "end"]
    marks.append({"title": "Outro", "t": outro})
    return marks


# ── the words ─────────────────────────────────────────────────────────────────


def spread(text, a, b):
    """Words given times across the stretch a..b when nothing better is known: each a share by its
    letters, with the pause a stop or a comma leaves after a word kept out of the word."""
    ws = text.split()
    if not ws or b <= a:
        return []
    room = [max(1, len(re.sub(r"[^\w]", "", w))) + 1 for w in ws]
    rest = [3 if re.search(r"[.?!]$", w) else 1 if re.search(r"[,;:]$", w) else 0 for w in ws]
    rest[-1] = 0
    per = (b - a) / (sum(room) + sum(rest))
    out, t = [], a
    for w, n, r in zip(ws, room, rest):
        out.append({"w": w, "t0": round(t, 3), "t1": round(t + n * per, 3)})
        t += (n + r) * per
    return out


def timed(rec):
    """A seam's words with times in seconds from its start: the cues it was laid with (a cue of several
    words spread over its own stretch), or the words spread over the stretch of the file that has sound."""
    dur = float(rec["dur"])
    if rec.get("cues"):
        out = []
        for c in rec["cues"]:
            if len(str(c["w"]).split()) == 1:
                out.append({"w": str(c["w"]).strip(), "t0": c["t0"], "t1": c["t1"]})
            else:
                out += spread(str(c["w"]), c["t0"], c["t1"])
        return [{"w": w["w"], "t0": round(min(w["t0"], dur), 3), "t1": round(min(w["t1"], dur), 3)} for w in out]
    a, b = rec.get("sound") or (0.0, dur)
    return spread(rec.get("words") or "", a, min(b, dur))


def heard(edl, records, shift=0.0):
    """The words said at an edit's seams, as eplib.map_words gives the recording's: output times (`shift`
    is where the dialogue enters), "spk" the speaker's name as it should be printed, and "seam" naming the
    seam they belong to. A seam whose record is not there is read from its item in the edit, untimed."""
    by = {(r["at"], r["name"]): r for r in records}
    out = []
    for it in edl["items"]:
        if it.get("type") != "seam":
            continue
        rec = by.get((it.get("at"), it.get("name"))) or it
        who = rec.get("speaker") or it.get("speaker") or "Seymour"
        for w in timed({**rec, "dur": it["dur"]}):
            out.append(
                {
                    "w": w["w"],
                    "t0": round(shift + it["out"] + w["t0"], 3),
                    "t1": round(shift + it["out"] + w["t1"], 3),
                    "spk": who,
                    "seam": it.get("name"),
                }
            )
    return out


def with_words(mapped, edl, records, shift=0.0):
    """The recording's words in output time and the seams' among them, in the order they are heard."""
    said = heard(edl, records, shift)
    return sorted([*mapped, *said], key=lambda w: w["t0"]) if said else mapped


STAMP = re.compile(r"(?:(\d+):)?(\d{1,2}):(\d{2})[.,](\d{1,3})\s*-->\s*(?:(\d+):)?(\d{1,2}):(\d{2})[.,](\d{1,3})")


def read_cues(path):
    """A file of timed words or captions as [{"w", "t0", "t1"}], seconds from the start of the seam's
    sound. JSON: a list (or {"words": [...]}) of {"w" | "word" | "text", "t0" | "start", "t1" | "end"}.
    Otherwise SubRip or WebVTT, a cue's lines run together."""
    p = pathlib.Path(path)
    text = p.read_text(encoding="utf-8")
    out = []
    if p.suffix.lower() == ".json":
        doc = json.loads(text)
        if isinstance(doc, dict):
            doc = doc.get("words") or doc.get("cues") or doc.get("segments") or []
        for r in doc:
            w = next((r[k] for k in ("w", "word", "text") if r.get(k)), "")
            t0 = next((r[k] for k in ("t0", "start") if k in r), None)
            t1 = next((r[k] for k in ("t1", "end") if k in r), None)
            if t0 is None or t1 is None:
                die(f"{p.name}: a cue has no times ({json.dumps(r)[:80]}): each takes t0 and t1, in seconds")
            out.append({"w": str(w).strip(), "t0": float(t0), "t1": float(t1)})
    else:
        lines = text.splitlines()
        for i, line in enumerate(lines):
            m = STAMP.search(line)
            if not m:
                continue
            g = (
                [int(x or 0) for x in m.groups()[:3]] + [m.group(4)],
                [int(x or 0) for x in m.groups()[4:7]] + [m.group(8)],
            )
            t0, t1 = (h * 3600 + mi * 60 + s + int(ms.ljust(3, "0")) / 1000 for h, mi, s, ms in g)
            body = []
            for nxt in lines[i + 1 :]:
                if not nxt.strip():
                    break
                body.append(re.sub(r"<[^>]+>", "", nxt).strip())
            out.append({"w": " ".join(body).strip(), "t0": t0, "t1": t1})
    out = [c for c in out if c["w"]]
    if not out:
        die(f"{p.name}: no timed words in it")
    for a, b in zip([None, *out], out):
        if b["t1"] <= b["t0"] or b["t0"] < 0 or (a and b["t0"] < a["t0"]):
            die(f"{p.name}: the cue {b['w']!r} ({b['t0']} to {b['t1']}) ends before it starts, or comes out of order")
    return [{"w": c["w"], "t0": round(c["t0"], 3), "t1": round(c["t1"], 3)} for c in out]


def same_words(words, cues):
    """Where the cues stop saying what the words say, as a sentence; None when they say the same. Case and
    punctuation aside: the words are what is shown, the cues only time them."""
    want = [t for t in (tok(w) for w in words.split()) if t]
    got = [t for t in (tok(w) for c in cues for w in c["w"].split()) if t]
    if want == got:
        return None
    k = next((i for i, (a, b) in enumerate(zip(want, got)) if a != b), min(len(want), len(got)))
    return (
        f"the cues do not say what --words says: at word {k + 1} the words have "
        f"{' '.join(want[k : k + 4]) or 'nothing more'!r} and the cues {' '.join(got[k : k + 4]) or 'nothing more'!r}"
    )


# ── what is listed, and what listeners are told ───────────────────────────────


def note(seams):
    """The sentence an episode's notes carry when a voice at one of its seams is generated, from the seams
    as the release lists them; None when none is. Listeners are told (AGE-164)."""
    made = [s for s in seams if s.get("generated")]
    if not made:
        return None
    who = " and ".join(dict.fromkeys(s.get("speaker") or "The voice" for s in made))
    ends = {s.get("at") for s in made}
    where = "start and the end" if {"start", "end"} <= ends else "start" if "start" in ends else "end"
    return f"{who}'s voice at the {where} of this episode is computer-generated."


def told(notes, seams):
    """What an episode's notes say to listeners of a generated voice at its seams: `notes.seam_note` in
    episode.json when the hosts worded it, nothing when they set it to false (a voice nobody could take
    for a person's; the guest is still told, on the page they sign), and otherwise the sentence of note()."""
    worded = (notes or {}).get("seam_note")
    if worded is False:
        return None
    return (worded or note(seams)) if note(seams) else None


def describe(a):
    """One line for a seam as the proof lists it (an entry of its additions)."""
    said = a.get("words") or ""
    said = said if len(said) <= 90 else said[:87].rsplit(" ", 1)[0] + "..."
    voice = f", a generated voice ({a['voice']})" if a.get("generated") and a.get("voice") else ""
    voice = voice or (", a generated voice" if a.get("generated") else "")
    where = f", from {mmss(a['starts'])} of the render" if a.get("starts") is not None else ", not in a render yet"
    return (
        f"seam at the {a['at']}: {a.get('speaker') or a.get('name') or a.get('type')}, {a['seconds']:.1f} s{voice}{where}"
        + (f": “{said}”" if said else "")
        + ("" if a.get("allowed") else "; NOT at a seam, so this part is a fresh edit")
    )


# ── laying one in ─────────────────────────────────────────────────────────────


def sound_in(wav):
    """The first and last second of a file that have sound in them: above 35 dB under its loudest 10 ms."""
    import numpy as np
    import soundfile as sf

    x, r = sf.read(str(wav), dtype="float64", always_2d=True)
    hop = r // 100
    n = len(x) // hop
    if not n:
        return [0.0, round(len(x) / r, 3)]
    env = 20 * np.log10(np.sqrt((x[: n * hop].mean(axis=1).reshape(n, hop) ** 2).mean(axis=1)) + 1e-9)
    loud = np.flatnonzero(env > env.max() - 35.0)
    return [round(float(loud[0]) * hop / r, 3), round(float(loud[-1] + 1) * hop / r, 3)]


def checked(d, edl, strict=True):
    """The records of the seams an edit holds, by (at, name), each with its files where the record says
    and unchanged since they were laid. assemble.py asks before it renders. `strict` is for the part's own
    edl.json, which must also hold every seam seams.json has (a variant's edit may hold fewer)."""
    d = pathlib.Path(d)
    records = {(r["at"], r["name"]): r for r in load(d)}
    held = [(it.get("at"), it.get("name")) for it in edl["items"] if it.get("type") == "seam"]
    for key in held:
        rec = records.get(key)
        if rec is None:
            die(
                f"the edit has a seam at the {key[0]} ({key[1]}) that {FILE} does not: "
                f"`episode.py seam {d.name} --at {key[0]} ...` lays one, `--remove {key[0]}` takes it out"
            )
        for kind in ("audio", "video"):
            if not rec.get(kind):
                continue
            p = d / rec[kind]
            if not p.exists():
                die(f"{rec[kind]} is missing: lay the seam at the {key[0]} again with `episode.py seam`")
            if sha256_of(p) != (rec.get("sha256") or {}).get(kind):
                die(
                    f"{rec[kind]} is not the file that was laid (its hash has changed): lay the seam at the "
                    f"{key[0]} again with `episode.py seam`, so the edit and the proof know it"
                )
    if strict:
        for key in records:
            if key not in held:
                die(
                    f"{FILE} has a seam at the {key[0]} ({key[1]}) that edl.json does not: "
                    f"`episode.py seam {d.name} --at {key[0]} ...` lays it into the edit again"
                )
    return {key: records[key] for key in held}


def lay(
    d,
    at,
    audio=None,
    video=None,
    words=None,
    cues=None,
    speaker="Seymour",
    generated=False,
    voice=None,
    chapter=None,
    name=None,
    as_made=False,
    now=None,
    say=print,
):
    """Lay a made seam into the part at `d`: its files brought to what the render needs and kept under
    seams/, its record in seams.json, its item in edl.json. Everything that can refuse does so before
    anything is written. One seam to an end: laying another there replaces it. Returns the record."""
    d = pathlib.Path(d)
    cfg = load_json(d / "episode.json")
    why = refusal(d.name, cfg, at)
    if why:
        die(why)
    for f in ("edl.json", "manifest.json"):
        if not (d / f).exists():
            die(f"{d.name} has no {f}: a seam is laid into a part's edit")
    if generated and not voice:
        die('--generated wants --voice "<the model or service, and the voice>": the record says what made it')
    if voice and not generated:
        die("--voice names what generated a voice: give --generated with it")
    if not audio and not video:
        die("a seam is sound first: --audio <wav>, or a --video that has its sound in it")
    fps = load_json(d / "manifest.json")["fps"]
    src_a = pathlib.Path(audio or video).expanduser()
    src_v = pathlib.Path(video).expanduser() if video else None
    for p in (src_a, src_v):
        if p is not None and not p.is_file():
            die(f"{p} is not a file")
    pa = ffprobe(src_a)
    if not pa["audio"]:
        die(f"{src_a.name} has no sound in it: a seam is sound first (--audio <wav>)")
    if pa["audio"]["channels"] > 2:
        die(f"{src_a.name} has {pa['audio']['channels']} channels: a seam's sound is mono or stereo")
    if pa["duration"] < SHORTEST:
        die(f"{src_a.name} is {pa['duration']:.2f} s: under {SHORTEST:.0f} s there is nothing to measure a level on")
    if src_v is not None:
        pv = ffprobe(src_v)
        v = pv["video"]
        if not v:
            die(f"{src_v.name} has no picture in it")
        if v["width"] * SIZE[1] != v["height"] * SIZE[0] or v["width"] < SIZE[0]:
            die(
                f"{src_v.name} is {v['width']}x{v['height']}: a seam's picture is {SIZE[0]}x{SIZE[1]} "
                "(or larger in the same shape, and scaled down). Render it at that size"
            )
        ratio = v["fps"] / fps
        if not v["cfr"] or ratio < 0.99 or abs(ratio - round(ratio)) > 0.01:
            die(
                f"{src_v.name} runs at {v['fps']:.3f} frames a second"
                + ("" if v["cfr"] else ", and not evenly")
                + f"; the episode runs at {fps}, and it cannot be brought to that without a stutter. "
                f"Render it at {fps} (or a whole multiple)"
            )
        if abs(pv["duration"] - pa["duration"]) > TOLERANCE:
            die(
                f"the picture is {pv['duration']:.2f} s and the sound {pa['duration']:.2f} s: more than "
                f"{TOLERANCE} s apart, so one of them is not the other's. A seam is as long as its sound"
            )
    timing = read_cues(pathlib.Path(cues).expanduser()) if cues else None
    if words is None and timing is None:
        die(
            '--words "<what is said>" is what the guest is shown and what the captions carry: a seam has words '
            "(or --cues, which has them with their times)"
        )
    words = " ".join((words if words is not None else " ".join(c["w"] for c in timing)).split())
    if not words:
        die("--words is empty: say what is said at the seam")
    if timing:
        off = same_words(words, timing)
        if off:
            die(off)
        if timing[-1]["t1"] > pa["duration"] + TOLERANCE:
            die(
                f"the cues run to {timing[-1]['t1']:.2f} s and the sound is {pa['duration']:.2f} s: "
                "they are not this file's"
            )
    name = re.sub(r"[^A-Za-z0-9._-]+", "-", name or src_a.stem).strip("-.") or at
    records = load(d)
    other = next((r for r in records if r["at"] != at), None)
    if other and other["name"] == name:
        die(f"the seam at the {other['at']} is called {name} too: give this one another --name")
    if chapter is None and at == "start":
        chapter = CHAPTER
    need("ffmpeg", "ffprobe")
    # A sound track with nothing in it is no sound: a picture exported with an empty one, most likely.
    heard_in = measure(src_a)
    if heard_in is None or not math.isfinite(heard_in["lufs"]):
        die(
            f"{src_a.name} has a sound track with nothing in it that a loudness meter can read: a seam is "
            "sound first. Give its sound with --audio <wav>, as long as the picture"
        )

    folder = d / FOLDER
    folder.mkdir(exist_ok=True)
    old = next((r for r in records if r["at"] == at), None)
    if old:
        forget(d, old)
    wav = folder / f"{name}.wav"
    run(["ffmpeg", "-nostdin", "-y", "-i", src_a, "-vn", "-ar", RATE, "-c:a", "pcm_s24le", wav])
    dur = round(ffprobe(wav)["duration"], 3)
    mp4 = None
    if src_v is not None:
        mp4 = folder / f"{name}.mp4"
        frames = round(dur * fps)
        run(
            [
                "ffmpeg",
                "-nostdin",
                "-y",
                "-i",
                src_v,
                "-an",
                "-vf",
                f"fps={fps},scale={SIZE[0]}:{SIZE[1]}:flags=lanczos,setsar=1,format=yuv420p,"
                f"tpad=stop_mode=clone:stop_duration={TOLERANCE + 0.5}",
                "-frames:v",
                frames,
                "-c:v",
                "libx264",
                "-preset",
                "slow",
                "-crf",
                "14",
                "-pix_fmt",
                "yuv420p",
                "-r",
                fps,
                mp4,
            ]
        )
    made = measure(wav) or heard_in
    rec = {
        "at": at,
        "name": name,
        "audio": f"{FOLDER}/{wav.name}",
        "video": f"{FOLDER}/{mp4.name}" if mp4 else None,
        "dur": dur,
        "sound": sound_in(wav),
        "words": words,
        "cues": timing,
        "speaker": speaker,
        "generated": bool(generated),
        "voice": voice if generated else None,
        "chapter": chapter or None,
        "level": "made" if as_made else "speech",
        "made": {k: made[k] for k in ("lufs", "tp", "lra")},
        "from": {"audio": src_a.name, "video": src_v.name if src_v is not None else None},
        "sha256": {"audio": sha256_of(wav), "video": sha256_of(mp4) if mp4 else None},
        "laid": (now or dt.datetime.now()).isoformat(timespec="seconds"),
    }
    records = sorted([r for r in records if r["at"] != at] + [rec], key=lambda r: r["at"] != "start")
    save_json(d / FILE, records)
    save_json(d / "edl.json", into_edl(load_json(d / "edl.json"), records))
    say(
        f"{d.name}: a seam at the {at}, {dur:.2f} s, {speaker}"
        + (f" in a generated voice ({voice})" if generated else "")
        + (f", chapter {chapter!r}" if chapter else "")
    )
    say(f"  {rec['audio']}  {pa['audio']['channels']} ch, {made['lufs']:.1f} LUFS, {made['tp']:.1f} dBTP as made")
    say(
        f"  {rec['video']}  {SIZE[0]}x{SIZE[1]} at {fps}"
        if mp4
        else "  no picture: assemble draws cards with the words, in the show's style"
    )
    say(f"  the words are timed {'from ' + pathlib.Path(cues).name if timing else 'by spreading them over the sound'}")
    return rec


def forget(d, rec):
    """A seam's files, gone: what was laid and the cards drawn for it."""
    folder = pathlib.Path(d) / FOLDER
    for kind in ("audio", "video"):
        if rec.get(kind):
            (pathlib.Path(d) / rec[kind]).unlink(missing_ok=True)
    for p in folder.glob(f"{rec['name']}.card.*"):
        p.unlink()


def remove(d, at, say=print):
    """Take the seam out of one end of a part: its record, its item in the edit and its files."""
    d = pathlib.Path(d)
    records = load(d)
    rec = next((r for r in records if r["at"] == at), None)
    if rec is None:
        die(f"{d.name} has no seam at the {at}")
    records = [r for r in records if r["at"] != at]
    forget(d, rec)
    if records:
        save_json(d / FILE, records)
    else:
        (d / FILE).unlink()
        if (d / FOLDER).is_dir() and not any((d / FOLDER).iterdir()):
            (d / FOLDER).rmdir()
    edl = load_json(d / "edl.json")
    edl["items"] = [it for it in edl["items"] if not (it.get("type") == "seam" and it.get("at") == at)]
    save_json(d / "edl.json", into_edl(edl, records))
    say(f"{d.name}: the seam at the {at} ({rec['name']}) is out of the edit; render again from assemble")


def show(d, say=print):
    """What is laid into a part, and what the slice proof says of it."""
    from split import proof, verdict_line

    d = pathlib.Path(d)
    p = proof(d)
    if p is None:
        die(refusal(d.name, {}, "start"))
    seams = [a for a in p["additions"] if a.get("type") == "seam"]
    if not seams:
        say(f"{d.name}: no seam laid")
    for a in seams:
        say(f"{d.name}: {describe(a)}")
    say(f"  proof: {verdict_line(p)}")
    return seams


# ── a picture when none was made ──────────────────────────────────────────────


def picture(d, rec, fps, theme, guest=None):
    """The picture of a seam as a file assemble.py can cut in: the one it was laid with, or, when it came
    as sound alone, cards in the show's style. The eye is above the speaker's name and the words, a card
    for each caption, changed as each is said (seams/<name>.card.mp4, drawn again when the words, their
    timing, the theme or the episode's eye change). `guest` is the episode's face (show.face)."""
    d = pathlib.Path(d)
    if rec.get("video"):
        return d / rec["video"]
    from cards import static
    from show import face_key

    out = d / FOLDER / f"{rec['name']}.card.mp4"
    side = d / FOLDER / f"{rec['name']}.card.json"
    who = rec.get("speaker") or "Seymour"
    cues = caption_cues([{**w, "spk": who} for w in timed(rec)], max_chars=42, max_lines=2, max_dur=6.0, gap=1.2)
    shown = [[0.0 if i == 0 else cue[0]["t0"], " ".join(w["w"] for w in cue)] for i, cue in enumerate(cues)]
    shown = shown or [[0.0, rec.get("words") or ""]]
    sig = {"shown": shown, "speaker": who, "dur": rec["dur"], "fps": fps, "theme": theme, "face": face_key(guest)}
    if out.exists() and side.exists() and load_json(side) == sig:
        return out
    tmp = d / FOLDER / f"_{rec['name']}_card"
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True)
    total = max(1, round(rec["dur"] * fps))
    edges = [min(total, round(t * fps)) for t, _ in shown] + [total]
    cmd, filt, labels = ["ffmpeg", "-nostdin", "-y"], [], []
    for i, (_, text) in enumerate(shown):
        n = edges[i + 1] - edges[i]
        if n <= 0:
            continue
        png = static(
            "seam", theme, tmp / f"{i:02d}.png", expr=guest["pose"] if guest else None, title=text, speaker=who
        )
        k = len(labels)
        cmd += ["-loop", "1", "-framerate", str(fps), "-t", f"{(n + 2) / fps:.3f}", "-i", png]
        filt.append(f"[{k}:v]format=yuv420p,setsar=1,trim=start_frame=0:end_frame={n},setpts=PTS-STARTPTS[s{k}]")
        labels.append(f"[s{k}]")
    filt.append("".join(labels) + f"concat=n={len(labels)}:v=1:a=0,fps={fps}[v]")
    cmd += ["-filter_complex", ";".join(filt), "-map", "[v]", "-frames:v", total]
    cmd += ["-c:v", "libx264", "-preset", "slow", "-crf", "15", "-pix_fmt", "yuv420p", "-r", fps, out]
    run(cmd)
    shutil.rmtree(tmp)
    save_json(side, sig)
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("slug", help="a part of a split recording")
    ap.add_argument("--at", choices=("start", "end"), help="which end of the part the seam goes at")
    ap.add_argument("--audio", help="the seam's sound: a wav, mono or stereo; or leave it to a --video that has sound")
    ap.add_argument(
        "--video", help=f"the seam's picture, {SIZE[0]}x{SIZE[1]} at the episode's frame rate; cards without"
    )
    ap.add_argument("--words", help="what is said, as it should be read: shown to the guest, and the captions")
    ap.add_argument("--cues", help="the words with their times: JSON [{w, t0, t1}], or an .srt or .vtt")
    ap.add_argument("--speaker", default="Seymour", help="whose words they are, as the transcript names them")
    ap.add_argument("--generated", action="store_true", help="the voice is generated; listeners and the guest are told")
    ap.add_argument("--voice", help="what generated it: the model or service, and the voice")
    ap.add_argument("--chapter", help=f"mark the seam in the chapters under this title (at the start: {CHAPTER!r})")
    ap.add_argument("--no-chapter", action="store_true", help="do not mark a seam at the start in the chapters")
    ap.add_argument("--name", help="what the seam's files are called under seams/; default the sound file's own name")
    ap.add_argument(
        "--as-made",
        action="store_true",
        help="lay the sound at the level it was made at: for a seam with no speech to match to the dialogue",
    )
    ap.add_argument("--remove", choices=("start", "end"), help="take the seam at that end out again")
    a = ap.parse_args()
    d = EPISODES / a.slug
    if not (d / "episode.json").exists():
        die(f"no episode {a.slug}")
    if a.remove:
        if a.at or a.audio or a.video:
            die("--remove goes alone: it takes the seam at that end out")
        remove(d, a.remove)
    elif a.at:
        if a.chapter and a.no_chapter:
            die("--chapter and --no-chapter: one or the other")
        lay(
            d,
            a.at,
            audio=a.audio,
            video=a.video,
            words=a.words,
            cues=a.cues,
            speaker=a.speaker,
            generated=a.generated,
            voice=a.voice,
            chapter="" if a.no_chapter else a.chapter,
            name=a.name,
            as_made=a.as_made,
        )
    elif a.audio or a.video or a.words:
        die("--at start or --at end says which end of the part the seam goes at")
    show(d)
    if a.at or a.remove:
        rel = d.relative_to(ROOT) if d.is_relative_to(ROOT) else d
        print(f"{rel}/edl.json  next: ./tools/episode.py run {a.slug} --from assemble")
    return 0


if __name__ == "__main__":
    sys.exit(main())
