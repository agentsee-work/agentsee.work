"""
One recording in several parts (AGE-167): the page that leads a guest
through an episode going out in N parts, where they approve each new thing
and sign once, and the hosts' side of it. The process is on AGE-164.

How the engine learns of a split. `episode.py split` makes the parts on the
workstation and `episode.py review <part>` puts each part's round in the
archive like any other (review.py), with the proof under "split" in its
review record (tools/split.py): whose part it is (`of`, `part`, `parts`), the
round of the whole recording it was split from, whether its edit is still an
unbroken slice of that round (`verdict`, `carries`), where in that round's
render it was heard, and what was added at a seam (`additions`). A guest's
reviews with the same `of` are one split. Nothing here knows the number two.

Held until a host sends it. A part's round is never announced to its guest
(guests.announce passes over it), is not among the reviews the office lists
(review.listed), and does not count for the progress strip or the reminders.
The hosts see the whole split on the engine first, every player working, and
the guest hears nothing until one of them presses "Send the split": that is a
row in split_turn, with who and when and the rounds it was of, and it is what
opens the guest's page and sends the one mail. A new round of any part is
held again until it is sent, and so is a part whose record was written again
under the same round's number: a sending is of the records it was made of.
Whatever cannot be told is held: a record with "split" in it is a part
whatever else it says, a review once seen as a part stays one when a later
record of it has lost the proof (the ledger remembers, review.part_of), and
a split whose parts are not all in, or do not agree, cannot be sent.

Taken back. A host can take a sent split back while its guest has not signed
all of it ("withdrawn" in split_turn, with who and when): the guest's page
closes, the whole recording stands in their office as it was, and the
reminders about the parts stop. A new round of the whole recording arriving
after its parts were sent does the same by itself (who: "engine"), since the
parts are then of an edit that is no longer the one in hand; that round is an
ordinary round, announced as any other, and the hosts are told the split
closed. A part left in the ledger by an earlier split (three parts made into
two leaves the third) is set aside by a host ("aside"), for the record it
then has; a new record of it counts again.

What has not changed is said only from the proof, and only where the chain
holds for this guest: they approved the round the parts were split from, the
record they signed is the one the ledger has, its edit is the one the part
was sliced from, and the part's proof says slice. Then the part is shown as
unchanged, with the round and the date of that approval, its clips from that
round keep the choice made then, and the guest is asked for what is new:
where it begins and ends, its title, its summary, each seam, each new clip.
Where any link is missing the part is shown for a full review instead.
Words of that round that are in no part, because the parts divide either
side of them (the proof's `whole.dropped`), are never covered by "nothing has
been taken out": each such stretch is shown, with its words, and is approved
by itself, whenever a part being signed has it in its own record; the words
are the ones in the records being signed, and parts that wait whose records
do not agree about it are not a split that can be sent. A recording split
before its guest reviewed it (`unreviewed`) has nothing earlier to cite:
every part is shown in full and the one signature is the guest's first
approval of any of it. What a part's approval says of the whole recording's
is fixed when the split is sent: a part is "unchanged" only under a sending
that cites that approval by key and hash, and the whole recording cannot be
approved from a page left open once its parts have been sent.

The whole recording retires. Once its guest has been sent the parts, the
recording they came from is no longer listed as an episode of its own or
reminded about; its approval stays on record and is what the parts cite.
If the guest refuses the split, it stands again as it was.

What is recorded. One signature covers every part that waits: the same
image, name and moment in one row of `approval` to a part, each of its own
part's review record (so `episode.py approve`, `stage` and the arrival read a
part's approval as they read any other), with `split` beside it: the parent's
approval it cites and its hash, the proof's result, each new thing with the
answer, the clips kept and refused. `guests/<id>/episodes/<part>/approval.json`
carries it under "split"; approval.html is the one signed copy of the whole
split, in each part's folder and in the guest's mail. A copy that did not
reach the archive is said (the hosts' page, the issue) and written again from
the ledger by `engine.py split mirror <guest> <recording>`.

The consent sentence (AGE-170). A guest whose signed release does not carry
consent in advance to going out in parts (release.in_parts) reads it above
the signature and ticks it. The words are the hosts': `engine.py split consent
<file>` sets them, version by version, with who and when. Until they are set,
a split cannot be sent to a guest who needs them.
"""

import base64
import hashlib
import json
import re
import urllib.parse

import archive
import ledger
import mail
import release
import review
import seymour
from pages import esc, go, link, section, when

BEFORE, AFTER = 30, 30  # seconds of a part played either side of a seam
SHOWN = ("open", "objected", "signed")  # the states in which the guest has been sent the rounds in hand
FORM = "split-sign"  # the signing form's id: the ticks sit beside what they are of, all over the page
ISSUE = "AGE-170"  # where the consent sentence is written
TALK = ("sent", "refused", "withdrawn")  # the turns between the hosts and the guest; "aside" is a part's own
ENGINE = "engine"  # who closed a split when a new round of the whole recording arrived
CITED = ("approval", "sha256", "review", "at")  # what names the approval of the whole recording a part stands on


class PartsError(review.ReviewError):
    pass


def stretch(seconds):
    """How long a stretch left out of the parts was, in words a tick can stand beside."""
    n = round(float(seconds or 0))
    return "less than a second" if n < 1 else "1 second" if n == 1 else f"{n} seconds"


def number(n):
    import progress  # it reads this module for the review step

    return progress.number(n)


def sha(data):
    return hashlib.sha256(data if isinstance(data, bytes) else data.encode("utf-8")).hexdigest()


def first(g):
    return g["name"].split()[0]


def coded(text):
    """A reason as a page shows it: escaped, and a command it names between backticks (as the mails and the
    issue comments carry it) set as a command."""
    return re.sub(r"`([^`]+)`", r"<code>\1</code>", esc(text))


# ─── the splits a guest's reviews make ───────────────────────────────────────
def block(row):
    """The proof a part's review record carries under "split", or None for a review that is not a part's.
    Anything under that key makes it a part; what is not a record of a split is an empty one, which belongs
    to no split that could be sent."""
    b = review.record(row).get("split")
    if b is None:
        was = review.part_of(row)  # a part once, by the ledger, though this record no longer says so
        return None if was is None else {"of": was, "lost": True}
    return b if isinstance(b, dict) else {}


def dropped_of(row):
    """What one part's own record says the recording kept between two parts and no part has (the proof's
    whole.dropped): {the slug of the part it comes before: the stretch}, the empty ones left out."""
    out = {}
    for d in ((block(row) or {}).get("whole") or {}).get("dropped") or []:
        if isinstance(d, dict) and d.get("before") and (float(d.get("seconds") or 0) > 0 or d.get("words")):
            out.setdefault(str(d["before"]), d)
    return out


def _drop(d):
    """A dropped stretch as two records are compared on it: how long, and the words."""
    return [round(float(d.get("seconds") or 0), 2), [str(w) for w in d.get("words") or []]]


def _disagree(waits):
    """Why the parts that still wait for their guest are not one split, when their records do not say the
    same of what was left out where they divide; None when they do. What was left out is approved from the
    records being signed, so two that differ would have the guest tick one record's words under the other's
    hash: a part reviewed again after a trim at a dividing point leaves the other's record behind, and that
    one is reviewed again too."""
    said = {r["slug"]: {k: _drop(d) for k, d in dropped_of(r).items()} for r in waits}
    if len({json.dumps(d, sort_keys=True) for d in said.values()}) < 2:
        return None
    first = next(iter(said))
    odd = next(slug for slug, d in said.items() if d != said[first])
    at = next(k for k in sorted({*said[first], *said[odd]}) if said[first].get(k) != said[odd].get(k))

    def says(slug):
        d = said[slug].get(at)
        return f"{slug} says {stretch(d[0]) + ' was' if d else 'nothing is'} left out before {at}"

    return (
        "the review records of the parts do not agree about what was left out where they divide "
        f"({says(first)}; {says(odd)}): `episode.py review` for the part whose record is the older writes it "
        "again, and they then say the same"
    )


def asides(c, gid):
    """The parts a host has set aside, as (slug, the hash of the record it then had): a part left in the
    ledger by an earlier split, which is then no part of any split until a new record of it arrives."""
    rows = c.execute("SELECT detail FROM split_turn WHERE guest=? AND kind='aside'", (gid,)).fetchall()
    return {(d.get("slug"), d.get("sha256")) for d in (json.loads(r["detail"]) for r in rows)}


def splits(c, gid, rows=None):
    """The recordings of a guest's that are in parts, from the reviews the ledger holds for them: for each,
    `of` (the whole recording's slug), `n` (how many parts), `round` (the recording's review round they were
    split from; None when it never went for review), `rows` (the parts' reviews, in order), `parent` (the
    recording's own review, when there is one) and `why`: the reason it is not yet one split that can be
    shown, None when every part is in and they agree. `kind` names that reason in a word ("shape", "lost",
    "same", "count", "round", "missing", "dropped"), `lost` the parts whose record no longer says they are
    one, and `aside` the reviews a host set aside, which are no part of it."""
    rows = review.of_guest(c, gid) if rows is None else rows
    by = {r["slug"]: r for r in rows}
    found, put_by = {}, {}
    gone = asides(c, gid) if any(block(r) is not None for r in rows) else set()
    for r in rows:
        b = block(r)
        if b is None:
            continue
        of = str(b.get("of") or "")
        of = of if review.SLUG.fullmatch(of) and of != r["slug"] else ""
        if (r["slug"], sha(r["record"])) in gone:
            put_by.setdefault(of, []).append(r)
            continue
        found.setdefault(of, []).append((r, b))
    out = []
    for of, members in found.items():
        said, ks = [], {}  # each reason it is not one split, with its word; the first is the one given
        lost = [r["slug"] for r, b in members if b.get("lost")]
        for r, b in members:
            k, n = b.get("part"), b.get("parts")
            if b.get("lost"):
                said.append(
                    (
                        f"the review record of {r['slug']}, round {r['round']}, no longer says it is one part of "
                        f"{of or 'a recording'}, as an earlier record of it did: it is held as a part, and "
                        f"`episode.py review {r['slug']}` writes its record again",
                        "lost",
                    )
                )
            elif not of or type(k) is not int or type(n) is not int or n < 2 or not 1 <= k <= n:
                said.append(
                    (
                        f"the review record of {r['slug']} says it is one part of a recording, but not which part "
                        f"or of what: `episode.py review {r['slug']}` writes it again",
                        "shape",
                    )
                )
            elif k in ks:
                said.append((f"{ks[k]['slug']} and {r['slug']} both say they are part {k} of {of}", "same"))
            else:
                ks[k] = r
        # how many parts and from which round: as the parts that still carry a proof say, so one record that
        # lost its proof does not also make the split read as of no number and no round
        proved = [b for _, b in members if not b.get("lost")] or [b for _, b in members]
        ns = {b.get("parts") for b in proved}
        rounds = {b.get("round") for b in proved}
        n = next(iter(ns)) if len(ns) == 1 and type(next(iter(ns))) is int else None
        if n is None:
            said.append(
                (f"the parts of {of} do not agree on how many there are: one is left from an earlier split", "count")
            )
        elif len(rounds) > 1:
            said.append((f"the parts of {of} were not all split from the same review round of it", "round"))
        else:
            missing = [k for k in range(1, n + 1) if k not in ks]
            odd = None if missing else _disagree([r for r, _ in members if not review.approval(c, gid, r)])
            if missing:
                said.append(
                    (
                        f"part {' and '.join(str(k) for k in missing)} of {n} "
                        f"{'is' if len(missing) == 1 else 'are'} not in the archive for this guest yet "
                        f"(`episode.py review {of}-{missing[0]}`)",
                        "missing",
                    )
                )
            elif odd:
                said.append((odd, "dropped"))
        why, kind = said[0] if said else (None, None)
        order = sorted(members, key=lambda m: (m[1].get("part") if type(m[1].get("part")) is int else 0, m[0]["slug"]))
        parent = by.get(of) if of else None
        out.append(
            {
                "of": of,
                "n": n,
                "round": next(iter(rounds)) if len(rounds) == 1 else None,
                "rows": [r for r, _ in order],
                "parent": parent if parent is not None and block(parent) is None else None,
                "why": why,
                "kind": kind,
                "lost": lost,
                "aside": put_by.get(of, []),
            }
        )
    return sorted(out, key=lambda s: review._order({"slug": s["of"]}))


def the_split(c, gid, of, rows=None):
    return next((s for s in splits(c, gid, rows) if s["of"] == str(of or "")), None) if of else None


def split_of(c, gid, row, rows=None):
    """The split a part's review belongs to."""
    return next((s for s in splits(c, gid, rows) if any(r["slug"] == row["slug"] for r in s["rows"])), None)


def rounds_of(s):
    return {r["slug"]: r["round"] for r in s["rows"]}


def rounds_key(s):
    return json.dumps(rounds_of(s), sort_keys=True)


def rounds_said(s):
    return ", ".join(f"{r['slug']} round {r['round']}" for r in s["rows"])


def in_parts(s):
    """ "in two parts", for a sentence."""
    return f"in {number(s['n'] or len(s['rows']))} parts"


# ─── the hold, and what was said ─────────────────────────────────────────────
def turns(c, gid, of):
    """What has been said about one split between the hosts and one guest, oldest first: each time a host
    sent it ("sent"), each time the guest said something was not right ("refused") and each time it was
    taken back ("withdrawn": by a host, or by the engine when a new round of the whole recording arrived),
    with the rounds in hand then. A part a host set aside is in the same table ("aside"), and is no turn
    of the talk (`TALK`)."""
    return c.execute("SELECT * FROM split_turn WHERE guest=? AND parent=? ORDER BY id", (gid, of)).fetchall()


def records_of(s):
    """The hash of each part's record in hand: what a sending is of."""
    return {r["slug"]: sha(r["record"]) for r in s["rows"]}


def detail(turn):
    return json.loads(turn["detail"]) if turn else {}


def _whole(turn):
    return bool(turn and turn["kind"] == "refused" and detail(turn).get("whole"))


