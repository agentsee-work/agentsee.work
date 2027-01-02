#!/usr/bin/env python3
"""
The four listening rounds that found Seymour's voice, as pages on the site (AGE-173).

    ./tools/voicerounds.py            # writes the pages; fails if a sound a page plays is missing
    ./tools/voicerounds.py --audio    # first makes the sounds the pages play, from build/seymour-voice/
    ./tools/voicerounds.py --check    # exits 1 if a page is stale or a sound is missing, writes nothing

Seymour is the show's eye. When a long recording goes out in parts, he closes one part and opens the next
in a generated voice, and that voice was chosen over four rounds of listening on 1 and 2 January 2027. The
rounds were pages on James's workstation, under build/seymour-voice/ (untracked), made by the scripts now in
tools/voice/. This puts what was heard in each round on the site, in the site's own look:

  public/seymour/voice/index.html            the four rounds in a paragraph each
  public/seymour/voice/round-N/index.html    a round: what was asked, what was heard, what James said,
                                             and what changed next
  public/media/audio/seymour-voice/*.mp3     the sounds, with --audio: each the very file that was played
                                             in the round, as an mp3 (64 kbit/s, mono as the
                                             voices were)

Everything said on a page is in this file: ROUNDS below. A sample's label and numbers are the ones the
round's own page carried. Rounds two and three were live mixers on the workstation (a slider between the
voice and the robot under it); the site carries their fixed picks, and the one setting James chose on the
mixer, as plain players, and says so.

The masthead and the footer are lifted from public/index.html by tools/site.py's own function, so the mark
has one copy. The pages keep the site's rules: first-party only, no script of their own, nothing fetched
until a player is pressed. Output is deterministic: a re-run with nothing changed writes nothing new.

--audio needs ffmpeg and the round folders under build/seymour-voice/. It never writes there. A sound that
already exists in public/ is left alone, so the committed files are the record once build/ is gone.
"""

import argparse
import html
import importlib.util
import pathlib
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
PUBLIC = ROOT / "public"
SOURCE = ROOT / "build" / "seymour-voice"
SOUNDS = PUBLIC / "media" / "audio" / "seymour-voice"
SOUNDS_URL = "/media/audio/seymour-voice"
PAGES = PUBLIC / "seymour" / "voice"
BASE = "https://agentsee.work/seymour/voice/"
ISSUE = "/issues/11-voice"
CSS = "/assets/voice.css?v=1"
DATED = "2 January 2027"
TOOLS = "https://github.com/agentsee-work/agentsee.work/tree/main/tools/voice"


