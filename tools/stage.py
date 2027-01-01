#!/usr/bin/env python3
"""
Put an episode in the right spot: a review render to the archive for its
guest to see, or the approved episode to the archive, from where the engine
publishes its public files on a host's word.

    ./tools/episode.py review ep4                # the render as it stands, to the archive only
    ./tools/episode.py stage ep4                 # the approved episode, to the archive; wraps this in `op run`
    ./tools/episode.py stage ep4 --media         # and its public files to the media host from here, a person asked
    ./tools/stage.py ep4 --dry-run               # what would go, no credentials needed
    ./tools/stage.py ep4 --review --dry-run

Two R2 buckets (infra/podcast/r2.tf). The archive is private and keeps the masters
off the workstation: the Riverside package, the edit as data, and every
deliverable. The media bucket is public at media.agentsee.work and holds
what the feed, the episode page and the platforms fetch. The publisher reads
release.json from the archive, so the workstation can be off.

The workstation does not write the media bucket unless told (--media): the
credential it holds unattended (tools/archive.env) reaches the archive alone.
staged.json then says `"media_by": "engine"` and lists the public files, and a
host presses "Publish its files" on the engine's Episodes screen, which copies
them from the archive (engine/media.py). --media is the old way, for a day
the engine is down: it needs the podcast token and a person at the screen.

  archive  sources/<slug>/riverside-timeline.zip   the package, when it was a timeline
           sources/<slug>/tracks/<file>            each track as it came, when it was a folder of them
                                            (a part's recording is its parent's: under the parent's slug,
                                            sent once, by the first part staged)
           episodes/<slug>/edit/{episode,manifest,chapters,clips,removals,edl,words}.json
           episodes/<slug>/edit/seams.json, seams/<name>.{wav,mp4}   a part's seams, as they were laid
           episodes/<slug>/review/**        the render a guest reviews, unnumbered; review.json
                                            says which round it is and what changed
           episodes/<slug>/out/**           the approved episode: everything but the wav and the variants
           guests/<id>/episodes/<slug>/review.json   the same round, where the office finds it for the
                                            guest; their notes.json and approval.json come back beside it
  media    podcast/<slug>/episode.mp3, episode-art.*, thumbnail.png,
           transcript.vtt, transcript.json, captions.srt, chapters.json,
           clips/*.{mp4,png,vtt}

A review (--review) needs no approval and puts nothing on the media host,
whose paths are guessable by slug: a guest's episode is public to nobody
before the guest has approved it (AGE-112). The final run refuses an
episode that is not approved, one whose files have changed since the
approval (episode.py approve records every hash), and one whose guests
(episode.json "guests": their ids on the engine's Guests screen) have no
approval in the archive, approved another round, or whose approval changed
since approve read it. Every object carries its SHA-256 as metadata, so a
re-run uploads only what changed, and out/staged.json records what went
where, and goes to the archive last (episodes/<slug>/out/staged.json), so
the engine can ingest from there. Credentials come from tools/stage.env
through `op run`; nothing is read from disk. office.py shares the
connection and the guests' records.

One recording in parts (AGE-164, AGE-168). An episode that has parts is the
record of what was reviewed and is never staged or sent for review again;
each part is staged as the episode it is. A part is held to more than any
other episode: the slice proof is worked out again from the files on disk
and held to the one its review round carried (split.gate); the guest's
signature is over the review record on this machine, and an approval that
stands on their approval of the whole recording cites it by archive key and
hash, which is read and checked (`cited`); and no part is staged with a date
or a number out of order with the parts either side (split.sequence). The
recording is the parent's and goes to the archive once, under the parent's
slug: the first part staged sends it and leaves `archived.json` in the
parent's folder ({"slug", "source": {"at", "by", "files": {key: {"sha256",
"bytes"}}}}); a part staged after that finds the record, asks the archive
whether each object is there as recorded, and sends nothing. Every part's
staged.json says where the recording is, under "source" ({"of", "by", "at",
"files": {key: sha256}}). A part's guests are the ones its own episode.json
names and the ones its recording's names (`guest_ids`): a part that names
nobody is not the hosts' own while the recording has a guest (`unnamed`).
`--no-source` leaves nothing out, for a part or any other episode: it only
lets a staging go ahead when the recording is not on this machine to send.
"""

import argparse
import datetime as dt
import hashlib
import json
import os
import pathlib
import re
import sys
import threading
import time

from eplib import ROOT, die, ep_dir, load_json, save_json
from release import MIME

VENV = ROOT / "build" / "venv-stage" / "bin" / "python"
EDIT = [
    "episode.json",
    "manifest.json",
    "chapters.json",
    "clips.json",
    "removals.json",
    "edl.json",
    "seams.json",
    "transcript/words.json",
]
SKIP_OUT = {"episode.wav", "variants", "staged.json", "review.json"}
PUBLIC = {
    "episode.mp3",
    "episode-art.png",
    "episode-art.jpg",
    "thumbnail.png",
    "transcript.vtt",
    "transcript.json",
    "captions.srt",
    "chapters.json",
}
PUBLIC_CLIP_SUFFIXES = {".mp4", ".png", ".jpg", ".vtt"}  # the JPEG poster is a Reel's cover (AGE-132)
CACHE = "public, max-age=86400"
ENV = ("R2_ACCOUNT_ID", "R2_ARCHIVE_BUCKET", "AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY")