def standing(c, gid, s):
    """Where one split stands with one guest.

    `state`:
      unsettled  not every part is in, or they do not agree (`s["why"]`); nothing can be sent
      held       every part is in and no host has sent these rounds: the guest has not been told of them
      open       a host sent these rounds: the guest's page asks
      objected   the guest said a new thing is not right; the hosts were told, and a new round, or the
                 same one sent again, asks again
      refused    the guest refused the split; the whole recording stands as it was
      signed     the guest has approved every part's round in hand

    `sent` is the sending that opened these rounds (None while held), `first` the first sending of all,
    `last` the last word on these rounds, `pending` the parts whose round in hand the guest has not
    approved, and `seen` whether the guest is shown the split at all: once it has been sent, unless the
    last word was their refusal of it and there is a whole recording to stand in its place, or it was
    taken back. `withdrawn` is that taking back, while it is the last word on the split: the rounds are
    then held as if never sent, and sending them again opens the page again.

    A sending is of the records it was made of (`records` in its detail): a part whose record was written
    again under the same round's number is not what was sent, and is held."""
    now, every = rounds_key(s), [t for t in turns(c, gid, s["of"]) if t["kind"] in TALK]
    recs = records_of(s)
    mine = [
        t for t in every if t["rounds"] == now and (t["kind"] != "sent" or detail(t).get("records") in (None, recs))
    ]
    last = mine[-1] if mine else None
    pending = [r for r in s["rows"] if not review.approval(c, gid, r)]
    if s["why"]:
        state = "unsettled"
    elif not pending:
        state = "signed"
    elif not last or last["kind"] == "withdrawn":
        state = "held"
    elif last["kind"] == "sent":
        state = "open"
    else:
        state = "refused" if _whole(last) else "objected"
    ever = next((t for t in every if t["kind"] == "sent"), None)
    gone = every[-1] if every and every[-1]["kind"] == "withdrawn" else None
    stands = not ever or gone is not None or (_whole(every[-1]) and s["parent"] is not None)
    sent = None
    for t in reversed(mine):  # the sending these rounds are open under: none from before a taking back
        if t["kind"] != "refused":
            sent = t if t["kind"] == "sent" else None
            break
    return {
        "state": state,
        "sent": sent,
        "first": ever,
        "last": last,
        "pending": pending,
        "seen": not stands,
        "withdrawn": gone,
    }


def listed(c, gid, rows):
    """The reviews a guest is shown one to an episode (review.listed): not a part of any split, whatever its
    state, nor one a host set aside, and not a recording whose parts the guest has been sent."""
    hidden = {r["slug"] for r in rows if block(r) is not None}
    for s in splits(c, gid, rows):
        if s["parent"] is not None and standing(c, gid, s)["seen"]:
            hidden.add(s["of"])
    return [r for r in rows if r["slug"] not in hidden]


def shown(c, g, rows=None):
    """The splits a guest is shown, each with where it stands: the ones a host has sent."""
    out = []
    for s in splits(c, g["id"], rows):
        st = standing(c, g["id"], s)
        if st["seen"]:
            out.append((s, st))
    return out


def may(c, gid, row):
    """Whether a guest may be shown this review by itself: any that is not a part; a part only in a round a
    host has sent them."""
    if row is None:
        return False
    if block(row) is None:
        return True
    s = split_of(c, gid, row)
    st = standing(c, gid, s) if s else None
    return bool(st and st["seen"] and st["state"] in SHOWN)


def theirs(c, gid, slug=None):
    """The review a guest's request means, when they may see it (the captions' address, a note's form): the
    one named, or their only listed one."""
    if slug:
        row = review.current(c, gid, str(slug))
        return row if may(c, gid, row) else None
    return review.the_one(c, gid, None, review.listed(c, gid))


def watchable(c, g):
    """Whether anything of the guest's is there for them to watch: a review they are shown, or a split
    sent to them (seymour.may_pick)."""
    return bool(review.listed(c, g["id"]) or shown(c, g))


def address(gid, of, host=False, anchor=None):
    """Where a split's page is: on the office, or on the engine for a host."""
    url = (f"/guests/{gid}/review" if host else "/review") + "?" + urllib.parse.urlencode({"s": of})
    return url + (f"#{anchor}" if anchor else "")


def back(c, gid, slug, anchor=None):
    """Where a guest goes back to after a form about one review: a part's own page names the part, and the
    page of a recording in parts names the recording, whatever else they have; any other is review.address."""
    rows = review.of_guest(c, gid) if slug else []
    if any(review.is_part(r) for r in rows):
        row = next((r for r in rows if r["slug"] == str(slug)), None)
        if row is not None and block(row) is not None:
            return "/review?" + urllib.parse.urlencode({"e": row["slug"]}) + (f"#{anchor}" if anchor else "")
        if any(s["of"] == str(slug) and standing(c, gid, s)["seen"] for s in splits(c, gid, rows)):
            return address(gid, str(slug), anchor=anchor)
    return review.address(c, gid, slug, anchor=anchor)


def guard(c, gid, slug):
    """The episode a guest's form is about (a note's), for a guest with a recording in parts: the one named,
    when it is theirs to see, or their only listed one. A part no host has sent is not there to be noted.
    For any other guest, the slug as it came."""
    if not any(review.is_part(r) for r in review.of_guest(c, gid)):
        return slug
    row = theirs(c, gid, slug)
    if not row:
        raise review.ReviewError("Say which episode the note is about")
    return row["slug"]


def news(c, g, s):
    """Whether a split is news for the hosts now: every part is in, nobody has sent these rounds, the last
    of them was first seen lately, and it has not been said of these rounds before."""
    st = standing(c, g["id"], s)
    if st["state"] != "held" or min(review._age(r["seen_at"]) for r in s["rows"]) > review.RECENT.total_seconds():
        return False
    said = c.execute(
        "SELECT 1 FROM event WHERE guest=? AND what='split:held' AND detail LIKE ?",
        (g["id"], f'%"key": {json.dumps(held_key(s))}%'),
    ).fetchone()
    return not said


def held_key(s):
    return s["of"] + " " + " ".join(f"{k}:{n}" for k, n in sorted(rounds_of(s).items()))


def mailed(c, turn, ok, why=None):
    """Whether the guest's mail went, on the sending it was for."""
    kept = {**detail(turn), "mailed": bool(ok), "why": why}
    c.execute("UPDATE split_turn SET detail=? WHERE id=?", (json.dumps(kept), turn["id"]))


def note(c, turn, **more):
    """A fact added to a turn after it was made: when the guest first opened the page it sent them to, that
    the hosts were told of it."""
    row = c.execute("SELECT * FROM split_turn WHERE id=?", (turn["id"],)).fetchone()
    c.execute("UPDATE split_turn SET detail=? WHERE id=?", (json.dumps({**detail(row), **more}), turn["id"]))


def opened(c, st):
    """The guest has the page open for the rounds a host sent: kept on that sending, the first time, so a
    host who takes the split back knows whether the guest saw it."""
    if st["sent"] is not None and not detail(st["sent"]).get("opened"):
        note(c, st["sent"], opened=ledger.now())


def engaged(c, gid, s):
    """What the guest has done with a split they were sent, as the reason they are written to when it is
    taken back: None when they have not opened its page, said anything of it, or signed a part of it."""
    every = turns(c, gid, s["of"])
    if any(review.approval(c, gid, slug=r["slug"]) for r in s["rows"]):
        return "signed a part of it"
    if any(t["kind"] == "refused" for t in every):
        return "said something in it was not right"
    if any(t["kind"] == "sent" and detail(t).get("opened") for t in every):
        return "opened its page"
    return None


def again(c, gid, s, turn):
    """What a sending is to the guest who gets its mail: "first" when no mail about this split has reached
    them (none was sent, or every one failed), "same" when the last that did was of these same rounds, and
    "changed" when it was of others."""
    before = [
        t for t in turns(c, gid, s["of"]) if t["kind"] == "sent" and t["id"] < turn["id"] and detail(t).get("mailed")
    ]
    if not before:
        return "first"
    return "same" if before[-1]["rounds"] == turn["rounds"] else "changed"


def whole_moved(c, gid, of, rnd):
    """A new round of a whole recording reached the ledger (review.fetch) after its parts were sent to this
    guest: the split closes by itself. The parts are of an edit that is no longer the one in hand, and the
    round is an ordinary round, listed and announced as any other; swallowing it would leave the guest's
    page asking for a signature on parts of something the hosts have moved on from. Recorded as a taking
    back by the engine, which guests.closed tells the hosts of. Nothing when the split is not with the
    guest (never sent, taken back, or refused for the whole)."""
    every = [t for t in turns(c, gid, of) if t["kind"] in TALK]
    if not any(t["kind"] == "sent" for t in every) or every[-1]["kind"] == "withdrawn" or _whole(every[-1]):
        return None
    kept = {"why": "round", "round": rnd, "told": False}
    c.execute(
        "INSERT INTO split_turn (guest, parent, kind, rounds, detail, who, at) VALUES (?,?,?,?,?,?,?)",
        (gid, of, "withdrawn", every[-1]["rounds"], json.dumps(kept), ENGINE, ledger.now()),
    )
    ledger.event(c, "split:closed", ENGINE, detail={"of": of, "round": rnd}, guest=gid)
    return kept


# ─── the consent sentence ────────────────────────────────────────────────────
def sentence(c):
    """The consent sentence as it stands, or None while the hosts have not written it."""
    return c.execute("SELECT * FROM split_consent ORDER BY n DESC LIMIT 1").fetchone()


def set_sentence(c, text, who, source=None):
    """The sentence a guest reads above the signature when their release does not carry consent to going out
    in parts: the next version, with who set it and when (`engine.py split consent`). An approval names the
    version it was given under, so an earlier one is never changed."""
    text = " ".join((text or "").split())
    if len(text) < 20:
        raise PartsError("that is not the consent sentence: fewer than 20 characters")
    if len(text) > 1200:
        raise PartsError("the consent sentence is a sentence or two: this is over 1200 characters")
    last = sentence(c)
    if last and last["text"] == text:
        raise PartsError(f"version {last['n']} already has exactly these words")
    n = (last["n"] + 1) if last else 1
    c.execute(
        "INSERT INTO split_consent (n, sha256, text, set_by, set_at, source) VALUES (?,?,?,?,?,?)",
        (n, sha(text), text, who, ledger.now(), source),
    )
    ledger.event(c, "split:consent", who, detail={"version": n, "sha256": sha(text), "source": source})
    return sentence(c)


def needs_consent(c, g):
    """Whether this guest gives their consent to the split on its page: the release they signed does not
    carry it in advance."""
    return not release.in_parts(c, g["signed_version"])


def consent_gap(c, g):
    """Why the split cannot be sent to this guest for want of the sentence; None when it can."""
    if not needs_consent(c, g) or sentence(c):
        return None
    signed = f"version {g['signed_version']} of the release" if g["signed_version"] else "no release"
    return (
        f"The consent sentence is not written yet: {ISSUE}. {g['name']} signed {signed}, which does not carry "
        "consent to going out in parts, so their page has to ask for it above the signature. "
        "`engine.py split consent <file>` sets the sentence once the two of you have agreed it."
    )


# ─── what the parts stand on ─────────────────────────────────────────────────
def earlier(c, gid, s):
    """The guest's approval the parts can stand on, and why not when there is none: their approval of the
    round the parts were split from, of the review record the ledger still holds for that round."""
    of, n, p = s["of"], s["round"], s["parent"]
    if n is None:
        return None, f"{of} never went for review, so there is no approval to carry"
    a = c.execute("SELECT * FROM approval WHERE guest=? AND slug=? AND round=?", (gid, of, n)).fetchone()
    if not a:
        return None, f"they have not approved round {n} of {of}"
    if p is None or p["round"] != n:
        at = f"is at round {p['round']} now" if p is not None else "is not in the ledger"
        return None, f"the parts were split from round {n} of {of}, and its review {at}"
    if sha(p["record"]) != a["sha256"]:
        return None, f"the review record of round {n} of {of} is not the one they signed"
    return a, None


def carries(s, row, a):
    """Whether one part is shown as unchanged, and why not: the proof says it is an unbroken slice of the
    round, that round is the one approved, and the edit it was sliced from is the one that round's record
    names."""
    b = block(row) or {}
    if a is None:
        return False, None
    if b.get("verdict") != "slice" or b.get("carries") is not True:
        return False, b.get("reason") or "its proof does not say it is an unchanged slice"
    edit = (review.record(s["parent"]).get("edit") or {}).get("edl.json")
    if b.get("round") != a["round"] or not edit or b.get("edit") != edit:
        return False, "it was not split from the edit that round was rendered from"
    return True, None


def cite(c, g, s, a, client=None):
    """What each part's approval says of the whole recording's: its slug and round, and, when the guest
    approved it, the archive key of that approval, the hash of its bytes and the hash of the review record
    it signed. The copy is read from the archive and held to the ledger's, so the parts cite an approval
    this engine took; no copy to cite is a reason not to send."""
    gid, of = g["id"], s["of"]
    base = {"slug": of, "round": s["round"], "approval": None, "sha256": None, "review": None, "at": None}
    if a is None:
        return base
    keys = (review.key(gid, of, "approval.json"), review.old_key(gid, "approval.json"))
    try:
        client = client or archive.Client()
        for key in keys:
            data = client.get_bytes(key, timeout=20)
            try:
                doc = json.loads(data) if data else None
            except ValueError:
                doc = None
            if not isinstance(doc, dict):
                continue
            rev, sig = doc.get("review") or {}, doc.get("signature") or {}
            same = (rev.get("slug"), rev.get("round"), sig.get("sha256"), doc.get("at")) == (
                of,
                a["round"],
                a["sha256"],
                a["at"],
            )
            if same:
                return {**base, "approval": key, "sha256": sha(data), "review": a["sha256"], "at": a["at"]}
    except archive.ArchiveError as e:
        raise PartsError(f"The archive could not be read for {g['name']}'s approval of {of}: {e}") from None
    raise PartsError(
        f"{g['name']}'s approval of round {a['round']} of {of} is in the ledger, but the archive holds no copy of "
        f"it for the parts to cite ({keys[0]}). Nothing was sent. `engine.py split mirror {gid} {of}` writes the "
        "copy again from the ledger; then send."
    )


