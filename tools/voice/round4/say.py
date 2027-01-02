#!/usr/bin/env python3
"""Seymour says a text, in his one fixed voice and mix, as a finished seam piece (AGE-173, round four).

    cd build/seymour-voice/round4
    ../../venv-voice/bin/python say.py "Part three. I'm Seymour, the eye. ..." \\
        --kind open --part "Part 3 of 3" --name ep12-part3-open --guest "Marcus Ramsden"

    --kind close|open   a close (end of a part) or an opening (start of one): the card's lead and tail differ
    --part TEXT         what the card's foot says, e.g. "Part 1 of 2"
    --name NAME         what to call it; the piece is written to <out>/<name>/<key>1-close or <key>2-open
    --out DIR           where (default ../renders)
    --key K             the letter in the piece's folder name (default S)
    --guest "Name"      the guest's name: the sentence that names them gets the eye the guest holds
    --plan a,b,c        what the eye does, one entry a sentence (attentive, alert, thinking, amused,
                        chain:consider, chain:scrutinise, chain:listen, GUEST; "+wink" closes the eye on the
                        sentence's last word). Default: default_plan() below
    --episode epNN      the episode whose episode.json gives the guest's eye (read only; default none:
                        GUEST is then the attentive eye)
    --seed N            use this seed and no other (default: the seed policy below)
    --again             say the text afresh even if its take is kept in said/ (see below)
    --film              also make seam_render's test film with ep11's picture around it (ep11 only)

Nothing is chosen here. Everything that makes the voice is fixed in voice/ (voice.json names each file and
its SHA-256, and this refuses to run if one has changed):

    voice/voice.json      the model and its exact snapshot, the files below, the move, the mix, the seeds
    voice/prompt.pt       what the cloning model is given for the voice (see voice.json "route")
    voice/reference.wav   the sound the prompt was made from, and voice/reference.txt its exact words
    voice/chosen.npy      the speaker embedding of the sound James chose, which every take is held against
    voice/spellings.json  spellings the recogniser gives words it does not know, which are not counted as misses

Seed policy: the seeds in voice.json are tried in their fixed order. Before each, torch.manual_seed(seed);
one text a call. The first take is kept that (1) the forgiving recogniser writes down word for word as the
text, names included, both as made and in the final mix (a number written as a figure and the spellings in
voice/spellings.json aside: those are reported, not counted), and (2) is still the voice: its speaker-embedding
cosine against chosen.npy, its median pitch, and how far it had to be moved to reach that pitch
are inside voice.json's "identity" bounds. If none passes,
the best is written all the same, the failures are printed, and the exit status is 2.

Every take the model gives is kept as said/<text's key>-s<seed>.wav, and a text that has been said is not
said again: a second run reads the kept take, so it gives the same piece, sample for sample (checked:
check/repeat.json, "kept"). Without the kept take (said/ emptied, --again) the same seed on this machine
gives the same performance to within rounding: two fresh runs had the same length and differed 70 dB below
the sound (check/repeat.json, "the_model_twice"). Another machine or version of torch may sample differently
altogether, which changes the take and not the voice. So keep said/ with the voice.

The model is loaded from its snapshot folder on disk; nothing is fetched and nothing leaves the machine."""

import argparse
import hashlib
import json
import os
import pathlib
import re
import subprocess
import sys
import time

HERE = pathlib.Path(__file__).resolve().parent
VOICE = HERE / "voice"
CLOSE_CYCLE = ("chain:consider", "alert", "thinking")
OPEN_CYCLE = ("attentive", "chain:scrutinise", "chain:consider")


def sentences(text):
    return [s for s in re.split(r"(?<=[.?!])\s+", text.strip()) if s]


