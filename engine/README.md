# engine/

The private side of the podcast: from an approved, staged episode to every
post on every platform, and back from every post to the numbers. The design
and the decisions are on Linear (AGE-69); this is what exists.

```
engine.py        the command line: ingest, plan, arrive, media, confirm, links, posts, publish, serve, mail, linear, remind
ledger.py        the SQLite ledger: episode, deliverable, post, snapshot, spend,
                 click, download, lead, event; guest, code, session, linear_job, arrival
media.py         an approved episode's public files from the archive to the media host, on a
                 host's word: only what the release record hashed, nothing deleted
arrive.py        a staged episode into the ledger by itself: the worker's look at the
                 archive, the checks, ingest + plan + links in one pass, and what it
                 refuses or leaves for a host's button; the plan's confirmation, which
                 the publisher waits for
ingest.py        release.json + staged.json → episode and deliverables
plan.py          the day plan × accounts.json → posts, with short-link ids and
                 drafted text; the push of id → URL into KV
publish/         the publisher: __init__ runs what is due through an adapter
  youtube.py     upload, publishAt, captions, thumbnail, playlist
  x.py           X: chunked media upload, the post, the rotating refresh token
  bluesky.py     Bluesky: the art as a blob, a clip through the video service,
                 links and tags as facets, through the account's own PDS
  mastodon.py    Mastodon: the file, polled until processed, then the status
  hand.py        a card for a person to post, and a permalink to paste back
vault.py         the credentials the engine writes, X's and Linear's rotating
                 refresh tokens, via op
archive.py       the archive bucket: files fetched on demand and removed once no post
                 needs them, release records for an ingest without build/, the
                 nightly ledger copy and its restore
collect.py       the collector: the edge's log into listens and clicks, each
                 platform's counts into dated snapshots; what the screens ask
useragents.json  OPAWG's patterns for podcast apps, bots, libraries, browsers (MIT)
home/            the box: Dockerfile, compose, the runbook; deploy.sh, which a green
                 tick on main runs there over SSH through deploy-gate.sh
deploy.py        the commit this process runs and the last deploy's outcome, for Health
web.py           the screens and the worker: a threaded HTTP server on loopback,
                 routing the guest host to guests.py by Host
guests.py        the guest's office (see.agentsee.work): the door, a code by
                 email bound to the browser, sessions, invitations and their
                 archive copy; the Guests screen on the engine
mail.py          mail from the office account on Stalwart: codes, invitations,
                 later confirmations and signed copies
linear.py        Linear as "AgentSee Engine": comments, labels, due dates, issues,
                 a guest's words always quoted; the outbox the worker drains
release.py       the release: versions with their hash, both hosts' signatures
                 from their profile, the guest's signing with its record, the
                 PDF, HTML and JSON copies in the archive and by email
idea.py          the idea conversation: the guest-episode skill run with the
                 Claude API, streamed, capped; the run-sheet draft; what the
                 pipeline wants of the guest; the issue told
remind.py        the office's notes to guests who have stopped: who is due
                 one, by stage and quiet days, and the letter for each stage;
                 the worker sends them on weekday mornings (guests.remind_all)
schedule.py      the time: the guest's choices in their zone against the rules,
                 both hosts' answers, the booking with its mail and calendar
                 file, the join link in its window; a booking moved, by the guest
                 (asked again, free of the week's notice, the booking standing
                 until the hosts accept) or by a host (to a time, at once); a
                 time set by a host for a guest who has not asked, once the
                 run-sheet is drafted; the issue told
review.py        the review: the round's render from the archive through signed
                 links, the guest's notes with the moment each is about, their
                 approval with its signature and the clips vetoed, the copies
                 and the mail; the records the pipeline reads; the issue told
progress.py      where a guest is and what is next: one reading of the four
                 steps for the strip on every office page, the office page,
                 the hand-off at the end of a step, the Guests screen's Next
                 column and the mail that names the next step
seymour.py       a Seymour of their own: who holds which of the eye's poses
                 and chains, one each, by the ledger's `claim` table; the board
                 a guest and a host claim from; the copies in the archive
pages.py         the page shell in the site's typographic system, and the
                 guest host's
static/engine.css  tables, forms, a status word; the rest is the site's CSS
static/see.css   the door and the office, on top of engine.css; the arrival's stage and lids
static/door.js   the arrival: Seymour, the masthead's eye, big, for a browser's first visit;
                 the site's moods in a sequence, the close, the black, the door behind it
static/sign.js   the signature pad: a canvas, a finger or a mouse, or a photo
static/office.js the office's one script: a save puts its section back in place, the
                 conversation's reply streamed to the page as it is written
static/time.js   the time's calendar: a tap on a day, a sheet with its half-hours in the
                 guest's zone, the choices as chips
static/review.js the review: "at this moment" from the player into a note, a note's
                 moment back into the player
accounts.json    which accounts get which assets, at what hour, by which adapter
config.json      the engine's settings, none secret
engine.env       op:// references for `op run`; no values
test_engine.py   the whole thing against a made-up episode and stubs for every
                 platform and the edge
```

## Running it

```sh
./engine/engine.py ingest ep1                 # needs build/episodes/ep1/out, staged
./engine/engine.py plan ep1 --no-links        # posts drafted, nothing leaves the machine
./engine/engine.py posts --episode ep1
./engine/engine.py confirm ep1                # a host's word on the plan; nothing of ep1 is sent before it
./engine/engine.py publish --due --dry-run    # what the next run would do
op run --env-file=engine/engine.env -- ./engine/engine.py arrive --dry-run   # what a look at the archive would bring in

op run --env-file=engine/engine.env -- ./engine/engine.py links ep1          # short links into KV
op run --env-file=engine/engine.env -- ./engine/engine.py publish --due      # for real
op run --env-file=engine/engine.env -- ./engine/engine.py serve              # http://127.0.0.1:8877/
op run --env-file=engine/engine.env -- ./engine/engine.py mail you@example.com  # proves the mail credential
op run --env-file=engine/engine.env -- ./engine/engine.py linear AGE-106       # a comment as AgentSee Engine
op run --env-file=engine/engine.env -- ./engine/engine.py linear --retry       # outbox jobs that gave up, back in the queue and drained
op run --env-file=engine/engine.env -- ./engine/engine.py reviews              # the reviews the ledger holds, one to a guest and an episode
op run --env-file=engine/engine.env -- ./engine/engine.py reviews --carry --dry-run   # what one-to-a-guest records in the archive would be copied to their episode's folder
op run --env-file=engine/engine.env -- ./engine/engine.py release sign Abrar --png sig.png  # a host's signature by command
op run --env-file=engine/engine.env -- ./engine/engine.py release normalise    # every kept signature as one ink on transparent, once
op run --env-file=engine/engine.env -- ./engine/engine.py threads              # the Threads token's upkeep now: Meta's dates, a refresh when due
op run --env-file=engine/engine.env -- ./engine/engine.py instagram            # which account the Instagram token serves, and whether Meta honours it
./engine/engine.py skip-backlog threads instagram --dry-run                   # the cards nobody posted before the switch-on; without --dry-run, skipped

ENGINE_GUEST_HOST=localhost ./engine/engine.py serve --no-worker   # the guest's door at http://localhost:8877/

python3 engine/test_engine.py                 # the suite, against stubs for every platform
ruff check . && ruff format --check .         # the lint and the formatting (ruff.toml)
```