def clips(row):
    """A part's clips as its round's release.json names them (review.clips_of), each with where it was
    carried from when it was a clip of the whole recording's ({"from", "index", "file"}, the file being its
    name in that render, which is what the guest's choice was made under)."""
    raw = review.release_of(row).get("clips") or []
    out = []
    for cl, was in zip(review.clips_of(row), raw):
        had = was.get("carried")
        out.append({**cl, "carried": had if isinstance(had, dict) and had.get("file") else None})
    return out


def look(c, g, s, st=None):
    """Every part of a split as one guest is shown it: the list the two pages, the signature and the
    approval's record are all made from, so they cannot disagree. For each part: its review, title, summary
    and length; whether it is shown as unchanged (`carried`) and why not; its approval when its round is
    approved already; the things to tick (`asks`: where it divides or the whole edit, the title, the
    summary, each seam); and its clips, each with the choice made before (`before`) or none, which means it
    is asked. `a` is the approval they stand on and `cites` what their approvals will say of it, as it was
    when the split was sent, or as it would be now.

    A part is unchanged only under a sending that cites the approval it stands on: sent while the guest had
    not approved the whole recording, every part stays a full review, whatever is approved afterwards, so
    the page, the ticks and the record cannot come apart from what was sent."""
    gid = g["id"]
    st = st or standing(c, gid, s)
    a, why = earlier(c, gid, s)
    sent = detail(st["sent"])
    if a is not None and st["sent"] is not None and (sent.get("cites") or {}).get("approval") is None:
        a, why = None, f"the parts were sent before they had approved {s['of']} whole"
    n = s["n"] or len(s["rows"])
    then = review.clips_of(s["parent"]) if a is not None else []
    vetoed = set(json.loads(a["vetoed"])) if a is not None else set()
    # What the recording kept between two parts and no part has (the proof's whole.dropped, which every
    # part's record carries): read from the records being signed, which agree (splits), and asked at the
    # part it comes before when that part waits, else at the waiting part nearest before it, so a stretch
    # left out beside a part already signed is still shown and ticked under a record that names it.
    waits = [r["slug"] for r in st["pending"]]
    drops = {}
    for row in st["pending"] or s["rows"]:
        for before, d in dropped_of(row).items():
            drops.setdefault(before, d)
    order = {r["slug"]: (block(r) or {}).get("part") for r in s["rows"]}
    at = {}  # the part each stretch is asked at
    for before in drops:
        kb = order.get(before)
        if before in waits or not waits:
            at.setdefault(before, []).append(before)
            continue
        earlier_ = [x for x in waits if type(order.get(x)) is int and type(kb) is int and order[x] < kb]
        at.setdefault(earlier_[-1] if earlier_ else waits[0], []).append(before)
    parts = []
    for row in s["rows"]:
        b = block(row) or {}
        slug, k = row["slug"], b.get("part")
        ep = review.release_of(row).get("episode") or {}
        ok, whynot = carries(s, row, a)
        title = review.title_of(row)
        heard = b.get("heard") if isinstance(b.get("heard"), dict) else None
        asks = []
        if ok:
            what = f"Part {k} of {n} "
            if heard and "from" in heard and "to" in heard:
                what += (
                    f"runs from {review.mmss(heard['from'])} to {review.mmss(heard['to'])} of the episode you approved"
                )
            else:
                what += "begins and ends where it does"
            asks.append({"key": f"divide:{slug}", "kind": "divide", "what": what})
        else:
            asks.append(
                {
                    "key": f"edit:{slug}",
                    "kind": "edit",
                    "what": f"Part {k} of {n}, the whole of it, as round {row['round']}",
                }
            )
        for before in at.get(slug, []):  # each a thing to see and to approve by itself
            gone, kb = drops[before], order.get(before)
            words = " ".join(str(w) for w in gone.get("words") or [])
            where = f"between part {kb - 1} and part {kb}" if type(kb) is int and kb > 1 else f"before {before}"
            short = f"{stretch(gone.get('seconds'))} left out {where}"
            asks.append(
                {
                    "key": f"dropped:{before}",
                    "kind": "dropped",
                    "what": short + (f": \u201c{words}\u201d" if words else ", with no words in them"),
                    "short": short,
                    "words": words,
                }
            )
        asks.append({"key": f"title:{slug}", "kind": "title", "what": f"Part {k}\u2019s title, \u201c{title}\u201d"})
        if ep.get("summary"):
            asks.append({"key": f"summary:{slug}", "kind": "summary", "what": f"Part {k}\u2019s summary"})
        seams = []
        for i, x in enumerate(b.get("additions") or []):
            if not isinstance(x, dict):
                continue
            where = "start" if x.get("at") == "start" else "end" if x.get("at") == "end" else "middle"
            secs = float(x.get("seconds") or 0)
            what = (
                f"The join at the {where} of part {k}"
                if x.get("allowed")
                else f"An addition at the {where} of part {k}"
            )
            if x.get("speaker"):
                what += f", said by {x['speaker']}"
            if x.get("generated"):
                what += " in a generated voice"
            seam = {
                **x,
                "key": f"seam:{slug}:{i}",
                "kind": "seam",
                "what": f"{what} ({secs:.0f} seconds)",
                "where": where,
            }
            seams.append(seam)
            asks.append(seam)
        mine = []
        for cl in clips(row):
            had = cl["carried"]
            before = None
            if ok and had and any(x["file"] == had["file"] for x in then):
                before = "vetoed" if had["file"] in vetoed else "kept"
            mine.append({**cl, "before": before, "key": f"clip:{slug}:{cl['index']}"})
        parts.append(
            {
                "row": row,
                "slug": slug,
                "k": k,
                "n": n,
                "title": title,
                "summary": ep.get("summary"),
                "afterword": ep.get("afterword"),
                "seconds": ep.get("duration"),
                "proof": b,
                "carried": ok,
                "why": whynot or why,
                "reviewed": a is not None,
                "approval": review.approval(c, gid, row),
                "pending": any(r["slug"] == slug for r in st["pending"]),
                "asks": asks,
                "seams": seams,
                "clips": mine,
            }
        )
    cites = sent.get("cites") or {
        "slug": s["of"],
        "round": s["round"],
        "approval": None,
        "sha256": None,
        "review": a["sha256"] if a is not None else None,
        "at": a["at"] if a is not None else None,
    }
    dropped = sum(float(d.get("seconds") or 0) for d in drops.values())
    return {"parts": parts, "a": a, "why": why, "cites": cites, "n": n, "dropped": dropped}


def consent_ask(c, g):
    """The consent sentence as a thing to tick, for a guest who needs it and once it is written."""
    v = sentence(c) if needs_consent(c, g) else None
    if not v:
        return None
    return {
        "key": "consent",
        "kind": "consent",
        "what": f"The consent sentence, version {v['n']}: \u201c{v['text']}\u201d",
        "n": v["n"],
        "sha256": v["sha256"],
        "text": v["text"],
    }


# ─── the hosts: sending, approving ───────────────────────────────────────────
def cannot_send(c, g, s, st):
    """Why a host cannot send this split to this guest now, as sentences; none when they can."""
    why = []
    if st["state"] == "unsettled":
        why.append(s["why"][0].upper() + s["why"][1:] + ".")
    if st["state"] == "signed":
        why.append(f"{g['name']} has approved every part as it stands; there is nothing to send.")
    if not g["address"]:
        why.append(f"There is no address for {g['name']}.")
    if not g["signed_version"]:
        why.append(f"{g['name']} has not signed the release, and the office shows them no episode until they have.")
    gap = consent_gap(c, g)
    if gap:
        why.append(gap)
    return why


def send(c, g, of, who, ip=None, ua=None, client=None, again=False):
    """A host sends the split to the guest: the one act that opens the guest's page for the rounds in hand.
    Recorded with who and when, the rounds and the hash of each part's record, what the parts' approvals
    will cite of the whole recording's, and the version of the consent sentence the page will show. The
    mail is guests.send_split's, which calls this. Returns (the split, where it stands now, whether it had
    been sent before).

    Rounds that are open already, with their mail gone, are sent a second time only when the host says so
    (`again`): a form pressed twice, or pressed on a page made before the other host sent it, writes to
    nobody."""
    s = the_split(c, g["id"], of)
    if not s:
        raise PartsError("No such split for this guest")
    st = standing(c, g["id"], s)
    why = cannot_send(c, g, s, st)
    if why:
        raise PartsError(" ".join(why))
    if st["state"] == "open" and detail(st["sent"]).get("mailed") and not again:
        raise PartsError(
            f"These rounds were sent to {g['name']} already, by {st['sent']['who']} on {when(st['sent']['at'])}, "
            "and the mail went. To write to them again, tick the box that says so on the page as it is now."
        )
    a, _ = earlier(c, g["id"], s)
    v = sentence(c) if needs_consent(c, g) else None
    kept = {
        "parts": s["n"],
        "cites": cite(c, g, s, a, client),
        "consent": v["n"] if v else None,
        "records": records_of(s),
    }
    c.execute(
        "INSERT INTO split_turn (guest, parent, kind, rounds, detail, who, ip, ua, at) VALUES (?,?,?,?,?,?,?,?,?)",
        (g["id"], s["of"], "sent", rounds_key(s), json.dumps(kept), who, ip, (ua or "")[:300], ledger.now()),
    )
    ledger.event(c, "split:sent", who, detail={"of": s["of"], "rounds": rounds_of(s), "ip": ip}, guest=g["id"])
    return s, standing(c, g["id"], s), st["first"] is not None


def cannot_withdraw(c, g, s, st):
    """Why a host cannot take this split back from this guest now; None when they can."""
    if not st["first"]:
        return f"{s['of']} {in_parts(s)} has not been sent to {g['name']}; there is nothing to take back."
    if st["withdrawn"] is not None:
        return f"{s['of']} {in_parts(s)} was taken back already, on {when(st['withdrawn']['at'])}."
    if not st["seen"]:
        return f"{g['name']} refused the split, and {s['of']} stands whole; there is nothing to take back."
    if not st["pending"]:
        return (
            f"{g['name']} has approved every part as it stands. An approval is not taken back from here: talk to "
            "them, and put up a new round if something has to change."
        )
    return None


def withdraw(c, g, of, who, ip=None, ua=None):
    """A host takes back a split that was sent and is not all signed: recorded with who and when, as the
    last word on it. The guest's page closes, the whole recording stands in their office as it was (approved,
    if they had approved it), and nothing reminds them of the parts. Sending it again opens it again. What
    the guest has signed stays on record. Returns what the hosts and the issue are told; `engaged` is why
    the guest is written to (guests.withdraw_split), None when they are not."""
    s = the_split(c, g["id"], of)
    if not s:
        raise PartsError("No such split for this guest")
    st = standing(c, g["id"], s)
    why = cannot_withdraw(c, g, s, st)
    if why:
        raise PartsError(why)
    did = engaged(c, g["id"], s)
    kept = {"why": "host", "engaged": did, "told": True}
    c.execute(
        "INSERT INTO split_turn (guest, parent, kind, rounds, detail, who, ip, ua, at) VALUES (?,?,?,?,?,?,?,?,?)",
        (g["id"], s["of"], "withdrawn", rounds_key(s), json.dumps(kept), who, ip, (ua or "")[:300], ledger.now()),
    )
    ledger.event(c, "split:withdrawn", who, detail={"of": s["of"], "rounds": rounds_of(s), "ip": ip}, guest=g["id"])
    parent = s["parent"]
    return {
        "of": s["of"],
        "parts": s["n"],
        "rounds": rounds_said(s),
        "engaged": did,
        "whole": None if parent is None else "approved" if review.approval(c, g["id"], parent) else "waiting",
        "turn": turns(c, g["id"], s["of"])[-1],
    }


def closures(c, gid):
    """The splits of a guest's that the engine closed (`whole_moved`) and the hosts have not been told of."""
    rows = c.execute(
        "SELECT * FROM split_turn WHERE guest=? AND kind='withdrawn' AND who=? ORDER BY id", (gid, ENGINE)
    ).fetchall()
    return [t for t in rows if not detail(t).get("told")]


def lost_key(s):
    return s["of"] + " lost " + " ".join(f"{r['slug']}:{r['round']}" for r in s["rows"])


def lost_news(c, g, s):
    """Whether a part that lost its proof is news for the hosts now: a review once seen as a part whose
    record in hand no longer says so, first seen lately, and not said of these rounds before."""
    if not s["lost"] or min(review._age(r["seen_at"]) for r in s["rows"]) > review.RECENT.total_seconds():
        return False
    said = c.execute(
        "SELECT 1 FROM event WHERE guest=? AND what='split:unsettled' AND detail LIKE ?",
        (g["id"], f'%"key": {json.dumps(lost_key(s))}%'),
    ).fetchone()
    return not said


def can_set_aside(c, gid, s):
    """The parts of a split a host may set aside: any of them, while the parts do not make one split for a
    reason that a part left from an earlier split can be (they disagree on how many there are or on the
    round, two claim one place, or one has lost its proof). Not while a part is merely still to come."""
    return list(s["rows"]) if s["why"] and s["kind"] not in ("missing", "dropped") else []


def set_aside(c, g, slug, who, ip=None, ua=None):
    """A host sets one part aside: a review left in the ledger by an earlier split, which the archive still
    names and which keeps the other parts from being one split. Recorded with who and when, for the record
    the part then has; it stays a part, held from its guest, and belongs to no split until a new record of
    it arrives. Returns what the host is told."""
    gid = g["id"]
    row = review.current(c, gid, str(slug or ""))
    if row is None or block(row) is None:
        raise PartsError(f"{slug or 'That'} is not a part among {g['name']}'s reviews")
    s = split_of(c, gid, row)
    if s is None:
        raise PartsError(f"{row['slug']} is set aside already")
    if not any(r["slug"] == row["slug"] for r in can_set_aside(c, gid, s)):
        raise PartsError(
            f"{row['slug']} is one of the parts of {s['of'] or 'a split'} as it stands; a part is set aside only "
            "when it is left from an earlier split and keeps the others from being one"
        )
    kept = {"slug": row["slug"], "round": row["round"], "sha256": sha(row["record"])}
    c.execute(
        "INSERT INTO split_turn (guest, parent, kind, rounds, detail, who, ip, ua, at) VALUES (?,?,?,?,?,?,?,?,?)",
        (
            gid,
            s["of"],
            "aside",
            json.dumps({row["slug"]: row["round"]}),
            json.dumps(kept),
            who,
            ip,
            (ua or "")[:300],
            ledger.now(),
        ),
    )
    ledger.event(c, "split:aside", who, detail={"of": s["of"], **kept, "ip": ip}, guest=gid)
    now = the_split(c, gid, s["of"])
    return {"of": s["of"], "slug": row["slug"], "round": row["round"], "why": now["why"] if now else None}


