"""
The review (AGE-111): the guest watches the episode and the clips before
anyone else, says what should change, and approves what may go out. Nothing
is published before that: the pipeline refuses (tools/office.py, stage.py).

A review is a guest's and an episode's (AGE-166): the ledger's
episode_review table holds the round in hand of each episode a guest has to
watch, and everything here that means "the review" takes the guest and the
episode's slug. So the parts of one recording (ep11-1, ep11-2) are under
review side by side, and so is a second episode with a guest who came back;
approving one leaves the others as they were. The office shows the one
review when a guest has one, and lists them when there are more.

What the pipeline writes for this module (`episode.py review`, stage.py
--review): the render as it stands under `episodes/<slug>/review/`, and the
round's record at `guests/<id>/episodes/<slug>/review.json`, which `fetch`
reads into the ledger whenever the guest or a host looks, and the worker
every few minutes without anyone looking (`guests.rounds`): a round nobody
has been told of is said once, by mail to the guest ("ready to watch", with
the link), by a note to the hosts with their own page, and on the guest's
issue (the job `round`). The files reach the guest
through signed links the archive client mints (archive.presign), good for
an hour, so the bucket stays private and no byte passes through here.
The one exception is the captions: the round's `captions.srt`, the file
YouTube gets, is read from the archive and served from this host as WebVTT
(`/review/captions.vtt`), a track on the player that is on by default,
because Safari takes no track from another origin.

What this module writes for the pipeline, under
`guests/<id>/episodes/<slug>/`: `notes.json`, every note of every round of
that episode with the moment it is about where there is one; `approval.json`,
the approval with its signature's record; and `approval.html`, the signed
copy with the image in it, which goes to the guest by mail as well. The hosts
hear of each note as it is made, and of the approval, by mail and on the
guest's issue (linear.py's jobs `noted` and `approved`, the label
`episode-approved`).

Before AGE-166 there was one of each to a guest, straight under
`guests/<id>/` (`review.json`, `notes.json`, `approval.json`,
`approval.html`), and a newer one replaced the older. Those files are still
read where an episode has none under its own folder, and never written again:
an approval made then is the bytes `episode.py approve` hashed, and stays
where it was for the arrival's check. `carry` copies them, byte for byte, to
the folder of the episode each is about (`engine.py reviews --carry`).

The second signature is made and kept the way the release's is (release.py):
a PNG from the pad, the name as typed, the address the code verified, the
time, the IP and the device, and the hash of what was signed, here the
review record's, so an approval is of one round and of no other. A newer
round asks to be approved again.

Above the approval, under the clips, the guest is offered a Seymour of their
own (seymour.py, AGE-159): one of the eye's poses or chains, theirs for
good. It is never required. What they hold when they sign goes into the
approval's record as "seymour"; what they hold today is `claim.json`, which
is the one the pipeline draws their episode with.

A recording that goes out in several parts is one thing to its guest
(parts.py, AGE-167): each part is a review of its own here, with its own
round, notes and hosts' approvals, but the guest is told of none of them by
this module, lists none of them one by one (`listed`), and approves them
together on the page parts.py makes, once a host has sent it. What this module
knows of that is one key: a review record that has "split" is a part.
"""

import base64
import datetime as dt
import hashlib
import json
import os
import re
import urllib.parse

import archive
import idea
import ledger
import linear
import mail
import release
import seymour
from pages import esc, go, link, section, table, when

LINK_TTL = 3600  # a signed link's life
REFRESH = 60  # seconds before the office looks in the archive again for a new round
NOTE_MAX = 2000
WANT = ("episode.mp4", "episode.mp3", "thumbnail.png", "episode-art.png")
CUT_WINDOW = 240  # seconds of transcript either side of a note's moment that the model reads
SLUG = re.compile(r"[a-z0-9][a-z0-9-]{0,60}")  # an episode's slug, as the arrival knows one (arrive.SLUG)
GUEST = re.compile(r"[0-9a-f]{8}")

CUT_SYSTEM = """You help edit an episode of a podcast. You are given a guest's review note and the episode's transcript, with
speakers and times. Decide whether the note asks for words to be removed from the episode. If it does, find the
passage of the transcript the note means and answer with JSON only:
{"cut": true, "phrase": "<the passage, copied from the transcript word for word with its punctuation, as one
contiguous run; whole sentences where you can; long enough to occur only once>", "why": "<a few words on what it is>"}
If the note does not ask for a removal, or the passage cannot be found, answer {"cut": false}.
Never invent, shorten or paraphrase the words: the phrase must appear in the transcript exactly as you give it.
No prose around the JSON, no code fences."""

NOTES_MAIL = """Hello,

{name} left a note on round {round} of "{title}" through {host}:

{notes}

It is on the issue as well, and in the archive at guests/{gid}/episodes/{slug}/notes.json;
`episode.py notes {slug}` brings the confirmed cuts in."""

APPROVAL_MAIL = """Hello {first},

You approved "{title}", round {round}, on {when}, through {host}. {clips}

The copy attached is your record of it: what you approved, your signature, and what was recorded with it. The same
copy is in AgentSee's archive. James and Abrar now have what they need to put the episode out, and the published
episode carries the number they give it."""


class ReviewError(Exception):
    pass


def office():
    return os.environ.get("ENGINE_GUEST_HOST") or (ledger.CONFIG.get("guest") or {}).get("host", "see.agentsee.work")


def archive_origin():
    """Where the signed links point, for the page's content security policy; none without the credential."""
    try:
        return archive.Client().endpoint
    except archive.ArchiveError:
        return None


def mmss(t):
    t = int(round(t or 0))
    h, m, s = t // 3600, t // 60 % 60, t % 60
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def parse_t(s):
    """A moment typed as m:ss, h:mm:ss or seconds; None for nothing."""
    s = (s or "").strip()
    if not s:
        return None
    if re.fullmatch(r"\d+(\.\d+)?", s):
        return float(s)
    m = re.fullmatch(r"(?:(\d+):)?(\d{1,2}):(\d{2})(?:\.(\d+))?", s)
    if not m:
        raise ReviewError("A moment is m:ss, like 12:34, or seconds")
    h, mi, se, frac = m.groups()
    return int(h or 0) * 3600 + int(mi) * 60 + int(se) + (float("0." + frac) if frac else 0.0)


def _age(iso):
    t = dt.datetime.fromisoformat(iso)
    if t.tzinfo is None:
        t = t.replace(tzinfo=ledger.ZONE)
    return (dt.datetime.now(ledger.ZONE) - t).total_seconds()


# ─── where the records are ───────────────────────────────────────────────────
def key(gid, slug, name):
    """A guest's record of one episode in the archive: review.json, notes.json, approval.json, approval.html."""
    return f"guests/{gid}/episodes/{slug}/{name}"


def old_key(gid, name):
    """The same record where it sat before AGE-166, one to a guest: read where an episode's folder has none."""
    return f"guests/{gid}/{name}"


# ─── the reviews, by guest and episode ───────────────────────────────────────
def _order(row):
    """Slugs in the order people count them: ep9 before ep11, ep11 before its parts ep11-1 and ep11-2."""
    return [int(x) if x.isdigit() else x for x in re.split(r"(\d+)", row["slug"])]


def current(c, gid, slug):
    """The round in hand of one episode for one guest, or None."""
    return c.execute("SELECT * FROM episode_review WHERE guest=? AND slug=?", (gid, slug)).fetchone()


def of_guest(c, gid):
    """Every review of a guest's, one to an episode, in the episodes' order."""
    return sorted(c.execute("SELECT * FROM episode_review WHERE guest=?", (gid,)).fetchall(), key=_order)


def of_episode(c, slug):
    """Every guest's review of one episode, the guest longest in the ledger first."""
    return c.execute(
        "SELECT r.* FROM episode_review r JOIN guest g ON g.id = r.guest WHERE r.slug=? ORDER BY g.created_at, g.id",
        (slug,),
    ).fetchall()


def the_one(c, gid, slug=None, rows=None):
    """The review a request means: the one of the episode it names, or the guest's only one when it names none
    (a link from before a guest could have two, a form on a page made then). None when it names one that is
    not theirs, or names none and there are several to choose from. `rows` are the reviews to choose among
    when they are not all of the guest's (the ones a guest is shown, `listed`)."""
    if rows is None:
        rows = [current(c, gid, str(slug))] if slug else of_guest(c, gid)
    if slug:
        return next((r for r in rows if r and r["slug"] == str(slug)), None)
    return rows[0] if len(rows) == 1 else None


def part_of(row):
    """The recording a review was last seen as a part of, as the ledger remembers it (episode_review.part_of,
    which `fetch` writes and never clears); None for a review that never was a part. An empty string is a
    part whose record never said of what."""
    return row["part_of"] if "part_of" in row.keys() else None


def is_part(row):
    """Whether a review is of one part of a recording going out in parts: its record says so with "split",
    the proof `episode.py review` writes for a part and for nothing else (tools/split.py), or the ledger
    remembers that an earlier record of it did (`part_of`). Whatever is under that key, the review is held
    from its guest until a host sends the parts (parts.py); and a slug once seen as a part stays one, so a
    later round whose record has lost the proof is held too, and never announced as an ordinary round."""
    return json.loads(row["record"]).get("split") is not None or part_of(row) is not None