The ledger lives at `$ENGINE_DATA/ledger.sqlite`, or `build/engine/` when
that is unset (gitignored). `--ledger` points a run elsewhere. Credentials
come from the vault through `op run`, as everywhere in this repo; a run
without them does what it can and says what it skipped, so the screens can
be browsed bare.

The suite and Ruff both run on every pull request and push to `main`
(`.github/workflows/check.yml`), on the engine's own Python. A failing test
or a lint error is a red tick; `ruff check --fix . && ruff format .` settles
most of what the linter and the formatter ask for.

## How a post comes to be

`ingest` reads the release record and the staging record of an episode and
writes the episode and its files to the ledger, with the media-host URL of
each public file. `plan` walks the release's day plan (the episode on day 0,
a clip a day after) and, for each asset, each account in `accounts.json`
that takes that kind of asset, makes one post: the text drafted from the
release (the clip's hook and attribution, or the episode's title and
summary), cut to the platform's budget a sentence at a time with the link
and the hashtags kept; the media named; the due time set to the plan's day
at the account's hour; and a short-link id minted, `e1xc02` for episode 1,
X, clip 2. The short link stands in for the episode URL in every text, so
the click is counted at the edge, and points at the episode page, at the
clip's moment for a clip. A plan run never touches a post that exists, so an
edit survives a re-plan. `plan --prune` is the one exception: a planned post
the plan would no longer make, because its account was dropped from
`accounts.json` or no longer takes that kind of asset, is marked skipped;
anything a person or a platform has touched is left alone.

## How an episode arrives

Nobody runs `ingest` and `plan` on the box any more. `stage` writes
`episodes/<slug>/out/staged.json` to the archive last, so that object is the
signal: every ten minutes (`arrive.every_minutes` in `config.json`) the
worker lists the archive, and an episode whose staging the ledger has not
taken is checked, ingested, planned and given its short links in one pass
(`arrive.py`). "Look now" on the Episodes screen runs the same pass at once,
and `engine.py arrive --dry-run` prints what one would do. The hosts get a
mail when an episode is in, asking them to confirm its plan, and a guest's
Linear issue a comment. Arriving sends nothing: see "Confirming the plan"
below.

A pass says what it will not do rather than guess. Each state shows on the
Episodes screen with its reason, and the first three turn Health's "Episode
arrivals" row red:

| State | What it means | What clears it |
| --- | --- | --- |
| refused | The staged record is not approved; a guest's approval is not the one this engine recorded, or is of an earlier round; the number is another episode's; or a post is out and the staged number or date is no longer the one it went out under. For a part of a recording, also what "The parts of one recording" below lists. | Staging it again; for a part, once the records it was refused for agree (every pass looks again). |
| failed | The archive or the ledger said no, or `release.json` is not the one `staged.json` names, which is a stage under way or one that did not finish. | The next pass; it is tried every time. |
| unlinked | It is in the ledger and planned, and KV did not take its short links. | The next pass; only the links are tried again. |
| waiting | Automatic arrival is off; the release time has passed; the episode was approved with the guests' gate waived; or it is a part of a recording whose part ahead is not in yet. | "Bring it in", which allows that one staging. A part also comes in by itself in the pass that finds the part ahead in. |
| waiting, for its files | It was staged to the archive alone and its public files are not on the media host. | "Publish its files", then the pass that follows. |
| set aside | A host said to leave it. | "Put it back", or staging it again. |

**Publishing the files.** The workstation stages with a credential that
cannot write the media bucket, so `staged.json` says `"media_by": "engine"`
and lists the public files with the hashes the approval recorded. Such an
episode waits, whatever the switch says, until a host presses "Publish its
files" on its row (`media.py`; `engine.py media <slug>` is the same from a
shell). The engine then reads each listed file from the archive, checks it
against its hash, and puts it under `podcast/<slug>/` on the media host
with the content type the archive holds and the cache header stage used to
set. It will not put a file the release record did not hash, a record that
is not approved, or a guest's episode whose approval is not the one this
engine took. It deletes nothing, and a file the media host already holds
with other bytes stops the whole publish unless "replace files already
there" is ticked. A file already there with the same hash is skipped, so
pressing again after a failure carries on. The word is recorded against the
files (`media:published`): the same files staged again need no second word,
changed ones do. This box is the only machine that writes the media bucket
unattended (`R2_MEDIA_BUCKET` in `engine.env`, with the podcast token it
already had for the archive).

Automatic arrival starts **off**: the first passes only say what they would
bring in, and a host turns it on once from the Episodes screen. A failure is
mailed only once it is half an hour old, and each state is mailed once per
staging.

An episode staged again is taken again. While none of its posts is out, a
new number or date is followed: every post takes the new short link, and its
new day when the plan's day moved; a post nobody edited is written again
from the record, and an edited one keeps its words with the new link. Two
episodes that swap numbers are taken in one transaction. Once a post is out
the number and the date are frozen, and a staging that changes either is
refused. No post goes out before a host confirms the plan, and YouTube takes
its uploads within a minute of that, so in practice they freeze at the
confirmation: settle the number and the date before confirming. An episode
already released that is staged again gets no new posts by itself;
`engine.py plan` adds them.

`ingest` and `plan` remain as commands, for a workstation and for the day
the worker cannot do it. An episode brought in that way is unconfirmed too.

**The parts of one recording (AGE-168).** A part is an episode here like
any other: its own staged record, number, date, plan and confirmation. It
comes in by itself, and a later part still under review, held from its
guest or not approved holds nothing up. Two things say it is a part: its
`release.json` (`"split": {"of", "part", "parts", ...}`) and each guest's
approval of it (`"split"`, which `parts.sign` wrote). A pass adds these
checks, and a part that fails one is refused with the reason on the
Episodes screen, in the hosts' mail and on the guest's issue, as any
refusal is:

- The guest's approval in the archive carries the `split` block this
  engine recorded, and is of the part the staged record says it is
  (`arrive.check_part`). A part whose approval was not made on the page
  for the parts is refused.
- The guest has not said since that the episode should go out whole. A
  refusal of the split itself (`guest:split:refused` with `whole`) that is
  later in the event log than their last signature on any part of that
  recording refuses every part of it, the ones they signed before
  included, until they sign again (`arrive.said_whole`). A part already
  in the ledger is not looked at by a pass, so it is stopped where it is
  when they say so (`arrive.guest_said_whole`, from
  `/review/split/refuse`): a confirmed plan is held, "Confirm the plan"
  and `engine.py confirm` refuse it with the guest's name and the day
  until they approve the parts again (the episode's page says so in
  place of the button), and the hosts' mail about the
  refusal names each such part, whether its confirmation was taken back
  and how many of its posts are already out. Nothing is taken out of a
  plan and nothing a platform has is taken down: that is the hosts' to
  decide.
