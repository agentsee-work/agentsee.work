#!/usr/bin/env python3
"""
Render the episode from the edit list, the cues and the cards.

    ./tools/assemble.py ep0
    ./tools/assemble.py ep0 --audio-only          # the feed, no video
    ./tools/assemble.py ep0 --fast                # quick encodes, for checking the cut
    ./tools/assemble.py ep0 --dialogue-in 6.0 --bed-out 24 --no-bed

Everything before this decided; this one renders. It reads
build/episodes/<slug>/{manifest,edl}.json, transcript/words.json, cards/ and
the cues in build/audio/delivery, and writes build/episodes/<slug>/out/:

  episode.wav / episode.mp3   the mix, -16 LUFS -1 dBTP, mp3 tagged with cover and chapters
  episode.mp4                 1080p24, title card, two-up, chapter cards, end card
  captions.srt                for YouTube, in the output's time
  chapters.txt                YouTube's description format
  transcript.txt              speaker turns, in the output's time
  thumbnail.png
  contact.png                 eight frames of the video, for a glance
  qc.json                     what was measured, not what was predicted

The shape of the opening is fixed here and worth stating once. The sting
plays from 0 and lands on its tonic at 6.4s with three beats of silence
after it — that gap was written so a title can resolve into it. Dialogue
enters at --dialogue-in (6.0s), just as the sting lands, with the bed loop
under it, and the bed fades out by --bed-out. The title card crossfades
into the two-up over the first word. At the end the outro starts half a
second after the last word, the end card fades in with it, and the episode
ends when the outro does.

Levels. Each speaker's track is gated by their own word timing (not a
threshold — a threshold gate breathes), matched to the other speaker,
summed, and normalised to -16 LUFS. Cues arrive already levelled by
cues.py: foreground at -16, the bed at -30. The whole mix is then measured,
limited and normalised once more, and the number reported is a measurement
of the written file. See cues.py for why not the forecast.

A part of a split recording may have a seam at its start, its end or both
(seam.py): sound and picture made outside the recording. At the start it
comes in where the dialogue would, at --dialogue-in, with the title card
crossfading into its picture and the bed under it, and the bed runs on by
the seam's length so it fades under the first words as it always does. At
the end it follows the last word, and the outro and the end card follow it
as they would have followed the word; the bed comes back under it, in under
the last words and out under the first of the outro. Its sound is measured and given a
plain gain to the loudness the cut dialogue measured, before the mix is
mastered; then its stretch of the finished mix is measured beside the
dialogue's, and qc.json holds both ("seams"). Its words go into the
captions and the transcript under its speaker's name, and a marked seam is
a chapter. With no picture of its own it is shown as cards with its words.
"""

import argparse
import datetime as dt
import math
import pathlib
import shutil
import sys

import numpy as np
import soundfile as sf

import seam
from eplib import (
    CUES,
    RATE,
    ROOT,
    aac_under,
    cap_first,
    caption_cues,
    cut_with_crossfades,
    die,
    ep_dir,
    hms,
    level_to,
    load_json,
    map_words,
    measure,
    need,
    normalise,
    part_of,
    qc_kept,
    qc_rows,
    qc_stamp,
    run,
    save_json,
    show_name,
    speech_intervals,
    tidy_words,
    video_codec,
    video_offset,
    write_srt,
)

CUE = {"sting": "01-sting.wav", "bed": "bed-loop.wav", "button": "04-button.wav", "outro": "02-outro.wav"}
XF_IN, XF_END = 0.6, 1.0  # crossfades: card -> two-up, two-up -> end card
OUTRO_GAP = 0.5  # silence between the last word and the outro
CLOSE_BED = (2.0, 2.0)  # the bed under a seam at the end: seconds in before the seam, and out after the outro starts
SEAM_LU = 1.0  # how far a seam's speech may sit from the dialogue's loudness in the finished mix


# ── audio helpers ─────────────────────────────────────────────────────────────


def load_mono(path):
    x, r = sf.read(str(path), dtype="float64", always_2d=True)
    if r != RATE:
        die(f"{path} is {r} Hz, not {RATE}; ingest should have resampled it")
    return x.mean(axis=1)


def load_stereo(path):
    x, r = sf.read(str(path), dtype="float64", always_2d=True)
    if r != RATE:
        die(f"{path} is {r} Hz, not {RATE}")
    if x.shape[1] == 1:
        x = np.repeat(x, 2, axis=1)
    return x[:, :2]


def highpass(x, hz=80.0):
    from scipy.signal import butter, sosfiltfilt

    return sosfiltfilt(butter(2, hz, "hp", fs=RATE, output="sos"), x)


def sound_intervals(track, ivs, min_len=0.25, below=10.0):
    """Speech-level sound on a track that the transcript has no word for: a
    laugh, an interjection Whisper dropped. The gate has to open for it —
    gating by the words alone is what made a reply vanish."""
    hop = RATE // 100
    n = len(track) // hop * hop
    env = 20 * np.log10(np.sqrt((track[:n].reshape(-1, hop) ** 2).mean(1)) + 1e-9)
    inw = np.zeros(len(env), dtype=bool)
    for a, b in ivs:
        inw[max(0, int(a * 100)) : int(b * 100) + 1] = True
    if not inw.any():
        return []
    peaks = [env[max(0, int(a * 100)) : int(b * 100) + 1].max() for a, b in ivs if int(b * 100) + 1 > int(a * 100)]
    level = float(np.percentile(peaks, 30)) - below
    loud = np.append((env > level) & ~inw, False)
    out, start = [], None
    for i, v in enumerate(loud):
        if v and start is None:
            start = i
        elif not v and start is not None:
            if (i - start) / 100 >= min_len:
                out.append([start / 100, i / 100])
            start = None
    return out


def merge_intervals(ivs, gap):
    out = []
    for a, b in sorted(ivs):
        if out and a - out[-1][1] <= gap:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return out


def gate_envelope(n, intervals, floor_db, pre=0.2, post=0.35, ramp=0.15):
    """1 inside speech (widened by pre/post), floor outside, smooth edges.
    Built from the words, so it opens for speech and nothing else."""
    from scipy.ndimage import uniform_filter1d

    mask = np.zeros(n, dtype=np.float64)
    for a, b in intervals:
        i0, i1 = max(0, int((a - pre) * RATE)), min(n, int((b + post) * RATE))
        if i1 > i0:
            mask[i0:i1] = 1.0
    k = max(1, int(ramp * RATE))
    smooth = uniform_filter1d(uniform_filter1d(mask, k), k)
    floor = 10 ** (floor_db / 20)
    return floor + (1 - floor) * smooth


def fade(x, seconds, at_start=True):
    n = min(len(x), int(seconds * RATE))
    if n <= 0:
        return x
    env = 0.5 - 0.5 * np.cos(np.linspace(0, math.pi, n))
    if at_start:
        x[:n] *= env[:, None] if x.ndim == 2 else env
    else:
        x[-n:] *= env[::-1][:, None] if x.ndim == 2 else env[::-1]
    return x


