"""
The archive bucket, from the engine's side. Stage puts an episode's release
record and every deliverable in `episodes/<slug>/out/` (tools/stage.py);
this is how the engine reads them when they are not on the machine it runs
on, and where it keeps the nightly copy of its own ledger.

  Files(c, episode)      a directory of the episode's deliverables that
                         fetches from the archive what is not here, checked
                         against the sha256 the ledger holds; adapters see a
                         path, as before
  tidy(c)                those fetched copies removed once every post that
                         carries them has gone, so the box's disk does not fill
  fetch_release(slug)    release.json and staged.json into the data dir, for
                         an ingest on a machine without build/
  snapshot(c)            a consistent copy of the ledger to
                         engine/ledger-<day>.sqlite and engine/ledger-latest.sqlite
  restore(path)          the latest copy back, for a rebuild

R2 speaks S3, so this is SigV4 over urllib and nothing else: no boto3 on the
box, no venv. The credential is the R2 token scoped to the two podcast
buckets, the same vault item tools/stage.env resolves (engine.env names it).
The signer is checked against botocore's in the tests, with a vector fixed
on 15 October 2026.
"""

import datetime as dt
import hashlib
import hmac
import json
import os
import pathlib
import sqlite3
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from xml.etree import ElementTree

import ledger

NEED = ("R2_ACCOUNT_ID", "R2_ARCHIVE_BUCKET", "AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY")
LATEST = "engine/ledger-latest.sqlite"
EMPTY = hashlib.sha256(b"").hexdigest()


class ArchiveError(Exception):
    pass


class Missing(ArchiveError):
    """The archive has no such object."""


def _sha(b):
    return hashlib.sha256(b).hexdigest()


def _hmac(key, msg):
    return hmac.new(key, msg.encode(), hashlib.sha256).digest()


def quote(s, safe):
    return urllib.parse.quote(s, safe=safe)


def sign(method, host, path, query, headers, payload_hash, key, secret, region="auto", when=None):
    """AWS Signature Version 4 for S3: the headers to send, Authorization
    among them. `path` is the raw path (`/bucket/key`), encoded here once."""
    when = when or dt.datetime.now(dt.timezone.utc)
    amz, day = when.strftime("%Y%m%dT%H%M%SZ"), when.strftime("%Y%m%d")
    h = {k.lower(): " ".join(str(v).split()) for k, v in headers.items()}
    h.update({"host": host, "x-amz-date": amz, "x-amz-content-sha256": payload_hash})
    signed = ";".join(sorted(h))
    canonical = "\n".join(
        [
            method,
            quote(path, "/-_.~"),
            "&".join(f"{quote(k, '-_.~')}={quote(v, '-_.~')}" for k, v in sorted(query.items())),
            "".join(f"{k}:{h[k]}\n" for k in sorted(h)),
            signed,
            payload_hash,
        ]
    )
    scope = f"{day}/{region}/s3/aws4_request"
    sig = _signature(secret, day, region, amz, scope, canonical)
    h["authorization"] = f"AWS4-HMAC-SHA256 Credential={key}/{scope}, SignedHeaders={signed}, Signature={sig}"
    return h


def _signature(secret, day, region, amz, scope, canonical):
    to_sign = "\n".join(["AWS4-HMAC-SHA256", amz, scope, _sha(canonical.encode())])
    k = _hmac(_hmac(_hmac(_hmac(("AWS4" + secret).encode(), day), region), "s3"), "aws4_request")
    return hmac.new(k, to_sign.encode(), hashlib.sha256).hexdigest()


def presign(endpoint, host, path, key, secret, expires=3600, region="auto", when=None):
    """A GET URL for one object that works for `expires` seconds without the
    credential: the same SigV4, carried in the query instead of the headers,
    the payload unsigned. The guest's player streams a review render from
    the archive through these (engine/review.py); nothing else leaves the
    bucket readable."""
    when = when or dt.datetime.now(dt.timezone.utc)
    amz, day = when.strftime("%Y%m%dT%H%M%SZ"), when.strftime("%Y%m%d")
    scope = f"{day}/{region}/s3/aws4_request"
    query = {
        "X-Amz-Algorithm": "AWS4-HMAC-SHA256",
        "X-Amz-Credential": f"{key}/{scope}",
        "X-Amz-Date": amz,
        "X-Amz-Expires": str(int(expires)),
        "X-Amz-SignedHeaders": "host",
    }
    qs = "&".join(f"{quote(k, '-_.~')}={quote(v, '-_.~')}" for k, v in sorted(query.items()))
    canonical = "\n".join(["GET", quote(path, "/-_.~"), qs, f"host:{host}\n", "host", "UNSIGNED-PAYLOAD"])
    sig = _signature(secret, day, region, amz, scope, canonical)
    return f"{endpoint}{quote(path, '/-_.~')}?{qs}&X-Amz-Signature={sig}"