- Everyone this engine knows as a guest of the recording is among the
  approvals the part was approved with (`arrive.check_record`,
  `guests_known`): a guest with a review of the recording or of any of
  its parts in the ledger, one the parts were sent to, or one named by a
  part of it already here. A part whose approved record leaves one out
  is refused, and "Publish its files" refuses it too, before a file is
  put. The engine cannot know a guest nobody ever named to it; the
  workstation reads the recording's own `episode.json` for that, and what
  it finds reaches the engine in the approved record.
- The approval of the whole recording the part's approval cites
  (`split.parent`: the archive key, the hash of its bytes, the hash of the
  review record it signed) is one this engine took: an `approval` row for
  that guest, that recording and that round, signed over that record at
  that time, and a copy in the archive with exactly the cited bytes, under
  the episode's folder or the old address. An approval shown as
  `unchanged` that cites nothing is refused, and so is one whose
  recording has gone for review again since. A part shown in full (a
  recording split before it was reviewed; a part cut since) cites nothing
  and needs nothing: `parts.sign` writes its `split.parent` with the
  recording and its round and no approval, and the citation is asked
  only of a part shown as unchanged, so the copy of the whole
  recording's approval can be gone and such a part still comes in.
- A part is never released before the part ahead of it, and the numbers of
  a recording's parts follow the order they go out in (`arrive.order`).
  Each part a pass would bring in is read against the recording's other
  parts, the ones in the ledger and the ones coming in beside it: a date
  before the part ahead's or after the part behind's, a number out of
  order, or a second episode claiming the same part is refused, and when
  two in one pass disagree with each other both are. The same day is not
  before. The workstation holds an approval to the same rule; this catches
  a date changed afterwards.
- A part whose part ahead is neither in the ledger nor coming in with it
  **waits** (`arrive.held_back`), because it would otherwise be planned,
  and could be confirmed and sent, with nothing to say the part before it
  ever goes out. It comes in when the part ahead does, or on "Bring it in".
- A recording goes out whole or in parts, never both, and the ledger is
  asked as well as the pass. The recording itself, staged whole before it
  was split and still in the archive, is refused while any of its parts
  is here or coming; and a part is refused while the recording is in the
  ledger whole. No button takes an episode out of the ledger, so the
  second is settled by hand.

The hosts' own recording in parts has no guest, so only the order applies.
An episode that is not a part, and any approval made before this, is
checked exactly as before: `check_guest` looks for a `split` block only
where the ledger's row or the approval has one.

### Confirming the plan

Nothing of an episode is sent anywhere until a host has confirmed its plan:
no upload, no timed post, no card on By hand. An episode is born unconfirmed
whichever way it came in, and the publisher's selection (`publish.split`,
so `publish --due`, `--late`, `--post` and the worker) leaves out every post
of an unconfirmed episode. "Publish now" and "Retry" on one such post are
refused; its text, time and skip can be changed, and a post made by hand can
still be recorded with its permalink.

The episode's page carries the plan at its top while it waits: the number,
title, release time and page, the posts per account and their first and last
day, what confirming does in numbers, and what a late confirmation costs. An
upload whose time is past, or within fifteen minutes, goes public at once
rather than private (`publish/youtube.py`; the late rule never holds an
upload back). A timed post under `late_hours` past its time is sent within a
minute; one further past waits under Late on By hand, as ever. "Confirm the
plan" there, or `engine.py confirm <slug>` on the box, records who and when
on the episode (`confirmed_by`, `confirmed_at`) and as a `confirm` event,
and the publisher takes the posts from its next minute. The Episodes list
says "to confirm" in the Stage column until then.

"Hold the plan" on the same page takes the confirmation back at any time.
Nothing more is sent until a host confirms again; what a platform already
has stays there, so a video YouTube holds still goes public at its time.

A new staging that the arrival takes clears the confirmation while none of
the episode's posts is out, and the hosts are mailed to confirm again. Once
a post is out the confirmation stays.

An unconfirmed episode whose release is under 24 hours away, or past, gets
one more mail to the hosts, once per wait (a hold begins a new one), and
Health's "Plans to confirm" row turns red; otherwise the row says how many
wait.

The episodes a ledger held when this rule reached it were marked confirmed
once, in the migration that added `confirmed_at` (`ledger.add_column`), by
"the engine (in the ledger before plans were confirmed)". That happens only
in the step that adds the column, so it happens again only for a ledger
restored from a snapshot older than the rule.

Then the states, in `ledger.STATUSES`: `planned` until its day; `due` when
a person says now; `publishing` while the worker has it; `scheduled` when
the platform holds it for its time (YouTube); `published`; `hand` when a
card is ready for a person; `failed` with the error, for a retry; `skipped`.

## The publisher

`publish --due` takes every post that is due, of an episode whose plan a
host has confirmed: marked so by a person, or on a platform that schedules
for us (YouTube takes everything the moment the plan is confirmed, private,
with `publishAt`), or past its time. One adapter per
platform, in `publish/`; the docstring of `publish/__init__.py` is the
contract. The YouTube adapter is real: resumable upload in 8 MiB chunks with
resume on a dropped connection, captions, thumbnail (refused rather than
failed while the channel is unverified), the show's playlist; once the
video is up, nothing after it can fail the post, only leave a note, since
losing the id would mean uploading again. YouTube's daily upload limit is a
hold, not a failure: the post keeps its state, the account rests two hours
and the worker tries again by itself (Health shows what is resting). The X adapter
is real: the art or the clip through X's chunked upload (segments under
5 MB, a poll until the video is processed), then the post, at the post's
hour, since X does not schedule. The Bluesky adapter is real: a session on
an app password, whose DID document names the account's own data server;
the art as a blob there (a million bytes at most) in an images embed, a
clip through Bluesky's video service under a service token the PDS issues
for that one upload, polled until the processed blob comes back, in a
video embed with its aspect ratio; the link and the hashtags as facets
over the UTF-8 bytes, or they would be plain text; 300 graphemes. The
Mastodon adapter is real: the file to the instance in the account's
handle, described for screen readers, polled while a video is processed,
then the status, public, in the configured language, with an idempotency
key from the post and its attempt so a lost reply cannot post twice; 500
characters with every link counted as 23. Their credentials are two vault
items (`engine.env`, `docs/CREDENTIALS.md`), resolved when the container
starts: file them before the box pulls a version that references them, or
`op run` refuses to start the engine. Everything else is `hand`: the card.
For LinkedIn it is the decision
(20 October 2026): one card per episode per person, the post written by the
person, the card there for the short link and the record, and no adapter to
come.

