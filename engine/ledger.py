"""
The ledger: what closes the loop. Not a tool; the engine's modules import it.

One SQLite file, one table per noun in the design (AGE-69): an episode has
deliverables; a post is a deliverable on a platform from an account, with
its short-link id, its text, when it is due, what the platform called it and
where it lives; snapshots and spend hang off posts; clicks and downloads
arrive from the edges; a lead is where an enquiry says it came from. Events
are the audit trail: who did what, when, in the engine. A claim is one of
Seymour's poses or chains and the one person it belongs to (seymour.py): the
primary key is one owner to each, the unique owner one each to a person.
A review is a guest's and an episode's (episode_review, AGE-166): the round
in hand of each episode a guest has to watch, so two parts of one recording,
or a second episode with a guest who came back, are held side by side.
A recording that goes out in parts (parts.py, AGE-167) is held from its guest
until a host sends it: split_turn holds each sending, each refusal and each
taking back, by guest and recording, with the rounds it was of, and a part a
host set aside; split_consent the sentence a guest reads there when their
release does not carry the clause, version by version. An approval made on
that page carries what it was of in `split`. A review once seen as a part
stays one (episode_review.part_of), whatever a later record of it says, and
an approval keeps the record written to the archive for it, byte for byte
(approval.record_json), so a copy the archive lost can be written again.

Where the file lives: $ENGINE_DATA/ledger.sqlite, or build/engine/ beside the
episodes when that is unset (gitignored, like everything under build/). Every
caller opens its own connection; the file is the shared state, and SQLite's
write lock is the lock.
"""

import datetime as dt
import json
import os
import pathlib
import sqlite3
from zoneinfo import ZoneInfo

ROOT = pathlib.Path(__file__).resolve().parent.parent
CONFIG = json.loads((ROOT / "engine" / "config.json").read_text(encoding="utf-8"))
ZONE = ZoneInfo(CONFIG["timezone"])

