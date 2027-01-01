"""
The guest's office: see.agentsee.work, the second hostname the engine serves
from the same process (AGE-104). The tunnel brings it in without Access, so
the door is the engine's own: an email address, a six-digit code by email,
a session cookie for this host only. The design is on AGE-92.

What is here:

  the guest, code and session tables in the ledger, and the archive copy
  of a guest's record (guests/<id>/guest.json) made on every change of
  state, because the ledger sits on the root disk and was lost once;
  the door on the guest host: /, /i/<invite>, /enter, /code, /office, /leave;
  the Guests screen on the engine host, where an invitation is made (its
  Linear issue found in the podcast's project by the guest's name, or made
  there), sent, withdrawn and reissued; each of which the worker tells the
  issue (linear.py).

The code is bound to the browser that asked for it: /enter sets a cookie
and /code accepts the code only together with it, so a code read over a
shoulder or talked out of someone is useless without the device. Six digits
with five tries and a cooldown is a million-to-one guess made five times.
A link in the email would be opened by mail scanners and bind a session to
whoever opens it, which is why the code won. Sessions and bindings are
signed with ENGINE_SESSION_KEY (the 1Password item "Engine session key"),
so a restart keeps every guest signed in; without it the key is made up for
the process and `serve` says so.

An invite link carries an id, not a secret. An invitation made without an
address is claimed by the first address that passes a code; one made with
an address refuses any other. Who signed in, when, from which address and
device is recorded on every sign-in, not enforced: the address the code
verified is the lock.
"""

import datetime as dt
import difflib
import hashlib
import hmac
import http.cookies
import json
import os
import pathlib
import re
import secrets
import tempfile
import threading
import time
import urllib.parse

import archive
import arrive
import idea
import ledger
import linear
import mail
import pages
import parts
import progress
import release
import remind
import review
import schedule
import seymour
from pages import button, esc, link, section, see_page, table, when

ROOT = pathlib.Path(__file__).resolve().parent.parent
PUBLIC = ROOT / "public"
STATIC = ROOT / "engine" / "static"
SAFE = re.compile(r"^[A-Za-z0-9._-]+$")
HOST = os.environ.get("ENGINE_GUEST_HOST") or (ledger.CONFIG.get("guest") or {}).get("host", "see.agentsee.work")
ENGINE = (ledger.CONFIG.get("engine") or {}).get("host", "engine.agentsee.work")
HOSTS = ledger.CONFIG.get("hosts") or []  # the people of the show, by first name, for the mail and the issue

CODE_TTL = 600  # a code lives ten minutes
CODE_TRIES = 5  # wrong guesses before it is void
COOLDOWN = 900  # seconds an address waits for a new code after a void one
PER_ADDRESS = (3, 600)  # codes an address may ask for in a window of seconds
PER_IP = (12, 600)  # codes one connection may ask for in a window
SESSION_DAYS = 30
SESSION_COOKIE, CODE_COOKIE = "see_session", "see_code"
ADDRESS = re.compile(r"^[^@\s<>]+@[^@\s<>]+\.[^@\s<>]+$")
ISSUE = re.compile(r"^[A-Z]{2,6}-\d{1,6}$")
EPHEMERAL = secrets.token_hex(32)
STATES = {
    "invited": "a link exists; nobody has come through it yet",
    "claimed": "an address passed a code and holds the invitation",
    "revoked": "withdrawn; the link and every session are dead",
}

CODE_MAIL = """Hello,

Your code for the AgentSee office is

    {code}

Type it into the page that asked for it, on the same device, within ten
minutes. It works once.

Nobody at AgentSee will ever ask you for this code. If you did not ask for
one, ignore this message; nothing happens without it."""

INVITE_MAIL = """Hello {name},

{who} would like to record an episode of the AgentSee podcast with you.
Everything about it is arranged in one place, the office:

    {url}

Open it on any device. It asks for this email address and sends you a code;
then you can read and sign the release, flesh the idea out and pick a time.

If this reached your junk folder, mark it as not junk, so the code finds
your inbox. A reply, even one word, helps as well: it tells your mail
service that mail from AgentSee is wanted.

If this was not expected, ignore it; the link does nothing on its own."""

DRAFT_MAIL = """Hello {name},

Your run-sheet draft is with James and Abrar. The office keeps it at
https://{host}/idea, where you can change anything; it is also at the foot
of this message, as it stands.

{next}

The office at https://{host} shows where everything stands.

--- the draft ---

{brief}"""


class Throttled(Exception):
    pass


# ─── keys and cookies ────────────────────────────────────────────────────────
def key():
    return (os.environ.get("ENGINE_SESSION_KEY") or EPHEMERAL).encode()


def persistent():
    return bool(os.environ.get("ENGINE_SESSION_KEY"))


def mac(*parts):
    return hmac.new(key(), "\x1f".join(parts).encode(), hashlib.sha256).hexdigest()


def cookies(h):
    jar = http.cookies.SimpleCookie()
    try:
        jar.load(h.headers.get("Cookie") or "")
    except http.cookies.CookieError:
        return {}
    return {k: v.value for k, v in jar.items()}


def set_cookie(name, value, max_age):
    return ("Set-Cookie", f"{name}={value}; Path=/; Max-Age={max_age}; Secure; HttpOnly; SameSite=Lax")


def session_cookie(sid):
    return f"{sid}.{mac('session', sid)}"


def _since(seconds):
    return (dt.datetime.now(dt.timezone.utc) - dt.timedelta(seconds=seconds)).replace(microsecond=0).isoformat()


# ─── guests ──────────────────────────────────────────────────────────────────
def guest(c, gid):
    return c.execute("SELECT * FROM guest WHERE id=?", (gid,)).fetchone()


def by_invite(c, invite):
    return c.execute("SELECT * FROM guest WHERE invite=?", (invite,)).fetchone()


def by_address(c, address):
    return c.execute(
        "SELECT * FROM guest WHERE address=? AND state!='revoked' ORDER BY created_at DESC", (address,)
    ).fetchone()


def clean_address(s):
    s = " ".join((s or "").split()).lower()
    return s if ADDRESS.match(s) and len(s) <= 254 else None


def invite_url(g):
    return f"https://{HOST}/i/{g['invite']}"


def host_name(who):
    """The person behind an engine identity, by first name: the address's local
    part matched against the names in config.json, or capitalised as it is."""
    local = (who or "").split("@")[0]
    for name in HOSTS:
        if local.lower().startswith(name.lower()):
            return name
    return local.capitalize() or "Someone"


def tell(c, g, kind, who, **more):
    """A change of state, for the guest's issue, through the worker. Nothing without an issue."""
    if not g["issue"]:
        return None
    args = {
        "issue": g["issue"],
        "name": g["name"],
        "address": g["address"],
        "who": host_name(who),
        "when": when(ledger.now()),
        **more,
    }
    return linear.enqueue(c, kind, args, guest=g["id"])


def _mail(c, who, g, subject, kind, text):
    """A message the flow goes on without: a failure is recorded against the guest, not raised."""
    try:
        msgid = mail.send(g["address"], subject, text)
    except mail.MailError as e:
        mail.record(c, who, g["address"], kind, error=e, guest=g["id"])
        return False
    mail.record(c, who, g["address"], kind, msgid, guest=g["id"])
    return True


def drafted(c, g):
    """The mail after the first run-sheet draft: the draft itself, where it lives, and the next step with its link,
    the way the signed copy's mail names the idea (release.COPY_MAIL). Revisions get no mail; the issue has them."""
    if not g["address"] or not g["brief"]:
        return False
    text = DRAFT_MAIL.format(
        name=g["name"].split()[0], host=HOST, next=progress.next_mail(progress.where(c, g), HOST), brief=g["brief"]
    )
    return _mail(c, "see", g, "Your run-sheet draft, and the next step", "draft", text)


def _remind(c, g, stage, since, n, w, who):
    """One note to one guest about the stage they are at (remind.py): the letter, its record under the stage's
    kind, and the issue told. False when the mail did not go; the record says why."""
    by = None if who == "worker" else host_name(who)
    subject, text = remind.letter(c, g, stage, since, n, w, HOST, inviter=host_name(g["created_by"]), by=by)
    if not _mail(c, who, g, subject, remind.kind(stage), text):
        return False
    tell(c, g, "nudged", who, step=stage, n=n, auto=who == "worker")
    return True


def nudge(c, g, who):
    """A host's note to a guest who has stopped: the office's letter for the stage they are at, by mail, from the
    Guests screen. It counts as one of the office's two, so the engine stands back after a host has written;
    the button itself is never capped."""
    if not g["address"]:
        raise ValueError("No address to write to")
    st = remind.stage(c, g)
    if not st:
        w = progress.where(c, g)
        raise ValueError(f"Nothing is theirs to do: {progress.sentence(w, html=False)}")
    stage, since, w = st
    n = remind.count(c, g["id"], stage, since) + 1
    if not _remind(c, g, stage, since, n, w, who):
        raise ValueError(f"Not sent: {mail.last_failure(c)['detail']}")
    what = progress.sentence(w, html=False) if w else "the invitation again"
    return f"Sent to {g['address']}: {what}"


def round_letter(c, g, row):
    """The subject and text of the mail that says a round is there to watch: the first, or one after their notes.
    The link names the episode when the guest has more than one under review."""
    title, n = review.title_of(row), row["round"]
    if n <= 1:
        subject = "Your AgentSee episode is ready to watch"
        lead = (
            f'The edit of your episode, "{title}", is ready: the whole episode and each clip, to watch, note and '
            "approve."
        )
    else:
        subject = f"Round {n} of your AgentSee episode is ready to watch"
        lead = (
            f'Round {n} of your episode, "{title}", is ready, made after the notes on the last one: the whole '
            "episode and each clip, to watch, note and approve."
        )
    return subject, remind.compose(
        [
            f"Hello {g['name'].split()[0]},",
            lead,
            f"    https://{HOST}{review.address(c, g['id'], row['slug'])}",
            "Nobody outside AgentSee has seen it, and nothing goes out until you have approved it. If something "
            "should come out, leave a note at the moment it happens; James and Abrar make the cut and a new round "
            "comes here for you.",
            "If anything is unclear or in the way, reply to this message; it reaches James and Abrar.",
            remind.FOOT.format(host=HOST),
        ]
    )


def _announced(c, gid, key):
    return c.execute(
        "SELECT 1 FROM event WHERE guest=? AND what='review:announced' AND detail LIKE ?", (gid, f'%"key": "{key}"%')
    ).fetchone()