def default_plan(text, kind, guest=None):
    """One entry a sentence. A close begins attentive and ends amused, with a wink on the last word; an
    opening begins alert and ends listening (he hands over to the talk). The sentence that names the guest
    gets the guest's eye. The sentences between take turns through a short cycle."""
    ss = sentences(text)
    surname = guest.split()[-1].lower() if guest else None
    cycle, k, out = (CLOSE_CYCLE if kind == "close" else OPEN_CYCLE), 0, []
    for i, s in enumerate(ss):
        if i == len(ss) - 1:
            out.append("amused+wink" if kind == "close" else "chain:listen")
        elif surname and surname in s.lower():
            out.append("GUEST")
        elif i == 0:
            out.append("attentive" if kind == "close" else "alert")
        else:
            out.append(cycle[k % len(cycle)])
            k += 1
    return out


NUMBERS = dict(
    zip("zero one two three four five six seven eight nine ten eleven twelve".split(), map(str, range(13)), strict=True)
)


def sift(wrong, spellings):
    """(really different, only spelt differently) from the recogniser's differences: a number written as a
    figure, or one of voice/spellings.json's known spellings of a word it does not know ("pasqui's" for
    "passkeys"), is the same sounds written another way, and is reported, not counted."""
    real, spelt = [], []
    for was, got in wrong:
        same = NUMBERS.get(was) == got or got.replace("’", "'") in spellings.get(was, [])
        (spelt if same else real).append([was, got])
    return real, spelt


def sha(path):
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