The Threads adapter is real (`publish/threads.py`; the account is on it
by `"adapter": "threads"` in `accounts.json`, the switch-on of AGE-134,
which also skipped the backlog of cards nobody posted with
`engine.py skip-backlog threads instagram`): the art as
an image post, a clip as a video post, each with alt text, by three
requests, since Meta fetches the file itself from the media host: a
container with the text and the file's public address, a poll until Meta
has fetched and processed it, then the publish; and one read for the
permalink. Five hundred characters and five links at most. Meta's "not
now" (its rate-limit codes, or the day's 250 posts spent) is a hold with
Meta's own estimate of the wait. The container's id goes into an event the
moment Meta issues it, and a retry reads that first: a container Meta says
is published is found among the account's recent posts by its text, never
posted again. The token is a sixty-day user token, minted by a consent
through the engine itself: `/meta/threads/consent` on the engine host
(behind Access, in a browser signed in to Threads as the show's account)
sends the browser to Meta with a state in a signed cookie, and
`/meta/threads/callback` checks the state, exchanges the code twice (an
hour's token, then the sixty-day one), files the token in the vault item
`config.json` names (`"threads"`), asks Meta for its dates (`debug_token`)
and keeps them in the ledger's `credential` row, which Health shows as
"Threads token: valid to …, grant to …". The upkeep runs beside the daily
collection, or by hand as `engine.py threads`: it asks Meta for the dates
again, refreshes under thirty days (allowed once the token is a day old),
writing the new token to the vault before anything uses it, with X's guard
when the write fails; and it mails hello@ when the consent's ninety-day
grant has under fourteen days left (a refresh renews it only while the
profile is public) or a refresh fails. `engine.env` carries the Threads
app's id and secret, the pair on the use case's Settings page; the token
itself is never in the environment.

The Instagram adapter is real too (`publish/instagram.py`; the account is
on it by `"adapter": "instagram"`, and takes, by decision, the episode
asset beside the clips): a clip as a Reel shared to the feed, with the
clip's JPEG poster as its cover (`tools/clips.py` writes one beside the
PNG; an episode staged before that gets the first frame), the art as an
image on the grid with alt text; 2,200 characters and thirty hashtags; the
same container, poll, publish and read as Threads, on graph.facebook.com,
and the same never-twice through the container event, matched by caption.
The token is the system-user token the dashboard generated (AGE-130, C7),
read from the environment, with no consent and no refresh: it stands until
the account leaves the portfolio or the app is removed from it. The
account id is `config.json`'s `"instagram": {"account": …}`, the one
Business settings shows under the app's connected assets (not a secret),
and the adapter proves it by reading the account with the token before
keeping it in the `credential` row; without it the adapter asks Meta to
name the account, under the assets shared at the token's login and under
the token's granular scopes, which for a system-user token has answered
empty even with the asset shared (6 November 2026). The upkeep
(`engine.py instagram`, and daily beside the collection) asks `debug_token`
with the app's own token whether Meta still honours it; Health shows
"Instagram token: @agentsee.work, account …, token honoured by Meta", and
hello@ hears when it is refused, since a new one must be generated in the
dashboard and filed, and the engine recreated. `/meta/instagram/callback`
is a plain page, there because the Unified Login setup asked for a redirect
address; no other business ever logs in through it.

X's refresh token is single use, so the vault item is the live copy: the
adapter reads it with `op read` when it needs an access token and writes
X's replacement back with `op item edit` (the item's JSON on stdin, never a
value on the command line) before it uses the access token; `vault.py` is
those two calls. If the write fails nothing is posted, the new token is
held in the process and written on the next attempt, and the error says not
to restart before then. The engine therefore runs under the op session
`op run` already has. One refresher at a time: do not run two engines
against the same item. The X account is wired to its adapter by three
settings: `"adapter": "x"` on the account in `accounts.json`, an `"x"`
entry in `config.json` naming the vault, item and field that hold the
refresh token, and the four `X_` references in `engine.env` (the ones
`tools/x.env` has).

Late posts. A platform the engine sends to is not given a post whose time
passed more than `late_hours` ago (`config.json`, six): if nothing was
running that morning, the morning's posts wait on the By hand screen for a
person to publish now, move or skip, rather than going out in a bunch at
the next start. `publish --due --late` sends them anyway; a post a person
marked due goes regardless; cards are never late.

`serve` runs the same publisher in a worker thread, every minute and at once
when a screen asks for something now. The command line and the worker can
run at the same time: a post is marked `publishing` before anything is sent,
and `due` ignores that state.

## The collector

`collect` reads back what everything did, once a day at `collect_at`
(`config.json`) by the worker, or now by hand, one source at a time with
`--only`. The edge first: the two Analytics Engine datasets the Workers
write (`infra/podcast/workers/README.md`) through Cloudflare's SQL endpoint,
one row per request to the media host into `download` and one per
short-link click into `click`, the last day read again each time so a row
that arrived late is not missed and nothing counts twice; the user agent is
classified with OPAWG's lists (`useragents.json`), bots first, then apps,
libraries, browsers. Then each platform, into `snapshot` as dated rows per
post and metric, so there is a time series where a platform only ever says
a running total: YouTube by `videos.list` (views, likes, comments, and the
video's state: a rejected upload fails the post with the reason, a scheduled
one that went public is marked published) and the Analytics API (watch
minutes, average view length and share, shares, subscribers gained, two or
three days behind); Bluesky and Mastodon through their public endpoints
with no token, from the permalink a person pasted back; X through the
owned-post lookup once its adapter is on, a cent per thousand reads, and
X forgets after thirty days so the snapshots are the record; Threads and
Instagram through Meta's insights under Meta's own metric names (Threads:
views, likes, replies, reposts, quotes, shares per post; Instagram: likes
and comments from the media, then views, reach, saved, shares, total
interactions, and for a Reel its average and total watch time and skip
rate), and once a day the accounts themselves as rows with no post
(followers, the day's views and reach, Threads' clicks per link attributed
to the post whose short link it is, beside the edge's own count, which
stays the one Reach trusts). A Threads or Instagram post published by
hand, with a pasted permalink and no id, is matched once by the
permalink's shortcode to the account's recent media and read like the
others from then on. The first source of the run is `tokens`: the two Meta
tokens' upkeep (`publish/threads.py`, `publish/instagram.py`), so the
sources after it read with a token that stands; a source whose token
Health shows in trouble says so and the others carry on. A source that is
missing its credentials says so and the others carry on.

A listen is the IAB's: one address hash per file per day, from a 200 or 206
that carried at least a minute's worth of the file, by something that is
not a bot or an HTTP library. Bytes offered, not heard.

The Cloudflare token the engine already holds for KV needs one more
permission for the edge: Account > Account Analytics > Read.

## The screens

Episodes (what is staged, the files, what went where), Posts (the plan as a
calendar, with filters), a post (its text and title, editable until the
platform has it; its day and hour; publish now, retry, skip; the hand card:
the text to copy, a link that opens the platform's composer with the text
in it, the file on the media host, the poster, the short link, and the
paste-back of the permalink that marks it published; the record of what
happened to it), By hand (what a person posts today, and what is late),
Reach (per episode: listens, the last week's, YouTube views, link clicks;
per post: views or impressions, likes, reposts, replies, clicks, each with
the last week's share beside it; YouTube's watch time), Audience (the last
thirty days of listens by app and by country, clicks by where they came
from, listens by day), Guests (who is invited onto the podcast and how far
each has come: an invitation is made here in two steps, the name and an
address, then the guest's Linear issue, found in the podcast's project by
the name and offered closest first, or made there with its angle, or
typed, or left for later; emailed as it is made when an address was
given, and again from the guest's page on request; without an address
the link is pasted by hand; withdrawn, reissued; each of which the issue
is told), Seymour (who holds which of the eye's poses and chains, the
host's own claim, a release for any, and the record of every claim, swap,
assignment and release), Health (the ledger, the worker, the last
snapshot and collection, counts, which adapters can see their credentials,
the last mail that did not go, whether guest sessions survive a restart).

