"""What the hosted-service scripts in this folder share (AGE-173). None of them has been run: there
was no key here, and no text was sent to any service. Each was written from the service's public
documentation as read on 1 January 2027, so expect to correct a field name on the first run.

A script here sends Seymour's draft lines, which name the guest and describe him, to the service
it is for. That is James's decision to take per service, knowing its terms (comparison.md).

The key comes from the environment and nowhere else: never a command-line argument, never
printed. `--dry-run` shows what would be sent, with the key left out, and touches no network."""

import argparse
import json
import os
import pathlib
import sys
import urllib.error
import urllib.request

HERE = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))
from seamlib import VOICES, WORK, level, line_items  # noqa: E402

RAW = WORK / "raw" / "hosted"


class Request:
    """One HTTP call: what a --dry-run prints and what a real run sends."""

    def __init__(self, url, headers, body=None, method="POST", secret=()):
        self.url, self.headers, self.body, self.method, self.secret = url, headers, body, method, set(secret)

    def shown(self):
        heads = {k: ("<from the environment>" if k in self.secret else v) for k, v in self.headers.items()}
        body = self.body if isinstance(self.body, (dict, list)) else (self.body.decode() if self.body else None)
        return json.dumps({"method": self.method, "url": self.url, "headers": heads, "body": body}, indent=1)

    def send(self):
        data = json.dumps(self.body).encode() if isinstance(self.body, (dict, list)) else self.body
        req = urllib.request.Request(self.url, data=data, headers=self.headers, method=self.method)
        try:
            with urllib.request.urlopen(req, timeout=120) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            text = e.read().decode("utf-8", "replace")[:600]
            sys.exit(f"{self.url} answered {e.code}: {text}")


def need(*names):
    """The named environment variables, or a plain refusal that says which is missing."""
    missing = [n for n in names if not os.environ.get(n)]
    if missing:
        sys.exit(
            f"{' and '.join(missing)} is not in the environment. Put the key there (for example with `op run`), "
            "never on the command line. Nothing was sent."
        )
    return [os.environ[n] for n in names]


def run(service, first_id, voices, env, build, unpack, ext, licence, cost_per_char, extra=None):
    """The command every script here is.

    voices         {slug: the service's own voice id or name} offered by default
    env            the environment variables the key comes from
    build          (text, voice, keys, args) -> Request
    unpack         (answer bytes) -> audio bytes
    ext            the audio's file extension as the service returns it
    cost_per_char  US dollars, for the line printed at the end (the plan's monthly charge is separate)
    """
    ap = argparse.ArgumentParser(
        description=sys.modules["__main__"].__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("--voice", action="append", help=f"a voice as slug=id, repeatable (default: {', '.join(voices)})")
    ap.add_argument("--seams", nargs="+", default=["A"], help="which seams from lines.json (default A: two lines)")
    ap.add_argument("--dry-run", action="store_true", help="print the requests without the key and send nothing")
    if extra:
        extra(ap)
    a = ap.parse_args()
    chosen = dict(v.split("=", 1) for v in a.voice) if a.voice else voices
    keys = ["<key>"] * len(env) if a.dry_run else need(*env)
    RAW.mkdir(parents=True, exist_ok=True)
    cat_path = VOICES / "catalog.json"
    chars = 0
    for n, (slug, voice) in enumerate(chosen.items()):
        vid = f"{first_id + n}"
        entry = dict(id=vid, slug=f"{service}-{slug}", engine=service, range="hosted", licence=licence, made_here=False,
                     settings={"voice": voice}, files={})  # fmt: skip
        for tag, text in line_items(a.seams):
            req = build(text, voice, keys, a)
            if a.dry_run:
                print(req.shown())
                continue
            raw = RAW / f"{vid}-{service}-{slug}__{tag}.{ext}"
            raw.write_bytes(unpack(req.send()))
            name = f"{vid}-{service}-{slug}__{tag}.wav"
            m = level(raw, VOICES / name)
            chars += len(text)
            entry["files"][tag] = {"file": name, **m}
            print(f"  {name:<52} {m['seconds']:5.2f}s  {m['lufs']:6.1f} LUFS  {m['tp']:5.1f} dBTP")
        if not a.dry_run:
            catalog = json.loads(cat_path.read_text()) if cat_path.exists() else {}
            catalog[vid] = entry
            cat_path.write_text(json.dumps(dict(sorted(catalog.items())), indent=1) + "\n")
    if a.dry_run:
        print("dry run: nothing was sent")
    else:
        print(f"{chars} characters sent, about ${chars * cost_per_char:.4f} at the list price. "
              "Now: check_voices.py 6 7 8, measure_voices.py 6 7 8, then make_index.py, and open index.html.")  # fmt: skip
    return 0