# ─── the copies in the archive ───────────────────────────────────────────────
def _is(data, a, slug):
    """Whether bytes from the archive are approval.json of this approval: its episode, round, record and
    moment, as `cite` holds a copy to the ledger."""
    try:
        doc = json.loads(data) if data else None
    except ValueError:
        return False
    if not isinstance(doc, dict):
        return False
    rev, sig = doc.get("review") or {}, doc.get("signature") or {}
    return (rev.get("slug"), rev.get("round"), sig.get("sha256"), doc.get("at")) == (
        slug,
        a["round"],
        a["sha256"],
        a["at"],
    )


def copies_of(c, g, s):
    """Every record of a split the archive should hold, from the ledger: for each part its guest has
    approved, approval.json and approval.html; for each part a host has approved, hosts.json; and the
    approval of the whole recording that the parts cite. Each is (key, bytes, content type, exact, a), or
    (key, None, why it cannot be made) for one the ledger cannot make again. `exact` says the bytes are the
    ones written when the approval was made; a record from before the ledger kept them is made again from
    what it holds now, and is then written only where the archive has no copy of that approval at all."""
    gid, out = g["id"], []

    def approval_of(row, a):
        slug = row["slug"]
        kept = a["record_json"] if "record_json" in a.keys() else None
        if kept:
            out.append((review.key(gid, slug, "approval.json"), kept.encode("utf-8"), "application/json", True, a))
        elif (a["round"], a["sha256"]) == (row["round"], sha(row["record"])):
            data = json.dumps(review.approval_record(c, g, row, a), indent=1).encode("utf-8")
            out.append((review.key(gid, slug, "approval.json"), data, "application/json", False, a))
        else:
            out.append(
                (
                    review.key(gid, slug, "approval.json"),
                    None,
                    f"the ledger no longer holds the review record of round {a['round']} of {slug}, which that "
                    "approval was of, and did not keep the record itself",
                )
            )
        if a["html"]:
            page = a["html"].encode("utf-8")
            out.append((review.key(gid, slug, "approval.html"), page, "text/html; charset=utf-8", True, a))

    whole, _ = earlier(c, gid, s)
    if whole is not None:
        approval_of(s["parent"], whole)
    for row in s["rows"]:
        a = review.approval(c, gid, slug=row["slug"])
        if a:
            approval_of(row, a)
        if hosts_of(c, row):
            data = json.dumps(review.hosts_record(c, g, row), indent=1).encode("utf-8")
            out.append((f"episodes/{row['slug']}/review/hosts.json", data, "application/json", True, None))
    return out


def mirror(c, g, of, client=None, dry_run=False, who="engine"):
    """The archive's copies of a split's records, held to the ledger's and written where they are missing
    (`engine.py split mirror`): a copy that did not get there when it was made (release._put and
    review.mirror_hosts go on without it) is what keeps `episode.py approve` from reading a part, or a host
    from sending the split. Nothing is written where the archive has the ledger's bytes, so it can be run
    again and again; `dry_run` writes nothing and says what would be. Returns [(key, state, detail)], the
    state one of "there", "written", "missing" (a dry run, or a write that failed) and "cannot"."""
    s = the_split(c, g["id"], of)
    if not s:
        raise PartsError(f"No recording called {of} is in parts for {g['name']}")
    out = []
    try:
        client = client or archive.Client()
        for key, data, *more in copies_of(c, g, s):
            if data is None:
                out.append((key, "cannot", more[0]))
                continue
            ctype, exact, a = more
            has = client.get_bytes(key, timeout=20)
            if has == data or (has is not None and not exact and _is(has, a, key.split("/")[-2])):
                out.append((key, "there", None))
                continue
            was = "the archive has no copy" if has is None else "the archive's copy is not this record"
            if dry_run:
                out.append((key, "missing", was))
                continue
            try:
                client.put_bytes(key, data, ctype)
            except archive.ArchiveError as e:
                out.append((key, "missing", f"{was}, and writing it failed: {str(e)[:200]}"))
                continue
            ledger.event(c, "split:mirrored", who, detail={"of": s["of"], "key": key, "was": was}, guest=g["id"])
            if not exact:  # an approval from before the ledger kept the bytes: the same record, made again
                was += "; made again from the ledger, so a split sent before this cites the copy that was lost"
            out.append((key, "written", was))
    except archive.ArchiveError as e:
        raise PartsError(f"The archive could not be read for {g['name']}'s records of {of}: {e}") from None
    return out


def hosts_of(c, row):
    """The hosts' approvals of a part's round in hand, whichever guest's page they were made on."""
    return c.execute(
        "SELECT * FROM host_approval WHERE slug=? AND round=? ORDER BY id", (row["slug"], row["round"])
    ).fetchall()


def hosts_left(c, s):
    """The hosts the split still waits for: those some part's round waits for."""
    left = []
    for row in s["rows"]:
        left += [h for h in review.waiting_hosts(hosts_of(c, row)) if h not in left]
    return [h for h in review.hosts() if h in left]


def approve_as_host(c, g, of, host, who, ip, ua, client=None):
    """One host's approval of every part's round in hand, from the split's page: a row to a part, as a host's
    approval of any round is kept and mirrored (review.approve_as_host), so the pipeline reads a part's as it
    reads any other. Returns what the issue is told."""
    s = the_split(c, g["id"], of)
    if not s:
        raise PartsError("No such split for this guest")
    if s["why"]:
        raise PartsError(s["why"][0].upper() + s["why"][1:] + "; approve when every part is in.")
    if host not in review.hosts():
        raise PartsError(f"This engine's hosts are {' and '.join(review.hosts())}; you are {who}")
    todo = [r for r in s["rows"] if not any(x["host"] == host for x in hosts_of(c, r))]
    if not todo:
        raise PartsError(f"You approved every part {in_parts(s)} already")
    for row in todo:
        review.approve_as_host(c, g, row["slug"], host, who, ip, ua, client)
    return _hosts_told(c, g, s, host)


def force_as_host(c, g, of, host, who, ip, client=None):
    """A host who has approved every part goes ahead without the hosts who have not, for each part that still
    waits (review.force_as_host): for this split's rounds in hand, and no other."""
    s = the_split(c, g["id"], of)
    if not s or s["why"]:
        raise PartsError("No split here to go ahead with")
    if any(not any(x["host"] == host for x in hosts_of(c, r)) for r in s["rows"]):
        raise PartsError("Approve the parts yourself first")
    left = hosts_left(c, s)
    todo = [r for r in s["rows"] if review.waiting_hosts(hosts_of(c, r))]
    if not left or not todo:
        raise PartsError("The parts are not waiting for a host")
    for row in todo:
        # A host's approval of a round is one row, under the guest whose page it was made on; with two guests on
        # one recording that may be the other, and going ahead is recorded where the approval is.
        mine = next(x for x in hosts_of(c, row) if x["host"] == host)
        under = c.execute("SELECT * FROM guest WHERE id=?", (mine["guest"],)).fetchone()
        review.force_as_host(c, under, row["slug"], host, who, ip, client)
    return _hosts_told(c, g, s, host, without=left)


def _hosts_told(c, g, s, host, without=None):
    done = [h for h in review.hosts() if all(any(x["host"] == h for x in hosts_of(c, r)) for r in s["rows"])]
    return {
        "host": host,
        "of": s["of"],
        "parts": s["n"],
        "rounds": rounds_said(s),
        "approved": done,
        "waiting": hosts_left(c, s),
        "without": without or [],
        "guest_approved": standing(c, g["id"], s)["state"] == "signed",
    }


# ─── the guest: the signature, and what is not right ─────────────────────────
def _open(c, g, of, form):
    """The split a guest's form is about, open and as the form saw it; or the sentence that says why not."""
    s = the_split(c, g["id"], of)
    st = standing(c, g["id"], s) if s else None
    if not s or not st["seen"]:
        raise PartsError("Nothing here to approve yet")
    if st["state"] == "signed":
        raise PartsError("You approved every part already")
    if st["state"] != "open":
        raise PartsError("This is with James and Abrar just now; you will get an email when it is here again")
    for row in st["pending"]:
        if str(form.get(f"round:{row['slug']}") or "") != str(row["round"]):
            raise PartsError("The parts have changed since this page was made; look at it again, then approve")
    return s, st


def sign(c, g, form, ip, ua, client=None):
    """The guest's approval of the split: every new thing ticked, each new clip allowed or refused, the
    consent sentence ticked where their release lacks the clause, their name and their signature. One
    signature, kept as the review's is (review.approve), in one row to each part that waited, all or none;
    then the copies into each part's folder and the one mail. Returns (the split, the approvals, the archive
    keys by part, whether the mail went)."""
    gid = g["id"]
    s, st = _open(c, g, form.get("of"), form)
    seen = look(c, g, s, st)
    waits = [p for p in seen["parts"] if p["pending"]]
    ask = consent_ask(c, g)
    if needs_consent(c, g) and not ask:
        raise PartsError("The consent sentence is not written yet; James and Abrar have this to finish first")
    if any(p["carried"] for p in waits) and not seen["cites"].get("approval"):
        # Never "unchanged" without the approval it stands on cited by key and hash (`look` sees to it).
        raise PartsError("This is with James and Abrar just now; you will get an email when it is here again")
    name = " ".join((form.get("name") or "").split())[:80]
    if len(name) < 2:
        raise PartsError("Type your full name")
    for p in waits:
        for x in p["asks"]:
            if form.get(f"ok:{x['key']}") != "yes":
                raise PartsError(
                    f"Not ticked: {x.get('short') or x['what']}. Each new thing is ticked on its own; if one is not right, say so "
                    "under \u201cNot right?\u201d instead of signing."
                )
        for cl in p["clips"]:
            if cl["before"] is None and form.get(cl["key"]) not in ("use", "drop"):
                raise PartsError(f"Say whether clip {cl['index']} of part {p['k']} may be used: {cl['title']}")
    if ask and (form.get("ok:consent") != "yes" or str(form.get("consent") or "") != str(ask["n"])):
        raise PartsError("Tick the consent sentence above the signature; without it the episode cannot go out in parts")
    if form.get("agree") != "yes":
        raise PartsError("Tick the box to approve the parts")
    try:
        png = release.normalise_png(release.check_png(form.get("signature")))
    except release.ReleaseError as e:
        raise PartsError(str(e)) from None
    at, sent = ledger.now(), st["sent"]
    c.execute("BEGIN IMMEDIATE")
    try:
        for p in waits:
            row = p["row"]
            new = [{"kind": x["kind"], "what": x["what"], "answer": "approved"} for x in p["asks"]]
            kept = {"carried": [], "new": []}
            vetoed = []
            for cl in p["clips"]:
                if cl["before"] is None:
                    answer = "kept" if form.get(cl["key"]) == "use" else "vetoed"
                    what = f"Clip {cl['index']} of part {p['k']}, \u201c{cl['title']}\u201d"
                    new.append({"kind": "clip", "what": what, "answer": "approved" if answer == "kept" else "refused"})
                    kept["new"].append({"file": cl["file"], "title": cl["title"], "answer": answer})
                else:
                    answer = cl["before"]
                    kept["carried"].append(
                        {
                            "file": cl["file"],
                            "parent_file": cl["carried"]["file"],
                            "title": cl["title"],
                            "answer": answer,
                        }
                    )
                if answer == "vetoed":
                    vetoed.append(cl["file"])
            if ask:
                new.append({"kind": "consent", "what": ask["what"], "answer": "approved"})
            doc = {
                "of": s["of"],
                "part": p["k"],
                "parts": p["n"],
                "verdict": p["proof"].get("verdict"),
                "carries": p["proof"].get("carries") is True,
                "shown": "unchanged" if p["carried"] else "in full",
                # Only a part shown as unchanged stands on the approval of the whole recording, and only it
                # cites one. A part watched through and signed for itself names the recording and no more,
                # so nothing later holds it to a file it never rested on (arrive.check_part, stage.cited).
                "parent": seen["cites"] if p["carried"] else {**seen["cites"], **dict.fromkeys(CITED)},
                "new": new,
                "clips": kept,
                "consent": {"version": ask["n"], "sha256": ask["sha256"], "text": ask["text"]} if ask else None,
                "sent": {"by": sent["who"], "at": sent["at"]},
                "with": [q["slug"] for q in waits],
            }
            c.execute(
                "INSERT INTO approval (guest, slug, round, vetoed, name, address, png, ip, ua, at, sha256, split) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    gid,
                    row["slug"],
                    row["round"],
                    json.dumps(vetoed),
                    name,
                    g["address"],
                    png,
                    ip,
                    (ua or "")[:300],
                    at,
                    sha(row["record"]),
                    json.dumps(doc),
                ),
            )
    except BaseException:
        c.execute("ROLLBACK")
        raise
    c.execute("COMMIT")
    rows = [p["row"] for p in waits]
    done = [review.approval(c, gid, row) for row in rows]
    for row, a in zip(rows, done):
        ledger.event(
            c,
            "guest:approved",
            g["address"],
            detail={
                "slug": row["slug"],
                "round": row["round"],
                "vetoed": json.loads(a["vetoed"]),
                "name": name,
                "ip": ip,
                "split": s["of"],
            },
            guest=gid,
        )
    page = html_copy(c, g, s, rows, done)  # the one copy, as signed, of every part it covered
    for a in done:
        c.execute("UPDATE approval SET html=? WHERE id=?", (page, a["id"]))
    done = [review.keep_record(c, g, row, review.approval(c, gid, row)) for row in rows]
    keys = {row["slug"]: review.copies(c, g, row, a, client) for row, a in zip(rows, done)}
    return s, done, keys, send_copy(c, g, s, rows, done)


