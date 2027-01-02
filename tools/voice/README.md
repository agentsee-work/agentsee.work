# tools/voice

How Seymour, the show's eye, got his voice (AGE-173). Four rounds of listening
on 1 and 2 January 2027, each made by the scripts in one folder here, and the
command that came out of the last: `round4/say.py` says any text in his one
fixed voice and writes a finished seam piece, which `episode.py seam` lays
into a part of a split recording (`tools/seam.py`).

What was heard in each round, and what James said, is on the site:
<https://agentsee.work/seymour/voice/>, written by `tools/voicerounds.py`. The
reasoning is Issue No. 11, <https://agentsee.work/issues/11-voice>.

## Where these run

Not here. The scripts were written in a working folder,
`build/seymour-voice/`, and each one finds its data beside itself: a round's
stems, takes and measurements are written next to the script that makes them,
a round finds the round before it by a path of its own, and `seam_render.py`
finds the repository's `tools/` and `build/episodes/` three folders up. That
layout is kept. To run them, copy this folder over the working folder and work
there:

    rsync -a tools/voice/ build/seymour-voice/
    cd build/seymour-voice/round4
    ../../venv-voice/bin/python say.py --help

`build/` is untracked, so nothing a script writes reaches the repository.

They are kept as they were run. Moving them here changed their formatting
(Ruff) and nothing else: each file parses to the same code as the one that
made the rounds, docstring indentation aside. They were not run again after
the move. Because of the layout above they are exempt from two of the
repository's lint rules, the ban on `sys.path` and import sorting
(`ruff.toml` says why): a round's library sets the path, so it must be
imported first.

## What they need

- **A venv** at `build/venv-voice` (Python 3.14) with: `torch`, `torchaudio`,
  `transformers`, `accelerate`, `qwen-tts`, `kokoro-onnx`, `piper-tts`,
  `faster-whisper`, `onnxruntime`, `praat-parselmouth`, `pyworld`, `librosa`,
  `scipy`, `numpy`, `soundfile`, `pyloudnorm`, `phonemizer`,
  `espeakng-loader`, `playwright`. The versions the rounds ran on: torch
  2.16.0, transformers 4.57.3, qwen-tts 0.1.1, kokoro-onnx 0.7.0, piper-tts
  1.9.3, faster-whisper 1.2.1, praat-parselmouth 0.4.7, pyworld 0.3.5.
- **ffmpeg**, and **Google Chrome** for the cards (`seam_render.py`) and the
  page checks.
- **Models**, under `build/seymour-voice/models/` (about 14 GB; none is in
  the repository):
  - Kokoro: `kokoro-v1.0.onnx` and `voices-v1.0.bin` (Kokoro-82M, Apache-2.0).
  - Piper: three `en_GB` voices under `models/piper/` (round one only).
  - From Hugging Face, under `models/hf/` (`HF_HOME=models/hf`):
    `Qwen/Qwen3-TTS-12Hz-1.7B-VoiceDesign` (voices from a description, rounds
    one to three), `Qwen/Qwen3-TTS-12Hz-1.7B-Base` (cloning, round four;
    `voice.json` pins the snapshot), `openai/whisper-medium.en` and
    `openai/whisper-tiny.en` and `Systran/faster-whisper-medium.en` (the
    recognisers that check the words), and
    `Wespeaker/wespeaker-voxceleb-resnet34-LM` (the speaker embedding that
    checks a take is still the voice).
- **A GPU** for anything that makes a voice from a description or clones one.
  `say.py` takes about five minutes and about 5 GB of GPU memory for one
  text. Kokoro, Piper, espeak-ng, the effects and the measurements run on the
  processor.
- **An episode**, for the test films only: `seam_render.py` reads
  `build/episodes/ep11` for the picture and sound either side of the seam. A
  seam piece on its own needs none.

Everything runs on the one machine. The loader for the described voices asks
Hugging Face for a model's file list; `say.py` sets `HF_HUB_OFFLINE` and loads
from disk. No words and no sound are sent anywhere. The scripts in `hosted/`
are the exception by design and have never been run: see below.

## What is not here

- **The voice itself.** `round4/voice/voice.json` is the record of Seymour's
  voice: the model and its snapshot, the move, the mix, the seeds, the bounds
  a take must pass, and the SHA-256 of each file `say.py` needs.
  `spellings.json` is beside it. The files it pins are not in the repository:
  `prompt.pt` (what the cloning model is given), `reference.wav` and
  `reference.txt` (the 45 seconds it was made from, and their words) and
  `chosen.npy` (the embedding of the sound James chose). They are the voice,
  and whoever holds them can make Seymour say anything; they stay with the
  hosts, in `build/seymour-voice/round4/voice/`, with the kept takes in
  `round4/said/`. `say.py` refuses to run without them, or if one has changed.