SCHEMA = """
CREATE TABLE IF NOT EXISTS episode (
  slug TEXT PRIMARY KEY, number TEXT, title TEXT, release TEXT, release_at TEXT,
  guid TEXT, url TEXT, media_url TEXT, approved_by TEXT, approved_at TEXT, staged_at TEXT,
  release_json TEXT NOT NULL, source_dir TEXT, ingested_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS deliverable (
  id INTEGER PRIMARY KEY, episode TEXT NOT NULL REFERENCES episode(slug) ON DELETE CASCADE,
  name TEXT NOT NULL, kind TEXT NOT NULL, sha256 TEXT, bytes INTEGER, type TEXT,
  duration REAL, width INTEGER, height INTEGER, url TEXT, archived INTEGER NOT NULL DEFAULT 0,
  UNIQUE(episode, name));
CREATE TABLE IF NOT EXISTS post (
  id INTEGER PRIMARY KEY, episode TEXT NOT NULL REFERENCES episode(slug) ON DELETE CASCADE,
  asset TEXT NOT NULL, platform TEXT NOT NULL, account TEXT NOT NULL,
  link_id TEXT UNIQUE, link_url TEXT, media TEXT, title TEXT, text TEXT NOT NULL DEFAULT '',
  scheduled_at TEXT, published_at TEXT, remote_id TEXT, permalink TEXT,
  status TEXT NOT NULL DEFAULT 'planned', last_error TEXT, attempts INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
  UNIQUE(episode, asset, platform, account));
CREATE INDEX IF NOT EXISTS post_due ON post(status, scheduled_at);
CREATE TABLE IF NOT EXISTS snapshot (
  id INTEGER PRIMARY KEY, post INTEGER REFERENCES post(id) ON DELETE CASCADE, account TEXT,
  platform TEXT NOT NULL, metric TEXT NOT NULL, observed_at TEXT NOT NULL, value REAL, raw TEXT);
CREATE TABLE IF NOT EXISTS spend (
  id INTEGER PRIMARY KEY, post INTEGER REFERENCES post(id), campaign TEXT, platform TEXT NOT NULL,
  date TEXT NOT NULL, amount REAL NOT NULL, currency TEXT NOT NULL, objective TEXT, metric TEXT,
  receipt TEXT, note TEXT);
CREATE TABLE IF NOT EXISTS click (
  id INTEGER PRIMARY KEY, link_id TEXT NOT NULL, at TEXT NOT NULL, country TEXT, ua_class TEXT,
  hash TEXT, referer TEXT);
CREATE TABLE IF NOT EXISTS download (
  id INTEGER PRIMARY KEY, episode TEXT, name TEXT NOT NULL, at TEXT NOT NULL, ua_class TEXT,
  hash TEXT, bytes INTEGER, first INTEGER, last INTEGER, status INTEGER, country TEXT);
CREATE INDEX IF NOT EXISTS download_at ON download(at);
CREATE INDEX IF NOT EXISTS click_at ON click(at);
CREATE INDEX IF NOT EXISTS snapshot_post ON snapshot(post, metric, observed_at);
CREATE TABLE IF NOT EXISTS lead (id INTEGER PRIMARY KEY, at TEXT NOT NULL, source TEXT, note TEXT);
CREATE TABLE IF NOT EXISTS event (
  id INTEGER PRIMARY KEY, at TEXT NOT NULL, who TEXT NOT NULL, what TEXT NOT NULL,
  post INTEGER, episode TEXT, detail TEXT, guest TEXT);
CREATE INDEX IF NOT EXISTS event_post ON event(post, at);
CREATE TABLE IF NOT EXISTS guest (
  id TEXT PRIMARY KEY, invite TEXT NOT NULL UNIQUE, name TEXT NOT NULL, address TEXT, issue TEXT,
  state TEXT NOT NULL DEFAULT 'invited', slug TEXT, created_by TEXT NOT NULL, created_at TEXT NOT NULL,
  claimed_at TEXT, revoked_at TEXT, updated_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS code (
  id TEXT PRIMARY KEY, address TEXT NOT NULL, invite TEXT, code_hash TEXT NOT NULL, binding_hash TEXT NOT NULL,
  created_at TEXT NOT NULL, expires_at TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0, used_at TEXT,
  ip TEXT, ua TEXT);
CREATE INDEX IF NOT EXISTS code_address ON code(address, created_at);
CREATE INDEX IF NOT EXISTS code_ip ON code(ip, created_at);
CREATE TABLE IF NOT EXISTS session (
  id TEXT PRIMARY KEY, guest TEXT NOT NULL REFERENCES guest(id) ON DELETE CASCADE, address TEXT NOT NULL,
  ip TEXT, ua TEXT, created_at TEXT NOT NULL, last_seen TEXT NOT NULL, revoked_at TEXT);
CREATE INDEX IF NOT EXISTS session_guest ON session(guest, created_at);
CREATE TABLE IF NOT EXISTS linear_job (
  id INTEGER PRIMARY KEY, kind TEXT NOT NULL, args TEXT NOT NULL, guest TEXT, created_at TEXT NOT NULL,
  next_at TEXT, tries INTEGER NOT NULL DEFAULT 0, last_error TEXT, done_at TEXT);
CREATE TABLE IF NOT EXISTS release_version (
  n INTEGER PRIMARY KEY, sha256 TEXT NOT NULL, title TEXT NOT NULL, text TEXT NOT NULL,
  created_by TEXT NOT NULL, created_at TEXT NOT NULL, source TEXT);
CREATE TABLE IF NOT EXISTS host_signature (
  host TEXT PRIMARY KEY, address TEXT NOT NULL, png BLOB NOT NULL, updated_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS release_signature (
  id INTEGER PRIMARY KEY, version INTEGER NOT NULL REFERENCES release_version(n), role TEXT NOT NULL,
  host TEXT, guest TEXT REFERENCES guest(id) ON DELETE CASCADE, name TEXT NOT NULL, address TEXT NOT NULL,
  png BLOB NOT NULL, ip TEXT, ua TEXT, at TEXT NOT NULL, sha256 TEXT NOT NULL, UNIQUE(version, host));
CREATE TABLE IF NOT EXISTS idea_turn (
  id INTEGER PRIMARY KEY, guest TEXT NOT NULL REFERENCES guest(id) ON DELETE CASCADE, role TEXT NOT NULL,
  text TEXT NOT NULL, at TEXT NOT NULL, input_tokens INTEGER, output_tokens INTEGER, model TEXT, stop TEXT);
CREATE INDEX IF NOT EXISTS idea_turn_guest ON idea_turn(guest, id);
CREATE TABLE IF NOT EXISTS guest_file (
  id INTEGER PRIMARY KEY, guest TEXT NOT NULL REFERENCES guest(id) ON DELETE CASCADE, kind TEXT NOT NULL,
  name TEXT, type TEXT, data BLOB NOT NULL, at TEXT NOT NULL, UNIQUE(guest, kind));
CREATE TABLE IF NOT EXISTS booking (
  id TEXT PRIMARY KEY, guest TEXT NOT NULL REFERENCES guest(id) ON DELETE CASCADE, tz TEXT NOT NULL,
  choices TEXT NOT NULL, offered INTEGER NOT NULL DEFAULT 0, answers TEXT NOT NULL DEFAULT '{}',
  state TEXT NOT NULL DEFAULT 'asked', start_at TEXT, note TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS booking_guest ON booking(guest, created_at);
CREATE TABLE IF NOT EXISTS episode_review (
  guest TEXT NOT NULL REFERENCES guest(id) ON DELETE CASCADE, slug TEXT NOT NULL, round INTEGER NOT NULL,
  record TEXT NOT NULL, release TEXT, seen_at TEXT NOT NULL, fetched_at TEXT NOT NULL, PRIMARY KEY (guest, slug));
CREATE INDEX IF NOT EXISTS episode_review_slug ON episode_review(slug);
CREATE TABLE IF NOT EXISTS review_note (
  id INTEGER PRIMARY KEY, guest TEXT NOT NULL REFERENCES guest(id) ON DELETE CASCADE, slug TEXT NOT NULL,
  round INTEGER NOT NULL, t REAL, text TEXT NOT NULL, at TEXT NOT NULL, sent_at TEXT);
CREATE INDEX IF NOT EXISTS review_note_guest ON review_note(guest, id);
CREATE TABLE IF NOT EXISTS approval (
  id INTEGER PRIMARY KEY, guest TEXT NOT NULL REFERENCES guest(id) ON DELETE CASCADE, slug TEXT NOT NULL,
  round INTEGER NOT NULL, vetoed TEXT NOT NULL, name TEXT NOT NULL, address TEXT NOT NULL, png BLOB NOT NULL,
  ip TEXT, ua TEXT, at TEXT NOT NULL, sha256 TEXT NOT NULL, html TEXT, UNIQUE(guest, slug, round));
CREATE TABLE IF NOT EXISTS host_approval (
  id INTEGER PRIMARY KEY, guest TEXT NOT NULL REFERENCES guest(id) ON DELETE CASCADE, slug TEXT NOT NULL,
  round INTEGER NOT NULL, host TEXT NOT NULL, who TEXT NOT NULL, ip TEXT, ua TEXT, at TEXT NOT NULL,
  sha256 TEXT NOT NULL, forced_at TEXT, UNIQUE(slug, round, host));
CREATE TABLE IF NOT EXISTS credential (
  platform TEXT PRIMARY KEY, who TEXT, issued_at TEXT, expires_at TEXT, grant_expires_at TEXT, checked_at TEXT,
  refreshed_at TEXT, warned_at TEXT, state TEXT NOT NULL DEFAULT 'valid', note TEXT, updated_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS arrival (
  slug TEXT PRIMARY KEY, etag TEXT, staged_at TEXT, number TEXT, title TEXT, release TEXT, state TEXT NOT NULL,
  why TEXT, seen_at TEXT NOT NULL, checked_at TEXT, since TEXT, done_at TEXT, allowed_for TEXT, allowed_by TEXT,
  allowed_at TEXT, told TEXT);
CREATE TABLE IF NOT EXISTS claim (
  kind TEXT NOT NULL, name TEXT NOT NULL, owner TEXT NOT NULL UNIQUE, guest TEXT, host TEXT, shown TEXT NOT NULL,
  how TEXT NOT NULL, by TEXT NOT NULL, at TEXT NOT NULL, slug TEXT, round INTEGER, PRIMARY KEY (kind, name));
CREATE TABLE IF NOT EXISTS split_turn (
  id INTEGER PRIMARY KEY, guest TEXT NOT NULL REFERENCES guest(id) ON DELETE CASCADE, parent TEXT NOT NULL,
  kind TEXT NOT NULL, rounds TEXT NOT NULL, detail TEXT NOT NULL DEFAULT '{}', who TEXT NOT NULL, ip TEXT, ua TEXT,
  at TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS split_turn_guest ON split_turn(guest, parent, id);
CREATE TABLE IF NOT EXISTS split_consent (
  n INTEGER PRIMARY KEY, sha256 TEXT NOT NULL, text TEXT NOT NULL, set_by TEXT NOT NULL, set_at TEXT NOT NULL,
  source TEXT);
"""