def announce(c, g, row, who="worker"):
    """A round the ledger has, said once: the mail to the guest that it is there to watch, a note to the hosts with
    their own page, and the issue. Returns True when it was said now. A guest who has approved the round, or a
    round the engine first saw long ago, is left alone; a guest who cannot be written to (no address, the release
    unsigned, so their page would not show it) is not, and the hosts are told why. A mail that fails is tried
    again on later passes, review.TRIES times in all, before the hosts are told it did not go."""
    key, gid = review.ready_kind(row), g["id"]
    # One part of a recording in parts is never announced by itself, and neither is a recording whose parts
    # its guest has been sent: the split is said once, for all of it, when a host sends it (`send_split`).
    if not any(r["slug"] == row["slug"] for r in review.listed(c, gid)):
        return False
    if (
        _announced(c, gid, key)
        or review.approval(c, gid, row)
        or review._age(row["seen_at"]) > review.RECENT.total_seconds()
    ):
        return False
    why = None
    if not g["address"]:
        why = "there is no address for them"
    elif not g["signed_version"]:
        why = "they have not signed the release, and the office shows them no episode until they have"
    mailed = False
    if not why:
        subject, text = round_letter(c, g, row)
        mailed = _mail(c, who, g, subject, key, text)
        if not mailed:
            failed = c.execute(
                "SELECT COUNT(*) FROM event WHERE guest=? AND what='mail:failed' AND detail LIKE ?",
                (gid, f'%"subject": "{key}"%'),
            ).fetchone()[0]
            if failed < review.TRIES:
                return False
            why = f"the mail failed {failed} times; Health has the last failure"
    title, page = review.title_of(row), f"https://{ENGINE}{review.address(c, gid, row['slug'], host=True)}"
    doc = review.record(row)
    ledger.event(c, "review:announced", who, detail={"key": key, "mailed": mailed, "why": why}, guest=gid)
    told = f"{g['name']} was written to at {g['address']}." if mailed else f"{g['name']} was not written to: {why}."
    review._mail_hosts(
        c,
        g,
        f"Round {row['round']} of {title} is up for review ({g['name']})",
        remind.compose(
            [
                f'Review round {row["round"]} of "{title}" ({row["slug"]}) is in the archive and on the office. {told}',
                f"Nothing goes out until {g['name'].split()[0]} and both of you have approved it. Watch, note and "
                "approve at",
                f"    {page}",
            ]
        ),
    )
    tell(
        c,
        g,
        "round",
        who,
        slug=row["slug"],
        round=row["round"],
        title=title,
        changed=doc.get("changed") or [],
        mailed=mailed,
        why=why,
        page=page,
    )
    return True


def split_letter(c, g, s, again=False):
    """The subject and text of the one mail that says an episode is going out in parts: sent when a host
    sends the split, never by the worker. `again` is what the sending is to the guest (parts.again):
    "first", or False, for the first mail that reaches them; "changed", or True, when the rounds are not the
    ones they were last written to about; "same" when they are, which says it is the page again and claims
    no change."""
    words = parts.in_parts(s)
    seen = parts.look(c, g, s)
    same, joins = parts.unchanged(seen), parts.joins_said(seen)
    lead = f"Your episode runs long enough to be more than one, so James and Abrar would like to put it out {words}. "
    if same == "all":
        lead += (
            "What you approved has not changed. The page below shows what is new: where each part begins and ends, "
            f"each part's title and summary{joins}, and the new clips."
        )
    elif same == "some":
        lead += (
            "The page below says what is as you approved it and shows what is not: where each part begins and "
            f"ends, each part's title and summary{joins}, anything edited or left out since, and the new clips."
        )
    else:
        lead += f"Each part is on the page below to watch, with its title and summary{joins}, and its clips."
    lead += " Each is approved on its own, and you sign once at the end."
    if again == "same":
        subject = f"Your AgentSee episode {words}: sent again"
        lead = f"James and Abrar have sent you the page for your episode {words} again. " + lead.split(". ", 1)[1]
    elif again and again != "first":
        subject = f"Your AgentSee episode {words}: it is here again"
        lead = f"Your episode {words} has changed since you last saw it, and is here again. " + lead.split(". ", 1)[1]
    else:
        subject = f"Your AgentSee episode is going out {words}"
    return subject, remind.compose(
        [
            f"Hello {g['name'].split()[0]},",
            lead,
            f"    https://{HOST}{parts.address(g['id'], s['of'])}",
            "Nobody outside AgentSee has seen it, and nothing goes out until you have approved it. If something is "
            "not right, the page has a place to say so instead of signing; James and Abrar change it and it comes "
            "back to you.",
            "If anything is unclear or in the way, reply to this message; it reaches James and Abrar.",
            remind.FOOT.format(host=HOST),
        ]
    )


def send_split(c, g, of, who, ip=None, ua=None, client=None, again=False):
    """A host sends a recording in parts to its guest (parts.send): their page opens for the rounds in hand,
    and the one mail goes, for the split and not for each part; the hosts get their note and the issue its
    comment. Returns the sentence for the host who pressed it. A mail that fails leaves the page open and is
    said; sending again writes again, in the words of a first mail while none has reached them. `again` is
    the host's word that rounds already open, their mail gone, are to be written about a second time."""
    s, st, again = parts.send(c, g, of, who, ip, ua, client, again=again)
    subject, text = split_letter(c, g, s, parts.again(c, g["id"], s, st["sent"]))
    ok = _mail(c, who, g, subject, f"split:{parts.held_key(s)}", text)
    why = None if ok else "the mail failed; Health has the failure"
    parts.mailed(c, st["sent"], ok, why)
    page = f"https://{ENGINE}{parts.address(g['id'], s['of'], host=True)}"
    told = f"{g['name']} was written to at {g['address']}." if ok else f"{g['name']} was not written to: {why}."
    review._mail_hosts(
        c,
        g,
        f"{s['of']} {parts.in_parts(s)} was sent to {g['name']}",
        remind.compose(
            [
                f"{host_name(who)} sent {s['of']} {parts.in_parts(s)} ({parts.rounds_said(s)}) to {g['name']}. {told}",
                f"Their page asks for each new thing and one signature. Nothing goes out until "
                f"{g['name'].split()[0]} and both of you have approved it. The split's page:",
                f"    {page}",
            ]
        ),
    )
    tell(
        c,
        g,
        "split_sent",
        who,
        of=s["of"],
        parts=s["n"],
        rounds=parts.rounds_said(s),
        again=again,
        mailed=ok,
        why=why,
        page=page,
    )
    if ok:
        return f"Sent to {g['address']}: {s['of']} {parts.in_parts(s)}. Their page is open."
    return f"Their page is open, but the mail to {g['address']} did not go; Health has the failure. Send it again."


def withdraw_split(c, g, of, who, ip=None, ua=None):
    """A host takes a sent split back from its guest (parts.withdraw): their page closes, the whole recording
    stands in their office as it was, and the hosts and the issue are told. Returns the sentence for the
    host who pressed it.

    Whether the guest is written to: only when they have done something with it (opened its page, said
    something was not right, signed a part). Then a page they know has gone, and a short mail says so and
    that nothing needs doing. A guest who never opened it is not written to: a second mail about something
    they have not looked at tells them of a change of plan they need not follow, and the link in the first
    mail says the page is closed if they come to it later. The hosts are told which it was."""
    told = parts.withdraw(c, g, of, who, ip, ua)
    turn, s = told.pop("turn"), parts.the_split(c, g["id"], of)
    mailed = None
    if told["engaged"]:
        whole = {
            "approved": "Your approval of the episode as one piece stands as it was.",
            "waiting": "The episode as one piece is in your office as it was before.",
        }.get(told["whole"], "")
        text = remind.compose(
            [
                f"Hello {g['name'].split()[0]},",
                f"James and Abrar have closed the page that asked you to approve your episode {parts.in_parts(s)}, "
                "for now. There is nothing for you to do. Nothing is approved that you did not sign, and what you "
                f"did sign stays on record. {whole}".strip(),
                "If the page opens again, you will get an email as before. If anything is unclear, reply to this "
                "message; it reaches James and Abrar.",
                remind.FOOT.format(host=HOST),
            ]
        )
        subject = f"Your AgentSee episode {parts.in_parts(s)}: the page is closed for now"
        mailed = _mail(c, who, g, subject, f"split:withdrawn:{parts.held_key(s)}", text)
    parts.note(c, turn, mailed=mailed)
    page = f"https://{ENGINE}{parts.address(g['id'], s['of'], host=True)}"
    if mailed:
        said = f"{g['name']} was written to at {g['address']}, since they had {told['engaged']}."
    elif told["engaged"]:
        said = (
            f"{g['name']} had {told['engaged']}, but the mail that says the page is closed did not go; Health has it."
        )
    else:
        said = (
            f"{g['name']} was not written to: they had not opened the page. The first mail is still in their "
            "inbox, and its link now says the page is closed."
        )
    review._mail_hosts(
        c,
        g,
        f"{s['of']} {parts.in_parts(s)} was taken back from {g['name']}",
        remind.compose(
            [
                f"{host_name(who)} took {s['of']} {parts.in_parts(s)} ({told['rounds']}) back from {g['name']}. "
                f"Their page for the parts is closed, {s['of']} stands in their office as it was, and the reminders "
                f"about the parts stop. {said}",
                "Sending it again from the split's page opens it again:",
                f"    {page}",
            ]
        ),
    )
    tell(c, g, "split_withdrawn", who, page=page, **told)
    return f"Taken back from {g['name']}: {s['of']} {parts.in_parts(s)}. " + (
        "They were written to." if mailed else "They were not written to."
    )


def closed(c, g, who="worker"):
    """A split the engine closed because a new round of the whole recording arrived (parts.whole_moved), said
    once to the hosts and to the issue; the round itself is announced as any round is. Returns how many."""
    n = 0
    for turn in parts.closures(c, g["id"]):
        of, rnd = turn["parent"], parts.detail(turn).get("round")
        page = f"https://{ENGINE}{parts.address(g['id'], of, host=True)}"
        review._mail_hosts(
            c,
            g,
            f"{of} in parts is closed: a new round of {of} arrived ({g['name']})",
            remind.compose(
                [
                    f"Round {rnd} of {of} reached the archive after its parts were sent to {g['name']}. The parts "
                    "are of an edit that is no longer the one in hand, so the engine closed the split: their page "
                    f"for the parts is shut, and round {rnd} is with them as an ordinary round, announced as any "
                    "other.",
                    f"To put it out in parts, split it again from round {rnd} and send it from the split's page:",
                    f"    {page}",
                ]
            ),
        )
        tell(c, g, "split_withdrawn", who, of=of, round=rnd, page=page)
        parts.note(c, turn, told=True)
        n += 1
    return n


