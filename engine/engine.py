#!/usr/bin/env python3
"""
The engine: the private side of the podcast, from an approved episode to
every post, and back from every post to the numbers. This is the command
line; the screens are `serve`. The design is on AGE-69.

    ./engine/engine.py ingest ep1              the staged episode into the ledger
    ./engine/engine.py plan ep1                its day plan into posts, with short links
    ./engine/engine.py arrive --dry-run        what the worker's look at the archive would bring in
    ./engine/engine.py confirm ep1             a host's word on its plan: nothing of it is sent before
    ./engine/engine.py publish --due --dry-run what the next run would do
    op run --env-file=engine/engine.env -- ./engine/engine.py publish --due
    op run --env-file=engine/engine.env -- ./engine/engine.py serve
    ./engine/engine.py remind --dry-run        who the office would write to today, and why
    ./engine/engine.py reviews                 the reviews the ledger holds, by guest and episode

`ingest` and `plan` need no credentials; `links` (which `plan` tries) wants
the Cloudflare token, `publish` and the worker in `serve` want each
platform's. All come from the vault through engine.env; a run without them
skips what it cannot do and says so.
"""

import argparse
import getpass
import os
import pathlib
import sys

import ingest
import ledger
import plan
import publish


def who():
    return os.environ.get("ENGINE_USER") or getpass.getuser()


def cmd_ingest(a):
    c = ledger.connect(a.ledger)
    for slug in a.slug:
        try:
            n = ingest.ingest(c, slug, a.src, who(), from_archive=a.archive)
        except ingest.IngestError as e:
            sys.exit(f"error: {e}")
        print(f"{slug}: {n} deliverables in the ledger")


def cmd_arrive(a):
    import arrive

    c = ledger.connect(a.ledger)
    found = arrive.attempt(c, wait=True, who=who(), dry_run=a.dry_run)
    if found.get("skipped"):
        sys.exit(f"error: {found['skipped']}")
    if found.get("error"):
        sys.exit(f"error: {found['error']}")
    print(
        f"{found['staged']} staged in the archive, {len(found['results'])} looked at"
        + ("" if found["on"] else "; automatic arrival is off, so nothing is brought in without a host's word")
    )


def cmd_media(a):
    import arrive

    c = ledger.connect(a.ledger)
    for slug in a.slug:
        print(arrive.act(c, "publish", slug, who(), replace=a.replace))


def cmd_seymour(a):
    """Who holds which of Seymour's poses and chains, and the archive's copies written again."""
    import seymour

    c = ledger.connect(a.ledger)
    rows = seymour.claims(c)
    for r in rows:
        print(f"  {r['kind']:<5} {r['name']:<14} {seymour.shown(c, r):<24} {r['how']:<8} {r['at'][:16]}  by {r['by']}")
    free = sum(1 for kind, item in seymour.claimable() if not seymour.holder(c, kind, item["name"]))
    print(f"{len(rows)} claimed, {free} of {len(seymour.claimable())} free")
    if a.mirror:
        done = seymour.mirror_all(c)
        print(f"mirrored: {', '.join(done) if done else 'nothing (is the archive credential in the environment?)'}")


def cmd_reviews(a):
    """The reviews the ledger holds, one to a guest and an episode; or the archive's records from before a
    review was an episode's, copied to each episode's folder (review.carry)."""
    import archive
    import review

    c = ledger.connect(a.ledger)
    if a.carry:
        try:
            lines, n = review.carry(c, dry_run=a.dry_run, who=who())
        except archive.ArchiveError as e:
            sys.exit(f"error: {e}")
        for line in lines:
            print(line)
        print(
            f"{n['copied']} {'would be ' if a.dry_run else ''}copied, {n['there']} already there, {n['left']} left "
            "alone; the old files stay where they were" + ("; dry run, nothing written" if a.dry_run else "")
        )
        return
    rows = c.execute(
        "SELECT r.*, g.name FROM episode_review r JOIN guest g ON g.id = r.guest ORDER BY g.created_at, g.id, r.slug"
    ).fetchall()
    for r in rows:
        ok = review.approval(c, r["guest"], r)
        hosts = ", ".join(h["host"] for h in review.host_approvals(c, r["guest"], r)) or "no host"
        print(
            f"  {r['guest']}  {r['name']:<24} {r['slug']:<14} round {r['round']}  seen {r['seen_at'][:16]}  "
            f"{'approved ' + ok['at'][:16] if ok else 'not approved':<25} hosts: {hosts}"
        )
    print(f"{len(rows)} review(s), one to a guest and an episode")