def refuse(c, g, form, ip, ua):
    """The guest says a new thing is not right, or that the episode should go out whole: nothing is signed,
    the hosts are told (guests.py: by mail and on the issue), and the page asks again when a host sends it
    again, after a new round or as it stands. Returns what the hosts are told."""
    s, st = _open(c, g, form.get("of"), form)
    seen = look(c, g, s, st)
    whole = form.get("whole") == "yes"
    items = [
        {"key": x["key"], "kind": x["kind"], "what": x["what"]}
        for p in seen["parts"]
        if p["pending"]
        for x in p["asks"]
        if form.get(f"no:{x['key']}") == "yes"
    ]
    text = "\n".join(" ".join(ln.split()) for ln in (form.get("text") or "").strip().splitlines()).strip()
    text = text[: review.NOTE_MAX]
    if not whole and not items:
        raise PartsError("Tick what is not right, or the last box if the episode should go out whole")
    if len(text) < 2:
        raise PartsError("Say in a few words what should change")
    kept = {"whole": whole, "items": items, "text": text}
    c.execute(
        "INSERT INTO split_turn (guest, parent, kind, rounds, detail, who, ip, ua, at) VALUES (?,?,?,?,?,?,?,?,?)",
        (
            g["id"],
            s["of"],
            "refused",
            rounds_key(s),
            json.dumps(kept),
            g["address"],
            ip,
            (ua or "")[:300],
            ledger.now(),
        ),
    )
    ledger.event(
        c,
        "guest:split:refused",
        g["address"],
        detail={"of": s["of"], "whole": whole, "items": [x["key"] for x in items], "text": text[:200], "ip": ip},
        guest=g["id"],
    )
    stands = bool(whole and s["parent"] is not None and review.approval(c, g["id"], s["parent"]))
    return {
        "of": s["of"],
        "parts": s["n"],
        "rounds": rounds_said(s),
        "whole": whole,
        "stands": stands,
        "items": [x["what"] for x in items],
        "text": text,
    }


# ─── the signed copy ─────────────────────────────────────────────────────────
APPROVAL_MAIL = """Hello {first},

You approved your episode going out {in_parts} on {when}, through {host}: {titles}. {clips}

The copy attached is your record of it: each part, each new thing you approved, your signature, and what was
recorded with it. The same copy is in AgentSee's archive. James and Abrar now have what they need to put the
parts out, and each carries the number they give it."""


def _answers(a):
    return json.loads(a["split"]) if a["split"] else {}


def html_copy(c, g, s, rows, done):
    """The signed copy as one HTML file: each part with what it stands on, each new thing and its answer, the
    clips, the signature as an image, the record."""
    a = done[0]
    held = seymour.of_approval(c, g["id"])
    style = (
        "body{font:16px/1.55 Georgia,'Times New Roman',serif;color:#1a1a1a;background:#fff;margin:0;padding:2rem 1.2rem}"
        "main{max-width:40rem;margin:0 auto}h1{font-size:1.7rem}h2{font-size:1.15rem;margin:1.5rem 0 .3rem}"
        "h3{font-size:1rem;margin:1rem 0 .2rem}"
        ".signature{margin:1rem 0;max-width:15rem}.signature img{display:block;width:100%;height:auto;border-bottom:1px solid #333}"
        "figcaption{font-size:.9rem;margin-top:.3rem}table{border-collapse:collapse;font-size:.9rem}"
        "td{padding:.2rem .8rem .2rem 0;vertical-align:top;overflow-wrap:anywhere}td:first-child{color:#555;white-space:nowrap}"
        "blockquote{margin:.6rem 0;padding-left:.9rem;border-left:3px solid #999}"
    )
    body, rec = "", []
    doc = _answers(a)
    # the approval of the whole recording, as a part shown unchanged cites it: a part signed in full cites none
    cites = next(
        (p for p in (_answers(x).get("parent") or {} for x in done) if p.get("review")), doc.get("parent") or {}
    )
    if cites.get("review"):
        body += (
            f"<p>The parts are of the episode {esc(a['name'])} approved as review round {cites.get('round')} on "
            f"{esc(when(cites.get('at')))}. That approval is {esc(cites.get('approval'))} in AgentSee's archive, "
            f"sha256 {esc(cites.get('sha256'))}.</p>"
        )
    for row, x in zip(rows, done):
        d = _answers(x)
        title = review.title_of(row)
        new = "".join(
            f"<li>{esc(i['what'])}: <b>{esc(i['answer'])}</b></li>"
            for i in d.get("new") or []
            if i["kind"] != "consent"
        )
        cl = d.get("clips") or {}
        before = "".join(
            f"<li>{esc(i['title'])}: {'to use' if i['answer'] == 'kept' else 'not to use'}, as chosen before</li>"
            for i in cl.get("carried") or []
        )
        stands = (
            f"unchanged from round {cites.get('round')} of the whole episode, which the proof of "
            f"{esc((review.record(row).get('split') or {}).get('checked') or 'its review round')} shows"
            if d.get("shown") == "unchanged"
            else "reviewed in full"
        )
        body += (
            f"<h2>Part {d.get('part')} of {d.get('parts')}: &#8220;{esc(title)}&#8221;</h2>"
            f"<p>Review round {row['round']} of {esc((review.record(row).get('at')) or '?')}; {stands}.</p>"
            f"<h3>Approved as new</h3><ul>{new or '<li>nothing</li>'}</ul>"
            + (f"<h3>Clips from before</h3><ul>{before}</ul>" if before else "")
        )
        rec.append(
            (f"Part {d.get('part')}", f"{row['slug']}, review round {row['round']}, record sha256 {x['sha256']}")
        )
        rec.append((f"Part {d.get('part')}, copies", f"{review.key(g['id'], row['slug'], 'approval.json')} and .html"))
    if doc.get("consent"):
        v = doc["consent"]
        body += (
            f"<h2>Consent to going out in parts</h2><blockquote>{esc(v['text'])}</blockquote>"
            f"<p>Read and ticked above the signature (version {v['version']} of the sentence).</p>"
        )
        rec.append(("Consent sentence", f"version {v['version']}, sha256 {v['sha256']}"))
    if held:
        rec.append(("Seymour", f"the {held['kind']} {held['name']}, theirs since {release.stamp(held['at'])}"))
    rec += [
        ("Guest", a["name"]),
        ("Email address", f"{a['address']} (verified by a code emailed to it)"),
        ("Signed at", release.stamp(a["at"])),
        ("From", a["ip"] or ""),
        ("Device", (a["ua"] or "")[:200]),
    ]
    src = "data:image/png;base64," + base64.b64encode(a["png"]).decode()
    sig = (
        f'<figure class="signature"><img src="{src}" alt="{esc(a["name"])}&#8217;s signature" width="320" height="120">'
        f"<figcaption><b>{esc(a['name'])}</b><br>signed on {esc(when(a['at']))}</figcaption></figure>"
    )
    table = "".join(f"<tr><td>{esc(k)}</td><td>{esc(val)}</td></tr>" for k, val in rec)
    head = f"Approval of an episode {in_parts(s)}"
    return (
        '<!doctype html>\n<html lang="en-GB"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width">'
        f"<title>{esc(head)}, by {esc(a['name'])}</title><style>{style}</style></head>"
        f"<body><main><h1>{esc(head)}</h1>"
        f"<p>{esc(a['name'])} looked at each part of this episode of the AgentSee podcast through {esc(review.office())} "
        f"and approved it for publication {in_parts(s)}, as the parts are in the review rounds named here, on "
        f"{esc(when(a['at']))}. One signature covers every part.</p>{body}"
        f"<h2>Signed</h2>{sig}<h2>The record</h2><table>{table}</table></main></body></html>\n"
    )


def send_copy(c, g, s, rows, done):
    """The signed copy to the guest by mail, with a copy to the hosts: one mail for the split."""
    a = done[0]
    used = sum(len(json.loads(x["vetoed"])) for x in done)
    total = sum(len(clips(row)) for row in rows)
    if not total:
        clipline = "There are no clips with them."
    elif not used:
        clipline = f"All {total} clips may be used."
    else:
        clipline = f"{total - used} of the {total} clips may be used; {used} will not be."
    titles = "; ".join(
        f"part {_answers(x).get('part')}, \u201c{review.title_of(row)}\u201d" for row, x in zip(rows, done)
    )
    text = APPROVAL_MAIL.format(
        first=first(g), in_parts=in_parts(s), when=when(a["at"]), host=review.office(), titles=titles, clips=clipline
    )
    att = [("agentsee-approval-in-parts.html", (a["html"] or "").encode("utf-8"), "text/html")]
    try:
        msgid = mail.send(
            g["address"], f"Your approval of your episode {in_parts(s)}", text, attachments=att, copy=True
        )
    except mail.MailError as e:
        mail.record(c, "see", g["address"], "approval copy", error=e, guest=g["id"])
        return False
    mail.record(c, "see", g["address"], "approval copy", msgid, guest=g["id"])
    return True


# ─── the issue ───────────────────────────────────────────────────────────────
def _comment(env, a, text):
    import linear

    cm = linear.comment(env, a["issue"], text)
    return {"issue": a["issue"], "comment": cm["url"]}


def job_split_held(env, a, c=None):
    """The parts of a recording in the archive, held: on the guest's issue, with where the hosts look."""
    return _comment(
        env,
        a,
        f"{a['of']} is in the archive in {a['parts']} parts ({a['rounds']}); the engine saw the last of them on "
        f"{a['when']}. They are held: {a['name']} has not been told, and hears nothing until a host sends the split "
        f"from its page. {a.get('gap') or ''}".strip()
        + f" The hosts' page: {a['page']}",
    )


def job_split_sent(env, a, c=None):
    """A host sent the split to the guest: on the issue, with whether the mail went."""
    told = (
        f"{a['name']} was written to at {a['address']}."
        if a.get("mailed")
        else f"{a['name']} was not written to: {a.get('why') or 'the mail did not go'}."
    )
    return _comment(
        env,
        a,
        f"{a['who']} sent {a['of']} in {a['parts']} parts ({a['rounds']}) to {a['name']} on {a['when']}"
        f"{', again' if a.get('again') else ''}. {told} Their page asks for each new thing and one signature; "
        f"nothing goes out until they and both hosts have approved. The hosts' page: {a['page']}",
    )


def job_split_approved(env, a, c=None):
    """The guest's approval of the split, on the issue: one comment for every part, and the label."""
    import linear

    text = (
        f"{a['name']} approved {a['of']} in {a['parts']} parts ({a['rounds']}) through {review.office()} on "
        f"{a['when']}, from {a['address']}: one signature for every part. "
    )
    text += f"Clips refused: {', '.join(a['vetoed'])}. " if a.get("vetoed") else "Every clip may be used. "
    mend = f"`engine.py split mirror {a.get('gid') or '<guest>'} {a['of']}` writes them again from the ledger"
    if a.get("missing"):  # said of each copy, not of the lot: one part's may be there and another's not
        there = f"In the archive: {', '.join(a['copies'])}. " if a.get("copies") else ""
        text += (
            f"{there}Not in the archive: {', '.join(a['missing'])}. The ledger holds them, and {mend}; until then "
            "`episode.py approve` cannot read the approval of a part whose record is missing."
        )
    elif a.get("copies"):
        text += f"The records: {', '.join(a['copies'])} in the archive; `episode.py approve` reads each part's."
    else:
        text += f"The records did not reach the archive; the ledger holds them, and {mend}."
    out = _comment(env, a, text)
    return {**out, "label": linear.label_softly(env, a["issue"], "episode-approved")}


def job_split_withdrawn(env, a, c=None):
    """A split taken back from its guest, on the issue: by a host, or by the engine when a new round of the
    whole recording arrived."""
    every = f"{a['of']} in {a['parts']} parts ({a['rounds']})" if a.get("parts") else f"{a['of']} in parts"
    if a.get("round") is not None:
        return _comment(
            env,
            a,
            f"Round {a['round']} of {a['of']} reached the archive after {every} was sent to {a['name']}, so the "
            f"engine closed the split on {a['when']}: their page for the parts is shut, and round {a['round']} is "
            "with them as an ordinary round. To put it out in parts, split it again from that round and send it. "
            f"The hosts' page: {a['page']}",
        )
    told = (
        f"{a['name']} was written to, since they had {a['engaged']}."
        if a.get("engaged")
        else f"{a['name']} was not written to: they had not opened the page."
    )
    stands = {
        "approved": f" {a['of']} stands whole, as they approved it.",
        "waiting": f" {a['of']} is in their office whole again, not yet approved.",
    }.get(a.get("whole"), "")
    return _comment(
        env,
        a,
        f"{a['who']} took {every} back from {a['name']} on {a['when']}. Their page for the parts is closed and the "
        f"reminders about it stop.{stands} {told} Sending it again opens it again: {a['page']}",
    )


def job_split_unsettled(env, a, c=None):
    """A part that lost its proof, on the issue: held, and why."""
    return _comment(
        env,
        a,
        f"{a['of']} in parts is not one split that can be sent: {a['why']}. Nothing of it was said to {a['name']}. "
        f"The hosts' page: {a['page']}",
    )


def job_split_refused(env, a, c=None):
    """What the guest said is not right about the split, on the issue, in their words."""
    import linear

    if a.get("whole"):
        head = (
            f"{a['name']} would rather {a['of']} went out whole than in {a['parts']} parts, said on {a['when']}. "
            + (
                "The whole episode stands as they approved it. "
                if a.get("stands")
                else "They have not approved it whole either. "
            )
        )
    else:
        head = f"{a['name']} said on {a['when']} that something in {a['of']} in {a['parts']} parts is not right. "
    if a.get("items"):
        head += "Not right: " + "; ".join(a["items"]) + ". "
    head += (
        "Nothing was signed. Their page asks again when the split is sent again from the hosts' page, after a new "
        f"round of the part or as it stands: {a['page']}\n\n"
    )
    return _comment(env, a, head + linear.quote(a["name"], a["text"]))


