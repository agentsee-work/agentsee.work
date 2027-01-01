#!/usr/bin/env python3
"""
One episode, start to finish.

    ./tools/episode.py new ep4 ~/Downloads/ep4 --guest k3v9x2 \\
        --title "What a regulator wants to see" --names ada_lovelace="Ada Lovelace"
    ./tools/episode.py run ep4                 # everything after ingest
    ./tools/episode.py run ep4 --from cut      # re-run from a stage
    ./tools/episode.py run ep4 --only assemble --fast
    ./tools/episode.py status ep4
    ./tools/episode.py split ep4 --at "the first words of part two"   # one recording, two episodes: ep4-1, ep4-2
    ./tools/episode.py split ep4 --check                  # are the parts still what the guest reviewed?
    ./tools/episode.py split ep4 --undo                   # ep4 is one episode again; refused once a part is on its way out
    ./tools/episode.py seam ep4-1 --at end --audio close.wav --video close.mp4 --words "..." \\
        --generated --voice "..."                         # lay a made seam into a part; `seam ep4-1` lists them
    ./tools/episode.py review ep4                         # the render to the archive, for the guest to see
    ./tools/episode.py notes ep4                          # the guest's confirmed cuts into removals.json
    ./tools/episode.py approve ep4 --release 2026-11-24   # the guest and the user have approved: the number, the record
    ./tools/episode.py stage ep4                          # archive + public media, via op run
    ./tools/episode.py approve ep4 --release 2026-12-01   # ep4 is in parts: refused, with the dates its parts would take
    ./tools/episode.py approve ep4-1 --release 2026-12-01 # one part, as the episode it is; then ep4-2, and `stage` each
    ./tools/episode.py claims                             # who holds which of Seymour's poses and chains, for the site

The stages, each its own tool and each re-runnable on its own:

    ingest      the Riverside package -> manifest.json          (ingest.py)
    transcribe  words with timing, per speaker                  (transcribe.py)
    fillers     the ums Whisper left out, per track, with erm   (fillers.py)
    align       exact word boundaries by forced alignment       (align.py)
    cut         the edit, as data: edl.json                     (cut.py)
    cards       animated title and end cards, chapter cards     (cards.py)
    assemble    the mix, the video, captions, chapters, notes   (assemble.py)
    clips       vertical clips, if clips.json exists            (clips.py)
    listen      the render heard again at each cut asked for    (listen.py)
    release     notes, chapters, transcript, art: the manifest  (release.py)
                a publisher needs, from what was made

An episode has no number until it is approved (AGE-112): the render a guest
reviews carries none on its title card or its art, so a guest who never
approves leaves no hole in the numbering. `review` puts that render in the
archive, and nowhere public, for the office to show the guest. `notes`
brings the guest's confirmed cuts back as removals.json, and the name, line
and link they gave into the notes. `approve` (office.py) reads each guest's
approval from the archive and refuses without one, mints the next number
(or takes `--number N` when plans changed), redoes the render with it,
records who approved the episode and when in episode.json with the hash of
every deliverable and of each guest's approval, and sets the release date
the plan counts from. `stage` then puts the approved episode in the right
spot (stage.py: the archive bucket and the public media bucket), checking
the same records once more. `review`, `notes`, `approve`, `stage` and
`claims` wrap themselves in `op run` with tools/stage.env so the R2 token
comes from the vault and nowhere else.

A guest may claim one of Seymour's poses or chains in the office (AGE-159).
`notes` and `approve` write theirs into episode.json as "seymour", and the
cards, the art, the thumbnail and the clips of their episode are drawn with
it; an episode with no claim renders as it always did. `claims` brings the
whole board from the archive for tools/site.py, which puts each owner's name
on their pad on /seymour/ and their Seymour on their episode's page.

A long recording goes out as several episodes (AGE-164). `split` (split.py) makes them: one `--at` per
dividing point, the first words of the new part quoted as chapters.json quotes a chapter's start, so two
points give three parts. The episode keeps its slug and its folder as the record of what was reviewed, and
is never staged once it has parts (its episode.json lists them as "parts"); each part is an episode of its
own beside it, `<slug>-<k>`, whose episode.json names its parent under "split". The slug is not the
number: ep11-2 may go out as episode 12 or 13. A part has no recording and no transcript of its own, only
links to its parent's, so ingest, transcribe, fillers and align never run for one, and it is not cut
either: its edit is the parent's, divided. `run <part>` therefore starts at the cards; `run <part> --from
cut` cuts that part again on its own stretch of the recording, which is what a guest's note asking for a
cut leads to. Each part wants its own title, summary and clips, and `status` says which are still the
parent's. `split --check` (and `status`) proves, from the files on disk, that a part's edit is an unbroken
slice of the round the parent's guest reviewed and that the parts end to end are the whole of it; `review`
writes the answer into the part's review record. A part that is no longer a slice is a fresh edit and is
reviewed in full; it is not refused.

The gates take a part and refuse the recording it came from (AGE-168). `review`, `approve` and `stage` on an
episode that has parts stop before any vault is asked, naming the parts; `approve` with a `--release` first
says when each part would go out, that date and then a week apart, and records none of it. Each part is
approved by its own `approve <part> --release YYYY-MM-DD` (a part has no default date): never before the
part ahead of it is approved, never for a day before that part's, with the number that is next on the day,
so an episode approved between two parts is numbered between them. `approve` and `stage` work a part's proof
out again and hold it to the review record its guest signed, read the approval of the whole recording that
signature stands on from the archive by the key and hash it cites, and refuse with the reason when either
does not hold. The recording goes to the archive once, under the parent's slug, with the first part staged.
A recording of the hosts' own, and one split before its guest reviewed it, have nothing to carry and go the
same way. A part's guests are its recording's as well as its own, so a part that names nobody is not passed
as the hosts' own; a part with no date stops before the vault is asked; and `split <slug> --undo` is the way
back, which clears the parts from the recording unless one is approved, staged or with a guest.

What closes one part and opens the next is a seam (AGE-169): a short piece of sound and picture made outside
the recording, first of all Seymour saying a line in a generated voice. `seam <part> --at start|end` (seam.py)
lays a made one in: `--audio` and, when there is one, `--video`; `--words`, which the guest is shown and the
captions carry; `--cues` when the words are timed; `--generated --voice "..."` when the voice is. It goes
only where two parts join (the end of a part that is not the last, the start of one that is not the first),
is kept in the part's folder (seams/, seams.json) and in its edit, and stays through every later stage,
another cut included, until `seam <part> --remove start|end`. Then `run <part> --from assemble` renders it:
levelled to the dialogue, in the captions and the transcript under the speaker's name, a chapter of its own
at the start of a part, and listed in the proof as an addition at a seam. Without a picture it is shown as
cards with its words.

`new` writes build/episodes/<slug>/episode.json — the episode's words: title,
hosts, thumbnail text, the guests' ids from the engine's Guests screen — and
runs ingest. The later tools read that file so the title is typed once.
Extra arguments for a stage go after `--`:

    ./tools/episode.py run ep4 --only cut -- --slate-in rolling --max-pause 2
"""