def site():
    """tools/site.py, loaded by file: its name is the standard library's too."""
    spec = importlib.util.spec_from_file_location("agentsee_site", ROOT / "tools" / "site.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# ─── the words ───────────────────────────────────────────────────────────────
# The two drafts that were spoken. Seam A is what every voice says in rounds one to three; the confirmed
# words are seam B without its sentence about a generated voice, and are what the takes and round four say.

A_CLOSE = (
    "That's where part one ends. I'm Seymour, the show's eye, and my voice is generated. Marcus, James and "
    "Abrar have got as far as passkeys. Part two picks up with app attestation, and ends on why security is "
    "one of the best places to start. See you there."
)
A_OPEN = (
    "This is part two. I'm Seymour, the show's eye, in a generated voice. The guest is Marcus Ramsden, a "
    "software engineer who builds mobile apps and the backends behind them, now in health tech. Part one "
    "covered what broken means in cryptography, why the basics matter more when agents write the code, and "
    "passkeys. Here's James."
)
D_CLOSE = (
    "We'll stop there, at passkeys. This was part one of two, with Marcus Ramsden. Part two: app "
    "attestation, where the holes will be, and the next generation. I'm Seymour, the eye. I'll keep watch "
    "until then."
)
D_OPEN = (
    "Part two. I'm Seymour, the eye. Marcus Ramsden is a software engineer on native mobile apps and the "
    "backends behind them, now in health tech. In part one: a rack of PlayStations, what it costs to break a "
    "key, relentless agents, and passkeys. Now, app attestation."
)
THIRD = (
    "Part three. I'm Seymour, the eye. Last time: the budget, the deadline, and the argument about the "
    "database. This time, what happened when it went live. I'll keep watch."
)

CHOSEN = "noir-cool-up4.5-f12 · carrier E2+B2 soft · wet 0.20 · lens off"


def words(pairs):
    return "".join(
        f'<blockquote class="line"><b>{k}</b> {html.escape(v, quote=False)}</blockquote>\n' for k, v in pairs
    )


# ─── the samples ─────────────────────────────────────────────────────────────
# (file on the site without .mp3, file under build/seymour-voice/, label, note)


def s(name, src, label, note="", tag=""):
    """One thing to hear: a label, a note, and its players, each (what it is, file on the site, file in build/)."""
    return {"label": label, "note": note, "plays": [(tag, name, src)]}


def both(name, src, label, note="", lines=("A1-close", "A2-open")):
    """The close and the opening of one voice or setting, under one label: `src` is the file's stem before
    __<line>.wav."""
    say = {"A1-close": "close", "A2-open": "opening", "D1-close": "close", "D2-open": "opening"}
    plays = [(say[line], f"{name}-{say[line]}", f"{src}__{line}.wav") for line in lines]
    return [{"label": label, "note": note, "plays": plays}]


# Round one: id, slug, what it is, how it was made. Those James named for more than a word also have
# their opening.
R1_VOICES = {
    "kokoro": [
        ("10", "kokoro-george", "warm and plain (male)", "Kokoro bm_george, speed 1.0", True),
        ("11", "kokoro-fable", "warm, lighter (male)", "Kokoro bm_fable, speed 1.0", False),
        ("12", "kokoro-lewis", "dry, low (male)", "Kokoro bm_lewis, speed 0.98", True),
        ("13", "kokoro-daniel", "plain (male)", "Kokoro bm_daniel, speed 1.0", False),
        ("14", "kokoro-emma", "warm and plain (female)", "Kokoro bf_emma, speed 1.0", False),
        ("15", "kokoro-isabella", "plain (female)", "Kokoro bf_isabella, speed 1.0", False),
        (
            "16",
            "kokoro-blend-george-emma",
            "neither a man's nor a woman's: two voices mixed",
            "Kokoro bm_george 60%, bf_emma 40%, speed 1.0",
            True,
        ),
        ("17", "kokoro-blend-lewis-fable", "dry, mixed (male)", "Kokoro bm_lewis and bm_fable in equal parts", False),
    ],
    "piper": [
        (
            "20",
            "piper-northern-male",
            "plain, regional (male, Northern English)",
            "Piper en_GB-northern_english_male-medium",
            False,
        ),
        ("21", "piper-vctk-p227", "dry (male)", "Piper en_GB-vctk-medium, speaker p227", False),
        ("22", "piper-aru-09", "plain (one of twelve speakers)", "Piper en_GB-aru-medium, speaker 09", False),
    ],
    "espeak": [
        ("30", "espeak-rp", "clearly synthetic on purpose", "espeak-ng en-gb-x-rp, rate 150, pitch 38", False),
        (
            "31",
            "espeak-rp-low-slow",
            "clearly synthetic on purpose, lower and slower",
            "espeak-ng en-gb-x-rp+m3, rate 138, pitch 28",
            False,
        ),
    ],
    "fx": [
        (
            "40",
            "george-lens",
            "George, larger and doubled",
            "10 through the lens: two semitones down, a close double",
            True,
        ),
        ("41", "george-small", "George as a smaller creature", "10, four semitones up with the formants", False),
        (
            "42",
            "george-vocoder",
            "George with a monotone robot under the voice",
            "10 with the robot effect under it (called a vocoder on the day)",
            True,
        ),
        (
            "43",
            "george-ring",
            "George with a ring modulator under the voice",
            "10 with a 58 Hz ring modulator under it",
            False,
        ),
        ("44", "blend-lens", "the George and Emma blend, larger and doubled", "16 through the lens", True),
        (
            "45",
            "lewis-vocoder",
            "Lewis with a monotone robot under the voice",
            "12 with the robot effect under it (called a vocoder on the day)",
            True,
        ),
        ("46", "espeak-lens", "espeak, softened", "30 through the lens", False),
    ],
    "designed": [
        (
            "50",
            "designed-warm-plain",
            "designed from a description: warm and plain",
            "asked for “A calm, warm British man in his fifties with a gentle Southern English accent. Plain and "
            "unhurried, quietly amused, like a late-night radio announcer. Natural, conversational, no drama.”",
            False,
        ),
        (
            "51",
            "designed-dry",
            "designed from a description: dry",
            "asked for “A dry, deadpan British voice with a Received Pronunciation accent. Mid-pitched, precise "
            "and level, with understated wit. Measured pace, matter-of-fact, never excited.”",
            False,
        ),
        (
            "52",
            "designed-character",
            "designed from a description: a character, not a person",
            "asked for “A small, curious, gentle character with a British accent, neither clearly male nor "
            "female. Light and slightly reedy, friendly and dry, speaking clearly at an even pace. A thoughtful "
            "animated creature, not an announcer.”",
            False,
        ),
    ],
}


def r1(group):
    out = []
    for vid, slug, what, made, opening in R1_VOICES[group]:
        label, note = f"{vid} · {slug}", f"{what}. {made}."
        if opening:
            out += both(f"r1-{vid}-{slug}", f"voices/{vid}-{slug}", label, note)
        else:
            out.append(s(f"r1-{vid}-{slug}-close", f"voices/{vid}-{slug}__A1-close.wav", label, note, "close"))
    return out


R2_PICKS = [
    (
        "1-lewis_E3-phase_wet030",
        "lewis · carrier E3 phase · wet 0.30 · lens off",
        "Round one's 45 again, nearest to it by measurement: the same robot at the level it sat under Lewis there "
        "(about 6 dB under the voice), retuned from 187.5 Hz to the bed's E, with Lewis slowed to 0.90 and given "
        "longer pauses.",
    ),
    (
        "2-lewis_E2+B2-saw_wet040",
        "lewis · carrier E2+B2 saw · wet 0.40 · lens off",
        "Lewis over the other kind of robot: a vocoder holding the bed's E and B together, a buzzing fifth under "
        "him instead of a single note, and a little more of it.",
    ),
    (
        "3-george+emma-0.5_E3-phase_wet035",
        "george+emma-0.5 · carrier E3 phase · wet 0.35 · lens off",
        "The ambiguous blend: George and Emma in equal parts, 159 Hz in both lines (inside the range where men's "
        "and women's voices overlap), one step further towards Emma than the blend of round one, with 45's robot "
        "held at almost that same pitch.",
    ),
    (
        "4-george+emma-0.6_E3-phase_wet035_lens",
        "george+emma-0.6 · carrier E3 phase · wet 0.35 · lens on",
        "Round one's 44 itself with the robot under it: George 60%, Emma 40%, through the lens (two semitones "
        "lower, doubled), slowed to 0.90.",
    ),
    (
        "5-lewis+emma-0.4_E3-phase_wet035",
        "lewis+emma-0.4 · carrier E3 phase · wet 0.35 · lens off",
        "Lewis made ambiguous: 40% Lewis, 60% Emma, 151 Hz and the narrowest pitch range of the blends, with the "
        "same robot.",
    ),
    (
        "6-noir-narrator_E3-saw_wet035",
        "noir-narrator · carrier E3 saw · wet 0.35 · lens off",
        "The described voice with a noir narrator's delivery that held its pitch best across the seam, with a "
        "vocoder on the bed's E under it so it is plainly made. It came out in a man's range, not in between. "
        "Asked for “An androgynous British narrator, neither clearly male nor female, mid-pitched. Dry, low-key "
        "and unhurried, like the voice-over of an old detective film. Calm, level, slightly husky, every word "
        "clear.”",
    ),
]

R3_PICKS = [
    (
        "1-noir-cool-up4.5-f12_E3-saw_wet035",
        "noir-cool-up4.5-f12 · carrier E3 saw · wet 0.35 · lens off",
        "The best guess before anyone listened. Round two's noir-cool, the same performance, 4.5 semitones up "
        "with formants 12% up: 151 and 159 Hz, formants half way between the workstation's men and women, the "
        "smallest move of any that lands in the aim. The robot is round two's noir pick's own, which now sits on "
        "the voice's pitch.",
    ),
    (
        "2-noir-narrator-up7.5-f12_E3-saw_wet035",
        "noir-narrator-up7.5-f12 · carrier E3 saw · wet 0.35 · lens off",
        "Round two's noir pick itself, moved into the aim: 7.5 semitones up with formants 12% up, 158 and 159 Hz, "
        "the steadiest pitch across the seam. A large move, so the likeliest to show the tool's marks.",
    ),
    (
        "3-noir-husky-up7.5-f12_E3-saw_wet035",
        "noir-husky-up7.5-f12 · carrier E3 saw · wet 0.35 · lens off",
        "Round two's noir-husky, the slowest of the three, 7.5 semitones up with formants 12% up: 157 and 154 Hz.",
    ),
    (
        "4-countertenor-s5_E3-saw_wet035",
        "countertenor-s5 · carrier E3 saw · wet 0.35 · lens off",
        "A new described voice exactly as the model gave it, the only one of 28 that came out in the middle "
        "untouched: asked for a countertenor speaking quietly, 152 and 159 Hz.",
    ),
    (
        "5-contralto-announcer-s19-up0-fdn9_E3-saw_wet035",
        "contralto-announcer-s19-up0-fdn9 · carrier E3 saw · wet 0.35 · lens off",
        "From the woman's side: a new described voice asked for as a low-pitched woman announcer at midnight, "
        "pitch as it came (159 and 164 Hz), formants lowered 9% to just past half way.",
    ),
    (
        "6-noir-cool-up4.5-f12_E4-phase_wet030",
        "noir-cool-up4.5-f12 · carrier E4 phase · wet 0.30 · lens off",
        "The first voice again with the robot an octave above it instead of on it: round one's robot (the one "
        "under 45) at E4 and at 45's level, which is the relation it had to Lewis.",
    ),
]


def picks(rnd, specs):
    out = []
    for stem, setting, why in specs:
        out += both(f"r{rnd}-pick{stem[0]}", f"round{rnd}/picks/{stem}", f"{stem[0]}. {setting}", why)
    return out


R3_TAKES = [
    (
        "take5",
        "Take of seed 5 · nearest to the chosen voice by measurement (distance 3.62)",
        "150 and 148 Hz against the chosen voice's 151 and 159. The forgiving recogniser wrote “paskey's” for "
        "passkeys in the close.",
    ),
    (
        "take47",
        "Take of seed 47 · distance 3.86",
        "147 and 156 Hz. The only take the forgiving recogniser wrote down whole.",
    ),
    (
        "take11",
        "Take of seed 11 · distance 4.72",
        "134 and 152 Hz: its pitch moves 2.3 semitones between the close and the opening.",
    ),
    (
        "take19",
        "Take of seed 19 · dropped",
        "Seed 19 is the seed the chosen voice itself was made with. With the new words the same description and "
        "the same seed gave a woman's voice, 216 and 223 Hz as made; moved up with the rest it is far above the "
        "aim.",
    ),
]


def takes():
    out = []
    for name, label, note in R3_TAKES:
        out += both(f"r3-{name}", f"round3/takes/{name}", label, note, ("D1-close", "D2-open"))
    return out


def r4(way, seeds, lines, label, note=""):
    """Round four's clips of one way of cloning: a label a text, a player a seed."""
    say = {"D1-close": "the close", "D2-open": "the opening", "T3-third": "the third text"}
    return [
        {
            "label": f"{label} · {say[line]}",
            "note": note if i == 0 else "",
            "plays": [
                (f"seed {seed}", f"r4-{way}-s{seed}-{line[:2].lower()}", f"round4/mixes/{way}-s{seed}__{line}.wav")
                for seed in seeds
            ],
        }
        for i, line in enumerate(lines)
    ]


CHOSEN_SAMPLES = both(
    "r3-chosen",
    "round3/takes/reference",
    CHOSEN,
    "The setting James chose on the mixer, saying seam A's words. Median pitch 151 Hz in the close and 159 Hz "
    "in the opening.",
)

FINAL = [
    s(
        "r4-piece-close",
        "renders/R4-clone/D1-close/sound.wav",
        "The close of part one, as say.py made it",
        "16.7 s, seed 1, before the pipeline lays it into the episode. Against the chosen sound: 0.892, 154 Hz.",
    ),
    s(
        "r4-piece-opening",
        "renders/R4-clone/D2-open/sound.wav",
        "The opening of part two, as say.py made it",
        "21.5 s, seed 1. Against the chosen sound: 0.938, 154 Hz.",
    ),
]


# ─── the rounds ──────────────────────────────────────────────────────────────
# A round is a lead and sections. A section is a kicker, a headline, paragraphs (HTML), and any of: `after`
# (HTML set full width under the columns) and `sets` (groups of players: title, intro, samples).

ROUNDS = [
    {
        "slug": "round-1",
        "no": "one",
        "title": "Round one: twenty-three voices, and the robot nobody had asked for",
        "h1": "Twenty-three voices,<br>and the robot nobody had asked for.",
        "description": "The first listening round for Seymour's voice: 23 voices made on one workstation, what "
        "James said on hearing them, and why the favourite was the one with a monotone robot under it.",
        "deck": "Seymour, the show's eye, had never spoken. On 1 January 2027 he was given twenty-three voices to "
        "try, all made on one workstation, all saying the same two lines. James listened to them that afternoon. "
        "He did not pick the most natural one.",
        "sections": [
            {
                "kicker": "What was asked",
                "h2": "A seam has to be said by somebody, and the split is led by an agent.",
                "paras": [
                    "A recording that runs long now goes out in parts, and each join needs a close for one part "
                    "and an opening for the next: who the guest is, what came before, what comes after. James "
                    "decided the show's eye should say it, in a generated voice, because an agent does the "
                    "splitting. He asked for a proper review before anything was used: several voices, several "
                    "approaches, and how it looks in the video.",
                    "Every voice says the same draft, called seam A, so they compare like for like. Each is "
                    "levelled to the show's dialogue level (−16 LUFS), so a difference you hear is the voice and "
                    "not the volume. All of them were made on James's workstation. Scripts for seven hosted "
                    "services were written and never run, because running one sends lines that name a guest to "
                    "that service.",
                    "Whoever made the round cannot hear. Every file was measured for level, pitch and pace and "
                    "put through a speech recogniser to check the words. Whether a voice is right for Seymour was "
                    "left to ears.",
                ],
                "after": words(
                    [("The close of part one, seam A.", A_CLOSE), ("The opening of part two, seam A.", A_OPEN)]
                ),
            },
            {
                "kicker": "What was heard",
                "h2": "Natural voices, borrowed voices, a machine, and voices put through something.",
                "paras": [
                    "Five kinds. Each voice's close is here; the ones James came back to have their opening "
                    "too. The numbers are the ones the voices had on the day, and James's notes use them.",
                    "Three test films were made as well: Seymour speaking with the words lighting as he says "
                    "them, captions with no voice, and a tune with a note for every syllable. They are not "
                    "here because they hold the episode's own picture. What they settled is that only the "
                    "spoken one works in the audio feed, where the other two are fifteen to nineteen seconds of music and "
                    "no recap.",
                ],
                "sets": [
                    {
                        "title": "Natural British voices",
                        "intro": "Kokoro-82M, an open model (Apache-2.0): six of its British voices and two blends.",
                        "samples": r1("kokoro"),
                    },
                    {
                        "title": "Voices learnt from research recordings",
                        "intro": "Piper. Each is a model of real speakers who read for a public dataset, so "
                        "Seymour would be borrowing somebody.",
                        "samples": r1("piper"),
                    },
                    {
                        "title": "Synthetic on purpose",
                        "intro": "espeak-ng, a formant synthesiser: nobody's voice, and a machine and proud of it.",
                        "samples": r1("espeak"),
                    },
                    {
                        "title": "A voice through something",
                        "intro": "George, Lewis, the blend or espeak with an effect on them. 42 and 45 have a "
                        "robot under the voice that holds one note. The round called it a vocoder; strictly it is "
                        "the older robot effect, the voice with its phase thrown away.",
                        "samples": r1("fx"),
                    },
                    {
                        "title": "Voices made from a written description",
                        "intro": "Qwen3-TTS VoiceDesign (Apache-2.0) is given a description in words and makes a "
                        "voice to fit it.",
                        "samples": r1("designed"),
                    },
                ],
            },
            {
                "kicker": "What James said",
                "h2": "“Trying to pass off generated voices as human is very uncanny valley.”",
                "paras": [
                    "His favourite was 45, Lewis with the vocoder, “mainly because the monotone robot under "
                    "the voice is so compelling to me.” A generated voice passed off as human was uncanny to him "
                    "“even when explicitly saying it in copy.”",
                    "The rest, in his order. The idea in his head had been a noir detective, but George, Lewis "
                    "and Daniel were good. None of the female voices hit the spot, and yet the George and Emma "
                    "blend did: “Something where you can't tell the gender.” The Piper voices were “all a bit "
                    "weird”, espeak “too Hawkins”. George through the lens was “cool. Bit dungeon keeper.” He "
                    "liked the vocoder on 42 and wanted to play with how much of it there was. 44, the blend "
                    "through the lens, was “very compelling”. The described voices were “quite charactery”.",
                ],
            },
            {
                "kicker": "What changed next",
                "h2": "The robot stays, and he is presented as one.",
                "paras": [
                    "Round one set the rule the other three kept: Seymour is never passed off as a person. A "
                    "voice that is plainly a made thing may get a word slightly wrong; a voice pretending to be "
                    "somebody may not. So round two was asked for the robot under the voice on purpose, with a "
                    "control for how much of it, the blends of no clear gender, and a noir delivery.",
                ],
            },
        ],
    },
    {
        "slug": "round-2",
        "no": "two",
        "title": "Round two: the robot under the voice, tuned to the bass",
        "h1": "The robot under the voice,<br>tuned to the bass.",
        "description": "The second listening round for Seymour's voice: vocoders in the key of the show's bass "
        "bed, a slider between voice and robot, the noir narrators, and James's answer.",
        "deck": "Round one's favourite turned out to be a voice with a robot about 6 dB under it, humming a note "
        "that had nothing to do with the show's music. Round two put that right, made the amount of robot "
        "something to slide, and tried a noir narrator for the first time.",
        "sections": [
            {
                "kicker": "What was asked",
                "h2": "Vocoders again, in the bed's key, and not too much noir.",
                "paras": [
                    "James asked for another go at the voices with vocoders, and answered the questions that "
                    "came back. Noir in both the words and the voice “might be a bit too much”. The robot should "
                    "match the bed, the walking bass that runs under the show. If he is presented as a robot "
                    "then getting a word slightly wrong is fine: “Honestly it works best if not perfect.” It "
                    "should stay out of the uncanny valley and still be arresting, “clear but not over the top. "
                    "Nothing that impacts listening.” And it was nice to need nothing but the workstation.",
                    'The words are seam A\'s, unchanged from <a href="../round-1/">round one</a>.',
                ],
            },
            {
                "kicker": "What was made",
                "h2": "A mixer on the workstation, and six settings as plain files.",
                "paras": [
                    "Round two was a page with a mixer on it: fifteen voices underneath (Lewis, George, Daniel, "
                    "nine blends of a man's and a woman's voice, three described voices), four notes for the "
                    "robot in the bed's key (E2, B2, the two together, E3), four kinds of robot (round one's own, called “phase” in the settings, and three true vocoders "
                    "on a saw, a pulse and a softer wave), and a slider "
                    "from the voice alone to the robot alone. “Wet” is where the slider sits: 0 is only the "
                    "voice, 1 only the robot. The layers behind that mixer are 1.6 GB and stay on the "
                    "workstation. What is here is the six settings that were rendered as plain files.",
                    "What the measurements found. Round one's 45 was Lewis with the robot about 6 dB under him, "
                    "which on this slider is wet 0.30, and its robot held 187.5 Hz, a note in no relation to the "
                    "bed. Retuned, it measured 164.8 Hz at E3. The voice engine has no control of mood, so noir "
                    "there is pace and pauses only, about a tenth slower. With twenty bands in the robot there "
                    "is no cliff along the slider: even the robot alone lost at most three words a line to the "
                    "weaker of two recognisers, and “app attestation” was the phrase that tripped.",
                    "The three described voices were each asked for a voice neither male nor female, in the "
                    "manner of a noir narrator. All three came out in a man's range.",
                ],
                "sets": [
                    {
                        "title": "Six fixed picks",
                        "intro": "Each at −16 LUFS. The first line of a caption is the setting: the voice, the "
                        "robot's note and kind, how much robot, and whether the voice goes through round one's "
                        "lens.",
                        "samples": picks(2, R2_PICKS),
                    },
                ],
            },
            {
                "kicker": "What James said",
                "h2": "“I really like the noir voices. But can they be gender neutral?”",
                "paras": [
                    "In full: “Damnit. I really like the noir voices. But can they be gender neutral? They all "
                    "sound quite manly.” The sixth pick is the one he means.",
                    "The same evening he settled the words. He took the dry draft and cut its sentence about the "
                    "voice being generated: “That <em>should</em> be obvious with the work we've done.” The "
                    "guest is still told in writing that the voice is made by a computer, and each part's notes "
                    "say so to listeners. What he wanted for the listener was that it be “<em>very</em> "
                    "apparent it's a robot”.",
                ],
            },
            {
                "kicker": "What changed next",
                "h2": "Keep the narrator, and move the voice to where nobody can place it.",
                "paras": [
                    "Round three had one aim that could be measured and one that could not: a median pitch "
                    "between 145 and 175 Hz with resonances between a man's and a woman's, and still the noir "
                    "narrator.",
                ],
            },
        ],
    },
    {
        "slug": "round-3",
        "no": "three",
        "title": "Round three: a noir narrator of no clear gender, and a voice that would not say it twice",
        "h1": "A noir narrator of no clear gender,<br>and a voice that would not say it twice.",
        "description": "The third listening round for Seymour's voice: moving the noir voices between a man's "
        "range and a woman's, the setting James chose, and what happened when that voice was asked for new words.",
        "deck": "Asking a model for a voice that is neither a man's nor a woman's does not work. Moving one that "
        "already exists does. James chose a setting by ear, and then the chosen voice was asked to say the "
        "final words and came back as somebody else.",
        "sections": [
            {
                "kicker": "What was asked",
                "h2": "The noir voices of round two, where a listener cannot say he or she.",
                "paras": [
                    "The aim was a median pitch of 145 to 175 Hz, where men's and women's speaking ranges "
                    "overlap, with formants (the resonances that tell a man's voice from a woman's whatever the "
                    'pitch) between the two, and still the narrator of <a href="../round-2/">round two</a>.',
                    "Describing it was tried first, from both sides: 28 generations from 16 descriptions, a low "
                    "contralto in several wordings, descriptions that name no gender and give a pitch in hertz, "
                    "a light man's voice. The model gives a man or a woman and little between. Four of the 28 "
                    "landed in the aim by pitch, and one of those also by formants. “Around 160 Hz” is not "
                    "obeyed. The seed decides more than the words do: one description of a light tenor came out "
                    "at 159, 100 and 171 Hz on three seeds.",
                    "So round two's three noir voices were moved instead, with Praat's Change gender: pitch up, "
                    "formants up separately, length and pauses kept to the sample. The smallest move that lands "
                    "in the aim is noir-cool raised 4.5 semitones with formants up 12%, from 117 and 122 Hz to "
                    "151 and 159 Hz, half way between the workstation's men and women on the formant scale.",
                ],
            },
            {
                "kicker": "What was heard",
                "h2": "Six picks, and a mixer with two higher notes for the robot.",
                "paras": [
                    "As in round two the page was a mixer, now with twelve moved or new voices and the three "
                    "originals, and two more notes for the robot (B3 and E4), because a voice at about 160 Hz "
                    "sits on E3 and the robot could go above it. The six fixed picks are here. They still say "
                    "seam A's words.",
                ],
                "sets": [
                    {
                        "title": "Six fixed picks",
                        "intro": "Best guess first, before anyone had listened.",
                        "samples": picks(3, R3_PICKS),
                    },
                ],
            },
            {
                "kicker": "What James said",
                "h2": "“Clear to listen to, but clearly a robot and very possibly male <em>or</em> female.”",
                "paras": [
                    "He did not take a pick. He took the first pick's voice to the mixer, swapped the robot for "
                    "the soft kind holding the bed's E and B together, and turned it down: “"
                    + CHOSEN
                    + "” is “a great version, clear to listen to, but clearly a robot and very possibly male "
                    "<em>or</em> female.”",
                    "That is the voice. Noir-cool was asked for as “A cool, even, androgynous British voice, "
                    "between a contralto and a light tenor. Deadpan and precise, speaking slowly and quietly "
                    "like the narrator of a film noir. No excitement and no sing-song.”",
                ],
                "sets": [
                    {"title": "The setting James chose", "intro": "", "samples": CHOSEN_SAMPLES},
                ],
            },
            {
                "kicker": "The catch",
                "h2": "The chosen voice had said the old words, and could not be asked for new ones.",
                "paras": [
                    "The voice James chose speaks seam A. The words he had confirmed were different sentences "
                    "throughout. A described voice is made with its words, in one go; there is nothing to give "
                    "it a second text. So the same description was run again with the new words, on nine seeds, "
                    "each take moved and mixed exactly as the chosen one, and ranked by how near it measured.",
                    "The three nearest are below, and so is the one that settles the matter. Seed 19 is the "
                    "seed the chosen voice was made with. Same description, same seed, new words: a woman's "
                    "voice at 216 and 223 Hz. Four more were dropped for a word the recogniser wrote "
                    "differently. Round four later measured the three kept takes against the chosen voice with a "
                    "speaker recogniser: 0.46 to 0.65, where two halves of one take score about 0.9. They were "
                    "other voices.",
                ],
                "after": words(
                    [
                        ("The close of part one, as confirmed.", D_CLOSE),
                        ("The opening of part two, as confirmed.", D_OPEN),
                    ]
                ),
                "sets": [
                    {
                        "title": "New takes of the same description",
                        "intro": "Each in the chosen mix (carrier E2+B2 soft, wet 0.20), saying the confirmed words.",
                        "samples": takes(),
                    },
                ],
            },
            {
                "kicker": "What changed next",
                "h2": "“The eye shouldn't change its voice between episodes.”",
                "paras": [
                    "James had not known that a described voice comes out different for every text. On hearing "
                    "it, the next morning: “this changes the calculus.” A mascot that sounds like a different "
                    "person each week is not one. Round four was asked for one voice, fixed, that can say "
                    "anything.",
                ],
            },
        ],
    },
    {
        "slug": "round-4",
        "no": "four",
        "title": "Round four: one voice, fixed, that can say anything",
        "h1": "One voice, fixed,<br>that can say anything.",
        "description": "The fourth listening round for Seymour's voice: cloning the chosen voice from a fixed "
        "reference so it holds for any text, how that was measured, and the tool that came out of it.",
        "deck": "The chosen voice existed as forty-five seconds of sound. Round four cloned it, on the same "
        "workstation, and measured whether what came back was the same voice, with a model built to tell "
        "speakers apart. One way held. It became a command.",
        "sections": [
            {
                "kicker": "What was asked",
                "h2": "The voice James chose, saying words it has never said.",
                "paras": [
                    'The voice chosen in <a href="../round-3/">round three</a> is one performance of seam A. '
                    "Round four gives a cloning model that performance as a reference and asks it for new "
                    "text. The model is Qwen3-TTS Base (Apache-2.0), run on the workstation. Nothing is "
                    "imitated but a voice that was itself made there from a description.",
                    "Each way of doing it said three texts on three seeds: the confirmed close, the confirmed "
                    "opening, and a third text nobody had seen, made up for the test. Likeness is the cosine "
                    "between two speaker embeddings (WeSpeaker's ResNet34-LM, a model that tells voices apart "
                    "whatever the words; 1 is identical). On that scale two halves of one take score about "
                    "0.90 to 0.96, the chosen voice's own two halves 0.926, and a different voice under 0.7.",
                ],
                "after": words([("The third text.", THIRD)]),
                "sets": [
                    {
                        "title": "The voice being cloned",
                        "intro": "Round three's choice, for comparison.",
                        "samples": CHOSEN_SAMPLES,
                    },
                ],
            },
            {
                "kicker": "What was heard",
                "h2": "One way held the voice. Pitch was the thing that wandered.",
                "paras": [
                    "The way that held: give the model the voice as it was made, before it was moved, together "
                    "with its exact words; sample cooler than the model's default (temperature 0.6 for 0.9); "
                    "then move the result as the chosen voice was moved. Its nine clips are as alike as two "
                    "halves of one take: 0.920 clip to clip on average, 0.877 for the worst pair, and 0.888 "
                    "against the chosen voice (0.857 to 0.920).",
                    "Moved by the same fixed 4.5 semitones, the clones' median pitch ran from 132 to 154 Hz. So "
                    "the move was changed to put each take's median pitch at the chosen voice's own, 154.2 Hz. "
                    "That brings them to 151 to 156 Hz, at a small cost in likeness.",
                    "The other ways are below with one clip each. Cloning from the model's speaker embedding "
                    "alone, without the words, held less well. Cloning the moved sound sat further from the "
                    "chosen one. At the model's own temperature one take came out at 186 Hz. Kokoro, searched "
                    "for its nearest voice among 12 men's voices and 32 blends, repeats perfectly and is "
                    "simply a different voice: 0.395.",
                ],
                "sets": [
                    {
                        "title": "The way that is used: three texts, three seeds",
                        "intro": "Cloned from the unmoved voice with its words, temperature 0.6, pitch pinned, in "
                        "the chosen mix. Pitch 151 to 156 Hz across the nine.",
                        "samples": r4("icl-orig-t6-pin", (1, 2, 3), ("D1-close", "D2-open", "T3-third"), "Used"),
                    },
                    {
                        "title": "The ways that were not",
                        "intro": "One clip of each, saying the close.",
                        "samples": r4(
                            "icl-orig",
                            (3,),
                            ("D1-close",),
                            "At the model's own temperature, moved 4.5 semitones",
                            "Pitch 186 Hz. This way's nine clips ran from 129 to 186 Hz.",
                        )
                        + r4(
                            "icl-orig-t6",
                            (3,),
                            ("D2-open",),
                            "Temperature 0.6, moved 4.5 semitones, not pinned",
                            "Pitch 132 Hz: the same take as the used way's seed 3 opening, before the pitch was pinned.",
                        )
                        + r4(
                            "icl-moved",
                            (1,),
                            ("D1-close",),
                            "Cloned from the moved sound, no move after",
                            "Against the chosen voice 0.865 on average.",
                        )
                        + r4(
                            "xv-orig",
                            (1,),
                            ("D1-close",),
                            "From the speaker embedding alone, moved after",
                            "Against the chosen voice 0.865 on average.",
                        )
                        + r4(
                            "xv-moved",
                            (1,),
                            ("D1-close",),
                            "From the speaker embedding of the moved sound",
                            "Against the chosen voice 0.724: nearly another voice.",
                        )
                        + r4(
                            "kokoro-orig",
                            (1,),
                            ("D1-close",),
                            "Kokoro's nearest: Lewis 70%, Lily 30%, moved",
                            "Against the chosen voice 0.395.",
                        ),
                    },
                ],
            },
            {
                "kicker": "What came out of it",
                "h2": "A command that says a text, and refuses to run if the voice has changed.",
                "paras": [
                    "<code>say.py</code> takes a text and writes a finished seam piece: the voice in the chosen "
                    "mix, the animated card, the timed words. Everything that makes the voice is a fixed file, "
                    "each pinned by its SHA-256 in one record, and the command stops if one has changed. Seeds 1 "
                    "to 8 are tried in order. The first take is kept that a recogniser writes down word for "
                    "word, scores at least 0.82 against the chosen sound, sits between 143 and 167 Hz, and "
                    "needed between 3.5 and 6.5 semitones of move to get there.",
                    "Every take is kept and a text is never said twice, so a second run gives the same piece "
                    "byte for byte. The two pieces below are what it made for the first split episode, on seed "
                    "1. They came out at 16.7 and 21.5 seconds, shorter than round three's, because the clone "
                    "speaks a little faster than the voice it was cloned from.",
                ],
                "sets": [
                    {"title": "The two finished pieces", "intro": "", "samples": FINAL},
                ],
            },
            {
                "kicker": "What James said",
                "h2": "“Really like it! Big fan of the voice.”",
                "paras": [
                    "And of what it says: “The contents of the voice.” That was the morning of 2 January 2027.",
                    "What is still rough. The pace varies between takes, from about 4.0 to 4.5 syllables a "
                    "second. A recogniser writes “passkeys” at the end of the close's first sentence as "
                    "“pasqui's” in every take; hinted with the word it writes it correctly, and hinted with a "
                    "wrong word it does not write the wrong word, so the sounds fit, but only an ear can say. "
                    "Another machine or another version of the software may sample differently, which is why "
                    "the takes are kept with the voice. And the numbers here say the clips are one voice. They "
                    "cannot say it is him.",
                ],
            },
        ],
    },
]

INDEX = {
    "title": "Seymour's voice: four rounds of listening",
    "h1": "Seymour's voice,<br>in four rounds of listening.",
    "description": "How the AgentSee podcast's eye got a generated voice: four listening rounds with every "
    "sample as it was heard, from twenty-three voices to one that is fixed.",
    "deck": "Seymour is the eye on every page here and on every card of the podcast. Since January 2027 he "
    "closes one part of a long episode and opens the next, in a voice made on one workstation. These are the "
    "four rounds that found it, with the sounds as James heard them.",
    "rounds": [
        "Twenty-three voices saying the same two lines: natural ones, borrowed ones, a plain machine, voices "
        "through effects, voices made from a description. The favourite was a dry voice with a monotone robot "
        "under it, and the rule came out of it: never pass him off as a person.",
        "The robot retuned to the key of the show's bass, a slider for how much of it, blends of no clear "
        "gender, and the first noir narrators. James liked the narrators and found them too manly.",
        "The narrators moved to where a listener cannot say he or she. James chose a setting by ear. Then the "
        "chosen voice was asked for the final words, and the same description on the same seed gave somebody "
        "else.",
        "The chosen voice cloned from a fixed reference, measured with a model that tells speakers apart, and "
        "turned into a command that says any text in one voice.",
    ],
}


# ─── the pages ───────────────────────────────────────────────────────────────


def player(x):
    note = f'\n        <span class="note">{x["note"]}</span>' if x["note"] else ""
    out = f'      <figure class="sample">\n        <figcaption><b>{html.escape(x["label"], quote=False)}</b>{note}</figcaption>\n'
    for tag, name, _ in x["plays"]:
        url = f"{SOUNDS_URL}/{name}.mp3"
        out += '        <div class="play">\n'
        if tag:
            out += f'          <span class="tag">{tag}</span>\n'
        out += (
            '          <audio controls preload="none">\n'
            f'            <source src="{url}" type="audio/mpeg">\n'
            f'            <a href="{url}">{url}</a>\n'
            "          </audio>\n        </div>\n"
        )
    return out + "      </figure>\n"


def section(sec, first):
    out = f'  <section class="section"{' id="opening"' if first else ""}>\n'
    out += f'    <p class="kicker">{sec["kicker"]}</p>\n    <h2>{sec["h2"]}</h2>\n\n'
    cols = "cols two" if len(sec["paras"]) < 3 else "cols"
    out += f'    <div class="{cols}">\n'
    for i, p in enumerate(sec["paras"]):
        out += f"      <p{' class="drop"' if first and i == 0 else ''}>{p}</p>\n"
    out += "    </div>\n"
    if sec.get("after"):
        out += f'\n    <div class="lines">\n{sec["after"]}    </div>\n'
    for group in sec.get("sets", ()):
        out += '\n    <div class="voice-set">\n'
        if group["title"]:
            out += f"      <h3>{group['title']}</h3>\n"
        if group["intro"]:
            out += f'      <p class="set-intro">{group["intro"]}</p>\n'
        out += "".join(player(x) for x in group["samples"])
        out += "    </div>\n"
    return out + "  </section>\n"


def trail(i):
    """The links at a round's foot: the round before, the round after, the four together, the issue, the tools."""
    links = []
    if i > 0:
        links.append(
            f'<a class="backlink" href="../{ROUNDS[i - 1]["slug"]}/" rel="prev">&larr; Round {ROUNDS[i - 1]["no"]}</a>'
        )
    if i + 1 < len(ROUNDS):
        links.append(
            f'<a class="backlink" href="../{ROUNDS[i + 1]["slug"]}/" rel="next">Round {ROUNDS[i + 1]["no"]} &rarr;</a>'
        )
    links += [
        '<a class="backlink" href="../">All four rounds</a>',
        f'<a class="backlink" href="{ISSUE}">Issue No.&nbsp;11</a>',
        f'<a class="backlink" href="{TOOLS}">The tools</a>',
        '<a class="backlink" href="/seymour/">Seymour</a>',
    ]
    return '    <p class="backlink-row trail">\n' + "".join(f"      {x}\n" for x in links) + "    </p>\n"


def frame(st, parts, title, description, url, right, body):
    extra = f'<link rel="stylesheet" href="{CSS}">\n'
    return (
        st.head(f"{title} — AgentSee", description, url, "https://agentsee.work/assets/og.png", (1200, 630), extra)
        + "\n"
        + parts["masthead"]
        + "\n"
        + st.dateline("Hove &amp; London", "Seymour&rsquo;s voice", right)
        + "\n<main>\n\n"
        + body
        + "\n</main>\n\n"
        + st.footer_for(parts, "AgentSee &middot; Seymour&rsquo;s voice", DATED)
        + '\n\n<script src="/assets/eye.js" defer></script>\n</body>\n</html>\n'
    )


def round_page(st, parts, i):
    r = ROUNDS[i]
    body = f'  <article class="lead">\n    <h1>{r["h1"]}</h1>\n    <p class="deck">\n      {r["deck"]}\n    </p>\n  </article>\n\n'
    body += "\n".join(section(sec, k == 0) for k, sec in enumerate(r["sections"]))
    body += '\n  <section class="section">\n' + trail(i) + "  </section>\n"
    return frame(st, parts, r["title"], r["description"], f"{BASE}{r['slug']}/", f"Round {r['no']} of four", body)


def index_page(st, parts):
    x = INDEX
    body = f'  <article class="lead">\n    <h1>{x["h1"]}</h1>\n    <p class="deck">\n      {x["deck"]}\n    </p>\n  </article>\n\n'
    body += (
        '  <section class="section" id="opening">\n    <p class="kicker">The rounds</p>\n    <div class="register">\n'
    )
    for r, said in zip(ROUNDS, x["rounds"]):
        n = sum(len(x["plays"]) for sec in r["sections"] for g in sec.get("sets", ()) for x in g["samples"])
        body += (
            f'      <a class="issue" href="{r["slug"]}/">\n'
            f'        <span class="issue-no">Round {r["no"]}</span>\n'
            f'        <span class="issue-title">{r["title"].split(": ", 1)[1][0].upper() + r["title"].split(": ", 1)[1][1:]}</span>\n'
            f'        <span class="issue-meta">{n} players</span>\n'
            "      </a>\n"
        )
    body += "    </div>\n  </section>\n\n"
    body += '  <section class="section">\n    <p class="kicker">In a paragraph each</p>\n    <div class="cols two">\n'
    for r, said in zip(ROUNDS, x["rounds"]):
        body += f"      <p><b>Round {r['no']}.</b> {said}</p>\n"
    body += "    </div>\n\n"
    body += (
        '    <div class="cols two about">\n'
        "      <p>Each page says what was asked in that round, plays what was heard, gives what James said in "
        "his own words, and says what changed next. The sounds are the files that were played on the day, as "
        "mp3. Nothing is fetched until you press play.</p>\n"
        "      <p>Most samples say a draft of the seam for the first episode that went out in parts, so they "
        "name its guest and say what the episode covers. Every one was made on James's workstation: no words "
        f'and no sound were sent to any service. The reasoning is in <a href="{ISSUE}">Issue No.&nbsp;11</a>, '
        f'and the scripts that made every round are <a href="{TOOLS}">in the repository</a>.</p>\n'
        "    </div>\n\n"
        '    <p class="backlink-row trail">\n'
        f'      <a class="backlink" href="{ISSUE}">Issue No.&nbsp;11</a>\n'
        f'      <a class="backlink" href="{TOOLS}">The tools</a>\n'
        '      <a class="backlink" href="/seymour/">Seymour</a>\n'
        "    </p>\n  </section>\n"
    )
    return frame(st, parts, x["title"], x["description"], BASE, "Four rounds", body)


# ─── the sounds ──────────────────────────────────────────────────────────────


def samples():
    """Every sound a page plays: {file on the site without .mp3: file under build/seymour-voice/}."""
    seen = {}
    for r in ROUNDS:
        for sec in r["sections"]:
            for g in sec.get("sets", ()):
                for x in g["samples"]:
                    for _, name, src in x["plays"]:
                        if seen.setdefault(name, src) != src:
                            sys.exit(f"error: two sounds are both called {name}")
    return seen


def make_sounds():
    made = 0
    SOUNDS.mkdir(parents=True, exist_ok=True)
    for name, rel in samples().items():
        out = SOUNDS / f"{name}.mp3"
        if out.exists():
            continue
        src = SOURCE / rel
        if not src.exists():
            sys.exit(f"error: {src.relative_to(ROOT)} is not there to make {out.name} from")
        rate = ["-ac", "1", "-b:a", "64k"]
        # No tags and no encoder date, so the same wav gives the same mp3.
        cmd = ["ffmpeg", "-v", "error", "-y", "-i", str(src), "-map_metadata", "-1", "-codec:a", "libmp3lame", *rate]
        subprocess.run([*cmd, "-ar", "48000", "-fflags", "+bitexact", "-flags:a", "+bitexact", str(out)], check=True)
        made += 1
    return made


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--audio", action="store_true", help="make the sounds that are missing, from build/seymour-voice/")
    ap.add_argument(
        "--check", action="store_true", help="exit 1 if a page is stale or a sound is missing; write nothing"
    )
    a = ap.parse_args()
    if a.audio and not a.check:
        print(f"sounds made: {make_sounds()}")
    missing = [name for name in samples() if not (SOUNDS / f"{name}.mp3").exists()]
    if missing:
        sys.exit(
            f"error: {len(missing)} sound(s) not in {SOUNDS.relative_to(ROOT)}/ (run with --audio): {', '.join(missing[:5])} ..."
        )
    st = site()
    parts = st.lifted()
    pages = {PAGES / "index.html": index_page(st, parts)}
    for i, r in enumerate(ROUNDS):
        pages[PAGES / r["slug"] / "index.html"] = round_page(st, parts, i)
    stale = 0
    for p, text in pages.items():
        if a.check:
            if not p.exists() or p.read_text(encoding="utf-8") != text:
                print(f"stale: {p.relative_to(ROOT)}")
                stale += 1
        elif st.write(p, text):
            print(f"wrote {p.relative_to(ROOT)}")
    total = sum((SOUNDS / f"{name}.mp3").stat().st_size for name in samples())
    print(f"{len(pages)} pages, {len(samples())} sounds, {total / 1e6:.1f} MB of sound")
    return 1 if stale else 0


if __name__ == "__main__":
    sys.exit(main())
