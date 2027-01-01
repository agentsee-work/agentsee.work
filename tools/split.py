#!/usr/bin/env python3
"""
One recording, several episodes: the parts of a split, and the proof that nothing in them changed.

    ./tools/episode.py split ep11 --at "one thing I did also want to talk about"     # two parts
    ./tools/episode.py split ep11 --at "first words of part 2" --at "first words of part 3"
    ./tools/episode.py split ep11 --at "..." --dry-run        # where it would divide; nothing written
    ./tools/episode.py split ep11 --check                     # the proof again, every part
    ./tools/episode.py split ep11-2 --check                   # or one part

A long recording goes out as N episodes (AGE-164). One `--at` per dividing point, quoted the way
chapters.json quotes a chapter's start: the first words of the new part, found by the matcher the cutter
uses (eplib.find_quote). N-1 points give N parts, and nothing here knows the number two.

The parent keeps its slug and its folder and is the record of what was reviewed. Each part is an episode
folder of its own beside it, `<parent>-<k>`:

  episode.json    the parent's, without what belongs to one episode (number, guid, approval, release date,
                  the package and the transcript's fixes), with "split" naming the parent, and with the
                  parent's title and thumbnail words carried until the part's own are written. The notes
                  keep the guests and nothing else: a summary of the whole recording is nobody's summary.
  edl.json        the part's edit: the parent's items between two dividing points, as they stand. It is
                  not cut again, so it is the parent's edit by construction, whatever the cutter does today.
  chapters.json, removals.json, moves.json, clips.json, clips.proposed.json
                  the parent's, divided by where each entry falls. A clip keeps the name it had in the
                  parent's render ("carried"), which is the name the guest's earlier choice was made under.
  manifest.json   a copy; its paths are relative, and resolve through:
  source, transcript, erm
                  links into the parent's folder. A part has no recording and no transcript of its own,
                  and ingest, transcribe, fillers and align refuse to run for one (eplib.own_recording):
                  they would write into the parent, and the filler stage does not hear the same words twice.

A dividing point falls on a join the edit already has when the words start a kept stretch: the chapter
card before them, if there is one, is dropped (the part opens with its title card) and its title names
the part's first chapter. Words in the middle of a kept stretch divide it just before the word, by the
aligner's times, and nothing is dropped; that join was not chosen on the audio, so listen to it.

A part is cut again only when asked (`episode.py run <part> --from cut`, after a guest's note put a cut in
its removals.json): its "cut" settings hold the parent's, bounded to the part's own stretch of the
recording. The edit that comes out is then judged like any other.

The proof. A review round is kept as the edit it was rendered from (the parent's rounds/<n>.json, or its
edl.json while that is still the round's). For each part, the source spans it keeps, in order, must be an
unbroken run of that round's, and the parts' runs laid end to end must be the whole round, save what lies
between two parts. Anything that is not the recording and not a chapter card is an addition: allowed
before the first words of a part that is not the first, or after the last of one that is not the last (a
seam, which seam.py lays in: AGE-169), and listed with what is said there, by whom, whether the voice is
generated, and where it begins in the part's render once there is one. `proof()` reads the files on disk
every time it is asked, so `approve` and `stage` can ask again; `episode.py review` writes its answer into
the part's review record (out/review.json, "split"), which is the record the hosts and the guest sign
against. A part that is no longer a run of the round is not refused: it is a fresh edit, with the reason,
and goes through a full review round of its own. A parent that never went for review has no approval to
carry, and every part is reviewed in full.
"""

import argparse
import collections
import copy
import datetime as dt
import hashlib
import json
import os
import pathlib
import re
import shutil
import sys

from eplib import (
    ENV_HOP,
    EPISODES,
    RATE,
    ROOT,
    die,
    edl_finalise,
    find_quote,
    hms,
    load_json,
    out_to_src,
    save_json,
    tok,
)

HOP = ENV_HOP / RATE  # the cutter's grid, 2 ms: a divide inside a stretch lands on it, so a re-cut can land there too
EPS = 0.0005  # the edit is written to the millisecond
SLUG = re.compile(r"[a-z0-9][a-z0-9-]{0,60}")  # the engine's, for a slug it will be sent (engine/arrive.py)
SHARED = ("source", "transcript", "erm")  # the parent's, linked: nothing a part runs writes there
# What is one episode's own and never a part's: the number and the record of an approval, the feed's guid,
# where the package was and how it was ingested, and the transcript's corrections (a part transcribes nothing).
NOT_CARRIED = {
    "slug",
    "number",
    "guid",
    "approved",
    "release",
    "package",
    "names",
    "order",
    "fixes",
    "ghosts",
    "parts",
    "split",
    "notes",
    "cut",
}