def listed(c, gid):
    """The guest's reviews as the guest is shown them, one to an episode: all of them, unless a recording of
    theirs is going out in parts. Then the parts are not among them (they are one page, parts.py's, and
    nothing at all until a host has sent it), and neither is the whole recording once its guest has been
    sent the parts. A host is shown every review (`of_guest`)."""
    rows = of_guest(c, gid)
    if not any(is_part(r) for r in rows):
        return rows
    import parts  # it builds on this module

    return parts.listed(c, gid, rows)


def waiting(c, gid):
    """The guest's reviews whose round in hand they have not approved: what is theirs to look at."""
    return [r for r in listed(c, gid) if not approval(c, gid, r)]


def address(c, gid, slug=None, host=False, anchor=None):
    """Where a review is: on the office, or on the engine for a host. The episode is named only when the guest
    has more than one, so a guest with one keeps the address they have always had, and an address without
    one goes on working: it shows the one, or the list."""
    url = f"/guests/{gid}/review" if host else "/review"
    if slug and len(of_guest(c, gid) if host else listed(c, gid)) > 1:
        url += "?" + urllib.parse.urlencode({"e": slug})
    return url + (f"#{anchor}" if anchor else "")


# ─── the rounds, from the archive ────────────────────────────────────────────
def in_archive(client, gid):
    """The review records the archive holds for a guest, by slug: one in each episode's folder under
    `guests/<id>/episodes/`, and the one at `guests/<id>/review.json` from before AGE-166, which counts for
    the episode it names when that episode's folder has none, or an earlier round (a workstation that has
    not pulled yet writes there)."""
    docs = {}
    prefix = f"guests/{gid}/episodes/"
    folders, _ = client.list(prefix)
    for folder in sorted(folders):
        slug = folder[len(prefix) :].rstrip("/")
        if not SLUG.fullmatch(slug):
            continue
        doc = client.get_json(key(gid, slug, "review.json"))  # a folder may hold notes or an approval alone
        if doc and str(doc.get("slug") or "") == slug:
            docs[slug] = doc
    old = client.get_json(old_key(gid, "review.json"))
    if old and SLUG.fullmatch(str(old.get("slug") or "")):
        slug = str(old["slug"])
        if slug not in docs or int(old.get("round") or 0) > int(docs[slug].get("round") or 0):
            docs[slug] = old
    return docs


def fetch(c, g, client=None, force=True, strict=False):
    """The guest's review records and each round's release.json from the archive into the ledger (`in_archive`
    says where they are): the guest's reviews as the ledger then has them, none while there is nothing. A
    look inside REFRESH seconds of the last is skipped unless forced; an archive failure is an event and
    the ledger's copy stands. `strict` raises the failure instead, for the worker's pass, which stops at
    the first and says so once. A review the archive no longer names stays in the ledger as it was."""
    gid = g["id"]
    rows = of_guest(c, gid)
    if rows and not force and min(_age(r["fetched_at"]) for r in rows) < REFRESH:
        return rows
    try:
        client = client or archive.Client()
        docs = in_archive(client, gid)
        rels = {slug: client.get_json(f"episodes/{slug}/review/release.json") for slug in docs}
    except archive.ArchiveError as e:
        if strict:
            raise
        ledger.event(c, "review:fetch:failed", "engine", detail=str(e)[:300], guest=gid)
        return rows
    now = ledger.now()
    for slug, doc in docs.items():
        row, rel = current(c, gid, slug), rels[slug]
        rnd, rec = int(doc.get("round") or 0), json.dumps(doc, sort_keys=True)
        release_json = json.dumps(rel) if rel else (row["release"] if row else None)
        # A part is remembered as one: what its record says it is a part of, kept when a later record says
        # nothing (COALESCE), so the hold does not rest on the round in hand alone.
        proof = doc.get("split")
        of = None if proof is None else str(proof.get("of") or "") if isinstance(proof, dict) else ""
        if row and (row["round"], row["record"]) == (rnd, rec):
            c.execute(
                "UPDATE episode_review SET fetched_at=?, release=?, part_of=COALESCE(?, part_of) "
                "WHERE guest=? AND slug=?",
                (now, release_json, of, gid, slug),
            )
            continue
        c.execute(
            "INSERT INTO episode_review (guest, slug, round, record, release, seen_at, fetched_at, part_of) "
            "VALUES (?,?,?,?,?,?,?,?) ON CONFLICT(guest, slug) DO UPDATE SET round=excluded.round, "
            "record=excluded.record, release=excluded.release, seen_at=excluded.seen_at, "
            "fetched_at=excluded.fetched_at, part_of=COALESCE(excluded.part_of, part_of)",
            (gid, slug, rnd, rec, release_json, now, now, of),
        )
        ledger.event(
            c,
            "review:round",
            "engine",
            detail={"slug": slug, "round": rnd, "changed": doc.get("changed") or []},
            guest=gid,
        )
        if c.execute("SELECT 1 FROM split_turn WHERE guest=? AND parent=? LIMIT 1", (gid, slug)).fetchone():
            import parts  # it builds on this module

            parts.whole_moved(c, gid, slug, rnd)  # a new round of a recording whose parts were sent
    return of_guest(c, gid)


# ─── the records from before, carried over ───────────────────────────────────
def _carry(client, src, dest, data, ctype, dry_run, what=""):
    """One record to its episode's folder, unless that folder has one: (what was done, the line to print)."""
    there = client.get_bytes(dest)
    if there == data:
        done = "there"
    elif there is not None:
        done = "left"
    else:
        done = "copied"
        if not dry_run:
            client.put_bytes(dest, data, ctype)
    said = {
        "there": "already there, the same bytes",
        "left": "left alone: the episode's folder holds another, which stands",
        "copied": ("would be copied" if dry_run else "copied") + (f" ({what})" if what else ""),
    }[done]
    return done, f"  {src} -> {dest}: {said}"


def carry(c, client=None, dry_run=False, who="engine"):
    """The records from before AGE-166, one to a guest under `guests/<id>/`, copied to the folder of the
    episode each is about (`engine.py reviews --carry`). A copy, byte for byte: an approval's hash is of its
    bytes, and the old file stays where it was, since an episode approved before this names it there. A
    folder that already holds the record is left as it is, so a second run changes nothing, and a newer
    record is never written over. `review.json` and `approval.json` say which episode they are of;
    `approval.html` goes with the approval it is the signed copy of (it carries the same hash);
    `notes.json` held every episode's rounds and is divided by episode. Returns (lines to print, counts)."""
    client = client or archive.Client()
    lines, n = [], {"copied": 0, "there": 0, "left": 0}

    def one(*a, **kw):
        done, line = _carry(client, *a, dry_run=dry_run, **kw)
        n[done] += 1
        lines.append(line)

    folders, _ = client.list("guests/")
    for folder in sorted(folders):
        gid = folder[len("guests/") :].rstrip("/")
        if not GUEST.fullmatch(gid):
            continue
        for name in ("review.json", "approval.json", "notes.json"):
            src = old_key(gid, name)
            data = client.get_bytes(src)
            if data is None:
                continue
            try:
                doc = json.loads(data)
            except ValueError:
                lines.append(f"  {src}: not JSON, left where it is")
                continue
            if name == "notes.json":  # every episode's rounds in one file: each episode gets its own
                slugs = sorted({str(r.get("slug") or "") for r in doc.get("rounds") or []})
                for slug in slugs:
                    if not SLUG.fullmatch(slug):
                        continue
                    rounds = [r for r in doc["rounds"] if r.get("slug") == slug]
                    part = json.dumps({"guest": gid, "slug": slug, "rounds": rounds}, indent=1).encode("utf-8")
                    dest = key(gid, slug, name)
                    if client.get_bytes(dest) is None:
                        one(src, dest, part, "application/json", what=f"{len(rounds)} round(s) of notes")
                    else:  # the engine writes this one afresh at every note, so one that is there is newer
                        n["there"] += 1
                        lines.append(f"  {src} -> {dest}: already there")
                continue
            about = (doc.get("review") or {}) if name == "approval.json" else doc  # an approval names its review
            slug = str(about.get("slug") or "")
            if not SLUG.fullmatch(slug):
                lines.append(f"  {src}: names no episode, left where it is")
                continue
            one(src, key(gid, slug, name), data, "application/json", what=f"round {about.get('round')}")
            if name == "approval.json":
                src, page = old_key(gid, "approval.html"), client.get_bytes(old_key(gid, "approval.html"))
                signed = str((doc.get("signature") or {}).get("sha256") or "")
                if page is None:
                    continue
                if not signed or signed.encode() not in page:
                    lines.append(f"  {src}: not the signed copy of that approval, left where it is")
                    continue
                one(src, key(gid, slug, "approval.html"), page, "text/html; charset=utf-8", what="the signed copy")
    if n["copied"] and not dry_run:
        ledger.event(c, "review:carried", who, detail=n)
    return lines, n


# ─── the worker's look ───────────────────────────────────────────────────────
# `episode.py review <slug>` only writes to the archive, so the worker looks there for each guest's rounds every
# few minutes (guests.rounds, which owns the mail): each round reaches the ledger, the guest is written to and
# the hosts are told, without anyone opening a page first.
LAST = {}  # the last pass in this process, for Health
RECENT = dt.timedelta(days=14)  # a round first seen longer ago than this is not announced: it is no news
TRIES = 3  # a mail that fails this often for one round is left to the hosts; Health shows the failure


def every():
    return dt.timedelta(minutes=float((ledger.CONFIG.get("review") or {}).get("every_minutes", 5)))


def due():
    if not LAST.get("at"):
        return True
    return dt.datetime.now(dt.timezone.utc) - dt.datetime.fromisoformat(LAST["at"]) >= every()