def add(mix, clip, at):
    i0 = int(round(at * RATE))
    i1 = min(len(mix), i0 + len(clip))
    if i1 > i0:
        mix[i0:i1] += clip[: i1 - i0]


def measured(path, label, qc):
    m = measure(path)
    qc[label] = m
    return m


# ── stages ────────────────────────────────────────────────────────────────────


def dialogue_bus(d, m, words, args, qc):
    """Per-speaker gate, match, sum, and a plain gain to the target. Returns
    the path of the full-length dialogue as a float file, peaks and all:
    compression and limiting wait until after the cut (see eplib.COMPRESSOR).
    It does not depend on the edit, so a variant reuses the last one
    unless --force, or unless what it was built from has changed: the
    tracks, their offsets or the levelling. The offsets matter most. A
    manifest corrected after the bus was built, and the bus reused, put
    one voice of episode 1 back 1.5 s out of place while the edit and
    the picture were right."""
    mix_dir = d / "mix"
    mix_dir.mkdir(exist_ok=True)
    norm = mix_dir / "dialogue.wav"
    sig = bus_signature(m, args)
    if norm.exists() and (mix_dir / "dialogue.json").exists() and not args.force:
        cached = load_json(mix_dir / "dialogue.json")
        if cached.get("signature") == sig:
            qc.update({k: v for k, v in cached.items() if k != "signature"})
            print(f"  dialogue bus reused ({cached['dialogue_bus']['lufs']:.1f} LUFS)")
            return norm
        print("  dialogue bus rebuilt: " + what_changed(cached.get("signature"), sig))
    n = int(math.ceil(m["duration"] * RATE))
    bus = np.zeros(n)
    for p in m["participants"]:
        x = load_mono(d / p["audio"]["file"])
        x = highpass(x, args.highpass)
        off = int(round(p["offset"] * RATE))
        track = np.zeros(n)
        seg = x[: max(0, n - off)]
        track[off : off + len(seg)] = seg
        mine = [w for w in words if w["spk"] == p["short"]]
        ivs = speech_intervals(mine, merge_gap=0.5)
        extra = sound_intervals(track, ivs)
        ivs = merge_intervals(ivs + extra, 0.5)
        track *= gate_envelope(n, ivs, args.gate_db)
        tmp = mix_dir / f"_{p['short']}.wav"
        sf.write(tmp, track.astype(np.float32), RATE, subtype="FLOAT")
        meas = measure(tmp, args.speaker_lufs)
        if meas is None:
            die(f"{p['short']}: nothing measurable on the gated track")
        gain = 10 ** ((args.speaker_lufs - meas["lufs"]) / 20)
        qc[f"speaker_{p['short']}"] = {
            "gated_lufs": meas["lufs"],
            "gain_db": round(20 * math.log10(gain), 2),
            "speech_seconds": round(sum(b - a for a, b in ivs), 1),
        }
        print(
            f"  {p['short']:<8} gated {meas['lufs']:6.1f} LUFS -> {args.speaker_lufs} "
            f"({20 * math.log10(gain):+.1f} dB), speaks {qc[f'speaker_{p["short"]}']['speech_seconds']:.0f}s, "
            f"{len(extra)} sounds with no word kept open"
        )
        bus += track * gain
        tmp.unlink()
    raw = mix_dir / "dialogue-raw.wav"
    sf.write(raw, bus.astype(np.float32), RATE, subtype="FLOAT")
    meas = level_to(raw, norm, args.target)
    qc["dialogue_bus"] = meas
    save_json(
        mix_dir / "dialogue.json",
        {**{k: v for k, v in qc.items() if k == "dialogue_bus" or k.startswith("speaker_")}, "signature": sig},
    )
    print(f"  dialogue bus {meas['lufs']:.1f} LUFS, peaks to {meas['tp']:.1f} dBTP, uncontrolled until the cut")
    return norm


def bus_signature(m, args):
    """What the dialogue bus is a function of, besides the edit."""
    return {
        "tracks": [[p["short"], p["audio"]["file"], p["audio"]["duration"], p["offset"]] for p in m["participants"]],
        "duration": m["duration"],
        "highpass": args.highpass,
        "gate_db": args.gate_db,
        "speaker_lufs": args.speaker_lufs,
        "target": args.target,
    }


def twoup_signature(m, args, framing=None):
    """What the two-up picture is a function of."""
    return {
        "framing": {k: [v["x0"], v["moves"]] for k, v in (framing or {}).items()},
        "tracks": [
            [
                p["short"],
                p["video"]["file"],
                p["video"]["duration"],
                video_offset(p),
                (p.get("layout") or {}).get("centre", 0),
            ]
            for p in m["participants"]
        ],
        "fps": m["fps"],
        "duration": m["duration"],
        "fast": bool(args.fast),
    }


def what_changed(old, new):
    if not isinstance(old, dict):
        return "no record of what the last one was built from"
    diff = [k for k in new if old.get(k) != new[k]]
    if "tracks" in diff:
        offs = [(t[0], t[3]) for t in new["tracks"]]
        was = {t[0]: t[3] for t in old.get("tracks", []) if len(t) > 3}
        if any(was.get(k) != v for k, v in offs) and all(
            t[1:3] == o[1:3] for t, o in zip(new["tracks"], old.get("tracks", []))
        ):
            return "offsets changed, " + ", ".join(f"{k} {was.get(k)} -> {v}" for k, v in offs if was.get(k) != v)
    return "changed: " + ", ".join(diff)


def cut_audio(norm_path, edl, ends=None):
    """The dialogue in output order, crossfaded across every join, silent
    under the cards. See eplib.cut_with_crossfades for why 20 ms, and for
    `ends`, which a part of a split recording needs."""
    return cut_with_crossfades(load_mono(norm_path), edl["items"], xf=0.02, ends=ends)


def seam_sound(d, it, rec, level, mix_dir):
    """A seam's sound as the mix takes it, and what was measured: two channels (one channel goes into both
    at -3 dB, as the dialogue does, so it measures as the mono did), as long as its item, and given a plain
    gain to `level`, the loudness the cut dialogue measured. Nothing else is done to it: a made seam is not
    compressed or limited here, and the master's limiter is the only one it meets. A seam laid `--as-made`
    (no speech in it to match) keeps the level it came with."""
    x, r = sf.read(str(d / rec["audio"]), dtype="float64", always_2d=True)
    if r != RATE:
        die(f"{rec['audio']} is {r} Hz, not {RATE}: lay the seam again with `episode.py seam`")
    x = np.repeat(x / math.sqrt(2), 2, axis=1) if x.shape[1] == 1 else x[:, :2]
    n = int(round(it["dur"] * RATE))
    x = np.vstack([x, np.zeros((max(0, n - len(x)), 2))])[:n]
    tmp = mix_dir / f"_seam-{it['at']}.wav"
    sf.write(tmp, x.astype(np.float32), RATE, subtype="FLOAT")
    made = measure(tmp)
    tmp.unlink()
    if made is None or not math.isfinite(made["lufs"]):
        die(f"{rec['audio']}: nothing in it that a loudness meter can read; lay the seam again with its sound")
    gain = 0.0 if rec.get("level") == "made" else level - made["lufs"]
    return x * 10 ** (gain / 20), {"made_lufs": made["lufs"], "made_tp": made["tp"], "gain_db": round(gain, 2)}