MIGRATIONS = [
    ("booking", "moves", "TEXT"),
    ("host_approval", "forced_at", "TEXT"),
    ("download", "country", "TEXT"),
    ("event", "guest", "TEXT"),
    ("guest", "signed_at", "TEXT"),
    ("guest", "signed_version", "INTEGER"),
    ("guest", "idea_tokens", "INTEGER"),
    ("guest", "idea_comment", "TEXT"),
    ("guest", "brief", "TEXT"),
    ("guest", "brief_at", "TEXT"),
    ("guest", "shown_name", "TEXT"),
    ("guest", "bio", "TEXT"),
    ("guest", "link", "TEXT"),
    ("guest", "tz", "TEXT"),
    ("guest", "notes", "TEXT"),
    ("guest", "notes_at", "TEXT"),
    ("review_note", "remove", "TEXT"),
    ("review_note", "confirmed", "INTEGER"),
    ("review_note", "author", "TEXT"),
    ("episode", "confirmed_by", "TEXT"),
    ("episode", "confirmed_at", "TEXT"),
    ("approval", "split", "TEXT"),
    ("release_version", "in_parts", "INTEGER"),
    ("episode_review", "part_of", "TEXT"),
    ("approval", "record_json", "TEXT"),
]
BEFORE = "the engine (in the ledger before plans were confirmed)"  # who confirmed what the gate found here