def remember(found):
    LAST.clear()
    LAST.update(found)


def ready_kind(row):
    """The mail's kind in the ledger's record for one round of one episode, so it is sent once."""
    return f"round:{row['slug']}:{row['round']}"


def health(c):
    if not LAST.get("at"):
        return f"not looked yet in this process; the worker looks every {every().seconds // 60} minutes"
    if LAST.get("error"):
        return f'{esc(when(LAST["at"]))} <span class="error">{esc(LAST["error"])}</span>'
    n, told = LAST.get("rounds", 0), LAST.get("told") or []
    text = f"last looked {esc(when(LAST['at']))}: {n} round{'s' if n != 1 else ''} waiting on approvals"
    return text + (f"; wrote to {esc(', '.join(told))}" if told else "")


def record(row):
    return json.loads(row["record"])


def release_of(row):
    return json.loads(row["release"]) if row["release"] else {}


def title_of(row):
    return record(row).get("title") or (release_of(row).get("episode") or {}).get("title") or row["slug"]


def clips_of(row):
    """The clips as the review's release.json names them (index, slug, title,
    file), which is how a veto names one for the pipeline; the poster beside
    each where the round has it."""
    files = record(row).get("files") or {}
    out = []
    for i, clip in enumerate(release_of(row).get("clips") or [], 1):
        slug = clip.get("slug") or f"clip-{i:02d}"
        f = clip.get("file") or f"clips/{i:02d}-{slug}.mp4"
        poster = f[:-4] + ".png" if f.endswith(".mp4") else None
        out.append(
            {
                "index": clip.get("index") or i,
                "slug": slug,
                "title": clip.get("title") or f"Clip {i}",
                "file": f,
                "poster": poster if poster in files else None,
            }
        )
    return out


def links(row, names, client=None):
    """Signed links for the named files of the round, good for LINK_TTL; none without the credential."""
    try:
        client = client or archive.Client()
    except archive.ArchiveError:
        return {}
    files = record(row).get("files") or {}
    return {n: client.url(f"episodes/{row['slug']}/review/{n}", LINK_TTL) for n in names if n in files}


# ─── notes ───────────────────────────────────────────────────────────────────
def notes(c, gid, slug=None, rnd=None):
    if slug is None:
        return c.execute("SELECT * FROM review_note WHERE guest=? ORDER BY id", (gid,)).fetchall()
    return c.execute(
        "SELECT * FROM review_note WHERE guest=? AND slug=? AND round=? ORDER BY id", (gid, slug, rnd)
    ).fetchall()


def add_note(c, g, slug, text, at_text, env=None, client=None, by=None):
    """A note on the round in hand of one episode (`slug`; None means the
    guest's only one), sent as it is made: kept, read for a cut, mirrored to
    the archive, the hosts told by mail when it is the guest's. `by` is a
    host's name when a host leaves it from the engine; the guest's notes
    carry none. Returns what the issue's job needs (guests.tell)."""
    row = the_one(c, g["id"], slug)
    if not row:
        raise ReviewError("Say which episode the note is about" if of_guest(c, g["id"]) else "Nothing to note yet")
    text = "\n".join(" ".join(ln.split()) for ln in (text or "").strip().splitlines()).strip()[:NOTE_MAX]
    if len(text) < 2:
        raise ReviewError("Write the note first")
    t = parse_t(at_text)
    at = ledger.now()
    c.execute(
        "INSERT INTO review_note (guest, slug, round, t, text, at, sent_at, author) VALUES (?,?,?,?,?,?,?,?)",
        (g["id"], row["slug"], row["round"], t, text, at, at, by),
    )
    nid = c.execute("SELECT last_insert_rowid()").fetchone()[0]
    ledger.event(
        c,
        "host:noted" if by else "guest:noted",
        by or g["address"],
        detail={"slug": row["slug"], "round": row["round"], "t": t, "text": text[:200]},
        guest=g["id"],
    )
    cut = find_cut(c, g, row, text, t, os.environ if env is None else env, client, who="host" if by else "guest")
    if cut and cut.get("phrase"):
        c.execute(
            "UPDATE review_note SET remove=? WHERE id=?",
            (json.dumps({"phrase": cut["phrase"], "why": cut.get("why")}), nid),
        )
    mirror_notes(c, g, row["slug"], client)
    title = title_of(row)
    mailed = False
    if not by:
        line = f"- {'at ' + mmss(t) + ': ' if t is not None else ''}{text}"
        if cut and cut.get("phrase"):
            line += f'\n\nThey asked for a cut. The words found in the transcript, awaiting their confirmation: "{cut["phrase"]}"'
        elif cut:
            line += "\n\nThey asked for a cut, but the words could not be found in the transcript; read the note."
        body = NOTES_MAIL.format(
            name=g["name"], round=row["round"], title=title, host=office(), notes=line, gid=g["id"], slug=row["slug"]
        )
        mailed = _mail_hosts(c, g, f"{g['name']}'s note on round {row['round']} of {title}", body)
    return {
        "slug": row["slug"],
        "round": row["round"],
        "title": title,
        "count": 1,
        "notes": [{"t": t, "text": text}],
        "cut": (cut or {}).get("phrase"),
        "missed": bool(cut and not cut.get("phrase")),
        "by": by,
        "mailed": mailed,
    }


# ─── a cut, found in the transcript ──────────────────────────────────────────
def tok(w):
    """A word as tools/cut.py compares it: lower case, letters, digits and apostrophes only."""
    return re.sub(r"[^a-z0-9']", "", w.lower())


def transcript_of(row, client=None):
    """The round's transcript: (start, speaker, body) per segment, from the archive; none without it."""
    try:
        doc = (client or archive.Client()).get_json(f"episodes/{row['slug']}/review/transcript.json")
    except archive.ArchiveError:
        return []
    segs = (doc or {}).get("segments") or []
    return [(float(s.get("startTime") or 0), s.get("speaker") or "", s.get("body") or "") for s in segs]


CAPTIONS = "captions.srt"  # the episode's captions as YouTube gets them, in the render's time


def srt_to_vtt(srt):
    """An SRT file as WebVTT, which is what a player's track reads: the header, and a full stop where the SRT's
    times have a comma. The cue numbers stay, as the cues' names."""
    lines = srt.lstrip("﻿").replace("\r\n", "\n").replace("\r", "\n").strip().split("\n")
    return "WEBVTT\n\n" + "\n".join(ln.replace(",", ".") if "-->" in ln else ln for ln in lines) + "\n"


def captions_vtt(row, client=None):
    """The round's captions for the player, as WebVTT bytes; None when the round has none or the archive
    cannot be reached. Served from the office's own address: Safari takes no track from another origin."""
    if not row or CAPTIONS not in (record(row).get("files") or {}):
        return None
    try:
        data = (client or archive.Client()).get_bytes(f"episodes/{row['slug']}/review/{CAPTIONS}")
    except archive.ArchiveError:
        return None
    return srt_to_vtt(data.decode("utf-8", "replace")).encode("utf-8") if data else None


def occurrences(segs, phrase):
    """How many times the phrase's words occur in the transcript, compared the way tools/cut.py compares them."""
    target = [tok(w) for w in phrase.split()]
    target = [w for w in target if w]
    toks = [tok(w) for _, _, body in segs for w in body.split()]
    toks = [w for w in toks if w]
    if not target or len(target) > len(toks):
        return 0
    return sum(1 for i in range(len(toks) - len(target) + 1) if toks[i : i + len(target)] == target)


def find_cut(c, g, row, text, t, env, client=None, who="guest"):
    """What the note asks to remove, as the words of the transcript, found by
    the model and checked here: None when the note is not a cut or the model
    is not set up; {"phrase", "why"} when the words occur in the transcript
    exactly once; {"phrase": None} when the model named words that do not."""
    if not idea.ready(env):
        return None
    segs = transcript_of(row, client)
    if not segs:
        return None
    if t is None:
        shown = segs
    else:
        shown = [s for s in segs if t - CUT_WINDOW <= s[0] <= t + CUT_WINDOW] or segs
    lines = "\n".join(f"[{mmss(s)}] {spk}: {body}" for s, spk, body in shown)
    moment = f", about the moment {mmss(t)}" if t is not None else ""
    user = f'The {who}\'s note{moment}:\n"{text}"\n\nThe transcript{", around that moment" if t is not None else ""}:\n{lines}'
    try:
        answer, usage, stop, model = idea.request(env, CUT_SYSTEM, [{"role": "user", "content": user}])
        m = re.search(r"\{.*\}", answer, re.S)
        got = json.loads(m.group(0)) if m else {}
    except (idea.IdeaError, ValueError) as e:
        ledger.event(c, "review:cut:failed", "engine", detail=str(e)[:300], guest=g["id"])
        return None
    if not got.get("cut"):
        return None
    phrase = " ".join(str(got.get("phrase") or "").split())
    if phrase and occurrences(segs, phrase) == 1:
        ledger.event(c, "review:cut:found", "engine", detail={"phrase": phrase[:200], "model": model}, guest=g["id"])
        return {"phrase": phrase, "why": str(got.get("why") or "")[:120]}
    ledger.event(c, "review:cut:missed", "engine", detail={"phrase": phrase[:200], "model": model}, guest=g["id"])
    return {"phrase": None}