def music_and_mix(d, edl, dialogue, args, qc, seams=None):
    """Lay the cues around the cut dialogue, and the seams where the edit has them (`seams`: their records,
    seam.checked). Returns (wav path, timings)."""
    cues = {k: load_stereo(CUES / v) for k, v in CUE.items()}
    din = args.dialogue_in
    dlen = len(dialogue) / RATE
    outro_start = din + dlen + OUTRO_GAP
    total = outro_start + len(cues["outro"]) / RATE
    mix = np.zeros((int(math.ceil(total * RATE)), 2))
    mix_dir = d / "mix"

    # dialogue, mono into both channels at -3 dB so it measures as the mono did
    add(mix, np.repeat(dialogue[:, None] / math.sqrt(2), 2, axis=1), din)

    # the seams, where the cut dialogue is silent for them, at the dialogue's own level
    laid = []
    for it in edl["items"]:
        if it["type"] != "seam":
            continue
        rec = (seams or {})[(it["at"], it["name"])]
        x, got = seam_sound(d, it, rec, qc["dialogue"]["lufs"], mix_dir)
        add(mix, x, din + it["out"])
        laid.append(
            {
                "at": it["at"],
                "name": it["name"],
                "starts": round(din + it["out"], 3),
                "seconds": it["dur"],
                "speaker": rec.get("speaker"),
                "generated": bool(rec.get("generated")),
                "level": rec.get("level") or "speech",
                "sha256": rec.get("sha256"),
                **got,
            }
        )
    # the bed is under the first of the talk; a seam before the talk has it too, and the talk keeps its share
    bed_out = args.bed_out + seam.lead(edl["items"])

    add(mix, cues["sting"], 0.0)
    close_bed = None
    if not args.no_bed:
        loop = cues["bed"]
        reps = int(math.ceil((bed_out - args.bed_in) / (len(loop) / RATE))) + 1
        bed = np.tile(loop, (reps, 1))[: int((bed_out - args.bed_in) * RATE)].copy()
        bed *= 10 ** (args.bed_gain / 20)
        fade(bed, 0.5, True)
        fade(bed, args.bed_fade, False)
        add(mix, bed, args.bed_in)
        # a seam after the talk has the bed under it as well, so its pauses are not dead air before the outro:
        # in under the last words, out under the first of the outro
        close = seam.tail(edl["items"])
        if close:
            t0 = max(din + close[0] - CLOSE_BED[0], bed_out)
            t1 = min(max(din + close[1], outro_start) + CLOSE_BED[1], total)
            if t1 > t0:
                reps = int(math.ceil((t1 - t0) / (len(loop) / RATE))) + 1
                bed = np.tile(loop, (reps, 1))[: int((t1 - t0) * RATE)].copy()
                bed *= 10 ** (args.bed_gain / 20)
                fade(bed, CLOSE_BED[0], True)
                fade(bed, CLOSE_BED[1] + OUTRO_GAP, False)
                add(mix, bed, t0)
                close_bed = {"in": round(t0, 3), "out": round(t1, 3)}
    buttons = []
    for it in edl["items"]:
        if it["type"] == "card":
            b = cues["button"][: int(it["dur"] * RATE)].copy()
            fade(b, 0.25, False)
            add(mix, b, din + it["out"])
            buttons.append(round(din + it["out"], 3))
    add(mix, cues["outro"], outro_start)

    full = mix_dir / (f"full-raw-{args.tag}.wav" if getattr(args, "tag", None) else "full-raw.wav")
    sf.write(full, mix.astype(np.float32), RATE, subtype="FLOAT")
    out = d / "out"
    out.mkdir(exist_ok=True)
    wav = out / (f"variant-{args.tag}.wav" if getattr(args, "tag", None) else "episode.wav")
    meas = normalise(full, wav, args.target, args.tp, limiter=True)
    qc["episode_wav"] = meas
    timings = {
        "dialogue_in": din,
        "dialogue_len": round(dlen, 3),
        "outro_start": round(outro_start, 3),
        "total": round(total, 3),
        "buttons": buttons,
        "bed": None if args.no_bed else {"in": args.bed_in, "out": bed_out, "fade": args.bed_fade},
    }
    if close_bed:
        timings["close_bed"] = close_bed
    print(
        f"  mix {meas['lufs']:.1f} LUFS, {meas['tp']:.1f} dBTP, {total:.1f}s "
        f"(dialogue in at {din}s, outro at {outro_start:.1f}s)"
    )
    if laid:
        # Measured where it ended up: each seam's stretch of the written file, beside the stretch the
        # recording's own words take. The bed and a button are in the second and too quiet to move it.
        src = [it for it in edl["items"] if it["type"] == "src"]
        talk = measure(wav, span=(din + src[0]["out"], din + src[-1]["out"] + src[-1]["t1"] - src[-1]["t0"]))
        for s in laid:
            got = measure(wav, span=(s["starts"], s["starts"] + s["seconds"]))
            s["lufs"] = got["lufs"] if got else None
            s["tp"] = got["tp"] if got else None
            s["dialogue_lufs"] = talk["lufs"] if talk else None
            s["off"] = round(got["lufs"] - talk["lufs"], 2) if got and talk else None
            print(
                f"  seam at the {s['at']}: {s['made_lufs']:.1f} LUFS as made, {s['gain_db']:+.1f} dB; in the mix "
                f"{s['lufs']:.1f} LUFS beside the dialogue's {s['dialogue_lufs']:.1f} ({s['off']:+.1f} LU)"
                if s["off"] is not None
                else f"  seam at the {s['at']}: could not be measured in the mix"
            )
    qc["seams"] = laid
    return wav, timings


def ffmetadata(chapters, total, path, title):
    lines = [";FFMETADATA1", f"title={title}", "artist=AgentSee", ""]
    for i, c in enumerate(chapters):
        end = chapters[i + 1]["t"] if i + 1 < len(chapters) else total
        lines += [
            "[CHAPTER]",
            "TIMEBASE=1/1000",
            f"START={int(c['t'] * 1000)}",
            f"END={int(end * 1000)}",
            f"title={c['title']}",
            "",
        ]
    path.write_text("\n".join(lines))
    return path


def cover_jpeg(path):
    from PIL import Image

    src = ROOT / "public/assets/brand/show-cover.png"
    Image.open(src).convert("RGB").resize((1400, 1400), Image.LANCZOS).save(path, quality=90)
    return path