def unsettled(c, g, s, who="worker"):
    """A review once seen as a part whose record in hand has lost its proof: held, never announced, and said
    once to the hosts and to the issue, with what writes it again. Returns True when it was said now."""
    if not parts.lost_news(c, g, s):
        return False
    page = f"https://{ENGINE}{parts.address(g['id'], s['of'], host=True)}"
    ledger.event(c, "split:unsettled", who, detail={"key": parts.lost_key(s), "of": s["of"]}, guest=g["id"])
    why = s["why"][0].upper() + s["why"][1:]
    review._mail_hosts(
        c,
        g,
        f"{s['of'] or 'A recording'} in parts cannot be sent as it is, held ({g['name']})",
        remind.compose(
            [
                f"{why}. {g['name']} has not been told of it and is not shown it.",
                "If the part is left from an earlier split, it can be set aside on the split's page:",
                f"    {page}",
            ]
        ),
    )
    tell(c, g, "split_unsettled", who, of=s["of"], why=s["why"], page=page)
    return True


def hold(c, g, s, who="worker"):
    """A recording whose parts are all in the archive, said once to the hosts and to the issue, and to nobody
    else: it is held until one of them sends it. Returns True when it was said now."""
    if not parts.news(c, g, s):
        return False
    page = f"https://{ENGINE}{parts.address(g['id'], s['of'], host=True)}"
    gap = parts.consent_gap(c, g)
    ledger.event(c, "split:held", who, detail={"key": parts.held_key(s), "of": s["of"]}, guest=g["id"])
    review._mail_hosts(
        c,
        g,
        f"{s['of']} {parts.in_parts(s)} is up for your review, held ({g['name']})",
        remind.compose(
            [
                f"{s['of']} is in the archive {parts.in_parts(s)} ({parts.rounds_said(s)}). They are held: "
                f"{g['name']} has not been told, and hears nothing until one of you sends the split from its page.",
                *([gap] if gap else []),
                "Every part at once, as they will be shown it:",
                f"    {page}",
            ]
        ),
    )
    tell(c, g, "split_held", who, of=s["of"], parts=s["n"], rounds=parts.rounds_said(s), gap=gap, page=page)
    return True


def rounds(c, who="worker", log=None, client=None):
    """The worker's look for review rounds (review.py): each guest's records under `guests/<id>/episodes/`
    read from the archive into the ledger, one review to an episode, and a round nobody has been told about
    announced (`announce`). `episode.py review` writes only to the archive, so this is what makes the round
    appear on the office and in the guest's mail. The first archive failure ends the pass, which Health
    shows; the next pass tries again."""
    log = log or (lambda s: None)
    found = {"at": ledger.now(), "rounds": 0, "told": []}
    try:
        client = client or archive.Client()
        for g in c.execute("SELECT * FROM guest WHERE state!='revoked' ORDER BY created_at").fetchall():
            rows = review.fetch(c, g, client, strict=True)
            if any(review.is_part(r) for r in rows):  # a recording in parts: held, and said to the hosts alone
                if closed(c, g, who):
                    log(f"review: a split closed for {g['name']}, a new round of the whole recording arrived")
                for s in parts.splits(c, g["id"], rows):
                    if hold(c, g, s, who):
                        log(f"review: {s['of']} {parts.in_parts(s)} is in for {g['name']}, held")
                    elif unsettled(c, g, s, who):
                        log(f"review: {s['of']} in parts for {g['name']} has a part that lost its proof, held")
            for row in rows:
                if review.approval(c, g["id"], row):
                    continue
                found["rounds"] += 1
                if found["told"]:
                    time.sleep(mail.PACE)
                if announce(c, g, row, who):
                    found["told"].append(g["name"])
                    log(f"review: round {row['round']} of {row['slug']} announced for {g['name']}")
    except archive.ArchiveError as e:
        found["error"] = str(e)[:200]
        log(f"review: the archive said no: {found['error']}")
    review.remember(found)
    return found


def remind_all(c, who="worker", log=None, now=None, dry_run=False):
    """The daily pass (remind.py): a note to each guest who is due one, on a weekday, mail.PACE apart so the
    burst stays under the mail server's throttle; the pass recorded for Health. Returns the lines it would
    print. `dry_run` lists who is due and sends nothing."""
    log = log or (lambda s: None)
    if not dry_run and not remind.office_hours(now):
        log("remind: the weekend; the office writes on weekdays")
        return []
    lines, sent = [], []
    for g, stage, since, n, w in remind.due(c, now):
        line = f"{g['name']} ({g['address']}): {remind.STAGES[stage]}, since {when(since, progress.DAY)}, note {n}"
        if dry_run:
            lines.append(line)
            continue
        if lines:
            time.sleep(mail.PACE)
        ok = _remind(c, g, stage, since, n, w, who)
        lines.append(f"{line}: {'sent' if ok else 'NOT SENT, see the mail failure'}")
        if ok:
            sent.append(f"{g['name']} ({remind.STAGES[stage]}, {n})")
    for line in lines:
        log(f"remind: {line}")
    if not dry_run:
        ledger.event(c, "remind:run", who, detail={"sent": len(sent), "to": sent})
    return lines


def create(c, name, address, issue, who, angle=None, env=None):
    """A guest and their invitation. The issue is an identifier, "new" (made in
    the podcast's project now, while the host waits) or nothing yet."""
    name = " ".join((name or "").split())[:80]
    if not name:
        raise ValueError("A guest has a name")
    if address and address.strip():
        address = clean_address(address)
        if not address:
            raise ValueError("That is not an email address")
    else:
        address = None
    issue = " ".join((issue or "").split()).upper() or None
    if issue == "NEW":
        issue = make_issue(env or os.environ, name, angle, who)
    if issue and not ISSUE.match(issue):
        raise ValueError("An issue is written AGE-73, or left empty until there is one")
    gid, now = secrets.token_hex(4), ledger.now()
    c.execute(
        "INSERT INTO guest (id, invite, name, address, issue, state, created_by, created_at, updated_at) "
        "VALUES (?,?,?,?,?,?,?,?,?)",
        (gid, secrets.token_urlsafe(12), name, address, issue, "invited", who, now, now),
    )
    ledger.event(c, "guest:invited", who, detail={"name": name, "address": address, "issue": issue}, guest=gid)
    g = guest(c, gid)
    tell(c, g, "invited", who, page=f"https://{ENGINE}/guests/{gid}")
    mirror(c, gid)
    return g


def make_issue(env, name, angle, who):
    """A guest issue in the podcast's project, titled as the hand-made ones are
    and headed the same way, for a host to fill in. Answered now, not by the
    worker, because the invitation needs the identifier."""
    angle = " ".join((angle or "").split())[:120]
    title = f"Guest episode: {name}" + (f" — {angle}" if angle else "")
    body = (
        "**Who they are.** \n\n**How we know them.** \n\n"
        f"**Status.** Invited through {HOST} by {host_name(who)} on {when(ledger.now())}.\n\n"
        f"**Proposed angle.** {angle}\n\n**Caveats.** "
    )
    if not linear.ready(env):
        raise ValueError(
            f"Linear is not set up on this engine (missing {linear.NEEDS}); make the issue by hand and give its identifier"
        )
    try:
        return linear.create_issue(env, title, body)["identifier"]
    except linear.LinearError as e:
        raise ValueError(f"Linear would not make the issue: {e}") from None


def closeness(name, title):
    """How much the person's name is the name in an issue's title, "Guest episode: Name — angle"."""
    t = re.sub(r"^\s*guest episode\s*:\s*", "", title or "", flags=re.I)
    t = re.split(r"\s+[—–-]\s+|,", t, maxsplit=1)[0]
    return difflib.SequenceMatcher(None, name.lower(), t.strip().lower()).ratio()


def candidates(c, env, name):
    """Issues in the podcast's project that look like this person's, closest
    first: Linear's search by the whole name and by each word of it, ranked on
    the name in the title; with whose invitation an issue already is."""
    found = {}
    for text in list(dict.fromkeys([name, *[w for w in name.split() if len(w) >= 3]]))[:4]:
        for i in linear.search(env, text):
            found[i["id"]] = i
    taken = {
        r["issue"]: r["name"]
        for r in c.execute("SELECT issue, name FROM guest WHERE issue IS NOT NULL AND state!='revoked'")
    }
    out = [{**i, "closeness": closeness(name, i["title"]), "taken": taken.get(i["identifier"])} for i in found.values()]
    out.sort(key=lambda i: -i["closeness"])
    return out


def change(c, gid, who, what, detail=None, **fields):
    fields["updated_at"] = ledger.now()
    sets = ", ".join(f"{k} = ?" for k in fields)
    c.execute(f"UPDATE guest SET {sets} WHERE id = ?", (*fields.values(), gid))
    ledger.event(c, what, who, detail=detail, guest=gid)
    mirror(c, gid)


def revoke(c, gid, who):
    if guest(c, gid)["state"] == "revoked":
        raise ValueError("Already withdrawn")
    end_sessions(c, gid)
    change(c, gid, who, "guest:revoked", state="revoked", revoked_at=ledger.now())
    tell(c, guest(c, gid), "revoked", who)


def reissue(c, gid, who):
    """A new link for the same person. Every session ends; the address, if
    one is bound, stays bound, so only it can come through the new link."""
    end_sessions(c, gid)
    change(
        c,
        gid,
        who,
        "guest:reissued",
        invite=secrets.token_urlsafe(12),
        state="invited",
        claimed_at=None,
        revoked_at=None,
    )
    tell(c, guest(c, gid), "reissued", who)


def record(c, gid):
    """The guest's whole record, as the archive keeps it."""
    doc = dict(guest(c, gid))
    doc["sessions"] = [
        {
            "id": s["id"][:6],
            "address": s["address"],
            "ip": s["ip"],
            "ua": s["ua"],
            "from": s["created_at"],
            "last_seen": s["last_seen"],
            "ended": s["revoked_at"],
        }
        for s in c.execute("SELECT * FROM session WHERE guest=? ORDER BY created_at", (gid,))
    ]
    doc["bookings"] = [dict(b) for b in schedule.bookings(c, gid)]
    doc["events"] = [
        {"at": e["at"], "who": e["who"], "what": e["what"], "detail": e["detail"]}
        for e in c.execute("SELECT at, who, what, detail FROM event WHERE guest=? ORDER BY id", (gid,))
    ]
    return doc