def answer_cut(c, g, nid, yes, client=None, by=None):
    """The word on the words found, by whoever left the note (the guest on the
    office, a host on the engine): confirmed, which the pipeline takes into
    removals.json, or not."""
    n = c.execute("SELECT * FROM review_note WHERE id=? AND guest=?", (nid, g["id"])).fetchone()
    if not n or not n["remove"]:
        raise ReviewError("No cut to answer")
    if bool(n["author"]) != bool(by):
        raise ReviewError("That note is not yours to answer")
    if n["confirmed"] is not None:
        raise ReviewError("You answered that one already")
    c.execute("UPDATE review_note SET confirmed=? WHERE id=?", (1 if yes else 0, nid))
    phrase = json.loads(n["remove"])["phrase"]
    ledger.event(
        c,
        f"{'host' if by else 'guest'}:cut:{'confirmed' if yes else 'declined'}",
        by or g["address"],
        detail={"slug": n["slug"], "round": n["round"], "phrase": phrase[:200]},
        guest=g["id"],
    )
    mirror_notes(c, g, n["slug"], client)
    row = current(c, g["id"], n["slug"])
    title = title_of(row) if row else n["slug"]
    what = "confirmed the cut" if yes else "decided against the cut"
    if not by:
        _mail_hosts(
            c,
            g,
            f"{g['name']} {what} on round {n['round']} of {title}",
            f'Hello,\n\n{g["name"]} {what} on round {n["round"]} of "{title}" through {office()}:\n\n"{phrase}"\n\n'
            + (
                f"{key(g['id'], n['slug'], 'notes.json')} carries it as confirmed; `episode.py notes {n['slug']}` "
                "takes it into removals.json."
                if yes
                else "The words stay; the note itself stands."
            ),
        )
    return {
        "slug": n["slug"],
        "round": n["round"],
        "title": title,
        "text": n["text"],
        "phrase": phrase,
        "confirmed": yes,
        "by": by,
    }


# ─── the hosts' approvals ────────────────────────────────────────────────────
def hosts():
    return list(ledger.CONFIG.get("hosts") or [])


def host_approvals(c, gid, row):
    """The hosts' approvals of an episode's round in hand. They are the episode's, one to a host
    (host_approval is unique by slug, round and host), whichever guest's page each was given on: with two
    guests on one recording a host approves on either page, and both pages, and the one hosts.json, say so.
    `gid` is the guest whose page asks; the row of each approval names the guest it was given under."""
    return c.execute(
        "SELECT * FROM host_approval WHERE slug=? AND round=? ORDER BY id", (row["slug"], row["round"])
    ).fetchall()


def approve_as_host(c, g, slug, host, who, ip, ua, client=None):
    """One host's approval of the round in hand of one episode (`slug`; None
    means the guest's only one), from the engine: recorded like the release's
    host signatures (who, when, from where, the hash of the round's record),
    mirrored for the pipeline. Returns what the issue's job needs."""
    row = the_one(c, g["id"], slug)
    if not row:
        raise ReviewError("Say which episode you approve" if of_guest(c, g["id"]) else "Nothing to approve yet")
    if host not in hosts():
        raise ReviewError(f"This engine's hosts are {' and '.join(hosts())}; you are {who}")
    if any(r["host"] == host for r in host_approvals(c, g["id"], row)):
        raise ReviewError(f"You approved round {row['round']} already")
    at, sha = ledger.now(), hashlib.sha256(row["record"].encode("utf-8")).hexdigest()
    c.execute(
        "INSERT INTO host_approval (guest, slug, round, host, who, ip, ua, at, sha256) VALUES (?,?,?,?,?,?,?,?,?)",
        (g["id"], row["slug"], row["round"], host, who, ip, (ua or "")[:300], at, sha),
    )
    ledger.event(
        c,
        "host:approved",
        who,
        detail={"host": host, "slug": row["slug"], "round": row["round"], "ip": ip},
        guest=g["id"],
    )
    mirror_hosts(c, g, row, client)
    return _hosts_state(c, g, row, host)


def _hosts_state(c, g, row, host, without=None):
    rows = host_approvals(c, g["id"], row)
    return {
        "host": host,
        "slug": row["slug"],
        "round": row["round"],
        "title": title_of(row),
        "approved": [r["host"] for r in rows],
        "waiting": waiting_hosts(rows),
        "without": without or [],
        "guest_approved": bool(approval(c, g["id"], row)),
    }


def waiting_hosts(rows):
    """The hosts a round still waits for: those who have not approved, and none once a host who has
    went ahead without them."""
    if any(r["forced_at"] for r in rows):
        return []
    done = [r["host"] for r in rows]
    return [h for h in hosts() if h not in done]


def went_ahead(rows):
    """(the host who went ahead, the hosts not waited for), or None."""
    by = next((r["host"] for r in rows if r["forced_at"]), None)
    done = [r["host"] for r in rows]
    return (by, [h for h in hosts() if h not in done]) if by else None


def force_as_host(c, g, slug, host, who, ip, client=None):
    """A host who has approved the round goes ahead without the hosts who have not: theirs then stands
    for the hosts', for the weeks one of them is away. Asked for each round of each episode, never a
    setting; recorded on the host's own approval and in the mirror, where the pipeline reads it."""
    row = the_one(c, g["id"], slug)
    if not row:
        raise ReviewError("Say which episode you approve" if of_guest(c, g["id"]) else "Nothing to approve yet")
    rows = host_approvals(c, g["id"], row)
    if not any(r["host"] == host for r in rows):
        raise ReviewError(f"Approve round {row['round']} yourself first")
    left = waiting_hosts(rows)
    if not left:
        raise ReviewError(f"Round {row['round']} is not waiting for a host")
    c.execute(  # the host's one approval of this round, under whichever guest it was given
        "UPDATE host_approval SET forced_at=? WHERE slug=? AND round=? AND host=?",
        (ledger.now(), row["slug"], row["round"], host),
    )
    ledger.event(
        c,
        "host:forced",
        who,
        detail={"host": host, "without": left, "slug": row["slug"], "round": row["round"], "ip": ip},
        guest=g["id"],
    )
    mirror_hosts(c, g, row, client)
    return _hosts_state(c, g, row, host, without=left)


def hosts_record(c, g, row):
    """The hosts' approvals of the round, the way `episodes/<slug>/review/hosts.json` holds them for the pipeline."""
    return {
        "slug": row["slug"],
        "round": row["round"],
        "sha256": hashlib.sha256(row["record"].encode("utf-8")).hexdigest(),
        "hosts": hosts(),
        "approvals": [
            {"host": r["host"], "who": r["who"], "at": r["at"], "ip": r["ip"], "ua": r["ua"], "sha256": r["sha256"]}
            | ({"forced": r["forced_at"]} if r["forced_at"] else {})  # went ahead without the other hosts
            for r in host_approvals(c, g["id"], row)
        ],
    }


def mirror_hosts(c, g, row, client=None):
    k = f"episodes/{row['slug']}/review/hosts.json"
    try:
        (client or archive.Client()).put_bytes(
            k, json.dumps(hosts_record(c, g, row), indent=1).encode("utf-8"), "application/json"
        )
    except archive.ArchiveError as e:
        ledger.event(c, "review:mirror:failed", "engine", detail={"key": k, "error": str(e)[:300]}, guest=g["id"])
        return None
    return k


def notes_record(c, gid, slug):
    """Every round's notes on one episode, the way `guests/<id>/episodes/<slug>/notes.json` holds them for the
    pipeline (tools/office.py)."""
    rounds = {}
    for n in notes(c, gid):
        if n["slug"] != slug:
            continue
        r = rounds.setdefault(
            (n["slug"], n["round"]), {"n": n["round"], "slug": n["slug"], "at": n["at"], "notes": [], "sent": None}
        )
        entry = {"at": n["at"], "t": n["t"], "text": n["text"], "sent": n["sent_at"]}
        if n["author"]:
            entry["by"] = n["author"]
        if n["remove"]:
            entry["remove"] = {"phrase": json.loads(n["remove"])["phrase"]}
            entry["confirmed"] = bool(n["confirmed"])
        r["notes"].append(entry)
        if n["sent_at"] and (not r["sent"] or n["sent_at"] > r["sent"]):
            r["sent"] = n["sent_at"]
    return {"guest": gid, "slug": slug, "rounds": list(rounds.values())}


def mirror_notes(c, g, slug, client=None):
    k = key(g["id"], slug, "notes.json")
    try:
        (client or archive.Client()).put_bytes(
            k, json.dumps(notes_record(c, g["id"], slug), indent=1).encode("utf-8"), "application/json"
        )
    except archive.ArchiveError as e:
        ledger.event(c, "review:mirror:failed", "engine", detail={"key": k, "error": str(e)[:300]}, guest=g["id"])
        return None
    return k


def _mail_hosts(c, g, subject, text):
    to = mail.settings().get("copy_to")
    if not to:
        return False
    try:
        msgid = mail.send(to, subject, text)
    except mail.MailError as e:
        mail.record(c, "see", to, subject, error=e, guest=g["id"])
        return False
    mail.record(c, "see", to, subject, msgid, guest=g["id"])
    return True


# ─── the approval ────────────────────────────────────────────────────────────
def approval(c, gid, row=None, slug=None):
    """The guest's approval of the round in hand (`row`), or their latest of one episode (`slug`), or their
    latest of any."""
    if row:
        return c.execute(
            "SELECT * FROM approval WHERE guest=? AND slug=? AND round=?", (gid, row["slug"], row["round"])
        ).fetchone()
    if slug:
        return c.execute(
            "SELECT * FROM approval WHERE guest=? AND slug=? ORDER BY id DESC LIMIT 1", (gid, slug)
        ).fetchone()
    return c.execute("SELECT * FROM approval WHERE guest=? ORDER BY id DESC LIMIT 1", (gid,)).fetchone()


