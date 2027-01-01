#!/usr/bin/env python3
"""
The pipeline's end of the guest office (AGE-92): what the engine wrote
about a guest into the archive, read back on the workstation.

    ./tools/episode.py notes ep4        # the guest's confirmed cuts into removals.json; name, line, link into the notes
                                        # and where in the recording each moment a note names is
    ./tools/episode.py approve ep4 --release 2026-11-24   # the gate, the number, the numbered render, the record
    ./tools/episode.py claims           # who holds which of Seymour's poses and chains, for the site

Both wrap this in `op run` with tools/stage.env, as `stage` does, because
the archive is where the office's records are, under guests/<id>/:
guest.json (the guest, with the name as they want it shown, a line and a
link) and claim.json (the pose or chain of Seymour's they hold, AGE-159);
and, one to each episode under guests/<id>/episodes/<slug>/ (AGE-166),
notes.json (their review notes on it, each cut confirmed as the words to
remove) and approval.json (their approval of a review round of it,
signed). An approval or notes from before then, when there was one to a
guest straight under guests/<id>/, are read from there while the episode's
folder has none (stage.guest_record).
episode.json names an episode's guests by their ids on the engine's Guests
screen ("guests": [...]); an episode that names none is the hosts' own
and needs no record.

A guest's Seymour is the eye of their episode. `notes` and `approve` write
the claim into episode.json as "seymour" ({"kind", "name", "owner"}), from
claim.json as it stands that day, or from the approval when it carries one;
the cards, the art, the thumbnail and the clips are drawn with it
(show.face). With two guests it is the first one episode.json names who
holds one. Once the episode is approved, `notes` leaves it alone: a swap
made afterwards shows on the site and in later episodes, and reaches this
one only if it is approved again. Both commands, and `claims`, also bring
the whole board (seymour/claims.json in the archive) to
build/seymour/claims.json, which tools/site.py and `eyeanim.py --export`
read.

Approval is where the episode number is minted (AGE-112). A review render
carries none, so a guest who never approves leaves no hole: the next
number is one more than the highest on a staged episode in the archive or
an approved one here; `--number N` overrides that when plans changed, and
a number on another staged episode is refused. The render is then redone
with the number on the title card, in the mp3's tag, on the art and in
the notes (`episode.py run --from cards`, unless `--no-render` says that
was done), the approval goes into episode.json with every deliverable's
hash and each guest's approval and its hash, and the release date is set
for the plan. `stage` checks the same records once more before anything
reaches the media host.

One recording in parts (AGE-164, AGE-168). An episode that has parts is never
approved itself: asked to, `approve` refuses, names the parts, and says when
each would go out, a week apart from the `--release` given, with the command
for each. Each part is approved as the episode it is, one `approve` to a part,
and before anything is written it says where the part stands: the proof's
verdict, and every part's date (approved, given now, or proposed for a part
with none, which is said and recorded nowhere). A part is cleared by more
than another episode is: its slice proof, worked out again and held to the
one its review round carried (split.gate); the guest's signature, which is
over the review record on this machine and, where it stands on their approval
of the whole recording, cites that approval by key and hash (stage.cited);
and its place among the parts, since a part is never released before the
part ahead of it and numbers follow the order of release (split.sequence,
`out_of_order`). The number is minted as any episode's is, so another episode
approved between two parts takes the number between them. A part needs
`--release` the first time; approved again without one, it keeps its date.
The record (`approved`) carries `"split": {"of", "part", "parts", "round",
"verdict", "checked"}`, and each guest's entry `"cites"`, the approval of the
whole recording theirs stands on ({"slug", "round", "approval", "sha256"}),
when it stands on one. A part's guests are its recording's as well as its own
(stage.guest_ids), and every one of them is in the record.

`approve` reads the archive as it is when it runs. What an earlier `approve`
recorded is not held against it: a guest who has signed a new round since is
read afresh, and the record is written again from what is found.
"""