def mirror(c, gid, client=None):
    """The guest's record to the archive, now. A failure is recorded against
    the guest and the ledger goes on; the nightly snapshot carries the table
    as well."""
    key_ = f"guests/{gid}/guest.json"
    doc = record(c, gid)
    try:
        client = client or archive.Client()
        fd, tmp = tempfile.mkstemp(suffix=".json")
        os.close(fd)
        try:
            pathlib.Path(tmp).write_text(json.dumps(doc, indent=1), encoding="utf-8")
            client.put(key_, tmp, "application/json")
        finally:
            os.unlink(tmp)
    except archive.ArchiveError as e:
        ledger.event(c, "guest:mirror:failed", "engine", detail=str(e)[:300], guest=gid)
        return None
    return key_


# ─── codes ───────────────────────────────────────────────────────────────────
def request_code(c, address, invite, ip, ua):
    """A six-digit code for this address, bound to the browser asking.
    Returns (id, code, binding); raises Throttled with the sentence."""
    last = c.execute("SELECT * FROM code WHERE address=? ORDER BY created_at DESC LIMIT 1", (address,)).fetchone()
    if last and last["attempts"] >= CODE_TRIES and last["created_at"] > _since(COOLDOWN):
        raise Throttled("Five wrong tries; this address waits fifteen minutes before another code")
    n, window = PER_ADDRESS
    if (
        c.execute("SELECT COUNT(*) FROM code WHERE address=? AND created_at>?", (address, _since(window))).fetchone()[0]
        >= n
    ):
        raise Throttled(
            "That address has had its codes for now; the last one is good for ten minutes from when it was sent"
        )
    n, window = PER_IP
    if (
        ip
        and c.execute("SELECT COUNT(*) FROM code WHERE ip=? AND created_at>?", (ip, _since(window))).fetchone()[0] >= n
    ):
        raise Throttled("Too many codes from this connection; try again in ten minutes")
    cid, code, binding = secrets.token_urlsafe(9), f"{secrets.randbelow(10**6):06d}", secrets.token_urlsafe(24)
    now = dt.datetime.now(dt.timezone.utc).replace(microsecond=0)
    c.execute(
        "INSERT INTO code (id, address, invite, code_hash, binding_hash, created_at, expires_at, ip, ua) "
        "VALUES (?,?,?,?,?,?,?,?,?)",
        (
            cid,
            address,
            invite,
            mac("code", cid, code),
            mac("bind", cid, binding),
            now.isoformat(),
            (now + dt.timedelta(seconds=CODE_TTL)).isoformat(),
            ip,
            (ua or "")[:300],
        ),
    )
    return cid, code, binding


def verify_code(c, cid, typed, binding):
    """Returns (row, None, False) for the right code on the right device;
    otherwise (None, the sentence, whether the same code may be tried again)."""
    row = c.execute("SELECT * FROM code WHERE id=?", (cid,)).fetchone()
    if not row or row["used_at"] or row["expires_at"] < ledger.now():
        return None, "That code has expired or was used already; ask for another", False
    if row["attempts"] >= CODE_TRIES:
        return None, "That code is void after five wrong tries; ask for another in fifteen minutes", False
    if not binding or not hmac.compare_digest(row["binding_hash"], mac("bind", cid, binding)):
        return (
            None,
            "That code was asked for on another device, or this browser lost its cookie; ask for one here",
            False,
        )
    typed = re.sub(r"\D", "", typed or "")
    if not hmac.compare_digest(row["code_hash"], mac("code", cid, typed)):
        c.execute("UPDATE code SET attempts=attempts+1 WHERE id=?", (cid,))
        left = CODE_TRIES - row["attempts"] - 1
        if not left:
            return None, "Not that code, and that was the last try; ask for another in fifteen minutes", False
        return None, f"Not that code; {left} more {'try' if left == 1 else 'tries'}", True
    c.execute("UPDATE code SET used_at=? WHERE id=?", (ledger.now(), cid))
    return row, None, False


# ─── sessions ────────────────────────────────────────────────────────────────
def start_session(c, gid, address, ip, ua):
    sid, now = secrets.token_urlsafe(24), ledger.now()
    ua = (ua or "")[:300]
    c.execute(
        "INSERT INTO session (id, guest, address, ip, ua, created_at, last_seen) VALUES (?,?,?,?,?,?,?)",
        (sid, gid, address, ip, ua, now, now),
    )
    ledger.event(c, "guest:signin", address, detail={"ip": ip, "ua": ua, "session": sid[:6]}, guest=gid)
    return sid


def end_sessions(c, gid, sid=None):
    q, args = "UPDATE session SET revoked_at=? WHERE guest=? AND revoked_at IS NULL", [ledger.now(), gid]
    if sid:
        q += " AND id=?"
        args.append(sid)
    c.execute(q, args)


def current(c, h):
    """The signed-in guest and session on this request, or (None, None)."""
    sid, _, sig = cookies(h).get(SESSION_COOKIE, "").partition(".")
    if not sid or not re.fullmatch(r"[0-9a-f]{64}", sig) or not hmac.compare_digest(sig, mac("session", sid)):
        return None, None
    s = c.execute("SELECT * FROM session WHERE id=? AND revoked_at IS NULL", (sid,)).fetchone()
    if not s or s["created_at"] < _since(SESSION_DAYS * 86400):
        return None, None
    g = guest(c, s["guest"])
    if not g or g["state"] == "revoked":
        return None, None
    c.execute("UPDATE session SET last_seen=? WHERE id=?", (ledger.now(), sid))
    return g, s


def admit(c, row, ip, ua):
    """After a right code: the guest it admits and a session, or (None, None).
    The invite on the code, if any, is claimed by this address when it has
    none and refuses it when it has another; failing that, the address's own
    invitation counts. A claim on a guest with an issue is told to Linear by
    the worker (linear.py), never inside this request."""
    address = row["address"]
    g = by_invite(c, row["invite"]) if row["invite"] else None
    if g and (g["state"] == "revoked" or (g["address"] and g["address"] != address)):
        g = None
    claimed = False
    if g and not g["address"]:
        change(
            c,
            g["id"],
            address,
            "guest:claimed",
            detail={"ip": ip, "ua": (ua or "")[:300]},
            address=address,
            state="claimed",
            claimed_at=ledger.now(),
        )
        g = guest(c, g["id"])
        claimed = True
    if not g:
        g = by_address(c, address)
    if not g:
        return None, None
    if g["state"] == "invited":
        change(
            c,
            g["id"],
            address,
            "guest:claimed",
            detail={"ip": ip, "ua": (ua or "")[:300]},
            state="claimed",
            claimed_at=ledger.now(),
        )
        claimed = True
    sid = start_session(c, g["id"], address, ip, ua)
    if claimed and g["issue"]:
        linear.enqueue(
            c,
            "claimed",
            {"issue": g["issue"], "name": g["name"], "address": address, "when": when(ledger.now())},
            guest=g["id"],
        )
    mirror(c, g["id"])
    return guest(c, g["id"]), sid


# ─── the guest host ──────────────────────────────────────────────────────────
def is_guest_host(h):
    return (h.headers.get("Host") or "").split(":")[0].lower() == HOST


def client_ip(h):
    return h.headers.get("Cf-Connecting-Ip") or h.client_address[0]


def same_site(h):
    """A browser's POST from another site is refused: the origin check that
    stands in for a form token on a host whose pages anyone may read."""
    origin = h.headers.get("Origin")
    if origin and urllib.parse.urlparse(origin).netloc.split(":")[0].lower() != HOST:
        return False
    return h.headers.get("Sec-Fetch-Site", "same-origin") in ("same-origin", "none")


def page(h, title, body, status=200, headers=None, strip=""):
    """A page of the guest host. `strip` is the progress strip (progress.py), which every step's page carries
    under the masthead; the office page is the strip at full size and the door has nobody to show it to."""
    h.send(status, see_page(title, strip + body), headers=headers)


def step_page(h, c, g, key, result):
    """One of the four steps' pages, with the strip that says which it is."""
    title, body, status = result
    page(h, title, body, status, strip=progress.strip(c, g, key))


def handoff(c, g, after):
    return progress.handoff(c, guest(c, g["id"]), after)


ARRIVAL = (
    ('id="mark"', 'id="seymour"'),
    ('id="eye"', 'id="seymour-eye"'),
    ('id="iris"', 'id="seymour-iris"'),
    ('id="eyeclip"', 'id="seymour-clip"'),
    ("url(#eyeclip)", "url(#seymour-clip)"),
    ('class="mark"', 'class="mark dormant"'),
    ('aria-label="An eye wearing a fedora"', 'aria-label="Seymour, the AgentSee eye, in his fedora"'),
)


def arrival_mark():
    """The masthead's mark, for the arrival (static/door.js): the site's own drawing, so a change to the eye
    reaches the door too; its ids made his own, since the masthead's are on the same page; and dormant, so
    the script's sequence is the only thing he does."""
    m = re.search(r'<div class="mark" id="mark">.*?</svg>\s*</div>', pages.lifted()["masthead"], re.S)
    svg = m.group(0) if m else ""
    for old, new in ARRIVAL:
        svg = svg.replace(old, new)
    return svg


def door(c, h, invite=None, msg=None, address="", status=200):
    g = by_invite(c, invite) if invite else None
    known = g if g and g["state"] != "revoked" else None
    hello = ""
    if known:
        hello = f"<p>An invitation for <b>{esc(known['name'])}</b>.</p>"
    elif invite:
        hello = '<p class="honesty">That invitation link is not one we know, or it has been withdrawn. The address you give is what counts.</p>'
    note = f'<p class="honesty"><b>{esc(msg)}</b></p>' if msg else ""
    hidden = f'<input type="hidden" name="invite" value="{esc(invite)}">' if invite else ""
    # Seymour meets a browser that has no cookie of ours yet: the first visit, as far as the door can tell, and
    # not a third cookie, since the footer and the privacy notice name two. static/door.js plays him; without
    # the script he is a picture above the door.
    arrival = ""
    if not (cookies(h).get(SESSION_COOKIE) or cookies(h).get(CODE_COOKIE)):
        greet = f'<p class="hello">Hello, <b>{esc(known["name"])}</b>.</p>' if known else ""
        arrival = f'<div class="arrival" id="arrival">{arrival_mark()}{greet}<p class="hint">Tap to skip</p></div>'
    body = (
        f"{arrival}"
        '<article class="lead"><p class="kicker">see.agentsee.work</p><h1>The office</h1>'
        '<p class="deck">You have been asked onto the AgentSee podcast. This is where it is arranged: the release '
        "to read and sign, the idea to flesh out, a time to record, and later the episode to watch and approve.</p></article>"
        f"{hello}{note}"
        '<form method="post" action="/enter" class="block door">'
        '<label for="address">Your email address</label>'
        f'<input type="email" id="address" name="address" value="{esc(address)}" autocomplete="email" required>'
        f'{hidden}<p><button type="submit" class="signal">Send me a code</button></p></form>'
        '<p class="muted">We email a six-digit code. Type it here, on this device, within ten minutes. '
        "Nobody at AgentSee will ever ask you for it.</p>"
        '<p class="muted">Unlike the rest of agentsee.work, this page runs a little script of ours, for the door '
        "and the office. Nothing from anyone else, and nothing that follows you.</p>"
    )
    page(h, "The office", body, status)