import argparse
import datetime as dt
import os
import pathlib
import shutil
import subprocess
import sys

from eplib import EPISODES, ROOT, die, load_json, save_json

TOOLS = pathlib.Path(__file__).resolve().parent
# The archive service account's token, on a machine that has one (docs/CREDENTIALS.md); mode 600.
ACCOUNT = pathlib.Path.home() / ".config" / "agentsee" / "archive-account"
STAGES = ["ingest", "transcribe", "fillers", "align", "cut", "cards", "assemble", "clips", "listen", "release"]
# What a part of a split never runs: the recording and the transcript are its parent's (split.py).
PARENTS_OWN = ("ingest", "transcribe", "fillers", "align")
# with erm installed: transcribe is skipped, align also merges the aligned
# words into the transcript, and clips render alongside assemble


def stage_cmd(stage, slug, cfg, extra):
    d = EPISODES / slug
    if stage == "ingest":
        order = ["--order", cfg["order"]] if cfg.get("order") else []
        return [TOOLS / "ingest.py", slug, cfg["package"], "--names", cfg.get("names", ""), *order, *extra]
    erm = (EPISODES.parent / "venv-erm" / "bin" / "erm").exists()
    if stage == "transcribe":
        # with erm the verbatim transcript, aligned, is the transcript, and
        # Whisper need not run a third time; the merge happens after align
        if erm:
            return None
        return [TOOLS / "transcribe.py", slug, *extra]
    if stage == "fillers":
        if not erm:
            return None
        return [TOOLS / "fillers.py", slug, *extra]
    if stage == "align":
        if not erm:
            return None
        return [[TOOLS / "align.py", slug, *extra], [TOOLS / "transcribe.py", slug, "--merge-only", "--from-aligned"]]
    if stage == "cut":
        cmd = [TOOLS / "cut.py", slug, *extra]
        if (d / "chapters.json").exists() and "--chapters" not in extra:
            cmd += ["--chapters", d / "chapters.json"]
        return cmd
    if stage == "cards":
        return [TOOLS / "cards.py", slug, *extra]
    if stage == "assemble":
        return [TOOLS / "assemble.py", slug, *extra]
    if stage == "clips":
        if not (d / "clips.json").exists():
            return None
        return [TOOLS / "clips.py", slug, *extra]
    if stage == "listen":
        # only where an editor asked for a cut or a keep, and only with the transcriber to hear it
        if not (d / "removals.json").exists() or not (EPISODES.parent / "venv-transcribe").exists():
            return None
        return [TOOLS / "listen.py", slug, *extra]
    if stage == "release":
        return [TOOLS / "release.py", slug, *extra]
    die(f"unknown stage {stage}")


