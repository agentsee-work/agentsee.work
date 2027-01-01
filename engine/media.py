"""
An approved episode's public files, from the archive to the media host, on a
host's word.

The workstation stages to the archive alone (tools/stage.py): the credential
it holds unattended cannot reach the media bucket, which is what the feed, the
episode pages and every platform fetch from. Its staged.json says so
(`"media_by": "engine"`) and lists the files that are to be public, each with
the sha256 the approval recorded. Here a host presses "Publish its files" on
the Episodes screen (arrive.py holds the button and the wait), and the engine
does the one thing the workstation used to:

  - only an approved staging, whose release.json is the one staged.json names,
    and whose guests' approvals are the ones this engine took (arrive.check_guest);
  - only the files the staged record lists, each of them one the release
    record hashed, to podcast/<slug>/<name> and nowhere else;
  - each read from the archive and checked against that sha256 before it is
    put, with the content type the archive holds it under;
  - nothing is ever deleted, and a file the media host already holds with
    other bytes is left alone unless the host ticked "replace".

A file already there with the same sha256 is skipped, so pressing again after
a failure goes on where it stopped. The word is recorded against the files
(`media:published`, with a digest of their names and hashes): the same files
staged again need no second word, changed ones do.
"""

import hashlib
import json
import os
import pathlib
import re
import tempfile
import threading

import archive
import ledger

BY = "engine"  # staged.json's "media_by": the staging left the media host to the engine
CACHE = "public, max-age=86400"  # as tools/stage.py puts them
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*(/[A-Za-z0-9][A-Za-z0-9._-]*)?")
WAIT = "its public files are in the archive and not on the media host yet, so a host publishes them"
LOCK = threading.Lock()  # one publish at a time


class MediaError(Exception):
    """Why these files are not published now."""


def wanted(s):
    """The staged record leaves its public files to the engine."""
    return (s or {}).get("media_by") == BY


def digest(s):
    """The files a staging wants public, as one hash of their names and sha256s."""
    files = {k: (v or {}).get("sha256") for k, v in ((s or {}).get("media") or {}).items()}
    return hashlib.sha256(json.dumps(files, sort_keys=True).encode()).hexdigest()


def done(c, slug, s):
    """A host has published exactly these files."""
    row = c.execute(
        "SELECT detail FROM event WHERE episode=? AND what='media:published' ORDER BY id DESC LIMIT 1", (slug,)
    ).fetchone()
    try:
        return bool(row) and json.loads(row["detail"]).get("files") == digest(s)
    except TypeError, ValueError, AttributeError:
        return False


def client(env=None):
    """The media bucket, with the credential the archive is read with."""
    env = os.environ if env is None else env
    if not env.get("R2_MEDIA_BUCKET"):
        raise MediaError("R2_MEDIA_BUCKET is not set (engine/engine.env names it)")
    try:
        return archive.Client(env, bucket=env["R2_MEDIA_BUCKET"])
    except archive.ArchiveError as e:
        raise MediaError(str(e)) from e


def survey(arch, shelf, slug):
    """The two records read and held against each other, and each file the
    staging wants public with what the media host has under its key: 'new',
    'same' or 'differs'. Returns (staged, release, files)."""
    base = f"episodes/{slug}/out/"
    sraw, rraw = arch.get_bytes(base + "staged.json"), arch.get_bytes(base + "release.json")
    if sraw is None or rraw is None:
        raise MediaError(f"{slug} is not staged: the archive has no {base}staged.json or release.json")
    s, r = json.loads(sraw), json.loads(rraw)
    if not wanted(s):
        raise MediaError(f"{slug} was staged with its public files put from the workstation: nothing is left to do")
    listed = (s.get("archive") or {}).get(base + "release.json") or {}
    if listed.get("sha256") != hashlib.sha256(rraw).hexdigest():
        raise MediaError("release.json in the archive is not the one staged.json names: a stage is under way")
    if not (r.get("episode") or {}).get("approved"):
        raise MediaError("the staged record is not approved")
    files = []
    for name, v in sorted((s.get("media") or {}).items()):
        sha = (v or {}).get("sha256")
        if not NAME.fullmatch(name) or ".." in name:
            raise MediaError(f"the staged record names a file this engine will not put: {name!r}")
        if not sha or ((r.get("files") or {}).get(name) or {}).get("sha256") != sha:
            raise MediaError(f"{name} is not the file the release record hashed: stage again")
        if base + name not in (s.get("archive") or {}):
            raise MediaError(f"{name} is not among the files staged to the archive")
        h = shelf.head(f"podcast/{slug}/{name}")
        state = "new" if h is None else "same" if h.get("x-amz-meta-sha256") == sha else "differs"
        files.append({"name": name, "sha256": sha, "state": state})
    if not files:
        raise MediaError("the staged record lists no public files")
    return s, r, files


def publish(c, slug, who, replace=False, arch=None, shelf=None, env=None, check=None, record=None):
    """The staging's public files onto the media host. `check(c, arch, slug,
    guest)` holds each guest's approval against this engine's own, and raises
    when it is not the one; `record(c, slug, release)` is asked first, of the
    approved record as a whole (a part of a recording that leaves out one of
    its guests). Returns the sentence for whoever asked."""
    if not LOCK.acquire(blocking=False):
        raise MediaError("files are being published already; reload in a moment")
    try:
        arch = arch or archive.Client(env)
        shelf = shelf or client(env)
        s, r, files = survey(arch, shelf, slug)
        if record:
            record(c, slug, r)
        for g in (r["episode"]["approved"].get("guests") or []) if check else []:
            check(c, arch, slug, g)
        differ = [f["name"] for f in files if f["state"] == "differs"]
        if differ and not replace:
            raise MediaError(
                f"the media host already holds {len(differ)} of these with other bytes ({', '.join(differ)}). "
                "Nothing was put. Tick replace to overwrite them"
            )
        base = f"episodes/{slug}/out/"
        with tempfile.TemporaryDirectory() as tmp:
            for n, f in enumerate(files):
                if f["state"] == "same":
                    continue
                h = arch.head(base + f["name"])
                if h is None:
                    raise MediaError(f"{base}{f['name']} is not in the archive")
                p = arch.get(base + f["name"], pathlib.Path(tmp) / str(n), sha256=f["sha256"])
                shelf.put(
                    f"podcast/{slug}/{f['name']}",
                    p,
                    h.get("Content-Type") or "application/octet-stream",
                    {"sha256": f["sha256"]},
                    {"cache-control": CACHE},
                )
                p.unlink()
        counts = {k: sum(1 for f in files if f["state"] == k) for k in ("new", "same", "differs")}
        ledger.event(
            c,
            "media:published",
            who,
            episode=slug,
            detail={
                "files": digest(s),
                "staged_at": s.get("at"),
                "put": counts["new"],
                "unchanged": counts["same"],
                "replaced": counts["differs"],
            },
        )
        return f"{slug}'s public files are on the media host: {counts['new']} put, {counts['same']} already there" + (
            f", {counts['differs']} replaced" if counts["differs"] else ""
        )
    finally:
        LOCK.release()