def approve(c, g, form, ip, ua, client=None):
    """The guest's approval of the round in hand of the episode the form names
    (`slug`; their only one when it names none), with the clips they vetoed
    and their signature; then the copies and the mail. Returns the approval
    row, the archive keys the copies got, and whether the mail went."""
    row = the_one(c, g["id"], form.get("slug"))
    if not row:
        raise ReviewError("Say which episode you approve" if of_guest(c, g["id"]) else "Nothing to approve yet")
    if str(form.get("round") or "") != str(row["round"]):
        raise ReviewError(f"Round {row['round']} is the one here now; look at it, then approve")
    if approval(c, g["id"], row):
        raise ReviewError(f"You approved round {row['round']} already")
    if is_part(row):  # one signature for every part, under each new thing, and only once a host has sent them
        raise ReviewError(
            "This is one part of an episode going out in parts; they are approved together, on their page"
        )
    if not any(r["slug"] == row["slug"] for r in listed(c, g["id"])):
        # The whole recording, from a page left open, after its parts were sent: it has retired, and what the
        # parts say of it (approved before or not) was fixed when they were sent.
        raise ReviewError("This episode is going out in parts now; it is approved on the page that shows the parts")
    name = " ".join((form.get("name") or "").split())[:80]
    if len(name) < 2:
        raise ReviewError("Type your full name")
    if form.get("agree") != "yes":
        raise ReviewError("Tick the box to approve the episode")
    try:
        png = release.normalise_png(release.check_png(form.get("signature")))
    except release.ReleaseError as e:
        raise ReviewError(str(e)) from None
    vetoed = [cl["file"] for cl in clips_of(row) if form.get(f"use-{cl['index']}") != "yes"]
    at, sha = ledger.now(), hashlib.sha256(row["record"].encode("utf-8")).hexdigest()
    c.execute(
        "INSERT INTO approval (guest, slug, round, vetoed, name, address, png, ip, ua, at, sha256) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        (
            g["id"],
            row["slug"],
            row["round"],
            json.dumps(vetoed),
            name,
            g["address"],
            png,
            ip,
            (ua or "")[:300],
            at,
            sha,
        ),
    )
    ledger.event(
        c,
        "guest:approved",
        g["address"],
        detail={"slug": row["slug"], "round": row["round"], "vetoed": vetoed, "name": name, "ip": ip},
        guest=g["id"],
    )
    a = approval(c, g["id"], row)
    c.execute("UPDATE approval SET html=? WHERE id=?", (html_copy(c, g, row, a), a["id"]))  # the copy, as signed
    a = keep_record(c, g, row, approval(c, g["id"], row))
    keys = copies(c, g, row, a, client)
    sent = send_copy(c, g, row, a)
    return a, keys, sent


def approval_record(c, g, row, a):
    doc, vetoed = record(row), json.loads(a["vetoed"])
    clips = clips_of(row)
    return {
        "at": a["at"],
        "guest": {"id": g["id"], "name": g["name"], "address": g["address"], "issue": g["issue"]},
        "seymour": seymour.of_approval(c, g["id"]),  # the pose or chain they held when they signed; None for none
        "review": {
            "slug": row["slug"],
            "round": row["round"],
            "at": doc.get("at"),
            "title": title_of(row),
            "sha256": a["sha256"],
            "files": doc.get("files") or {},
        },
        "episode": True,
        "clips": {"vetoed": vetoed, "kept": [cl["file"] for cl in clips if cl["file"] not in vetoed]},
        "signature": {
            "name": a["name"],
            "address": a["address"],
            "at": a["at"],
            "ip": a["ip"],
            "ua": a["ua"],
            "sha256": a["sha256"],
        },
        "office": office(),
        "copies": {k: key(g["id"], row["slug"], f"approval.{k}") for k in ("json", "html")},
        # one part of a recording, approved on the page for all of them: what it stands on, and what was new
        **({"split": json.loads(a["split"])} if a["split"] else {}),
    }


def record_rows(c, g, row, a):
    """The record as people read it, on the copy."""
    doc, vetoed = record(row), json.loads(a["vetoed"])
    clips = clips_of(row)
    held = seymour.of_approval(c, g["id"])
    rows = [
        ("Episode", f"{title_of(row)}, review round {row['round']} of {doc.get('at') or '?'}"),
        ("Review record's sha256", a["sha256"]),
        ("The episode", "approved"),
        ("Clips kept", ", ".join(cl["title"] for cl in clips if cl["file"] not in vetoed) or "none"),
        ("Clips vetoed", ", ".join(cl["title"] for cl in clips if cl["file"] in vetoed) or "none"),
        *(
            [("Seymour", f"the {held['kind']} {held['name']}, theirs since {release.stamp(held['at'])}")]
            if held
            else []
        ),
        ("Guest", a["name"]),
        ("Email address", f"{a['address']} (verified by a code emailed to it)"),
        ("Signed at", release.stamp(a["at"])),
        ("From", a["ip"] or ""),
        ("Device", (a["ua"] or "")[:200]),
        ("Copies", f"{key(g['id'], row['slug'], 'approval.json')} and .html in AgentSee's archive"),
    ]
    return rows


def html_copy(c, g, row, a):
    """The signed copy as one HTML file: what was approved, the signature as an image, the record."""
    vetoed = json.loads(a["vetoed"])
    clips = clips_of(row)
    kept = "".join(f"<li>{esc(cl['title'])}</li>" for cl in clips if cl["file"] not in vetoed) or "<li>none</li>"
    out = "".join(f"<li>{esc(cl['title'])}</li>" for cl in clips if cl["file"] in vetoed) or "<li>none</li>"
    src = "data:image/png;base64," + base64.b64encode(a["png"]).decode()
    sig = (
        f'<figure class="signature"><img src="{src}" alt="{esc(a["name"])}&#8217;s signature" width="320" height="120">'
        f"<figcaption><b>{esc(a['name'])}</b><br>signed on {esc(when(a['at']))}</figcaption></figure>"
    )
    rec = "".join(f"<tr><td>{esc(k)}</td><td>{esc(val)}</td></tr>" for k, val in record_rows(c, g, row, a))
    style = (
        "body{font:16px/1.55 Georgia,'Times New Roman',serif;color:#1a1a1a;background:#fff;margin:0;padding:2rem 1.2rem}"
        "main{max-width:40rem;margin:0 auto}h1{font-size:1.7rem}h2{font-size:1.05rem;margin:1.3rem 0 .3rem}"
        ".signature{margin:1rem 0;max-width:15rem}.signature img{display:block;width:100%;height:auto;border-bottom:1px solid #333}"
        "figcaption{font-size:.9rem;margin-top:.3rem}table{border-collapse:collapse;font-size:.9rem}"
        "td{padding:.2rem .8rem .2rem 0;vertical-align:top;overflow-wrap:anywhere}td:first-child{color:#555;white-space:nowrap}"
    )
    title = title_of(row)
    return (
        '<!doctype html>\n<html lang="en-GB"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width">'
        f"<title>Approval of {esc(title)}, round {row['round']}, by {esc(a['name'])}</title><style>{style}</style></head>"
        f"<body><main><h1>Approval of &#8220;{esc(title)}&#8221;</h1>"
        f"<p>{esc(a['name'])} watched review round {row['round']} of this episode of the AgentSee podcast through "
        f"{esc(office())} and approved it for publication as it is in that round, on {esc(when(a['at']))}.</p>"
        f"<h2>The episode</h2><p>Approved.</p><h2>Clips to use</h2><ul>{kept}</ul><h2>Clips not to use</h2><ul>{out}</ul>"
        f"<h2>Signed</h2>{sig}<h2>The record</h2><table>{rec}</table></main></body></html>\n"
    )


def record_json(c, g, row, a):
    """approval.json as it is written: the bytes the ledger kept when the approval was made, or, for an
    approval from before they were kept, the record as the ledger makes it now."""
    kept = a["record_json"] if "record_json" in a.keys() else None
    return kept or json.dumps(approval_record(c, g, row, a), indent=1)


def keep_record(c, g, row, a):
    """The approval's record into its own row, as it is about to be written to the archive, so a copy the
    archive did not get, or lost, can be written again byte for byte (parts.mirror). Returns the row."""
    c.execute("UPDATE approval SET record_json=? WHERE id=?", (record_json(c, g, row, a), a["id"]))
    return c.execute("SELECT * FROM approval WHERE id=?", (a["id"],)).fetchone()


def copies(c, g, row, a, client=None):
    """The two copies into the episode's folder in the archive; `approval.json` is the one the pipeline reads.
    An approval of another episode by the same guest is in that episode's folder and is not touched. Each
    key is None when its copy did not get there (release._put records why); the ledger holds both."""
    keys, gid, slug = {}, g["id"], row["slug"]
    rec = record_json(c, g, row, a).encode("utf-8")
    keys["json"] = release._put(c, client, key(gid, slug, "approval.json"), rec, "application/json", gid)
    page = (a["html"] or html_copy(c, g, row, a)).encode("utf-8")
    keys["html"] = release._put(c, client, key(gid, slug, "approval.html"), page, "text/html; charset=utf-8", gid)
    return keys