def file_sha256(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


class Client:
    def __init__(self, env=None, bucket=None):
        """The archive bucket, or the one named: the media host's, for engine/media.py."""
        env = os.environ if env is None else env
        missing = [k for k in NEED if not env.get(k)]
        if missing:
            raise ArchiveError(" / ".join(missing) + " not set: run under `op run --env-file=engine/engine.env`")
        self.bucket = bucket or env["R2_ARCHIVE_BUCKET"]
        self.key, self.secret = env["AWS_ACCESS_KEY_ID"], env["AWS_SECRET_ACCESS_KEY"]
        self.endpoint = (env.get("R2_ENDPOINT") or f"https://{env['R2_ACCOUNT_ID']}.r2.cloudflarestorage.com").rstrip(
            "/"
        )
        self.host = urllib.parse.urlparse(self.endpoint).netloc

    def request(self, method, key, body=b"", headers=None, query=None, timeout=120):
        """One signed request. The body is bytes, or a (file, size, sha256)
        triple streamed as it is. Returns (status, headers, response), the
        response still open for the caller to read. A key of None is the
        bucket itself, which is what a listing asks."""
        path = f"/{self.bucket}" if key is None else f"/{self.bucket}/{key}"
        h = dict(headers or {})
        if isinstance(body, tuple):
            data, size, digest = body
            h["content-length"] = str(size)
        else:
            data, digest = body, _sha(body)
        h = sign(method, self.host, path, query or {}, h, digest, self.key, self.secret)
        url = self.endpoint + quote(path, "/-_.~") + ("?" + urllib.parse.urlencode(query) if query else "")
        req = urllib.request.Request(url, data=data if method in ("PUT", "POST") else None, method=method, headers=h)
        try:
            r = urllib.request.urlopen(req, timeout=timeout)
            return r.status, r.headers, r
        except urllib.error.HTTPError as e:
            return e.code, e.headers, e

    def said(self, status, resp):
        with resp:
            text = resp.read(600).decode(errors="replace")
        why = {
            401: "R2 does not know these credentials",
            403: "the token is not allowed this (Object Read & Write on the podcast buckets)",
        }.get(status, "")
        return f"{status}{': ' + why if why else ''} {text.strip()}".strip()

    def head(self, key, timeout=120):
        st, h, r = self.request("HEAD", key, timeout=timeout)
        with r:
            pass
        if st == 404:
            return None
        if st != 200:
            raise ArchiveError(f"HEAD {key}: {st}")
        return h

    def list(self, prefix, delimiter="/", timeout=30):
        """What sits under `prefix`: (folders, keys), the folders being the
        common prefixes up to the next `delimiter` and the keys the objects
        at this level, each with its prefix still on. ListObjectsV2, a page
        at a time until R2 says there is no more."""
        folders, keys, token = [], [], None
        while True:
            query = {"list-type": "2", "prefix": prefix}
            if delimiter:
                query["delimiter"] = delimiter
            if token:
                query["continuation-token"] = token
            st, h, r = self.request("GET", None, query=query, timeout=timeout)
            if st != 200:
                raise ArchiveError(f"LIST {prefix}: " + self.said(st, r))
            with r:
                try:
                    root = ElementTree.fromstring(r.read())
                except ElementTree.ParseError as e:
                    raise ArchiveError(f"LIST {prefix}: the answer is not a listing ({e})") from e
            found = {"Prefix": folders, "Key": keys}
            token = None
            for el in root.iter():
                tag = el.tag.rsplit("}", 1)[-1]  # R2 answers in S3's namespace
                if tag == "NextContinuationToken":
                    token = el.text
            for parent, child in (("CommonPrefixes", "Prefix"), ("Contents", "Key")):
                for el in root.iter():
                    if el.tag.rsplit("}", 1)[-1] != parent:
                        continue
                    for sub in el:
                        if sub.tag.rsplit("}", 1)[-1] == child and sub.text:
                            found[child].append(sub.text)
            if not token:
                return folders, keys

    def get_bytes(self, key, timeout=60, limit=8 << 20):
        """A small object as it is stored, or None when the archive has no
        such key: for a record whose sha256 is about to be checked, which
        get_json would lose by parsing it."""
        st, h, r = self.request("GET", key, timeout=timeout)
        if st == 404:
            with r:
                pass
            return None
        if st != 200:
            raise ArchiveError(f"GET {key}: " + self.said(st, r))
        with r:
            data = r.read(limit + 1)
        if len(data) > limit:
            raise ArchiveError(f"{key} is larger than {limit:,} bytes: not a record")
        return data

    def get(self, key, dest, sha256=None, log=None):
        """The object to `dest`, through a sibling temp file, checked
        against `sha256` when given. Returns dest."""
        dest = pathlib.Path(dest)
        dest.parent.mkdir(parents=True, exist_ok=True)
        st, h, r = self.request("GET", key, timeout=3600)
        if st == 404:
            with r:
                pass
            raise Missing(f"{key} is not in the archive")
        if st != 200:
            raise ArchiveError(f"GET {key}: " + self.said(st, r))
        digest = hashlib.sha256()
        tmp = dest.with_name(dest.name + ".part")
        size = int(h.get("Content-Length") or 0)
        got, shown = 0, -1
        with r, tmp.open("wb") as f:
            for chunk in iter(lambda: r.read(1 << 20), b""):
                f.write(chunk)
                digest.update(chunk)
                got += len(chunk)
                if log and size:
                    pct = got * 100 // size
                    if pct // 10 != shown:
                        shown = pct // 10
                        log(f"    {pct}%")
        if sha256 and digest.hexdigest() != sha256:
            tmp.unlink()
            raise ArchiveError(f"{key} does not match the sha256 the ledger holds; not kept")
        tmp.replace(dest)
        return dest

    def get_json(self, key):
        st, h, r = self.request("GET", key)
        if st == 404:
            with r:
                pass
            return None
        if st != 200:
            raise ArchiveError(f"GET {key}: " + self.said(st, r))
        with r:
            return json.load(r)

    def put(self, key, path, content_type="application/octet-stream", metadata=None, headers=None):
        path = pathlib.Path(path)
        size, digest = path.stat().st_size, file_sha256(path)
        h = {"content-type": content_type, **(headers or {})}
        for k, v in (metadata or {}).items():
            h[f"x-amz-meta-{k}"] = v
        with path.open("rb") as f:
            st, rh, r = self.request("PUT", key, (f, size, digest), h, timeout=3600)
        with r:
            if st not in (200, 201):
                raise ArchiveError(f"PUT {key}: " + self.said(st, r))
        return digest

    def put_bytes(self, key, data, content_type="application/octet-stream"):
        """A small object from memory: a record the office writes for the pipeline (guests/<id>/*.json)."""
        st, rh, r = self.request("PUT", key, data, {"content-type": content_type})
        with r:
            if st not in (200, 201):
                raise ArchiveError(f"PUT {key}: " + self.said(st, r))
        return _sha(data)

    def url(self, key, expires=3600):
        """A link to the object that works for `expires` seconds without the credential."""
        return presign(self.endpoint, self.host, f"/{self.bucket}/{key}", self.key, self.secret, expires)


# ─── the engine's uses of it ─────────────────────────────────────────────────
def out_dir(slug):
    return ledger.data_dir() / "episodes" / slug / "out"


class Files:
    """An episode's deliverables as a directory: `files / name` is a path,
    fetched from the archive first when it is not on this machine and the
    ledger says the archive has it. Without the archive's credentials the
    path is simply absent, and the adapter says so."""

    def __init__(self, c, episode, client=None):
        self.c, self.slug, self.client = c, episode["slug"], client
        src = pathlib.Path(episode["source_dir"] or "")
        self.local = src if (src / "release.json").exists() else out_dir(self.slug)

    def __truediv__(self, name):
        p = self.local / name
        if p.exists():
            return p
        row = self.c.execute(
            "SELECT sha256, archived FROM deliverable WHERE episode=? AND name=?", (self.slug, name)
        ).fetchone()
        if not row or not row["archived"]:
            return p
        try:
            client = self.client or Client()
        except ArchiveError:
            return p
        try:
            client.get(f"episodes/{self.slug}/out/{name}", p, sha256=row["sha256"])
        except Missing:
            pass  # the ledger was told otherwise, but an absent file is the adapter's to judge
        return p

    def __str__(self):
        return str(self.local)


WAITING = ("planned", "due", "publishing", "failed")  # a post that may yet hand its file to a platform


def tidy(c, who="engine", parts=False, log=None):
    """The copies `Files` fetched, gone once nothing waits for them: a file
    the archive holds, that posts carry, and that none of those posts still
    has to send (each is with its platform, done by hand, or skipped). A
    post that comes back (a skipped one put back on the plan) has `Files`
    fetch it again. The box keeps its data on a 20 GB root disk and a
    video is about 3 GB: on 2 December 2026 six of them filled it and the
    engine could not start. Only the data dir is touched, never an
    episode's own folder on a workstation.

    `parts` also removes the `.part` a stopped download left; true only when
    nothing can be downloading, which is when the process starts. Returns
    the bytes freed."""
    root = ledger.data_dir() / "episodes"
    if not root.is_dir():
        return 0
    freed = 0
    if parts:
        for p in root.glob("*/out/**/*.part"):
            try:
                n = p.stat().st_size
                p.unlink()
            except OSError:
                continue
            freed += n
            if log:
                log(f"  tidy: {p.relative_to(root)} removed, {n:,} bytes of a download that stopped")
    marks = ",".join("?" * len(WAITING))
    done = c.execute(
        "SELECT p.episode, p.media FROM post p JOIN deliverable d ON d.episode = p.episode AND d.name = p.media "
        f"WHERE d.archived = 1 GROUP BY p.episode, p.media HAVING SUM(p.status IN ({marks})) = 0",
        WAITING,
    ).fetchall()
    gone = {}
    for r in done:
        d = out_dir(r["episode"])
        p = d / r["media"]
        if not p.is_file() or p.is_symlink() or d.resolve() not in p.resolve().parents:
            continue
        try:
            n = p.stat().st_size
            p.unlink()
        except OSError:
            continue
        freed += n
        gone.setdefault(r["episode"], {})[r["media"]] = n
        if log:
            log(f"  tidy: {r['episode']}/{r['media']} removed, {n:,} bytes; every post that carries it has gone")
    for slug, files in gone.items():
        ledger.event(c, "tidy", who, episode=slug, detail={"removed": files})
    return freed


def fetch_release(slug, client=None):
    """release.json and staged.json from the archive into the data dir, so
    an ingest can run where build/ does not exist. Returns the directory."""
    client = client or Client()
    d = out_dir(slug)
    for name in ("release.json", "staged.json"):
        j = client.get_json(f"episodes/{slug}/out/{name}")
        if j is None:
            raise ArchiveError(
                f"episodes/{slug}/out/{name} is not in the archive"
                + (
                    ": stage puts staged.json there last; re-run `episode.py stage` for this episode"
                    if name == "staged.json"
                    else ""
                )
            )
        d.mkdir(parents=True, exist_ok=True)
        (d / name).write_text(json.dumps(j, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return d


def snapshot(c, client=None, who="engine", log=print):
    """A consistent copy of the ledger (SQLite's own backup API, so the
    worker need not stop) to the archive under today's date and as latest.

    Refuses an empty ledger. The data lives on the root disk, so a rebuilt
    box starts with none and the engine silently makes a fresh one; without
    this guard the nightly snapshot would then overwrite the archive's good
    copy — and `latest` with it — with that empty ledger, which is how two
    days of posts were nearly lost on 24 October 2026. An empty ledger is a
    box that has not had `engine.py restore` run yet, never a thing to back
    up; so a count of zero episodes AND zero posts is a loud failure here,
    caught by `cmd_snapshot` and recorded `snapshot:failed` by the worker."""
    episodes = c.execute("SELECT COUNT(*) FROM episode").fetchone()[0]
    posts = c.execute("SELECT COUNT(*) FROM post").fetchone()[0]
    if not episodes and not posts:
        raise ArchiveError(
            "the ledger has no episodes and no posts: refusing to snapshot, "
            "because it would overwrite the archive's good copy (and latest) "
            "with an empty one. On a rebuilt box run `engine.py restore` first."
        )
    client = client or Client()
    day = dt.datetime.now(ledger.ZONE).strftime("%Y-%m-%d")
    fd, tmp = tempfile.mkstemp(suffix=".sqlite")
    os.close(fd)
    try:
        dst = sqlite3.connect(tmp)
        with dst:
            c.backup(dst)
        dst.close()
        size = os.path.getsize(tmp)
        keys = [f"engine/ledger-{day}.sqlite", LATEST]
        for key in keys:
            digest = client.put(key, tmp, "application/vnd.sqlite3", {"sha256": file_sha256(pathlib.Path(tmp))})
    finally:
        os.unlink(tmp)
    ledger.event(c, "snapshot", who, detail={"bytes": size, "keys": keys, "sha256": digest})
    log(f"  snapshot: {size:,} bytes to {keys[0]} and {LATEST}")
    return keys[0]


def restore(path, client=None, key=LATEST, force=False):
    """The ledger back from the archive, for a rebuilt box. Refuses to
    overwrite one that exists unless told."""
    path = pathlib.Path(path)
    if path.exists() and not force:
        raise ArchiveError(f"{path} exists; use --force to replace it with the archive's copy")
    client = client or Client()
    h = client.head(key)
    if h is None:
        raise Missing(f"{key} is not in the archive: nothing to restore")
    client.get(key, path, sha256=h.get("x-amz-meta-sha256"))
    for sidecar in ("-wal", "-shm"):
        side = path.with_name(path.name + sidecar)
        if side.exists():
            side.unlink()
    return path
