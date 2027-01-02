# tools

Everything that draws the brand, three scripts for the theme music, and one
that checks handles.

| | |
|---|---|
| `eye.py` | The mark and its expressions. Everything else imports it. |
| `banner.py` | Social banners, per platform, with a safe-area check. |
| `show.py` | The show's furniture — cover art, cards, thumbnail, 9:16 plate. |
| `eyeanim.py` | The mark moving: expression chains as frames and video. |
| `portraits.py` | Contributor portraits, toned to one ink/paper ramp. |
| `score.py` | Bar ranges out of the theme, as standalone MusicXML. |
| `cues.py` | Rendered cues normalised to consistent levels. |
| `loop.py` | A rendered loop's true length, measured and cut. |
| `handle-probe.sh` | Handle availability. Nothing to do with the rest. |
| `tls-watch.sh` | What our public hosts answer with: the keys in each certificate chain, expiry, the post-quantum hybrid key exchange, the DKIM records in DNS, and whether the SMTP2GO relay has started accepting the hybrid key exchange (a red run the day it does). Run weekly by `.github/workflows/tls-watch.yml`; a P-256 CA key in a chain fails from 16 January 2027. Nothing to do with the rest either. |
| `diagrams.py` | The figures of Issues No. 8 (the podcast pipeline) and No. 9 (the guest's office), as inline SVG in the page's own colour tokens; `diagrams.py public/issues/08-pipeline.html` (or `09-office.html`) redraws them between the page's `fig:` markers. Wide and tall layouts of each, picked by `public/assets/diagrams.css`. |

The podcast pipeline, one tool per stage, driven by `episode.py`:

| | |
|---|---|
| `episode.py` | One episode start to finish: `new` writes episode.json and ingests, `run` does the rest, `split` makes several episodes of one recording and `seam` lays what joins them into a part; `review`, `notes`, `approve` and `stage` take it through the guest's office to the archive, from where a host publishes its public files on the engine. |
| `ingest.py` | A folder of Riverside track downloads (or an old timeline package) → `manifest.json`: who is on which track, each WAV placed by its own video's audio, who sits where. |
| `transcribe.py` | faster-whisper per track, on the GPU: every word timed, speaker known. |
| `fillers.py` | erm per track: a verbatim transcript with every um as a timed token, and its acoustic cut list. Feeds `cut.py`. |
| `verbatim_words.py` | Run by `fillers.py` inside venv-erm: the verbatim transcript, then a second look at any speech-level sound it has no word for. |
| `align.py` | Forced alignment of the verbatim words to the whole track: boundaries to a frame, which Whisper's are not; words with no sound under them marked as ghosts, and segments Whisper itself doubted while the other speaker was talking marked the same. |
| `cut.py` | The edit as data: fillers, stammers, pauses, chapter cards, review notes. Writes `edl.json`. |
| `split.py` | One long recording as several episodes (`episode.py split <slug> --at "<first words of the new part>"`, once per dividing point): a folder per part, `<slug>-<k>`, with the parent's edit divided and only links to its recording and transcript, and the proof that each part is an unbroken slice of the round the guest reviewed (`--check`; `stage.py --review` writes it into the part's review record). A part that has been cut since is a fresh edit, reviewed in full. It also holds what the gates ask of the parts together: the proof against a part's review record (`gate`), the order of their dates and numbers (`sequence`), the dates proposed a week apart (`dates`), and the refusal of the recording itself (`whole_refusal`). `--undo` is the way back: the recording lists no parts again, unless one is approved, staged or out for review with a guest, which it names; no folder is removed. |
| `seam.py` | What closes one part of a split recording and opens the next, made elsewhere (first of all Seymour's line in a generated voice, with its animation) and laid in here: `episode.py seam <part> --at start\|end --audio <wav> [--video <mp4>] --words "..." [--cues <json\|srt\|vtt>] [--speaker Seymour] [--generated --voice "..."] [--chapter "..."]`. Only where two parts join; refuses a picture that is not 1920x1080 at the episode's frame rate (or larger and a whole multiple) or not as long as its sound. Keeps the files under the part's `seams/` and the record in `seams.json`, puts a `seam` item first or last in `edl.json`, and `cut` lays it in again. `seam <part>` lists what is laid; `--remove start\|end` takes one out. |
| `cards.py` | Title and end cards animated through `eyeanim.py`'s chains; chapter cards. |
| `frame.py` | Where each person's face is in their camera, and so where their panel looks: one place per section of the edit, a slow glide when someone settles elsewhere. `--sheet` to look at it. |
| `assemble.py` | Gate, match and mix the voices, lay the cues, cut and compose the video. Every deliverable. A part's seams go in here: the sound at the dialogue's level, the picture (or cards with the words), the words in the captions and the transcript. |
| `clips.py` | Vertical clips from `clips.json`, both hosts stacked, captions lit word by word. |
| `office.py` | The guest office's records, read from the archive: `notes` seeds `removals.json` from the guest's confirmed cuts and the notes from what they gave; `approve` refuses without each guest's approval and, for a guest's episode, both hosts' approvals of the round on the engine (or one host's, who went ahead without the other there), mints the episode number, redoes the render with it and records the approvals; `approve --dry-run` says what it would do and writes nothing. A recording that has parts is refused, with the dates its parts would take; a part is approved as the episode it is, with its own `--release` (no default), after the part ahead of it, its proof worked out again and the approval it stands on read from the archive; its guests are its recording's as well as its own. `approve` reads the archive as it is and records what it finds, so approving again after a guest signed a new round is never stopped by what the last `approve` recorded. |
| `stage.py` | An episode to R2: `--review` puts the unnumbered render in the private archive for the guest to see, and nothing public (`--from-archive SLUG` copies inside the bucket what another episode's `out/` already holds, for a rehearsal over a slow line); the final run puts the package, the edit and every deliverable in the archive and the public files on `media.agentsee.work`. Refuses what changed since approval and a guest's episode the guest has not approved; re-runs put only what changed. Refuses a recording that has parts, for review and for good; holds a part to its proof, to its recording's guests as well as its own, to the approval it cites and to its place among the parts once more; and sends a split recording once, under the recording's slug (`sources/<of>/`), recorded in `archived.json` beside the recording and under `source` in each part's `staged.json`. |
| `site.py` | The podcast on the site: the feed, the show page and a page per staged episode, into `public/podcast/`. Lifts the masthead, the ads and the footer from the front page. A part of a split recording says on its page and in its feed item where the other parts stand on the day of the run: linked once out, named with its day once staged, "coming" until then. Commit what it writes. |
| `voicerounds.py` | The four listening rounds that found Seymour's voice, as pages under `public/seymour/voice/`, from the one copy of what was asked, heard and said in each (the `ROUNDS` table in the script). `--audio` makes the mp3s the pages play from the round folders under `build/seymour-voice/`; `--check` says whether a page is stale. Lifts the masthead and the footer as `site.py` does. Commit what it writes. |
| `voice/` | The scripts behind those rounds, and `round4/say.py`, which says a text in Seymour's one fixed voice as a finished seam piece for `episode.py seam`. They run from a working folder under `build/`, with their models and data beside them: `voice/README.md`. |
| `directories.py` | Where each released episode is, into its `episode.json` for the episode page, where the short links land: its video and each clip's Short on YouTube (the channel's own uploads, told apart by the short link in each description, public ones only), its link on Apple Podcasts (a public lookup on the guid) and on Spotify (its API, once an app exists). Credentials through `tools/directories.env`; without them Apple alone. Until a directory's link is found, the page links the show there. |
| `youtube.py` | YouTube for the podcast. `auth` runs Google's consent once in a browser, for the brand channel, and prints the refresh token to file in the vault; upload and the analytics reads come with the publisher. |
| `x.py` | X for the podcast. `check` says what the vault holds (the two-hour access token, the refresh token to file, or the OAuth 1.0a pair) and whose it is, and proves a refresh token on request; `auth` is the OAuth 2.0 consent in a browser if the console's token is not used. Posting, media uploads and the metrics reads come with the publisher. |
| `linear.py` | Linear for the podcast engine. `auth` runs the consent once in a browser for the OAuth application AgentSee Engine, with `actor=app` so the token acts as the application, and prints the refresh token to file in the vault; the engine does the rest (`engine/linear.py`). |
| `release.py` | Everything a publisher needs from what was made: notes, chapters in three shapes, VTT and JSON transcripts, episode art, every file hashed, the clips placed in the episode. `release.json` indexes it; `show.json` beside it holds the show's own words. A part of a split recording goes out under its title with "(Part 1 of 2)" after it, with its line on what came before (`notes.before`) and a paragraph on the other parts. |
| `variants.py` | Every cut setting rendered as audio, side by side, with what each one removed. |
| `consent.py` | What the one-time authorisations share: the loopback port the browser comes back to, the state check, PKCE, the token request. `youtube.py`, `x.py` and `linear.py` import it. |
| `eplib.py` | What those share: paths, ffprobe, loudness measurement, the edit-list arithmetic. |