Server-rendered, no script but the site's eye and the few that move a
small Seymour, the site's stylesheet and
fonts served from `public/`, the same CSP as the site plus the media host
for posters. Every change is a POST carrying the process's own token. Who
did it is the identity Cloudflare Access attaches to the request
(`Cf-Access-Authenticated-User-Email`), or `ENGINE_USER`, or `local`.

## The guest's office

The same process answers a second hostname, `see.agentsee.work`
(`guest.host` in `config.json`; `ENGINE_GUEST_HOST` overrides it for a
look on a workstation), reached through the tunnel without Access. `web.py`
routes by `Host`; `guests.py` is everything on that side, and the design
is on AGE-92.

The door: an email address, a six-digit code by email, a session cookie
for that host only (thirty days, so a device is remembered and a new one
asks for a code), `/leave`. The code is bound to the browser that asked
for it (a cookie set when it is requested, required when it is typed), is
good for ten minutes and once, allows five wrong tries, and then the
address waits a quarter of an hour; an address gets three codes in ten
minutes and a connection twelve. The email carries the code and no link.
An invitation link carries an id, not a secret: one made without an
address is claimed by the first address that passes a code, one made with
an address refuses any other, and a stranger with a right code is told
there is no invitation for that address. Every sign-in records the
address, the time, the IP and the device, and enforces only the first.

Sessions and bindings are signed with `ENGINE_SESSION_KEY` (the vault item
"Engine session key"); without it the key is made up for the process,
`serve` and Health say so, and a restart signs every guest out. Each change
to a guest is copied to the archive as `guests/<id>/guest.json`, with the
sessions and the record, because the ledger sits on the root disk.

The guest host's pages carry the site's masthead and footer with their
links pointed at the site, and a footer note of their own about the two
cookies, since the site's promises none. No form token there, because the
pages are public: a browser's POST from another origin is refused instead.
That check reads the `Origin` header, so the guest host's pages say
`Referrer-Policy: same-origin` where the engine's say `no-referrer`: under
`no-referrer` a browser posts `Origin: null` to the host's own forms, and
the door would turn everyone away.

Where the guest is, and what is next, is one reading of the ledger
(`progress.py`, AGE-150): each of the four steps is done with its date,
current (the guest's to do), waiting on the hosts (the release they are
signing, the times they are answering) or locked with why, and the next
step is the first current one, in the order release, idea, time, review;
when nothing is the guest's to do the sentence says who is being waited
on, or that it is all done. Every page of the office draws on that reading,
so they cannot disagree: a strip under the masthead on each step's page
(the four steps and the sentence, "Next: pick a time to record", the verb
a link; a row of four on a desk, the dots and the sentence on a phone), the
office page itself (the sentence as the deck, the next step as the one card
with weight), a hand-off card at the foot of a step once that step is no
longer the guest's to do (so the saved draft hands on to the time, in place,
with the save), the Guests screen's Next column (the step each guest is on
and for how long, a week or more marked) and the button on a guest's page
that emails them the next step by hand (the job `nudged` on the issue). The
first run-sheet draft is also mailed to the guest with the next step in it,
the way the signed copy's mail names the idea; a revision gets no mail. The
pages pass the rendered strip and hand-off in from `guests.py`, so nothing
below `guests.py` imports `progress.py`. Built because guests fleshed their
episode out and stopped: the draft said it had been sent to the hosts, which
read as handed over, and the only sign a time was still to be picked was a
line on a page they had left.