def fixed():
    v = json.loads((VOICE / "voice.json").read_text())
    for name, want in v["files"].items():
        if sha(VOICE / name) != want:
            raise SystemExit(
                f"voice/{name} is not the file voice.json names: Seymour's voice is fixed, and this is not it"
            )
    return v


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("text")
    ap.add_argument("--kind", choices=["close", "open"], required=True)
    ap.add_argument("--part", required=True)
    ap.add_argument("--name", required=True)
    ap.add_argument("--out", default=str(HERE.parent / "renders"))
    ap.add_argument("--key", default="S")
    ap.add_argument("--guest")
    ap.add_argument("--plan")
    ap.add_argument("--episode")
    ap.add_argument("--seed", type=int)
    ap.add_argument("--again", action="store_true")
    ap.add_argument("--film", action="store_true")
    ap.add_argument("--jobs", type=int, default=10)
    a = ap.parse_args()
    text = " ".join(a.text.split())
    if not re.fullmatch(r"[A-Za-z0-9-]+", a.name) or not re.fullmatch(r"[A-Z]", a.key):
        raise SystemExit("--name is letters, digits and hyphens; --key is one capital letter")
    plan = a.plan.split(",") if a.plan else default_plan(text, a.kind, a.guest)
    if len(plan) != len(sentences(text)):
        raise SystemExit(f"the plan has {len(plan)} entries and the text {len(sentences(text))} sentences")
    v = fixed()
    os.environ.setdefault("HF_HOME", str(HERE.parent / "models" / "hf"))
    os.environ["HF_HUB_OFFLINE"] = "1"
    snapshot = (
        HERE.parent
        / "models"
        / "hf"
        / "hub"
        / ("models--" + v["model"].replace("/", "--"))
        / "snapshots"
        / v["snapshot"]
    )
    if not snapshot.is_dir():
        raise SystemExit(f"the model is not on this machine at {snapshot}")

    import numpy as np
    import soundfile as sf
    import torch
    from r4lib import PY_OFFSET, STEMS, WORK, lufs, mixed, to16k, true_peak_db

    import embed
    import voicelib
    from make_bases import compare, listen
    from measure_voices import one as measure_sound
    from qwen_tts import Qwen3TTSModel
    from seamlib import measure
    from qwen_tts.inference.qwen3_tts_model import VoiceClonePromptItem

    np.seterr(all="ignore")
    tag = f"{a.key}{1 if a.kind == 'close' else 2}-{a.kind}"
    base = f"say-{a.name}"
    setting = f"{base} · {v['robot']}"
    chosen = np.load(VOICE / "chosen.npy")
    ident = v["identity"]
    spellings = json.loads((VOICE / "spellings.json").read_text())
    (WORK / "say").mkdir(parents=True, exist_ok=True)
    # One at a time: the levelling and the render keep scratch files under fixed names, and two runs at once
    # have been seen to take each other's sound. A second run waits here for the first.
    import fcntl

    lock = open(WORK / "say" / ".lock", "w")  # noqa: SIM115 (held until the process ends)
    fcntl.flock(lock, fcntl.LOCK_EX)
    model = item = None
    said = HERE / "said"  # every take the model has given, by the text and the seed: a text is said once
    said.mkdir(exist_ok=True)
    key = hashlib.sha256((sha(VOICE / "voice.json") + "\n" + text).encode()).hexdigest()[:16]
    tries, kept = [], None
    for seed in [a.seed] if a.seed is not None else v["seeds"]:
        t0 = time.time()
        raw = said / f"{key}-s{seed}.wav"
        if a.again or not raw.exists():
            if model is None:
                model = Qwen3TTSModel.from_pretrained(str(snapshot), device_map="cuda:0", dtype=torch.float16)
                item = VoiceClonePromptItem(**torch.load(VOICE / "prompt.pt"))
            torch.manual_seed(seed)
            wavs, sr = model.generate_voice_clone(
                text=text, language="English", voice_clone_prompt=[item], **v["generation"]
            )
            sf.write(raw, np.asarray(wavs[0], dtype=np.float32), sr, subtype="PCM_16")
            (said / f"{key}.txt").write_text(text + "\n")
            fresh = True
        else:
            fresh = False
        for f in (STEMS / base / tag).glob("*.wav"):  # the layers of an earlier seed's take are not this take's
            f.unlink()
        made = voicelib.stem(
            raw, text, STEMS / base / tag, v["moved_after"], STEMS / f"{base}-asmade" / tag, pin_hz=v.get("pin_hz")
        )
        dry = STEMS / base / tag / "dry.wav"
        x, _ = mixed(setting, tag)
        mix_wrong, mix_names = compare(text.split(), listen(to16k(x), times=False))
        made["words_wrong"], spelt = sift(made["words_wrong"], spellings)
        mix_wrong, spelt_mix = sift(mix_wrong, spellings)
        s = measure_sound(dry, len(text.split()))
        as_made, _ = sf.read(STEMS / f"{base}-asmade" / tag / "dry.wav", dtype="float32")
        shift = round(12 * float(np.log2(v["pin_hz"] / voicelib.praat_median(as_made))), 2)
        t = dict(seed=seed, take_file=f"said/{raw.name}", said_now=fresh, seconds=made["seconds"], seconds_taken=round(time.time() - t0),
                 words_wrong=made["words_wrong"], names_heard_as=made["names_heard_as"], words_wrong_in_mix=mix_wrong, names_heard_as_in_mix=mix_names,
                 spelt_differently_by_the_recogniser=spelt + [q for q in spelt_mix if q not in spelt],
                 words_timed_by_guess=made["words_timed_by_guess"], cosine_against_chosen=embed.cos(embed.wespeaker(dry), chosen), f0_hz=s["pitch_hz"], moved_up_semitones=shift,
                 mix_lufs=round(lufs(x) - PY_OFFSET, 2), mix_true_peak=round(true_peak_db(x), 2))  # fmt: skip
        t["words_ok"] = not (t["words_wrong"] or t["names_heard_as"] or mix_wrong or mix_names)
        t["voice_ok"] = bool(
            t["cosine_against_chosen"] >= ident["min_cosine"]
            and ident["f0_hz"][0] <= t["f0_hz"] <= ident["f0_hz"][1]
            and ident["moved_up_semitones"][0] <= shift <= ident["moved_up_semitones"][1]
        )
        tries.append(t)
        print(f"seed {seed}: {t['seconds']}s  words {'as written' if t['words_ok'] else [t['words_wrong'], t['names_heard_as'], mix_wrong, mix_names]}  "
              f"cosine {t['cosine_against_chosen']} (at least {ident['min_cosine']})  pitch {t['f0_hz']} Hz ({ident['f0_hz'][0]} to {ident['f0_hz'][1]})  moved up {shift} st ({ident['moved_up_semitones'][0]} to {ident['moved_up_semitones'][1]})", flush=True)  # fmt: skip
        if t["words_ok"] and t["voice_ok"]:
            kept = t
            break
    if model is not None:
        del model
        torch.cuda.empty_cache()
    status = 0
    if kept is None:
        status = 2
        kept = max(tries, key=lambda t: (t["words_ok"], t["voice_ok"], t["cosine_against_chosen"]))
        print(
            f"NO TAKE PASSED. Writing seed {kept['seed']} all the same: LISTEN to it, or change the wording.",
            file=sys.stderr,
        )
        if kept is not tries[-1]:  # the stems on disk are the last seed's: make the kept one's again
            for f in (STEMS / base / tag).glob("*.wav"):
                f.unlink()
            voicelib.stem(
                said / f"{key}-s{kept['seed']}.wav",
                text,
                STEMS / base / tag,
                v["moved_after"],
                STEMS / f"{base}-asmade" / tag,
                pin_hz=v.get("pin_hz"),
            )

    lines = WORK / "say" / f"{a.name}__{tag}.lines.json"
    lines.write_text(
        json.dumps({"seams": {a.key: {a.kind: text, "plan": {a.kind: plan}, "part": {a.kind: a.part}}}}, indent=1)
        + "\n"
    )
    out = pathlib.Path(a.out).resolve()
    env = dict(os.environ, SEAM_LINES=str(lines), SEAM_RENDERS=str(out), PYTHONDONTWRITEBYTECODE="1")
    if a.episode:
        env["SEAM_EPISODE"] = a.episode
    if not a.film:
        env["SEAM_PIECE_ONLY"] = "1"
    cmd = [
        sys.executable,
        str(HERE / "seam_render4.py"),
        "spoken",
        "--seam",
        a.key,
        "--only",
        a.kind,
        "--name",
        a.name,
        "--setting",
        setting,
        "--jobs",
        str(a.jobs),
    ]
    subprocess.run(cmd, check=True, env=env, cwd=HERE.parent)

    piece = out / a.name / tag
    cues = json.loads((piece / "cues.json").read_text())
    said = " ".join(c["w"] for c in cues)
    assert said == text, "cues.json does not say the text"
    y, ysr = sf.read(piece / "sound.wav", dtype="float32")
    secs = len(y) / ysr
    probe = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(piece / "card.mp4")],
        capture_output=True,
        text=True,
        check=True,
    )
    card_secs = float(probe.stdout)
    assert abs(card_secs - secs) < 0.05, f"card.mp4 is {card_secs}s and sound.wav {secs}s"
    record = dict(
        treatment="spoken", line=tag, part=a.part, speaker="Seymour", generated=True, voice=setting, words=text, plan=plan,
        seam_seconds=round(secs, 3), lead_seconds=0.9 if a.kind == "close" else 0.8,
        voice_file="voice.wav", sound_file="sound.wav", cues_file="cues.json", card_file="card.mp4", words_timed=cues,
        sound_measured=measure(piece / "sound.wav"),
        seymour=dict(voice_json_sha256=sha(VOICE / "voice.json"), model=v["model"], snapshot=v["snapshot"], route=v["route"], kept=kept, tries=tries,
                     passed=status == 0),
    )  # fmt: skip
    if a.film and (piece / "seam.json").exists():
        record = {
            **json.loads((piece / "seam.json").read_text()),
            "seymour": record["seymour"],
            "sound_measured": record["sound_measured"],
        }
    (piece / "seam.json").write_text(json.dumps(record, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"{piece}/  card.mp4 {card_secs:.3f}s  sound.wav {secs:.3f}s  {record['sound_measured']['lufs']} LUFS  {record['sound_measured']['tp']} dBTP  "
          f"seed {kept['seed']}  cues say the text exactly" + ("" if status == 0 else "  ** NO TAKE PASSED THE CHECKS **"))  # fmt: skip
    return status


if __name__ == "__main__":
    sys.exit(main())