def job_split_host_approved(env, a, c=None):
    """A host's approval of every part, on the issue, and whether the pipeline now has what it needs."""
    every = f"{a['of']} in {a['parts']} parts ({a['rounds']})"
    if a.get("without"):
        text = (
            f"{a['host']} went ahead with {every} without {' and '.join(a['without'])}, on the engine on "
            f"{a['when']}: {a['host']}'s approval stands for the hosts'."
        )
    elif a.get("waiting"):
        return _comment(
            env, a, f"{a['host']} approved {every} on the engine on {a['when']}; waiting for {', '.join(a['waiting'])}."
        )
    else:
        text = f"{a['host']} approved {every} on the engine on {a['when']}, the last of the hosts."
    text += (
        " The guest has approved too: `episode.py approve` has what it needs for each part."
        if a.get("guest_approved")
        else " The guest has not approved yet."
    )
    return _comment(env, a, text)


# ─── the pages ───────────────────────────────────────────────────────────────
def length(seconds):
    if not seconds:
        return ""
    m, sec = divmod(int(round(seconds)), 60)
    return f"{m} minutes" + (f" {sec} seconds" if sec else "")


def _new():
    return '<b class="isnew">New</b> '


def _tick(x, word=None):
    """One new thing's tick: its own, beside what it is of, and part of the signing form wherever it sits."""
    return (
        f'<label class="newthing"><input type="checkbox" name="ok:{esc(x["key"])}" value="yes" form="{FORM}" required> '
        f"<span>{_new()}{esc(word or x['what'])}.</span></label>"
    )


def _stated(x, word=None):
    return f'<p class="newthing"><span>{_new()}{esc(word or x["what"])}.</span></p>'


def _player(g, row, urls, host, window=None, cls="episode"):
    """A part's render in a player with its captions; `window` plays a stretch of it, (from, to) in seconds,
    which is how a seam is heard with what is either side of it (static/review.js holds it to the stretch)."""
    if not urls.get("episode.mp4"):
        return '<p class="honesty"><b>The files could not be reached just now. Try again in a minute.</b></p>'
    base = f"/guests/{g['id']}/review" if host else "/review"
    which = esc(urllib.parse.urlencode({"e": row["slug"], "r": row["round"]}))
    track = (
        f'<track kind="captions" srclang="en" label="English" default src="{base}/captions.vtt?{which}">'
        if review.CAPTIONS in (review.record(row).get("files") or {})
        else ""
    )
    poster = urls.get("thumbnail.png") or urls.get("episode-art.png")
    src, stretch = urls["episode.mp4"], ""
    if window:
        a, b = (round(float(t), 1) for t in window)
        src, stretch = f"{src}#t={a},{b}", f' data-from="{a}" data-to="{b}"'
    return (
        f'<video class="{cls}" controls playsinline preload="{"none" if window else "metadata"}"{stretch}'
        + (f' poster="{esc(poster)}"' if poster else "")
        + f' src="{esc(src)}">{track}</video>'
    )


def _window(p, x):
    """The stretch of a part to play for a seam: about half a minute before it to half a minute after. Where
    the seam starts in the render is the proof's `starts`; without it, a seam at the start is taken from
    the top and one at the end from its length back from the end."""
    secs, total = float(x.get("seconds") or 0), p["seconds"]
    starts = x.get("starts")
    if not isinstance(starts, (int, float)):
        if x["where"] == "start":
            starts = 0.0
        elif x["where"] == "end" and total:
            starts = max(0.0, float(total) - secs)
        else:
            return None
    a, b = max(0.0, starts - BEFORE), starts + secs + AFTER
    return a, min(b, float(total)) if total else b


def part_section(c, g, p, urls, asking, host=None):
    """One part on the split's page: its title, summary, length and player; what is new about it, each with
    its tick when the guest is being asked; each seam, playable with what is either side of it; its clips,
    the ones from before with the choice made then, the new ones each to allow or refuse."""
    row, k, n, gid = p["row"], p["k"], p["n"], g["id"]
    asked = asking and p["pending"]
    own = f"/guests/{gid}/review?" if host else "/review?"
    own += urllib.parse.urlencode({"e": p["slug"]})
    inner = ""
    inner += f'<p class="deck">{esc(p["summary"])}</p>' if p["summary"] else ""
    if p["afterword"]:
        inner += f'<p class="deck">{esc(p["afterword"])}</p>'
    for x in p["asks"] if p["pending"] else []:
        if x["kind"] != "dropped":
            continue
        was = "the episode you approved" if p["reviewed"] else "the episode as it was edited"
        words = f"<blockquote>{esc(x['words'])}</blockquote>" if x["words"] else ""
        inner += (
            f'<div class="seam" id="{esc(x["key"].replace(":", "-"))}"><h3>{_new()}{esc(x["short"][0].upper() + x["short"][1:])}</h3>'
            f"{words}<p>{'These words were' if x['words'] else 'This stretch, with no words in it, was'} in {was}, "
            f"and {'are' if x['words'] else 'is'} in no part: the parts divide either side of "
            f"{'them' if x['words'] else 'it'}.</p>"
            + (_tick(x, "I approve leaving this out") if asked else "")
            + "</div>"
        )
    facts = [length(p["seconds"]), f"review round {row['round']}, from {when(review.record(row).get('at'), '%-d %B')}"]
    said = ". ".join(f[0].upper() + f[1:] for f in facts if f)  # not capitalize(): it lowers the month's name
    inner += f'<p class="muted">{esc(said)}.</p>'
    inner += _player(g, row, urls, host)
    if host:
        inner += f"<p>{link(own, 'This part on its own: its notes, and its approvals')}</p>"
    else:
        inner += (
            f"<p>{link(own + '#notes', 'Leave a note on this part')}, at the moment it is about, if words in it "
            "should be cut: it is then edited again and comes back here for you.</p>"
        )
    if host:
        proof = p["proof"]
        word = (
            f"unchanged from round {proof.get('round')}, and asked only for what is new"
            if p["carried"]
            else f"in full{': ' + p['why'] if p['why'] else ''}"
        )
        inner += f'<p class="muted">{esc(first(g))} is shown this part {esc(word)}.</p>'
    if p["approval"] and not p["pending"]:
        inner += f"<p>Approved on {esc(when(p['approval']['at']))}.</p>"
    for x in p["asks"]:
        if x["kind"] in ("seam", "dropped"):  # each has its own block, with what it is about beside the tick
            continue
        inner += _tick(x) if asked else _stated(x) if p["pending"] else ""
    for x in p["seams"]:
        window = _window(p, x)
        said = f"<blockquote>{esc(x['words'])}</blockquote>" if x.get("words") else ""
        voice = ""
        if x.get("generated"):
            voice = (
                f'<p class="generated"><b>A generated voice.</b> {esc(x.get("speaker") or "The voice")} here is not a '
                "person speaking: the voice is made by a computer"
                + (f" ({esc(x['voice'])})" if x.get("voice") else "")
                + ", from words James and Abrar wrote.</p>"
            )
        if window:
            play = _player(g, row, urls, host, window, "episode seam-player") + (
                f'<p class="muted">Plays from {review.mmss(window[0])} to {review.mmss(window[1])} of part {k}: '
                "about half a minute before the join to half a minute after.</p>"
            )
        else:
            play = '<p class="muted">Where this sits in the part is not recorded; it is in the player above.</p>'
        ask = _tick(x, "I approve this join") if asked else ""
        inner += (
            f'<div class="seam" id="{esc(x["key"].replace(":", "-"))}"><h3>{_new()}{esc(x["what"])}</h3>'
            f"{play}{said}{voice}{ask}</div>"
        )
    if p["clips"]:
        figs = ""
        for i, cl in enumerate(p["clips"], 1):
            video = (
                '<video controls playsinline preload="none"'
                + (f' poster="{esc(urls[cl["poster"]])}"' if cl["poster"] and cl["poster"] in urls else "")
                + (f' src="{esc(urls[cl["file"]])}"' if cl["file"] in urls else "")
                + "></video>"
            )
            if cl["before"]:
                state = (
                    "Approved before: you allowed it." if cl["before"] == "kept" else "Refused before: it stays unused."
                )
                if host:
                    state = "From before: allowed." if cl["before"] == "kept" else "From before: refused, stays unused."
                cap = f'{i}. {esc(cl["title"])}<span class="clipstate">{state}</span>'
            elif asked:
                name = esc(cl["key"])
                cap = (
                    f"{_new()}{i}. {esc(cl['title'])}"
                    f'<span class="choose"><label><input type="radio" name="{name}" value="use" form="{FORM}" required> '
                    f'Use it</label><label><input type="radio" name="{name}" value="drop" form="{FORM}"> '
                    "Do not use it</label></span>"
                )
            elif p["approval"] and not p["pending"]:
                gone = cl["file"] in json.loads(p["approval"]["vetoed"])
                cap = f'{i}. {esc(cl["title"])}<span class="clipstate">{"Not to be used." if gone else "To be used."}</span>'
            else:
                cap = f"{_new()}{i}. {esc(cl['title'])}"
            figs += f'<figure class="clip">{video}<figcaption>{cap}</figcaption></figure>'
        head = f"<h3>Clips from part {k}</h3>"
        if asked and any(cl["before"] is None for cl in p["clips"]):
            head += "<p>A clip you refuse is not made; it is dropped, not cut again.</p>"
        inner += head + f'<div class="clips">{figs}</div>'
    return section(f"Part {k} of {n}", p["title"], inner, anchor=f"part-{k}")


def unchanged(seen):
    """How much of a split the proof says is as its guest approved it: "all" when every part is an unchanged
    slice of the round they approved, the whole of that round is in the parts and nothing was left out where
    they divide; "some" when some part is; "none". "What you approved has not changed" is said, on the page
    and in the mail, only of "all"."""
    parts = seen["parts"]
    if not any(p["carried"] for p in parts):
        return "none"
    whole = all((p["proof"].get("whole") or {}).get("complete") is True for p in parts)
    return "all" if all(p["carried"] for p in parts) and whole and not seen["dropped"] else "some"


def joins_said(seen):
    """ ", the join between the parts" for a sentence that lists what is new, when a join was made; nothing
    when the parts simply follow one another."""
    made = sum(len(p["seams"]) for p in seen["parts"])
    return (
        ""
        if not made
        else ", the join between the parts"
        if len(seen["parts"]) == 2
        else ", the joins between the parts"
    )


def unchanged_section(g, s, seen, asking):
    """What has not changed, said only from the proof and the approval it stands on; nothing when no part
    stands on an earlier approval."""
    parts, a = seen["parts"], seen["a"]
    held = [p for p in parts if p["carried"]]
    if not held or a is None:
        return ""
    n, date = a["round"], when(a["at"], "%-d %B %Y")
    dropped = seen["dropped"]
    whole = all((p["proof"].get("whole") or {}).get("complete") is True for p in parts)
    if len(held) == len(parts) and whole and not dropped:
        lead = (
            f"Every word of the episode you approved in round {n}, on {date}, is in one of the {number(len(parts))} "
            "parts, in the same order. Nothing has been taken out, and nothing has been added but the joins marked "
            "new below. This has been checked against the edit you approved, not taken on trust."
        )
    elif len(held) == len(parts) and whole:
        lead = (
            f"The {number(len(parts))} parts are the episode you approved in round {n}, on {date}, in the same order, "
            f"with nothing added but the joins marked new below, and {stretch(dropped)} left out where they "
            "divide, shown there for you to approve."
        )
    else:
        lead = (
            f"You approved this episode in round {n}, on {date}. Where a part is exactly a stretch of what you "
            "approved, it says so here; a part that has been edited since is here to watch in full."
        )
        if dropped:
            lead += f" Where the parts divide, {stretch(dropped)} of it was left out: shown there for you to approve."
    lines = ""
    for p in parts:
        heard = p["proof"].get("heard") if isinstance(p["proof"].get("heard"), dict) else None
        if p["carried"]:
            where = (
                f"{review.mmss(heard['from'])} to {review.mmss(heard['to'])} of that episode, unchanged"
                if heard and "from" in heard and "to" in heard
                else "a stretch of that episode, unchanged"
            )
        else:
            where = "edited since, so it is here to watch in full"
        lines += f"<li><b>Part {p['k']}</b>: {esc(where)}.</li>"
    return section(
        "Unchanged", "What has not changed", f'<p>{esc(lead)}</p><ul class="hosts">{lines}</ul>', "unchanged"
    )


def sign_section(c, g, s, seen, word=""):
    """The one signature under all of it, with the consent sentence above it for a guest who needs it."""
    waits = [p for p in seen["parts"] if p["pending"]]
    ask = consent_ask(c, g)
    above = ""
    if ask:
        above = (
            '<div class="consent"><p><b>One more thing to agree to.</b> The release you signed did not say an '
            "episode might go out in parts, so it is asked here.</p>"
            f"<blockquote>{esc(ask['text'])}</blockquote>"
            f'<label class="newthing"><input type="checkbox" name="ok:consent" value="yes" form="{FORM}" required> '
            "<span>I agree to this.</span></label></div>"
        )
    fields = (
        f'<input type="hidden" name="of" value="{esc(s["of"])}">'
        + "".join(f'<input type="hidden" name="round:{esc(p["slug"])}" value="{p["row"]["round"]}">' for p in waits)
        + (f'<input type="hidden" name="consent" value="{ask["n"]}">' if ask else "")
        + '<label for="approve-name">Your full name</label>'
        f'<input type="text" id="approve-name" name="name" value="{esc(g["name"])}" required maxlength="80" autocomplete="name">'
    )
    every = "each part" if len(waits) == len(seen["parts"]) else " and ".join(f"part {p['k']}" for p in waits)
    form = release.pad(
        "/review/split/approve",
        '<label class="tick"><input type="checkbox" name="agree" value="yes" required> I have looked at '
        f"{every} and each new thing above, and I approve the episode for publication {in_parts(s)}, as shown."
        '</label><p><button type="submit" class="signal">Approve and sign</button></p>'
        '<p class="muted">One signature for every part. Recorded with it: your name as typed, this email address, '
        "the time, your internet address and your device, each thing you ticked, and the hash of each part's record, "
        f"so the approval is of these cuts and no others. The copy comes to you by email.</p>{word}</form>",
        None,
        fields,
    ).replace("<form ", f'<form id="{FORM}" ', 1)
    return section("Approval", "One signature for all of it", above + form, anchor="approve")