STATUSES = {
    "planned": "waiting for its day",
    "due": "its day has come; the next publisher run takes it",
    "publishing": "the publisher has it now",
    "scheduled": "accepted by the platform, which will publish it at the time set",
    "published": "up",
    "hand": "a card is ready; someone posts it and pastes the permalink back",
    "failed": "the platform said no; see the error, then retry",
    "skipped": "a person said not this one",
}


def data_dir():
    return pathlib.Path(os.environ.get("ENGINE_DATA") or ROOT / "build" / "engine")


def connect(path=None):
    p = pathlib.Path(path) if path else data_dir() / "ledger.sqlite"
    p.parent.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(p, timeout=30, isolation_level=None)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA journal_mode=WAL")
    c.execute("PRAGMA foreign_keys=ON")
    c.executescript(SCHEMA)
    for table, column, kind in MIGRATIONS:  # a column added since a ledger was made
        if column not in columns(c, table):
            add_column(c, table, column, kind)
    if has_table(c, "review"):  # a ledger from before a review was a guest's and an episode's
        rekey_reviews(c)
    return c


def has_table(c, name):
    return bool(c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone())


def rekey_reviews(c):
    """The reviews of a ledger made before AGE-166 into episode_review, and the old table gone.

    `review` held one row to a guest, so a second episode for the same guest replaced the first. Its rows
    are carried as they are (a row is already one episode's: its slug, its round, its record, when it was
    seen), and a row episode_review already holds for that guest and episode stands, so nothing newer is
    written over. Then the old table is dropped, which is what makes this run once: for this deploy, and
    again for a ledger restored from an older snapshot, which brings the old table back with it.

    Dropped, not left: the engine from before this change makes the table again when it opens the ledger
    (its own schema says so) and fills it from the archive, so a deploy that is rolled back finds what it
    expects, and the next start of this code carries whatever it wrote and drops the table again. Under the
    write lock, so two connections opening at once carry the rows once."""
    c.execute("BEGIN IMMEDIATE")
    try:
        if has_table(c, "review"):
            n = c.execute(
                "INSERT OR IGNORE INTO episode_review (guest, slug, round, record, release, seen_at, fetched_at) "
                "SELECT guest, slug, round, record, release, seen_at, fetched_at FROM review "
                "WHERE guest IN (SELECT id FROM guest)"
            ).rowcount
            c.execute("DROP TABLE review")
            event(c, "ledger:reviews:rekeyed", detail={"carried": n})
    except BaseException:
        c.execute("ROLLBACK")
        raise
    c.execute("COMMIT")