def cmd_snapshot(a):
    import archive

    c = ledger.connect(a.ledger)
    try:
        archive.snapshot(c, who=who())
    except archive.ArchiveError as e:
        sys.exit(f"error: {e}")


def cmd_restore(a):
    import archive

    path = pathlib.Path(a.ledger) if a.ledger else ledger.data_dir() / "ledger.sqlite"
    try:
        archive.restore(path, key=a.key, force=a.force)
    except archive.ArchiveError as e:
        sys.exit(f"error: {e}")
    c = ledger.connect(path)
    n = c.execute("SELECT COUNT(*) FROM post").fetchone()[0]
    print(f"{path}: restored from {a.key}, {n} posts")


def cmd_plan(a):
    c = ledger.connect(a.ledger)
    for slug in a.slug:
        try:
            made = plan.plan(c, slug, who())
        except plan.PlanError as e:
            sys.exit(f"error: {e}")
        total = c.execute("SELECT COUNT(*) FROM post WHERE episode=?", (slug,)).fetchone()[0]
        print(f"{slug}: {len(made)} new posts ({total} in all)")
        if a.prune:
            gone = plan.prune(c, slug, who())
            print(f"  {len(gone)} planned posts pruned: the plan no longer makes them")
        if not a.no_links:
            try:
                print(f"  {plan.links(c, slug, who=who())} short links in KV")
            except RuntimeError as e:
                print(f"  short links not pushed: {e}\n  (run `engine.py links` under op run when ready)")
        if not ledger.episode(c, slug)["confirmed_at"]:
            print(f"  nothing of it is sent until its plan is confirmed: its page, or `engine.py confirm {slug}`")


def cmd_confirm(a):
    import arrive

    c = ledger.connect(a.ledger)
    for slug in a.slug:
        try:
            print(arrive.confirm(c, slug, who()))
        except ValueError as e:
            sys.exit(f"error: {e}")


def cmd_skip_backlog(a):
    c = ledger.connect(a.ledger)
    rows = plan.skip_backlog(c, a.account, a.before, who(), a.dry_run)
    for p in rows:
        t = ledger.local(p["scheduled_at"])
        print(f"{p['id']:4d}  {t:%Y-%m-%d}  {p['status']:<8} {p['account']:<12} {p['asset']:<28} {p['title'] or ''}")
    print(f"{len(rows)} post(s) {'would be' if a.dry_run else ''} skipped".replace("  ", " "))


def cmd_links(a):
    c = ledger.connect(a.ledger)
    print(f"{plan.links(c, a.slug, who=who())} short links in KV")


def cmd_posts(a):
    c = ledger.connect(a.ledger)
    q, args = "SELECT * FROM post", []
    cond = []
    if a.episode:
        cond.append("episode = ?")
        args.append(a.episode)
    if a.status:
        cond.append("status = ?")
        args.append(a.status)
    if cond:
        q += " WHERE " + " AND ".join(cond)
    for p in c.execute(q + " ORDER BY scheduled_at, id", args):
        t = ledger.local(p["scheduled_at"])
        print(
            f"{p['id']:4d}  {t.strftime('%Y-%m-%d %H:%M') if t else '           '}  {p['status']:<10} "
            f"{p['account']:<15} {p['asset']:<28} {p['link_id'] or '':<10} {(p['title'] or '')[:50]}"
        )


def cmd_publish(a):
    c = ledger.connect(a.ledger)
    if a.post:
        posts = [ledger.post(c, i) for i in a.post]
        if not all(posts):
            sys.exit("error: no such post")
    else:
        posts = publish.due(c, a.as_of, include_late=a.late)
        held = [] if a.late else publish.late(c, a.as_of)
        if held:
            print(f"{len(held)} late, left for a person (or --late): " + ", ".join(str(p["id"]) for p in held))
    if not posts:
        print("nothing is due")
        return
    print(f"{len(posts)} due" + (" (dry run)" if a.dry_run else ""))
    res = publish.run(c, posts, dry_run=a.dry_run, who=who())
    if not a.dry_run:
        ledger.event(c, "publisher:run", who(), detail={"results": res})