def code_page(h, cid, address, msg=None, status=200, headers=None):
    note = f'<p class="honesty"><b>{esc(msg)}</b></p>' if msg else ""
    body = (
        '<article class="lead"><p class="kicker">Check your email</p><h1>A code is on its way</h1>'
        f'<p class="deck">Sent to <b>{esc(address)}</b>. It works once, for ten minutes, on this device.</p></article>'
        f"{note}"
        '<form method="post" action="/code" class="block door">'
        f'<input type="hidden" name="id" value="{esc(cid)}">'
        '<label for="code">The six digits</label>'
        '<input type="text" id="code" name="code" inputmode="numeric" autocomplete="one-time-code" '
        'pattern="[0-9 ]{6,7}" maxlength="7" required autofocus>'
        '<p><button type="submit" class="signal">Come in</button></p></form>'
        f'<p class="muted">Nothing arrived? Look in the junk folder, then {link("/", "ask for another")}.</p>'
    )
    page(h, "Your code", body, status, headers)


def csp(base):
    """The guest host's content security policy: the engine's, plus the archive, where the review's signed links
    point (review.py), for the player and the posters; and this host itself as media, for the player's captions,
    which are a track served from here."""
    origin = review.archive_origin()
    if not origin:
        return base
    return base.replace("img-src 'self'", f"img-src 'self' {origin}") + f"; media-src 'self' {origin}"


def office(c, h, g, s):
    """The hub: where things stand in one sentence, then the four steps with the next one as the card with
    weight (progress.py). A guest who has done what is theirs sees who they are waiting on."""
    first = g["name"].split()[0]
    if g["signed_version"]:
        review.fetch(c, g, force=False)  # a new round, if the pipeline put one up since the last look
    w = progress.where(c, g)
    body = (
        f'<article class="lead"><p class="kicker">The office</p><h1>You\'re in, {esc(first)}.</h1>'
        f'<p class="deck">{esc(progress.summary(w))} {progress.sentence(w)}</p></article>'
        + progress.hub(w)
        + seymour.office_card(c, g)
        + '<p class="muted">Each step opens as it is ready; nothing is published until you have approved it.</p>'
        f'<p class="muted">Signed in as {esc(s["address"])} on this device since {esc(when(s["created_at"]))}. '
        "A new device asks for a code of its own.</p>"
        '<form method="post" action="/leave" class="inline"><button type="submit">Leave</button></form>'
    )
    page(h, "The office", body)


def not_found(h, status=404, msg="Not that"):
    page(h, msg, f'<article class="lead"><h1>{esc(msg)}</h1></article><p>{link("/", "The door")}</p>', status)


def get(h, c, path, q):
    if path in ("/see.css", "/engine.css", "/sign.js", "/office.js", "/time.js", "/door.js", "/review.js"):
        return h.static(STATIC, path[1:])
    for prefix, base in (("/assets/", PUBLIC / "assets"), ("/fonts/", PUBLIC / "fonts")):
        if path.startswith(prefix):
            name = path[len(prefix) :]
            return h.static(base, name) if SAFE.match(name) and (base / name).is_file() else not_found(h)
    g, s = current(c, h)
    if path == "/":
        return office(c, h, g, s) if g else door(c, h)
    m = re.fullmatch(r"/i/([A-Za-z0-9_-]{8,40})", path)
    if m:
        return h.redirect("/office") if g else door(c, h, invite=m.group(1))
    if path == "/office":
        return office(c, h, g, s) if g else h.redirect("/")
    if path == "/release":
        if not g:
            return h.redirect("/")
        return step_page(h, c, g, "release", release.release_page(c, g, nxt=handoff(c, g, "release")))
    if path == "/release.pdf":
        if not g:
            return h.redirect("/")
        if not g["signed_version"]:
            return h.redirect("/release")
        try:
            data = release.pdf_copy(c, g, g["signed_version"])
        except release.ReleaseError as e:
            return not_found(h, 503, f"Your copy could not be made just now: {e}")
        name = f'attachment; filename="agentsee-release-v{g["signed_version"]}.pdf"'
        return h.send(200, data, "application/pdf", "private, no-store", [("Content-Disposition", name)])
    m = re.fullmatch(r"/release/signature/([A-Za-z]{1,40})\.png", path)
    if m:
        png = release.signature_png(c, g, m.group(1)) if g else None
        return h.send(200, png, "image/png", "private, no-store") if png else not_found(h)
    if path == "/review":
        if not g:
            return h.redirect("/")
        # one episode's, or theirs; or the page of a recording going out in parts (`s`)
        return step_page(h, c, g, "review", parts.review_page(c, g, slug=q.get("e"), of=q.get("s")))
    if path == "/review/captions.vtt":  # the round's captions, for the player's track (review.captions_vtt)
        vtt = review.captions_vtt(parts.theirs(c, g["id"], q.get("e"))) if g else None
        return h.send(200, vtt, "text/vtt; charset=utf-8", "private, no-store") if vtt else not_found(h)
    if path == "/review/approval.html":  # their copy: of the episode named, or the latest they signed
        a = review.approval(c, g["id"], slug=q.get("e")) if g else None
        if not a:
            return h.redirect(parts.back(c, g["id"], q.get("e")) if g else "/")
        name = f'attachment; filename="agentsee-approval-round-{a["round"]}.html"'
        return h.send(
            200,
            a["html"].encode("utf-8"),
            "text/html; charset=utf-8",
            "private, no-store",
            [("Content-Disposition", name)],
        )
    if path == "/seymour":  # the pose or chain of the eye's that is theirs: to see, to pick, to swap (seymour.py)
        if not g:
            return h.redirect("/")
        return page(h, *seymour.office_page(c, g, q.get("msg")))
    if path == "/idea":
        if not g:
            return h.redirect("/")
        return step_page(h, c, g, "idea", idea.idea_page(c, g, os.environ, q=q, nxt=handoff(c, g, "idea")))
    if path == "/idea/live":  # the script asking after a reply being written: still writing, or the sections as they
        # now stand, the reply in them (static/office.js, after a reload mid-reply or a stream that broke)
        if not g or not g["signed_version"]:
            return answer(h, 200, writing=False, go="/idea" if g else "/")
        if idea.writing(g["id"]):
            return answer(h, 200, writing=True)
        sections = [
            {"id": "conversation", "html": idea.fragment(c, g, os.environ, "conversation")},
            {"id": "draft", "html": idea.fragment(c, g, os.environ, "draft")},
            {"id": "next", "html": idea.next_section(handoff(c, g, "idea"))},
        ]
        return answer(h, 200, writing=False, sections=sections)
    if path == "/idea/skill.md":
        if not g:
            return h.redirect("/")
        text = idea.skill_text(c)
        return h.send(
            200,
            text.encode("utf-8"),
            "text/markdown; charset=utf-8",
            "private, no-store",
            [("Content-Disposition", 'attachment; filename="agentsee-guest-episode.md"')],
        )
    if path == "/idea/headshot":
        shot = idea.headshot(c, g["id"]) if g else None
        return h.send(200, shot["data"], shot["type"], "private, no-store") if shot else not_found(h)
    if path == "/time":
        if not g:
            return h.redirect("/")
        return step_page(h, c, g, "time", schedule.time_page(c, g, nxt=handoff(c, g, "time")))
    if path == "/time/recording.ics":
        b = schedule.booked(c, g["id"]) if g else None  # under a request to move it, still the booking
        if not b:
            return h.redirect("/time" if g else "/")
        return h.send(
            200,
            schedule.ics(b, g).encode("utf-8"),
            "text/calendar; charset=utf-8",
            "private, no-store",
            [("Content-Disposition", 'attachment; filename="agentsee-recording.ics"')],
        )
    m = re.fullmatch(r"/join/([A-Za-z0-9_-]{12,24})", path)
    if m:  # no sign-in: the id is the secret, the window is the lock, and the host admits the guest in the studio
        b = schedule.booking(c, m.group(1))
        if not b:
            return not_found(h)
        state, url = schedule.join(c, b, client_ip(h), h.headers.get("User-Agent", ""))
        if url:
            return h.redirect(url)
        if state == "studio":
            return not_found(h, 503, "The studio link is not set on this engine; write to hello@agentsee.work")
        return page(h, *schedule.join_page(c, b, state))
    if path in (
        "/enter",
        "/code",
        "/leave",
        "/release/sign",
        "/idea/say",
        "/idea/brief",
        "/idea/about",
        "/time/ask",
        "/time/withdraw",
        "/review/note",
        "/review/cut",
        "/review/approve",
        "/review/split/approve",
        "/review/split/refuse",
        "/seymour/claim",
    ):
        return h.redirect("/")
    return not_found(h)


def live(h):
    """A form sent by the office's script (static/office.js), which wants the section back, not a page."""
    return h.headers.get("X-Office") == "live"


def answer(h, status, **data):
    h.send(status, json.dumps(data), "application/json; charset=utf-8", "no-store")


PULSE = (
    15  # seconds between the comments the stream carries while the model is silent, so no proxy's idle clock runs out
)