def columns(c, table):
    return [r[1] for r in c.execute(f"PRAGMA table_info({table})")]


def add_column(c, table, column, kind):
    """One column onto a ledger made before it, under the write lock, so two
    connections opening at once add it once.

    episode.confirmed_at is the gate on the publisher (publish.split): nothing
    of an episode is sent until a host has confirmed its plan. The episodes a
    ledger holds when the gate reaches it were planned and sent under the rule
    before, so they are marked confirmed here, in the transaction that adds
    the column: once, for this deploy or for a ledger restored from an older
    snapshot, and never again, because the column is then there. An episode
    that comes in afterwards has no confirmation until a host gives one."""
    c.execute("BEGIN IMMEDIATE")
    try:
        if column not in columns(c, table):
            c.execute(f"ALTER TABLE {table} ADD COLUMN {column} {kind}")
            if (table, column) == ("episode", "confirmed_at"):
                t = now()
                c.execute(
                    "INSERT INTO event (at, who, what, episode, detail) SELECT ?, 'engine', 'confirm', slug, ? "
                    "FROM episode ORDER BY slug",
                    (t, BEFORE),
                )
                c.execute("UPDATE episode SET confirmed_at=?, confirmed_by=?", (t, BEFORE))
    except BaseException:
        c.execute("ROLLBACK")
        raise
    c.execute("COMMIT")


def now():
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat()


def local(iso):
    """An ISO instant as the configured zone's datetime, for people to read."""
    if not iso:
        return None
    return dt.datetime.fromisoformat(iso).astimezone(ZONE)


def at(date, hhmm):
    """A local date and time of day, as an ISO instant with its offset."""
    h, m = (int(x) for x in hhmm.split(":"))
    return dt.datetime.combine(dt.date.fromisoformat(date), dt.time(h, m), tzinfo=ZONE).isoformat()


def event(c, what, who="engine", post=None, episode=None, detail=None, guest=None):
    c.execute(
        "INSERT INTO event (at, who, what, post, episode, detail, guest) VALUES (?,?,?,?,?,?,?)",
        (
            now(),
            who,
            what,
            post,
            episode,
            detail if isinstance(detail, str) or detail is None else json.dumps(detail),
            guest,
        ),
    )


def update_post(c, post_id, who="engine", **fields):
    fields["updated_at"] = now()
    sets = ", ".join(f"{k} = ?" for k in fields)
    c.execute(f"UPDATE post SET {sets} WHERE id = ?", (*fields.values(), post_id))


def post(c, post_id):
    return c.execute("SELECT * FROM post WHERE id = ?", (post_id,)).fetchone()


def episode(c, slug):
    return c.execute("SELECT * FROM episode WHERE slug = ?", (slug,)).fetchone()


def release(row):
    return json.loads(row["release_json"])


def credential(c, platform):
    """A platform's token as the engine last knew it: who it is for, Meta's dates, its state (publish/meta.py)."""
    return c.execute("SELECT * FROM credential WHERE platform=?", (platform,)).fetchone()


def set_credential(c, platform, **fields):
    """The row made or updated with these columns."""
    fields["updated_at"] = now()
    cols, marks = ", ".join(fields), ", ".join("?" * len(fields))
    sets = ", ".join(f"{k}=excluded.{k}" for k in fields)
    c.execute(
        f"INSERT INTO credential (platform, {cols}) VALUES (?, {marks}) ON CONFLICT(platform) DO UPDATE SET {sets}",
        (platform, *fields.values()),
    )