import argparse
import datetime as dt
import os
import pathlib
import subprocess
import sys

from eplib import EPISODES, ROOT, die, ep_dir, hms, load_json, moments_in, out_to_src, said_around, save_json
from stage import (
    boto,
    cited,
    connect,
    get_json,
    guest_ids,
    guests_of,
    hosts_of,
    review_record,
    round_edit,
    unapproved,
    unnamed,
)

TOOLS = pathlib.Path(__file__).resolve().parent
BOARD = ROOT / "build" / "seymour" / "claims.json"  # the claims as the workstation last saw them (eyeanim.CLAIMS)
BOARD_KEY = "seymour/claims.json"  # where the engine mirrors them (engine/seymour.py)


def minted(s3, bucket, when=None):
    """Every number on a staged episode in the archive, with its slug; and into `when`, when one is given,
    the date each goes out."""
    nums = {}
    pages = s3.get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix="episodes/", Delimiter="/")
    for page in pages:
        for cp in page.get("CommonPrefixes", []):
            slug = cp["Prefix"][len("episodes/") :].rstrip("/")
            r, _ = get_json(s3, bucket, f"episodes/{slug}/out/release.json")
            n = ((r or {}).get("episode") or {}).get("number")
            if n not in (None, ""):
                nums[int(n)] = slug
                if when is not None:
                    when[int(n)] = (r.get("episode") or {}).get("release")
    return nums


def local_numbers(when=None):
    """Every number on an episode approved on this workstation, staged yet or not; and into `when`, when
    one is given, the date each goes out."""
    nums = {}
    for p in sorted(EPISODES.glob("*/episode.json")):
        c = load_json(p)
        if c.get("approved") and c.get("number") not in (None, ""):
            nums[int(c["number"])] = c.get("slug") or p.parent.name
            if when is not None:
                when[int(c["number"])] = c["approved"].get("release") or c.get("release")
    return nums


def out_of_order(cfg, n, release, taken, when, but=()):
    """Why a part that would be episode `n` on `release` breaks the rule that numbers follow the order of
    release, by the other episodes that have a number and a date (`taken`, `when`); none when it does not.
    The parts of its own recording (`but`) are split.sequence's to answer for. Held for a part of a split
    only: its number is minted when its own `approve` is run, which may be weeks after the part ahead, with
    another episode numbered in between."""
    try:
        mine = dt.date.fromisoformat(str(release))
    except ValueError:
        return []
    why = []
    for m in sorted(taken):
        if m == n or taken[m] == cfg["slug"] or taken[m] in but:
            continue
        try:
            theirs = dt.date.fromisoformat(str(when.get(m)))
        except ValueError:
            continue
        if (m < n and theirs > mine) or (m > n and theirs < mine):
            why.append(
                f"episode {m} ({taken[m]}) goes out on {theirs}, {'after' if m < n else 'before'} {mine}, and this "
                f"part would be episode {n}: numbers follow the order of release. Give the part another date, or "
                "say which number it takes with --number"
            )
    return why


def choose_number(cfg, taken, wanted=None):
    """The episode's number: the one asked for, else the one it has, else the next free one. One
    that another episode holds is refused, whichever way it was asked."""
    slug = cfg["slug"]
    n = wanted if wanted not in (None, "") else cfg.get("number")
    if n in (None, ""):
        return max(taken, default=-1) + 1
    n = int(n)
    other = taken.get(n)
    if other and other != slug:
        die(f"episode {n} is {other}; this is {slug}. --number picks another, or leave it to the next free one")
    return n