def say(h, c, g, form):
    """The guest's message to the office. With `Accept: text/event-stream` (static/office.js) the reply
    streams as it is written: `delta` events, then `done` with the turn's HTML and the sections the reply
    changed (the conversation's at the start and when the caps close it, the draft's and the hand-off's when
    one is written), or `fail` with a sentence, whether the guest's words were kept, and whether an earlier
    reply is still being written. A comment goes down the line every PULSE seconds while nothing else does.
    When the browser has gone (the page reloaded, a phone asleep) the reply is finished and kept all the same,
    so the next visit shows it instead of two of the guest's turns in a row, and nothing paid for is lost.
    Without the header, the reply is waited for and the page comes back whole."""
    streaming = "text/event-stream" in h.headers.get("Accept", "")
    start = form.get("start") == "1"
    first = not g["brief"]  # the first draft is the one that gets the mail, with the next step in it
    if not streaming:
        try:
            idea.reply(c, g, os.environ, form.get("text"), start=start)
        except idea.IdeaError as e:
            return step_page(h, c, g, "idea", idea.idea_page(c, g, os.environ, str(e), 400, nxt=handoff(c, g, "idea")))
        if first and guest(c, g["id"])["brief"]:
            drafted(c, guest(c, g["id"]))
        return h.redirect("/idea#conversation")
    h.send_response(200)
    h.send_header("Content-Type", "text/event-stream; charset=utf-8")
    h.send_header("Cache-Control", "no-store")
    h.send_header("X-Accel-Buffering", "no")
    h.end_headers()
    gone, wire, over = False, threading.Lock(), threading.Event()

    def emit(event, data):  # one event, or a comment when there is no event; nothing once the browser has gone
        nonlocal gone
        line = f"event: {event}\ndata: {json.dumps(data)}\n\n" if event else ": writing\n\n"
        with wire:
            if gone:
                return
            try:
                h.wfile.write(line.encode("utf-8"))
                h.wfile.flush()
            except OSError:  # the browser closed the stream: the reply goes on, and is kept
                gone = True

    def pulse():
        while not over.wait(PULSE):
            emit(None, None)

    threading.Thread(target=pulse, daemon=True).start()
    before = len(idea.turns(c, g["id"]))
    try:
        out, stop, wrote = idea.reply(c, g, os.environ, form.get("text"), lambda s: emit("delta", {"t": s}), start)
    except idea.IdeaError as e:
        emit("fail", {"m": str(e), "kept": len(idea.turns(c, g["id"])) > before, "writing": idea.writing(g["id"])})
        return None
    except Exception as e:  # noqa: BLE001 — the stream is open, so the sentence goes down it before the trace goes up
        why = f"The office's assistant stopped mid-reply ({type(e).__name__}); say that again."
        emit("fail", {"m": why, "kept": len(idea.turns(c, g["id"])) > before, "writing": False})
        raise
    finally:
        over.set()
    g = guest(c, g["id"])
    sections = []
    if start or idea.allowed(c, g, os.environ):
        sections.append({"id": "conversation", "html": idea.fragment(c, g, os.environ, "conversation")})
    if wrote:
        sections.append({"id": "draft", "html": idea.fragment(c, g, os.environ, "draft")})
        sections.append({"id": "next", "html": idea.next_section(progress.handoff(c, g, "idea"))})
    emit("done", {"html": idea.turn_html("agent", out), "sections": sections})
    if wrote and first:  # after the reply and the sections are out: the swap waits the mail's second, the words do not
        drafted(c, g)
    return None


def post(h, c, path, form, files=None):
    if not same_site(h):
        return not_found(h, 403, "That form came from somewhere else")
    ip, ua = client_ip(h), h.headers.get("User-Agent", "")
    if path.startswith("/idea/"):
        g, s = current(c, h)
        if not g:
            return h.redirect("/")
        if path == "/idea/say":
            return say(h, c, g, form)
        at = {"/idea/brief": "draft", "/idea/about": "about"}.get(path)
        if not at:
            return not_found(h)
        first = at == "draft" and not g["brief"]
        try:  # the section comes back in place with its word; without script, the page does, at that section
            if at == "draft":
                idea.save_brief(c, g, form.get("brief"), "guest")
            else:
                idea.save_about(c, g, form, files or {})
        except idea.IdeaError as e:
            if live(h):
                return answer(h, 400, ok=False, error=str(e))
            return h.redirect("/idea?" + urllib.parse.urlencode({"err": str(e), "at": at}) + f"#{at}")
        if first:
            drafted(c, guest(c, g["id"]))
        mirror(c, g["id"])
        if live(h):
            g = guest(c, g["id"])
            sections = [{"id": at, "html": idea.fragment(c, g, os.environ, at, idea.word("Saved."))}]
            if at == "draft":  # the hand-off under the draft changes with it: the time, once there is a draft
                sections.append({"id": "next", "html": idea.next_section(progress.handoff(c, g, "idea"))})
            return answer(h, 200, ok=True, sections=sections)
        return h.redirect(f"/idea?saved={at}#{at}")
    if path == "/enter":
        invite = " ".join((form.get("invite") or "").split()) or None
        if invite and not re.fullmatch(r"[A-Za-z0-9_-]{8,40}", invite):
            invite = None
        address = clean_address(form.get("address"))
        if not address:
            return door(c, h, invite, "That is not an email address", form.get("address", "")[:120], 400)
        try:
            cid, code, binding = request_code(c, address, invite, ip, ua)
        except Throttled as e:
            return door(c, h, invite, str(e), address, 429)
        try:
            msgid = mail.send(address, "Your code for the AgentSee office", CODE_MAIL.format(code=code))
        except mail.MailError as e:
            mail.record(c, "see", address, "code", error=e)
            why = f"We could not send the code: {e}. Try again in a minute; if it keeps happening, write to hello@agentsee.work."
            return door(c, h, invite, why, address, 502)
        mail.record(c, "see", address, "code", msgid)
        return code_page(h, cid, address, headers=[set_cookie(CODE_COOKIE, binding, CODE_TTL)])
    if path == "/code":
        cid = form.get("id", "")
        if not re.fullmatch(r"[A-Za-z0-9_-]{6,20}", cid):
            return h.redirect("/")
        row, why, again = verify_code(c, cid, form.get("code", ""), cookies(h).get(CODE_COOKIE))
        if not row:
            if again:
                return code_page(
                    h, cid, c.execute("SELECT address FROM code WHERE id=?", (cid,)).fetchone()[0], why, 400
                )
            return door(c, h, msg=why, status=400)
        g, sid = admit(c, row, ip, ua)
        if not g:
            ledger.event(c, "guest:refused", row["address"], detail={"ip": ip, "invite": row["invite"]})
            why = "There is no invitation for this address. If you were expecting one, write to hello@agentsee.work."
            return door(c, h, msg=why, status=403)
        return h.redirect(
            "/office",
            headers=[
                set_cookie(SESSION_COOKIE, session_cookie(sid), SESSION_DAYS * 86400),
                set_cookie(CODE_COOKIE, "", 0),
            ],
        )
    if path == "/leave":
        g, s = current(c, h)
        if s:
            end_sessions(c, g["id"], s["id"])
            ledger.event(c, "guest:left", s["address"], detail={"session": s["id"][:6]}, guest=g["id"])
            mirror(c, g["id"])
        return h.redirect("/", headers=[set_cookie(SESSION_COOKIE, "", 0)])
    if path in ("/time/ask", "/time/withdraw"):
        g, s = current(c, h)
        if not g:
            return h.redirect("/")
        try:
            if path == "/time/ask":
                times = [form.get("when0"), form.get("when1"), form.get("when2")]
                schedule.ask(c, g, form.get("tz"), times, s["address"])
            else:
                b = schedule.current(c, g["id"])
                if not b:
                    raise schedule.ScheduleError("Nothing to withdraw")
                schedule.withdraw(c, b, g, s["address"])
        except schedule.ScheduleError as e:
            if live(h):
                return answer(h, 400, ok=False, error=str(e))
            return step_page(h, c, g, "time", schedule.time_page(c, g, str(e), 400, nxt=handoff(c, g, "time")))
        mirror(c, g["id"])
        if live(h):
            html = schedule.time_body(c, guest(c, g["id"]), nxt=handoff(c, g, "time"))
            return answer(h, 200, ok=True, sections=[{"id": "time", "html": html}])
        return h.redirect("/time")
    if path == "/release/sign":
        g, s = current(c, h)
        if not g:
            return h.redirect("/")
        if form.get("strokes", "0") == "0" or not form.get("signature"):
            why = "Draw your signature in the box, or choose a photo of it"
            if live(h):
                return answer(h, 400, ok=False, error=why)
            return step_page(h, c, g, "release", release.release_page(c, g, why, 400))
        try:
            g, n, keys, sent = release.sign_as_guest(
                c, g, form.get("name"), form.get("signature"), form.get("agree") == "yes", ip, ua
            )
        except release.ReleaseError as e:
            if live(h):  # the drawing stays on the pad; only the word changes
                return answer(h, 400, ok=False, error=str(e))
            return step_page(h, c, g, "release", release.release_page(c, g, str(e), 400))
        tell(c, g, "signed", s["address"], version=n, copy=keys.get("pdf") or keys.get("html"))
        mirror(c, g["id"])
        if live(h):
            return answer(h, 200, ok=True, go="/release")
        return h.redirect("/release")
    if path == "/review/note":
        g, s = current(c, h)
        if not g:
            return h.redirect("/")
        slug = form.get("slug")  # the episode the form was on; none from a page made when a guest had one
        try:  # a note is sent as it is made: to the archive, to the hosts by mail, to the issue
            told = review.add_note(c, g, parts.guard(c, g["id"], slug), form.get("text"), form.get("at"))
            tell(c, g, "noted", s["address"], **told)
        except review.ReviewError as e:
            if live(h):
                return answer(h, 400, ok=False, error=str(e))
            return step_page(h, c, g, "review", parts.review_page(c, g, str(e), 400, slug=slug))
        mirror(c, g["id"])
        if live(h):
            row = review.current(c, g["id"], told["slug"])
            return answer(
                h, 200, ok=True, sections=[{"id": "notes", "html": review.notes_body(c, g, row, idea.word("Sent."))}]
            )
        return h.redirect(parts.back(c, g["id"], told["slug"], anchor="notes"))
    if path == "/review/cut":
        g, s = current(c, h)
        if not g:
            return h.redirect("/")
        try:
            nid = int(form.get("id") or 0)
            told = review.answer_cut(c, g, nid, form.get("answer") == "yes")  # the note says which episode
            tell(c, g, "cut", s["address"], **told)
        except review.ReviewError as e:
            if live(h):
                return answer(h, 400, ok=False, error=str(e))
            return step_page(h, c, g, "review", parts.review_page(c, g, str(e), 400))
        mirror(c, g["id"])
        if live(h):
            row = review.current(c, g["id"], told["slug"])
            return answer(h, 200, ok=True, sections=[{"id": "notes", "html": review.notes_body(c, g, row)}])
        return h.redirect(parts.back(c, g["id"], told["slug"], anchor="notes"))
    if path == "/seymour/claim":  # a claim, or a swap when they hold one: from the review's section or their page
        g, s = current(c, h)
        if not g:
            return h.redirect("/")
        back = "review" if form.get("back") == "review" else "seymour"
        slug = form.get("e") if back == "review" else None  # the episode whose review the board was on
        try:
            if not seymour.may_pick(c, g):
                raise seymour.SeymourError("You pick yours once your episode is here to watch")
            kind, name = seymour.parse(form.get("pick"))
            tell(c, g, "seymour", s["address"], **seymour.take(c, kind, name, s["address"], guest=g, slug=slug))
        except seymour.SeymourError as e:
            if live(h):
                return answer(h, 400, ok=False, error=str(e))
            if back == "review":
                return step_page(h, c, g, "review", parts.review_page(c, g, str(e), 400, slug=slug))
            return page(h, *seymour.office_page(c, g, str(e), 400))
        mirror(c, g["id"])
        if live(h):
            html = seymour.guest_section(c, g, idea.word(f"The {kind} {name} is yours."), back, slug)
            return answer(h, 200, ok=True, sections=[{"id": "seymour", "html": html}])
        return h.redirect(parts.back(c, g["id"], slug, anchor="seymour") if back == "review" else "/seymour")
    if path == "/review/approve":
        g, s = current(c, h)
        if not g:
            return h.redirect("/")
        if form.get("strokes", "0") == "0" or not form.get("signature"):
            why = "Draw your signature in the box, or choose a photo of it"
            if live(h):
                return answer(h, 400, ok=False, error=why)
            return step_page(h, c, g, "review", parts.review_page(c, g, why, 400, slug=form.get("slug")))
        try:
            a, keys, sent = review.approve(c, g, form, ip, ua)  # of the episode the form names
        except review.ReviewError as e:
            if live(h):
                return answer(h, 400, ok=False, error=str(e))
            return step_page(h, c, g, "review", parts.review_page(c, g, str(e), 400, slug=form.get("slug")))
        row = review.current(c, g["id"], a["slug"])
        tell(
            c,
            g,
            "approved",
            s["address"],
            gid=g["id"],
            slug=a["slug"],
            round=a["round"],
            title=review.title_of(row),
            vetoed=json.loads(a["vetoed"]),
            copy=keys.get("json"),
        )
        mirror(c, g["id"])
        back = review.address(c, g["id"], a["slug"], anchor="approve")
        if live(h):
            return answer(h, 200, ok=True, go=back)
        return h.redirect(back)
    if path == "/review/split/approve":  # every part of a recording in parts, with one signature (parts.sign)
        g, s = current(c, h)
        if not g:
            return h.redirect("/")
        of = form.get("of")
        try:
            if form.get("strokes", "0") == "0" or not form.get("signature"):
                raise parts.PartsError("Draw your signature in the box, or choose a photo of it")
            sp, done, keys, sent = parts.sign(c, g, form, ip, ua)
        except review.ReviewError as e:
            if live(h):
                return answer(h, 400, ok=False, error=str(e))
            return step_page(h, c, g, "review", parts.review_page(c, g, str(e), 400, of=of))
        tell(
            c,
            g,
            "split_approved",
            s["address"],
            gid=g["id"],
            of=sp["of"],
            parts=sp["n"],
            rounds=", ".join(f"{a['slug']} round {a['round']}" for a in done),
            vetoed=[f for a in done for f in json.loads(a["vetoed"])],
            copies=[k["json"] for k in keys.values() if k.get("json")],
            # each copy that did not reach the archive, by its key: said on the issue, and mended by
            # `engine.py split mirror`
            missing=[
                review.key(g["id"], slug, f"approval.{kind}")
                for slug, k in keys.items()
                for kind in ("json", "html")
                if not k.get(kind)
            ],
        )
        mirror(c, g["id"])
        back = parts.address(g["id"], sp["of"], anchor="approve")
        if live(h):
            return answer(h, 200, ok=True, go=back)
        return h.redirect(back)
    if path == "/review/split/refuse":  # a new thing is not right, or the split itself: the hosts hear (parts.refuse)
        g, s = current(c, h)
        if not g:
            return h.redirect("/")
        of = form.get("of")
        try:
            told = parts.refuse(c, g, form, ip, ua)
        except review.ReviewError as e:
            if live(h):
                return answer(h, 400, ok=False, error=str(e))
            return step_page(h, c, g, "review", parts.review_page(c, g, str(e), 400, of=of))
        page_ = refused_to_hosts(c, g, told)
        tell(c, g, "split_refused", s["address"], page=page_, **told)
        mirror(c, g["id"])
        back = parts.back(c, g["id"], told["of"]) if not told["stands"] else "/review"
        if live(h):
            return answer(h, 200, ok=True, go=back)
        return h.redirect(back)
    return not_found(h)