How the podcast pipeline fits together is in
[docs/PODCAST-PIPELINE.md](../docs/PODCAST-PIPELINE.md). How the mark's animation and the theme music were actually built — the
decisions, and what each one cost to learn — is in
[docs/BRAND-ANIMATION.md](../docs/BRAND-ANIMATION.md) and
[docs/THEME-MUSIC.md](../docs/THEME-MUSIC.md). This file is the reference for
running the tools.

Everything is rendered through headless Chrome against the real stylesheet
values, for the reason `banner.py` says: art drawn by hand in an editor drifts
the first time a colour changes, and nobody diffs a PNG.

**Output goes two places.** `public/assets/brand/` is committed — banners,
cover art, cards, the expression sheets. `build/` is gitignored and holds video
and frame sequences, which do not belong in a git repository.

## The model

An **expression** is a pose: eight numbers on the mark.

```
lt, lb   lid travel, 0 open to 1 shut
tilt     skews the lid curve — carries wry, suspicious, angry, sad
hat      degrees of hat rotation. The fedora is the only brow this mark has
ix, iy   iris offset, viewBox units
ps       pupil scale. Under 1 is hard and contracted, over 1 is warmth
gl       catchlight scale. 0 is cold or dead, over 1 is wet
```

`./tools/eye.py --list` prints all 22 and what each one moves.