def fill_guests(cfg, guests):
    """notes.guests from the office's records: a guest the notes do not name yet is added with the
    name as they want it shown, their line and their link; one the notes name keeps what was written."""
    notes = cfg.setdefault("notes", {})
    have = {g.get("name") for g in notes.get("guests", [])}
    added = []
    for g in guests:
        if g["name"] in have or g["guest"].get("name") in have:
            continue
        entry = {"name": g["name"]}
        if g["guest"].get("bio"):
            entry["who"] = g["guest"]["bio"]
        if g["guest"].get("link"):
            entry["href"] = g["guest"]["link"]
        notes.setdefault("guests", []).append(entry)
        added.append(g["name"])
    return added


def claim_of(guests):
    """The episode's Seymour from the office's records: the claim of the first guest named who holds one, as
    {"kind", "name", "owner": {"id", "name"}}; None when no guest of the episode holds one. A guest's claim.json
    is what they hold today (a swap rewrites it, a release empties it); a guest with none on file but a pick in
    their signed approval gets that one."""
    for g in guests:
        c = g.get("claim")
        if c is None:
            c = (g.get("approval") or {}).get("seymour")
        if c and c.get("kind") in ("pose", "chain") and c.get("name"):
            return {"kind": c["kind"], "name": c["name"], "owner": {"id": g["id"], "name": g["name"]}}
    return None


def fill_claim(cfg, guests):
    """episode.json's "seymour" brought up to the office's records. Returns (changed, a line to print)."""
    had, now = cfg.get("seymour"), claim_of(guests)
    if not guests or had == now:  # the hosts' own episode has no record to read: what episode.json says stands
        return False, None
    if now:
        cfg["seymour"] = now
        return True, f"seymour: the {now['kind']} {now['name']}, {now['owner']['name']}'s" + (
            f" (was the {had.get('kind')} {had.get('name')})" if had else ""
        )
    del cfg["seymour"]
    return True, f"seymour: none now (was the {had.get('kind')} {had.get('name')})"


def fetch_board(s3, bucket, path=None):
    """The whole board of claims from the archive to build/seymour/claims.json; the document, or None when the
    engine has mirrored none yet (nothing is written then)."""
    doc, _ = get_json(s3, bucket, BOARD_KEY)
    if doc is not None:
        save_json(path or BOARD, doc)
    return doc


def seed_removals(d, guests):
    """The cuts a guest confirmed in review, into removals.json as the phrases cut.py takes; one
    that is there already is left alone."""
    path = d / "removals.json"
    rems = load_json(path) if path.exists() else []
    have = {r.get("phrase") for r in rems if r.get("phrase")}
    added = []
    for g in guests:
        for rnd in (g["notes"] or {}).get("rounds") or []:
            for note in rnd.get("notes") or []:
                cut = note.get("remove") or {}
                phrase = cut.get("phrase")
                if not phrase or not note.get("confirmed") or phrase in have:
                    continue
                entry = {
                    "phrase": phrase,
                    "why": f"{g['name']}, review round {rnd.get('n')}: {(note.get('text') or '')[:120]}",
                }
                if cut.get("near") is not None:
                    entry["near"] = cut["near"]
                rems.append(entry)
                have.add(phrase)
                added.append(phrase)
    if added:
        save_json(path, rems)
    return added


def vetoed_clips(d, guests):
    """The clips that stand and the titles of those a guest vetoed; nothing changed. A veto names the
    clip as the review's release.json does: its file, its slug, its title or its index."""
    path = d / "clips.json"
    if not path.exists():
        return [], []
    clips = load_json(path)
    vetoed = set()
    for g in guests:
        for v in ((g["approval"] or {}).get("clips") or {}).get("vetoed") or []:
            vetoed.add(str(v))
    if not vetoed:
        return clips, []
    keep, dropped = [], []
    for i, c in enumerate(clips, 1):
        slug = c.get("slug") or f"clip-{i:02d}"
        names = {str(i), slug, f"{i:02d}-{slug}", f"clips/{i:02d}-{slug}.mp4", c.get("title") or ""}
        if names & vetoed:
            dropped.append(c.get("title") or slug)
        else:
            keep.append(c)
    return keep, dropped