def refused_to_hosts(c, g, told):
    """The hosts hear that a guest did not sign a recording in parts (`told` is parts.refuse's). When the
    guest would rather it went out whole, the parts of it already in the ledger stop where they are first
    (arrive.guest_said_whole), and the mail says which, and what of each is out: the hosts decide the
    rest. Returns the hosts' page for the split, which the mail ends on."""
    page_ = f"https://{ENGINE}{parts.address(g['id'], told['of'], host=True)}"
    what = "would rather it went out whole" if told["whole"] else "says something is not right"
    here = arrive.guest_said_whole(c, told["of"], "engine") if told["whole"] else []
    review._mail_hosts(
        c,
        g,
        f"{g['name']} {what}: {told['of']} in {told['parts']} parts",
        remind.compose(
            [
                f"{g['name']} did not sign {told['of']} in {told['parts']} parts ({told['rounds']}). In their words:",
                "    " + told["text"].replace("\n", "\n    "),
                *(["Not right: " + "; ".join(told["items"]) + "."] if told["items"] else []),
                (
                    "They would rather the episode went out whole. "
                    + (
                        "It stands as they approved it, and is listed in their office again."
                        if told["stands"]
                        else "They have not approved it whole."
                    )
                )
                if told["whole"]
                else "Their page waits. It asks them again when one of you sends the split again, after a new "
                "round of the part or as it stands.",
                *in_ledger(g, here),
                f"    {page_}",
            ]
        ),
    )
    return page_


def in_ledger(g, here):
    """What the hosts are told of the parts already in the ledger when their guest says the recording
    should go out whole (`here` is arrive.guest_said_whole's): that their plans are held, then each part
    with what of it a platform already has, and its page. Nothing is taken down or out of a plan for them."""
    if not here:
        return []
    first, one = g["name"].split()[0], len(here) == 1
    lines = [
        f"{len(here)} of its parts {'is' if one else 'are'} in the ledger already, and "
        f"{'its plan is' if one else 'their plans are'} held: nothing more of {'it' if one else 'them'} is sent, "
        f"and {'its plan' if one else 'a plan'} cannot be confirmed until {first} approves the parts. Nothing was "
        "taken out of a plan, and nothing was taken down."
    ]
    for x in here:
        was = "its confirmation was taken back" if x["held"] else "it was not confirmed"
        gone = (
            f"{x['out']} of its posts {'is' if x['out'] == 1 else 'are'} out, and {'stays' if x['out'] == 1 else 'stay'} "
            "out until one of you takes them down by hand"
            if x["out"]
            else "none of its posts is out"
        )
        lines += [
            f"{x['slug']}, episode {x['number']} for {x['release']}: {was}; {gone}.",
            f"    https://{ENGINE}/episodes/{x['slug']}",
        ]
    return lines


# ─── the engine's Guests screen ──────────────────────────────────────────────
def state_word(s):
    return f'<span class="status-word status-{esc(s)}" title="{esc(STATES.get(s, ""))}">{esc(s)}</span>'


def guests_page(c, csrf, msg=None):
    rows = []
    for g in c.execute("SELECT * FROM guest ORDER BY created_at DESC"):
        rows.append(
            [
                link(f"/guests/{g['id']}", g["name"]),
                esc(g["address"] or "—"),
                esc(g["issue"] or ""),
                state_word(g["state"]),
                progress.cell(c, g, remind.mark(c, g)),
                f'<span class="mono">{esc(invite_url(g))}</span>'
                if g["state"] != "revoked"
                else '<span class="muted">withdrawn</span>',
                esc(when(g["claimed_at"])),
                esc(when(g["signed_at"])),
                schedule.summary(c, g["id"]),
            ]
        )
    note = f'<p class="honesty"><b>{esc(msg)}</b></p>' if msg else ""
    form = (
        f'<form method="post" action="/guests/find" class="block"><input type="hidden" name="_t" value="{esc(csrf)}">'
        '<div class="row"><div><label for="name">Name</label><input type="text" id="name" name="name" required maxlength="80"></div>'
        '<div><label for="address">Email address, if known</label><input type="email" id="address" name="address"></div>'
        '<div><button type="submit" class="signal">Find their issue</button></div></div></form>'
        "<p class=\"muted\">The next page finds the guest's issue in the podcast's project by their name, or makes one. "
        "A link carries an id, not a secret. With an address, the invitation is emailed as it is made, and no other "
        "address can claim it. Without one, paste the link yourself; the first address that passes a code claims it.</p>"
    )
    body = (
        '<article class="lead"><h1>Guests</h1><p class="deck">Who has been invited onto the podcast, and how far '
        f"each has come through {esc(HOST)}: Next is the step that is theirs to do and how long it has been, a week "
        "or more marked. The guest's own journey is theirs; this is the view from the office.</p></article>"
        + note
        + section("New", "An invitation", form)
        + section(
            "Guests",
            f"{len(rows)} invited",
            table(["Guest", "Address", "Issue", "State", "Next", "Invitation", "Claimed", "Signed", "Booked"], rows)
            if rows
            else "<p>No guests yet.</p>",
        )
    )
    return "Guests", body


