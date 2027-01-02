# Podcast pipeline — from a Riverside recording to the deliverables, by script

One recording in, everything out, with nobody opening an editor. Written for
the next episode, like the music and animation docs, because the traps are
the useful part.

**Status: built on episode 0, 7 October 2026; the release stage added after
episode 1, 13 October 2026.** Every stage ran end to end on the real
recordings. Nothing published yet.

## The shape

```
  Riverside  ──(two downloads a person: Aligned video, Raw audio)──►  a folder of tracks
      │
      ▼
  tools/ingest.py      unpack, place each WAV in its own video's audio, write manifest.json
      │                   who is on which track, their offsets, who sits where
      ▼
  tools/transcribe.py  faster-whisper on the GPU, one pass per track
      │                   words.json — every word, timed, with its speaker known for free
      ▼
  tools/cut.py         the edit as data: edl.json
      │                   head and tail, pauses closed, chapter cards placed in silence
      ▼
  tools/cards.py       title and end cards animated through eyeanim's chains, chapter cards
      ▼
  tools/assemble.py    gate, match and mix the voices; lay the cues; cut and compose the video
      │                   episode.mp3 / .wav / .mp4, captions.srt, chapters.txt, transcript.txt, qc.json
      ▼
  tools/clips.py       vertical clips from clips.json, captions lit word by word
      ▼
  tools/release.py     notes, chapters in three shapes, transcripts, art, every file hashed: release.json

  tools/episode.py     runs them in order, from episode.json
```

Rendered output lives in `build/episodes/<slug>/`, which is gitignored. The
recipe is the repo; the episode is not.

## What Riverside is for

Recording, and nothing after it. It records each person locally, so the
tracks are clean, and every plan lets each person's tracks be downloaded: an
Aligned video (a constant-frame-rate MP4 with their own audio inside, padded
at the front if they joined late) and the Raw audio (the WAV). A folder of
those, two files a person, is the only thing the pipeline takes from
Riverside.

Until November 2026 the package was Riverside's timeline export: one ZIP of
the same tracks with an XML that stated the offsets and the chapters it
guessed. Riverside then kept that export for its Business plan. Ingest still
reads one, which is how episodes 0 to 3 were made, and what is said below
about the XML is about those.

What it does not give, and why the pipeline does these itself:

- **No word timing.** Riverside's transcript is TXT or SRT, per sentence. The
  cut, the captions and the speaking-panel bar all need words, so Whisper
  runs locally.
- **No cut list on any plan we would pay for.** Timeline export is XML or
  AAF, carries trims and chapters only, and is a Business-plan feature. We do
  not need it to be more: the edit is decided here, from the transcript.
- **Its own edit comes along uninvited.** If the studio's editor has been
  used on the recording, the XML is that edit: on episode 1, 580 clips per
  audio track (its filler and pause removal, 346 s of 46 minutes) and a
  video track cut to whoever was speaking. Ingest records the edit in the
  manifest as the stretches it kept, and does not apply it; the cut here
  starts from the raw track. Riverside's chapter marks are in the edited
  sequence's time and are mapped back through the clip list.
- **An edited timeline hides the alignment.** On a raw timeline each track
  is one clip and its start is its offset. On an edited one the leading
  pause has been trimmed from every track, by a different length each (on
  episode 1, 35 frames from one and 36 from the other, with a two-frame stub
  of the second left at the head), so the first clip of each track says
  nothing about how the tracks line up. Reading it that way put one voice
  1.5 s late for a whole episode. Ingest now reads every track's alignment
  (clip start less in-point) at one sequence time they all cover, and warns
  if that reading differs between the cuts they share.
- **No timeline, so no stated offsets.** Nothing in a folder of tracks says
  where a WAV belongs on the shared timeline, so ingest measures it. The WAV
  is found inside its own aligned video's audio, which is the same recording
  behind the same padding, by cross-correlation: over the whole file, then
  in three one-minute windows that have to agree. The video sits at zero and
  the WAV where it was found. On episode 4 both WAVs sat at 0.00 ms in all
  three windows. What a folder cannot give is the frame or two by which the
  XML sometimes started one track after another (two frames on episode 0,
  none on episodes 2 and 3), which is far inside the delay of the call
  itself. It has to be the *Aligned* video, not the Raw one: for someone who
  joined late only the aligned file carries the wait, and a raw one would
  put them at the start. Ingest warns when the videos differ in length.
- **No programmatic download.** The API is Business-only and on request, the
  MCP returns no file links, and the terms forbid automating the button. The
  download is the one manual step: two clicks a person.

## The opening, stated once

The sting plays from 0 and lands on its tonic at 6.4s with three beats of
silence after it; that gap was written for a title to resolve into. Dialogue
enters at 6.0s, on the landing. The bed loop runs under the first stretch of
talk and fades out by 24s. The title card crossfades into the two-up over the
first word. Chapter cards sit between segments for the length of the button.
The outro starts half a second after the last word, the end card fades in
with it, and the episode ends when the outro does.

A part of a split recording may open or close on a seam (below). A seam at
the start takes the dialogue's place at 6.0s: the title card crossfades into
its picture, the bed runs under it, and the bed's fade moves later by the
seam's length, so the first words still come in over it. A seam at the end
follows the last word, and the outro and the end card follow the seam as
they would have followed the word.

Every one of those numbers is an argument to `assemble.py` and a default
here, not a decision made per episode at 11pm.

## The cut

Riverside's editor removes filler words and pauses well, and its timeline
export carries those cuts. But its studio is unreliable enough that the edit
is done here instead, from the same material: every word timed, and the
audio itself.

`cut.py` removes three things. Fillers (um, uh, erm, as Whisper heard them).
Stammers: a word said twice, or a word that is the start of the next one,
with the first going and the speaker landing on the last. Pauses longer than
0.7 seconds, closed to 0.4. The numbers are arguments.