def drop_vetoed(d, guests):
    """A clip the guest vetoed is dropped from clips.json, not re-cut, and every rendered clip
    goes with it so the render that follows has only the clips that stand."""
    keep, dropped = vetoed_clips(d, guests)
    if dropped:
        save_json(d / "clips.json", keep)
        for p in (d / "out" / "clips").glob("*"):
            if p.is_file():
                p.unlink()
    return dropped


def note_moments(d, guests):
    """Where each note of the newest round with notes points, as lines to print: every moment the
    note carries or names in its words is a time in the render the guest watched, and here it is
    the second of the recording heard then, with what was said around it. That is what an edit is
    written from (removals.json takes a phrase near a second, or two seconds), and the office finds
    the words for one cut a note at most; a guest who lists four changes in one note gets all four
    here. Nothing without the edit that round was made from (rounds/<n>.json, kept by `review`)."""
    words_p = d / "transcript" / "words.json"
    words = load_json(words_p)["words"] if words_p.exists() else []
    lines = []
    for g in guests:
        rounds = [r for r in (g["notes"] or {}).get("rounds") or [] if r.get("notes")]
        if not rounds or not words:
            continue
        rnd = max(rounds, key=lambda r: r.get("n") or 0)
        edit = round_edit(d, rnd.get("n"))
        for k, note in enumerate(rnd["notes"], 1):
            text = " ".join((note.get("text") or "").split())
            ts = ([note["t"]] if note.get("t") is not None else []) + moments_in(text)
            ts = [t for i, t in enumerate(ts) if t not in ts[:i]]
            if not ts:
                continue
            lines.append(f"{g['name']}, round {rnd.get('n')}, note {k}: {text[:100]}{'…' if len(text) > 100 else ''}")
            if edit is None:
                lines.append(
                    f"  names {', '.join(hms(t, frac=False) for t in ts)} in the render, but the edit of round "
                    f"{rnd.get('n')} is not on this machine, so not where in the recording that is"
                )
                continue
            for t in ts:
                src = out_to_src(edit, t - edit.get("dialogue_in", 0.0))
                if src is None:
                    continue
                lines.append(f"  {hms(t, frac=False)} in the render is {hms(src)} in the recording:")
                for t0, spk, said in said_around(words, src):
                    lines.append(f"    [{hms(t0)}] {spk}: {said}")
    return lines


def notes_cmd(a, d, cfg, guests):
    if not guests:
        die('episode.json names no guest ("guests": [ids from the engine\'s Guests screen]): nothing to read')
    added = fill_guests(cfg, guests)
    if added:
        save_json(d / "episode.json", cfg)
        print(f"notes.guests: added {', '.join(added)}")
    if cfg.get("approved"):
        changed, line = fill_claim(dict(cfg), guests)
        if changed:
            print(f"{line}: not taken, the episode is approved; `episode.py approve {a.slug}` again would take it")
    else:
        changed, line = fill_claim(cfg, guests)
        if changed:
            save_json(d / "episode.json", cfg)
            print(
                f"{line}. The cards, the art and the clips carry it from the next `episode.py run {a.slug} --from cards`"
            )
    phrases = seed_removals(d, guests)
    for g in guests:
        rounds = (g["notes"] or {}).get("rounds") or []
        n_notes = sum(len(r.get("notes") or []) for r in rounds)
        print(
            f"{g['name']}: {len(rounds)} round(s) of notes, {n_notes} note(s)"
            + (f"; approved round {(g['approval'].get('review') or {}).get('round')}" if g["approval"] else "")
        )
    if phrases:
        print(
            f"removals.json: {len(phrases)} cut(s) added. Re-cut (`episode.py run {a.slug} --from cut`), "
            "then `episode.py review` so the guest sees it"
        )
    else:
        print("removals.json: nothing new")
    for line in note_moments(d, guests):
        print(line)
    return 0