def cmd_collect(a):
    import collect

    c = ledger.connect(a.ledger)
    res = collect.run(c, only=a.only, who=who())
    print("; ".join(f"{k}: {v}" for k, v in res.items()))


def cmd_remind(a):
    import guests

    c = ledger.connect()
    lines = guests.remind_all(c, who=who(), dry_run=a.dry_run)
    if not lines:
        print("nobody is due a note" if a.dry_run else "nothing sent (nobody due, or the weekend)")
    for line in lines:
        print(line)


def cmd_threads(a):
    from publish import threads

    c = ledger.connect(a.ledger)
    print(threads.upkeep(c, os.environ))


def cmd_instagram(a):
    from publish import instagram

    c = ledger.connect(a.ledger)
    print(instagram.upkeep(c, os.environ))


def cmd_serve(a):
    import web

    web.serve(a.port, not a.no_worker, a.ledger, a.host)


def cmd_mail(a):
    import mail

    c = ledger.connect(a.ledger)
    try:
        msgid = mail.send(
            a.to,
            "A test from the engine",
            "This is the engine, saying hello. If it reached the inbox rather than the junk folder, the office can "
            "send mail: codes, invitations, confirmations and signed copies.",
        )
    except mail.MailError as e:
        mail.record(c, who(), a.to, "test", error=e)
        sys.exit(f"error: {e}")
    mail.record(c, who(), a.to, "test", msgid)
    print(f"sent to {a.to}: {msgid}")


def cmd_idea(a):
    import idea

    if not idea.ready(os.environ):
        sys.exit(f"error: {idea.NEEDS} is not set: run under op run --env-file=engine/engine.env")
    cfg = idea.settings()
    text = a.text or "In one sentence, say hello from the office and name today's day of the week."
    try:
        out, usage, stop, model = idea.request(
            os.environ,
            "You are the office at AgentSee, answering a test from the engine. One sentence.",
            [{"role": "user", "content": text}],
            on_delta=lambda s: print(s, end="", flush=True),
        )
    except idea.IdeaError as e:
        sys.exit(f"\nerror: {e}")
    eps, tx = idea.known(ledger.connect(a.ledger))
    print(
        f"\n[{model}: {usage['input']} tokens in, {usage['output']} out, stop {stop}; "
        f"a guest gets {cfg['max_turns']} turns and {cfg['token_budget']} tokens; "
        f"the office knows {eps} episodes and has {tx} transcripts]"
    )