def with_vault(cmd, archive=False):
    """The command under `op run`, unless the R2 credentials are in the environment already (a shell
    that did that itself).

    What touches only the private archive (`archive`: a review round, the guest's notes, the claims,
    an approval, and staging, which leaves the public files for the engine to publish) goes through
    tools/archive.env as the archive service account when this machine has its token at ACCOUNT, and
    nobody is asked. `stage --media`, which writes the media host from here, goes through
    tools/stage.env and the 1Password app, which asks a person at the screen; so does everything on a
    machine without the file."""
    if os.environ.get("AWS_SECRET_ACCESS_KEY"):
        return cmd
    if not shutil.which("op"):
        die("the 1Password CLI (op) is not on PATH; tools/stage.env needs it")
    if archive and ACCOUNT.exists():
        if ACCOUNT.stat().st_mode & 0o077:
            die(f"{ACCOUNT} can be read by others on this machine: chmod 600 it")
        os.environ["OP_SERVICE_ACCOUNT_TOKEN"] = ACCOUNT.read_text(encoding="utf-8").strip()
        return ["op", "run", "--env-file", TOOLS / "archive.env", "--", *cmd]
    os.environ.pop("OP_SERVICE_ACCOUNT_TOKEN", None)  # a person's vault, so the app and its prompt
    return ["op", "run", "--env-file", TOOLS / "stage.env", "--", *cmd]


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    n = sub.add_parser("new", help="write episode.json and ingest")
    n.add_argument("slug")
    n.add_argument("package")
    n.add_argument("--title", required=True)
    n.add_argument("--number", help="the episode number, when it is known already; approve mints one otherwise")
    n.add_argument(
        "--guest",
        action="append",
        default=[],
        metavar="ID",
        help="a guest's id from the engine's Guests screen; once per guest",
    )
    n.add_argument("--names", default="", help="id-prefix=name pairs; a folder of tracks names the hosts itself")
    n.add_argument("--order", help="left to right, for a folder of tracks; default the show's seats around the guest")
    n.add_argument("--thumb", help="thumbnail words, three max; default is the title")
    n.add_argument("--hosts", help="credits line; default is the show's hosts")
    n.add_argument("--date", help="YYYY-MM-DD, default today")
    r = sub.add_parser("run", help="run the stages after ingest")
    r.add_argument("slug")
    r.add_argument("--from", dest="from_", choices=STAGES, help="start here")
    r.add_argument("--only", choices=STAGES)
    r.add_argument("--fast", action="store_true", help="pass --fast to the encoders")
    r.add_argument("extra", nargs="*", help="arguments for the stage, after --")
    s = sub.add_parser("status", help="what exists for an episode")
    s.add_argument("slug")
    sp = sub.add_parser("split", help="one recording into several episodes, and the proof that nothing changed")
    sp.add_argument("slug", help="the episode to split; with --check, it or one of its parts")
    sp.add_argument(
        "--at",
        action="append",
        default=[],
        metavar="WORDS",
        help="the first words of a new part, as chapters.json quotes a chapter's start; once per dividing point",
    )
    sp.add_argument("--dry-run", action="store_true", help="where it would divide; nothing written")
    sp.add_argument("--check", action="store_true", help="the proof again, from the files on disk")
    sp.add_argument(
        "--undo", action="store_true", help="take the episode out of its parts, unless one is on its way out"
    )
    sm = sub.add_parser(
        "seam",
        help="lay a made seam (sound, picture, words) into the start or the end of a part; alone, list them",
        add_help=False,
    )
    sm.add_argument("slug", help="a part of a split recording")
    sm.add_argument("rest", nargs=argparse.REMAINDER, help="seam.py's own arguments; `seam <part> --help` lists them")
    rv = sub.add_parser(
        "review", help="the render as it stands to the archive, for the guest to review; nothing public"
    )
    rv.add_argument("slug")
    rv.add_argument("--dry-run", action="store_true", help="list what would go; no credentials")
    rv.add_argument(
        "--from-archive",
        metavar="SLUG",
        help="a file the archive holds at episodes/SLUG/out/ at the same size is copied there, not sent "
        "(a rehearsal from a staged episode)",
    )
    nt = sub.add_parser(
        "notes", help="the guest's confirmed cuts into removals.json; their name, line and link into the notes"
    )
    nt.add_argument("slug")
    ok = sub.add_parser("approve", help="the guests' approvals, the episode number, the numbered render, the record")
    ok.add_argument("slug")
    ok.add_argument(
        "--release",
        help="YYYY-MM-DD the episode goes out; default today. A part of a split recording has no default: "
        "asked of the recording itself, it says when each part would follow, and approves nothing",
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
    sub.add_parser("claims", help="who holds which of Seymour's poses and chains, from the archive, for the site")
    st = sub.add_parser(
        "stage", help="upload the approved episode to the archive; a host publishes its public files on the engine"
    )
    st.add_argument("slug")
    st.add_argument("--dry-run", action="store_true", help="list what would go; no credentials")
    st.add_argument("--no-source", action="store_true", help="stage without the Riverside package")
    st.add_argument(
        "--media",
        action="store_true",
        help="put the public files on the media host from here too: the podcast token, and a person at the screen",
    )
    a = ap.parse_args()

    if a.cmd == "new":
        d = EPISODES / a.slug
        cfg = {
            "slug": a.slug,
            "title": a.title,
            "number": a.number,
            "guests": a.guest or None,
            "thumb": a.thumb or a.title,
            "hosts": a.hosts,
            "date": a.date or dt.date.today().isoformat(),
            "package": str(pathlib.Path(a.package).expanduser().resolve()),
            "names": a.names,
            "order": a.order,
        }
        cfg = {k: v for k, v in cfg.items() if v is not None}
        save_json(d / "episode.json", cfg)
        print(f"{(d / 'episode.json').relative_to(ROOT)}")
        return subprocess.call([str(c) for c in stage_cmd("ingest", a.slug, cfg, [])])

    if a.cmd == "claims":
        return subprocess.call([str(c) for c in with_vault([TOOLS / "office.py", "claims"], archive=True)])

    d = EPISODES / a.slug
    if not d.exists():
        die(f"no episode {a.slug}; `episode.py new` first")
    cfg = load_json(d / "episode.json") if (d / "episode.json").exists() else {}

    if a.cmd == "status":
        checks = [
            ("manifest.json", "ingest"),
            ("transcript/words.json", "transcribe"),
            ("edl.json", "cut"),
            ("cards/title.mp4", "cards"),
            ("out/episode.mp3", "assemble (audio)"),
            ("out/episode.mp4", "assemble (video)"),
            ("clips.json", "clip list"),
            ("out/clips", "clips"),
            ("out/release.json", "release"),
            ("out/review.json", "review"),
            ("out/staged.json", "staged"),
        ]
        number = f"episode {cfg['number']}" if cfg.get("number") is not None else "no number until approved"
        guests = ", ".join(cfg.get("guests") or []) or "none"
        print(f"{a.slug}: {cfg.get('title', '?')} ({number}; guests: {guests})")
        if cfg.get("split") or cfg.get("parts"):
            from split import describe

            for line in describe(d, cfg):
                print(f"  {line}")
        for f, label in checks:
            print(f"  {'done' if (d / f).exists() else '    '}  {label:<18} {f}")
        rv = d / "out" / "review.json"
        if rv.exists():
            r = load_json(rv)
            print(f"  review round {r.get('round')} sent {str(r.get('at', ''))[:16]}")
        ok = cfg.get("approved")
        print(f"  approved by {ok['by']} on {ok['at'][:10]}, release {ok['release']}" if ok else "  not approved")
        return 0

    if a.cmd == "split":
        cmd = [TOOLS / "split.py", a.slug]
        for words in a.at:
            cmd += ["--at", words]
        cmd += (["--dry-run"] if a.dry_run else []) + (["--check"] if a.check else [])
        cmd += ["--undo"] if a.undo else []
        return subprocess.call([str(c) for c in cmd])

    if a.cmd == "seam":
        return subprocess.call([str(c) for c in [TOOLS / "seam.py", a.slug, *a.rest]])

    if a.cmd in ("review", "approve", "stage") and cfg.get("parts"):
        # The record of what was reviewed: its parts go out in its place. Said here, before a vault is asked.
        from split import refuse_whole

        refuse_whole(d, cfg, a.cmd, getattr(a, "release", None))

    if a.cmd == "review":
        cmd = (
            [TOOLS / "stage.py", a.slug, "--review"]
            + (["--dry-run"] if a.dry_run else [])
            + (["--from-archive", a.from_archive] if a.from_archive else [])
        )
        if not a.dry_run:
            cmd = with_vault(cmd, archive=True)
        return subprocess.call([str(c) for c in cmd])

    if a.cmd == "notes":
        return subprocess.call([str(c) for c in with_vault([TOOLS / "office.py", "notes", a.slug], archive=True)])

    if a.cmd == "approve":
        if not (d / "out" / "release.json").exists():
            die("no out/release.json: run the pipeline first")
        if cfg.get("split"):  # a part with no date stops here, before the vault is asked for anything
            from split import dates_said, undated

            stop = undated(d, cfg, a.release)
            if stop:
                print("\n".join(f"  {line}" for line in dates_said(d, cfg)), flush=True)
                die(stop)
        cmd = [TOOLS / "office.py", "approve", a.slug]
        if a.release:
            cmd += ["--release", a.release]
        if a.by:
            cmd += ["--by", a.by]
        if a.number:
            cmd += ["--number", a.number]
        for flag in ("no_render", "despite_warnings", "despite_guests", "dry_run"):
            if getattr(a, flag):
                cmd.append("--" + flag.replace("_", "-"))
        return subprocess.call([str(c) for c in with_vault(cmd, archive=True)])

    if a.cmd == "stage":
        cmd = (
            [TOOLS / "stage.py", a.slug]
            + (["--dry-run"] if a.dry_run else [])
            + (["--no-source"] if a.no_source else [])
            + (["--media"] if a.media else [])
        )
        if not a.dry_run:
            cmd = with_vault(cmd, archive=not a.media)
        return subprocess.call([str(c) for c in cmd])

    stages = [a.only] if a.only else STAGES[1:]
    if a.from_ and not a.only:
        stages = STAGES[STAGES.index(a.from_) :]
    part = cfg.get("split")
    if part:
        # A part starts at the cut, and the split has made that cut: the parent's edit, divided. So
        # nothing before the cards runs unless the cut itself is asked for.
        asked = a.only or a.from_
        if asked in PARENTS_OWN:
            die(
                f"{a.slug} is part {part.get('part')} of {part.get('of')} and shares its recording and transcript: "
                f"{asked} never runs for a part. Run it on {part.get('of')}, then cut and split that again"
            )
        if not asked:
            print(
                f"── cut: skipped (part {part.get('part')} of {part.get('of')}: the edit is the split's; "
                "`--from cut` cuts this part again)"
            )
            stages = STAGES[STAGES.index("cards") :]

    def cmds_for(st):
        extra = list(a.extra)
        if a.fast and st in ("assemble", "clips"):
            extra.append("--fast")
        if a.fast and st == "cards":
            extra.append("--preview")
        got = stage_cmd(st, a.slug, cfg, extra)
        if got is None:
            return None
        return got if isinstance(got[0], list) else [got]

    skipped_why = {
        "clips": "no clips.json",
        "transcribe": "erm's verbatim transcript is used instead",
        "listen": "no removals.json, or no build/venv-transcribe",
    }
    i = 0
    while i < len(stages):
        st = stages[i]
        cmds = cmds_for(st)
        if cmds is None:
            print(f"── {st}: skipped ({skipped_why.get(st, 'no build/venv-erm')})")
            i += 1
            continue
        # assemble and clips do not depend on each other: clips run
        # alongside, their output held back until assemble has finished
        side = None
        if st == "assemble" and i + 1 < len(stages) and stages[i + 1] == "clips":
            side_cmds = cmds_for("clips")
            if side_cmds:
                print("── assemble, with clips alongside")
                side = subprocess.Popen(
                    [str(c) for c in side_cmds[0]], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True
                )
            else:
                print("── assemble")
                print("── clips: skipped (no clips.json)")
            i += 1
        else:
            print(f"── {st}")
        for cmd in cmds:
            rc = subprocess.call([str(c) for c in cmd])
            if rc != 0:
                if side:
                    side.kill()
                die(f"{st} failed ({rc})")
        if side:
            out, _ = side.communicate()
            print("── clips")
            print(out, end="")
            if side.returncode != 0:
                die(f"clips failed ({side.returncode})")
        i += 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