def mp3(d, wav, meta, cfg, chapters_path, qc):
    out = d / "out" / "episode.mp3"
    cover = cover_jpeg(d / "mix" / "cover.jpg")
    year = (cfg.get("date") or dt.date.today().isoformat())[:4]
    run(
        [
            "ffmpeg",
            "-nostdin",
            "-y",
            "-i",
            wav,
            "-i",
            cover,
            "-i",
            chapters_path,
            "-map",
            "0:a",
            "-map",
            "1:v",
            "-map_metadata",
            "2",
            "-map_chapters",
            "2",
            "-c:a",
            "libmp3lame",
            "-b:a",
            "192k",
            "-id3v2_version",
            "3",
            "-metadata",
            f"title={meta['title']}",
            "-metadata",
            "artist=AgentSee",
            "-metadata",
            f"album={show_name()}",
            "-metadata",
            f"track={cfg.get('number', '')}",
            "-metadata",
            f"date={year}",
            "-metadata",
            "genre=Podcast",
            "-c:v",
            "copy",
            "-metadata:s:v",
            "title=Album cover",
            "-metadata:s:v",
            "comment=Cover (front)",
            out,
        ]
    )
    qc["episode_mp3"] = measure(out)
    r = run(["ffprobe", "-v", "error", "-show_chapters", "-of", "csv=p=0", out])
    qc["mp3_chapters"] = len([ln for ln in r.stdout.splitlines() if ln.strip()])
    return out


def chapter_cards(d, edl, theme, guest=None):
    """The chapter cards the edit asks for, drawn when they are not there. On
    a guest's episode the eye holds the guest's pose (show.face); cards drawn
    with another eye are removed first (cards.same_face), so a claim made
    since the last render shows."""
    from cards import same_face, static

    same_face(d, guest)
    made = []
    for it in edl["items"]:
        if it["type"] == "card":
            p = d / "cards" / f"{it['name']}.png"
            if not p.exists():
                static(
                    "chapter", theme, p, expr=guest["pose"] if guest else None, title=it["title"], number=it["number"]
                )
                made.append(p.name)
    return made


def two_up(d, m, args, framing=None):
    """The full-length picture: every participant side by side, at the
    arrangement the XML described (negative centre = left), no audio.

    Each panel is a slice of one camera. `framing` (frame.plan) says where
    each person's slice sits as the recording runs, so the panel looks at
    the face; without it the slice is the middle of the camera."""
    from frame import crop_x

    out = d / "mix" / "twoup.mp4"
    side = d / "mix" / "twoup.json"
    sig = twoup_signature(m, args, framing)
    if out.exists() and not args.force:
        cached = load_json(side) if side.exists() else None
        if cached == sig:
            return out
        print("  two-up rebuilt: " + what_changed(cached, sig))
    parts = sorted(m["participants"], key=lambda p: (p.get("layout") or {}).get("centre", 0))
    n = len(parts)
    pw, ph = 1920 // n, 1080
    cmd = ["ffmpeg", "-nostdin", "-y"]
    filt = []
    for i, p in enumerate(parts):
        cmd += ["-i", d / p["video"]["file"]]
        w, h = p["video"]["width"], p["video"]["height"]
        # centre crop to the panel's aspect, then scale to the panel
        cw = min(w, int(h * pw / ph))
        ch = min(h, int(w * ph / pw))
        pl = (framing or {}).get(p["short"])
        x = f"'{crop_x(pl, w)}'" if pl and pl["slice"] == cw else f"(iw-{cw})/2"
        filt.append(
            f"[{i}:v]tpad=start_duration={video_offset(p)},"
            f"crop={cw}:{ch}:{x}:(ih-{ch})/2,"
            f"scale={pw}:{ph}:flags=lanczos,setsar=1,fps={m['fps']}[p{i}]"
        )
    filt.append("".join(f"[p{i}]" for i in range(n)) + (f"hstack=inputs={n}[v]" if n > 1 else "null[v]"))
    cmd += [
        "-filter_complex",
        ";".join(filt),
        "-map",
        "[v]",
        "-t",
        m["duration"],
        *video_codec(args.fast, args.cpu_encode, final=False),
        "-pix_fmt",
        "yuv420p",
        out,
    ]
    run(cmd)
    save_json(side, sig)
    return out


def frame_plan(items, fps):
    """How many frames each item gets, from the cumulative output time, so
    the picture never drifts from the sound. Trimming each stretch by
    seconds rounds every one up to a frame, and seventy of those put the
    video a quarter of a second behind the audio by the end."""
    plan, t = [], 0.0
    for it in items:
        length = (it["t1"] - it["t0"]) if it["type"] == "src" else it["dur"]
        f0, f1 = round(t * fps), round((t + length) * fps)
        plan.append(max(1, f1 - f0))
        t += length
    return plan