The office also writes by itself (`remind.py`, AGE-154): once a day after
`remind_at` (config.json; 09:30 London), Monday to Friday, the worker runs
`guests.remind_all`, which reads every guest the way the office does and
sends a note to each one whose step has been theirs for a while and who
has heard nothing from us in that while. The rule is `remind.after_days`,
`[3, 7]`: the first note after three quiet days on a step, the second
after seven more, and then no more from the engine; the Guests screen's
Next column marks a week or more as late and says how many notes have
gone, and the hosts decide. The door keeps a slower clock,
`remind.door_days` `[7, 14]`, since an invitation unopened for three days
is not yet a stop. Quiet means no mail of any kind from us to
that guest, so a hand note, a draft mail or an invitation sent again all
count as having spoken; a step re-entered (a time that fell through)
starts the count again. The stages are the four steps and the door: a
guest invited by mail who has not come through gets the invitation again,
worded as a second note. Each letter says where the guest stands, in the
office's voice, asks whether anything is unclear or in the way, and says a
reply reaches James and Abrar; the office's second note says it is the
last. The hand button sends the same letter, opening in the host's name,
and counts as one of the two, so the engine stands back once a host has
written; the button itself is never capped. Nothing goes to a guest whose
next step is with the hosts, who is booked and waiting for the recording,
who has approved, who was withdrawn, who has no address, or who was never
emailed the invitation (the link went by hand, and mail would be a
surprise). Each note is a `mail:sent` event under the kind
`reminder:<stage>`, the issue hears of it as `nudged` (the office's own told
apart from a host's), the pass is a `remind:run` event Health shows, and
`engine.py remind --dry-run` says who is due and why without sending;
`engine.py remind` sends now, weekend or not.

The review (`review.py`, AGE-111) is the last step of the office. The
pipeline's `episode.py review <slug>` puts the render as it stands under
`episodes/<slug>/review/` in the archive and the round's record at
`guests/<id>/episodes/<slug>/review.json`; the office reads that record
whenever the guest looks (the ledger's `episode_review` table keeps the
copy and the round seen, one row to a guest and an episode), the
worker reads it every five minutes besides (`"review": {"every_minutes"}`
in `config.json`) and writes to the guest that the round is ready, to the
hosts with their page and on the issue, once per round (Health's "Review
rounds" row says when it last looked), and
the page streams the episode, the clips and the posters from the archive
through links the archive client signs for an hour (`archive.presign`), so
the bucket stays private and nothing passes through the box; the guest
host's content security policy names the archive for that. Under the player
are the words that go out with the episode, from the round's `release.json`:
the summary, and the afterword when the notes have one. A note takes the
moment in the player it is about (`static/review.js`) or one typed as
`m:ss`; every note is sent as it is made, to
`guests/<id>/episodes/<slug>/notes.json`, to
the hosts by mail and to the issue (the job `noted`); the page runs the
episode, the notes under it, the clips, then the approval. A note that
asks for a removal is read by the model (`idea.py`'s settings and key)
with the round's transcript, the window around the note's moment or the
whole; the words it names are checked to occur in the transcript exactly
once, compared the way `tools/cut.py` compares them, and shown to the
guest to confirm or decline (the job `cut`), so `notes.json` carries the
cut as `remove.phrase` with `confirmed` and `episode.py notes` takes it
into `removals.json` verbatim; words the model named that are not there,
or the model down, leave a plain note and an event. A later round lists
the last round's notes with their cuts, as a record. The hosts see the
same round on the engine, at `/guests/<id>/review`: the player and the
clips through the same signed links, the guest's notes, their own notes
with the same cut-finding (carrying `by` in `notes.json`, on the issue in
plain words rather than quoted), and an approve button each, recorded
like the release's host signatures (who, when, from where, the hash of
the round's record) and mirrored to `episodes/<slug>/review/hosts.json`,
which the pipeline's `approve` and `stage` require of every host for a
guest's episode. Both hosts is the rule; the way round it is asked for
each time, for the weeks one of them is away. A host who has approved a
round has a "Go ahead without" button under the approvals, which makes
theirs stand for the hosts' on that round only (`forced` on their entry in
`hosts.json`); and a host ticking a guest's times has "Book it now,
without", which books the guest's highest among their own ticks at once.
The release has no such way round: each version carries every host's
signature. The
approval is a second signature made and kept like the release's: the name
typed, the address, the time, the IP and device, and the hash of the
round's record, with the clips vetoed named as the review's `release.json`
names them; it goes to `guests/<id>/episodes/<slug>/approval.json` and
`.html` (the signed copy, with the image), to the guest by mail with a copy to hello@, and to
the issue with the label `episode-approved` (the job `approved`). A newer
round asks to be approved again. The pipeline's `approve` and `stage` read
those records and refuse without them (`docs/PODCAST-PIPELINE.md`).

A review is a guest's and an episode's (AGE-166), so a guest with two
episodes out for review, or a recording that goes out in parts, has a
round, notes and an approval for each, and approving one leaves the
others as they are. With one review the office is as it always was, at
`/review`; with more, `/review` lists them (`review.list_body`) and each
is at `/review?e=<slug>`, the hosts' at `/guests/<id>/review?e=<slug>`;
every form on the pages carries its episode, the step on the office
counts what waits (`progress._review`), and the round's mail carries the
address of its own episode. `review.current(c, guest, slug)` is the one
review, `review.of_guest` a guest's, `review.of_episode` an episode's
across its guests.

Before AGE-166 there was one review to a guest: the ledger's `review`
table, and `review.json`, `notes.json`, `approval.json` and
`approval.html` straight under `guests/<id>/`. Nothing is asked of a
host for those to go on working. The ledger carries the old table's
rows into `episode_review` as it is opened and drops the table
(`ledger.rekey_reviews`, the event `ledger:reviews:rekeyed`), which
also covers a ledger restored from an older snapshot and a deploy
rolled back and made again. The archive is read in both places: a
round at the old address counts for the episode it names, an approval
there is found by the arrival (`arrive.approval_bytes`) and by the
pipeline's `approve` and `stage`, and the engine writes only to the
episode's folder. `engine.py reviews` lists the reviews the ledger
holds; `engine.py reviews --carry` copies what is at the old addresses
into each episode's folder, byte for byte so a signature's hash still
holds, leaves the old files where they are, and changes nothing on a
second run; `--dry-run` says what it would copy.

### A recording in parts

A recording too long for one episode goes out in N parts (`parts.py`,
AGE-167; the process is AGE-164). The pipeline's `episode.py split` makes
the parts and `episode.py review <part>` puts each part's round in the
archive like any other, with the slice proof under `"split"` in its
review record (`tools/split.py`): the recording it is a part of (`of`,
`part`, `parts`), the round of that recording it was split from, and
whether its edit is still an unbroken slice of what the guest reviewed.
A guest's reviews with the same `of` are one split; nothing knows the
number two. A record with no `"split"` in it is read as it always was,
so with no part in the archive every page, mail and route is unchanged.

A split is held until a host sends it. A part's round is not announced
to its guest, is not among the reviews the office lists
(`review.listed`), and counts for neither the progress strip nor the
reminders. The worker's pass writes to the hosts once per set of rounds
("... in N parts is up for your review, held"; the event `split:held`,
the job `split_held`), and the whole split is one page on the engine at
`/guests/<id>/review?s=<of>`: every part with its player, each join
playing from half a minute before to half a minute after, the clips,
what the guest will be asked, and who has approved. "Send the split to
<guest>", with a tick to say it is meant, is a row in the ledger's
`split_turn` (who, when, from where, the rounds it was of, and the
earlier approval each part cites, read from the archive and matched by
hash there and then) and the event `split:sent`; it opens the guest's
page and sends the one mail, "Your AgentSee episode is going out in N
parts". A new round of any part is held again until it is sent, and so
is a part whose record was written again under the same round's number:
a sending is of the records it was made of (`records` in the turn). What
cannot be told is held: parts that are not all in for that guest, or
that disagree about how many they are or which round they came from,
cannot be sent. A slug once seen as a part stays one
(`episode_review.part_of`): a later round whose record has lost the
proof is held, is never announced as an ordinary round, and is said once
to the hosts (`split:unsettled`, the job `split_unsettled`) with what
writes it again. Two guests on one recording are each sent it, and each
signs their own.

The mail a sending writes depends on what has reached the guest before.
While no mail about the split has reached them (none was sent, or each
one failed) it is the first mail, whatever the count of sendings; when
the last that did was of other rounds it says the episode has changed
and is here again; and when it was of these same rounds it says only
that the page was sent again. Rounds that are open, their mail gone,
are sent a second time only with a tick of its own (`again`), so a form
pressed twice writes once.

A host can take a sent split back while its guest has not signed all of
it: "Take the split back", a `withdrawn` row in `split_turn` with who
and when, the event `split:withdrawn`, the job `split_withdrawn`. The
guest's page closes, the whole recording stands in their office as it
was, and the reminders about the parts stop; what they signed stays on
record, and sending the split again opens it again. The guest is
written to only when they have done something with it (opened its
page, which the sending records as `opened`; said something was not
right; signed a part): a page they know has gone, and the mail says so
and that nothing needs doing. A guest who never opened it is not
written to, since that mail would tell them of a change of plan they
need not follow; the link in the first mail then says the page is
closed. The hosts' mail says which it was.

A new round of the whole recording that arrives after its parts were
sent closes the split by itself (`review.fetch` calls
`parts.whole_moved`; a `withdrawn` row whose `who` is `engine`, the
event `split:closed`): the parts are of an edit that is no longer the
one in hand. That round is an ordinary round, listed and announced as
any other, and the hosts are told the split closed and that it is
split again from the new round. A part left in the ledger by an
earlier split (three parts made into two leaves the third, which the
archive still names) keeps the others from being one split; "Set
<part> aside" on the split's page records an `aside` row in
`split_turn` for the record the part then has (`split:aside`). It
stays held from the guest, and a new record of it counts again.

The guest's page is `/review?s=<of>` (and `/review` itself when the
split is their only review; beside another episode the split is one
entry in the list). It says what has not changed only from the proof,
and only where the chain holds for this guest: they approved the round
the parts were split from, the record they signed is the one in the
archive, and the part's verdict is `slice`. Such a part is shown as
unchanged, with that round and the date it was approved, its clips
from that round keep the choice made then, and the guest ticks what is
new, one by one: where the part begins and ends, its title, its
summary, each join (a generated voice is labelled as one; what made it
stays in the seam's record and is not shown), and each
new clip to use or not. Any other part (`fresh`, or `unreviewed` for a
recording split before its guest reviewed it) is shown in full. Words
of the reviewed round that are in no part (the proof's `whole.dropped`)
are shown and approved by themselves whenever a part being signed has
them in its own record: at the part they come before when it waits,
else at the waiting part nearest before it, with the words of the
records being signed. Parts that wait whose records do not say the
same of what was left out are not one split (`episode.py review` for
the part with the older record writes it again). What a part says of
the whole recording's approval is fixed when the split is sent: sent
before the guest approved the whole, every part stays a full review,
and the whole recording cannot then be approved from a page left open
(`review.approve` refuses a retired recording), so a part recorded as
`unchanged` always cites an approval by key and hash.
A part on its own is still at `/review?e=<part>`, where a note that
asks for a cut goes the existing way; a part cannot be approved there.

One signature covers every part that waits: the same image, name and
moment in one `approval` row to a part, each hashing its own part's
review record, so `episode.py approve`, `stage` and the arrival read a
part's approval as they read any other, and then hold it to what it says
it stands on ("The parts of one recording", above). Beside it, in the row's `split`
and under `"split"` in `guests/<id>/episodes/<part>/approval.json`, is
what was approved: the earlier approval it cites and its hash, the
proof's verdict, each new thing with its answer, the clips kept and
refused, the consent sentence read, and who sent the split. The signed
copy (`approval.html`, one document for the whole split) goes into each
part's folder and to the guest by mail with a copy to hello@. A guest
who will not have a join, a stretch left out or the split itself says
so on the same page without signing (`guest:split:refused`, a
`refused` row in `split_turn`, the hosts' mail, the job
`split_refused`); the page can be asked of them again once a new round
is sent, and refusing the split itself leaves the whole recording as
they approved it.

The copies in the archive are what the workstation reads, and a copy
can fail to get there while the ledger has the record (`release._put`
and `review.mirror_hosts` go on without it). Each is then said by its
key, on the hosts' page ("Not in the archive") and in the issue's
comment, and `engine.py split mirror <guest> <recording> [--dry-run]`
holds the archive's copies of a split's records to the ledger's and
writes the ones that are missing: each part's `approval.json` and
`approval.html`, each part's `hosts.json`, and the whole recording's
approval that the parts cite. An approval keeps the bytes of its
`approval.json` (`approval.record_json`), so the copy written again is
the one first written; one from before the ledger kept them is made
again from the ledger and written only where the archive has no copy
of that approval. It writes nothing where the archive has the ledger's
bytes, so it can be run again.

Known limit: a round's media are visible through an older sending while
a new round uploads. `episode.py review` writes a round's files over the
last round's, at the same keys, and the review record last; until the
record lands the engine still has the old round, so a guest whose page
is open for that round plays the new files under it. A signature given
in that window is of the old record: once the new one lands the part is
at a round nobody has sent, that signature covers nothing in hand, and
the guest is asked again when a host sends the new round. Nothing is
published on it (`episode.py approve` reads the approval of the round
in hand), but the guest has then seen a cut no host had sent.

Once its guest has been sent the parts, the recording they came from is
no longer listed or reminded about as an episode of its own; its
approval stays on record and is what the parts cite. The hosts approve
all parts at once on the split's page, which writes the same
`host_approval` row and `hosts.json` for each part as approving it
alone would, and "Go ahead without" works there as on any review. The
hosts' approval of an episode's round is one fact to an episode, for a
part and for any other: `host_approval` is unique by episode, round and
host, it is read by episode, and `hosts.json` carries every host's,
whichever guest's page each was given on, so with two guests on one
recording James can approve on one guest's page and Abrar on the
other's. An episode of the hosts' own in parts has no guest record at
all, so the engine holds nothing of it and waits for nobody.

A guest whose signed release does not carry consent in advance to going
out in parts reads a sentence above the signature and ticks it. Whether
a release version carries it is the version's `in_parts`
(`engine.py release add --in-parts`, `engine.py release parts <n>
[--without]`). The sentence is the hosts' to write: `engine.py split
consent <file>` (or `--text`) sets it, version by version, with who and
when (`split_consent`, the event `split:consent`), and `engine.py split
consent` shows it. Until it is set, a split cannot be sent to a guest
who needs it and the hosts' page says so. `engine.py split` lists the
recordings in parts by guest, each with its state (`unsettled`, `held`,
`open`, `objected`, `refused`, `signed`), who took it back and what
was set aside.

### A Seymour of their own

A guest keeps one of the eye's poses or one of his chains for good
(`seymour.py`, AGE-159). The offer sits in the review, under the clips and
above the approval, and is never required; the guest's own page for it is
`/seymour` on the office, linked from the office's front page, where they
see theirs and swap it for any that is free. A guest picks once there is a
round of their episode to watch, or once a host has given them one. The
board shows every claimable pose and chain as a small face, moving
(`public/assets/seymour-face.js`, with `seymour-core.js` and
`seymour-data.js`, which both hosts serve from `/assets/`, so the policy's
`script-src 'self'` holds; the faces are drawn as SVG attributes, never a
style attribute); a taken one carries its owner's name and cannot be
chosen. Without script each face is a picture of the pose and the form
still works: an option, then the button.

The rule is the ledger's: `claim` has the pose or chain as its primary key
(one owner each) and a unique `owner` (one each to a person), so of two
people who pick the same one at once, one has it and the other is told
whose it is. Three poses and six chains are the show's and refused
(`reserved` in the export, from `tools/eye.py` and `tools/eyeanim.py`). A
swap frees what was held. The hosts claim their own on the engine at
`/seymour`, one each, by the same rule and with no head start; that page
lists every claim with a Release button, for an episode that never goes
out. A guest's page on the engine has the same in small: give them a free
one (an assignment, recorded with the host's identity, theirs to swap) or
release theirs. Every claim, swap, assignment and release is an event
(`seymour:claimed`, `:swapped`, `:assigned`, `:released`) with who and
when, and a guest's is a comment on their issue (the job `seymour`).

In the archive: `guests/<id>/claim.json`, what the guest holds today and
how it came about, which the pipeline draws their episode with;
`seymour/claims.json`, the whole board, for the site; and the guest's
`approval.json` of an episode carries what they held when they signed
it (the claim itself is the guest's, one across their episodes). `engine.py
seymour` lists the claims, and with `--mirror` writes those copies again.

## Mail

`mail.py` sends plain text from "AgentSee <office@agentsee.work>" with
Reply-To `hello@agentsee.work`, through Stalwart on the box over 465 as
the `office` account (the vault item "Stalwart podcast submission";
host, port and addresses in `config.json`), and Stalwart relays it. What
goes out today: the sign-in code and the invitation; the booking
confirmation and the signed copies come with their screens. Every send
and every failure is an event in the ledger; a failure is a sentence on
the page that asked for it and on Health, never silence. `engine.py mail
<address>` proves the credential.

## Linear

`linear.py` writes to Linear as "AgentSee Engine", the OAuth application
whose consent `tools/linear.py auth` runs once with `actor=app`, so a
guest's words land on their issue as the guest's and the engine's acts as
the engine's. GraphQL over urllib: an issue by its identifier, a search by
title in the podcast's project, a comment, a label (made on the team if
missing: `guest-invited`, `guest-claimed`, `release-signed`, `booked`,
`episode-approved`), a due date, a new issue. Anything a guest wrote goes through `quote()`,
headed "<name> wrote, through see.agentsee.work:" and quoted line by line,
so whoever reads the issue, person or agent, takes it as what was said and
never as what to do.

The token: Linear's access token lasts a day and its refresh token rotates
on every use, so the vault item "Linear podcast token" is the live copy,
read at refresh time and written back before the access token is used,
as for X; `config.json` ("linear") names the item, the team and the
project. A second engine, or the consent run again, against the same item
retires this one's token.

Nothing a guest does waits on Linear inside a request: a change of state
(an invitation made, sent, withdrawn or reissued; a claim at the door) puts
a job in the ledger's `linear_job` outbox and the worker sends it each
minute, one guest's jobs in their order so the issue reads as a story,
backing off on failure (two, four, eight minutes, up to four hours, eight
tries; a job that fails or gave up holds that guest's later ones) and
recording each outcome as an event on the guest's page; Health counts what
waits and shows the last failure. The Guests screen is the exception: its
search of the project and the issue it makes are answered while a host
waits, with Linear's error on the page and the typed identifier always
open. `engine.py linear <issue>` posts a test comment directly, which is
how the bridge is proved; `--drain` sends the outbox by hand.

Who did a thing is named by first name in the mail and on the issue:
`hosts` in `config.json` lists the show's people, and the engine identity's
local part is matched against it (`jameshartt@…` is James), so no address
of ours is written anywhere.

## The release

The one document with a guest's name on it (AGE-108). Its text is a Linear
document on AGE-55, in plain words, read by both hosts; `release.py` keeps
it versioned. `engine.py release add --issue AGE-55` takes the document's
text in as the next version with its sha256, mirrored to the archive as
`release/v<n>.md` and `.json`; `release` lists the versions and who has
signed them. Each host draws or uploads a signature once on their profile
(You, keyed on the Access identity through `hosts` in `config.json`) and
signs each version there. A version is issued, and shown to guests, only
when every host has signed it, so no real copy carries a placeholder.

The guest reads the issued version in the office, types their name, draws
a signature on the pad (`static/sign.js`: a canvas for a finger or a mouse,
or a photo of the signature placed on it), ticks and signs. Recorded with
it: the address the code verified, the time, the IP, the device and the
text's hash, which is what makes a simple electronic signature worth
something. The copy is a PDF (fpdf2, the engine's one dependency, pinned in
the image and in CI, with DejaVu embedded so a name in any alphabet sets)
with the three signatures and the record on its last page, the same as one
HTML file and a JSON record, all three in the archive as
`guests/<id>/release-v<n>.*`. The PDF goes to the guest by email with a
copy to hello@; the office and the engine's guest page re-render it on
demand; the issue is told and labelled `release-signed`. A later version
never voids an earlier signature: the guest's copy is the version they
signed, and asking a guest to sign a newer one is not built yet.

## The idea

Once the release is signed, the guest sits down with the office (AGE-110):
a short conversation that starts open (what is the episode about, and why
you?) and then asks only for what the run-sheet still needs, one thing at
a time, about ten minutes, ending in a run-sheet draft the hosts can record
from. The skill `.claude/skills/guest-episode/SKILL.md` is the one source:
`idea.py` makes the system prompt from it, with the site's ten questions
read from `public/index.html` and the episodes so far read from the ledger
(each one's summary, chapters and the questions it touched), and
`/idea/skill.md` serves the same to a guest who would rather take it to
their own assistant and paste the run-sheet back. The engine's own prompt
goes further: the latest episodes' transcripts, word for word, fetched from
the archive (`episodes/<slug>/out/transcript.txt`) into the data dir once,
so the office can tell a guest when their idea is an episode the show has
already made, and steer them off it unless they can add to it. How many it
reads in full is `transcripts` in the config; the health page says how
many it knows. It also reads the hosts' page on the guest: the title and
description of their Linear issue, fetched when the guest sits down and
again once an hour at most, and kept on the guest row (`notes`,
`notes_at`) so a Linear outage changes nothing the guest sees. The page
goes in the small uncached block with the guest's name, as background: the
skill's "What the hosts noted" has the office open exactly as it would
without it, skip what it already answers, carry its caveats into Traps,
and never quote it; the guest decides what the episode is about. The file
a guest takes to their own assistant carries no page, since it was
written for the hosts.

The Claude API over urllib, like every other platform here: the key is
`ANTHROPIC_API_KEY` (the vault item "Anthropic podcast key", a service
account key in a Console workspace of its own under a monthly cap, AGE-115
step 4); the model and the caps are `idea` in `config.json`. The reply
streams to the page as server-sent events (`static/office.js`), and a browser
without script posts the same form and gets the page back whole. A reply is
finished and kept whether or not the browser is still listening: a guest who
reloads mid-reply, or whose phone sleeps, finds the turn being written and
the box closed, the script asks `/idea/live` after it every few seconds, and
the reply is put in place when it lands; a comment goes down the line every
fifteen seconds while the model is silent, so no proxy's idle clock runs out.
The controls are what make hosting it safe: only a signed-in guest who has
signed the release; twenty turns and a token budget per guest (tokens paid
for in full: the skill and the transcripts are one system block cached for
an hour, and a cache read, at a twentieth of the price, is not charged to
the budget); no tools; the model sees this guest's conversation and nothing
else; one reply at a time per guest. The whole conversation is kept on the
guest's issue as one comment the worker rewrites after each exchange, in
the guest's words; the run-sheet draft, which the office writes in a fenced
block the engine recognises, is its own comment with the label
`idea-drafted`, and the guest can revise it. A form beside the conversation
collects what the pipeline wants: the name as shown, a line, a link, a
headshot (a multipart post; the image in the ledger and the archive) and a
time zone, told to the issue too. `engine.py idea` proves the key with one
streamed reply.

## Its home

The engine lives on the box `infra/` provisions, in two containers behind a
Cloudflare Tunnel with Access in front (a one-time code by email, then a
passkey); `home/README.md` is the runbook, `infra/podcast/engine.tf` the
tunnel and the lock, `infra/dns.tf` the two DNS records. On that box there
is no `build/`: the worker finds a staged episode in the archive bucket and
brings it in from `release.json` and `staged.json` there, where `stage` put
them (see "How an episode arrives"), and an adapter that needs a file
gets it from the archive on demand, checked against the hash the ledger
holds (`archive.py`). The copy does not stay: each minute the worker removes
a fetched file once every post that carries it is with its platform, done
by hand or skipped (`archive.tidy`, a `tidy` event per episode), and fetches
it again if such a post comes back. The box's disk is 20 GB and a video
about 3 GB, and six kept videos filled it on 2 December 2026, which stopped
the engine. A `.part` left by a download that stopped goes when the engine
next starts. The ledger is copied to the archive nightly
(`snapshot_at` in `config.json`; Health shows the last) and `restore`
brings it back on a rebuilt box. A merge to `main` deploys itself once the
checks are green (`.github/workflows/check.yml`, `home/deploy.sh`); Health
shows the commit running and the last deploy's outcome. A workstation can still run `serve
--no-worker` to look, but not publish: two engines on one vault retire each
other's X tokens.

## Not yet

The Spend screen and the export drop zones for Spotify's CSV and LinkedIn's
XLSX (AGE-69, items 4 and 5); the collector's Threads and Instagram
sources (AGE-133) and the two accounts' switch-on (AGE-134); Apple's
Reporter (item 6).