def sha256_of(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def length(it):
    return (it["t1"] - it["t0"]) if it["type"] == "src" else float(it.get("dur") or 0.0)


def mmss(t):
    return hms(t, frac=False).removeprefix("00:")


# ── the edit as spans ─────────────────────────────────────────────────────────


def spans(items):
    """The recording an edit keeps, in the order it is heard: [[t0, t1], ...] in source seconds. Two
    stretches that meet are one (the cutter divides a stretch to set a chapter card or a moved passage
    down, and that is not a cut), so two edits keep the same thing exactly when these are equal."""
    out = []
    for it in items:
        if it.get("type") != "src":
            continue
        if out and abs(out[-1][1] - it["t0"]) < EPS:
            out[-1][1] = it["t1"]
        else:
            out.append([it["t0"], it["t1"]])
    return out


def spans_hash(sp):
    """One hash for a list of spans, to the millisecond: a part remembers its round by it."""
    body = json.dumps([[round(a, 3), round(b, 3)] for a, b in sp], separators=(",", ":"))
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


def locate(part, rnd):
    """Where a part's spans sit in a round's, as (from, to) in seconds of the round's kept recording, or
    None when they are not an unbroken run of it. The run may begin inside the round's stretch and end
    inside one, which is what a divide in the middle of a stretch leaves."""
    if not part:
        return None
    first, before = part[0], 0.0
    for j, r in enumerate(rnd):
        if r[0] - EPS <= first[0] < r[1] - EPS:
            break
        before += r[1] - r[0]
    else:
        return None
    want = [list(r) for r in rnd[j : j + len(part)]]
    if len(want) < len(part):
        return None
    want[0][0] = first[0]
    want[-1][1] = min(want[-1][1], part[-1][1])
    if any(abs(a[0] - b[0]) >= EPS or abs(a[1] - b[1]) >= EPS for a, b in zip(part, want)):
        return None
    start = before + (first[0] - rnd[j][0])
    return round(start, 3), round(start + sum(b - a for a, b in part), 3)


def union(sp):
    out = []
    for a, b in sorted(sp):
        if out and a <= out[-1][1] + EPS:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return out


def minus(a, b):
    """What the spans `a` hold that `b` does not; both as unions. Slivers under a millisecond are rounding."""
    out = []
    for a0, a1 in a:
        at = a0
        for b0, b1 in b:
            if b1 <= at or b0 >= a1:
                continue
            if b0 > at:
                out.append([at, b0])
            at = max(at, b1)
        if at < a1:
            out.append([at, a1])
    return [[round(x, 3), round(y, 3)] for x, y in out if y - x >= 0.001]


def stretch_of(rnd, a, b):
    """The source spans a round plays between seconds `a` and `b` of its kept recording."""
    out, at = [], 0.0
    for t0, t1 in rnd:
        lo, hi = max(at, a), min(at + (t1 - t0), b)
        if hi - lo > EPS:
            out.append([round(t0 + lo - at, 3), round(t0 + hi - at, 3)])
        at += t1 - t0
    return out


def differences(part, rnd):
    """How a part that is not a run of its round differs from it: the recording the round keeps, between
    the first and last moments the two share, that the part does not ("missing": a removal was added);
    what the part keeps that the round did not ("added"); and "moved" when it is the same recording in
    another order."""
    in_part, in_round = union(part), union(rnd)
    added = minus(in_part, in_round)
    shared = minus(in_part, added)
    missing = []
    if shared:
        at, places = 0.0, []
        for t0, t1 in rnd:
            for s0, s1 in shared:
                if s0 < t1 and s1 > t0:
                    places += [at + max(s0, t0) - t0, at + min(s1, t1) - t0]
            at += t1 - t0
        missing = minus(union(stretch_of(rnd, min(places), max(places))), in_part)

    def secs(sp):
        return round(sum(b - a for a, b in sp), 3)

    return {
        "missing_seconds": secs(missing),
        "added_seconds": secs(added),
        "moved": not added and not missing,
        "missing": missing[:12],  # the first dozen: a re-cut with other settings differs in hundreds of places
        "added": added[:12],
    }


def why_fresh(n, diff):
    """A sentence for a part that is no longer a run of round `n`."""
    of = f"round {n}" if n is not None else "the parent's edit"
    bits = []
    if diff["missing_seconds"]:
        bits.append(
            f"{diff['missing_seconds']:.1f} s that {of} kept is not in this part, first at "
            f"{hms(diff['missing'][0][0])} in the recording (a removal was added)"
        )
    if diff["added_seconds"]:
        bits.append(
            f"{diff['added_seconds']:.1f} s is in this part that {of} did not keep, first at "
            f"{hms(diff['added'][0][0])} in the recording"
        )
    if diff["moved"]:
        bits.append(f"the same recording is heard in another order than in {of} (a passage was moved)")
    return "; ".join(bits)


SAID = ("words", "speaker", "generated", "voice")  # what a seam's item says of itself (seam.py), listed as it is


def additions(items, k, n, rendered=None):
    """What a part holds that is neither the recording nor a chapter card, as it is listed in the proof:
    [{"at": "start" | "end" | "inside", "type", "name", "seconds", "allowed"}]. This is where a seam enters
    (AGE-169): an item of any other type, before the first words of a part that is not the first, or after
    the last words of one that is not the last. Anywhere else it is not at a seam, and the part is a fresh
    edit. `at` is where the item stands in the edit, whatever the item says of itself.

    A seam laid by seam.py says more, and each of these is listed when the item has it: "words" (what is
    said, one string), "speaker", "generated" (the voice is a generated one) and "voice" (what generated
    it). "starts" is the second of the part's finished render at which the seam begins, title card and
    all, for a page that plays from a little before it: it is there only when `rendered` (the "seams" of
    the part's out/qc.json, assemble's own record) holds this very seam, same files and same length. A
    seam laid or changed since the render has no "starts" until the part is rendered again."""
    src = [i for i, it in enumerate(items) if it.get("type") == "src"]
    out = []
    for i, it in enumerate(items):
        if it.get("type") in ("src", "card"):
            continue
        where = "inside" if not src or src[0] < i < src[-1] else "start" if i < src[0] else "end"
        row = {
            "at": where,
            "type": it.get("type"),
            "name": it.get("name"),
            "seconds": round(length(it), 3),
            "allowed": (where == "start" and k > 1) or (where == "end" and k < n),
        }
        got = next(
            (
                r
                for r in rendered or []
                if (r.get("at"), r.get("name"), r.get("sha256")) == (where, it.get("name"), it.get("sha256"))
                and abs(float(r.get("seconds") or 0.0) - length(it)) < 0.01
            ),
            None,
        )
        if got and got.get("starts") is not None:
            row["starts"] = got["starts"]
        row.update({key: it[key] for key in SAID if it.get(key) is not None})
        out.append(row)
    return out


def rendered_seams(d):
    """The seams a part's last render holds, as assemble.py recorded them (out/qc.json, "seams"); none
    when it has not been rendered."""
    qc = pathlib.Path(d) / "out" / "qc.json"
    return (load_json(qc).get("seams") or []) if qc.exists() else []


# ── the proof ─────────────────────────────────────────────────────────────────


def round_edit(parent, part):
    """The edit of the round a part was split from, as (items, dialogue_in, the file it was read from), or
    (None, None, None) when it is not on this machine: the copy `review` kept (rounds/<n>.json), or the
    parent's edl.json while it is still the one that round hashed."""
    kept = parent / "rounds" / f"{part.get('round')}.json"
    if kept.exists():
        r = load_json(kept)
        return r.get("items") or [], r.get("dialogue_in"), f"rounds/{part.get('round')}.json"
    edl, qc = parent / "edl.json", parent / "out" / "qc.json"
    if edl.exists() and part.get("edit") and sha256_of(edl) == part["edit"]:
        din = ((load_json(qc).get("timings") or {}).get("dialogue_in")) if qc.exists() else None
        return load_json(edl)["items"], din, "edl.json"
    return None, None, None


def heard(items, run, din):
    """Where a run of a round was heard in that round's render: {"from", "to"} in its seconds, cards and
    opening included, which are the times the guest watched. None without the round's own timing."""
    if din is None or not all("out" in it for it in items):
        return None
    edit = sorted((it for it in items if it.get("type") == "src"), key=lambda it: it["out"])
    at, found = 0.0, {}
    for it in edit:
        n = it["t1"] - it["t0"]
        for key, t in (("from", run[0]), ("to", run[1])):
            # the run's end belongs to the stretch it closes, its start to the one it opens
            inside = at + EPS < t <= at + n + EPS if key == "to" else at - EPS <= t < at + n - EPS
            if inside and key not in found:
                found[key] = round(din + it["out"] + (t - at), 3)
        at += n
    return found if len(found) == 2 else None


def whole(parent, part, rnd, n):
    """The parts laid end to end against the round: complete when each is an unbroken run, the first starts
    where the round starts, the last ends where it ends, and they follow one another. What the round kept
    between two parts is dropped at that dividing point, and is listed with its words."""
    slugs = [f"{part['of']}-{k}" for k in range(1, int(part["parts"]) + 1)]
    of = f"round {n}" if n is not None else f"{part['of']}'s edit"
    rows, reason = [], None
    for s in slugs:
        p = parent.parent / s / "edl.json"
        run = locate(spans(load_json(p)["items"]), rnd) if p.exists() else None
        rows.append(
            {"slug": s, "unbroken": run is not None, "from": run[0] if run else None, "to": run[1] if run else None}
        )
        if run is None and reason is None:
            reason = f"{s} is not an unbroken run of {of}" if p.exists() else f"{s} has no edit on this machine"
    total = round(sum(b - a for a, b in rnd), 3)
    dropped = []
    if reason is None:
        if rows[0]["from"] > EPS:
            reason = f"{rows[0]['slug']} starts {rows[0]['from']:.1f} s into {of}"
        elif total - rows[-1]["to"] > EPS:
            reason = f"{rows[-1]['slug']} ends {total - rows[-1]['to']:.1f} s before {of} does"
        for a, b in zip(rows, rows[1:]):
            if b["from"] < a["to"] - EPS and reason is None:
                reason = f"{b['slug']} starts before {a['slug']} ends"
            gone = stretch_of(rnd, a["to"], b["from"]) if b["from"] - a["to"] > EPS else []
            dropped.append(
                {
                    "before": b["slug"],
                    "seconds": round(sum(y - x for x, y in gone) + 0.0, 3),
                    "spans": gone,
                    "words": said_in(parent, gone),
                }
            )
    return {
        "complete": reason is None,
        "reason": reason,
        "dropped_seconds": round(sum(x["seconds"] for x in dropped) + 0.0, 3),
        "parts": rows,
        "dropped": dropped,
    }


def said_in(parent, sp):
    """The words said inside some spans of the recording, by the middle of each word; none without a transcript."""
    p = parent / "transcript" / "words.json"
    if not sp or not p.exists():
        return []
    return [w["w"] for w in load_json(p)["words"] if any(a <= (w["t0"] + w["t1"]) / 2 < b for a, b in sp)]


def proof(d, cfg=None, now=None):
    """Is the part at `d` still an unbroken slice of the round its parent's guest reviewed? Read from the
    files on disk every time: the part's edl.json, and the round's edit in the parent's folder. None for an
    episode that is not a part. The record (this is what goes into the part's review record as "split"):

      of, part, parts, round, edit    as the part's episode.json has them
      verdict     "slice": an unbroken run of that round, nothing added but at a seam; the approval carries
                  "fresh": it is not, or cannot be shown to be; a full review round, this part only
                  "unreviewed": the parent never went for review; there is nothing to carry
      carries     verdict == "slice"
      reason      a sentence, when the verdict is not "slice"
      against     the parent's file the round's edit was read from; None when it could not be
      parent_cut_again   the parent's edl.json is no longer the one that round hashed
      run         {"from", "to", "seconds", "spans", "source": [first second, last second]}: the part's place
                  in the round's kept recording, when it is an unbroken run of it
      heard       {"from", "to"}: the same place in seconds of the round's render, as the guest watched it
      differs     what is missing, added or moved, when it is not a run
      additions   what is neither the recording nor a chapter card, each with where it is and whether a
                  seam may be there; a seam also with its words, its speaker, whether its voice is
                  generated and by what, and where it starts in the part's render (additions())
      whole       the parts end to end: complete or not and why, each part's run, what was dropped between
      checked     when this was worked out
    """
    d = pathlib.Path(d)
    cfg = cfg if cfg is not None else load_json(d / "episode.json")
    part = cfg.get("split")
    if not part:
        return None
    parent, n = d.parent / part["of"], part.get("round")
    rec = {
        **{key: part.get(key) for key in ("of", "part", "parts", "round", "edit")},
        "verdict": "fresh" if n is not None else "unreviewed",
        "carries": False,
        "reason": None,
        "against": None,
        "parent_cut_again": False,
        "run": None,
        "heard": None,
        "differs": None,
        "additions": [],
        "whole": None,
        "checked": (now or dt.datetime.now()).isoformat(timespec="seconds"),
    }
    never = f"{part['of']} has never gone for review: there is no approval to carry, and this part is reviewed in full"
    if not (d / "edl.json").exists():
        rec["reason"] = f"{d.name} has no edl.json"
        return rec
    items = load_json(d / "edl.json")["items"]
    mine = spans(items)
    rec["additions"] = additions(items, int(part["part"]), int(part["parts"]), rendered_seams(d))
    if not parent.exists():
        rec["reason"] = f"{part['of']} is not on this machine, so nothing can be shown about {d.name}"
        return rec
    if n is None:
        # nothing to carry; the parts are still set against the parent's edit, so a split can be checked whole
        p = parent / "edl.json"
        theirs, din, rec["against"] = (load_json(p)["items"], None, "edl.json") if p.exists() else (None, None, None)
    else:
        theirs, din, rec["against"] = round_edit(parent, part)
        rec["parent_cut_again"] = not (parent / "edl.json").exists() or sha256_of(parent / "edl.json") != part.get(
            "edit"
        )
    if theirs is None:
        rec["reason"] = (
            never
            if n is None
            else (
                f"the edit of round {n} of {part['of']} is not on this machine (no rounds/{n}.json, and its edl.json has "
                "been cut again), so nothing can be shown"
            )
        )
        return rec
    rnd = spans(theirs)
    if n is not None and part.get("spans") and spans_hash(rnd) != part["spans"]:
        rec["reason"] = f"{rec['against']} of {part['of']} is not the edit {d.name} was split from"
        return rec
    run = locate(mine, rnd)
    why = []
    if run:
        rec["run"] = {
            "from": run[0],
            "to": run[1],
            "seconds": round(run[1] - run[0], 3),
            "spans": len(mine),
            "source": [round(min(a for a, _ in mine), 3), round(max(b for _, b in mine), 3)],
        }
        rec["heard"] = heard(theirs, run, din)
    else:
        rec["differs"] = differences(mine, rnd)
        why.append(why_fresh(n, rec["differs"]) or "it keeps nothing of the recording")
    for x in rec["additions"]:
        if not x["allowed"]:
            why.append(
                f"an addition ({x['type']}{' ' + str(x['name']) if x.get('name') else ''}) sits at the "
                f"{x['at'] if x['at'] != 'inside' else 'middle'} of part {part['part']}, which is not a seam"
            )
    rec["whole"] = whole(parent, part, rnd, n)
    if n is None:
        rec["reason"] = never
    elif why:
        rec["reason"] = "; ".join(why) + ": a fresh edit, to be reviewed in full"
    else:
        rec["verdict"], rec["carries"] = "slice", True
    return rec


def review_block(d, cfg=None):
    """What `episode.py review` writes into a part's review record as "split": the proof as it stands when
    the round is sent. None for an episode that is not a part, whose record is left as it always was."""
    return proof(d, cfg)


def gate(d, cfg=None, rev=None):
    """Why a part's split stands in the way of approving or staging it, as lines; none when it does not.
    For the gates (AGE-168), in the manner of stage.unapproved: the part was reviewed as an unchanged slice
    and is not one now, or its parent has been cut again since the round it was split from."""
    d = pathlib.Path(d)
    cfg = cfg if cfg is not None else load_json(d / "episode.json")
    if not cfg.get("split"):
        return []
    if rev is None:
        rev = load_json(d / "out" / "review.json") if (d / "out" / "review.json").exists() else None
    if rev is None:
        return []  # never reviewed from here: stage.unapproved says so already
    was, now = rev.get("split"), proof(d, cfg)
    of = f"round {now['round']} of {now['of']}"
    if not was:
        return [f"review round {rev.get('round')} of {d.name} says nothing of the split: `episode.py review` again"]
    why = []
    if was.get("verdict") == "slice" and now["verdict"] != "slice":
        why.append(
            f"{d.name} was reviewed as an unchanged slice of {of} and is not one now ({now['reason']}): "
            "`episode.py review` and ask again"
        )
    if now["parent_cut_again"]:
        why.append(f"{now['of']} has been cut again since round {now['round']}, which this part was split from")
    return why


def unwritten(d, cfg=None):
    """What a part still has to be given, as (key, sentence): the title and the thumbnail words while they
    are the ones carried from the parent, a summary, and clips of its own."""
    d = pathlib.Path(d)
    cfg = cfg if cfg is not None else load_json(d / "episode.json")
    part = cfg.get("split")
    if not part:
        return []
    had, out = part.get("carried") or {}, []
    if cfg.get("title") == had.get("title"):
        out.append(("title", f"the title is still {part['of']}'s ({cfg.get('title')!r}): write this part's own"))
    if had.get("thumb") and cfg.get("thumb") == had.get("thumb"):
        out.append(("thumb", f"the thumbnail words are still {part['of']}'s ({cfg.get('thumb')!r})"))
    if not (cfg.get("notes") or {}).get("summary"):
        out.append(("notes.summary", "notes.summary is not written (nor links, tags and questions)"))
    clips = load_json(d / "clips.json") if (d / "clips.json").exists() else []
    if not any(not c.get("carried") for c in clips):
        out.append(("clips", f"no clip of its own yet: clips.json has {len(clips)} carried from {part['of']}"))
    return out


def describe(d, cfg=None):
    """What `episode.py status` says about a part, or about an episode that has parts; nothing for any other."""
    d = pathlib.Path(d)
    cfg = cfg if cfg is not None else load_json(d / "episode.json")
    lines = []
    if cfg.get("split"):
        p = proof(d, cfg)
        lines.append(
            f"part {p['part']} of {p['parts']} of {p['of']}"
            + (
                f", split at its review round {p['round']}"
                if p["round"] is not None
                else ", which has not been reviewed"
            )
        )
        lines.append("proof: " + verdict_line(p))
        if any(x.get("type") == "seam" for x in p["additions"]):
            from seam import describe as seam_line

            lines += [seam_line(x) for x in p["additions"] if x.get("type") == "seam"]
        if p["whole"] and not p["whole"]["complete"] and p["verdict"] != "fresh":
            lines.append(f"the parts together: {p['whole']['reason']}")
        lines += [f"to write: {line}" for _, line in unwritten(d, cfg)]
    elif cfg.get("parts"):
        said = []
        for s in cfg["parts"]:
            p = proof(d.parent / s) if (d.parent / s / "episode.json").exists() else None
            said.append(f"{s} ({p['verdict'] if p else 'no folder'})")
        lines.append(f"split into {len(cfg['parts'])} parts, and never staged itself: {', '.join(said)}")
    return lines


def verdict_line(p):
    if p["verdict"] == "slice":
        where = f", {mmss(p['heard']['from'])} to {mmss(p['heard']['to'])} of that render" if p.get("heard") else ""
        extra = f"; {len(p['additions'])} addition(s) at a seam" if p["additions"] else ""
        return f"an unbroken slice of round {p['round']} of {p['of']}{where}: the approval carries{extra}"
    if p["verdict"] == "unreviewed":
        run = "an unbroken run of its edit" if p.get("run") else "not a run of its edit as it stands"
        return f"{p['reason']} ({run})"
    return p["reason"] if "a fresh edit" in p["reason"] else f"a fresh edit: {p['reason']}"


# ── making the parts ──────────────────────────────────────────────────────────


def divide(edl, words, speakers, ats):
    """The parent's items, divided: (items, starts, firsts, notes). `items` are the edit's with a stretch
    cut in two wherever a part begins in the middle of one; `starts[k]` is the index part k+2 begins at,
    `firsts[k]` the second its first word is said, and `notes` says how each point was placed."""
    items = copy.deepcopy(edl["items"])
    starts, firsts, notes = [], [], []
    for n, at in enumerate(ats, 2):
        i_w, _ = find_quote(words, speakers, at, None, f"the first words of part {n}", more="quote more of it")
        w = words[i_w]
        mid = (w["t0"] + w["t1"]) / 2
        k = next((k for k, it in enumerate(items) if it["type"] == "src" and it["t0"] <= mid < it["t1"]), None)
        if k is None:
            die(
                f"the first words of part {n}: {at!r} ({hms(w['t0'])}) are not in the edit, they were cut: "
                "quote the first words that are heard"
            )
        it = items[k]
        earlier = [o for o in words if o is not w and it["t0"] <= (o["t0"] + o["t1"]) / 2 < mid]
        x = None
        if earlier:
            gap0 = min(max(o["t1"] for o in earlier), w["t0"])
            x = (gap0 + w["t0"]) / 2 if w["t0"] - gap0 >= 0.04 else w["t0"] - 0.02
            x = round(round(x / HOP) * HOP, 3)
        if x is not None and it["t0"] + 0.1 < x < it["t1"] - 0.02:
            left, right = {**it, "t1": x}, {**it, "t0": x}
            left.pop("xf_out", None)
            right.pop("xf_in", None)
            items[k : k + 1] = [left, right]
            k += 1
            notes.append(
                f"part {n} begins inside a kept stretch, {hms(x)} in the recording, {w['t0'] - x:.2f} s before "
                f"{w['w']!r}: no join was there, and this one is placed from the word times, not the audio. Listen to it"
            )
        else:
            notes.append(f"part {n} begins at a join the edit already has, {hms(it['t0'])} in the recording")
        if starts and k <= starts[-1]:
            die(
                f"the dividing points are out of order: {at!r} ({hms(w['t0'])}) does not come after "
                f"{ats[n - 3]!r} in the edit. Give them in the order they are heard"
            )
        starts.append(k)
        firsts.append(w["t0"])
    edl_finalise(items)
    return items, starts, firsts, notes


def part_edit(edl, piece, slug, of, k, n, title, how):
    """One part's edl.json from a piece of the parent's items (with the parent's `out` on each): the
    cards at its ends dropped, the fades at its ends the ones an edit's first and last stretch have, the
    cards numbered and the chapters timed from the part's own start."""
    piece = copy.deepcopy(piece)
    while piece and piece[0]["type"] != "src":
        piece.pop(0)
    while piece and piece[-1]["type"] != "src":
        piece.pop()
    if not piece:
        die(f"part {k} would be empty: its dividing points leave it none of the recording")
    a_out, b_out = piece[0]["out"], piece[-1]["out"] + length(piece[-1])
    piece[0].pop("xf_in", None)
    piece[-1].pop("xf_out", None)
    num = 1
    for it in piece:
        if it["type"] == "card":
            num += 1
            it["number"], it["name"] = num, f"chapter-{num:02d}"
    duration = edl_finalise(piece)
    cards = [it["out"] for it in edl["items"] if it["type"] == "card"]
    chapters = [{"title": title, "out": 0.0}]
    chapters += [{"title": it["title"], "out": it["out"]} for it in piece if it["type"] == "card"]
    for c in (edl.get("chapters") or [])[1:]:
        # a chapter with no card is a marker in the parent; it keeps its place
        if a_out + EPS < c["out"] < b_out and not any(abs(c["out"] - o) < 0.002 for o in cards):
            chapters.append({"title": c["title"], "out": round(c["out"] - a_out, 3)})
    chapters.sort(key=lambda c: c["out"])
    for i, c in enumerate(chapters, 1):
        c["number"] = i
    src = [it for it in piece if it["type"] == "src"]
    lo, hi = min(it["t0"] for it in src), max(it["t1"] for it in src)
    removed = [r for r in edl.get("removed") or [] if r["t0"] >= lo - EPS and r["t1"] <= hi + EPS]
    was = edl.get("stats") or {}
    out = {
        "slug": slug,
        "split": {"of": of, "part": k, "parts": n},  # the split's own edit; the cutter's has no such key
        "head": round(lo, 3),
        "tail": round(hi, 3),
        "how": how,
        "params": edl.get("params") or {},
        "items": piece,
        "duration": duration,
        "chapters": chapters,
        "removed": removed,
        "removed_seconds": round(sum(r["t1"] - r["t0"] for r in removed), 3),
        "source_seconds": round(hi - lo, 3),
        "stats": {
            "joins": 2 * len(src),
            "cuts": dict(collections.Counter(r["why"] for r in removed)),
            **{key: was[key] for key in ("threshold_db", "speech_level_db", "noise_db", "levelled_db") if key in was},
        },
    }
    moves = [mv for mv in edl.get("moves") or [] if lo - EPS <= mv["t0"] and mv["t1"] <= hi + EPS]
    if moves:
        out["moves"] = moves
    asked = [r for r in edl.get("by_request") or [] if r["t0"] < hi and r["t1"] > lo]
    if asked:
        out["by_request"] = asked
    return out, (a_out, b_out), (lo, hi)


def removal_span(r, words, toks):
    """Where a removals.json entry is in the recording, as the cutter finds it: a phrase is the one nearest
    its `near`, the first when there is none. None for a phrase that is not said."""
    if "phrase" not in r:
        return float(r["t0"]), float(r["t1"])
    want = [tok(x) for x in r["phrase"].split()]
    best = None
    for i in range(len(toks) - len(want) + 1):
        if toks[i : i + len(want)] == want:
            t0 = words[i]["t0"]
            if best is None or abs(t0 - r.get("near", t0)) < abs(best[0] - r.get("near", t0)):
                best = (t0, words[i + len(want) - 1]["t1"])
    return best


def chapters_for(listed, edit, words, speakers, head, lo, hi, first):
    """A part's chapters.json: its first chapter by title alone, which is how the cutter takes an episode's
    first (no card: the title card is there), then the parent's entries that start inside the part, as they
    were written. With no chapters.json in the parent, the part's chapters from the edit, as markers."""
    out = [{"title": edit["chapters"][0]["title"]}]
    if listed is None:
        for c in edit["chapters"][1:]:
            out.append({"title": c["title"], "t0": round(out_to_src(edit, c["out"]), 3), "card": False})
        return out
    for i, c in enumerate(listed):
        if c.get("at"):
            i_at, _ = find_quote(words, speakers, c["at"], c.get("t0"), f"chapter {c['title']!r} start")
            t = words[i_at]["t0"]
        elif i == 0:
            t = head
        else:
            t = float(c.get("t0", head))
        # the chapter the part opens on is its title already: the one that starts at its first words or before
        if lo - EPS <= t < hi and t > first + 0.01:
            out.append(c)
    return out


def carried_clips(clips, of, lo, hi):
    """The parent's clips that lie inside a part, each marked with where it came from and the name its
    files had in the parent's render, which is what the guest's earlier choice names it by."""
    out = []
    for i, c in enumerate(clips, 1):
        if c["t0"] >= lo - EPS and c["t1"] <= hi + EPS:
            name = c.get("slug") or f"clip-{i:02d}"
            out.append({**c, "carried": {"from": of, "index": i, "file": f"clips/{i:02d}-{name}.mp4"}})
    return out


def refuse(parent, cfg, n):
    """Every reason not to split, before anything is read or written."""
    slug = parent.name
    if cfg.get("split"):
        s = cfg["split"]
        die(
            f"{slug} is part {s.get('part')} of {s.get('of')}: a part is not split again. "
            f"For more parts, split {s.get('of')} itself"
        )
    if cfg.get("approved"):
        ok = cfg["approved"]
        die(
            f"{slug} is approved as episode {ok.get('number')} for release {ok.get('release')}: a split comes "
            "before `approve`, which mints one number for one episode"
        )
    if (parent / "out" / "staged.json").exists():
        die(f"{slug} is staged (out/staged.json): an episode that has gone to the archive whole is not split")
    for f in ("edl.json", "manifest.json", "transcript/words.json"):
        if not (parent / f).exists():
            die(f"{slug} has no {f}: a split divides the edit, so the episode is cut first")
    targets = [parent.parent / f"{slug}-{k}" for k in range(1, n + 1)]
    for t in targets:
        if not SLUG.fullmatch(t.name):
            die(f"{t.name} is not a slug the engine takes (lower case, digits and hyphens, 61 at most)")
        if t.exists():
            die(
                f"{t.relative_to(ROOT) if t.is_relative_to(ROOT) else t} exists: {slug} is split already, or the "
                "name is taken. Remove the folders of a split to make it again"
            )
    # A split made again with fewer parts would leave the last of the old ones standing, still calling
    # itself part three of three.
    for old in cfg.get("parts") or []:
        if (parent.parent / old).exists():
            die(f"{old} is a part of {slug} from an earlier split. Remove the folders of a split to make it again")
    return targets


def make(parent, ats, dry_run=False, now=None, say=print):
    """Split the episode at `parent` into len(ats) + 1 parts. Everything is worked out before anything is
    written, so a refusal leaves nothing behind. Returns the parts' folders."""
    parent = pathlib.Path(parent)
    slug = parent.name
    cfg = load_json(parent / "episode.json")
    n = len(ats) + 1
    targets = refuse(parent, cfg, n)
    edl, m = load_json(parent / "edl.json"), load_json(parent / "manifest.json")
    words = load_json(parent / "transcript" / "words.json")["words"]
    speakers = [p["short"] for p in m["participants"]]
    items, starts, firsts, notes = divide(edl, words, speakers, ats)

    rev = load_json(parent / "out" / "review.json") if (parent / "out" / "review.json").exists() else None
    rnd = rev.get("round") if rev else None
    edit = ((rev.get("edit") or {}).get("edl.json")) if rev else None
    claim = {"round": rnd, "edit": edit}
    theirs = round_edit(parent, claim)[0] if rev else None

    listed = load_json(parent / "chapters.json") if (parent / "chapters.json").exists() else None
    removals = load_json(parent / "removals.json") if (parent / "removals.json").exists() else None
    moves = load_json(parent / "moves.json") if (parent / "moves.json").exists() and edl.get("moves") else None
    if moves is not None and len(moves) != len(edl["moves"]):
        die(f"{slug}: moves.json has {len(moves)} moves and the edit {len(edl['moves'])}: cut it again first")
    clips = load_json(parent / "clips.json") if (parent / "clips.json").exists() else []
    proposed = load_json(parent / "clips.proposed.json") if (parent / "clips.proposed.json").exists() else None
    toks = [tok(w["w"]) for w in words]
    how = edl.get("how") or {}

    bounds = [0, *starts, len(items)]
    plans = []
    for k in range(1, n + 1):
        piece = items[bounds[k - 1] : bounds[k]]
        first_src = next((it for it in piece if it["type"] == "src"), None)
        if first_src is None:
            die(f"part {k} would be empty: its dividing points leave it none of the recording")
        # the chapter a part opens on: the last the parent starts at or before the part's first words
        title = max(
            (c for c in edl.get("chapters") or [] if c["out"] <= first_src["out"] + EPS),
            key=lambda c: c["out"],
            default={"title": cfg.get("title") or slug},
        )["title"]
        part_how = {
            "head": how.get("head") if k == 1 else f"split at '{ats[k - 2]}'",
            "tail": how.get("tail") if k == n else f"split before '{ats[k - 1]}'",
        }
        pe, (a_out, b_out), (lo, hi) = part_edit(edl, piece, targets[k - 1].name, slug, k, n, title, part_how)
        first = firsts[k - 2] if k > 1 else lo
        plans.append(
            {
                "dir": targets[k - 1],
                "k": k,
                "edl": pe,
                "out": (a_out, b_out),
                "src": (lo, hi),
                "chapters": chapters_for(listed, pe, words, speakers, edl.get("head", lo), lo, hi, first),
                "clips": carried_clips(clips, slug, lo, hi),
            }
        )
    for a, b in zip(plans, plans[1:]):
        if b["src"][0] < a["src"][1] - EPS:
            die(
                f"part {b['k']} holds recording from before the end of part {a['k']}: a passage was moved across "
                "the dividing point (moves.json). Divide where no move crosses"
            )
    for i, mv in enumerate(edl.get("moves") or []):
        home = [p for p in plans if p["src"][0] - EPS <= mv["t0"] and mv["t1"] <= p["src"][1] + EPS]
        if len(home) != 1 or not home[0]["src"][0] - EPS <= mv["to"] <= home[0]["src"][1] + EPS:
            die(f"the move {mv.get('why') or i + 1!r} does not lie inside one part: divide where no move crosses")
        if moves is not None:
            home[0].setdefault("moves", []).append(moves[i])
    taken = {c["carried"]["index"] for p in plans for c in p["clips"]}
    astray = [c.get("title") or c.get("slug") for i, c in enumerate(clips, 1) if i not in taken]

    say(f"{slug} into {n} parts" + (f", against its review round {rnd}" if rev else ", which has not been reviewed"))
    for line in notes:
        say(f"  {line}")
    for p in plans:
        e = p["edl"]
        where = f"{mmss(p['out'][0])} to {mmss(p['out'][1])} of {slug}'s edit"
        say(
            f"  {p['dir'].name}: {mmss(e['duration'])} of dialogue ({where}), {len(e['chapters'])} chapters, {len(p['clips'])} clip(s) carried"
        )
        for c in e["chapters"]:
            say(f"    {c['number']:>2}  {mmss(c['out'])}  {c['title']}")
    for title in astray:
        say(f"  clip {title!r} runs across a dividing point and goes to neither part")
    if rev and theirs is None:
        say(f"  the edit of round {rnd} is not on this machine: the parts cannot be shown to be slices of it")
    elif rev and spans(theirs) != spans(edl["items"]):
        say(f"  {slug} has been cut again since round {rnd}: the parts are set against the round, not today's edit")
    if dry_run:
        say("dry run: nothing written")
        return [p["dir"] for p in plans]

    made = (now or dt.datetime.now()).isoformat(timespec="seconds")
    for p in plans:
        d, k, (lo, hi) = p["dir"], p["k"], p["src"]
        d.mkdir()
        part = {key: v for key, v in cfg.items() if key not in NOT_CARRIED}
        part = {"slug": d.name, **part}
        guests = (cfg.get("notes") or {}).get("guests")
        if guests:
            part["notes"] = {"guests": guests}
        # for a cut asked for later: the parent's settings, on this part's stretch of the recording. Half a
        # step inside each edge, so the cutter's own rounding lands on the step the split did; no padding,
        # because the edges are already where the edit has them.
        cut = {key: v for key, v in (cfg.get("cut") or {}).items() if key not in ("slate_in", "slate_out")}
        part["cut"] = {**cut, "start": round(lo + HOP / 2, 3), "end": round(hi + HOP / 2, 3), "pad": 0.0}
        part["split"] = {
            "of": slug,
            "part": k,
            "parts": n,
            "round": rnd,
            "edit": edit,
            "at": ats[k - 2] if k > 1 else None,
            "spans": spans_hash(spans(theirs)) if theirs is not None else None,
            "carried": {key: cfg[key] for key in ("title", "thumb") if cfg.get(key)},
            "made": made,
        }
        save_json(d / "episode.json", part)
        save_json(d / "edl.json", p["edl"])
        save_json(d / "manifest.json", {**m, "slug": d.name})
        save_json(d / "chapters.json", p["chapters"])
        if removals is not None:
            mine = []
            for r in removals:
                sp = removal_span(r, words, toks)
                if sp is None or (sp[0] < hi and sp[1] > lo):
                    mine.append(r)
            save_json(d / "removals.json", mine)
        if p.get("moves"):
            save_json(d / "moves.json", p["moves"])
        if p["clips"]:
            save_json(d / "clips.json", p["clips"])
        if proposed is not None:
            save_json(d / "clips.proposed.json", [c for c in proposed if c["t0"] >= lo - EPS and c["t1"] <= hi + EPS])
        for name in SHARED:
            if (parent / name).exists():
                os.symlink(os.path.join("..", slug, name), d / name)
        # where the faces are is a fact about the recording, and finding them takes minutes: the parent's stands
        if (parent / "mix" / "faces.json").exists():
            (d / "mix").mkdir()
            shutil.copyfile(parent / "mix" / "faces.json", d / "mix" / "faces.json")
    cfg = load_json(parent / "episode.json")
    cfg["parts"] = [p["dir"].name for p in plans]
    save_json(parent / "episode.json", cfg)
    for p in plans:
        got = proof(p["dir"])
        say(f"  {p['dir'].name}: {verdict_line(got)}")
        for _, line in unwritten(p["dir"]):
            say(f"    to write: {line}")
    return [p["dir"] for p in plans]


def check(d, say=print):
    """The proof again for a part, or for every part of an episode that has them. True when none is a fresh edit
    and the parts together are the whole round."""
    d = pathlib.Path(d)
    cfg = load_json(d / "episode.json")
    if cfg.get("split"):
        dirs = [d]
    elif cfg.get("parts"):
        dirs = [d.parent / s for s in cfg["parts"]]
    else:
        die(f'{d.name} is not a part and has no parts: `episode.py split {d.name} --at "..."` makes them')
    ok, last = True, None
    for p in dirs:
        if not (p / "episode.json").exists():
            say(f"{p.name}: no folder on this machine")
            ok = False
            continue
        last = proof(p)
        say(f"{p.name}: {verdict_line(last)}")
        for x in last["additions"]:
            said = f", {x['speaker']}" if x.get("speaker") else ""
            said += " in a generated voice" if x.get("generated") else ""
            said += f", from {mmss(x['starts'])} of the render" if x.get("starts") is not None else ""
            say(f"  addition at the {x['at']}: {x['type']} {x.get('name') or ''} {x['seconds']:.1f} s".rstrip() + said)
        ok = ok and last["verdict"] != "fresh"
    if last and last["whole"]:
        w = last["whole"]
        if w["complete"]:
            gone = (
                f"{w['dropped_seconds']:.1f} s dropped between them"
                if w["dropped_seconds"]
                else "nothing dropped between them"
            )
            say(
                f"the parts end to end are the whole of {'round ' + str(last['round']) if last['round'] is not None else last['of'] + chr(39) + 's edit'}: {gone}"
            )
        else:
            say(f"the parts end to end are not the whole: {w['reason']}")
            ok = False
    return ok


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("slug", help="the episode to split; with --check, it or one of its parts")
    ap.add_argument(
        "--at",
        action="append",
        default=[],
        metavar="WORDS",
        help="the first words of a new part, as chapters.json quotes a chapter's start; once per dividing point",
    )
    ap.add_argument(
        "--dry-run", action="store_true", help="where it would divide and what each part holds; nothing written"
    )
    ap.add_argument(
        "--check", action="store_true", help="the proof again, from the files on disk; exit 1 on a fresh edit"
    )
    a = ap.parse_args()
    d = EPISODES / a.slug
    if not (d / "episode.json").exists():
        die(f"no episode {a.slug}")
    if a.check:
        if a.at or a.dry_run:
            die("--check goes alone: it reads the parts that are there")
        return 0 if check(d) else 1
    if not a.at:
        die('--at "the first words of the next part" says where to divide; once for two parts, twice for three')
    make(d, a.at, dry_run=a.dry_run)
    return 0


if __name__ == "__main__":
    sys.exit(main())