def episode_video(
    d, edl, twoup, audio, timings, chapters_path, args, m, out=None, limit=None, travel=None, pictures=None
):
    """The whole picture in one encode: the kept stretches of the two-up
    trimmed frame-exact and joined, chapter cards held for their length,
    the title and end cards faded in and out, the mixed audio (encoded
    already, and held under the ceiling: aac_under) and the chapter marks
    muxed in. It used to be two encodes — the joined
    stretches to an intermediate file, then that file between the cards —
    and the intermediate took a minute and a half on every render to be
    thrown away.

    `travel` is the guest's eye leaving each card for the corner of the
    picture (cards.travellers): {"title" or a card's name: (pattern, frames,
    fit)}, laid over the talk from the frame the card ends on.

    `pictures` are the seams' ({(at, name): file}, seam.picture): each is
    cut in whole where its item is, for exactly the frames the item has,
    its last frame held if it is a frame short. At the start the title card
    crossfades into it as it would into the talk; at the end its last frame
    is what the end card fades in over."""
    cards = d / "cards"
    title, end = cards / "title.mp4", cards / "end.mp4"
    for p in (title, end):
        if not p.exists():
            die(f"{p.relative_to(ROOT)} missing — run cards.py first")
    out = out or d / "out" / "episode.mp4"
    fps = m["fps"]
    din, total, outro = timings["dialogue_in"], timings["total"], timings["outro_start"]
    if limit:
        total = min(total, limit)  # a bounded render, for checks
    pad = OUTRO_GAP + XF_END
    cmd = ["ffmpeg", "-nostdin", "-y", "-i", title, "-i", end, "-i", audio, "-i", chapters_path]
    filt, labels = [], []
    k = 4
    plan = frame_plan(edl["items"], fps)
    # The kept stretches between two cards are one branch: the two-up opened
    # once more as its own input, seeked to the chapter and read only across
    # it, with the chapter's frames chosen by number and re-timed to run
    # on. One decoder per chapter, each bounded to its own stretch of the
    # file, is what keeps the memory flat: one trim branch per stretch (680
    # on episode 1) made every frame visit every branch, and one select per
    # chapter over a single decode let the decoder run the whole file ahead
    # of the encoder, fifty gigabytes of frames waiting on a concat.
    #
    # A branch reads forward only, so it also ends wherever the edit does not:
    # a passage cut.py moved (edl "moves") is its own branch, seeked to where
    # it was recorded. A select takes frames in the order they are decoded
    # whatever order it is asked for them in, and the first episode with a
    # move had the sound in the new order over the picture in the old one. A
    # long jump forward ends the branch too, so it does not decode the minutes
    # in between to throw them away.
    groups, cur = [], []
    for it, nf in zip(edl["items"], plan):
        if it["type"] == "src":
            sf_ = round(it["t0"] * fps)
            if cur and not (cur[-1][0] <= sf_ <= cur[-1][0] + cur[-1][1] + 30 * fps):
                groups.append(("src", cur))
                cur = []
            cur.append((sf_, nf))
        else:
            if cur:
                groups.append(("src", cur))
                cur = []
            groups.append((it["type"], (it, nf)))
    if cur:
        groups.append(("src", cur))
    # The eye that is still to play over the talk: (pattern, frames, the frame it has reached). A branch
    # shorter than what is left hands the rest to the next one; a card puts its own in its place.
    travel = travel or {}
    riding = (*travel["title"][:2], 0) if travel.get("title") else None
    for i, (kind, g) in enumerate(groups):
        if kind == "seam":
            # a made picture, whole; no eye rides out of it, nor over it from the card before
            it, nf = g
            riding = None
            cmd += ["-i", pictures[(it["at"], it["name"])]]
            filt.append(
                f"[{k}:v]fps={fps},scale=1920:1080:flags=lanczos,format=yuv420p,setsar=1,"
                f"tpad=stop_mode=clone:stop_duration=1,trim=start_frame=0:end_frame={nf},setpts=PTS-STARTPTS[s{i}]"
            )
            k += 1
            labels.append(f"[s{i}]")
            continue
        if kind == "src":
            first = g[0][0]
            last = g[-1][0] + g[-1][1] - 1
            # half a frame early, so the first frame decoded is `first` exactly
            cmd += [
                "-ss",
                f"{(first - 0.5) / fps:.6f}" if first else "0",
                "-t",
                f"{(last - first + 1.5) / fps:.6f}",
                "-i",
                twoup,
            ]
            expr = "+".join(f"between(n,{sf_ - first},{sf_ + nf - 1 - first})" for sf_, nf in g)
            total_frames = sum(nf for _, nf in g)
            cut_ = f"[{k}:v]select='{expr}',setpts=N/FRAME_RATE/TB,trim=end_frame={total_frames}"
            if riding:
                pattern, frames, at = riding
                k += 1
                cmd += ["-framerate", str(fps), "-start_number", str(at), "-i", pattern]
                filt.append(f"{cut_}[b{i}]")
                filt.append(f"[{k}:v]format=yuva420p,setpts=N/FRAME_RATE/TB[o{i}]")
                filt.append(f"[b{i}][o{i}]overlay=0:0:eof_action=pass:format=yuv420[s{i}]")
                riding = (pattern, frames, at + total_frames) if at + total_frames < frames else None
            else:
                filt.append(f"{cut_}[s{i}]")
        else:
            it, nf = g
            riding = (*travel[it["name"]][:2], 0) if travel.get(it["name"]) else None
            cmd += ["-loop", "1", "-framerate", str(fps), "-t", str(it["dur"]), "-i", cards / f"{it['name']}.png"]
            filt.append(f"[{k}:v]format=yuv420p,setsar=1,trim=start_frame=0:end_frame={nf},setpts=PTS-STARTPTS[s{i}]")
        k += 1
        labels.append(f"[s{i}]")
    # one timebase and format for the three streams xfade sees
    filt.append(
        "".join(labels) + f"concat=n={len(labels)}:v=1:a=0,format=yuv420p,fps={fps},"
        f"tpad=stop_mode=clone:stop_duration={pad}[cut]"
    )
    filt.append(f"[0:v]format=yuv420p,fps={fps}[title]")
    filt.append(f"[1:v]format=yuv420p,fps={fps}[end]")
    filt.append(f"[title][cut]xfade=transition=fade:duration={XF_IN}:offset={din}[a]")
    filt.append(f"[a][end]xfade=transition=fade:duration={XF_END}:offset={outro}[v]")
    cmd += [
        "-filter_complex",
        ";".join(filt),
        "-map",
        "[v]",
        "-map",
        "2:a",
        "-map_metadata",
        "3",
        "-map_chapters",
        "3",
        *video_codec(args.fast, args.cpu_encode),
        "-pix_fmt",
        "yuv420p",
        "-r",
        str(fps),
        "-c:a",
        "copy",
        "-movflags",
        "+faststart",
        "-t",
        total,
        out,
    ]
    run(cmd)
    return out