A **chain** is a sequence of expressions plus its own pace. Timing is part of
an emotion, not a global setting: a double take that eases like a sign-off is
not a double take. `./tools/eyeanim.py --list-chains` prints all 18.

A chain step is usually an expression name, but can be a dict of axis
overrides for a waypoint that does not deserve a name. `jitter` adds a fast
iris tremor; `roll` replaces a transition with a continuous arc.

## Recipes

```sh
./tools/eye.py --sheet                    # every expression, for review
./tools/show.py --all --sheet --proof     # the show furniture, + cover at 55px
./tools/banner.py bluesky                 # one banner
./tools/eyeanim.py --list-chains
./tools/eyeanim.py signoff --blink        # one chain -> build/eye/signoff/
./tools/eyeanim.py --reel --blink         # all 18 end to end, for watching
./tools/eyeanim.py --all --blink          # all 18 as alpha video
./tools/eyeanim.py --export               # the poses and chains for /seymour/ (public/assets/seymour-data.js)
./tools/eyeanim.py --check                # is that export current, do the tables hang together (CI runs it)
```

The site's `/seymour/` page plays the same eye live, from the same numbers:
`seymour-data.js` is generated by `--export` and committed, so a pose tuned
in `eye.py` or a chain in `eyeanim.py` is exported again rather than retyped.
The ports of `lid_paths()` and `timeline()` are in
`public/assets/seymour-core.js`, the one place the geometry lives twice; the
room (`seymour.js`) and the small faces (`seymour-face.js`: a guest's own on
their episode's page, and the board in the guest office) both play from it.

A guest of the show keeps one pose or one chain for good (AGE-159). Three
poses and six chains are the show's and never offered: `RESERVED` in
`eye.py`, `RESERVED_CHAINS` in `eyeanim.py`, carried in the export. The
engine holds who has which (`engine/seymour.py`); `episode.py notes` and
`approve` write a guest's into `episode.json` as `"seymour"`, and
`show.face()` gives it to everything that draws the mark for an episode.
`--check` and `--export` refuse to lose a name somebody holds, when the
workstation has the board (`episode.py claims`). How to add a pose or a
chain, for a guest or anyone: `CONTRIBUTING.md`, "A new face for Seymour".

The theme is one 26-bar score; the show needs six sounds out of it.

```sh
./tools/score.py theme.mxl sting.musicxml --bars 5-7 --truncate 1
./tools/score.py theme.mxl bed.musicxml   --bars 1-2 --parts 'Acoustic Bass'
./tools/score.py theme.mxl outro.musicxml --bars 19-26 --title 'AgentSee — outro'
```

`--truncate 1` keeps the first beat of the last bar and fills the rest with
rests, which is how a sting lands: on a downbeat, then out of the way. Like
`portraits.py`, the source is not in the repo — pass your own `.mxl`.

Once the cues are recorded and exported, `cues.py` sets their levels:

```sh
./tools/cues.py masters/ --dry-run        # measure everything, write nothing
./tools/cues.py masters/ -o delivery/     # 48 kHz 24-bit WAV, levelled
./tools/cues.py masters/ -o delivery/ --bed-lufs -28
```

And `loop.py` turns the ×8 bed into a seamless loop:

```sh
./tools/loop.py bed-x8.wav --cycles 8                    # measure only
./tools/loop.py bed-x8.wav --cycles 8 --cut bed-loop.wav
```

It prints the period in samples, the tempo that implies, and a seam score per
candidate cycle, then cuts from the cleanest one.

The site's `/seymour/` page loops the same bed as the bass he plays, at the
level of a cue that plays alone, because there it does. The committed copy is
made from the delivered loop, not rendered again:

```sh
ffmpeg -i build/audio/delivery/bed-loop.wav -af volume=14dB -c:a pcm_s16le \
    -fflags +bitexact -flags:a +bitexact public/media/audio/bass-loop.wav
```

It is a WAV because the page decodes it and loops it sample for sample in Web
Audio, and a WAV decodes to exactly the frames that were cut; an mp3 comes
back with the encoder's padding and the join gaps. Measured after writing:
−16.3 LUFS, −1.1 dBTP, 174,545 frames, which is two bars at 132 to within a
sample. The page counts beats on that assumption.

An episode, from the Riverside download to the deliverables:

```sh
./tools/episode.py new ep4 ~/Downloads/ep4 --guest k3v9x2 \
    --title "What a regulator wants to see" --names ada_lovelace="Ada Lovelace"
./tools/episode.py run ep4                 # transcribe, cut, cards, assemble; no number yet
./tools/episode.py run ep1 --from assemble # after changing the edit
./tools/episode.py status ep1
```

Each stage is its own tool with its own options; the ones worth knowing:

```sh
./tools/cut.py ep1 --show                               # read the edit
./tools/cut.py ep1 --slate-in rolling --slate-out "that's a wrap"
./tools/cut.py ep1 --start 12.4 --end 540.2 --max-pause 1 --pause 0.5
./tools/cut.py ep1 --fillers all --stammers clean --max-pause 0.7 --pause 0.4   # the defaults
./tools/cut.py ep1 --fillers off --stammers off --max-pause 1.5          # the loose cut
./tools/variants.py ep1                                  # every setting, as mp3s, to compare
./tools/assemble.py ep1 --edl build/episodes/ep1/out/variants/tight.edl.json
./tools/assemble.py ep1 --audio-only                    # the feed only
./tools/assemble.py ep1 --fast                          # check the cut, cheaply
./tools/assemble.py ep1 --dialogue-in 6.0 --bed-out 24 --no-bed
./tools/variants.py ep1 --choose tightest               # make that variant the episode's cut
./tools/clips.py ep1 --propose 8                        # candidates, with text
./tools/clips.py ep1                                    # render clips.json
./tools/release.py ep1                                  # release.json, notes, chapters, transcripts, art
./tools/episode.py review ep4                           # the render to the archive for the guest; nothing public
./tools/episode.py notes ep4                            # the guest's confirmed cuts into removals.json; re-cut, review again
./tools/episode.py approve ep4 --release 2026-11-24     # the guest's approval checked, the number minted, the render redone, the record
./tools/episode.py approve ep4 --number 7               # when plans changed; never a number another staged episode has
./tools/episode.py approve ep4 --dry-run                # the gate, the number, the clips that would go; nothing written
./tools/episode.py review rehearsal --from-archive ep3  # a rehearsal: the files ep3 staged are copied inside the bucket
./tools/episode.py approve ep11 --release 2027-01-05    # a recording in parts: refused, and says when each part would go out, a week apart; nothing recorded
./tools/episode.py approve ep11-1 --release 2027-01-05  # one part: its proof, every part's date, then the number and the record
./tools/episode.py approve ep11-2 --release 2027-01-12  # the next, never before the part ahead; weeks later is fine, and it takes the number that is next then
./tools/episode.py stage ep11-1                         # the first part staged carries the recording to sources/ep11/, once
./tools/episode.py stage ep4                            # to the archive; a host then presses "Publish its files" on the engine's Episodes screen. Like review, notes, claims and approve it uses tools/archive.env unprompted when ~/.config/agentsee/archive-account is there
./tools/episode.py stage ep4 --media                    # the old way: public files from here too, the podcast token via op run (tools/stage.env), a person at the screen
./tools/stage.py ep4 --dry-run                          # what would go, without credentials; --review --dry-run likewise
```

The pipeline needs numpy, scipy, soundfile, Pillow and fontTools in the
system Python (the versions are in `requirements/system.txt`), plus ffmpeg and headless Chrome. Staging needs boto3 in
`build/venv-stage` (`python3 -m venv build/venv-stage && build/venv-stage/bin/pip install -r tools/requirements/stage.txt`)
and the 1Password CLI. Three files in the episode folder steer the cut by hand, when a rule is not the
answer: `chapters.json` (`[{title, at: "first words of the section", after:
"last words of the one before"}]`, quoted from the transcript, with `card:
false` for a marker without a card; `{title, t0}` in source seconds is the
old seam-finder and `exact: true` cuts right there) and `removals.json` (`[{phrase, near}]` or
`[{t0, t1}]`, and `{keep: true, t0, t1}` for a span no rule may touch) for the
"take that bit out" and "leave that alone" notes from a review, and `moves.json`
(`[{from: "first words of the passage", to: "its last words", after: "the words it lands after"}]`,
or `before`, with `why`) for a passage that was said in the wrong place.

A fourth, in a part of a split recording, is written by a tool and not by hand: `seams.json`, the record of
each seam `episode.py seam` laid, with its files beside it in `seams/`. A made seam hands the command a sound
file (wav, mono or stereo, any rate; a little quiet at its head and tail, since it is laid hard against the
last word or the title card, and as long as the picture, its quiet included), optionally a picture of the same
length within half a second (16:9 at 1920x1080 or larger, the episode's frame rate or a whole multiple, no
sound needed), the words as they should be read, and optionally their times (`[{"w", "t0", "t1"}]` in seconds
from the start of the sound, or captions as `.srt`/`.vtt`). In `out/qc.json` the render lists each under
`seams`: where it starts, the loudness it came with, the gain it was given, what its stretch of the finished
mix measures beside the dialogue's (`off`, in LU; more than 1 is flagged), and its picture set against the
file.

Transcription and erm each run in their
own venv, because their CUDA wheels do not belong in the system Python. Each
is rebuilt from a pinned file in `requirements/`, a full freeze whose header
says what was asked for and what it was frozen on:

```sh
python3 -m venv build/venv-transcribe
build/venv-transcribe/bin/pip install -r tools/requirements/transcribe.txt
python3 -m venv build/venv-erm
build/venv-erm/bin/pip install -r tools/requirements/erm.txt
python3 -m venv build/venv-align
build/venv-align/bin/pip install -r tools/requirements/align.txt     # the CUDA build; align.py runs here
```

`cues.py` targets −16 LUFS for cues that play alone and −30 for anything with
`bed` in its name, because a bed plays under speech and has to sit below it. The gap
is the point: setting it by ear per episode is how a show ends up burying the
dialogue one week and losing the music the next.

Defaults are final quality: 1080px, `--ss 2`, `--blur 3`, ProRes 4444 with
alpha. For iterating, `--size 540 --blur 1 --ss 1 --format none` is roughly
twenty times faster and fine for judging a pose or a path. Do not judge edge
quality or motion on a draft render; that is what most of the traps below are.

For an episode: chains come out as a PNG sequence *and* a `.mov`. Every editor
takes the sequence, so it works even if the video path disappoints. ProRes is
the default because its alpha survives a round-trip and can be proved to;
WebM's does not survive ffmpeg's own decoder, so that path is offered
unverified.

## Traps

Each of these cost an evening. None are guessable.

**Render one frame per Chrome launch.** This tool began by laying every frame
out as a grid and taking one screenshot, which is obviously faster. Identical
SVG in two cells of the *same* screenshot does not rasterise identically — 948
of 360×360 pixels differ, at full contrast — while the same content in two
*separate* launches is bit-identical. So every static edge shimmered: the hat,
which does not move at all, was 14% of the flicker in a clip. Arrangement makes
no difference; a single column still diverges.

**Deduplicate instead.** The cost comes back by rendering each distinct pose
once. A hold is one frame repeated; three quarters of a full run was redrawing
pictures it had already made.

**No glow on anything with alpha.** The drop-shadow is right against noir and
becomes a translucent amber cloud over 39% of a transparent frame, reaching
48px past the artwork. It is invisible while you develop against dark
backgrounds, which is exactly how it shipped.

**Render at the size it will be used.** 360px in a 1080 timeline is a 3×
upscale and a player using nearest-neighbour turns it into moving blocks.

**`--ss 2` for anything that moves.** On a shallow curve a one-pixel
antialiasing ramp still stair-steps, because the edge travels far sideways per
pixel down. 2 doubles the ramp; 3 adds nothing over 2.

**Lids pivot, they do not translate.** A translated lid drags its corners with
it, so at a modest squint the upper lid's corners sit below the lower lid's and
the two cross. Both lids are pinned at the canthi and only their middles move.

**The lid takes the light end of the palette in both themes**, like the pupil
and the glint, because a lid is a lit surface and its meaning is its lightness
rather than its role. Filled with `paper` it vanishes in noir; filled with
`ink` it becomes a black bar on newsprint.

**Do not calculate a loop's length from the score's tempo.** MuseScore's
audio export does not reliably come out at the written tempo — a bed written
at 132 rendered at 126, and every figure derived from the score was then 4%
wrong. `loop.py` measures the audio, which is the only thing that is true.

**Length / cycles is not the period.** It is an upper bound. The render ends
with the last note still decaying and that tail belongs to no cycle, so on the
×8 bed the naive figure came out 6% high — far enough that a narrow refinement
search could not get back and the tool confidently reported the wrong tempo.
Autocorrelate the envelope and use length/cycles only to bound the search.

**A loop cut from the first or last cycle will always have a seam.** The first
has nothing ringing into it and the last has no following cycle to ring into,
so both ends are discontinuous by construction. On synthetic bass those two
measured 20 dB worse than any middle cycle. Cut from the middle, and let the
seam score pick which middle.

**Audacity reads a sample selection in the *project* rate, not the clip's.**
A 44.1 kHz clip in a 48 kHz project will silently disagree with the figures
you type, which is reason enough to cut with `ffmpeg atrim` instead.

**Audacity has no CLI, and Audacity 4 has less than 3 did.** Macros and the
scripting pipe are both absent from 4.0, listed as not yet implemented, and
`mod-script-pipe` was 3-only. A converted `.aup4` cannot be saved back to
`.aup3` either, so there is no downgrade path once a project has been opened.
Treat the export as a manual step and automate everything after it.

**Integrated loudness needs about three seconds to mean anything.** EBU R128
gates on 3-second blocks, so a one-bar button measures as near-silence and
normalises to a scream. `cues.py` peak-normalises anything shorter instead,
which is the right treatment for a button regardless.

**MusicXML states the important things exactly once.** `divisions`, `key`,
`time`, `clef` and `transpose` appear in bar 1 and are assumed ever after. Cut
bars 19-26 out on their own and the result is a well-formed file that opens
without complaint and plays at the wrong speed, in the wrong key, an octave
out — because the bass's `transpose` went with bar 1. The last written dynamic
has the same shape of problem. `score.py` walks the bars ahead of the range to
collect all of it.

**`divisions` is not 4.** It is whatever the score says — 6 in this one. Any
arithmetic that assumes ticks-per-quarter passes its tests on a score that
happens to agree and is wrong on the next one.

**Find the title credit by its `credit-type`.** MusicXML holds the title
twice, as metadata and as engraved text, and the engraved one is a
`credit-words` among others. Every heuristic for picking it out — longest
string, first on the page, above some font size — also matches the composer
credit, so retitling an excerpt quietly took the composer's name off the page.

**Export MusicXML, not MIDI.** MIDI drops enharmonic spelling, so D♯ comes
back as E♭ and the key stops making sense on the page. It also drops
articulations, the distinction between a slur and a tie, dynamics as marks
rather than velocities, and written-versus-sounding transposition.

**Pace is not part of the path.** Build lingering as literal holds and the
movement stops dead; no amount of smoothing bridges a pause thirty frames wide.
Position should be one continuous curve, with a speed profile that dips where
the beats are and never reaches zero.

## Measuring

**PNG bytes are not stable across renders.** A checksum will report eight
banners changed when seven are pixel-identical. Compare pixels.

**Do not track the iris by its amber centroid.** The lid clips it, so the
centroid follows the lid and reports tens of pixels of travel during a blink.
Twice this produced confident nonsense. A filmstrip answered it in one look
both times.

**Motion blur damps the tremor well below its nominal amplitude**, averaging
sub-frames across roughly half a cycle. The number in the table is not the
swing you see, and the swing you see is not measurable from the frames. Judge
it by eye.

**Alpha coverage is not antialiasing quality.** The alpha ramp at the outer
silhouette can be perfect while every internal edge is a hard one-pixel
transition. They are separate questions and the second one is the one that
looks wrong.