def boto(script=__file__):
    """boto3, from build/venv-stage: the calling script is started over there when it is not
    already, before it has printed anything."""
    try:
        import boto3  # noqa: F401
    except ImportError:
        # Compare prefixes, not executables: the venv's `python` is a symlink
        # to the system interpreter, so resolving it says "same" and nothing
        # would ever re-exec.
        venv = VENV.parent.parent
        if VENV.exists() and pathlib.Path(sys.prefix).resolve() != venv.resolve():
            sys.stdout.flush()
            os.execv(str(VENV), [str(VENV), str(script), *sys.argv[1:]])
        die(
            "boto3 is missing: python3 -m venv build/venv-stage && "
            "build/venv-stage/bin/pip install -r tools/requirements/stage.txt"
        )
    import boto3

    return boto3


def sha256_of(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def refused(e, buckets, what):
    """One line that says which of the three usual causes it is."""
    err = e.response.get("Error", {})
    status = e.response.get("ResponseMetadata", {}).get("HTTPStatusCode")
    code = err.get("Code") or status
    if status == 401:
        why = (
            "R2 does not know these credentials: check the vault item's username is the "
            "Access Key ID and its credential the Secret Access Key, and that the token "
            "has not expired"
        )
    elif status == 403:
        why = "the token is not allowed this: it must be Object Read & Write, scoped to " + " and ".join(
            buckets.values()
        )
    else:
        why = err.get("Message", "")
    return f"{what}: {code}. {why}"


def source_in_archive(s3, buckets, slug, relp, p):
    """The key of the same file under another episode's out/ in the archive, when it is there at the same
    size (--from-archive): the bytes are copied inside the bucket rather than sent again."""
    src = f"episodes/{slug}/out/{relp}"
    try:
        head = s3.head_object(Bucket=buckets["archive"], Key=src)
    except s3.exceptions.ClientError as e:
        if e.response.get("ResponseMetadata", {}).get("HTTPStatusCode") != 404:
            die(refused(e, buckets, f"cannot check {buckets['archive']}/{src}"))
        return None
    return src if head.get("ContentLength") == p.stat().st_size else None


def connect(boto3, slug="<slug>", media=True):
    """The S3 client for R2 and the bucket names, from the environment `op run` filled. Refuses
    early, and says why, when a credential is missing, misfiled or not allowed to read. `media` is
    True only for `stage --media`, which puts the public files from here and needs the podcast token;
    everything else touches the archive alone, which the archive account's token (tools/archive.env)
    can do."""
    for var in (*ENV, "R2_MEDIA_BUCKET") if media else ENV:
        if not os.environ.get(var):
            die(
                f"{var} is not set: run under `op run --env-file=tools/stage.env`, "
                f"or `episode.py stage {slug}` which does that"
            )
    # An R2 token for the S3 API is two hex strings: the Access Key ID (32)
    # and the Secret Access Key (64, the SHA-256 of the token value). The
    # dashboard shows all three on the day the token is minted and never
    # again, and filing the token value as the secret is the easy mistake.
    akid, secret = os.environ["AWS_ACCESS_KEY_ID"], os.environ["AWS_SECRET_ACCESS_KEY"]
    if not re.fullmatch(r"[0-9a-f]{32}", akid):
        print(f"  warning: AWS_ACCESS_KEY_ID is {len(akid)} chars, not the 32 hex of an R2 Access Key ID")
    if re.fullmatch(r"[0-9A-Za-z_-]{40}", secret):
        die(
            "AWS_SECRET_ACCESS_KEY is 40 chars: that is the token VALUE. The S3 secret is its "
            "SHA-256, shown as 'Secret Access Key' when the token was minted; mint again if lost"
        )
    if not re.fullmatch(r"[0-9a-f]{64}", secret):
        print(f"  warning: AWS_SECRET_ACCESS_KEY is {len(secret)} chars, not the 64 hex of an R2 Secret Access Key")
    # A copy inside the bucket (--from-archive) answers only when R2 has made it, and a 2.4 GB video took
    # longer than botocore's minute, so the client waits a quarter of an hour for an answer.
    s3 = boto3.client(
        "s3",
        region_name="auto",
        endpoint_url=f"https://{os.environ['R2_ACCOUNT_ID']}.r2.cloudflarestorage.com",
        config=boto3.session.Config(connect_timeout=30, read_timeout=900),
    )
    buckets = {"archive": os.environ["R2_ARCHIVE_BUCKET"]}
    if media:
        buckets["media"] = os.environ["R2_MEDIA_BUCKET"]
    # Cheap, before anything is uploaded: can the token read the buckets this needs?
    for b, name in buckets.items():
        try:
            s3.list_objects_v2(Bucket=name, MaxKeys=1)
        except s3.exceptions.ClientError as e:
            die(refused(e, buckets, f"cannot read the {b} bucket {name}"))
    return s3, buckets


def get_json(s3, bucket, key):
    """A JSON object from a bucket, with the SHA-256 of its bytes; (None, None) when it is not there."""
    try:
        r = s3.get_object(Bucket=bucket, Key=key)
    except s3.exceptions.ClientError as e:
        if e.response.get("ResponseMetadata", {}).get("HTTPStatusCode") == 404:
            return None, None
        die(refused(e, {"archive": bucket, "media": bucket}, f"cannot read {bucket}/{key}"))
    body = r["Body"].read()
    try:
        return json.loads(body), hashlib.sha256(body).hexdigest()
    except ValueError:
        die(f"{bucket}/{key} is not JSON")


def put_json(s3, bucket, key, doc):
    body = json.dumps(doc, indent=1).encode("utf-8")
    s3.put_object(
        Bucket=bucket,
        Key=key,
        Body=body,
        ContentType="application/json",
        Metadata={"sha256": hashlib.sha256(body).hexdigest()},
    )


def guest_key(gid, slug, name):
    """A guest's record of one episode in the archive (AGE-166): review.json, notes.json, approval.json."""
    return f"guests/{gid}/episodes/{slug}/{name}"


def guest_record(s3, bucket, gid, slug, name):
    """A guest's record of this episode, as (document, SHA-256 of its bytes, the key it was read from): from
    the episode's own folder, or from `guests/<id>/<name>`, where there was one to a guest before AGE-166
    and where one from then still is until it is carried over. The old one counts only for the episode it
    is about: an approval of another episode is none of this one, and of the notes only this episode's
    rounds are kept. (None, None, the episode's key) when there is neither."""
    key = guest_key(gid, slug, name)
    doc, sha = get_json(s3, bucket, key)
    if doc is not None:
        return doc, sha, key
    old = f"guests/{gid}/{name}"
    doc, sha = get_json(s3, bucket, old)
    if doc is None:
        return None, None, key
    if name == "approval.json":
        return (doc, sha, old) if (doc.get("review") or {}).get("slug") == slug else (None, None, key)
    rounds = [r for r in doc.get("rounds") or [] if r.get("slug", slug) == slug]
    return {**doc, "slug": slug, "rounds": rounds}, sha, old


def guest_ids(d, cfg):
    """The guests an episode is held to, by their ids: the ones its episode.json names, and for one part
    of a split recording the ones the recording's own episode.json names as well. A part is its
    recording's guest's episode whatever its own file says, so a part that names nobody is not passed as
    the hosts' own while the recording has a guest."""
    ids = list(cfg.get("guests") or [])
    part = cfg.get("split")
    home = d.parent / part["of"] / "episode.json" if part else None
    if home is not None and home.exists():
        ids += [g for g in load_json(home).get("guests") or [] if g not in ids]
    return ids


def unnamed(guests, d, cfg):
    """For a part: why a guest of the recording stands in the way by not being named in the part's own
    episode.json, as lines. They were never asked about this part (a round goes to the guests the part
    names), so whatever else is on record, the part is not theirs to have approved yet."""
    part, mine = cfg.get("split"), cfg.get("guests") or []
    return [
        f"{g['name']} ({g['id']}) is a guest of {part['of']} ({part['of']}/episode.json) and {d.name}'s "
        f'episode.json does not name them: add the id to its "guests", then `episode.py review {d.name}`, so '
        "they are asked about this part"
        for g in guests
        if part and g["id"] not in mine
    ]


def guests_of(cfg, s3, bucket, ids=None):
    """The office's record of each guest episode.json names (their ids on the engine's Guests
    screen; `ids` when the caller has them from `guest_ids`, which adds a part's recording's): the
    guest as they want to be shown, their review notes on this episode and their
    approval of it, if those exist, with the key the approval was read from and the hash of its
    bytes so a later change is seen; and the pose or chain of Seymour's they hold (claim.json,
    AGE-159), when they hold one."""
    out = []
    for gid in cfg.get("guests") or [] if ids is None else ids:
        g, _ = get_json(s3, bucket, f"guests/{gid}/guest.json")
        if not g:
            die(
                f"guest {gid} is not in the archive (guests/{gid}/guest.json): the ids are on the engine's Guests screen"
            )
        approval, sha, key = guest_record(s3, bucket, gid, cfg["slug"], "approval.json")
        notes, _, _ = guest_record(s3, bucket, gid, cfg["slug"], "notes.json")
        claim, _ = get_json(s3, bucket, f"guests/{gid}/claim.json")
        out.append(
            {
                "id": gid,
                "name": g.get("shown_name") or g.get("name"),
                "guest": g,
                "approval": approval,
                "approval_key": key,
                "approval_sha256": sha,
                "notes": notes,
                "claim": claim,
            }
        )
    return out


def review_record(d):
    p = d / "out" / "review.json"
    return load_json(p) if p.exists() else None


def round_edit(d, n):
    """The edit review round `n` was rendered from, as {"dialogue_in", "items"}: the copy `review`
    kept (rounds/<n>.json), or the edit on disk when it is still that round's; None when the
    episode has been cut again since and no copy was kept. A guest's notes give times in the
    render they watched, and only that round's edit says where in the recording those are."""
    kept = d / "rounds" / f"{n}.json"
    if kept.exists():
        return load_json(kept)
    rev, edl, qc = review_record(d), d / "edl.json", d / "out" / "qc.json"
    if not rev or rev.get("round") != n or not edl.exists():
        return None
    if (rev.get("edit") or {}).get("edl.json") != sha256_of(edl):
        return None
    din = ((load_json(qc).get("timings") or {}).get("dialogue_in") or 0.0) if qc.exists() else 0.0
    return {"round": n, "dialogue_in": din, "items": load_json(edl)["items"]}


def hosts_of(cfg, s3, bucket):
    """The hosts' approvals of the round, as the engine mirrors them (episodes/<slug>/review/hosts.json)."""
    doc, _ = get_json(s3, bucket, f"episodes/{cfg['slug']}/review/hosts.json")
    return doc


def host_names():
    """The hosts, by first name, from the engine's config.json; none without it."""
    p = ROOT / "engine" / "config.json"
    return list((load_json(p).get("hosts") or []) if p.exists() else [])


def unapproved(guests, d, cfg, hosts=None, fresh=False):
    """Why the office's records stand in the way, as lines; none when each guest has approved the
    round that went for review, each host has approved it on the engine (or one has, and went ahead
    without the others there), the edit is still that
    round's, and the approval is the one approve recorded. `fresh` is `approve` itself asking: it reads
    the archive as it is now and records what it finds, so an approval that changed since the last
    `approve` is not in its way; that line is for `stage`, which must stage what was approved."""
    why = []
    if not guests:
        return why
    rev = review_record(d)
    if rev is not None:
        sha = hashlib.sha256(json.dumps(rev, sort_keys=True).encode("utf-8")).hexdigest()
        ok = {
            a.get("host")
            for a in ((hosts or {}).get("approvals") or [])
            if (hosts or {}).get("round") == rev.get("round") and a.get("sha256") == sha
        }
        ahead = any(  # a host who approved went ahead without the others, on the engine (review.force_as_host)
            a.get("forced") and a.get("host") in ok for a in ((hosts or {}).get("approvals") or [])
        )
        for h in host_names():
            if h not in ok and not ahead:
                why.append(
                    f"{h} has not approved round {rev.get('round')} on the engine "
                    f"(episodes/{cfg['slug']}/review/hosts.json)"
                )
    recorded = {g["id"]: g for g in ((cfg.get("approved") or {}).get("guests") or [])}
    for g in guests:
        a = g["approval"]
        if not a:
            key = g.get("approval_key") or guest_key(g["id"], cfg["slug"], "approval.json")
            why.append(f"{g['name']} ({g['id']}) has not approved: no {key} in the archive")
            continue
        got = (a.get("review") or {}).get("round")
        if rev is None:
            why.append(
                f"{g['name']} approved round {got}, but this episode has never gone for review "
                "from here (no out/review.json)"
            )
        elif got != rev.get("round"):
            why.append(
                f"{g['name']} approved round {got}; the render here is round {rev.get('round')}: "
                "`episode.py review` and ask again"
            )
        r = recorded.get(g["id"])
        if fresh:
            continue
        if r and r.get("sha256") != g["approval_sha256"]:
            why.append(f"{g['name']}'s approval changed since approve read it: approve again")
        elif r is None and cfg.get("split") and cfg.get("approved"):
            why.append(f"{g['name']}'s approval is not among the ones approve recorded: approve again")
    if rev:
        for name in ("edl.json", "chapters.json"):
            p = d / name
            was = (rev.get("edit") or {}).get(name)
            now = sha256_of(p) if p.exists() else None
            if was != now:
                why.append(
                    f"{name} is not the one reviewed in round {rev.get('round')}: the guest saw "
                    "another cut. `episode.py review` and ask again"
                )
    return why


def record_sha(doc):
    """A review record's hash, as the engine takes it when a guest or a host signs one (engine/review.py)."""
    return hashlib.sha256(json.dumps(doc, sort_keys=True).encode("utf-8")).hexdigest()


def cited(guests, d, cfg, s3, bucket):
    """For one part of a split recording: why a guest's approval does not cover the part as this machine has
    it, as lines; none when each does, and none for an episode that is not a part.

    The signature is over the part's review record, the one on this machine, with the slice proof in it.
    The approval was made on the split's page, for this part of this recording. And where the guest was
    shown the part as unchanged, so that it stands on their approval of the whole recording, that approval
    is cited by archive key and by the hash of its bytes (engine/parts.py): the object is read, it is those
    bytes, it is of the round the part was split from, and the record it signed is the parent's review
    record on this machine, whose edit is the one the part was sliced from. A part reviewed in full stands
    on its own signature and cites nothing."""
    part = cfg.get("split")
    if not part:
        return []
    rev, of, why = review_record(d), part["of"], []
    was = d.parent / of / "out" / "review.json"
    whole = load_json(was) if was.exists() else None
    for g in guests:
        a, who = g["approval"], g["name"]
        if not a or rev is None or (a.get("review") or {}).get("round") != rev.get("round"):
            continue  # unapproved() has said so
        if (a.get("review") or {}).get("sha256") != record_sha(rev):
            why.append(
                f"{who} signed a record of round {rev.get('round')} of {d.name} that is not the one on this "
                "machine (out/review.json): `episode.py review` and ask again"
            )
            continue
        doc = a.get("split")
        if not isinstance(doc, dict):
            why.append(
                f"{who}'s approval of {d.name} says nothing of the split: a part is approved on the split's "
                "page, with the other parts"
            )
            continue
        if (doc.get("of"), doc.get("part"), doc.get("parts")) != (of, part["part"], part["parts"]):
            why.append(
                f"{who}'s approval is of part {doc.get('part')} of {doc.get('parts')} of {doc.get('of')}, and "
                f"{d.name} is part {part['part']} of {part['parts']} of {of}"
            )
            continue
        if doc.get("shown") != "unchanged":
            continue
        n, cites = part.get("round"), doc.get("parent") or {}
        on = f"{who}'s approval of {d.name} stands on their approval of round {n} of {of}"
        key = cites.get("approval")
        if ((rev.get("split") or {}).get("verdict")) != "slice":
            why.append(f"{on}, and the review record of {d.name} does not say it is an unchanged slice of that round")
        elif key not in (guest_key(g["id"], of, "approval.json"), f"guests/{g['id']}/approval.json"):
            why.append(f"{on}, and cites no approval of theirs in the archive ({key!r})")
        else:
            theirs, sha = get_json(s3, bucket, key)
            signed = ((theirs or {}).get("review") or {}).get("sha256")
            if theirs is None:
                why.append(f"{on}, and {key} is not in the archive")
            elif sha != cites.get("sha256"):
                why.append(f"{on}, and {key} in the archive is not the file their approval of the part cites")
            elif ((theirs.get("review") or {}).get("slug"), (theirs.get("review") or {}).get("round")) != (of, n):
                why.append(f"{on}, and {key} is an approval of something else")
            elif signed != cites.get("review"):
                why.append(f"{on}, and {key} is not of the review record their approval of the part names")
            elif whole is None:
                why.append(f"{on}, and {of} has no out/review.json on this machine to hold that approval to")
            elif signed != record_sha(whole):
                why.append(
                    f"{on}, and what they signed then is not the review record of {of} on this machine "
                    f"({of}/out/review.json)"
                )
            elif (whole.get("edit") or {}).get("edl.json") != part.get("edit"):
                why.append(f"{on}, and that round was rendered from another edit than the one {d.name} was split from")
    return why


SOURCE_RECORD = "archived.json"  # in a parent's folder: its recording is in the archive, and which part sent it


def source_items(d, cfg, warn):
    """The recording as it goes to the archive, [(bucket, key, path, content type)], and the slug it is
    kept under: the episode's own, or for a part of a split recording its parent's, whose recording it is
    (the part's tracks are links into the parent's folder, and the package is named in the parent's
    episode.json). So N parts name the same N objects, and the archive holds the recording once."""
    part = cfg.get("split")
    owner, package = cfg["slug"], cfg.get("package")
    if part:
        owner = part["of"]
        home = d.parent / owner / "episode.json"
        package = load_json(home).get("package") if home.exists() else None
    pkg = pathlib.Path(package or "/nonexistent")
    manifest = load_json(d / "manifest.json") if (d / "manifest.json").exists() else {}
    tracks = [d / t for t in manifest.get("tracks") or []]
    items = []
    if pkg.is_file():
        items.append(("archive", f"sources/{owner}/riverside-timeline.zip", pkg, "application/zip"))
    elif tracks and all(t.is_file() for t in tracks):
        # a folder of tracks has no zip to keep; source/ holds each one as it came (ingest lists them)
        for t in tracks:
            ctype = MIME.get(
                t.suffix.lower(), "audio/wav" if t.suffix.lower() == ".wav" else "application/octet-stream"
            )
            items.append(("archive", f"sources/{owner}/tracks/{t.name}", t, ctype))
    else:
        warn(f"the Riverside package is not at {pkg}: the archive will have no source")
    return items, owner


def source_kept(d, cfg, items):
    """The record that a part's recording is in the archive already, when the parent's folder has one
    (archived.json, left by the first part staged) and it names every one of these objects at the size the
    file has now: {"at", "by", "files": {key: {"sha256", "bytes"}}}. None otherwise, and for an episode
    that is not a part, whose source goes up with it as it always has."""
    part = cfg.get("split")
    p = d.parent / part["of"] / SOURCE_RECORD if part else None
    if not items or p is None or not p.exists():
        return None
    kept = load_json(p).get("source") or {}
    files = kept.get("files") or {}
    if all((files.get(key) or {}).get("bytes") == path.stat().st_size for _, key, path, _ in items):
        return kept
    return None


def plan(d, cfg, warn, review=False, source=True):
    """Every object to put: (bucket, key, path, content type). Without `source`, the recording is left out
    (a part whose parent's recording the archive already holds)."""
    out = d / "out"
    items = []
    if not review and source:  # a review leaves the source for the final
        items += source_items(d, cfg, warn)[0]
    for name in EDIT:
        p = d / name
        if p.exists():
            items.append(("archive", f"episodes/{cfg['slug']}/edit/{p.name}", p, "application/json"))
    # A part's seams were made outside the recording, so the edit cannot be rendered again without them:
    # the sound and the picture as they were laid go beside it (seam.py; the cards drawn for one do not).
    seams = load_json(d / "seams.json") if (d / "seams.json").exists() else []
    for rel in [r[kind] for r in seams for kind in ("audio", "video") if r.get(kind)]:
        if (d / rel).exists():
            ctype = (
                "audio/wav" if rel.endswith(".wav") else MIME.get(pathlib.Path(rel).suffix, "application/octet-stream")
            )
            items.append(("archive", f"episodes/{cfg['slug']}/edit/{rel}", d / rel, ctype))
    where = "review" if review else "out"
    for p in sorted(out.rglob("*")):
        if not p.is_file():
            continue
        relp = p.relative_to(out)
        if relp.parts[0] in SKIP_OUT:
            continue
        ctype = MIME.get(p.suffix, "application/octet-stream")
        if relp.as_posix() == "chapters.json":
            ctype = "application/json+chapters"
        items.append(("archive", f"episodes/{cfg['slug']}/{where}/{relp.as_posix()}", p, ctype))
        public = relp.as_posix() in PUBLIC or (relp.parts[0] == "clips" and p.suffix in PUBLIC_CLIP_SUFFIXES)
        if public and not review:
            items.append(("media", f"podcast/{cfg['slug']}/{relp.as_posix()}", p, ctype))
    return items


def source_missing(s3, buckets, kept):
    """The first object of a recording that the archive does not hold as the parent's record says (its
    size, and the SHA-256 it carries as metadata), or None when every one is there: a HEAD each, and no
    byte of the recording read again."""
    for key, was in sorted((kept.get("files") or {}).items()):
        try:
            head = s3.head_object(Bucket=buckets["archive"], Key=key)
        except s3.exceptions.ClientError as e:
            if e.response.get("ResponseMetadata", {}).get("HTTPStatusCode") != 404:
                die(refused(e, buckets, f"cannot check {buckets['archive']}/{key}"))
            return key
        if head.get("ContentLength") != was.get("bytes") or head.get("Metadata", {}).get("sha256") != was.get("sha256"):
            return key
    return None


def source_record(d, cfg, kept, archived, at):
    """Where a part's recording is in the archive, for its staged.json: {"of", "by", "at", "files": {key:
    sha256}}. When this staging sent it (or found every object there already by its hash), that is also
    written into the parent's folder as archived.json, which is what spares the next part the upload."""
    part = cfg["split"]
    if kept:
        return {
            "of": part["of"],
            "by": kept.get("by"),
            "at": kept.get("at"),
            "files": {key: v.get("sha256") for key, v in sorted((kept.get("files") or {}).items())},
        }
    items, owner = source_items(d, cfg, lambda msg: None)
    files = {
        key: {"sha256": archived[key]["sha256"], "bytes": path.stat().st_size}
        for _, key, path, _ in items
        if key in archived
    }
    if files and len(files) == len(items):
        save_json(
            d.parent / owner / SOURCE_RECORD, {"slug": owner, "source": {"at": at, "by": cfg["slug"], "files": files}}
        )
    return {"of": owner, "by": cfg["slug"], "at": at, "files": {key: v["sha256"] for key, v in sorted(files.items())}}


class Progress:
    """boto3 calls this from its worker threads with each chunk's byte count.

    On a terminal the line is redrawn in place a few times a second. Through a
    pipe (op run) that would be invisible until the line ends, so it prints a
    full line every tenth of the file or every 15 s, whichever comes first."""

    def __init__(self, total):
        self.total, self.done = total, 0
        self.t0 = self.last_t = time.monotonic()
        self.last_pct = 0.0
        self.tty = sys.stdout.isatty()
        self.lock = threading.Lock()

    def __call__(self, n):
        with self.lock:
            self.done += n
            now = time.monotonic()
            pct = 100.0 * self.done / self.total if self.total else 100.0
            final = self.done >= self.total
            if self.tty:
                if now - self.last_t < 0.25 and not final:
                    return
            elif pct - self.last_pct < 10 and now - self.last_t < 15 and not final:
                return
            self.last_t, self.last_pct = now, pct
            rate = self.done / max(now - self.t0, 1e-6) / 1e6
            line = f"    {self.done / 1e6:.1f}/{self.total / 1e6:.1f} MB  {pct:3.0f}%  {rate:.1f} MB/s"
            if self.tty:
                print("\r" + line.ljust(60), end="\n" if final else "", flush=True)
            else:
                print(line, flush=True)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("slug")
    ap.add_argument(
        "--review",
        action="store_true",
        help="the render as it stands, to the archive for the guest's review: no approval, nothing public",
    )
    ap.add_argument("--dry-run", action="store_true", help="list what would go; no credentials needed")
    ap.add_argument("--no-source", action="store_true", help="stage without the Riverside package")
    ap.add_argument(
        "--media",
        action="store_true",
        help="put the public files on the media host from here too, with the podcast token (tools/stage.env); "
        "without it they wait in the archive for a host to publish them on the engine",
    )
    ap.add_argument(
        "--from-archive",
        metavar="SLUG",
        help="with --review: a file the archive already holds at episodes/SLUG/out/ with the same size "
        "is copied there, not uploaded (a rehearsal from a staged episode, over a slow line)",
    )
    a = ap.parse_args()
    if a.from_archive and not a.review:
        die("--from-archive goes with --review: the final run puts the episode's own files")
    if a.media and a.review:
        die("--media goes with the final run: a review puts nothing on the media host")
    # Under `op run` stdout is a pipe, so progress would otherwise arrive at exit.
    sys.stdout.reconfigure(line_buffering=True)
    # Before anything is printed: a re-exec into the venv starts main over.
    boto3 = None if a.dry_run else boto()

    d = ep_dir(a.slug)
    cfg = load_json(d / "episode.json")
    part = cfg.get("split")
    if cfg.get("parts"):  # the record of what was reviewed, whose parts go out in its place (AGE-168)
        from split import refuse_whole

        refuse_whole(d, cfg, "review" if a.review else "stage")
    if not (d / "out" / "release.json").exists():
        die("no out/release.json: run the pipeline first")
    rel = load_json(d / "out" / "release.json")
    warnings = []

    def warn(msg):
        warnings.append(msg)
        print(f"  warning: {msg}")

    ok = None if a.review else cfg.get("approved")
    if not a.review:
        if not ok and not a.dry_run:
            die(
                "not approved: `episode.py approve <slug> --release YYYY-MM-DD` once the guest and the user have "
                "approved the assets"
            )
        if ok:
            changed = [k for k, v in rel["files"].items() if ok["files"].get(k) != v["sha256"]]
            missing = [k for k in ok["files"] if k not in rel["files"]]
            if changed or missing:
                for k in changed:
                    print(f"  changed since approval: {k}")
                for k in missing:
                    print(f"  gone since approval: {k}")
                die("the deliverables are not the ones approved: re-run release and approve again")
            if guest_ids(d, cfg) and "guests" not in ok:
                die("the approval predates the guest gate: approve again, so the guests' records are read")
            if part and "split" not in ok:
                die("the approval predates the gates of a split: approve again, so the proof and the order are read")
        if part:
            # What needs no archive, so a dry run says it too: the proof against the files on disk, and this
            # part's date and number against the parts either side.
            from split import gate, sequence

            held = gate(d, cfg) + (sequence(d, cfg, ok.get("release"), ok.get("number")) if ok else [])
            for w in held:
                print(f"  gate: {w}")
            if held and not a.dry_run:
                die(f"the split does not clear {a.slug}: it stays out of the archive")

    # A part's recording is its parent's, and the archive has it once: the first part staged sends it.
    # --no-source leaves nothing out, for a part or any other episode: it only lets a staging go ahead
    # when the recording is not on this machine to send.
    kept = None
    if part and not a.review:
        sent, owner = source_items(d, cfg, lambda msg: None)
        kept = source_kept(d, cfg, sent)
        size = sum(p.stat().st_size for _, _, p, _ in sent) / 1e9
        if kept:
            print(
                f"  the recording ({len(sent)} object(s), {size:.2f} GB) is in the archive already, under "
                f"sources/{owner}/: sent with {kept.get('by')} on {str(kept.get('at'))[:10]}, and not sent again"
            )
        elif sent:
            print(
                f"  the recording ({len(sent)} object(s), {size:.2f} GB) goes to sources/{owner}/, once for "
                f"every part of {owner}: the parts staged after this one find it there"
            )
    items = plan(d, cfg, warn, review=a.review, source=not kept)
    if warnings and not a.no_source and not a.dry_run:
        die("fix the above, or --no-source to archive without the package")
    total = sum(p.stat().st_size for _, _, p, _ in items)
    by_bucket = {b: sum(1 for x in items if x[0] == b) for b in ("archive", "media")}
    print(
        f"{a.slug}{' for review' if a.review else ''}: {len(items)} objects, {total / 1e9:.2f} GB  "
        f"(archive {by_bucket['archive']}, media {by_bucket['media']}"
        + ("" if a.media or a.review else ", left for the engine to publish")
        + ")"
    )
    if a.dry_run:
        for b, key, p, ctype in items:
            print(f"  {b:<7} {key:<60} {p.stat().st_size / 1e6:9.1f} MB  {ctype}")
        if a.from_archive:
            print(f"  a file the archive holds at episodes/{a.from_archive}/out/ at the same size is copied, not put")
        return 0

    s3, buckets = connect(boto3, a.slug, media=a.media)  # the media host only when told: see the top
    guests = guests_of(cfg, s3, buckets["archive"], guest_ids(d, cfg))
    if not a.review:
        why = unapproved(guests, d, cfg, hosts_of(cfg, s3, buckets["archive"]))
        why += unnamed(guests, d, cfg) + cited(guests, d, cfg, s3, buckets["archive"])
        if why:
            for w in why:
                print(f"  gate: {w}")
            die("the office's records do not clear this render: it stays off the media host")
    if kept:
        # The record is this machine's word; the archive is asked too, object by object, before it is
        # believed. Anything not there as recorded, and the recording goes up after all.
        gone = source_missing(s3, buckets, kept)
        if gone:
            print(f"  the archive does not hold {gone} as {SOURCE_RECORD} records it: the recording goes up again")
            kept = None
            items = plan(d, cfg, warn, source=True)

    hashes = {k: v["sha256"] for k, v in rel["files"].items()}
    put = skipped = 0
    archived, media = {}, {}
    media_url = rel["episode"]["media_url"].rstrip("/")
    for n, (b, key, p, ctype) in enumerate(items, 1):
        relp = p.relative_to(d / "out").as_posix() if (d / "out") in p.parents else None
        digest = hashes.get(relp) or sha256_of(p)
        if b == "media" and not a.media:  # the archive has it; the engine puts it here on a host's word
            media[relp] = {"url": f"{media_url}/{relp}", "sha256": digest, "state": "archived"}
            continue
        try:
            there = s3.head_object(Bucket=buckets[b], Key=key).get("Metadata", {}).get("sha256")
        except s3.exceptions.ClientError as e:
            if e.response.get("ResponseMetadata", {}).get("HTTPStatusCode") != 404:
                die(refused(e, buckets, f"cannot check {buckets[b]}/{key}"))
            there = None  # absent is the one answer that means "upload"
        src = (
            source_in_archive(s3, buckets, a.from_archive, relp, p)
            if a.from_archive and b == "archive" and relp
            else None
        )
        if there == digest:
            skipped += 1
            record = "unchanged"
        elif src:
            try:
                s3.copy_object(
                    Bucket=buckets[b],
                    Key=key,
                    CopySource={"Bucket": buckets[b], "Key": src},
                    MetadataDirective="REPLACE",
                    ContentType=ctype,
                    Metadata={"sha256": digest},
                )
            except s3.exceptions.ClientError as e:
                die(refused(e, buckets, f"the copy of {src} to {key} failed"))
            put += 1
            record = "copied"
            print(f"  {b:<7} {key}  copied from {src}  ({n}/{len(items)})", flush=True)
        else:
            extra = {"ContentType": ctype, "Metadata": {"sha256": digest}}
            if b == "media":
                extra["CacheControl"] = CACHE
            size = p.stat().st_size
            big = size >= 8_000_000  # boto3's multipart threshold; below it there is nothing to watch
            if big:
                print(f"  {b:<7} {key}  {size / 1e6:.1f} MB  ({n}/{len(items)})", flush=True)
            t0 = time.monotonic()
            try:
                s3.upload_file(str(p), buckets[b], key, ExtraArgs=extra, Callback=Progress(size) if big else None)
            except (s3.exceptions.ClientError, boto3.exceptions.S3UploadFailedError) as e:
                die(f"upload of {buckets[b]}/{key} failed: {e}")
            except KeyboardInterrupt:
                die(
                    f"interrupted during {buckets[b]}/{key}. Finished objects are kept; re-run to "
                    "continue. R2 drops the unfinished parts itself after seven days"
                )
            put += 1
            record = "put"
            took = max(time.monotonic() - t0, 1e-6)
            if big:
                print(f"    done in {took:.0f} s, {size / 1e6 / took:.1f} MB/s", flush=True)
            else:
                print(f"  {b:<7} {key}  {size / 1e6:.1f} MB  ({n}/{len(items)})", flush=True)
        if b == "media":
            media[relp] = {"url": f"{media_url}/{relp}", "sha256": digest, "state": record}
        else:
            archived[key] = {"sha256": digest, "state": record}

    if a.review:
        # The round: one more than the last the archive has for this slug.
        # What changed is said file by file, so the office can tell the
        # guest what to look at again.
        prev, _ = get_json(s3, buckets["archive"], f"episodes/{a.slug}/review/review.json")
        before = (prev or {}).get("files") or {}
        files = {k.split("/review/", 1)[1]: v["sha256"] for k, v in archived.items() if "/review/" in k}
        review = {
            "slug": a.slug,
            "round": int((prev or {}).get("round") or 0) + 1,
            "at": dt.datetime.now().isoformat(timespec="seconds"),
            "number": cfg.get("number"),
            "title": cfg.get("title"),
            "guests": [g["id"] for g in guests],
            "edit": {
                name: sha256_of(d / name)
                for name in ("edl.json", "chapters.json", "removals.json")
                if (d / name).exists()
            },
            "files": files,
            "changed": sorted(k for k, v in files.items() if before.get(k) != v) if prev else [],
        }
        # One part of a split recording says, in the record its guest and the hosts sign against, whether
        # its edit is still an unbroken slice of the round the guest reviewed whole (split.proof, AGE-165).
        from split import review_block

        proven = review_block(d, cfg)
        if proven:
            review["split"] = proven
        save_json(d / "out" / "review.json", review)
        # the round's own edit, kept beside the episode: the next cut overwrites edl.json, and the
        # guest's notes on this round give times in this render (office.note_moments)
        edit = round_edit(d, review["round"])
        if edit:
            save_json(d / "rounds" / f"{review['round']}.json", edit)
        try:
            put_json(s3, buckets["archive"], f"episodes/{a.slug}/review/review.json", review)
            for g in guests:  # one to a guest and an episode, so a second episode replaces nothing (AGE-166)
                put_json(s3, buckets["archive"], guest_key(g["id"], a.slug, "review.json"), review)
        except s3.exceptions.ClientError as e:
            die(refused(e, buckets, "the review record did not go up"))
        who = ", ".join(g["name"] for g in guests) or "no guest named in episode.json"
        print(
            f"review round {review['round']}: {put} put, {skipped} unchanged; "
            f"{len(review['changed']) if prev else len(files)} file(s) new for {who}. Nothing is public."
        )
        return 0

    staged = {
        "slug": a.slug,
        "at": dt.datetime.now().isoformat(timespec="seconds"),
        "approved": {k: v for k, v in ok.items() if k != "files"},
        "archive": archived,
        "media": media,
    }
    if part:
        staged["source"] = source_record(d, cfg, kept, archived, staged["at"])
    if not a.media:
        staged["media_by"] = "engine"  # engine/media.py: these are in the archive and not yet public
    save_json(d / "out" / "staged.json", staged)
    # The record itself goes up last, so the engine can ingest an episode on
    # a machine without build/ (engine/archive.py reads release.json and
    # staged.json from here). Not hashed into the record it is: it describes
    # the rest.
    try:
        s3.upload_file(
            str(d / "out" / "staged.json"),
            buckets["archive"],
            f"episodes/{a.slug}/out/staged.json",
            ExtraArgs={"ContentType": "application/json"},
        )
    except (s3.exceptions.ClientError, boto3.exceptions.S3UploadFailedError) as e:
        die(f"upload of the staged record failed: {e}")
    if not a.media:
        print(
            f"staged to the archive: {put} put, {skipped} unchanged; out/staged.json written and archived. "
            f"Nothing is public yet: {len(media)} files wait for a host to press 'Publish its files' on the "
            "engine's Episodes screen (the engine mails the hosts when it sees them)"
        )
        return 0
    print(
        f"staged: {put} put, {skipped} unchanged; out/staged.json written and archived; "
        f"mp3 at {staged['media'].get('episode.mp3', {}).get('url', '?')}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