def picture_check(edl, video, twoup, din, fps, moments=24):
    """Is the picture the one the edit list asks for? The sound is cut from
    the edit list by one route and the picture by another, and nothing else
    compares the two: the first episode with a moved passage went to review
    with every frame after the move wrong, and its levels, captions and
    chapters all correct.

    For moments spread across the episode, and one each side of every join
    where the edit leaves the recording's order, the frame of the finished
    video is set against the two-up: the frame the edit list puts there
    (or its neighbour either side, since a seek lands within a frame), and
    the frames three and six frames and a second before and after it. The
    right one has to be the closest, and close. Returns what was checked and
    the moments that were not right; small grey frames, a minute or two.

    What it catches is the picture of another moment, and a slip of three
    frames or more where somebody is moving. Between people who are sitting
    still a slip looks the same as none."""
    import subprocess

    w, h = 160, 90
    one = 1 / fps

    def frame(path, t):
        r = subprocess.run(
            ["ffmpeg", "-nostdin", "-v", "error", "-ss", f"{max(0.0, t):.3f}", "-i", str(path), "-frames:v", "1"]
            + ["-vf", f"scale={w}:{h},format=gray", "-f", "rawvideo", "-"],
            capture_output=True,
        )
        return np.frombuffer(r.stdout, dtype=np.uint8).astype(np.int16) if len(r.stdout) == w * h else None

    src = [it for it in edl["items"] if it["type"] == "src"]
    long_ = [it for it in src if it["t1"] - it["t0"] >= 1.5 and it["out"] > 1.0]
    pick = long_[:: max(1, len(long_) // moments)]
    for a, b in zip(src, src[1:]):
        if b["t0"] < a["t0"] or b["t0"] - a["t1"] > 30:  # where episode_video starts another branch
            before = max((x for x in long_ if x["out"] <= a["out"]), key=lambda x: x["out"], default=None)
            after = min((x for x in long_ if x["out"] >= b["out"]), key=lambda x: x["out"], default=None)
            pick += [x for x in (before, after) if x is not None]
    checked, wrong = 0, []
    for it in sorted({id(x): x for x in pick}.values(), key=lambda x: x["out"]):
        mid = (it["t1"] - it["t0"]) / 2
        got = frame(video, din + it["out"] + mid)
        near = [frame(twoup, it["t0"] + mid + off) for off in (0.0, -one, one)]
        if got is None or near[0] is None:
            continue  # past the end of a bounded render
        checked += 1
        far = [frame(twoup, it["t0"] + mid + off) for off in (-3 * one, 3 * one, -6 * one, 6 * one, -1.0, 1.0)]
        right = min(float(np.abs(got - x).mean()) for x in near if x is not None)
        others = [float(np.abs(got - x).mean()) for x in far if x is not None]
        if right > 8.0 or (others and right > min(others) + 0.5):
            wrong.append(
                {
                    "t": round(din + it["out"] + mid, 2),
                    "src": round(it["t0"] + mid, 2),
                    "right": round(right, 2),
                    "others": [round(x, 2) for x in others],
                }
            )
    return {"checked": checked, "wrong": wrong}


def seam_picture_check(edl, video, pictures, din, moments=(0.3, 0.5, 0.8)):
    """Is each seam's picture where the edit puts it? The frame of the finished video at three moments
    inside the seam, set against the same moment of the seam's own picture: small grey frames, as
    picture_check reads them. {(at, name): {"checked", "wrong": [seconds into the episode]}}. A moment in
    the first second of a seam at the start is left out, where the title card is still fading."""
    import subprocess

    w, h = 160, 90

    def frame(path, t):
        r = subprocess.run(
            ["ffmpeg", "-nostdin", "-v", "error", "-ss", f"{max(0.0, t):.3f}", "-i", str(path), "-frames:v", "1"]
            + ["-vf", f"scale={w}:{h},format=gray", "-f", "rawvideo", "-"],
            capture_output=True,
        )
        return np.frombuffer(r.stdout, dtype=np.uint8).astype(np.int16) if len(r.stdout) == w * h else None

    out = {}
    for it in edl["items"]:
        if it["type"] != "seam":
            continue
        key = (it["at"], it["name"])
        checked, wrong = 0, []
        for f in moments:
            t = f * it["dur"]
            if it["at"] == "start" and t < XF_IN + 0.4:
                continue
            got, want = frame(video, din + it["out"] + t), frame(pictures[key], t)
            if got is None or want is None:
                continue
            checked += 1
            if float(np.abs(got - want).mean()) > 8.0:
                wrong.append(round(din + it["out"] + t, 2))
        out[key] = {"checked": checked, "wrong": wrong}
    return out


def src_to_out_safe(edl, t, shift):
    """The output second just before a cut at source second t."""
    last = max(
        (it for it in edl["items"] if it["type"] == "src" and it["t1"] <= t + 1e-3),
        key=lambda it: it["t1"],  # the latest in the recording, wherever a move set it down
        default=None,
    )
    return None if last is None else last["out"] + (last["t1"] - last["t0"]) + shift


def contact(video, out):
    info = run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", video]).stdout.strip()
    dur = float(info)
    run(
        [
            "ffmpeg",
            "-nostdin",
            "-y",
            "-i",
            video,
            "-vf",
            f"fps=8/{dur:.3f},scale=480:-1,tile=4x2",
            "-frames:v",
            "1",
            out,
        ]
    )
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("slug")
    ap.add_argument("--audio-only", action="store_true")
    ap.add_argument("--video-only", action="store_true", help="reuse out/episode.wav")
    ap.add_argument(
        "--text-only",
        action="store_true",
        help="only captions, transcript, chapters and thumbnail, from the last render",
    )
    ap.add_argument(
        "--check-picture",
        action="store_true",
        help="render nothing: set out/episode.mp4 against the edit list again and record it in out/qc.json",
    )
    ap.add_argument("--edl", help="an edit list other than edl.json")
    ap.add_argument("--tag", help="a variant: audio only, to out/variants/<tag>.mp3, nothing else touched")
    ap.add_argument("--fast", action="store_true", help="fast, lower-quality encodes")
    ap.add_argument("--force", action="store_true", help="re-render the two-up")
    ap.add_argument("--dialogue-in", type=float, default=6.0)
    ap.add_argument("--bed-in", type=float, default=6.4)
    ap.add_argument("--bed-out", type=float, default=24.0)
    ap.add_argument("--bed-fade", type=float, default=6.0)
    ap.add_argument("--bed-gain", type=float, default=0.0, help="dB on top of the bed's -30 LUFS")
    ap.add_argument("--no-bed", action="store_true")
    ap.add_argument("--cpu-encode", action="store_true", help="x264 even when the GPU encoder is there")
    ap.add_argument("--target", type=float, default=-16.0)
    ap.add_argument("--tp", type=float, default=-1.0)
    ap.add_argument("--speaker-lufs", type=float, default=-18.0)
    ap.add_argument("--gate-db", type=float, default=-18.0, help="level of a track while the other speaks")
    ap.add_argument("--highpass", type=float, default=80.0)
    ap.add_argument("--newsprint", action="store_true")
    a = ap.parse_args()
    need("ffmpeg", "ffprobe")

    d = ep_dir(a.slug)
    m = load_json(d / "manifest.json")
    edl = load_json(a.edl) if a.edl else load_json(d / "edl.json")
    if a.tag:
        a.audio_only = True
    words = load_json(d / "transcript" / "words.json")
    cfg = load_json(d / "episode.json") if (d / "episode.json").exists() else {}
    title = cfg.get("title") or a.slug
    # the seams the edit holds, each with its record and its files as they were laid (seam.py)
    seams = seam.checked(d, edl, strict=not a.edl)
    theme = "newsprint" if a.newsprint else "noir"
    for k, v in CUE.items():
        if not (CUES / v).exists():
            die(f"cue {v} not in {CUES.relative_to(ROOT)} — run cues.py / loop.py first")
    out = d / "out"
    out.mkdir(exist_ok=True)
    if a.check_picture:
        for p in (out / "episode.mp4", d / "mix" / "twoup.mp4", out / "qc.json"):
            if not p.exists():
                die(f"{p.relative_to(ROOT)} missing: nothing rendered to check")
        qc = load_json(out / "qc.json")
        qc["picture"] = picture_check(
            edl, out / "episode.mp4", d / "mix" / "twoup.mp4", qc["timings"]["dialogue_in"], m["fps"]
        )
        save_json(out / "qc.json", qc)
        ok = qc["picture"]["checked"] - len(qc["picture"]["wrong"])
        print(f"  picture: the right frame at {ok} of {qc['picture']['checked']} moments checked against the edit")
        for x in qc["picture"]["wrong"]:
            print(f"    wrong at {hms(x['t'], frac=False)} (recording {hms(x['src'], frac=False)})")
        return 1 if qc["picture"]["wrong"] else 0
    qc = {"slug": a.slug, "rendered": dt.datetime.now().isoformat(timespec="seconds")}
    was = load_json(out / "qc.json") if (out / "qc.json").exists() else {}
    # the files this run writes; the rows of qc.json about the others are the last render's, kept below
    wrote = {
        "episode.wav": not ((a.video_only or a.text_only) and (out / "episode.wav").exists()),
        "episode.mp3": not (a.video_only or a.text_only),
        "episode.mp4": not (a.audio_only or a.text_only),
    }

    # audio
    if not wrote["episode.wav"]:
        if not was:
            die(
                "out/episode.wav is there and out/qc.json is not: render the sound again (assemble without --video-only)"
            )
        timings = was["timings"]
        wav = out / "episode.wav"
        rendered = [(s["at"], s["name"], (s.get("sha256") or {}).get("audio")) for s in was.get("seams") or []]
        if rendered != [(k[0], k[1], (r.get("sha256") or {}).get("audio")) for k, r in seams.items()]:
            die(
                "out/episode.wav was mixed with other seams than the edit has now: "
                "render the sound again (assemble without --video-only or --text-only)"
            )
        qc["seams"] = was.get("seams") or []
    else:
        print("dialogue")
        norm = dialogue_bus(d, m, words["words"], a, qc)
        # a part starts and stops at a chapter's seam, against speech: 30 ms is half the fade that seam
        # had, and the limiter must not push the end of it off the end of the file
        part = part_of(d) is not None
        dialogue = cut_audio(norm, edl, ends=0.03 if part else None)
        # levelled and limited now, on the cut, so the compressor's state
        # runs on across every join
        import soundfile as sf

        suffix = f"-{a.tag}" if a.tag else ""
        cut_raw = d / "mix" / f"dialogue-cut-raw{suffix}.wav"
        cut_norm = d / "mix" / f"dialogue-cut{suffix}.wav"
        sf.write(cut_raw, dialogue.astype(np.float32), RATE, subtype="FLOAT")
        qc["dialogue"] = normalise(cut_raw, cut_norm, a.target, a.tp, limiter=True, compress=True, in_time=part)
        cut_raw.unlink(missing_ok=True)
        dialogue = load_mono(cut_norm)
        print(
            f"  cut dialogue {qc['dialogue']['lufs']:.1f} LUFS, {qc['dialogue']['tp']:.1f} dBTP, "
            f"range {qc['dialogue']['lra']:.1f} LU"
        )
        print("mix")
        wav, timings = music_and_mix(d, edl, dialogue, a, qc, seams)
    din = timings["dialogue_in"]

    if a.tag:
        vdir = out / "variants"
        vdir.mkdir(exist_ok=True)
        mp3_path = vdir / f"{a.tag}.mp3"
        chapters_v = seam.chapter_marks(edl, title, din, timings["outro_start"])
        ffm = ffmetadata(chapters_v, timings["total"], d / "mix" / f"chapters-{a.tag}.ffmeta", f"{title} [{a.tag}]")
        cover = cover_jpeg(d / "mix" / "cover.jpg")
        run(
            [
                "ffmpeg",
                "-nostdin",
                "-y",
                "-i",
                wav,
                "-i",
                cover,
                "-i",
                ffm,
                "-map",
                "0:a",
                "-map",
                "1:v",
                "-map_metadata",
                "2",
                "-map_chapters",
                "2",
                "-c:a",
                "libmp3lame",
                "-b:a",
                "192k",
                "-id3v2_version",
                "3",
                "-metadata",
                f"title={title} [{a.tag}]",
                "-metadata",
                "artist=AgentSee",
                "-c:v",
                "copy",
                "-metadata:s:v",
                "title=Album cover",
                mp3_path,
            ]
        )
        got = measure(mp3_path)
        words_kept = len(map_words(edl, words["words"], shift=din))
        report = {
            "tag": a.tag,
            "params": edl["params"],
            "stats": edl["stats"],
            "duration": round(timings["total"], 2),
            "dialogue_seconds": round(edl["duration"], 2),
            "removed_seconds": edl["removed_seconds"],
            "cuts": len(edl["removed"]),
            "words_kept": words_kept,
            "words_total": len(words["words"]),
            "lufs": got["lufs"] if got else None,
        }
        save_json(vdir / f"{a.tag}.json", report)
        src_edl = pathlib.Path(a.edl) if a.edl else d / "edl.json"
        if src_edl.resolve() != (vdir / f"{a.tag}.edl.json").resolve():
            shutil.copyfile(src_edl, vdir / f"{a.tag}.edl.json")
        lines = [
            f"{a.tag}: {report['duration']}s, {report['cuts']} cuts, {report['removed_seconds']}s removed, "
            f"params {edl['params']}",
            "",
        ]
        for r in edl["removed"]:
            ws_ = " ".join(w["w"] for w in words["words"] if w["t0"] < r["t1"] and w["t1"] > r["t0"])
            o = src_to_out_safe(edl, r["t0"], din)
            lines.append(
                f"  at {hms(o, False) if o is not None else '--:--:--'}  cut {r['t1'] - r['t0']:.2f}s  {r['why']:8}  {ws_}"
            )
        (vdir / f"{a.tag}.txt").write_text("\n".join(lines) + "\n")
        wav.unlink(missing_ok=True)
        (d / "mix" / f"full-raw-{a.tag}.wav").unlink(missing_ok=True)
        print(
            f"{mp3_path.relative_to(ROOT)}  {report['duration']}s  {report['cuts']} cuts  "
            f"{report['removed_seconds']}s removed  {got['lufs'] if got else '?'} LUFS"
        )
        return 0

    # chapters, in output time: the title chapter at 0, cards at their time, outro last; a marked seam is one
    chapters = seam.chapter_marks(edl, title, din, timings["outro_start"])
    (out / "chapters.txt").write_text(
        "\n".join(f"{hms(c['t'], False)[3:] if c['t'] < 3600 else hms(c['t'], False)} {c['title']}" for c in chapters)
        + "\n"
    )
    # One part of a split recording carries its mark in the files' own title, as it does wherever else
    # the title is written (eplib.marked); the thumbnail below draws the mark beside the words instead.
    from eplib import marked, part_mark

    named = marked(title, cfg.get("split"))
    chapters_path = ffmetadata(chapters, timings["total"], d / "mix" / "chapters.ffmeta", named)

    # A run that writes some of the files keeps what the last one measured of the others, while each is
    # still the file that was measured (eplib.qc_kept): --video-only used to drop the sound's rows and
    # --audio-only the picture's, and release.py then read a qc.json with half the render in it.
    kept, stamps, left = qc_kept(was, out, [name for name, written in wrote.items() if not written])
    for name, why in left:
        print(f"  out/qc.json: what was measured of out/{name} is left out, {why}: render it again to measure it")
    if a.text_only:
        if not was:
            die("out/qc.json missing: nothing rendered for --text-only to go on")
        stale = {k for name, _ in left for k in qc_rows(was, name)}
        qc = {**{k: v for k, v in was.items() if k not in stale}, **{k: v for k, v in qc.items() if k != "rendered"}}
    else:
        qc.update(kept)
        if wrote["episode.wav"] and "episode.mp4" in stamps:
            # the seams were laid again; the same seam is still the picture the video holds
            seen = {(s["at"], s["name"], str(s.get("sha256"))): s.get("picture") for s in was.get("seams") or []}
            for s in qc.get("seams") or []:
                if seen.get((s["at"], s["name"], str(s.get("sha256")))):
                    s["picture"] = seen[(s["at"], s["name"], str(s.get("sha256")))]
    if wrote["episode.mp3"]:
        mp3(d, wav, {"title": named}, cfg, chapters_path, qc)
        print(f"  mp3 {qc['episode_mp3']['lufs']:.1f} LUFS, {qc['mp3_chapters']} chapters")

    # text deliverables, in output time; a seam's words among the recording's, under its speaker's name
    mapped = map_words(edl, words["words"], shift=din)
    kept = len(mapped)
    mapped = seam.with_words(mapped, edl, seams.values(), shift=din)
    write_srt(caption_cues(mapped), out / "captions.srt")
    turns, cur = [], None
    for w in tidy_words(mapped):
        if cur is None or w["spk"] != cur["spk"] or w["t0"] - cur["t1"] > 2.0:
            cur = {"spk": w["spk"], "t0": w["t0"], "t1": w["t1"], "words": [w["w"]]}
            turns.append(cur)
        else:
            cur["words"].append(w["w"])
            cur["t1"] = w["t1"]
    names = words.get("speakers", {})
    (out / "transcript.txt").write_text(
        "\n".join(
            f"[{hms(t['t0'], False)}] {names.get(t['spk'], t['spk'])}: {cap_first(' '.join(t['words']))}\n"
            for t in turns
        )
    )
    qc["captions"] = len(caption_cues(mapped))
    qc["words_kept"] = kept
    qc["words_total"] = len(words["words"])
    for s in qc.get("seams") or []:
        s["words"] = sum(1 for w in mapped if w.get("seam") == s["name"])

    # thumbnail
    from banner import render
    from show import build, face

    guest = face(cfg)  # the guest's Seymour, on a guest's episode (AGE-159)
    html, w, h = build(
        "thumbnail",
        theme,
        cfg.get("thumb") or title,
        guest["pose"] if guest else None,
        part=part_mark(cfg.get("split")),
    )
    render(html, out / "thumbnail.png", w, h)

    # video
    if not a.audio_only and not a.text_only:
        print("video")
        made = chapter_cards(d, edl, theme, guest)
        if made:
            print(f"  chapter cards: {', '.join(made)}")
        # where each panel looks: at the face, a place per section of the edit (frame.py)
        from frame import faces, plan

        found = faces(d, m)
        framing = plan(found, m["participants"], edl, len(m["participants"])) if found else None
        if framing:
            keep = ("sections", "glides", "whole_before", "whole_after")
            qc["framing"] = {k: {x: v.get(x) for x in keep} for k, v in framing.items()}
            print(
                "  framing: the face whole in its panel "
                + ", ".join(
                    f"{k} {100 * (v.get('whole_after') or 0):.1f}%"
                    f" (from the middle {100 * (v.get('whole_before') or 0):.1f}%)"
                    for k, v in framing.items()
                )
            )
        else:
            qc["framing"] = None
            print("  warning: no faces found (build/venv-frame?): each panel is cut from the middle of its camera")
        twoup = two_up(d, m, a, framing)
        print(f"  {twoup.relative_to(ROOT)}")
        (d / "mix" / "cut.mp4").unlink(missing_ok=True)
        dips = aac_under(wav, d / "mix" / "episode.m4a", a.tp)
        qc["episode_mp4_dips"] = [{"t": t, "db": round(db, 1)} for t, db in sorted(dips.items())]
        if dips:
            print(
                f"  the encoder overshot {a.tp} dBTP: the video's audio dipped "
                + ", ".join(f"{db:.1f} dB at {hms(t, frac=False)}" for t, db in sorted(dips.items()))
            )
        travel = {}
        if guest:
            # the guest's eye leaves each card for the corner and plays there, over the talk
            from cards import travellers

            # not from the title card of a part that opens on a seam: the seam's picture follows it, not the talk
            names = [] if edl["items"][0]["type"] == "seam" else ["title"]
            names += [it["name"] for it in edl["items"] if it["type"] == "card"]
            travel = travellers(d, guest, theme, m["fps"], names)
            secs = round(next(iter(travel.values()))[1] / m["fps"], 2) if travel else 0
            off = sorted(k for k, v in travel.items() if v[2] > 4.0)
            print(f"  the eye leaves {len(travel)} cards for the corner, {secs}s each time")
            if off:
                print(f"  warning: the eye does not leave from where these cards drew it: {', '.join(off)}")
            qc["travel"] = {"cards": len(travel), "seconds": secs, "off": off}
        pictures = {key: seam.picture(d, rec, m["fps"], theme, guest) for key, rec in seams.items()}
        for key, rec in seams.items():
            if not rec.get("video"):
                print(f"  seam at the {key[0]}: no picture of its own, cards with its words ({pictures[key].name})")
        video = episode_video(
            d, edl, twoup, d / "mix" / "episode.m4a", timings, chapters_path, a, m, travel=travel, pictures=pictures
        )
        qc["episode_mp4"] = measure(video)
        qc["episode_mp4_duration"] = float(
            run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", video]).stdout.strip()
        )
        contact(video, out / "contact.png")
        print(f"  {video.relative_to(ROOT)}  {qc['episode_mp4_duration']:.1f}s  {qc['episode_mp4']['lufs']:.1f} LUFS")
        qc["picture"] = picture_check(edl, video, twoup, timings["dialogue_in"], m["fps"])
        print(
            f"  picture: the right frame at {qc['picture']['checked'] - len(qc['picture']['wrong'])} "
            f"of {qc['picture']['checked']} moments checked against the edit"
        )
        seen = seam_picture_check(edl, video, pictures, timings["dialogue_in"])
        for s in qc.get("seams") or []:
            s["picture"] = {**seen[(s["at"], s["name"])], "cards": not seams[(s["at"], s["name"])].get("video")}
            qc["picture"]["wrong"] += [{"t": t, "seam": s["name"]} for t in s["picture"]["wrong"]]
            print(
                f"  seam at the {s['at']}: its own picture at {s['picture']['checked'] - len(s['picture']['wrong'])} "
                f"of {s['picture']['checked']} moments checked"
            )

    qc["timings"] = timings
    qc["chapters"] = chapters
    qc["edl"] = {"items": len(edl["items"]), "removed_seconds": edl["removed_seconds"], "duration": edl["duration"]}
    # each measured file as it was when it was measured, so a later partial run can tell it from another
    now = dt.datetime.now().isoformat(timespec="seconds")
    fresh = {name: qc_stamp(out / name, now) for name, written in wrote.items() if written and qc_rows(qc, name)}
    qc["files"] = {**stamps, **fresh}
    save_json(out / "qc.json", qc)
    print(f"{(out / 'qc.json').relative_to(ROOT)}")
    if (qc.get("picture") or {}).get("wrong") and not a.audio_only:
        # after qc.json is written, so the record of what was wrong is kept
        die(
            "the picture is not the one the edit asks for at "
            + ", ".join(hms(x["t"], frac=False) for x in qc["picture"]["wrong"][:8])
            + (" and more" if len(qc["picture"]["wrong"]) > 8 else "")
            + ": the video is out of step with the sound; out/qc.json has every moment"
        )
    for k in ("dialogue", "episode_wav", "episode_mp3", "episode_mp4"):
        if qc.get(k):
            flag = "" if abs(qc[k]["lufs"] - a.target) <= 1.0 and qc[k]["tp"] <= a.tp + 0.3 else "  OFF TARGET"
            print(f"  {k:<12} {qc[k]['lufs']:6.1f} LUFS  {qc[k]['tp']:5.1f} dBTP{flag}")
    for s in qc.get("seams") or []:
        if s.get("lufs") is not None and s["level"] == "speech":
            flag = "" if abs(s["off"]) <= SEAM_LU else "  OFF THE DIALOGUE'S LEVEL"
            print(f"  {'seam, ' + s['at']:<12} {s['lufs']:6.1f} LUFS  {s['tp']:5.1f} dBTP{flag}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