- **The words.** `lines.json` (the three drafted seams and their respellings)
  and `round3/takes_lines.json` (the words James confirmed) are an episode's
  material and stay with it. `seamlib.py` reads `lines.json` from the working
  folder. `round4/r4lib.py` carries the confirmed close and opening as the
  texts its comparison said.
- **What the scripts wrote**: stems, takes, sweeps, measurements, the round
  pages as they stood on the workstation, and `round4/verdict.json`.
- **Model weights and any sound.** The sounds on the site are mp3s made from
  the rounds' own files by `tools/voicerounds.py --audio`.

## The rounds

Each script's docstring says what it reads and writes and how it was run.

**Round one** (this folder): many voices, the same two lines.

| | |
|---|---|
| `seamlib.py` | Shared: where things are, the lines, levels, ffmpeg. |
| `make_voices.py` | Kokoro, Piper and espeak-ng voices and the effects on them (lens, small, vocoder, ring), each at −16 LUFS. Writes the catalogue. |
| `make_designed.py` | Three voices from a written description (Qwen3-TTS VoiceDesign). |
| `check_voices.py`, `measure_voices.py` | What a recogniser hears in each sample; level, pitch, pace, pauses. |
| `seam_render.py` | A seam as film and as a piece to hand on: Seymour full screen moving with the voice, the words lighting as said; also the caption-only and tones treatments. Uses `tools/eyeanim.py`. |
| `check_renders.py` | Each film measured: format, loudness, captions against the words, the voice's place. |
| `make_index.py` | The round's page. |
| `hosted/` | One script per hosted service (ElevenLabs, Gemini, Cartesia, Polly, Inworld, Azure, Deepgram), written from their documentation and **never run**. Running one sends the seam's lines, which name a guest, to that service, and needs a key in the environment. `make_index.py` reads `hosted/services.json`, which is not here. |

**Round two** (`round2/`): the robot under the voice, in the bed's key.

| | |
|---|---|
| `r2lib.py` | The vocoder (twenty bands; carriers on E2, B2, E2+B2, E3; four kinds), the lens, the equal-power mix. |
| `make_bases.py`, `make_described.py` | The voices underneath: Kokoro voices and blends at a noir pace, and the described noir narrators. |
| `make_stems.py` | Every layer the mixer plays (`page_bases.json` says which voices). |
| `sweep.py` | Two recognisers along the slider: where words are lost. |
| `make_picks.py` | Fixed settings as plain files (`picks_spec.json`). |
| `build_page.py`, `check_page.py`, `page.template.html` | The mixer page, and a headless check that it loads, plays and fetches nothing. |

**Round three** (`round3/`): the noir voices, of no clear gender.

| | |
|---|---|
| `r3lib.py`, `m3.py` | Shared; pitch and formant measures, and the scale between the workstation's men and women (`anchors.json`). |
| `make_described3.py` | New described voices, by seed. |
| `make_shifted.py`, `make_moved.py` | A voice moved: pitch and formants separately, by Praat's Change gender and by WORLD (`moves.json`). |
| `measure_all.py`, `candidates.py`, `artefacts.py` | Every candidate measured and kept or dropped (`decisions.json`, by hand); what a move did to a voice, frame by frame. |
| `make_stems3.py`, `sweep3.py`, `make_picks3.py`, `make_findings.py`, `build_page3.py`, `check_page3.py`, `check_layers.py` | The round's mixer page, as round two's. |
| `make_takes.py`, `rank_takes.py`, `build_takes.py`, `check_takes.py` | New takes of the chosen description saying the confirmed words, ranked by nearness to the chosen voice. This is where a described voice was found to change with its text. |
| `seam_render3.py` | `seam_render.py` for a round-three setting. |

**Round four** (`round4/`): one voice, fixed.

| | |
|---|---|
| `r4lib.py` | Shared; the chosen voice, the mix, the move, the three texts. |
| `embed.py` | The speaker embedding (WeSpeaker ResNet34-LM) and the cosine between two. |
| `make_clones.py`, `make_kokoro.py`, `kokoro_search.py` | Each way of holding the voice: Qwen3-TTS Base given the reference with its words or its speaker embedding alone, moved or not; and Kokoro's nearest voice, for comparison. |
| `make_stems4.py`, `compare.py` | Every clip in the chosen mix, and each way measured: clip to clip, against the chosen voice, pitch, words. |
| `build_index.py`, `check_index.py` | The round's page. |
| `make_voice.py` | Fixes the voice: writes `voice/` and its hashes. |
| `voicelib.py`, `seam_render4.py` | The move with the pitch pinned, and the card. |
| `say.py` | **The tool.** A text in, a finished seam piece out: `sound.wav`, `card.mp4`, `cues.json`, `seam.json`. Seeds 1 to 8 in order; the first take that a recogniser writes down word for word and that is still the voice is kept. One run at a time. Its `--film` option and its exit when no take passes were not tested. |
| `check_repeat.py` | That a second run gives the same piece. |