One kind of repeat is not a stammer, and episode 8's guest found it: a word
said whole, then half of it again as the speaker runs out and stops ("AI
cloning voices, voi-, um"). The rule kept the second, a seventh of a second
long. With aligned words, a repeat half the length of the first or less,
with nothing more from that speaker for half a second but a filler, is the
stray one: the word stays, the repeat goes, and `cut.py` says so on a line
of its own.

What an editor asks for in `removals.json` (a cut, or a `keep`) goes into
the edit list as `by_request`, and `listen.py` hears each one in the render:
the twelve seconds around the join transcribed afresh and compared with the
edit, the words beside a cut there and the words cut gone. It runs after
`assemble` when there is a `removals.json`, prints both readings, and marks
a place that does not agree CHECK. It stops nothing: a second hearing
drops small words and misspells names, so it judges words of four letters
and more and lets one of the eight beside a cut go unwritten.

A guest's notes give times in the render they watched. `review` keeps the
edit each round was rendered from in `rounds/<n>.json`, and `notes` uses it
to say where in the recording each time a note names is, with the words
said around it, since the next cut overwrites `edl.json`.

**One recording, several episodes.** A recording too long for one episode
goes out as parts (AGE-164). `episode.py split <slug> --at "<words>"` takes
one `--at` per dividing point, the first words of the new part quoted as a
chapter's start is, so N-1 points make N parts. The episode that was cut and
reviewed keeps its slug and its folder and becomes the record of what was
approved: its `episode.json` lists its parts (`"parts"`), and it is never
staged itself. Each part is an episode of its own beside it, `<slug>-<k>`,
with `"split": {"of", "part", "parts", "round", "edit", ...}` in its
`episode.json`. The slug says which part of which recording it is and
nothing else: the number comes at approval like any episode's, and part two
of `ep11` may well be episode 13.

A part has no recording of its own. `source`, `transcript` and `erm` in its
folder are links to the parent's, so `ingest`, `transcribe`, `fillers` and
`align` refuse to run for one, and nothing a part's stages write lands in
the parent's folder. Nor is a part cut when it is made: its `edl.json` is
the parent's edit divided, each kept stretch exactly where the parent has
it, with the chapter card that stood at the dividing point left out and the
chapters counted from zero again. The chapters, the removals, the moves and
the clips go to the part that holds them (a clip carries `"carried"`, naming
the parent's file it was). `episode.py run <part>` therefore starts at the
cards. The part's `cut` block holds the stretch of the recording it covers,
so `run <part> --from cut` cuts that part alone, which is what a cut a guest
asks for in one part needs; the other parts and the parent are not touched.
A part begins and ends where a chapter's card stood, against speech and not
in the quiet an episode's own ends are placed in, so `assemble` fades its
first stretch in from nothing and its last out to nothing over 30 ms, inside
the part's own length (`cut_with_crossfades(..., ends=0.03)`), and has the
limiter make up its own 5 ms of look-ahead on each pass
(`normalise(..., in_time=True)`), which otherwise pushes the last 10 or
15 ms of the dialogue off the end of the file. Half a crossfade with nothing
to cross into, and then the end of the fade lost to the limiter, ended one
test part on a tick.

What lets a guest's approval of the whole stand for the parts is a proof,
not a promise. `split --check` (and `status`, and `split.proof()` for
anything else) reads the files on disk: the edit the round was rendered from
(`rounds/<n>.json` in the parent), and each part's `edl.json`. A part's kept
stretches of the recording, in order, must be one unbroken run of the
round's, and the parts' runs laid end to end must be the whole of it, save
what is listed as dropped at a dividing point (allowed, and shown to the
guest). The same stretches of the recording are not yet the same thing
heard, so the proof asks more. Every join inside the part has the
round's crossfade, since a fade takes half its length from beyond each side
of a join and a long one plays what was cut. The chapter cards are the
round's, in the same places, as long and with the same words, save the one
a dividing point drops. The first part starts where the round starts and
the last ends where it ends, and no two parts hold the same stretch. What
the seconds index is the same too: the part's links lead into the parent's
folder, its manifest and the parent's agree with the one the split was made
with on tracks, people and offsets, the tracks are as long to the byte, and
the transcript is the file the split was made from, and reads, through the
round's edit, as the transcript file that round showed the guest (while
`out/transcript.json` in the parent is still the one the round's record
hashed). And the round is the parent's latest: a parent cut again, or sent
for review again as a later round, takes the approval with it, and is split
again from that round. Then a part is a `slice`: every word in it was in
what the guest reviewed, in the same order, heard the same way, with nothing
between taken out. Anything else makes it `fresh`, with the reason and what
differs, and a fresh part goes for a full review round like any new edit (or
its parent is split again, when it is the parent that moved on). A
recording split before it went for review, or the hosts' own with no guest,
has nothing to carry: its parts are `unreviewed`, and each is reviewed and
approved like any episode.
Anything in a part's edit that is neither the recording nor a card is an
addition, listed with where it sits, and allowed only at a seam: the start
of a part after the first or the end of a part before the last.
`episode.py review <part>` writes the whole answer into the part's review
record as `"split"`, which is what the office and `approve` read.

**The seam.** What closes one part and opens the next is made outside the
recording (AGE-169): first of all Seymour, the show's eye, saying a line in
a generated voice over a rendered animation (AGE-173), since no host is
there to say who the guest is and what the part before covered. A close and
an opening the hosts record would come in the same way. `episode.py seam
<part> --at start|end --audio <wav> [--video <mp4>] --words "..."` lays a
made one in. It refuses anywhere the proof would: on an episode that is not
a part, at the start of part one, at the end of the last part. It refuses
files that do not fit: no sound or a sound track with nothing in it, more
than two channels, a picture that is
not 16:9 at 1920x1080 or larger, a frame rate that is not the episode's or
a whole multiple of it, a picture more than half a second longer or shorter
than its sound. What fits is brought to what the render needs (the sound to
48 kHz, the picture to 1920x1080 at the episode's rate and exactly the
sound's length) and kept in the part's folder, `seams/<name>.wav` and
`.mp4`, with a record in `seams.json`: where it goes, the files' hashes,
what is said and by whom, the timing of the words when `--cues` gave it,
whether the voice is generated and by what (`--generated --voice "..."`),
and the chapter it is marked as.

The seam is then an item of the part's `edl.json`, `{"type": "seam", "at",
"name", "dur", "out", "words", "speaker", "generated", "voice", "chapter",
"sha256"}`, first or last, and that is all the other stages need: every
time in the pipeline comes from the edit's `out`, so the words after a seam
at the start are captioned later by its length, the chapter cards fall
later, a clip's place in the episode moves, and the picture check compares
the right frames, with none of them told. The recording's own stretches are
not touched, so the part is the same slice of the round it was, and the
seam's files are hashed into the edit, so a changed seam is a changed edit
to the review round. `cut` writes a part's edit afresh and lays its seams
in again from `seams.json`; only `seam <part> --remove start|end` takes one
out. A clip is cut from the recording between two of its seconds and so
never holds a seam.

`assemble` gives the seam's sound a plain gain to the loudness the cut
dialogue measured and adds it to the mix before the master, with nothing
else done to it: a made voice is not compressed again, and the master's
limiter is the only one it meets. (`--as-made` keeps the level it came with,
for a seam with no speech in it to match.) The dialogue either side is
sample for sample what it is without the seam: the part's 30 ms fades are
its first and last stretches of the recording's, wherever a seam stands.
Its picture is cut in whole between the title card and the talk, or the talk
and the end card. A seam that came as sound alone is shown as cards in the
show's style, the eye above the speaker's name and the words, one card to a
caption, changed as each is said. Its words go into the captions and both
transcripts under the speaker's name, at their cues, or spread over the
stretch of the file that has sound when there are none. A seam at the start
is a chapter of its own at 0:00 (`Previously`, or `--chapter "..."`;
`--no-chapter` for none), so a listener who has just heard the part before
can step over it, and the part's first chapter then begins at its first
words; a seam at the end is marked only when it is given a title, since a
chapter under ten seconds loses YouTube's chapter bar. On a guest's episode
the eye that leaves the title card for the corner does not leave it into a
seam's picture; the chapter cards' eyes ride as before.

The proof lists a seam under `additions` with `words`, `speaker`,
`generated`, `voice`, and `starts`: the second of the part's finished
render at which it begins, taken from the render's own record
(`out/qc.json`, `seams`) and there only while that render holds this very
seam. `release.json` carries the same list as `seams`, and when a voice is
generated the notes say so in one sentence under the summary, in every form
they take (`notes.seam_note` in `episode.json` words it otherwise).

What a listener sees of a part is an ordinary episode that says which part
it is (AGE-171). The title is typed once in the part's `episode.json`,
without the part, and goes out as "The title (Part 1 of 2)": one form,
composed in one place (`eplib.marked`), which `release.py` puts into
`release.json` as `episode.title`, so the feed, the site, YouTube, the
mp3's tag, every post and the engine's own screens and notes read the same
words. It goes after the title because an app cuts a long title at about
sixty characters and the words that tell two parts apart should be the ones
that survive; `release.py` says when the marked title runs past that, and
warns when the typed title names a part itself. The pictures do not depend
on the title's length: the title card carries "Part 1 of 2" on a line of
its own between the title and the hosts, the thumbnail beside the site's
address and the art under the title, in the signal colour, with a long
title set smaller to make room (`show.py`, `part=`; `cards.py` warns when
any card's ink reaches the frame's edge). Chapter cards, the end card and a
clip's plate name no episode and are unchanged.

The notes of every part after the first open with one line on what came
before, `notes.before` in its `episode.json`, written by whoever writes the
summary; `release.py` warns while it is missing. Every part's notes also
say what the other parts are, and that paragraph exists twice, because some
of the places it goes cannot be written again. `release.py` writes it for
the YouTube description, `notes.md`, `description.txt` and
`description.html`: it links the parts ahead of this one (they are out
first), says of the later ones only that they are coming, with no day that
might move, and points at the part's own page. `site.py` writes it again on
every run for the feed and the page from the episodes staged at that
moment: a part that is out is linked, one staged with its day still to come
is named with its day, one not yet staged "is coming". So a first part's
page and feed item gain the next part's day at the first run after that
part is staged, and its link at the run on the morning it goes out, which
is a run that happens anyway. What never changes after it is made is the
mp3's tag and the video description YouTube was sent, and neither says
anything that stops being true. The parts of one recording are found by the
split they name (`release.json`'s `"split": {"of", "part", "parts", "mark",
"title", "before", "said"}`), never by their numbers: another episode may
go out between two parts.

In the feed a part is an item like any other, with its own guid, so a
directory neither merges the parts nor drops one. The podcast namespace has
no tag that groups the parts of one recording: a season would, and would
file them apart from every other episode of a show that has no seasons. A
part's item carries `<podcast:episode display="11: Part 1 of 2">`, which an
app that reads the namespace shows beside the number and every other app
ignores. Each part's chapters start from zero and its clips link to the
part they are from, which the split already gives them. On the guest's
issue, the engine's comments for a review round, a note and an approval
name the part by the same title (`engine/linear.py`).

What makes a cut inaudible is not where the transcript says the word ends.
Whisper's word timing is good to about 50 ms and it stretches a word's end
across the pause after it. So every cut is placed on a 2 ms energy envelope
of the summed dialogue: the edges of a removed word are snapped to the
quietest moment nearby, the silent part of its span is given back to the
pause rule, and `assemble.py` crossfades 20 ms across each join with the
video cut hard at the same point. Silence is measured relative to the noise
floor, not to the speech: two mics' room tone and breathing sit at around
-48 dB on episode 0 while the floor is -62 and the speech -37.

A removal longer than a word could be is Whisper's span being wrong, not the
speaker being slow, and it is skipped: a missed stammer is invisible, a
chopped word is not. The tool prints what it left alone.

The clips follow the same edit list, so a clip has the same cuts as the
episode and the same crossfades.

Two guards came from the first review. A stammer must be two tokens from the
same transcript segment: Whisper sometimes emits the last word of one segment
again as the first of the next, and that is one spoken word, which the cut
sliced in half ("coding in C, which was quite chall—"). And in `clean` mode
a filler or stammer is only removed when both edges of the cut are quiet; a
cut that joins on sound is the one you hear. The review's own notes — take
that word out, leave that alone, start the section here — go in
`removals.json`, by phrase near a time or by seconds, with `keep: true` for a
span no rule may touch, and are applied before the rules.

A passage can be moved as well as cut. On the second guest episode the guest
described a project, the talk ran on for four minutes about what became of
it, and only then did a host step back and ask what it was; the clear
answer belonged before the story. `moves.json` names the passage by its
first and last words (`from`, `to`) and the words it lands `after` or
`before`, all quoted from the transcript like a chapter. `cut.py` cuts
everything as it always does and then sets the passage's stretches down in
the new place, with the card of any chapter that starts inside it. Nothing
else had to learn much, because an edit list was already a list of stretches
in output order: the captions and the transcript are sorted by when a word
is heard, and a clip keeps the order of the recording. Each edge of a move is
a join between two moments that were minutes apart, so listen to all three;
`cut.py` says which of them fell on sound.

The second review found words being clipped next to cuts. Two causes. The
pause rule was measuring silence on the audio alone, and a soft word — "them",
"the" — sits below the silence threshold, so a pause that ran into one ate
it. And a stammer's cut was snapped to the quietest point near where Whisper
said the word started, which for "focus was" was inside the fricative at the
end of "focus". Both are answered by protection: every word that stays owns
the sound inside its span, found at a lower threshold so soft words count,
widened by 30 ms, and no rule may remove a protected hop. Not the span itself:
Whisper hands the pause on either side of a word to the word, so spans cover
most of the silence, and protecting spans protected 85% of the episode.

The same review heard ums that were not being cut. They are not in the
transcript: Whisper leaves most disfluencies out and stretches the word
before over them. The prompt trick ("Um, uh, like...") made it transcribe
five more and lose sixty-one words including the whole opening. An acoustic
rule — a second burst of sound inside an over-long span — found 196
candidates, nearly all of them the second half of ordinary words after a stop
consonant, and was removed. The fix that worked is erm (MIT), run per track by `fillers.py`, and the
useful half of it turned out to be its transcript rather than its cut list.
erm runs Whisper with a prompt that keeps disfluencies — "Um, uh, er, erm,
ah, hmm. Like, you know, I mean, sort of. Verbatim transcription including
all filler words" — and on these tracks that heard every um as its own
token with the words either side of it timed, and lost no words: 960 on
James's track against our 935, 68 fillers against our 41. Our own attempt
at a prompt had lost 40%; the difference is a prompt that asks for verbatim
rather than one that lists names.

`cut.py` takes each verbatim filler token as a cut between its neighbours,
but not at the token's own span. Whisper hands the um's sound to the word
before it and parks the "um" token on the pause after, so the token span is
mostly silence; a cut there removes the pause and leaves the um, which is
what the second medium render sounded like (54 of 75 fillers survived it,
by the test below). The um is the first stretch of sound after the previous
token ends, looking 150 ms back past that end because the token's end is
late or the pause is short; every stretch up to the token's end, stopping
well before the next word, whose onset often arrives a quarter of a second
before its own token — and only where the other speaker's track has no
sound. That evidence is better
than ours, so it overrides the neighbours' protection inside the cut. erm's
acoustic detectors are taken only for sound outside any transcribed word,
because inside a word a quiet "-ing" tail reads as a gap to them.

Three things that did not work on the way, recorded so nobody repeats them.
Removing a filler by the bursts of sound over it, with each neighbouring
word's own burst found by length: fragile, left half the ums. Assigning
bursts to words by order and counting: ate real words ("We are both").
A held-vowel test on the audio, spectral-centroid stability and voicing,
as the arbiter: a short word like "we" or "yeah" is one steady vowel and
passes it exactly as an um does.

The timestamps themselves were the last fault, and the largest. Whisper's
word times on this recording run up to half a second *early* around
fillers: "developers" was timed 15.06 to 15.58 when its sound runs to 15.86,
and the "uh" after it timed 15.88 when it is at 16.2. Every rule that read
those times — the "first sound after the previous word", the transition
dip, the protection — was anchored to a wrong clock and cut the end of the
word before each um while leaving the um. A forced aligner (`align.py`,
wav2vec2-base-960h, character-level CTC, Viterbi) does not guess times from
a transcript of its own; given the words, it finds where each one is, and
its character spikes land within a frame or two of the audio. Its word
spans are spikes rather than acoustic extents, so a filler token is tiny;
what it fixes is the neighbours. The um is the sound between the previous
word's last spike and the next word's first spike. With that, the excerpt
that had read "Yeah, uh, we, um, both developed, uh, we worked, um, a
couple" reads "Yeah, absolutely. We are both developers. We worked together
a couple of years ago now."

Three rules follow from the aligned words. A filler is the sound between
its aligned neighbours, found ten dB under the speaker's line because a
soft um is still an um and nothing else is there. A stammer's first try is
the sound between the word before it and the repeat, with any filler
between them skipped ("quite, um, quite"). And an isolated burst in the
middle of a gap of at least 0.4 s between two words, clear of both by 120
ms and quiet either side, is something said and not written down, and
goes. The aligner's spans end at the last character spike, 80 ms or so
before the word's sound does, so every search starts 80 ms after the
previous spike and ends 80 ms before the next; without that margin the
"sound in the gap" rule chopped the ends of words, 173 times. The guard
against cutting the other person asks whether they have a *word* there, or
speech-level sound of 0.3 s or more with no word for it: a backchannel hum
under an um is not worth keeping; a "thank you", or a reply Whisper never
wrote down, is. An um that has ended by the time the other person comes in
is still cut, up to there; one they talk over stays, as an editor would
leave it. What counts as sound on a track is ten dB under the speaker's
line but never under their local floor, which on a track gated at the
source rises and falls.

`transcribe.py --from-aligned` then makes the aligned verbatim transcript
*the* transcript, so captions, protection, stammers and clips all use the
same corrected clock. The unprompted transcription is kept only as a
fallback when erm is not installed.

The aligner works on the whole track at once. Its first version aligned
twenty-second chunks cut at Whisper's word gaps, and where Whisper was two
seconds out — "absolutely" written at 129.0 when it was said at 126.8 —
the word fell outside its own chunk and was forced onto the wrong sound.
Now the model's log-probabilities are computed in overlapping windows,
stitched, and one Viterbi pass places every word of the track with no
reference to Whisper's clock at all. Two things the transcript gets wrong
are handled in the same pass. Whisper writes "Thank you." into a gated
speaker's silence, and the aligner, made to put it somewhere, crams it
into a few frames of nothing: a word with no sound under it is marked a
*ghost* and dropped by `--from-aligned`, which stops it opening the gate
and shielding an um. The same "Thank you." written into the other person's
turn lands on a breath or a laugh instead, and the level rule cannot see
it: episode 2 carried one into its captions and episode 3 nine. Whisper's
own doubt can see it. It scores every segment with the probability that it
is not speech at all, erm keeps the score on each word (`nsp`), and it is
0.7 to 0.9 on these against 0.04 on a sentence; but a quiet "Yeah." under
the other voice scores high too, so the score alone decides nothing. A
segment is a ghost when it scored above 0.6, every word of it sits within
5 dB of the speaker's line, and the other speaker was talking over it, and
it goes whole, so no half of one is left behind. On episodes 2 and 3 that
rule took every "Thank you." and a handful of quiet backchannels said
under the other voice, which the captions do not miss. What both rules let
through is a "Thank you." written over a laugh or a hum loud enough to pass
for a word, four of thirty on episode 5: those are named in episode.json as
`ghosts`, `{spk, phrase, near}`, and the merge drops them the same way, so
neither the captions nor the gate sees them. And Whisper drops
the odd short utterance altogether —
a reply of a second and a half in the middle of the other person's story —
so `verbatim_words.py` transcribes again, on its own with a little
context, every run of speech-level sound the transcript has no word for,
and adds what comes back as `filled` words; a laugh comes back as nothing.
What it cannot recover, the gate and the guards still treat as speech, by
sound.

Fifty-one of the 66 ums on episode 0 run straight on from the word before
them with no silence between — "are, um", "a, uh", "flavor, um" — and there
Whisper's boundary between the two tokens is late by up to a quarter of a
second, which leaves the front of the um in. For those the cut finds the
dip at the transition, the lowest point of the smoothed envelope within a
quarter second that sits 4 dB below the peaks either side; failing that, if
the previous token is longer than its word could be, the overrun is the um;
failing that it leans 40 ms early. Two detectors were tried for the ums no
transcript wrote down and both were put aside: erm's acoustic passes score
as fillers on almost none of Uhm's frames and sit on ordinary words or
silence, and Uhm (Desert Ant Labs' on-device classifier) runs half a second
late with a diffuse peak, so it can confirm an um but not place one.

Sound on a speaker's own track is judged against that speaker's own line,
halfway between the quiet end of their speech and the loud end of their
silence while the other person talks: -52 for James, -63 for Abrar on
episode 0, against -48 on the summed track. A soft um said over the other
person sits below the summed line and is still a sound on its own track;
and the floor of a locally recorded track is so low (-74, -84) that "floor
plus a margin" counts room tone as sound.

The acceptance test is not a transcription of the render. Both the verbatim
prompt and the plain model report fillers *at the joins* where ums were
removed — 40 of the plain model's 47 sat within a quarter of a second of a
cut — because Whisper hallucinates a filler at an abrupt discontinuity. A
level check just before each join cannot tell a leftover um from the tail of
the word before it. What works is cross-correlating each um's own source
audio against the rendered file around its join: absent at 60 of 65 on
episode 0, with the previous word running cleanly into the next.

Which setting is right is a matter of listening, so `variants.py` renders
every one as an mp3 with a list of what it cut, in that mp3's time, next to
it. Pick one, render it with `assemble.py --edl`.

## Levels

Each speaker's track is gated by *their own words*, plus any speech-level
sound the transcript has no word for, not by a threshold. A threshold gate
breathes and chatters on a quiet speaker; a gate that opens where the
transcript says they spoke does neither — and a gate that opened *only*
there muted a reply Whisper had dropped, so sound of 0.25 s or more at the
speaker's own speech level opens it too. The gated tracks are matched to
each other, summed and given a plain gain to -16 LUFS into a float file,
peaks and all. Only after the cut is the dialogue compressed (2:1 from
-14 dBFS RMS, 20 ms in, 400 ms out), limited and normalised. The
compressor is there because the limiter alone was doing the levelling:
raw speech peaks fifteen to twenty dB above its loudness, so a brickwall
at the ceiling worked five or six dB on every loud syllable with a 60 ms
release, and that was heard as the level ducking and recovering at every
onset — most of all at a cut, where a quiet tail meets a loud onset. Of
four chains measured on the same bus the slow 2:1 moved the gain least
from one 50 ms window to the next; a 2.5:1 from -17 rode it more than the
old limiter, not less. It runs after the cut so its gain state flows
across every join instead of being frozen at whatever it was either side
of the material removed, and the limiter is left with the odd plosive. The
cues arrive already levelled by `cues.py` — foreground at -16, bed at -30 —
so the relationship between voice and music is fixed in two files and
nowhere else.

Each join has its own crossfade. Across a pause, a chapter seam or an
editorial cut both sides are quiet and a 60 ms fade hides the change of
room tone; a filler cut sits right against a word and keeps 20 ms.

The whole mix is then limited, normalised once more, and *measured*. `qc.json`
holds measurements of the written files. See `THEME-MUSIC.md` for why not
the forecast.

A render that writes only some of the files (`--audio-only`, `--video-only`,
`--text-only`) keeps what the last render measured of the others, so
`qc.json` always describes everything in `out/`. Under `files` it holds, for
`episode.wav`, `episode.mp3` and `episode.mp4`, the size and the moment of
writing of the file that was measured and the time of the render that
measured it (`measured`). A partial run carries a file's rows over only
while the file in `out/` still has that size and that moment; rows about a
file that has since been written again, or is gone, are left out and the
run says so. (A `qc.json` from before `files` existed is trusted for a file
no newer than itself.) After `--audio-only` the video's rows are still
those of the video in `out/`, which still carries the earlier mix: the two
`measured` times tell which is the older.

A seam (the made close or opening of a part) is measured the same way. Its
file is measured as it will sit in the mix and given the gain that brings
it to the cut dialogue's loudness; after the master, its stretch of the
written file is measured again, beside the stretch the recording's words
take, and `qc.json` holds both under `seams` with the difference (`off`).
More than 1 LU apart is flagged OFF THE DIALOGUE'S LEVEL. Its picture is
set against the file it was laid from at three moments, as the talk's is
against the two-up.

The picture is measured too. The sound is cut from the edit list by one
route and the picture by another, and for seven episodes nothing compared
the two. The first episode with a moved passage went to review with every
frame after the move wrong and every other number right: levels, captions,
chapters. `assemble.py` now sets the finished video against the two-up at
moments spread across the episode and each side of every join where the
edit leaves the recording's order. At each, the frame the edit list asks
for (or its neighbour, since a seek lands within a frame) has to be closer
than the frames three and six frames and a second either side of it. A
wrong moment stops the run, after `qc.json` has recorded it (`picture`),
and `release.py` warns of it, which `approve` refuses.
`./tools/assemble.py <slug> --check-picture` runs it again on what is
rendered. It catches the picture of another moment, and a slip of three
frames or more where somebody is moving; between people sitting still a
slip looks the same as none. The lesson is the general one: a check on the words and
the sound says nothing about the picture, so each deliverable gets its
own measurement against the edit.

## The release

Assemble and clips make the media. `release.py` makes everything a
publisher needs to put it anywhere, from what they made, and writes it to
`out/` with `release.json` as the index. It renders nothing but a picture,
runs in seconds, and is safe to re-run.

- **Chapters in three shapes, from one list.** The render's own chapter
  times (the mp3's ID3 chapters, the video's cards) become `chapters.txt`
  in YouTube's description format, which YouTube turns into the chapter
  bar and the timestamp links, and `chapters.json` in the Podcasting 2.0
  shape that Apple, Pocket Casts and Fountain read. Podlove Simple
  Chapters, the form Spotify reads, are an element of the feed and are
  built from the same list there. YouTube wants the first chapter at 0:00,
  three or more, ten seconds apart; the release warns when they are not.
- **The transcript as WebVTT and as JSON.** The VTT carries a voice tag per
  cue, so Apple shows who is speaking when it changes; the JSON is for the
  episode page. The cues follow the caption rule with a longer line: never
  across a speaker change or a long pause, closed at a sentence end. The
  words are tidied for a reader, as `transcript.txt` now is: fillers out,
  "i" capitalised, a capital at the start and after a stop, and a filler's
  stop kept only when the same speaker said both. A cue opens with a capital
  only for a new speaker or a word the transcript capitalises mid-sentence
  elsewhere, because the site runs a speaker's cues together and a cue that
  merely wraps a sentence must not show a capital. The times are not touched.
- **A guid, minted once and kept in `episode.json`.** Every directory keys
  an episode on it; a guid that changes is a duplicate episode in every
  listener's app, so it is never derived from the title or the date.
- **The notes, in the shape AGE-61 asked for**: what, who, the chapters with
  times, what was mentioned, which of the ten questions it touched, where
  to find people, the standing footer. Written as `notes.md`,
  `description.html` in the five tags Apple allows (p, ol, ul, li, a),
  `description.txt`, and `youtube.txt` with the title and the description.
  The free text comes from a `notes` block in `episode.json` (a summary,
  links, guests, question numbers, tags), written by a person or by Claude
  from the transcript; the questions' own text is read from the site so it
  is typed once. Without a summary the notes build from the chapter list
  and the warning says so. `notes.afterword` is a paragraph for what
  someone on the episode wanted said and did not say on the day: it goes
  under the summary in every form of the notes, on the episode's page as
  "After the recording", and on the guest's review page beside the summary,
  so their approval of the round covers its words. A second recording
  spliced in before the outro is not built.
- **The clips, placed in the episode.** A clip's first surviving word is
  mapped through the edit list to the output's time, so a post can say "at
  6:52" and link there, and the feed can carry the clip as a
  `podcast:soundbite`. Each clip also gets a VTT of its captions in its own
  time, alt text for the platforms that take it, and a post text. The
  captions, burnt in by `clips.py` and written here, are the same cues
  (`eplib.clip_cues`) and show one person at a time. The transcript holds
  words in the order they began, so where two people talk at once their
  words alternate; read that way, a clip drew a cue per fragment on top of
  the one before and dropped fragments that looked like interjections
  ("We need", "MVC"). Each person's stretch of speech is now kept whole. Of
  two said over each other, the one mostly under the other is left out (or
  the interjection, when it is the speaker's next sentence that is the more
  talked over); where a line only begins over the last words of another,
  both are kept, and the first cue gives way once its last word has been
  lit. No two cues are on screen at once. A clip nobody talks over is
  captioned exactly as before. Its
  poster frame is written twice by `clips.py`: a PNG for the site, and the
  same frame as a JPEG (`clips/NN-slug.jpg`, listed as the clip's
  `poster_jpg`), the only kind Instagram takes for a Reel's cover; the
  release warns when it is missing, and the engine then lets Instagram use
  the first frame.
- **Episode artwork**, 3000 square and a 1400 JPEG, for the directories
  that show one beside the cover.
- **Every file with its size, type, duration and SHA-256**, so a publisher
  can tell a re-rendered clip from the one it posted and a feed can state
  the enclosure's length.
- **A day-by-day plan**: the episode on the release day, one clip a day
  after it, for a publisher to follow or override.

**Review, approval and the number.** An episode has no number until it is
approved (AGE-112): the number is on the title card inside the video, on
the art, in the YouTube title and on the site, and a guest who never
approved would otherwise leave a hole or force a re-render of everything
after. `episode.py review <slug>` puts the render as it stands in the
archive, under `episodes/<slug>/review/`, with a `review.json` that says
which round it is and which files changed since the last, and a copy of
that record at `guests/<id>/episodes/<slug>/review.json` for each guest `episode.json`
names (`"guests"`: their ids on the engine's Guests screen), which is where
the office finds it to show them (AGE-111). No further command is needed:
the engine's worker looks there every five minutes, and writes to the guest
that the round is ready and to the hosts with their page. Nothing goes to the media host,
whose paths are guessable by slug. The guest's notes come back the same
way: `episode.py notes <slug>` reads `guests/<id>/episodes/<slug>/notes.json`, puts each
confirmed cut into `removals.json` as the phrase `cut.py` takes, and fills
`notes.guests` with the name, line and link they gave the office; re-cut,
and review again. `episode.py approve <slug> --release YYYY-MM-DD`
(`office.py`) then reads each guest's `guests/<id>/episodes/<slug>/approval.json` and
refuses an episode whose guest has not approved, approved another round,
or whose `edl.json` is not the one that round reviewed (`--despite-guests`
waives that, and the record says so); drops a clip the guest vetoed; mints
the number, one more than the highest on a staged episode in the archive
or an approved one here (`--number N` picks another, never one on another
staged episode); redoes the render with it (`run --from cards`: the title
card, the mp3's tag, the art, the notes; `--no-render` when that was done);
records who approved the episode and when in `episode.json` with the hash
of every deliverable and of each guest's approval; sets the release date
the plan counts from; and refuses while the release carries a warning.
`episode.py stage <slug>` then puts the approved episode in the right spot
(`stage.py`), checking the guests' records once more, so a guest's episode
cannot reach the media host without their approval of the round that went
for review: the Riverside package, the edit as data and every deliverable
to the private archive bucket. The public files (mp3, clips, art,
transcripts, chapters) go from there to the media bucket behind
`media.agentsee.work` when a host presses "Publish its files" on the
engine's Episodes screen (`engine/media.py`): the workstation stages with a
credential that cannot write the media bucket, `staged.json` says
`"media_by": "engine"` and lists the public files with their hashes, and the
engine copies exactly those, checked against the hashes the approval
recorded, deleting nothing and overwriting nothing unless the host ticks
"replace". Until then the episode waits on that screen and the hosts have a
mail about it. `stage --media` puts the public files from the workstation
as it used to, with the podcast token and a person at the screen, for a day
the engine is down. Both buckets are declared in `infra/podcast/`, an
OpenTofu root of its own with its own token and state.

**The gates for a recording in parts (AGE-168).** Once an episode has parts
it is the record of what was reviewed and nothing else: `review`, `approve`
and `stage` each refuse it, name its parts, and ask the archive nothing
(`split.whole_refusal`). What was there before, its round and its guest's
approval, is read as before. Each part is approved and staged as the
episode it is, one command to a part:

    ./tools/episode.py approve ep11 --release 2027-01-05      # refused, and says when each part would go out
    ./tools/episode.py approve ep11-1 --release 2027-01-05
    ./tools/episode.py approve ep11-2 --release 2027-01-12
    ./tools/episode.py stage ep11-1
    ./tools/episode.py stage ep11-2
    ./tools/episode.py split ep11 --undo                      # the way back: ep11 is one episode again

The way back from a split is `split <slug> --undo` (`split.undo`): the
recording's `episode.json` lists no parts again, so it can be cut, sent for
review, approved and staged as itself, and the refusals above name the
command. It is refused while a part is staged, approved, or out for review
with a guest, and says which part and what to do first (set it aside on the
engine, take the parts back from the guest there, then remove the part's
folder). It removes no folder: it names the ones still there, and a new
`split` waits until they are gone.

A part's guests are its recording's. `approve`, `stage` and `review` take
them as the ones the part's `episode.json` names together with the ones the
recording's names (`stage.guest_ids`), so a part that names nobody is not
passed as the hosts' own while the recording has a guest: it is refused
until the guest is named in the part, asked (`review`) and has approved
(`stage.unnamed`). The approved record names every one of them, which is
what the engine reads.

A part takes its release date from the hosts: there is no default, and
nothing requires a week between two parts. Asked to approve the recording
itself with a `--release`, the refusal is preceded by the proposal: that
date for the first part not yet approved and a week more for each after it,
with the command that would give each part its date. Nothing of a proposal
is recorded; it stands only when a host types it into that part's `approve`,
which says every part's date again (approved, given now, proposed) before
it writes anything. One `approve` is one part because it is one number, one
render and one record, and because a later part is often approved weeks
after the first. Approved again without `--release`, a part keeps its date.

A part is never released before the part ahead of it. `approve` refuses a
part while the part ahead is not approved, and refuses a date earlier than
the part ahead's or later than the part behind's (the same day is not
before); `stage` holds the approved dates to that again, since a date can
move after the part behind was approved (`split.sequence`). Numbers follow
the order the episodes go out in, not the split. They are minted as any
episode's, one more than the highest approved here or staged in the
archive, at the part's own `approve`: another episode approved between two
parts takes the number between them, so part two of `ep11` may be episode
13. A part's number must be above the part ahead's, and `approve` refuses a
part whose minted number and date would put it out of order with any other
numbered episode (`office.out_of_order`); `--number` is the hosts' word on
that and is held only to the parts either side. The number is frozen once a
post is out, as for any episode (`engine/arrive.py`); until then a part
whose date moves is approved and staged again, with no second signature.

What clears a part is more than what clears another episode. The guest's
and the hosts' approvals are of the part's own round, made on the page for
all the parts (`engine/parts.py`). The proof is worked out again from the
files on disk at `approve` and at `stage`, and held to the one the part's
review record carries, which is what was signed (`split.gate`): a part
reviewed as an unchanged slice that is not one now (a cut added, a seam
where none is allowed, the recording cut again or sent for review again),
and a part before which more of the round is left out than its record
showed, are refused with the reason. The guest's signature is over that
record: the hash they signed is the hash of `out/review.json` on this
machine. And where they were shown the part as unchanged, so that it stands
on their approval of the whole recording, their approval of the part cites
that one by archive key and by hash (`split.parent`); `approve` and `stage`
read the cited object and refuse unless it is those bytes, is of the round
the part was split from, and signed the recording's own review record,
whose edit is the one the part was sliced from (`stage.cited`). The waiver
`--despite-guests` covers these as it covers any guest's record, and is
recorded; the order of the parts and the refusal of the recording itself
cannot be waived. A recording split before it was ever reviewed has parts
its guest reviews in full, and so has a part cut after the split: their
approvals cite nothing (`split.parent` names the recording and its round,
and no approval), and no gate holds them to the approval of the whole
recording, here or on the engine. The hosts' own recording has no guest and
no review; its parts are approved and staged like any episode of theirs,
held to their order and to the hashes of their deliverables.

`approve` reads the archive as it is when it runs and records what it
finds. A guest who signs a new round after an approval (a cut they asked
for) has changed their approval since `approve` read it: `stage` refuses
that, because it stages what was approved, and approving again is the
answer, for a part and for any episode. So `approve` itself is never
stopped by what an earlier `approve` recorded.

`approve` records, in the part's `episode.json`, `approved.split`: `{"of",
"part", "parts", "round", "verdict", "checked"}`, the proof as it stood; and
on a guest's entry `"cites"`: `{"slug", "round", "approval", "sha256"}`, the
approval of the whole recording theirs stands on, when it stands on one.
`stage` refuses a part whose approval has no `split` (made before these
gates).

The recording is archived once. A part's tracks are links into the
recording's folder, so every part names the same objects, and they go under
the recording's slug, `sources/<of>/riverside-timeline.zip` or
`sources/<of>/tracks/<file>`, never under a part's. The first part staged
sends them and leaves `archived.json` in the recording's folder (`{"slug",
"source": {"at", "by", "files": {key: {"sha256", "bytes"}}}}`); a part
staged after that finds the record, asks the archive by HEAD whether each
object is there at that size with that hash, and sends none of it, or all
of it again when one is not. Every part's `staged.json` says where the
recording is, as `"source": {"of", "by", "at", "files": {key: sha256}}`. An
episode that is not a part sends its recording under its own slug as
before and has no `source` in its staged record. `--no-source` leaves
nothing out, for a part or any other episode: it only lets a staging go
ahead when the recording is not on the machine to send. Nothing on the engine
reads `sources/`: it is the copy kept against the loss of the workstation.

On the engine each part arrives by itself, and a later part still under
review, held or not approved holds nothing up (`engine/README.md`, "How an
episode arrives").

What the office writes and the pipeline reads, under `guests/<id>/` in the
archive: `guest.json`, the engine's record of the guest (`name`,
`shown_name`, `bio`, `link`, `tz`); and, for each episode of theirs, under
`guests/<id>/episodes/<slug>/` (AGE-166: a review, its notes and its approval
are a guest's and an episode's, so two episodes, or the parts of one
recording, do not write over each other): `notes.json`, their review notes,
`{"guest", "slug", "rounds": [{"n", "slug", "at", "sent", "notes": [{"at", "t", "text",
"sent", "remove": {"phrase", "near"}, "confirmed"}]}]}` (`t` the moment in
the episode the note is about, in seconds, when there is one; `sent` when
the guest sent the round's notes to the hosts; a cut confirmed as the
words to remove); `approval.json`, their approval, `{"at", "review":
{"slug", "round", "sha256", "files"}, "episode": true, "clips": {"vetoed":
[...], "kept": [...]}, "signature": {"name", "address", "at", "ip", "ua",
"sha256"}}`, a vetoed clip named as the review's `release.json` names it
(its file, slug, title or index), the hash that of the review record
approved, and `approval.html` the signed copy beside it (`engine/review.py`).
Until AGE-166 these three and `review.json` sat straight under `guests/<id>/`,
one to a guest. `stage.py` (`guest_record`) reads the episode's folder and then
the old address, where an approval counts only for the episode it names and of
the notes only this episode's rounds, so an episode approved before still
passes `approve` and `stage`; the approved record keeps the key the approval
was read from (`approved.guests[].approval`) beside its hash, and the engine's
arrival looks in both places for the bytes with that hash. `review` writes the
round to the episode's folder only. `engine.py reviews --carry` on the engine
copies the old records into place (`engine/README.md`).
A note a host leaves from the engine carries `"by"` with the host's name
and lands in the same `notes.json`. The hosts' own approvals of a round
go beside the render, `episodes/<slug>/review/hosts.json`, `{"slug",
"round", "sha256", "hosts", "approvals": [{"host", "who", "at", "ip", "ua",
"sha256"}]}`, the hash that of the review record; `approve` and `stage`
refuse a guest's episode until every host in `engine/config.json`'s
`hosts` has approved the round there. A host who has approved can go
ahead without the other from the same page, for the weeks one is away:
their entry then carries `"forced"` with the time, and that one approval
is enough for that round.

**One host and a guest.** An episode one host records alone with a guest is
an ordinary guest's episode with two tracks: ingest seats the guest on the
right (by the show's seats, whatever a timeline's own layout says, as for
every guest's episode; Riverside's is kept as `riverside_centre`), the two-up and the clips are the two-person ones, the notes and the
episode page list who was on a track, and the title card's credits are the
hosts on the tracks (`show.credits`; `"hosts"` in `episode.json`, or
`cards.py --hosts`, says otherwise). The approval is the guest's and the
host's, who goes ahead without the other as above.

**A Seymour of their own (AGE-159).** A guest may claim one of the eye's
poses or chains in the office, with their approval or later, and it is the
eye of their episode. The office writes `guests/<id>/claim.json`, `{"guest":
{"id", "name"}, "kind": "pose"|"chain", "name", "at", "by", "how", "review":
{"slug", "round"}, "history": [...]}`: what the guest holds today (`kind`
and `name` are null once it is given up), who made the claim and when; a
swap rewrites it. `approval.json` carries what they held when they signed,
as `"seymour": {"kind", "name", "at", "how"}` or null, and is never
rewritten. `episode.py notes` and `approve` put the claim into
`episode.json` as `"seymour": {"kind", "name", "owner": {"id", "name"}}`,
from `claim.json`, or from the approval when there is no `claim.json`; with
two guests it is the first one `episode.json` names who holds one. `notes`
leaves an approved episode alone, so a swap after approval reaches the
episode only if it is approved again; `approve` renders again when the
claim is not the one the render in hand was drawn with. Everything that
draws the mark for the episode asks `show.face()`:

| Where | With a pose | With a chain |
|---|---|---|
| Title card (`cards.py`) | wakes through `intro`, lands on the pose where it would land on `alert` | wakes to attentive, then plays the chain and holds where it ends |
| Chapter cards (`cards.py`, `assemble.py`) | the pose | the chain's last pose; a chapter card is a still, so the chain does not play there |
| Over the talk, after the title card and every chapter card (`cards.travellers`, `assemble.py`) | leaves the card for the top left corner, turns to attentive on the way and back into the pose, holds, fades | leaves the card for the corner, plays the chain at its own pace, holds, fades |
| End card (`cards.py`) | holds the pose, then goes to sleep | plays the chain twice, then goes to sleep |
| Thumbnail (`assemble.py`), episode art (`release.py`) | the pose | the chain's last pose |
| Clip plate, and so every clip and poster (`clips.py`) | the pose | the chain's last pose |
| The episode's page (`site.py`) | beside the guest, moving | beside the guest, playing |

The eye over the talk is there because a card shows him for under three
seconds and holds him still: a guest with a chain saw it move twice in an
episode. When a card ends he stays, glides from where the card drew him to
the corner in 0.6 s, plays, holds a second and fades in half a second
(`cards.TRAVEL`); about three and a half seconds for a short chain. The
sclera is filled, and a soft roundel of the card's black travels behind
him, because his lines are cream and a wall can be too. The card's length
does not change. The frames are PNG sequences with alpha under
`cards/travel/`, made again when the claim or a card's layout changes, and
`qc.json` records them as `travel` (`cards`, `seconds`, and `off`: cards
whose own eye the first frame does not sit on). The hosts' own episodes
have none.

The stills under `cards/` are kept from render to render, so
`cards/face.json` records whose eye they were drawn with, and a change
removes the chapter cards and the clip plate to be drawn again. The art's
signature in `release.json` carries the claim for the same reason, and
`release.json`'s episode carries `"seymour"`. An episode whose
`episode.json` has no `"seymour"` renders exactly as before. The engine
also mirrors the whole board to `seymour/claims.json`, which `episode.py
claims` (and `notes`, and `approve`) brings to `build/seymour/claims.json`
for `tools/site.py`: each owner's name under their pad on `/seymour/`
(`public/assets/seymour-claims.js`), a guest's once their episode is on the
site. A claim made or swapped after an episode is staged shows on the site
after `episode.py claims` and a run of `site.py`.

What the pipeline writes for the office: `review.json` as above, one for each
guest and episode, and the
render itself under `episodes/<slug>/review/`, which the office streams to
the guest through signed links. The hosts' own episodes name no guest and
go straight from `approve` to `stage`. A Worker on a route in front of
the media host serves the bucket and writes one row per request to Analytics
Engine, the address hashed at the edge; `infra/podcast/workers/README.md` maps
the columns the download counting is done from. It refuses an
episode whose files changed since the approval, carries every object's
SHA-256 as metadata so a re-run puts only what changed, and records what
went where in `out/staged.json`. The R2 token comes from the vault through
`op run`; boto3 lives in `build/venv-stage`. `review`, `notes`, `claims`,
`approve` and `stage` touch only the private archive, and ask nobody on a
workstation that holds the archive service account's token: they go through
`tools/archive.env` and a token that cannot reach the media bucket
(`docs/CREDENTIALS.md`, "The archive account"). Without that file, and for
`stage --media`, it is `tools/stage.env`, which asks a person at the
screen. Until an
episode is staged its masters exist on the workstation only, so keep the
Riverside package.

Every time in it is the output's, the one the mp3 and the mp4 share. The
show's own words (name, people, URLs, the footer) are in `tools/show.json`,
typed once; the mp3's album tag reads it too. The name is not settled
(AGE-59), and the description is a placeholder the release warns about
until it is written.

### On the site

`tools/site.py` puts every staged episode on the site: `public/podcast/feed.xml`
(RSS 2.0 with the itunes and podcast namespaces: enclosure, guid, chapters,
both transcripts, the people, a soundbite per clip), `public/podcast/` (the
show, how to listen, the directories that list it (`directories` in
`tools/show.json`), the episodes) and `public/podcast/<slug>/` (the player,
chapters that seek it, the links and questions from the notes, the moments
that went out as clips, each with its Short on YouTube once it is public, the
people, the transcript folded, the episode's own link on YouTube, Apple
Podcasts and Spotify once `tools/directories.py` has found it, the show's
link there until then). It takes an
episode only when `out/staged.json` matches the release (and, when the
staging left the public files to the engine, once the media host answers
for its mp3), so nothing on the
site points at a file that is not on the media host, and only once its
release date has arrived (London time): until then the show page names it
with its date and it has no page and no feed item. Going live is a run on
the day, a commit and a push; `--as-of` previews a later day. The masthead, the
classifieds and the footer are lifted from `public/index.html` when it runs,
so the mark has one copy. Output is deterministic; commit what it writes and
the push deploys it.

Apple wants a non-zero integer in `itunes:episode`, so episode 0 carries none
and takes its place from its date. The feed's dates are the release dates
from `episode.py approve --release`, at 06:00 London time. The one script the
pages add, `assets/player.js`, makes a time link seek the player; without
JavaScript the link is a time. The CSP in `public/_headers` allows media from
`media.agentsee.work` and nothing else that is not first-party. Short links,
`agentsee.work/p/<id>`, one per post, are a second Worker on the zone: a KV
lookup, a row in Analytics Engine, a 302. They are how a click back from a
platform is attributed without a tracking parameter on the page.

### Into the engine

What happens after staging is the engine's, in `engine/` (its README is the
map; the design is AGE-69). `engine.py ingest <slug>` reads `release.json`
and `staged.json` into a SQLite ledger; `engine.py plan <slug>` turns the
release's day plan into one post per asset per account, text drafted and cut
to each platform's budget, a short link minted per post (`agentsee.work/p/
e1xc02`: episode 1, X, clip 2) so every click back is counted at the edge;
nothing of the episode is sent until a host has read that plan on the
episode's page and confirmed it (`engine.py confirm <slug>` does the same);
the publisher then sends what is due through one adapter per platform: YouTube
(upload, `publishAt`, captions, thumbnail, playlist), then X, Bluesky and
Mastodon at the post's hour (the art or the clip, then the post, each in
its platform's way), and makes a card for a person to post everywhere else
until that platform's adapter exists.
`engine.py collect` reads back what everything did, daily: the edge's log
into listens (the IAB's: one listener, one file, one day, a minute of it,
no bots) and clicks, and each platform's counts into dated snapshots.
`engine.py serve` is the screens: Episodes, Posts, By hand, Reach,
Audience, Health.

The engine's home is the mail box, behind a Cloudflare Tunnel with Access
in front (`engine/home/README.md`). It has no `build/`, so `stage` now
archives `staged.json` beside `release.json`, and the engine's worker finds
a staged episode there and runs the ingest and the plan itself, with checks
and a host's button for what it will not decide, and then waits for a host
to confirm the plan before anything is sent (`engine/arrive.py`; the
engine's README, "How an episode arrives"); an adapter that needs a file fetches it from the
archive on demand, checked against the hash the ledger holds; and the
ledger itself is copied to the archive nightly, which is what a rebuilt box
restores from.

## What bit, in order

**The venv's python is a symlink to the system python.** `transcribe.py`
re-executes itself under `build/venv-transcribe` if it is not already there,
and the first version compared resolved executable paths — which are the same
file. Compare `sys.prefix`, not the binary.

**ctranslate2 loads CUDA through the dynamic loader, not pip.** The cuBLAS
and cuDNN wheels install fine and are then not found. The script puts their
`lib/` directories on `LD_LIBRARY_PATH` and re-executes once; the variable is
read at process start, so setting it in-process is not enough.

**A mono file duplicated into both channels measures 3 dB louder.** BS.1770
sums channel energy, so dialogue normalised to -16 as mono comes out at -13
once it is in a stereo mix next to cues that were levelled as stereo. The
dialogue goes in at -3 dB and the final pass measures the file anyway.

**`loudnorm` leaks its internal sample rate.** Known from the cues, hit again
in the first proof render: 96 kHz audio in an MP4 because `-ar` was not
passed. Every ffmpeg call here states the rate.

**xfade's offset is where the second input starts.** Not where the fade is
centred. The two-up has to start at exactly the second the dialogue audio
does, so the offset is `--dialogue-in` and the fade runs *after* it, over
the first word, rather than before it.

**The aligned MP4s in the timeline package have no audio stream.** So the
WAV cannot be checked against its own video by correlation, and the two
WAVs cannot be checked against each other either: both hosts wear headphones,
so there is no bleed to correlate. The XML's offsets are the alignment, and
ingest records them rather than assuming zero — on episode 0 one track starts
two frames late, on episode 1 three.

**The aligned MP4s downloaded one by one do have it.** A person's Aligned
video carries their own audio (AAC, mono), and that is what lets ingest place
the WAV against it now that there is no XML (What Riverside is for, above).
The audio is decoded once from the top and windowed in memory: a seek into a
file's padding is not to be trusted to land where it was asked.

**A panel cut from the middle of a camera is right only for someone who
sits in the middle.** With three people each panel is a third of a camera's
width, and a head with headphones fills most of that. Episode 7's guest sat
to one side and moved: his face was cut by the edge of his panel for 30% of
the kept time, and the hosts' for under 1%. `frame.py` finds each face twice
a second (YuNet in OpenCV, `build/venv-frame`; about three minutes for a
fifty-minute recording, kept in `mix/faces.json`) and plans where each
person's slice sits:

- **One place per section**, a section being what plays between two cards,
  so the framing changes behind a card. A passage `cut.py` moved is a
  section of its own. The place is the middle of where the face was over the
  section's kept time. On episode 7 this alone took the guest's face from
  whole in its panel 70.1% of the time to 97.9%.
- **Still within a section, unless the face leaves for good.** When the face
  is cut by the slice's edge for more than fifteen seconds (`frame.LEAN`)
  the section is divided there, each part gets its place, and the slice
  glides between them over two seconds. A lean and back is left alone.
  Episode 7 has two glides, both the guest's, and reaches 99.4%; following
  every six-second lean made nine glides for 99.7%, which is a camera that
  will not sit still.

`assemble.py` builds the two-up from the plan (the crop's x is an expression
of time, so it is one encode as before), rebuilds it when the plan changes,
and records `framing` in `qc.json`: per person, `sections`, `glides`, and
the share of kept looks with the face whole in the panel from the middle of
the camera (`whole_before`) and as planned (`whole_after`). A clip's panels
are wider than tall, so `clips.py` takes one place per person for the whole
clip, the face's middle across the panel and 45% of the way down it.
`./tools/frame.py <slug> --sheet` draws `mix/framing.png`: each camera at
eight moments with the middle slice in red and the planned one in green.
Without the venv the render warns and cuts from the middle. Height is not
planned: a panel of the episode is the camera's full height, so someone who
sits low stays low.

**720p.** Both cameras recorded at 1280x720, which is a studio setting as
much as a camera limit. The two-up upscales each panel by half to fill
1080p, as Riverside's own layout does. The clips do not upscale at all: two
1080x675 crops of a 720p frame fill the plate's 4:5 band exactly, which is
why the plate's band is 4:5 and not the 16:9 it started as.

**Do not tell Whisper the names.** The obvious fix for "Agency" and "Abra"
is an `initial_prompt` with the show's vocabulary, or `hotwords`. On episode
0 the prompt cost 40% of the words — whole chunks skipped, and the prompt
itself transcribed as speech on line one — and hotwords alone cost a third,
with a different third each run. The clean decode is stable at 1,431 words.
Spelling is fixed afterwards, deterministically, by `fixes` in episode.json,
which loses nothing and is diffable.

**Whisper samples where it is unsure, so fillers fixes the seed.** A segment
that fails Whisper's quality thresholds is decoded again at a higher
temperature, by sampling. Unseeded, seven runs on episode 0 gave one host's
track five different results, all at one murmured spot ("When... Mm. Mm. Yeah."
at 7:52), and erm's cut list varied too (7 November 2026). `fillers.py` and
`verbatim_words.py` now seed CTranslate2, and three runs of fillers came out
byte-identical. The seed holds on this machine; another GPU or library version
may pick different words at such a spot, and any re-run can differ from words
made before the seed. So running fillers again can still change an existing
episode's transcript, captions and clips. To re-render, start at `--from cut`
or later, which keeps the words.

**Approval holds the deliverables to their hashes.** Anything that changes one
afterwards, a re-run of fillers or a change to the release's text, makes
`stage` refuse with "the deliverables are not the ones approved". It fails
safe, but the files in `out/` are already overwritten by then, so do not re-run
an approved episode unless it is going to be approved again.

**The pipeline's own `pkill` matched the shell that ran it.** A background
command that kills "transcribe.py ep0" and then starts transcribe.py ep0 kills
itself, with exit 144 and no message. Kill by pid, or not at all.

**A two-way conversation leaves almost no silence.** Nine minutes of
episode 0 had one gap over 1.5 seconds. So pause-closing barely applies,
and a chapter card cannot be placed by a rule that looks for a seam near a
time: the seam-finder preferred any sentence-ending gap within 25 seconds,
and put one card in the middle of a sentence and another 24 seconds late.
Where a section starts is an editorial judgement made by reading the
transcript, so `chapters.json` now quotes it: `at` is the first words of
the section and `after` the last words of the one before, matched on the
speaker's own run of words, and the card goes between them with whatever
was said in between ("nice, cool, yeah", a handover question) dropped. The
person or agent writing the file reads the transcript and chooses the
sentences; the tool only finds the quiet point either side of them. A
phrase that is not there, or is said twice, stops the cut with a message
rather than guessing.

**A clip edge must snap to the word, not the speech stretch.** The first
version moved an end to the end of the stretch it fell in, which in a dense
conversation is the end of the paragraph, a minute later.

**`python3 -I` does not see user-site packages.** numpy, scipy, soundfile
and Pillow are installed for the user, not the system, so an isolated
interpreter reports them missing. The tools run as plain `python3`.

**Measure silence against the floor, not the speech.** Speech minus 28 dB
was below the noise floor of two summed mic tracks, so almost nothing was
silent and one pause in nine minutes was closed. Floor plus 14 dB found the
pauses that are actually there.

**Level the speakers before measuring.** The tracks come as each microphone
recorded them. On the first guest episode one host's track was 22 dB under
the guest's, the one line for silence was drawn from the loud track and its
room, and most of the quiet host's words sat below it: they were not
protected as sound, and the pause rule removed the greater part of 722 of
his 2,987 words while the transcript and the level checks looked fine.
`cut.py` now brings each speaker to the loudest one's speech level before
it sums them (`levelled_db` in the edit list's stats). After a cut, count
the words a pause cut removes: there should be none.

**Whisper's span for a stammered word can be a second long.** Removing it
takes the word before. Cap a removal at a plausible length for the word and
skip it otherwise.

**Trim video by frame count, not by seconds.** `trim=start:end` keeps every
frame whose time falls inside the range, which rounds each stretch up to a
frame. Seventy stretches put the picture a quarter of a second behind the
sound by the end of the episode. Each stretch now gets the number of frames
the cumulative output time says it should, so the drift can never exceed
half a frame.

**loudnorm goes dynamic when linear would clip, and says nothing.** The
linear mode is the one that leaves dynamics alone, and it silently switches
to dynamic — landing a dB or two short of the target — whenever the gain it
needs would push the true peak past the ceiling. Raw dialogue needs twenty
dB. The normaliser now applies the gain and limits the peaks in a pass of
its own, then measures, then lets the linear pass do the last fraction of a
dB with headroom to spare.

**`alimiter=limit=-2dB` limits at 0 dBFS.** The option is linear and takes
no suffix; the suffix is swallowed and the limit becomes 1.0. It is also a
sample-peak limiter, and true peaks overshoot a sample limit by up to a dB.
The normaliser passes a linear value 2.5 dB under the true-peak ceiling,
turns `level` off so the limiter does not quietly raise the level to its
limit, and repeats until the residual gain will keep the true peak under
the ceiling. Measure the true peak after limiting; do not assume it.

**libass wants a static font.** The site ships Newsreader as a variable
woff2. `clips.py` instances it once, at a reading weight, into `build/fonts/`.

- **Two files called `chapters.json`.** The one at the episode root is the
  input: titles with the quoted words they start at. The one in `out/` is
  the release's output: Podcasting 2.0, with times. Edit the first.

## Operating it

Each venv is rebuilt from its pinned file in `tools/requirements/`: a full
`pip freeze` of the venv the approved episodes were made in, on Python 3.14.4
and Ubuntu 26.04, Linux x86_64. Each file's header says what was asked for.
`system.txt` records what the system Python had; most of that is apt's, so it
is a record to compare against rather than a lock. To move a version, change
the venv on purpose, run an episode through it, and freeze it back over the
file, keeping the header.

```sh
python3 -m venv build/venv-erm            # Whisper with fillers kept, erm's acoustic passes, align's CPU fallback
build/venv-erm/bin/pip install -r tools/requirements/erm.txt
python3 -m venv build/venv-align          # the forced aligner, GPU build of torch
build/venv-align/bin/pip install -r tools/requirements/align.txt
python3 -m venv build/venv-transcribe     # only needed without erm
build/venv-transcribe/bin/pip install -r tools/requirements/transcribe.txt
python3 -m venv build/venv-stage          # boto3, for staging
build/venv-stage/bin/pip install -r tools/requirements/stage.txt
python3 -m venv build/venv-frame          # OpenCV, for finding faces: where each panel looks
build/venv-frame/bin/pip install -r tools/requirements/frame.txt

./tools/episode.py new ep1 ~/Downloads/ep1 \
    --title "Running our own mail server, on purpose"   # a folder of track downloads; --guest <id> and --names
                                                        # <file prefix>="Full Name" per guest; approve mints the number
./tools/episode.py run ep1
./tools/cut.py ep1 --show                  # read the edit before trusting it
./tools/clips.py ep1 --propose 8           # then write clips.json, and
./tools/clips.py ep1
./tools/release.py ep1                     # after a notes block in episode.json; see The release
```

`tools/README.md` has every option. On a 32-thread machine with the 2080 Ti
a nine-minute episode runs from the transcripts to the deliverables in
about nine minutes, two of them the animated cards: both tracks go through
erm at once (90 s), the aligner runs on the GPU (20 s), the picture is one
encode (under 3 min), and the clips render in a pool alongside it (60 s).
The picture is encoded by the card's NVENC when ffmpeg can reach it
(`--cpu-encode` forces x264): episode 1, forty-six minutes recorded and
thirty-seven cut, took 44 minutes to assemble on x264's slow preset, 35 of
them the two 1080p encodes. NVENC's quantiser is calibrated against x264
by PSNR (cq 24 for the deliverable, 20 for the two-up). The episode's
graph opens the two-up once per chapter, seeked to it and read only across
it: one trim branch per kept stretch made every frame visit all 680 of
them, and one select per chapter over a single decode let the decoder run
the whole file ahead of the encoder — fifty gigabytes of frames waiting on
the concat, and the machine out of memory. A clip's renderer seeks the
source the same way; it used to decode forty minutes of 1080p to reach a
clip near the end, and six clips now take a minute instead of four. The
audio stage of a long episode is the next thing to look at: twelve
minutes, most of it loudness passes over the full length.
Re-running the transcription is not bit-reproducible — Whisper on the GPU
returns a word or two more or fewer each time, and the cut moves by a
second — so a chosen edit is re-rendered with `episode.py run <slug>
--from cut`, not from the start. The two conventions worth adopting on
record: say a slate ("rolling", "that's a wrap") so `cut.py --slate-in
rolling --slate-out "that's a wrap"` finds the edges, and set the studio to
1080p before pressing the button.