def refuse_section(g, s, seen, word=""):
    """Where the guest says a new thing is not right, or that the episode should go out whole. Its own form:
    nothing is signed by it."""
    waits = [p for p in seen["parts"] if p["pending"]]
    boxes = "".join(
        f'<label><input type="checkbox" name="no:{esc(x["key"])}" value="yes"> {esc(x.get("short") or x["what"])}</label>'
        for p in waits
        for x in p["asks"]
    )
    whole = (
        "The split itself: I would rather the episode went out whole, as I approved it"
        if seen["a"] is not None
        else "The split itself: I would rather it went out as one episode"
    )
    boxes += f'<label><input type="checkbox" name="whole" value="yes"> {whole}</label>'
    form = (
        '<form method="post" action="/review/split/refuse" class="block note-form" data-live>'
        f'<input type="hidden" name="of" value="{esc(s["of"])}">'
        + "".join(f'<input type="hidden" name="round:{esc(p["slug"])}" value="{p["row"]["round"]}">' for p in waits)
        + "<p>If something here is not right, do not sign. Tick what it is and say what should change; James and "
        f'Abrar hear at once, change it, and this page asks you again.</p><div class="wrongs">{boxes}</div>'
        '<label for="refuse-text">What should change</label>'
        f'<textarea id="refuse-text" name="text" rows="3" maxlength="{review.NOTE_MAX}" required></textarea>'
        '<p><button type="submit">Tell James and Abrar</button></p>'
        '<p class="muted">Nothing is signed by this. A clip you would rather not have needs no message: choose '
        "\u201cDo not use it\u201d on the clip and sign. For words that should be cut from a part, leave a note on "
        f"that part instead, at the moment it is about.</p>{word}</form>"
    )
    return section("Not right?", "Say so instead of signing", form, anchor="not-right")


def _links(seen, client):
    out = {}
    for p in seen["parts"]:
        want = (
            list(review.WANT) + [cl["file"] for cl in p["clips"]] + [cl["poster"] for cl in p["clips"] if cl["poster"]]
        )
        out[p["slug"]] = review.links(p["row"], want, client)
    return out


def guest_page(c, g, s, st, msg=None, status=200, client=None):
    """The guest's page for a split that has been sent to them: "Your episode is going out in N parts"."""
    note = f'<p class="honesty"><b>{esc(msg)}</b></p>' if msg else ""
    n = s["n"] or len(s["rows"])
    head = f"Your episode is going out {in_parts(s)}"
    kicker = '<p class="kicker">The review</p>'
    if st["state"] not in SHOWN:  # a round of a part nobody has sent yet: nothing of it is shown
        body = (
            f'<article class="lead">{kicker}<h1>{esc(head)}</h1><p class="deck">James and Abrar are getting a new '
            "round of it ready. It is here as soon as they send it, and you get an email when it is.</p></article>"
            f"{note}<p>{go('/office', 'Back to the office', 'signal')}</p>"
        )
        return "The review", body, status
    seen = look(c, g, s, st)
    urls = _links(seen, client)
    asking = st["state"] == "open"
    if asking:
        opened(c, st)
    if st["state"] == "signed":
        done = max((p["approval"] for p in seen["parts"]), key=lambda x: x["at"])
        deck = (
            f"You approved {'both' if n == 2 else 'all ' + number(n)} parts on {when(done['at'])}. A copy with your "
            f"signature and the record went to {done['address']}. James and Abrar take it from here; each part "
            "carries the number they give it."
        )
    elif st["state"] == "objected":
        deck = "You said something here is not right. James and Abrar have been told, and this page asks you again once it is changed."
    else:
        same = unchanged(seen)
        joins = joins_said(seen)
        deck = (
            f"It runs long enough to be {number(n)} episodes, so that is how James and Abrar would like to put it out. "
        )
        if same == "all":
            deck += (
                "What you approved has not changed. This page shows what is new: where each part begins and ends, "
                f"its title and summary{joins}, and the new clips. "
            )
        elif same == "some":
            deck += (
                "This page says what is as you approved it and shows what is not: where each part begins and ends, "
                f"its title and summary{joins}, anything edited or left out since, and the new clips. "
            )
        else:
            deck += f"Each part is here to watch, with its title and summary{joins}, and its clips. "
        deck += "Tick each as you go, and sign once at the end. Nobody outside AgentSee sees any of it before you."
    body = f'<article class="lead">{kicker}<h1>{esc(head)}</h1><p class="deck">{esc(deck)}</p></article>{note}'
    if st["state"] == "objected":
        d = detail(st["last"])
        what = "".join(f"<li>{esc(x['what'])}</li>" for x in d.get("items") or [])
        body += section(
            "Not right",
            "With James and Abrar",
            f"<p>On {esc(when(st['last']['at']))} you said:</p><blockquote>{esc(d.get('text'))}</blockquote>"
            + (f'<ul class="hosts">{what}</ul>' if what else ""),
            anchor="not-right",
        )
    if st["state"] == "signed":
        copy = "/review/approval.html?" + urllib.parse.urlencode({"e": s["rows"][0]["slug"]})
        body += section("Approval", "Done", f"<p>{link(copy, 'Your copy')}</p>", anchor="approve")
    body += unchanged_section(g, s, seen, asking)
    for p in seen["parts"]:
        body += part_section(c, g, p, urls[p["slug"]], asking)
    if asking:
        body += seymour.guest_section(c, g, slug=s["of"]) + sign_section(c, g, s, seen) + refuse_section(g, s, seen)
    return "The review", body, status


def part_page(c, g, s, row, msg=None, status=200, client=None):
    """One part on its own, for the guest: the whole render, the words that go out with it and its notes, as
    any review has them. Its approval is the split's, on the page for every part."""
    note = f'<p class="honesty"><b>{esc(msg)}</b></p>' if msg else ""
    b = block(row) or {}
    where = address(g["id"], s["of"], anchor="approve")
    a = review.approval(c, g["id"], row)
    if a:
        inner = f"<p>You approved this part, with the others, on {esc(when(a['at']))}.</p>"
    else:
        inner = (
            f"<p>This is part {b.get('part')} of {b.get('parts')}. The parts are approved together, with one "
            "signature, on the page that shows all of them.</p>"
        )
    inner += f"<p>{go(where, 'All the parts, and the approval', 'signal')}</p>"
    body = review.round_body(c, g, row, note, client) + section("Approval", "With the other parts", inner, "approve")
    return "The review", body, status


def list_item(c, g, s, st):
    """A split in the guest's list of episodes: one thing, however many parts."""

    def item(n):
        head = f'<p class="head">{review._mark(n, st["state"] == "signed")}<b>Your episode, {in_parts(s)}</b></p>'
        href = address(g["id"], s["of"])
        if st["state"] == "signed":
            return f'<li data-state="done">{head}<p>Approved. {link(href, "The parts, and your approval")}</p></li>'
        if st["state"] == "open":
            body = f"<p>Each part and each new thing is ready to look at.</p><p>{go(href, 'Look, and approve', 'signal')}</p>"
            return f'<li data-state="current" data-next>{head}{body}</li>'
        return (
            f'<li data-state="waiting">{head}<p>With James and Abrar; you get an email when it is here again.</p></li>'
        )

    return st["state"] == "open", item


def review_page(c, g, msg=None, status=200, client=None, slug=None, of=None):
    """The guest's review page, whatever is theirs to look at (guests.py's /review). With no part of a split
    among their reviews it is review.review_page and nothing else. With one: the split's page when it is the
    one thing they have, or is named (`s=`, or `e=` naming the whole recording it replaced); a part on its own
    when one is named; any other episode of theirs as it always was; and the list when there is more than
    one thing, in which a split is one entry. A part no host has sent is not there, by any address."""
    gid = g["id"]
    rows = review.fetch(c, g, client) if g["signed_version"] else []
    if not any(review.is_part(r) for r in rows):
        return review.review_page(c, g, msg, status, client, slug, rows=rows)
    every = splits(c, gid, rows)
    mine = [(s, st) for s in every if (st := standing(c, gid, s))["seen"]]
    singles = listed(c, gid, rows)
    named = str(of or slug or "")
    if named:
        hit = next(((s, st) for s, st in mine if s["of"] == named), None)
        if hit:
            return guest_page(c, g, *hit, msg, status, client)
        if of and not msg and any(x["of"] == named and standing(c, gid, x)["withdrawn"] for x in every):
            # the link in a mail for a split that was taken back since: said, on whatever is theirs now, which
            # may be a round of the whole recording that does wait for them, so it speaks of the parts only
            msg = (
                "The page that showed this episode in parts is closed for now. Nothing about the parts is "
                "waiting for you; James and Abrar will write if it opens again."
            )
        row = next((r for r in rows if r["slug"] == named), None) if slug else None
        if row is not None and block(row) is not None and may(c, gid, row):
            s = split_of(c, gid, row, rows)
            return part_page(c, g, s, row, msg, status, client)
        if row is None or row not in singles:  # not theirs, or not theirs to see: as any unknown episode
            slug = slug or named
            if len(singles) + len(mine) == 1 and mine:
                note = msg or "That episode is not here; this one is."
                return guest_page(c, g, *mine[0], note, status if msg else 404, client)
            if row is not None:
                slug = "-"  # a part that is held: named like any episode that is not theirs
    if not slug and not singles and len(mine) == 1:
        return guest_page(c, g, *mine[0], msg, status, client)
    more = [list_item(c, g, s, st) for s, st in mine]
    return review.review_page(c, g, msg, status, client, slug, rows=singles, more=more)


# ─── the hosts' page ─────────────────────────────────────────────────────────
def _form(gid, act, of, csrf, label, cls="", muted="", confirm=False, sure="", tick="sure", more=None):
    """A host's button on the split's page. `sure` is a box that has to be ticked first, for the one that
    writes to the guest; `tick` is the name it is sent under, and `more` other fields that go with it."""
    tick = (
        f'<label class="sure"><input type="checkbox" name="{esc(tick)}" value="yes" required> {esc(sure)}</label>'
        if sure
        else ""
    )
    hidden = "".join(f'<input type="hidden" name="{esc(k)}" value="{esc(v)}">' for k, v in (more or {}).items())
    return (
        f'<form method="post" action="/guests/{gid}/review/split/{act}" class="block{" confirm" if confirm else ""}">'
        f'<input type="hidden" name="_t" value="{esc(csrf)}"><input type="hidden" name="s" value="{esc(of)}">{hidden}'
        f'{tick}<p><button type="submit" class="{cls}">{esc(label)}</button></p>'
        + (f'<p class="muted">{muted}</p>' if muted else "")
        + "</form>"
    )


def state_line(g, s, st):
    """Where a split stands with its guest, as the hosts read it."""
    name = esc(first(g))
    sent = st["sent"]
    by = f"{esc(sent['who'])} on {esc(when(sent['at']))}" if sent else ""
    mailed = "" if not sent or detail(sent).get("mailed") else "; the mail did not go"
    gone = st["withdrawn"]
    back = ""
    if gone is not None and gone["who"] == ENGINE:
        back = (
            f" <b>Closed</b> on {esc(when(gone['at']))}: round {esc(detail(gone).get('round'))} of {esc(s['of'])} "
            f"arrived after the parts were sent, so {name}&#8217;s page for the parts is shut and that round is with "
            "them as an ordinary round. To put it out in parts, split it again from that round and send it."
        )
    elif gone is not None:
        did = detail(gone).get("engaged")
        back = (
            f" <b>Taken back</b> by {esc(gone['who'])} on {esc(when(gone['at']))}: {name}&#8217;s page for the parts is "
            f"closed, and {esc(s['of'])} stands in their office as it was. "
            + (
                f"They were written to, since they had {esc(did)}."
                if did
                else "They were not written to: they had not opened the page."
            )
            + " Sending it again opens it again."
        )
    if st["state"] == "unsettled":
        return (
            f"<b>Not whole yet.</b> {coded(s['why'][0].upper() + s['why'][1:])}. {name} has not been told of it.{back}"
        )
    if st["state"] == "held" and gone is not None:
        return back.strip()
    if st["state"] == "held":
        again = " A round before this one was sent; this one has not been." if st["first"] else ""
        return f"<b>Held.</b> {name} has not been told of these rounds and hears nothing until one of you sends them.{again}"
    if st["state"] == "open":
        seen = detail(sent).get("opened")
        looked = f" {name} opened it on {esc(when(seen))}." if seen else f" {name} has not opened it yet."
        return f"<b>Sent</b> by {by}{mailed}. {name}&#8217;s page asks for each new thing and one signature.{looked}"
    if st["state"] == "signed":
        return f"<b>Approved</b> by {name}: every part, with one signature.{back}"
    d, at = detail(st["last"]), esc(when(st["last"]["at"]))
    items = "; ".join(esc(x["what"]) for x in d.get("items") or [])
    said = f"<blockquote>{esc(d.get('text'))}</blockquote>" + (f"<p>Not right: {items}.</p>" if items else "")
    if st["state"] == "refused":
        return (
            f"<b>Refused.</b> On {at} {name} said they would rather it went out whole; the whole episode stands as "
            f"it was.{said}"
        )
    return (
        f"<b>Not right.</b> On {at} {name} said something is not right; nothing was signed.{said}"
        "<p>Put up a new round of the part, or talk to them, then send it again.</p>"
    )