def send_copy(c, g, row, a):
    vetoed = json.loads(a["vetoed"])
    clips = clips_of(row)
    if not clips:
        clipline = "There are no clips with it."
    elif not vetoed:
        clipline = f"All {len(clips)} clips may be used."
    else:
        kept = len(clips) - len(vetoed)
        clipline = (
            f"{kept} clip{'s' if kept != 1 else ''} may be used; "
            f"{len(vetoed)} ({', '.join(cl['title'] for cl in clips if cl['file'] in vetoed)}) will not be."
        )
    title = title_of(row)
    text = APPROVAL_MAIL.format(
        first=g["name"].split()[0], title=title, round=row["round"], when=when(a["at"]), host=office(), clips=clipline
    )
    page = (a["html"] or html_copy(c, g, row, a)).encode("utf-8")
    att = [(f"agentsee-approval-round-{row['round']}.html", page, "text/html")]
    subject = f"Your approval of {title}"
    try:
        msgid = mail.send(g["address"], subject, text, attachments=att, copy=True)
    except mail.MailError as e:
        mail.record(c, "see", g["address"], "approval copy", error=e, guest=g["id"])
        return False
    mail.record(c, "see", g["address"], "approval copy", msgid, guest=g["id"])
    return True


def signature_png(c, gid):
    a = approval(c, gid)
    return a["png"] if a else None


# ─── the issue ───────────────────────────────────────────────────────────────
def job_noted(env, a, c=None):
    """The note on the guest's issue: quoted as the guest's words, with the moment it is about; a host's plain."""
    lines = "\n".join(
        f"{'At ' + mmss(n['t']) + ': ' if n.get('t') is not None else ''}{n['text']}" for n in a.get("notes") or []
    )
    if a.get("by"):
        body = (
            f'{a["by"]} left a note on review round {a["round"]} of "{a["title"]}" ({a["slug"]}) on the engine on '
            f"{a['when']}: {lines}"
        )
    else:
        head = (
            f'{a["name"]} left a note on review round {a["round"]} of "{a["title"]}" ({a["slug"]}) on {a["when"]}. '
            f"`episode.py notes {a['slug']}` brings the confirmed cuts in.\n\n"
        )
        body = head + linear.quote(a["name"], lines)
    if a.get("cut"):
        body += f'\n\nThe words found in the transcript for the cut, awaiting their confirmation: "{a["cut"]}"'
    elif a.get("missed"):
        body += "\n\nThey asked for a cut, but the words could not be found in the transcript; read the note."
    cm = linear.comment(env, a["issue"], body)
    return {"issue": a["issue"], "comment": cm["url"]}


def job_round(env, a, c=None):
    """A round put up for review, on the guest's issue: what it is, who was written to, where the hosts approve."""
    changed = a.get("changed") or []
    told = (
        f"{a['name']} was written to at {a['address']}."
        if a.get("mailed")
        else f"{a['name']} was not written to: {a.get('why') or 'the mail did not go'}."
    )
    body = (
        f'Review round {a["round"]} of "{a["title"]}" ({a["slug"]}) is in the archive; the engine saw it on '
        f"{a['when']}. {told} "
        + (f"Changed since the last round: {', '.join(changed)}. " if changed else "")
        + f"Nothing goes out until {a['name']} and both hosts have approved it. The hosts' page: {a['page']}"
    )
    cm = linear.comment(env, a["issue"], body)
    return {"issue": a["issue"], "comment": cm["url"]}


def job_cut(env, a, c=None):
    """The word on a cut, on the issue: the guest's, or a host's."""
    name = a.get("by") or a["name"]
    if a["confirmed"]:
        text = (
            f'{name} confirmed the cut on review round {a["round"]} of "{a["title"]}" ({a["slug"]}) on '
            f'{a["when"]}: "{a["phrase"]}". `episode.py notes {a["slug"]}` takes it into removals.json.'
        )
    else:
        text = (
            f'{name} decided against the cut on review round {a["round"]} of "{a["title"]}" ({a["slug"]}) on '
            f'{a["when"]}: "{a["phrase"]}" stays; the note itself stands.'
        )
    cm = linear.comment(env, a["issue"], text)
    return {"issue": a["issue"], "comment": cm["url"]}


def job_host_approved(env, a, c=None):
    """A host's approval on the guest's issue, and whether the pipeline now has what it needs."""
    text = (
        f'{a["host"]} approved review round {a["round"]} of "{a["title"]}" ({a["slug"]}) on the engine on {a["when"]}'
    )
    if a.get("without"):
        text = (
            f'{a["host"]} went ahead with review round {a["round"]} of "{a["title"]}" ({a["slug"]}) without '
            f"{' and '.join(a['without'])}, on the engine on {a['when']}: {a['host']}'s approval stands for the hosts'."
        )
        if a.get("guest_approved"):
            text += f" The guest has approved too: `episode.py approve {a['slug']}` has what it needs."
        else:
            text += " The guest has not approved yet."
    elif a.get("waiting"):
        text += f"; waiting for {', '.join(a['waiting'])}."
    else:
        text += f", the last of the hosts ({', '.join(a['approved'])})."
        if a.get("guest_approved"):
            text += f" The guest has approved too: `episode.py approve {a['slug']}` has what it needs."
        else:
            text += " The guest has not approved yet."
    cm = linear.comment(env, a["issue"], text)
    return {"issue": a["issue"], "comment": cm["url"]}


def said(text, bad=False):
    """The word beside a form (idea.word), for the engine's routes."""
    return idea.word(text, bad)


def job_approved(env, a, c=None):
    """The approval on the guest's issue: which round, when, from where, the clips vetoed; and the label."""
    issue = a["issue"]
    text = (
        f'{a["name"]} approved review round {a["round"]} of "{a["title"]}" ({a["slug"]}) through {office()} '
        f"on {a['when']}, from {a['address']}."
    )
    if a.get("vetoed"):
        text += f" Clips vetoed: {', '.join(a['vetoed'])}."
    else:
        text += " Every clip may be used."
    where = a.get("copy") or key(a["gid"], a["slug"], "approval.json")
    text += f" The record: {where} in the archive; `episode.py approve {a['slug']}` reads it."
    cm = linear.comment(env, issue, text)
    return {"issue": issue, "comment": cm["url"], "label": linear.label_softly(env, issue, "episode-approved")}


# ─── the pages ───────────────────────────────────────────────────────────────
def host_line(c, gid):
    """The reviews' state on the hosts' page for the guest: a line to each episode under review."""
    rows = of_guest(c, gid)
    if not rows:
        return '<span class="muted">nothing for review yet</span>'
    lines = []
    for row in rows:
        ns = notes(c, gid, row["slug"], row["round"])
        a = approval(c, gid, row)
        line = f"{esc(row['slug'])} round {row['round']}, seen {esc(when(row['seen_at']))}; {len(ns)} note{'s' if len(ns) != 1 else ''}"
        if a:
            vetoed = json.loads(a["vetoed"])
            line += f"; approved on {esc(when(a['at']))}" + (
                f", vetoed {', '.join(esc(v) for v in vetoed)}" if vetoed else ""
            )
        else:
            line += "; not approved yet"
        hrows = host_approvals(c, gid, row)
        done, ahead = [r["host"] for r in hrows], went_ahead(hrows)
        line += f"; hosts approved: {esc(', '.join(done))}" if done else "; no host has approved yet"
        if ahead:
            line += f" ({esc(ahead[0])} went ahead without {esc(' and '.join(ahead[1]))})"
        folder = esc(key(gid, row["slug"], ""))
        lines.append(
            line
            + f". {link(address(c, gid, row['slug'], host=True), 'Watch, note, approve')} "
            + f'<span class="mono">{folder}notes.json, approval.json; episodes/{esc(row["slug"])}/review/hosts.json</span>'
        )
    return "<br>".join(lines)


def note_item(n, ask=True, action="/review/cut", csrf=None, label=None):
    """One note as the list shows it: who, its moment, its words, and the cut found for it with the answer; `ask`
    puts the question to the reader, with the forms at `action` (the engine's carry the form token)."""
    t = (
        f'<a class="t" href="#watch" data-t="{n["t"]:.1f}">{esc(mmss(n["t"]))}</a> '
        if n["t"] is not None
        else '<span class="t muted">general</span> '
    )
    who = f"<b>{esc(label)}</b>: " if label else ""
    token = f'<input type="hidden" name="_t" value="{esc(csrf)}">' if csrf else ""
    cut = ""
    if n["remove"]:
        phrase = esc(json.loads(n["remove"])["phrase"])
        if n["confirmed"] is None and ask:
            cut = (
                f'<div class="cut-ask"><p>Cut these words? <q>{phrase}</q></p>'
                f'<form method="post" action="{action}" class="inline" data-live>{token}'
                f'<input type="hidden" name="id" value="{n["id"]}"><input type="hidden" name="answer" value="yes">'
                '<button type="submit" class="signal">Yes, cut them</button></form> '
                f'<form method="post" action="{action}" class="inline" data-live>{token}'
                f'<input type="hidden" name="id" value="{n["id"]}"><input type="hidden" name="answer" value="no">'
                '<button type="submit">No, leave them</button></form></div>'
            )
        elif n["confirmed"]:
            cut = f'<p class="cut-state">Cut confirmed: <q>{phrase}</q></p>'
        elif n["confirmed"] is not None:
            cut = f'<p class="cut-state muted">Left in: <q>{phrase}</q></p>'
        else:
            cut = f'<p class="cut-state muted">Words found, not answered: <q>{phrase}</q></p>'
    return f"<li>{who}{t}{esc(n['text'])}{cut}</li>"