def cmd_release(a):
    import release

    c = ledger.connect(a.ledger)
    try:
        if a.action == "add":
            if a.issue:
                import linear

                try:
                    docs = linear.documents(os.environ, a.issue)
                except linear.LinearError as e:
                    sys.exit(f"error: {e}")
                if a.title:
                    docs = [d for d in docs if d["title"] == a.title]
                if len(docs) != 1:
                    names = "; ".join(d["title"] for d in docs)
                    sys.exit(
                        f"error: {a.issue} has {len(docs)} documents"
                        + (f": {names}; name one with --title" if docs else "")
                    )
                text, source = docs[0]["content"], f"{a.issue}: {docs[0]['title']}"
            elif a.what:
                text, source = pathlib.Path(a.what).read_text(encoding="utf-8"), a.what
            else:
                sys.exit("error: add takes a file, or --issue AGE-55 for the issue's document")
            try:
                v = release.add(c, text, who(), source, in_parts=a.in_parts)
            except release.ReleaseError as e:
                sys.exit(f"error: {e}")
            print(f"version {v['n']}: {v['title']}, sha256 {v['sha256'][:16]}…")
            if a.in_parts:
                print("marked as carrying consent to going out in parts: a guest who signs it is not asked again")
            print(f"{' and '.join(release.hosts())} sign it on /you before a guest sees it")
            return
        if a.action == "parts":  # whether a version carries consent in advance to going out in parts (AGE-170)
            if not a.what or not a.what.isdigit():
                sys.exit("error: parts takes the version: release parts 3 [--without]")
            try:
                v = release.set_in_parts(c, int(a.what), not a.without, who())
            except release.ReleaseError as e:
                sys.exit(f"error: {e}")
            if v["in_parts"]:
                print(f"v{v['n']} carries consent to going out in parts: a guest who signed it is not asked again")
            else:
                print(
                    f"v{v['n']} does not carry it: a guest who signed it reads the consent sentence on the split's page"
                )
            return
        if a.action == "show":
            v = release.version(c, int(a.what)) if a.what else release.latest(c)
            if not v:
                sys.exit("error: no such version")
            print(v["text"], end="")
            return
        if a.action == "sign":  # a host's signature by command: what the two buttons on /you do
            if not a.what:
                sys.exit("error: sign takes the host's name: release sign Abrar [--png file] [--version N]")
            by = f"{who()}, by command for {a.what}"
            try:
                if a.png:
                    release.save_host_image(c, a.what, by, pathlib.Path(a.png).read_bytes())
                    print(f"{a.what}: signature image on file, from {a.png}")
                v = release.version(c, a.version) if a.version else release.latest(c)
                if not v:
                    sys.exit("error: no such version" if a.version else "error: no versions yet")
                done = release.sign_as_host(
                    c, a.what, by, v["n"], None, f"by command: engine.py release sign, run by {who()}"
                )
            except release.ReleaseError as e:
                sys.exit(f"error: {e}")
            state = (
                "issued: a guest sees it now" if done else "waiting for " + ", ".join(release.waiting_for(c, v["n"]))
            )
            print(f"v{v['n']} signed by {a.what} [{state}]")
            return
        if a.action == "normalise":
            changed = release.normalise_all(c, who())
            for where, whose, before, after in changed:
                print(f"{where}  {whose}: {before} -> {after} bytes")
            print(
                f"{len(changed)} images changed"
                if changed
                else "nothing to change: every signature is ink on transparent"
            )
            return
        rows = release.versions(c)
        if not rows:
            print("no versions yet: engine.py release add <file>, or add --issue AGE-55")
            return
        cur = release.issued(c)
        for v in rows:
            signed = release.signed_by(c, v["n"])
            waiting = release.waiting_for(c, v["n"])
            state = "issued" if v["n"] == cur else (f"waiting for {', '.join(waiting)}" if waiting else "superseded")
            by = ", ".join(f"{h} {r['at'][:10]}" for h, r in signed.items()) or "nobody"
            print(
                f"v{v['n']}  {v['title']}  {v['sha256'][:12]}  {v['created_at'][:10]} by {v['created_by']}  signed: {by}  [{state}]"
                + ("  [consent to parts]" if v["in_parts"] else "")
            )
        for h in release.hosts():
            img = release.host_image(c, h)
            print(
                f"{h}: "
                + (
                    f"image on file since {img['updated_at'][:10]}, {len(img['png'])} bytes"
                    if img
                    else "no image on file"
                )
            )
    finally:
        c.close()