def find_page(c, env, csrf, name, address):
    """The second step of an invitation: which issue is the guest's. The
    project's candidates by name, closest first and marked when another
    invitation has them; a new issue with its angle; none yet; or an
    identifier typed. Linear's failure is a sentence, and the typed route
    still works."""
    name = " ".join((name or "").split())[:80]
    if not name:
        return None
    address = " ".join((address or "").split())
    found, note = [], ""
    if not linear.ready(env):
        note = (
            f'<p class="honesty">Linear is not set up on this engine (missing {esc(linear.NEEDS)}), so there is no '
            "search: give the identifier, or none yet.</p>"
        )
    else:
        try:
            found = candidates(c, env, name)
        except linear.LinearError as e:
            note = f'<p class="honesty"><b>Linear did not answer: {esc(e)}</b> Give the identifier, or try again.</p>'
    choices = []
    for n, i in enumerate(found):
        state = f' <span class="muted">{esc((i.get("state") or {}).get("name", ""))}</span>'
        taken = f' <span class="muted">already {esc(i["taken"])}&#8217;s</span>' if i["taken"] else ""
        choices.append(
            f'<label><input type="radio" name="issue" value="{esc(i["identifier"])}"{" checked" if n == 0 else ""}>'
            f'<span><b class="mono">{esc(i["identifier"])}</b> {esc(i["title"])}{state}{taken}</span></label>'
        )
    choices.append(
        f'<label><input type="radio" name="issue" value="new"{"" if found else " checked"}>'
        f'<span>A new issue, <span class="mono">Guest episode: {esc(name)} —</span></span>'
        '<input type="text" name="angle" placeholder="the angle, in a few words" maxlength="120"></label>'
        '<label><input type="radio" name="issue" value=""><span>No issue yet</span></label>'
    )
    project = (ledger.CONFIG.get("linear") or {}).get("project", "the podcast")
    deck = (
        f"{len(found)} in the {esc(project)} project mention the name, closest first."
        if found
        else f"Nothing in the {esc(project)} project mentions the name."
    )
    form = (
        f'<form method="post" action="/guests/new" class="block"><input type="hidden" name="_t" value="{esc(csrf)}">'
        f'<input type="hidden" name="name" value="{esc(name)}"><input type="hidden" name="address" value="{esc(address)}">'
        '<div class="choices">' + "".join(choices) + "</div>"
        '<div class="row"><div><label for="other">Or its identifier</label><input type="text" id="other" name="other" '
        'placeholder="AGE-73" pattern="[A-Za-z]{2,6}-[0-9]{1,6}"></div>'
        f'<div><button type="submit" class="signal">{"Make the invitation and email it" if address else "Make the invitation"}'
        "</button></div></div></form>"
    )
    body = (
        f'<article class="lead"><h1>{esc(name)}</h1><p class="deck">Which issue is theirs? {deck} '
        f"The invitation goes to {esc(address) if address else 'no address yet'}.</p></article>"
        + note
        + section("Issue", "Theirs, or a new one", form)
    )
    return name, body


def guest_page(c, gid, csrf, msg=None, who=None):
    g = guest(c, gid)
    if not g:
        return None
    facts = [
        ("State", state_word(g["state"]) + f' <span class="muted">{esc(STATES.get(g["state"], ""))}</span>'),
        (
            "Address",
            esc(g["address"]) if g["address"] else '<span class="muted">none yet; the first through claims it</span>',
        ),
        (
            "Issue",
            link(f"https://linear.app/agentsee/issue/{g['issue']}", g["issue"], True)
            if g["issue"]
            else '<span class="muted">none</span>',
        ),
        (
            "Invitation",
            f'<span class="mono">{esc(invite_url(g))}</span>'
            if g["state"] != "revoked"
            else '<span class="muted">withdrawn</span>',
        ),
        ("Made", f"{esc(when(g['created_at']))} by {esc(g['created_by'])}"),
        ("Claimed", esc(when(g["claimed_at"])) or '<span class="muted">not yet</span>'),
        ("Next", progress.host_line(c, g) if g["claimed_at"] else '<span class="muted">not in yet</span>'),
        (
            "Release",
            f"signed version {g['signed_version']} on {esc(when(g['signed_at']))}; "
            f"{link(f'/guests/{gid}/release.pdf', 'the signed copy')} "
            f'<span class="mono">guests/{esc(gid)}/release-v{g["signed_version"]}.pdf</span>'
            if g["signed_version"]
            else '<span class="muted">not signed yet</span>',
        ),
        (
            "Idea",
            f"{idea.exchanges(c, gid)} exchanges with the office"
            + (f"; run-sheet drafted {esc(when(g['brief_at']))}" if g["brief"] else "; no draft yet")
            + (f"; shown as {esc(g['shown_name'])}, {esc(g['tz'] or 'no time zone')}" if g["shown_name"] else ""),
        ),
        ("Review", "<br>".join(x for x in (review.host_line(c, gid), parts.host_line(c, g)) if x)),
        ("Seymour", seymour.host_fact(c, g)),
    ]
    if g["revoked_at"]:
        facts.append(("Withdrawn", esc(when(g["revoked_at"]))))
    facts.append(("Archive", f'<span class="mono">guests/{esc(gid)}/guest.json</span>'))
    dl = '<dl class="facts">' + "".join(f"<dt>{esc(k)}</dt><dd>{v}</dd>" for k, v in facts) + "</dl>"
    note = f'<p class="honesty"><b>{esc(msg)}</b></p>' if msg else ""
    acts = []
    if g["state"] == "revoked":
        acts.append(button(f"/guests/{gid}/reissue", "Reissue, with a new link", csrf, "signal"))
    else:
        if g["address"]:
            again = c.execute(
                "SELECT 1 FROM event WHERE guest=? AND what='mail:sent' AND detail LIKE '%\"subject\": \"invitation\"%'",
                (gid,),
            ).fetchone()
            label = "Send the invitation again by email" if again else "Send the invitation by email"
            acts.append(button(f"/guests/{gid}/send", label, csrf, "signal"))
            if g["claimed_at"] and progress.where(c, g)["next"]:
                acts.append(button(f"/guests/{gid}/nudge", "Email them the next step", csrf))
        acts.append(button(f"/guests/{gid}/reissue", "New link, every session ended", csrf))
        acts.append(button(f"/guests/{gid}/revoke", "Withdraw", csrf, confirm=True))
    sessions = c.execute("SELECT * FROM session WHERE guest=? ORDER BY created_at DESC", (gid,)).fetchall()
    srows = [
        [
            esc((s["ua"] or "")[:60]),
            f'<span class="mono">{esc(s["ip"] or "")}</span>',
            esc(when(s["created_at"])),
            esc(when(s["last_seen"])),
            '<span class="muted">ended</span>' if s["revoked_at"] else "open",
        ]
        for s in sessions
    ]
    events = c.execute("SELECT * FROM event WHERE guest=? ORDER BY at DESC LIMIT 50", (gid,)).fetchall()
    body = f'<article class="lead"><h1>{esc(g["name"])}</h1></article>{note}{dl}'
    body += section("Now", "Actions", '<div class="actions">' + "".join(acts) + "</div>")
    body += schedule.host_section(c, g, csrf, host_name(who))
    body += seymour.assign_section(c, g, csrf)
    if g["brief"]:
        body += section("Run-sheet", "The draft, as it stands", f'<pre class="brief">{esc(g["brief"])}</pre>')
    body += section(
        "Devices",
        f"{sum(1 for s in sessions if not s['revoked_at'])} signed in",
        table(["Device", "IP", "Signed in", "Last seen", "State"], srows) if srows else "<p>No sign-in yet.</p>",
    )
    body += section(
        "Record",
        "What happened, in the guest's words where they are the guest's",
        table(
            ["When", "Who", "What", "Detail"],
            [
                [
                    esc(when(ev["at"], "%d %b %H:%M")),
                    esc(ev["who"]),
                    esc(ev["what"]),
                    f'<span class="mono">{esc(ev["detail"] or "")}</span>',
                ]
                for ev in events
            ],
        ),
    )
    return g["name"], body


def act(c, g, action, who, form=None):
    """One action on one guest from the engine's screen. Returns the sentence the screen shows."""
    gid = g["id"]
    if action in ("accept", "decline", "cancel", "move", "set"):  # the booking (schedule.py), by the host behind
        b = schedule.booked(c, gid) if action == "move" else schedule.current(c, gid)
        if not b and action != "set":
            raise ValueError("No booking to move" if action == "move" else "No request or booking to answer")
        form = form or {}
        note = form.get("note")
        try:
            if action == "set":  # a host books a guest who has not asked, once the run-sheet is drafted
                msg = schedule.place(c, g, host_name(who), who, form.get("when"), note)
            elif action == "move":
                msg = schedule.move(c, b, host_name(who), who, form.get("when"), note)
            elif action == "cancel":
                msg = schedule.cancel(c, b, host_name(who), who, note)
            else:  # accept carries the ticked tiles, pick0..pick2; decline is none of them
                picks = [i for i in range(3) if form.get(f"pick{i}")] if action == "accept" else []
                if action == "accept" and not picks:
                    raise ValueError("Tick the times you can do, or say none of these")
                msg = schedule.answer(c, b, host_name(who), picks, who, note, force=bool(form.get("force")))
        except schedule.ScheduleError as e:
            raise ValueError(str(e)) from None
        mirror(c, gid)
        return msg
    if action in ("seymour", "seymour/release"):  # a host gives the guest a pose or chain, or lets theirs go
        try:
            if action == "seymour":
                kind, name = seymour.parse((form or {}).get("pick"))
                told = seymour.take(c, kind, name, who, guest=g, how="assigned")
                tell(c, g, "seymour", who, **told)
                msg = f"The {kind} {name} is {g['name'].split()[0]}'s" + (
                    f", in place of {told['was']}" if told["was"] else ""
                )
            else:
                row = seymour.of_guest(c, gid)
                if not row:
                    raise seymour.SeymourError("They hold none to release")
                seymour.release(c, row["kind"], row["name"], who)
                was = f"the {row['kind']} {row['name']}"
                tell(c, g, "seymour", who, how="released", was=was, what=None, gid=gid)
                msg = f"Released: {was} is free again"
        except seymour.SeymourError as e:
            raise ValueError(str(e)) from None
        mirror(c, gid)
        return msg
    if action == "send":
        if g["state"] == "revoked":
            raise ValueError("Withdrawn; reissue first")
        if not g["address"]:
            raise ValueError("No address to send it to; paste the link instead")
        text = INVITE_MAIL.format(name=g["name"].split()[0], who=host_name(who), url=invite_url(g))
        try:
            msgid = mail.send(g["address"], "An invitation to the AgentSee podcast", text)
        except mail.MailError as e:
            mail.record(c, who, g["address"], "invitation", error=e, guest=gid)
            raise ValueError(f"Not sent: {e}") from None
        mail.record(c, who, g["address"], "invitation", msgid, guest=gid)
        tell(c, g, "sent", who)
        return f"Sent to {g['address']}"
    if action == "nudge":
        if g["state"] == "revoked":
            raise ValueError("Withdrawn; reissue first")
        return nudge(c, g, who)
    if action == "revoke":
        revoke(c, gid, who)
        return "Withdrawn; the link and every session are dead"
    if action == "reissue":
        reissue(c, gid, who)
        return "A new link; the old one and every session are dead"
    raise ValueError("No such action")