def notes_body(c, g, row, word="", host=None, csrf=None):
    """The notes section: this round's notes with any cut found for each, the
    last round's for the record, and the form for one more, which sends it.
    On the office (`host` None) the guest's notes are theirs to answer and
    the hosts' are shown by name; on the engine (`host` set) the other way,
    with the engine's routes and its form token."""
    ns = notes(c, g["id"], row["slug"], row["round"])
    first = g["name"].split()[0]
    base = f"/guests/{g['id']}/review" if host else "/review"

    def item(n, ask=True):
        mine = bool(n["author"]) == bool(host)
        label = n["author"] if n["author"] else (first if host else None)
        return note_item(n, ask=ask and mine, action=f"{base}/cut", csrf=csrf, label=label)

    items = [item(n) for n in ns]
    shown = (
        f'<p>{"On this round:" if host else "Sent to James and Abrar:"}</p><ul class="notes-list">{"".join(items)}</ul>'
        if items
        else "<p>No notes yet on this round.</p>"
    )
    if row["round"] > 1:
        before = notes(c, g["id"], row["slug"], row["round"] - 1)
        if before:
            shown += (
                f'<details class="before"><summary>What {"was" if host else "you"} asked on round {row["round"] - 1}</summary>'
                f'<ul class="notes-list">{"".join(item(n, ask=False) for n in before)}</ul></details>'
            )
    token = f'<input type="hidden" name="_t" value="{esc(csrf)}">' if csrf else ""
    hint = (
        f"Your notes go on {esc(first)}&#8217;s issue and {esc(first)} sees them here too. For a cut, say what should go: "
        "the words are found in the transcript and shown to you to confirm, and `episode.py notes` takes them into "
        "removals.json with the guest's."
        if host
        else 'Each note goes to James and Abrar as you send it. A moment makes it easy to act on; "at this moment" '
        "takes it from the player. For a cut, say what should go: the words are found in the transcript and shown to "
        "you to confirm, so what is cut is exactly what you meant. They re-cut from your notes, this page shows the "
        "new round, and you approve when it is right."
    )
    form = (
        f'<form method="post" action="{base}/note" class="block note-form" data-note data-live>{token}'
        f'<input type="hidden" name="slug" value="{esc(row["slug"])}">'
        '<label for="note-text">A note</label>'
        f'<textarea id="note-text" name="text" rows="3" maxlength="{NOTE_MAX}" required '
        'placeholder="What should change, or what you liked"></textarea>'
        '<div class="row"><label for="note-at">At</label>'
        '<input type="text" id="note-at" name="at" class="at" placeholder="m:ss, or blank" autocomplete="off">'
        '<button type="button" data-here hidden>At this moment</button>'
        '<button type="submit" class="signal">Send the note</button></div>'
        f'<p class="muted">{hint}</p>'
        f"{word}</form>"
    )
    return section("Notes", f"Round {row['round']}", shown + form, anchor="notes")


def hosts_body(c, g, row, host, csrf, word=""):
    """The approval section on the engine: the guest's state, each host's, and the button for this host."""
    a = approval(c, g["id"], row)
    if a:
        vetoed = json.loads(a["vetoed"])
        guest_line = f"<p><b>{esc(g['name'])}</b> approved round {row['round']} on {esc(when(a['at']))}" + (
            f", vetoing {esc(', '.join(vetoed))}." if vetoed else ", every clip kept."
        )
        guest_line += "</p>"
    else:
        guest_line = f"<p><b>{esc(g['name'])}</b> has not approved round {row['round']} yet.</p>"
    rows = host_approvals(c, g["id"], row)
    done, ahead, left = {r["host"]: r for r in rows}, went_ahead(rows), waiting_hosts(rows)
    lines = "".join(
        f"<li><b>{esc(h)}</b>: "
        + (
            f"approved on {esc(when(done[h]['at']))} from {esc(done[h]['ip'] or '')}"
            if h in done
            else (f"not waited for: {esc(ahead[0])} went ahead" if ahead else "not yet")
        )
        + "</li>"
        for h in hosts()
    )
    form = ""
    which = f'<input type="hidden" name="slug" value="{esc(row["slug"])}">'
    if host in done and left:
        names = esc(" and ".join(left))
        form = (
            f'<form method="post" action="/guests/{g["id"]}/review/force" class="block confirm" data-live>'
            f'<input type="hidden" name="_t" value="{esc(csrf)}">{which}'
            f'<p><button type="submit">Go ahead without {names}</button></p>'
            f'<p class="muted">For when {names} cannot get to it: your approval of round {row["round"]} then stands '
            "for the hosts', and `episode.py approve` asks for no other. Recorded as yours, for this round only; "
            f"the next round waits for you both again.</p>{word}</form>"
        )
    if host not in done:
        form = (
            f'<form method="post" action="/guests/{g["id"]}/review/approve" class="block" data-live>'
            f'<input type="hidden" name="_t" value="{esc(csrf)}">{which}'
            f'<p><button type="submit" class="signal">Approve round {row["round"]} as {esc(host)}</button></p>'
            '<p class="muted">Recorded: you, the time, your address and device, and the hash of this round\'s record, '
            f"to episodes/{esc(row['slug'])}/review/hosts.json. `episode.py approve` refuses a guest's episode until the "
            f"guest and both hosts have approved the round.</p>{word}</form>"
        )
    return section(
        "Approval", "The guest, and the hosts", guest_line + f'<ul class="hosts">{lines}</ul>' + form, anchor="approve"
    )


def approve_body(c, g, row, word=""):
    """The approval section: the signed state, or the form for this round."""
    a = approval(c, g["id"], row)
    clips = clips_of(row)
    if a:
        vetoed = json.loads(a["vetoed"])
        kept = [cl["title"] for cl in clips if cl["file"] not in vetoed]
        out = [cl["title"] for cl in clips if cl["file"] in vetoed]
        text = (
            f"<p>You approved round {row['round']} on {esc(when(a['at']))}"
            + (f", with {len(kept)} clip{'s' if len(kept) != 1 else ''} to use" if clips else "")
            + (f" and {len(out)} not to ({esc(', '.join(out))})" if out else "")
            + f". A copy with your signature and the record went to {esc(a['address'])}. "
            f"{link('/review/approval.html?' + urllib.parse.urlencode({'e': row['slug']}), 'Your copy')}</p>"
            "<p>James and Abrar take it from here; the published episode carries the number they give it.</p>"
        )
        return section("Approval", "Done", text, anchor="approve")
    earlier = approval(c, g["id"], slug=row["slug"])  # of an earlier round of this episode
    head = ""
    if earlier:
        head = (
            f"<p>You approved round {earlier['round']} on {esc(when(earlier['at']))}; this is round {row['round']}, "
            "so it asks for your approval again.</p>"
        )
    uses = "".join(
        f'<label><input type="checkbox" name="use-{cl["index"]}" value="yes" checked> Use clip {i}: {esc(cl["title"])}</label>'
        for i, cl in enumerate(clips, 1)
    )
    fields = (
        f'<input type="hidden" name="slug" value="{esc(row["slug"])}">'
        f'<input type="hidden" name="round" value="{row["round"]}">'
        + (
            f'<p><b>The clips.</b> Untick one and it is dropped, not re-cut.</p><div class="uses">{uses}</div>'
            if clips
            else ""
        )
        + '<label for="approve-name">Your full name</label>'
        f'<input type="text" id="approve-name" name="name" value="{esc(g["name"])}" required maxlength="80" autocomplete="name">'
    )
    form = release.pad(
        "/review/approve",
        '<label class="tick"><input type="checkbox" name="agree" value="yes" required> I have watched this round and I '
        "approve the episode for publication as it is.</label>"
        '<p><button type="submit" class="signal">Approve</button></p>'
        '<p class="muted">Recorded with your signature: your name as typed, this email address, the time, your internet '
        "address and your device, and the hash of this round's record, so the approval is of this cut and no other. "
        f"The copy comes to you by email.</p>{word}</form>",
        None,
        fields,
    )
    return section("Approval", "When it is right", head + form, anchor="approve")


def not_yet(c, g, note):
    if not g["signed_version"]:
        body = (
            '<article class="lead"><p class="kicker">The review</p><h1>The release first</h1>'
            '<p class="deck">The episode comes here to be watched and approved once it exists; the release is '
            f"signed before anything is recorded.</p></article>{note}<p>{go('/release', 'The release', 'signal')}</p>"
        )
    else:
        body = (
            '<article class="lead"><p class="kicker">The review</p><h1>Nothing to watch yet</h1>'
            '<p class="deck">When the edit of your episode exists it is here: the whole episode and each clip, to '
            "watch, note and approve before anything goes out. Nobody outside AgentSee sees it before you, and you get "
            f"an email when it is ready.</p></article>{note}<p>{go('/office', 'Back to the office', 'signal')}</p>"
        )
    return "The review", body


def _mark(n, done):
    return f'<span class="dot" aria-hidden="true">{"&#10003;" if done else n}</span>'