def cmd_split(a):
    """The recordings going out in parts, by guest; the consent sentence; and the archive's copies of a
    split's records, held to the ledger's and written where they are missing (parts.py)."""
    import guests
    import parts

    c = ledger.connect(a.ledger)
    try:
        if a.action == "mirror":
            if not a.what or not a.of:
                sys.exit(
                    "error: engine.py split mirror <guest> <recording> [--dry-run], as `engine.py split` lists them"
                )
            g = guests.guest(c, a.what)
            if not g:
                sys.exit(f"error: no guest {a.what}")
            try:
                found = parts.mirror(c, g, a.of, dry_run=a.dry_run, who=who())
            except parts.PartsError as e:
                sys.exit(f"error: {e}")
            word = {"there": "in the archive", "written": "written", "cannot": "cannot be written"}
            for key, state, why in found:
                said = word.get(state) or ("would be written" if a.dry_run else "NOT written")
                print(f"{said:<17}  {key}" + (f"  ({why})" if why else ""))
            n = sum(1 for _, state, _ in found if state in ("missing", "cannot"))
            if not found:
                print(f"{a.of} in parts has no record yet that the archive should hold for {g['name']}")
            elif a.dry_run:
                print(f"{n} to write; nothing was written" if n else "every record is in the archive")
            else:
                print(f"{n} still missing" if n else "every record is in the archive")
            return
        if a.action == "consent":
            if a.what or a.text:
                if a.what and a.text:
                    sys.exit("error: the sentence comes from a file or from --text, not both")
                text = a.text or pathlib.Path(a.what).read_text(encoding="utf-8")
                try:
                    v = parts.set_sentence(c, text, who(), a.what or "--text")
                except parts.PartsError as e:
                    sys.exit(f"error: {e}")
                print(f"consent sentence version {v['n']}, set by {v['set_by']}, sha256 {v['sha256'][:16]}…")
                print(v["text"])
                print("a guest whose release does not carry the clause reads it above the signature, from now")
                return
            v = parts.sentence(c)
            if not v:
                print(
                    f"no consent sentence yet ({parts.ISSUE}): engine.py split consent <file> sets it; until then a "
                    "split cannot be sent to a guest whose release does not carry the clause"
                )
                return
            print(f"version {v['n']}, set by {v['set_by']} on {v['set_at'][:10]}, sha256 {v['sha256'][:16]}…")
            print(v["text"])
            return
        found = 0
        for g in c.execute("SELECT * FROM guest ORDER BY created_at").fetchall():
            for s in parts.splits(c, g["id"]):
                st = parts.standing(c, g["id"], s)
                found += 1
                needs = "asked for consent on the page" if parts.needs_consent(c, g) else "release carries consent"
                print(f"{g['id']}  {g['name']}  {s['of']} {parts.in_parts(s)}  [{st['state']}]  {needs}")
                print(f"    {parts.rounds_said(s)}" + (f"; {s['why']}" if s["why"] else ""))
                if st["sent"]:
                    print(f"    sent by {st['sent']['who']} on {st['sent']['at'][:16]}")
                if st["withdrawn"]:
                    print(f"    taken back by {st['withdrawn']['who']} on {st['withdrawn']['at'][:16]}")
                if s["aside"]:
                    print("    set aside: " + ", ".join(f"{r['slug']} round {r['round']}" for r in s["aside"]))
        if not found:
            print("no recording is in parts: `episode.py review <part>` puts a part's round in the archive")
        v = parts.sentence(c)
        print(
            f"consent sentence: version {v['n']}, set by {v['set_by']} on {v['set_at'][:10]}"
            if v
            else f"consent sentence: not written yet ({parts.ISSUE})"
        )
    finally:
        c.close()