def part_opening(a, d, cfg):
    """What `approve` says of a part before it asks the archive anything or writes anything: the proof's
    verdict, and when every part of the recording goes out, the proposed dates among them. Returns the
    part's release date: the one given, or the one it was approved with before. It stops here when there
    is neither, or when the date is out of order with the parts either side."""
    from split import dates_said, proof, sequence, undated, verdict_line

    part = cfg["split"]
    release = a.release or (cfg.get("approved") or {}).get("release")
    print(f"  part {part['part']} of {part['parts']} of {part['of']}: {verdict_line(proof(d, cfg))}")
    for line in dates_said(d, cfg, release):
        print(f"  {line}")
    stop = undated(d, cfg, a.release)
    if stop:
        die(stop)
    why = sequence(d, cfg, release)
    if why:
        for w in why:
            print(f"  gate: {w}")
        die(f"the order of the parts does not clear {d.name}: nothing written")
    return release


def approved_record(d, cfg, guests, hosts, rel, by, n, waived=None):
    """The approval as it goes into episode.json: who, when, the date and the number, the round, each
    guest's approval by key and hash, every deliverable's hash. For a part of a split recording also the
    proof as it stands now, and on each guest's entry the approval of the whole recording theirs stands on."""
    approved = {
        "by": by,
        "at": dt.datetime.now().isoformat(timespec="seconds"),
        "release": cfg["release"],
        "number": str(n),
        "review": (review_record(d) or {}).get("round"),
        "guests": [
            {
                "id": g["id"],
                "name": g["name"],
                "approval": g["approval_key"],
                "sha256": g["approval_sha256"],
                "at": (g["approval"] or {}).get("at"),
                "round": ((g["approval"] or {}).get("review") or {}).get("round"),
            }
            for g in guests
        ],
        "files": {k: v["sha256"] for k, v in rel["files"].items()},
    }
    if cfg.get("split"):
        from split import proof

        now = proof(d, cfg)
        approved["split"] = {key: now[key] for key in ("of", "part", "parts", "round", "verdict", "checked")}
        for g, entry in zip(guests, approved["guests"]):
            doc = (g["approval"] or {}).get("split") or {}
            if doc.get("shown") == "unchanged" and (doc.get("parent") or {}).get("approval"):
                entry["cites"] = {key: doc["parent"].get(key) for key in ("slug", "round", "approval", "sha256")}
    if cfg.get("seymour"):
        approved["seymour"] = cfg["seymour"]
    if hosts:
        approved["hosts"] = [
            {"host": h.get("host"), "at": h.get("at"), "who": h.get("who")}
            | ({"forced": h["forced"]} if h.get("forced") else {})
            for h in hosts.get("approvals") or []
        ]
    if waived:
        approved["waived"] = waived
    return approved