def list_body(c, g, rows, note="", more=()):
    """The guest's page when more than one episode is theirs to look at: each with where it stands and the way
    in, the ones that wait for them with weight, in the office's own list (progress.hub's). `more` is what
    else is theirs that is not one episode's review, a recording going out in parts (parts.py): for each,
    whether it waits for them, and what makes its item from its number in the list."""
    n = sum(1 for r in rows if not approval(c, g["id"], r)) + sum(1 for waits, _ in more if waits)
    total = len(rows) + len(more)
    if n:
        deck = (
            f"{total} are here, and {'one waits' if n == 1 else f'{n} wait'} for you. Each is watched, noted and "
            "approved on its own, and nothing of one goes out until you have approved it."
        )
    else:
        deck = f"{total} are here, and you have approved each. James and Abrar take them from here."
    lead = f'<article class="lead"><p class="kicker">The review</p><h1>Your episodes</h1><p class="deck">{deck}</p></article>'
    items = []
    for n, row in enumerate(rows, 1):
        a = approval(c, g["id"], row)
        href = address(c, g["id"], row["slug"])
        head = f'<p class="head">{_mark(n, a)}<b>{esc(title_of(row))}</b></p>'
        if a:
            body = (
                f"<p>Round {row['round']} approved {esc(when(a['at'], '%-d %B'))}. "
                f"{link(href, 'The episode, and your approval')}</p>"
            )
            items.append(f'<li data-state="done">{head}{body}</li>')
        else:
            body = (
                f"<p>Round {row['round']}, from {esc(when(record(row).get('at'), '%-d %B'))}, is ready to watch.</p>"
                f"<p>{go(href, 'Watch, note, approve', 'signal')}</p>"
            )
            items.append(f'<li data-state="current" data-next>{head}{body}</li>')
    items += [item(len(rows) + i) for i, (_, item) in enumerate(more, 1)]
    return lead + note + f'<ol class="journey">{"".join(items)}</ol>'


def review_page(c, g, msg=None, status=200, client=None, slug=None, rows=None, more=()):
    """The guest's page: the round to watch, the notes, the clips, the approval. Of the episode named (`slug`),
    or of their only one; with more than one and none named, the list of them. `rows` are the reviews to show
    when the archive has been read already and they are not all of the guest's, and `more` what the list
    holds besides (`list_body`): both come from parts.py, for a guest with a recording going out in parts."""
    note = f'<p class="honesty"><b>{esc(msg)}</b></p>' if msg else ""
    if rows is None:
        rows = fetch(c, g, client) if g["signed_version"] else []
    if not rows and not more:
        title, body = not_yet(c, g, note)
        return title, body, status
    row = the_one(c, g["id"], slug, rows)
    if more:  # something else is theirs too, so one episode is shown only when it is named
        row = row if slug else None
    if not row and len(rows) == 1 and not more:  # an address that names an episode that is not theirs: the one that is
        row = rows[0]
        if not msg:
            note, status = '<p class="honesty"><b>That episode is not here; this one is.</b></p>', 404
    if not row:
        if slug and not msg:
            note, status = '<p class="honesty"><b>That episode is not here; these are.</b></p>', 404
        return "The review", list_body(c, g, rows, note, more), status
    # The guest's own Seymour is offered in the approval step: under the episode and the clips, above the signature.
    body = round_body(c, g, row, note, client) + seymour.guest_section(c, g, slug=row["slug"]) + approve_body(c, g, row)
    return "The review", body, status


def host_list_body(c, g, rows, note=""):
    """A host's page for a guest with more than one episode under review: each with where it stands."""
    out = []
    for row in rows:
        a = approval(c, g["id"], row)
        hrows = host_approvals(c, g["id"], row)
        left = waiting_hosts(hrows)
        out.append(
            [
                link(address(c, g["id"], row["slug"], host=True), title_of(row)),
                f'<span class="mono">{esc(row["slug"])}</span>',
                f"round {row['round']}, seen {esc(when(row['seen_at']))}",
                f"approved {esc(when(a['at']))}" if a else "not approved yet",
                esc(", ".join(r["host"] for r in hrows) or "nobody yet")
                + (f"; waiting for {esc(', '.join(left))}" if left else ""),
            ]
        )
    lead = (
        f'<article class="lead"><p class="kicker">The review</p><h1>{esc(g["name"])}: {len(rows)} episodes</h1>'
        '<p class="deck">Each is reviewed and approved on its own, by them and by you; approving one leaves the '
        "others as they are.</p></article>"
    )
    return lead + note + table(["Episode", "Slug", "Round", esc(g["name"].split()[0]), "Hosts"], out)


def host_review_page(c, g, host, csrf, msg=None, client=None, slug=None, rows=None):
    """A host's page for a guest's round, on the engine: the same round, their notes, the hosts' approvals. Of
    the episode named, or of the guest's only one; with more than one and none named, the list of them.
    `rows` are the guest's reviews when the archive has been read for them already (parts.py)."""
    note = f'<p class="honesty"><b>{esc(msg)}</b></p>' if msg else ""
    rows = fetch(c, g, client) if rows is None else rows
    if not rows:
        body = (
            f'<article class="lead"><p class="kicker">The review</p><h1>{esc(g["name"])}: nothing for review yet</h1>'
            '<p class="deck">`episode.py review &lt;slug&gt;` puts a round in the archive for this guest '
            f"(episode.json names them: {esc(g['id'])}); this page shows it then, to them and to you.</p></article>"
            f"{note}<p>{go(f'/guests/{g["id"]}', 'Back to the guest', 'signal')}</p>"
        )
        return f"{g['name']}: the review", body
    row = the_one(c, g["id"], slug)
    if not row and len(rows) == 1:
        row = rows[0]
        if not msg:
            note = '<p class="honesty"><b>That episode is not under review for this guest; this one is.</b></p>'
    if not row:
        if slug and not msg:
            note = '<p class="honesty"><b>That episode is not under review for this guest; these are.</b></p>'
        return f"{g['name']}: the review", host_list_body(c, g, rows, note)
    body = round_body(c, g, row, note, client, host=host, csrf=csrf) + hosts_body(c, g, row, host, csrf)
    return f"{g['name']}: the review", body


def words_body(row, host=None):
    """The words that go out with the episode, as the round's release.json has them: the summary, and the
    afterword when there is one (what someone wanted said and did not say on the day). Approving the round
    approves them, so they are on the page; none before the pipeline has written a summary."""
    ep = release_of(row).get("episode") or {}
    if not ep.get("summary"):
        return ""
    paras = f"<p>{esc(ep['summary'])}</p>"
    if ep.get("afterword"):
        paras += f"<p>{esc(ep['afterword'])}</p>"
    tail = (
        "The description on every platform; a note below asks for a change."
        if host
        else "This is the description under the episode wherever it is published. If a word of it is wrong, "
        "or you would put it differently, say so in a note below."
    )
    return section("Words", "What goes out with it", paras + f'<p class="deck">{tail}</p>', anchor="words")


def round_body(c, g, row, note="", client=None, host=None, csrf=None):
    """The round as a page body, less the approval: the lead, the player, the notes, the clips."""
    doc = record(row)
    clips = clips_of(row)
    want = list(WANT) + [cl["file"] for cl in clips] + [cl["poster"] for cl in clips if cl["poster"]]
    urls = links(row, want, client)
    title = title_of(row)
    changed = doc.get("changed") or []
    if host:
        deck = (
            f"Round {row['round']}, from {esc(when(doc.get('at')))}, for {esc(g['name'])}. What they see; your notes "
            "go to their issue, and your approval to the archive."
        )
    else:
        deck = (
            f"Round {row['round']}, from {esc(when(doc.get('at')))}. Nobody outside AgentSee sees this before you. "
            "Watch it, note what should change, and approve it when it is right."
        )
    if row["round"] > 1 and changed:
        deck += f" Since the last round these changed: {esc(', '.join(changed))}."
    lead = f'<article class="lead"><p class="kicker">The review</p><h1>{esc(title)}</h1><p class="deck">{deck}</p></article>'
    poster = urls.get("thumbnail.png") or urls.get("episode-art.png")
    if urls.get("episode.mp4"):
        # The captions are a track from this host, on unless the viewer turns them off; the episode in the
        # address says whose they are, and the round keeps a browser from showing the last round's over this one.
        base = f"/guests/{g['id']}/review" if host else "/review"
        which = esc(urllib.parse.urlencode({"e": row["slug"], "r": row["round"]}))
        track = (
            f'<track kind="captions" srclang="en" label="English" default src="{base}/captions.vtt?{which}">'
            if CAPTIONS in (doc.get("files") or {})
            else ""
        )
        player = (
            '<video class="episode" data-episode controls playsinline preload="metadata"'
            + (f' poster="{esc(poster)}"' if poster else "")
            + f' src="{esc(urls["episode.mp4"])}">{track}</video>'
        )
        downloads = " ".join(
            link(urls[n], t)
            for n, t in (("episode.mp4", "Download the video"), ("episode.mp3", "the audio"))
            if n in urls
        )
        watch = player + f"<p>{downloads}. The links work for an hour; reload the page for fresh ones.</p>"
    else:
        watch = '<p class="honesty"><b>The files could not be reached just now. Try again in a minute.</b></p>'
    # The episode, the notes under it, the clips, then the approval, which is the order a guest works in.
    body = lead + note + section("Watch", "The episode", watch, anchor="watch") + words_body(row, host)
    body += notes_body(c, g, row, host=host, csrf=csrf)
    if clips:
        figs = "".join(
            '<figure class="clip"><video controls playsinline preload="none"'
            + (f' poster="{esc(urls[cl["poster"]])}"' if cl["poster"] and cl["poster"] in urls else "")
            + (f' src="{esc(urls[cl["file"]])}"' if cl["file"] in urls else "")
            + f"></video><figcaption>{i}. {esc(cl['title'])}</figcaption></figure>"
            for i, cl in enumerate(clips, 1)
        )
        body += section("Clips", f"{len(clips)} for the socials", f'<div class="clips">{figs}</div>', anchor="clips")
    return body