def cmd_linear(a):
    import linear

    c = ledger.connect(a.ledger)
    try:
        if a.retry:
            print(f"{linear.retry(c, who())} put back in the queue")
        if a.drain or a.retry:
            n = linear.drain(c, os.environ)
            print(f"{n} sent; {linear.waiting(c)} waiting, {linear.stuck(c)} given up")
            return
        if not a.issue:
            sys.exit("error: name an issue (AGE-73), or --drain, or --retry")
        text = a.text or (
            f"A test from the engine, {ledger.now()}. If this comment shows AgentSee Engine as its author, "
            "the bridge is live."
        )
        try:
            cm = linear.comment(os.environ, a.issue, text)
        except linear.LinearError as e:
            ledger.event(c, "linear:failed", who(), detail={"issue": a.issue, "error": str(e)[:500]})
            sys.exit(f"error: {e}")
        ledger.event(c, "linear:done", who(), detail={"issue": a.issue, "comment": cm["url"]})
        print(f"commented on {a.issue}: {cm['url']}")
    finally:
        c.close()


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--ledger", help="the SQLite file (default $ENGINE_DATA/ledger.sqlite, or build/engine/)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("ingest", help="a staged episode into the ledger")
    p.add_argument("slug", nargs="+")
    p.add_argument("--src", help="the out/ directory, if not build/episodes/<slug>/out")
    p.add_argument(
        "--archive",
        action="store_true",
        help="read release.json and staged.json from the archive bucket (the default when build/ is not here)",
    )
    p.set_defaults(fn=cmd_ingest)
    p = sub.add_parser(
        "arrive",
        help="look in the archive for staged episodes the ledger has not taken, and bring them in (the worker does)",
    )
    p.add_argument("--dry-run", action="store_true", help="say what the look would do and change nothing")
    p.set_defaults(fn=cmd_arrive)
    p = sub.add_parser(
        "media",
        help="a staged episode's public files from the archive to the media host (the Episodes screen's button)",
    )
    p.add_argument("slug", nargs="+")
    p.add_argument("--replace", action="store_true", help="overwrite a file the media host holds with other bytes")
    p.set_defaults(fn=cmd_media)
    p = sub.add_parser("plan", help="the day plan into posts, with short links")
    p.add_argument("slug", nargs="+")
    p.add_argument("--no-links", action="store_true", help="do not push the short links to KV")
    p.add_argument(
        "--prune",
        action="store_true",
        help="skip planned posts the plan no longer makes (an account dropped, or an asset it no longer takes)",
    )
    p.set_defaults(fn=cmd_plan)
    p = sub.add_parser(
        "confirm", help="a host's word that an episode's plan may be sent: nothing of it goes anywhere before"
    )
    p.add_argument("slug", nargs="+")
    p.set_defaults(fn=cmd_confirm)
    p = sub.add_parser(
        "skip-backlog",
        help="posts on these accounts whose day has passed and nobody posted, marked skipped: the switch-on (AGE-134)",
    )
    p.add_argument("account", nargs="+", help="the account names in accounts.json, e.g. threads instagram")
    p.add_argument("--before", help="only posts due before this ISO instant or date (default: now)")
    p.add_argument("--dry-run", action="store_true", help="list them, change nothing")
    p.set_defaults(fn=cmd_skip_backlog)
    p = sub.add_parser("links", help="push every short link to KV (idempotent)")
    p.add_argument("slug", nargs="?")
    p.set_defaults(fn=cmd_links)
    p = sub.add_parser("posts", help="list posts")
    p.add_argument("--episode")
    p.add_argument("--status")
    p.set_defaults(fn=cmd_posts)
    p = sub.add_parser("publish", help="run the publisher")
    p.add_argument("--due", action="store_true", help="everything due (the default when no --post)")
    p.add_argument(
        "--post", type=int, nargs="*", help="these posts, whatever their state (their episode's plan confirmed)"
    )
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--as-of", help="pretend it is this ISO instant")
    p.add_argument(
        "--late", action="store_true", help="also what is past its time by more than late_hours (config.json)"
    )
    p.set_defaults(fn=cmd_publish)
    p = sub.add_parser(
        "remind", help="the office's notes to guests who have stopped, now (the worker does it on weekday mornings)"
    )
    p.add_argument("--dry-run", action="store_true", help="say who is due a note and why; send nothing")
    p.set_defaults(fn=cmd_remind)
    p = sub.add_parser("collect", help="read what every post and file did, into the ledger (the worker does it daily)")
    p.add_argument(
        "--only",
        nargs="*",
        choices=["tokens", "edge", "youtube", "bluesky", "mastodon", "x", "threads", "instagram"],
        help="these sources only",
    )
    p.set_defaults(fn=cmd_collect)
    p = sub.add_parser(
        "threads", help="the Threads token's upkeep now: Meta's dates, a refresh when due (the worker does it daily)"
    )
    p.set_defaults(fn=cmd_threads)
    p = sub.add_parser(
        "instagram", help="the Instagram token's upkeep now: which account, and whether Meta still honours it"
    )
    p.set_defaults(fn=cmd_instagram)
    p = sub.add_parser("serve", help="the screens, with the worker")
    p.add_argument("--port", type=int, default=8877)
    p.add_argument(
        "--host",
        default="127.0.0.1",
        help="loopback by default; 0.0.0.0 inside the container, where the tunnel is the only way in",
    )
    p.add_argument("--no-worker", action="store_true")
    p.set_defaults(fn=cmd_serve)
    p = sub.add_parser("mail", help="a test message from the office account, to prove the mail credential")
    p.add_argument("to", help="an address of yours")
    p.set_defaults(fn=cmd_mail)
    p = sub.add_parser("idea", help="one streamed reply from the office's assistant, to prove the key")
    p.add_argument("--text", help="what to say to it (default: a hello)")
    p.set_defaults(fn=cmd_idea)
    p = sub.add_parser("linear", help="a comment on an issue as AgentSee Engine, to prove the bridge")
    p.add_argument("issue", nargs="?", help="the issue, AGE-73")
    p.add_argument("--text", help="the comment's words (default: a test sentence)")
    p.add_argument(
        "--drain", action="store_true", help="send what the outbox holds, now (the worker does it each minute)"
    )
    p.add_argument("--retry", action="store_true", help="every job that gave up, back in the queue; then drain")
    p.set_defaults(fn=cmd_linear)
    p = sub.add_parser(
        "release",
        help="the release's versions: list, add, show; a host's signature by command; the images normalised; "
        "whether a version carries consent to going out in parts",
    )
    p.add_argument("action", nargs="?", choices=["list", "add", "show", "sign", "normalise", "parts"], default="list")
    p.add_argument(
        "what",
        nargs="?",
        help="add: the file holding the text; show: the version (default the latest); sign: the host; "
        "parts: the version to mark",
    )
    p.add_argument(
        "--in-parts",
        action="store_true",
        help="add: this text carries a guest's consent in advance to the recording going out in parts",
    )
    p.add_argument("--without", action="store_true", help="parts: mark the version as not carrying that consent")
    p.add_argument("--issue", help="add: the issue whose Linear document holds the text (AGE-55)")
    p.add_argument("--title", help="add --issue: which document, when the issue has more than one")
    p.add_argument("--png", help="sign: a signature image to put on file first (PNG, under 400 KB)")
    p.add_argument("--version", type=int, help="sign: the version to sign; default the latest")
    p.set_defaults(fn=cmd_release)
    p = sub.add_parser("seymour", help="who holds which of Seymour's poses and chains (the guests' claims)")
    p.add_argument(
        "--mirror", action="store_true", help="write the board and each guest's claim.json to the archive again"
    )
    p.set_defaults(fn=cmd_seymour)
    p = sub.add_parser(
        "reviews",
        help="the reviews the ledger holds, by guest and episode; --carry copies the archive's older records across",
    )
    p.add_argument(
        "--carry",
        action="store_true",
        help="copy each guest's review.json, approval.json, approval.html and notes.json from guests/<id>/ to "
        "guests/<id>/episodes/<slug>/, where they are kept since AGE-166; the old files stay, a second run changes nothing",
    )
    p.add_argument("--dry-run", action="store_true", help="with --carry: say what would be copied, write nothing")
    p.set_defaults(fn=cmd_reviews)
    p = sub.add_parser(
        "split",
        help="the recordings going out in parts, by guest, and where each stands; consent: the sentence a guest "
        "reads above the signature when their release does not carry consent to parts, shown or set; mirror "
        "<guest> <recording>: the archive's copies of a split's approvals, written again from the ledger where "
        "they are missing",
    )
    p.add_argument("action", nargs="?", choices=["list", "consent", "mirror"], default="list")
    p.add_argument(
        "what",
        nargs="?",
        help="consent: the file holding the sentence, to set it; none shows it. mirror: the guest's id",
    )
    p.add_argument("of", nargs="?", help="mirror: the whole recording's slug, as `engine.py split` lists it")
    p.add_argument("--text", help="consent: the sentence itself, in place of a file")
    p.add_argument("--dry-run", action="store_true", help="mirror: say what would be written, write nothing")
    p.set_defaults(fn=cmd_split)
    p = sub.add_parser("snapshot", help="a copy of the ledger to the archive bucket, now (the worker does it nightly)")
    p.set_defaults(fn=cmd_snapshot)
    p = sub.add_parser("restore", help="the ledger back from the archive, for a rebuilt box")
    p.add_argument(
        "--key",
        default="engine/ledger-latest.sqlite",
        help="which copy; a dated one is engine/ledger-YYYY-MM-DD.sqlite",
    )
    p.add_argument("--force", action="store_true", help="replace a ledger that exists")
    p.set_defaults(fn=cmd_restore)
    a = ap.parse_args()
    return a.fn(a)


if __name__ == "__main__":
    sys.exit(main())