def approve_cmd(a, d, cfg, guests, s3, buckets, release=None):
    out = d / "out"
    part = cfg.get("split")
    hosts = hosts_of(cfg, s3, buckets["archive"]) if guests else None
    # The archive as it is now: what this run finds is what it records, so a guest's approval that changed
    # since an earlier `approve` (a new round signed) is read afresh and not held against this one.
    why = unapproved(guests, d, cfg, hosts, fresh=True)
    if part:  # the proof again, and what each guest's signature is over and stands on
        from split import gate

        why += unnamed(guests, d, cfg) + gate(d, cfg) + cited(guests, d, cfg, s3, buckets["archive"])
    known = {g["name"] for g in guests} | {g["guest"].get("name") for g in guests}
    for g in (cfg.get("notes") or {}).get("guests") or []:
        if g.get("name") not in known:
            why.append(
                f"{g.get('name')} is in notes.guests with no record in the office: "
                'episode.json "guests" names nobody by that name'
            )
    waived = None
    if why:
        for w in why:
            print(f"  gate: {w}")
        if not a.despite_guests:
            die("the office's records do not clear this episode; --despite-guests waives that, and the record says so")
        waived = why
        print("  waived with --despite-guests")
    for g in guests:
        if g["approval"]:
            print(
                f"  guest: {g['name']} approved round {(g['approval'].get('review') or {}).get('round')} "
                f"at {str(g['approval'].get('at', ''))[:16]}"
            )
    for h in (hosts or {}).get("approvals") or []:
        print(
            f"  host: {h.get('host')} approved round {(hosts or {}).get('round')} at {str(h.get('at', ''))[:16]}"
            + (", and went ahead without the other" if h.get("forced") else "")
        )

    when = {}
    taken = {**local_numbers(when), **minted(s3, buckets["archive"], when)}
    n = choose_number(cfg, taken, a.number)
    had = cfg.get("number")
    cfg["number"] = str(n)
    print(
        f"  episode {n}"
        + (
            f", was {had}"
            if had not in (None, "") and str(had) != str(n)
            else ""
            if had not in (None, "")
            else ", minted" + (f" (taken: {', '.join(str(k) for k in sorted(taken))})" if taken else "")
        )
    )
    if part:
        # Its place among the parts, now that the number is known; and among every other episode, unless a
        # host named the number, which is their word on it.
        from split import family, sequence

        held = sequence(d, cfg, release, n)
        if not a.number:
            held += out_of_order(cfg, n, release, taken, when, but={f.name for _, f, _ in family(d, cfg)})
        if held:
            for w in held:
                print(f"  gate: {w}")
            die(f"the order of the parts does not clear {a.slug}: nothing written")
    added = fill_guests(cfg, guests)
    if added:
        print(f"  notes.guests: added {', '.join(added)}")
    # The guest's Seymour as they hold it today: the render below draws the cards, the art and the clips with it.
    _, line = fill_claim(cfg, guests)
    if line:
        print(f"  {line}")

    def drawn(rel):  # the pose or chain the render in hand was drawn with
        s = (rel.get("episode") or {}).get("seymour") or {}
        return (s.get("kind"), s.get("name"))

    wanted = ((cfg.get("seymour") or {}).get("kind"), (cfg.get("seymour") or {}).get("name"))
    if a.dry_run:
        keep, would_drop = vetoed_clips(d, guests)
        rel = load_json(out / "release.json")
        rendered = (rel.get("episode") or {}).get("number")
        print(f"  clips vetoed: {', '.join(would_drop) if would_drop else 'none'}; {len(keep)} would stand")
        print(f"  render needed: {'yes' if str(rendered) != str(n) or would_drop or drawn(rel) != wanted else 'no'}")
        print("dry run: nothing written, nothing rendered")
        return 0
    dropped = drop_vetoed(d, guests)
    if dropped:
        print(f"  clips vetoed and dropped: {', '.join(dropped)}")
    cfg["release"] = release or a.release or dt.date.today().isoformat()
    save_json(d / "episode.json", cfg)

    rel = load_json(out / "release.json")
    rendered = (rel.get("episode") or {}).get("number")
    if str(rendered) != str(n) or dropped or drawn(rel) != wanted:
        if a.no_render and not dropped:
            if str(rendered) != str(n):
                what = f"number {rendered!r}, not {n}"
            else:
                what = f"another Seymour ({drawn(rel)[1] or 'none'}, not {wanted[1] or 'none'})"
            die(f"the render carries {what}: drop --no-render, or `episode.py run {a.slug} --from cards` first")
        print(f"── the numbered render: episode.py run {a.slug} --from cards", flush=True)
        rc = subprocess.call([str(TOOLS / "episode.py"), "run", a.slug, "--from", "cards"])
        if rc:
            die(f"the render failed ({rc})")
    # The release once more, so the notes carry the guests and the plan counts
    # from the release date; then the hashes are of what will be staged.
    rc = subprocess.call([str(TOOLS / "release.py"), a.slug, "--no-art"])
    if rc:
        die(f"release failed ({rc})")
    rel = load_json(out / "release.json")
    if rel.get("warnings") and not a.despite_warnings:
        for w in rel["warnings"]:
            print(f"  warning: {w}")
        die("the release has warnings: fix the cause, or pass --despite-warnings")
    by = (
        a.by
        or subprocess.run(["git", "config", "user.name"], capture_output=True, text=True).stdout.strip()
        or os.environ.get("USER", "?")
    )
    approved = approved_record(d, cfg, guests, hosts, rel, by, n, waived)
    cfg["approved"] = approved
    save_json(d / "episode.json", cfg)
    who = "; ".join(f"{g['name']} ({g['id']})" for g in guests)
    print(
        f"approved by {by}, release {cfg['release']}, episode {n}, {len(rel['files'])} files recorded"
        + (f", with the approval of {who}" if guests and not waived else "")
        + (" (guest records waived)" if waived else ""),
        flush=True,
    )
    # release.json carries the approval too, as it always has.
    return subprocess.call([str(TOOLS / "release.py"), a.slug, "--no-art"])


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    nt = sub.add_parser("notes", help="the guest's confirmed cuts into removals.json; name, line, link into the notes")
    nt.add_argument("slug")
    sub.add_parser("claims", help="who holds which of Seymour's poses and chains, from the archive, for the site")
    ok = sub.add_parser("approve", help="the guests' approvals, the episode number, the numbered render, the record")
    ok.add_argument("slug")
    ok.add_argument(
        "--release",
        help="YYYY-MM-DD the episode goes out; default today. A part of a split recording has no default",
    )
    ok.add_argument("--by", help="who approved it; default the git user")
    ok.add_argument("--number", help="this number rather than the next free one, when plans changed")
    ok.add_argument(
        "--no-render",
        action="store_true",
        help="the render already carries the number; do not run cards, assemble, clips and release",
    )
    ok.add_argument("--despite-warnings", action="store_true", help="approve although the release has warnings")
    ok.add_argument(
        "--despite-guests",
        action="store_true",
        help="approve although a guest's record does not clear it; the record says so",
    )
    ok.add_argument(
        "--dry-run",
        action="store_true",
        help="the gate, the number, the clips that would go; nothing written, nothing rendered",
    )
    a = ap.parse_args()
    sys.stdout.reconfigure(line_buffering=True)
    boto3 = boto(__file__)
    if a.cmd == "claims":
        s3, buckets = connect(boto3, media=False)
        doc = fetch_board(s3, buckets["archive"])
        if doc is None:
            print(f"no {BOARD_KEY} in the archive yet: nobody has claimed a pose or a chain")
            return 0
        for cl in doc.get("claims") or []:
            print(f"  {cl.get('kind'):<5} {cl.get('name'):<14} {cl.get('owner')}  since {str(cl.get('at') or '')[:10]}")
        print(
            f"{BOARD.relative_to(ROOT)}: {len(doc.get('claims') or [])} claimed; `tools/site.py` puts the names on the site"
        )
        return 0
    d = ep_dir(a.slug)
    cfg = load_json(d / "episode.json")
    release = None
    if a.cmd == "approve":
        if cfg.get("parts"):  # the record of what was reviewed: its parts are approved, it never is
            from split import refuse_whole

            refuse_whole(d, cfg, "approve", a.release)
        if not (d / "out" / "release.json").exists():
            die("no out/release.json: run the pipeline first")
        if cfg.get("split"):  # before the archive is asked anything
            release = part_opening(a, d, cfg)
    s3, buckets = connect(boto3, a.slug, media=False)
    guests = guests_of(cfg, s3, buckets["archive"], guest_ids(d, cfg))  # a part's are its recording's too
    fetch_board(s3, buckets["archive"])
    if a.cmd == "notes":
        return notes_cmd(a, d, cfg, guests)
    return approve_cmd(a, d, cfg, guests, s3, buckets, release)


if __name__ == "__main__":
    sys.exit(main())
