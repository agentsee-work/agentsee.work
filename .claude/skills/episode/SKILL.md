---
name: episode
description: Turn a Riverside recording of the AgentSee podcast into the published deliverables (mp3, mp4, captions, chapters, clips) with tools/episode.py. Use when the user has new track downloads from Riverside, asks to assemble, cut, re-render or clip an episode, or asks what state an episode is in.
---

# Producing an episode

Everything is scripted under `tools/`; read `docs/PODCAST-PIPELINE.md` once.
Output goes to `build/episodes/<slug>/` and is never committed.

## Steps

1. **Ingest.** The user downloads each person's tracks from Riverside into
   one folder: under the recording's Tracks, Download → **Aligned video** and
   Download → **Raw audio**, for every person. (The timeline export the
   pipeline used to take is Business-plan only since November 2026; ingest
   still reads a `timeline.zip`.) Then:
   `./tools/episode.py new <slug> <folder> --title "..." --guest <id>`
   with `--guest` once per guest, their id from the engine's Guests screen
   (the hosts' own episodes name none). No `--number`: an episode has no
   number until it is approved, so the render a guest reviews carries none.
   The files begin with the name each person typed at Riverside's door: the
   hosts are recognised from `tools/show.json`, and anyone else takes
   `--names <file prefix>="Full Name"`. Left to right is the show's seats with
   a guest as the focus (in the middle of three, on the right of a host alone);
   `--order` says otherwise. A guest's episode is seated this way from a
   `timeline.zip` too (Riverside's own seating is kept in the manifest as
   `riverside_centre`); the hosts' own keeps the timeline's. In a
   `timeline.zip` the files are named by id, not by person: look at a frame
   of each camera, tell whose it is by the room an earlier episode shows
   them in, and give every one in `--names <id prefix>="Full Name"`.
   One host alone with a guest needs nothing
   more: the two-up and the clips take the two who are on the tracks, the
   title card credits the host who is there, and the notes list only them.
   Read ingest's output: each WAV should be "placed
   by the audio inside its video" with three windows agreeing. A warning that
   a WAV was not found, that its place moves, or that the videos differ in
   length means the offsets are suspect, and nothing downstream is worth
   running until they are right (episode 1 had one voice 1.5 s late). It must
   be the *Aligned* video: a Raw one puts a late joiner at the start.
2. **Run.** `./tools/episode.py run <slug>` does fillers → align (which also merges the
   aligned verbatim words into the transcript) → cut → cards → assemble, with clips alongside
   assemble when `clips.json` exists, then release. Fillers need `build/venv-erm`, align `build/venv-align`
   (GPU torch; falls back to venv-erm's CPU build), and only without erm does the plain
   transcription (`build/venv-transcribe`) run. See the doc for the venvs and their pinned files.
   Run from the top once. Fillers does not give the same words twice, so a re-render starts at
   `--from cut` or later, which keeps them.
3. **Choose the chapters by reading the transcript.** This is a judgement, not
   a rule: read `build/episodes/<slug>/transcript/transcript.txt` end to end,
   decide where each section genuinely begins (the sentence that opens the new
   thought, not the reaction to the last one), and write `chapters.json` with
   the words quoted: `{"title": ..., "at": "<first words of the section>",
   "after": "<last words of the section before>"}`. Quote five or more words
   so the phrase is unique; whatever is said between `after` and `at` (a "nice,
   cool", a handover question) is dropped and the card goes there. The first
   chapter needs only a title; a marker without a card takes `"card": false`.
   `cut.py` refuses a phrase it cannot find or finds twice. Never fall back to
   a time (`t0`): the seam-finder landed cards mid-sentence.
4. **Read the edit before trusting it.** `./tools/cut.py <slug> --show` and
   the transcript. Check the head and tail are the real start and end of the
   show; if not, put `slate_in`/`slate_out` (a spoken phrase) or `start`/`end`
   (seconds) in the `cut` block of `episode.json`, where `cut.py` reads its
   defaults, re-cut, then `episode.py run <slug> --from assemble`. A flag on
   the command line is lost the next time the stage runs; episode 1's slate
   was. Read `align.py`'s ghost list
   (words Whisper wrote into silence) and `fillers.py`'s recovered words; both
   should look right. A "Thank you." the rules let through (one speaker's
   quiet track, over a laugh or a hum, while the other talks) goes in
   `episode.json` as `ghosts` (`{spk, phrase, near}`), then
   `./tools/transcribe.py <slug> --merge-only --from-aligned` drops it.
   A passage said in the wrong place (the clear explanation that only
   comes once someone asks) is moved, not cut: `moves.json`,
   `[{"from": "<its first words>", "to": "<its last words>", "after":
   "<the words it lands after>", "why": ...}]` (or `before`). Read the
   words either side of all three joins, and listen to them.
5. **If the user has review notes** ("remove the 'nice' at the start of section two",
   "the cut after X is odd"): put editorial cuts in `removals.json` (and `keep: true` spans for cuts they did not want), re-cut, and
   if the setting itself is in doubt run `./tools/variants.py <slug>` and point
   them at `out/variants/README.txt` and the mp3s; each variant's `.txt` lists
   its cuts at the time they occur. When they choose, run
   `./tools/variants.py <slug> --choose <tag>`: it records the settings in
   `episode.json` so `cut.py` reproduces that edit, then re-run cut, assemble
   and clips. Episode 0 chose `tightest`.
6. **Check the QC.** `framing` should show each face whole in its panel
   nearly all the time (`whole_after`); look at `./tools/frame.py <slug>
   --sheet` (`mix/framing.png`) when someone sat to one side or moved about,
   and say if a panel still cuts a face. Then `out/qc.json`: every deliverable within 1 LU of -16 LUFS
   and under -1 dBTP, chapters present in the mp3, caption count sane,
   `picture.wrong` empty (assemble stops the run when the video is not the
   picture the edit asks for). Look at `out/contact.png`. Where
   `removals.json` asked for a cut or a keep, the run's `listen` stage
   transcribes the render afresh around each one and prints what the edit
   expects beside what was heard; a CHECK there is a join to listen to
   before anyone else does (`./tools/listen.py <slug>` on its own).
7. **Clips.** `./tools/clips.py <slug> --propose 8`, read the candidates and
   the transcript, choose 3 to 5 passages that stand alone (a claim and a
   reason, ending on a line), write `clips.json`, run `./tools/clips.py <slug>`.
   Look at each clip's poster PNG; the JPEG beside it is the Reel's cover on
   Instagram. A clip's `title` is also the first line of
   its social post; give it a `hook` when the post should open differently.
8. **Write the notes, then release.** Put a `notes` block in `episode.json`,
   from the transcript: `summary` (two or three sentences in the show's
   register: what happened and what was learned, no claims the episode does
   not make), `links` (what was named and deserves one: the site's own issue
   on the subject first, then the tools and services), `guests` if any
   (`name`, `who`, `href`), `questions` (the numbers of the ten questions the
   episode touched; their text is read from the site), and `tags`. When
   someone on the episode sends afterwards what they meant to say and did
   not, it goes in `afterword`: one paragraph, in their name and close to
   their words, which sits under the summary everywhere and on the guest's
   review page, where their approval covers it. Then
   `./tools/release.py <slug>` (`episode.py run` does it last). Read
   `out/notes.md` and `out/youtube.txt` as a listener would; the summary is
   the one piece of writing that reaches every platform, and the user
   approves it. The release warns about anything a platform would reject
   (chapter spacing, lengths, a clip too long for a soundbite); fix the
   cause, not the warning.
   A guest's episode goes to the guest first: `./tools/episode.py review
   <slug>` puts the render in the archive, unnumbered and nowhere public,
   for the office to show them; `./tools/episode.py notes <slug>` brings
   their confirmed cuts back into `removals.json` (re-cut, review again)
   and their name, line and link into `notes.guests`. The office finds the
   words for one cut a note at most, and a guest often lists several changes
   in one note, each with a time ("At 0:48…", "23:14…"): `notes` prints, for
   every such time, where in the recording it is and what was said around
   it, from the edit that round was rendered from (`review` keeps it in
   `rounds/<n>.json`). Write the rest into `removals.json` from that; a word
   a rule took that they want back is a `keep: true` span. It also writes the
   pose or chain of Seymour's the guest has claimed in the office, if they
   have, into `episode.json` as `"seymour"`: the cards, the art, the
   thumbnail and the clips are drawn with it from the next
   `run --from cards`, the eye leaves the title card and each chapter card
   for the top left corner and plays there over the talk (look at one such
   moment in the video before it goes to review), and `approve` takes whatever they hold on the day and
   renders again if it changed. Say which it is when you report the
   episode's state; never set or change it by hand. When the guest has
   approved on the office, and the user says the assets are approved, and
   not before: `./tools/episode.py approve <slug> --release YYYY-MM-DD`,
   which refuses without each guest's approval of the round reviewed and
   each host's on the engine (with one host away, the other approves the
   round on the guest's review page there and presses "Go ahead without",
   which is theirs to press, for that round only), mints
   the episode number (`--number N` when plans changed), redoes the render
   with it and records the approval; then `./tools/episode.py stage <slug>`
   to put the masters and every deliverable in the archive. Nothing is
   public yet: a host presses "Publish its files" on the engine's Episodes
   screen, and the engine copies the public files to the media host. Tell
   the user that step is theirs. (`stage --media` is the old way, from the
   workstation with a person at the screen, for a day the engine is down.)
   `stage.py <slug> --dry-run` shows what would go without credentials.
   Once staged, `./tools/site.py` puts the episode on the site (feed, show
   page, episode page) on or after its release date, and names it with its
   date before then. Commit what it writes only when the user says, because
   the push publishes it.

9. **A recording too long for one episode is split, after its review.**
   `./tools/episode.py split <slug> --at "<first words of the new part>"`,
   one `--at` per dividing point, quoted as a chapter's start is (`--dry-run`
   first: it prints each part's length and chapters and writes nothing). The
   parts are `<slug>-1`, `<slug>-2`, … beside the parent, which keeps its
   folder as the record of what was reviewed and is never staged. A part
   shares the parent's recording and transcript through links, so never
   ingest, transcribe or align one; `./tools/episode.py run <part>` starts at
   the cards. Each part then wants what `status <part>` lists under "to
   write": its own `title`, `thumb`, `notes.summary` and clips (the parent's
   clips are already in its `clips.json`, marked `carried`). Read the proof
   in `status` or `./tools/episode.py split <slug> --check`: "slice" means
   the part is an unbroken run of the round the guest reviewed; "fresh" means
   it has been cut since and goes for a full review round, with the reason.
   A cut a guest asks for in one part goes in that part's `removals.json`,
   then `run <part> --from cut`; the other parts are not touched. A cut in
   the parent itself, or a new review round of it, or a fix merged into its
   transcript, leaves no part a slice: remove the parts and split again.
   What a dividing point dropped (`--check` lists it with its words) is
   allowed, and the guest is shown it; say so when you report. To divide
   somewhere else, remove the part folders and split again; once a part has
   been reviewed or approved, ask first.
   What closes one part and opens the next is a **seam**, made elsewhere
   (Seymour's line in a generated voice with its animation, or a host's
   recording) and laid in with `./tools/episode.py seam <part> --at
   start|end --audio <wav> [--video <mp4>] --words "<what is said>" [--cues
   <timed words>] [--generated --voice "<what made it>"]`: at the end of
   every part but the last, at the start of every part but the first. The
   words are what the guest is shown and approves, so they are the approved
   line exactly; `--generated` is never left off a generated voice, because
   the notes tell listeners from it. Then `run <part> --from assemble`, and
   check the seam as you would anything else: in `out/qc.json` under `seams`,
   `off` within 1 LU of the dialogue and `picture.wrong` empty; the words in
   `captions.srt` and `transcript.txt` under the speaker's name at the right
   time; a frame from inside it; and listen to the join either side. `seam
   <part>` lists what is laid, `--remove start|end` takes one out, and
   `split --check` must still say "slice" with the seam listed as an
   addition.
   **Approving and staging the parts** is the user's word, part by part,
   as for any episode, and never the parent: `review`, `approve` and `stage`
   refuse an episode that has parts and name them. `./tools/episode.py
   approve <slug> --release YYYY-MM-DD` on the parent is how to see the
   dates: it records nothing and prints that date for the first part and a
   week more for each after it, with the command for each; show the user
   that before approving anything. Then `approve <part> --release
   YYYY-MM-DD` for each part in order (a part has no default date, is never
   dated before the part ahead of it, and may be approved weeks after the
   others, taking whatever number is next then), and `stage <part>` for
   each. Both work the proof out again and refuse a part that is no longer
   what was signed (a cut since, the parent cut or reviewed again, a seam
   where none is allowed) or whose guest's approval of the whole recording
   is not the one cited; fix the cause, `review <part>` and ask again, and
   do not reach for `--despite-guests` unless the user says so. The first
   part staged carries the recording to the archive, once, under the
   parent's slug. A recording with no guest, and one split before its guest
   ever reviewed it, go the same way: the proof says "unreviewed", the
   parts are reviewed in full where there is a guest, and nothing is
   carried. A part's guests are the recording's too: one that names no
   guest while the recording has one is refused until the guest is named
   in the part's episode.json and has reviewed it. After a guest signs a
   new round of an approved episode, `stage` refuses ("approve again") and
   `approve` again is the answer. To go back to one episode,
   `./tools/episode.py split <slug> --undo`: it is refused while a part is
   approved, staged or with a guest, says what to do first, and removes no
   folder. Ask the user before running it.

10. **Report** what was rendered, the measured numbers, the release's
   warnings, and anything the transcript suggests should be re-cut. Do not
   publish anything.

## Rules

- Never edit files under `build/episodes/*/source/`; they are the masters.
- Re-render from the data (edl.json, clips.json) rather than hand-editing media.
- Levels are measured, not predicted; quote the numbers from qc.json.
- `out/chapters.json` is generated (Podcasting 2.0, with times). The one you
  write is `build/episodes/<slug>/chapters.json` (titles and quoted words).
- The episode's `guid` in `episode.json` is minted once by release.py. Never
  change or remove it: directories key the episode on it.
- A part of a split recording (`"split"` in its `episode.json`) has no
  recording of its own: never copy the parent's `source/` or `transcript/`
  into it, and never stage, approve or review the parent again (the tools
  refuse). The slug is not the episode number, and a part's number is the
  next one free on the day it is approved.
- Do not re-run an approved episode (`run`, `release`, `approve`) unless the user
  means to approve it again. A changed deliverable makes `stage` refuse, and by
  then `out/` is already overwritten.