def host_page(c, g, s, host, csrf, msg=None, client=None):
    """A host's page for a split: every part at once, as the guest will see it, with where it stands, the
    button that sends it, and the hosts' approvals of all of it."""
    gid, of = g["id"], s["of"]
    note = f'<p class="honesty"><b>{coded(msg)}</b></p>' if msg else ""
    st = standing(c, gid, s)
    seen = look(c, g, s, st)
    urls = _links(seen, client)
    n = s["n"] or len(s["rows"])
    lead = (
        f'<article class="lead"><p class="kicker">The review</p><h1>{esc(g["name"])}: {esc(of)} {esc(in_parts(s))}</h1>'
        f'<p class="deck">Every part at once, as {esc(first(g))} will be shown it. Nothing here reaches them until '
        "one of you sends it; a new round of any part is held again.</p></article>"
    )
    lines = [state_line(g, s, st)]
    if seen["a"] is not None:
        a = seen["a"]
        lines.append(
            f"{esc(first(g))} approved round {a['round']} of {esc(of)} on {esc(when(a['at']))}. A part that is an "
            "unchanged slice of it is shown as unchanged, and that approval is what its own will cite."
        )
    else:
        lines.append(f"Nothing is marked as approved before: {esc(seen['why'])}. Each part is reviewed in full.")
    gap = consent_gap(c, g)
    ask = consent_ask(c, g)
    if gap:
        lines.append(f'<span class="gap"><b>{esc(gap.split(". ")[0])}.</b> {coded(gap.split(". ", 1)[1])}</span>')
    elif ask:
        v = sentence(c)
        lines.append(
            f"{esc(first(g))}&#8217;s release does not carry consent to going out in parts, so their page asks for it "
            f"above the signature: version {v['n']} of the sentence, set by {esc(v['set_by'])} on {esc(when(v['set_at']))}."
        )
    else:
        lines.append(
            f"{esc(first(g))}&#8217;s release carries consent to going out in parts; their page does not ask again."
        )
    done = {h: all(any(x["host"] == h for x in hosts_of(c, r)) for r in s["rows"]) for h in review.hosts()}
    try:  # what the archive holds of the records made so far; nothing to look for before there are any
        made = any(p["approval"] for p in seen["parts"]) or any(hosts_of(c, r) for r in s["rows"])
        copies = mirror(c, g, of, client, dry_run=True) if made else []
    except PartsError:
        copies = []
    left = hosts_left(c, s) if not s["why"] else [h for h in review.hosts() if not done[h]]
    ahead = not left and not all(done.values())
    lines.append(
        "Hosts: "
        + ", ".join(
            f"<b>{esc(h)}</b> {'approved every part' if ok else 'not waited for' if ahead else 'not yet'}"
            for h, ok in done.items()
        )
        + "."
    )
    missing = [k for k, state, _ in copies if state != "there"]
    if missing:  # said of each copy: the ledger has the record, and the archive is what the workstation reads
        lines.append(
            f'<span class="gap"><b>Not in the archive:</b> {esc(", ".join(missing))}.</span> The ledger holds '
            f"{'it' if len(missing) == 1 else 'them'}, and <code>engine.py split mirror {esc(gid)} {esc(of)}</code> "
            f"writes {'it' if len(missing) == 1 else 'them'} again; until then the workstation cannot read "
            f"{'it' if len(missing) == 1 else 'them'}."
        )
    panel = '<ul class="hosts">' + "".join(f"<li>{ln}</li>" for ln in lines) + "</ul>"
    cannot = cannot_send(c, g, s, st)
    if not cannot:
        label = f"Send the split to {first(g)}" + (" again" if st["first"] else "")
        unseen = [h for h, ok in done.items() if not ok]
        muted = (
            f"Opens {esc(first(g))}&#8217;s page for these rounds and sends the one mail, to {esc(g['address'])}. "
            "Recorded with your name and the time."
            + (
                f' <span class="gap"><b>{esc(" and ".join(unseen))} {"has" if len(unseen) == 1 else "have"} '
                "not approved it yet.</b></span>"
                if unseen
                else ""
            )
        )
        sure = f"Yes, write to {first(g)} now: we have both seen the parts as they are here"
        tick = "sure"
        if st["state"] == "open" and detail(st["sent"]).get("mailed"):
            # the same rounds, and their mail went: a second mail is asked for in so many words
            sure = (
                f"Yes, send {first(g)} another mail about these same rounds: they were sent on "
                f"{when(st['sent']['at'])}, and nothing has changed since"
            )
            tick = "again"
            muted = (
                f"{esc(first(g))}&#8217;s page is open for these rounds already. This sends a second mail, to "
                f"{esc(g['address'])}, that says it is the page again and claims no change. Recorded with your name "
                "and the time."
            )
        cls = "signal" if st["state"] == "held" and st["withdrawn"] is None else ""
        panel += _form(gid, "send", of, csrf, label, cls, muted, confirm=True, sure=sure, tick=tick)
    elif st["state"] != "signed":
        panel += '<p class="honesty gap"><b>It cannot be sent yet.</b> ' + " ".join(coded(w) for w in cannot) + "</p>"
    if not cannot_withdraw(c, g, s, st):
        did = engaged(c, gid, s)
        panel += _form(
            gid,
            "withdraw",
            of,
            csrf,
            f"Take the split back from {first(g)}",
            "",
            f"Closes {esc(first(g))}&#8217;s page for the parts and stops the reminders about it; {esc(of)} then stands "
            "in their office as it was, and what they have signed stays on record. "
            + (
                f"{esc(first(g))} has {esc(did)}, so they are sent a short mail that says the page is closed and "
                "nothing needs doing."
                if did
                else f"{esc(first(g))} has not opened the page, so they are not written to: the first mail is still "
                "in their inbox, and its link then says the page is closed."
            )
            + " Recorded with your name and the time. Sending it again opens it again.",
            confirm=True,
            sure=f"Yes, take it back from {first(g)}",
        )
    for row in can_set_aside(c, gid, s):
        b = block(row) or {}
        says = (
            "no longer says it is a part"
            if b.get("lost")
            else f"says it is part {b.get('part')} of {b.get('parts')}, split from round {b.get('round')}"
        )
        panel += _form(
            gid,
            "aside",
            of,
            csrf,
            f"Set {row['slug']} aside",
            "",
            f"{esc(row['slug'])}, round {row['round']}, {esc(says)}. If it is left from an earlier split, setting it "
            f"aside takes it out of this one; it stays held from {esc(first(g))}, and a new round of it counts again.",
            confirm=True,
            sure=f"Yes, {row['slug']} is left from an earlier split",
            more={"part": row["slug"]},
        )
    if s["aside"]:
        panel += (
            '<p class="muted">Set aside, and no part of this split: '
            + esc(", ".join(f"{r['slug']} round {r['round']}" for r in s["aside"]))
            + ". A new round of one counts again.</p>"
        )
    if not s["why"]:
        if host in done and not done[host]:
            panel += _form(
                gid,
                "approve",
                of,
                csrf,
                f"Approve {'both' if n == 2 else 'all ' + number(n)} parts as {host}",
                "signal",
                "Recorded for each part as your approval of its round is: you, the time, your address and device, and "
                "the hash of the part's record, to each part's hosts.json. A part can also be approved on its own page.",
            )
        elif done.get(host) and left:
            names = esc(" and ".join(left))
            panel += _form(
                gid,
                "force",
                of,
                csrf,
                f"Go ahead without {' and '.join(left)}",
                "",
                f"For when {names} cannot get to it: your approval of these rounds then stands for the hosts'. "
                "Recorded as yours, for these rounds only.",
                confirm=True,
            )
    body = lead + note + section("The split", f"{of} {in_parts(s)}", panel, anchor="split")
    body += unchanged_section(g, s, seen, False)
    for p in seen["parts"]:
        if type(p["k"]) is not int:
            continue
        body += part_section(c, g, p, urls[p["slug"]], False, host=host)
    if gap:
        body += section(
            "Approval",
            "What they sign under",
            f'<p class="honesty gap"><b>The consent sentence is not written yet: {ISSUE}.</b> It is shown here, above '
            f"{esc(first(g))}&#8217;s signature, and the split cannot be sent until it is set.</p>",
        )
    elif ask:
        body += section(
            "Approval",
            "What they sign under",
            f"<p>Above the signature {esc(first(g))} reads and ticks:</p><blockquote>{esc(ask['text'])}</blockquote>",
        )
    foot = [link(review.address(c, gid, r["slug"], host=True), f"{r['slug']} on its own") for r in s["rows"]]
    if s["parent"] is not None:
        foot.append(link(review.address(c, gid, of, host=True), f"{of}, the whole recording's round"))
    body += f'<p class="muted">{" · ".join(foot)} · {link(f"/guests/{gid}", "The guest")}</p>'
    return f"{g['name']}: {of} {in_parts(s)}", body


def host_review_page(c, g, host, csrf, msg=None, client=None, slug=None, of=None):
    """A host's review page for a guest (web.py's /guests/<id>/review). As review.host_review_page, but for a
    guest with a recording in parts: the split's page when it is named (`s=`) or is all they have under
    review, and otherwise the page as it was with the splits named above it."""
    rows = review.fetch(c, g, client)
    every = splits(c, g["id"], rows) if any(review.is_part(r) for r in rows) else []
    s = next((x for x in every if x["of"] == str(of or "")), None) if of else None
    others = [r for r in rows if not any(r["slug"] == x["of"] or r in x["rows"] for x in every)]
    if not s and not slug and len(every) == 1 and not others:
        s = every[0]
    if s:
        return host_page(c, g, s, host, csrf, msg, client)
    title, body = review.host_review_page(c, g, host, csrf, msg, client, slug, rows=rows)
    if every and not slug:
        lines = "".join(
            f"<li>{link(address(g['id'], x['of'], host=True), f'{x["of"]} {in_parts(x)}')}: "
            f"{state_line(g, x, standing(c, g['id'], x))}</li>"
            for x in every
        )
        body = section("In parts", "One page for all the parts", f'<ul class="hosts">{lines}</ul>') + body
    return title, body


def host_line(c, g):
    """The splits' state on the hosts' page for the guest: a line to each, with its page."""
    out = []
    for s in splits(c, g["id"]):
        st = standing(c, g["id"], s)
        gone = st["withdrawn"]
        back = "closed by a new round of the whole; held" if gone and gone["who"] == ENGINE else "taken back; held"
        word = {
            "unsettled": "not one split yet" if s["kind"] != "missing" else "not every part is in",
            "held": "held, not sent" if gone is None else back,
            "open": "sent, waiting for them",
            "objected": "they said something is not right",
            "refused": "they refused it; the whole stands",
            "signed": "approved by them",
        }[st["state"]]
        out.append(
            f"{esc(s['of'])} {esc(in_parts(s))}: {word}. {link(address(g['id'], s['of'], host=True), 'The split')}"
        )
    return "<br>".join(out)


# ─── the office's own reading ────────────────────────────────────────────────
def step(c, g, rows, mine):
    """The review step for a guest who has been sent a split (progress.steps), as progress._step's arguments:
    theirs while a split or an episode waits for them, with the hosts while one is being changed, done when
    everything is approved. A split is one thing, however many parts."""
    gid = g["id"]
    left = [r for r in rows if not review.approval(c, gid, r)]
    asking = [(s, st) for s, st in mine if st["state"] == "open"]
    busy = [(s, st) for s, st in mine if st["state"] not in ("open", "signed")]
    total = len(rows) + len(mine)
    if len(left) + len(asking) > 1:
        n = len(left) + len(asking)
        since = min([r["seen_at"] for r in left] + [st["sent"]["at"] for _, st in asking])
        line = f"{number(n).capitalize()} episodes are ready: each with its clips, to watch, note and approve before anything goes out."
        return {
            "state": "current",
            "line": line,
            "act": "Watch, note, approve",
            "todo": "watch the episodes and approve them",
            "since": since,
        }
    if asking:
        s, st = asking[0]
        n = s["n"]
        return {
            "state": "current",
            "line": f"Your episode is going out {in_parts(s)}: each part and each new thing, to look at and approve "
            "before anything goes out.",
            "act": "Look, and approve",
            "todo": f"look at the {number(n)} parts and approve them",
            "since": st["sent"]["at"],
            "href": address(gid, s["of"]),
        }
    if left:
        row = left[0]
        return {
            "state": "current",
            "line": f"Round {row['round']} of \u201c{review.title_of(row)}\u201d is ready: the episode and the clips, to "
            "watch, note and approve before anything goes out.",
            "act": "Watch, note, approve",
            "todo": "watch the episode and approve it",
            "since": row["seen_at"],
            "href": review.address(c, gid, row["slug"]),
        }
    if busy:
        s, st = busy[0]
        line = (
            "James and Abrar are changing what you said was not right; it comes back here, with an email"
            if st["state"] == "objected"
            else "James and Abrar have your word that it should go out whole"
            if st["state"] == "refused"
            else f"James and Abrar are getting a new round of your episode {in_parts(s)} ready; you get an email when it is here"
        )
        return {"state": "waiting", "line": line, "act": "Where it stands", "href": address(gid, s["of"])}
    ats = [review.approval(c, gid, r)["at"] for r in rows]
    ats += [review.approval(c, gid, r)["at"] for s, _ in mine for r in s["rows"]]
    done = max(ats)
    if total == 1:
        s = mine[0][0]
        n = s["n"]
        line = f"{'Both' if n == 2 else 'All ' + number(n)} parts approved {when(done, '%-d %B')}"
        return {
            "state": "done",
            "line": line,
            "act": "The parts, and your approval",
            "since": done,
            "href": address(gid, s["of"]),
        }
    line = f"{number(total).capitalize()} episodes approved, the last on {when(done, '%-d %B')}"
    return {"state": "done", "line": line, "act": "The episodes, and your approvals", "since": done}


def since(st):
    """When a split became something its guest knows of: its first sending."""
    return st["first"]["at"]


def reminder(c, g, date, url):
    """For the office's reminder about the review (remind.letter): how many recordings in parts wait for the
    guest, and, when one is all that waits, the letter's own subject and body, which say it is in parts."""
    mine = [(s, st) for s, st in shown(c, g) if st["state"] == "open"]
    if len(mine) != 1 or review.waiting(c, g["id"]):
        return len(mine), None
    s = mine[0][0]
    body = [
        f"Your episode is going out {in_parts(s)}, and the page that shows them has been ready since {date}: each "
        "part, each new thing to approve, and one signature at the end. Nothing goes out until you have approved "
        "it, so it waits on you.",
        url,
    ]
    return 1, (f"Your AgentSee episode {in_parts(s)}, ready to approve", body)
