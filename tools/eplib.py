"""
Shared pieces of the episode pipeline. Not a tool; the tools import it.

Paths, JSON, ffprobe, loudness measurement, and the edit-list arithmetic that
three different stages need to agree on. If two tools ever disagreed about
where a source second lands in the output, captions would drift from speech,
so the mapping lives here and nowhere else.
"""

import json
import pathlib
import re
import shutil
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
EPISODES = ROOT / "build" / "episodes"
CUES = ROOT / "build" / "audio" / "delivery"
RATE = 48000


def die(msg):
    sys.exit(f"error: {msg}")


def need(*tools):
    for t in tools:
        if not shutil.which(t):
            die(f"{t} not found on PATH")


def ep_dir(slug):
    d = EPISODES / slug
    if not d.exists():
        die(f"no episode at {d.relative_to(ROOT)} — run ingest first")
    return d


def load_json(path):
    return json.loads(pathlib.Path(path).read_text())


def part_of(d):
    """The "split" block of the episode at `d` when it is one part of a split recording (split.py), else
    None: {"of": the parent's slug, "part": k, "parts": N, ...}."""
    p = pathlib.Path(d) / "episode.json"
    return (load_json(p).get("split") or None) if p.exists() else None


def part_mark(split):
    """How one part of a split recording is marked, wherever it is named: "Part 2 of 3" from an
    episode.json "split" block, None for an episode that is not a part. These are the only words for it:
    the cards, the art and the thumbnail draw them, and marked() puts them on the title."""
    if not split:
        return None
    return f"Part {int(split['part'])} of {int(split['parts'])}"


def marked(title, split):
    """An episode's title as it goes out. A part's is its own title with the mark after it, in brackets:
    "Passkeys and the layer below (Part 1 of 2)". episode.json holds the title without the mark, typed
    once; everything that names the episode in words (the mp3's tag, release.json and so the feed, the
    site, YouTube and the posts) takes it from here, so the mark reads the same everywhere and cannot be
    left off one of them. At the end, because an app that cuts a long title keeps its first words, which
    are what tell two parts apart, and because the cards split a title at ": " into a title and a
    subtitle. A title that already ends with the mark is left alone."""
    mark = part_mark(split)
    if not mark or (title or "").rstrip().lower().endswith(f"({mark.lower()})"):
        return title
    return f"{title} ({mark})"


def own_recording(d, stage):
    """Refuse `stage` for a part. A part has no recording or transcript of its own: its source/, transcript/
    and erm/ are links into its parent's folder, so ingest, transcribe, fillers and align would write there,
    and the filler stage does not give the same words twice, which would leave the parts and the round the
    guest approved on different transcripts."""
    part = part_of(d)
    if part:
        die(
            f"{pathlib.Path(d).name} is part {part.get('part')} of {part.get('of')} and shares its recording and "
            f"transcript: {stage} never runs for a part. Run it on {part.get('of')}, which means cutting and "
            "splitting it again"
        )


def save_json(path, data):
    path = pathlib.Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n")


# The rows of out/qc.json that are measurements of one written file, by the file. A render that writes only
# some of the files (assemble.py --audio-only, --video-only, --text-only) keeps the rows of the others, and
# only while the file is still the one that was measured (qc_kept).
QC_ROWS = {
    "episode.wav": ("dialogue", "dialogue_bus", "episode_wav"),  # and each speaker_<name>
    "episode.mp3": ("episode_mp3", "mp3_chapters"),
    "episode.mp4": ("episode_mp4", "episode_mp4_duration", "episode_mp4_dips", "picture", "framing", "travel"),
}


def qc_rows(qc, name):
    """The keys of a qc.json that describe the file of this name."""
    return [k for k in qc if k in QC_ROWS[name] or (name == "episode.wav" and k.startswith("speaker_"))]


def qc_stamp(path, measured):
    """What tells a written file from another of the same name: its size and the moment it was written,
    beside the time of the render that measured it. Not a hash: the video runs to gigabytes, and a file
    written again over itself gets a new moment whatever it holds."""
    st = pathlib.Path(path).stat()
    return {"bytes": st.st_size, "mtime_ns": st.st_mtime_ns, "measured": measured}


def qc_kept(was, out, names):
    """The rows of the last render's qc.json to carry into this one, for the files this render does not
    write: (rows, their stamps, [(file, why its rows were left behind)]).

    A file's rows are kept while the file in out/ is the one they were measured on, by the stamp the
    render that measured it left under `files`. A qc.json from before there were stamps has none, and
    there a file no newer than the qc.json itself is taken as the one it describes: every render that
    writes a file writes qc.json after it. Rows with no file, or with another file than the one measured,
    are left behind and said so: a measurement of a file that is gone must not read as one of what is there.
    """
    out = pathlib.Path(out)
    rows, stamps, left = {}, {}, []
    for name in names:
        keys = qc_rows(was, name)
        if not keys:
            continue
        path = out / name
        if not path.exists():
            left.append((name, "the file is not there"))
            continue
        st = path.stat()
        stamp = (was.get("files") or {}).get(name)
        if stamp:
            same = (stamp.get("bytes"), stamp.get("mtime_ns")) == (st.st_size, st.st_mtime_ns)
        else:
            qc = out / "qc.json"
            same = qc.exists() and st.st_mtime_ns <= qc.stat().st_mtime_ns
            stamp = {"bytes": st.st_size, "mtime_ns": st.st_mtime_ns, "measured": was.get("rendered")}
        if not same:
            left.append((name, "the file has been written again since it was measured"))
            continue
        rows.update({k: was[k] for k in keys})
        stamps[name] = stamp
    return rows, stamps, left


def show_name():
    """The show's name from tools/show.json, where it is typed once."""
    p = ROOT / "tools" / "show.json"
    try:
        return load_json(p).get("name") or "AgentSee"
    except OSError, ValueError:
        return "AgentSee"


def run(cmd, **kw):
    """ffmpeg and friends. Fails loudly with the tail of stderr, which is the
    part that says why."""
    r = subprocess.run([str(c) for c in cmd], capture_output=True, text=True, **kw)
    if r.returncode != 0:
        die(f"{cmd[0]} failed:\n" + r.stderr[-1500:])
    return r


def ffprobe(path):
    r = run(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "format=duration:stream=index,codec_type,codec_name,sample_rate,"
            "channels,width,height,r_frame_rate,avg_frame_rate,nb_frames",
            "-of",
            "json",
            path,
        ]
    )
    d = json.loads(r.stdout)
    out = {"duration": float(d["format"]["duration"]), "audio": None, "video": None}
    for s in d.get("streams", []):
        if s["codec_type"] == "audio" and out["audio"] is None:
            out["audio"] = {"codec": s["codec_name"], "rate": int(s["sample_rate"]), "channels": int(s["channels"])}
        if s["codec_type"] == "video" and out["video"] is None:
            num, den = s["r_frame_rate"].split("/")
            anum, aden = s["avg_frame_rate"].split("/")
            fps = int(num) / int(den)
            afps = int(anum) / int(aden) if int(aden) else fps
            out["video"] = {
                "codec": s["codec_name"],
                "width": s["width"],
                "height": s["height"],
                "fps": fps,
                "cfr": abs(fps - afps) < 1e-3,
                "frames": int(s.get("nb_frames") or 0),
            }
    return out


def measure(path, target=-16.0, tp=-1.0, span=None):
    """Integrated loudness, true peak and range of a file, by actually
    scanning it. loudnorm's first pass is the scanner; its forecast of the
    output is not used for anything, because it is pessimistic — see
    cues.py — and this pipeline only reports what it measured. `span` is
    (from, to) in seconds, for one stretch of the file: a seam inside a
    finished mix (seam.py)."""
    r = subprocess.run(
        [
            "ffmpeg",
            "-nostdin",
            *(["-ss", f"{span[0]:.3f}", "-t", f"{span[1] - span[0]:.3f}"] if span else []),
            "-i",
            str(path),
            "-af",
            f"loudnorm=I={target}:TP={tp}:LRA=11:print_format=json",
            "-f",
            "null",
            "-",
        ],
        capture_output=True,
        text=True,
    )
    blocks = re.findall(r"\{[^{}]*\"input_i\"[^{}]*\}", r.stderr, re.S)
    if not blocks:
        return None
    m = json.loads(blocks[-1])
    try:
        return {
            "lufs": float(m["input_i"]),
            "tp": float(m["input_tp"]),
            "lra": float(m["input_lra"]),
            "thresh": float(m["input_thresh"]),
            "offset": float(m["target_offset"]),
        }
    except ValueError, KeyError:
        return None


def loudnorm_filter(m, target=-16.0, tp=-1.0):
    """Second-pass, linear loudnorm from a first-pass measurement."""
    return (
        f"loudnorm=I={target}:TP={tp}:LRA=11:linear=true:"
        f"measured_I={m['lufs']}:measured_TP={m['tp']}:"
        f"measured_LRA={m['lra']}:measured_thresh={m['thresh']}:"
        f"offset={m['offset']}"
    )


# Gentle levelling for cut dialogue, applied once before the limiter. A
# brickwall limiter alone, with raw speech peaking fifteen to twenty dB over
# its loudness, worked five or six dB on every loud syllable with a 60 ms
# release — heard as the level ducking and recovering at every onset, and
# most of all at a cut, where a quiet tail meets a loud onset. Two to one
# from -14 dBFS (RMS), 20 ms in and 400 ms out, moved the gain least from
# one 50 ms window to the next of the four chains measured on episode 0,
# and leaves the limiter the odd plosive. It runs on the dialogue *after*
# the cut, so its gain state flows across every join instead of being
# frozen at whatever it was on either side of the material removed.
COMPRESSOR = "acompressor=threshold=0.2:ratio=2:attack=20:release=400:knee=6:makeup=1:detection=rms"


def level_to(src, dst, target=-16.0):
    """A plain gain to the target loudness, into a float file. Nothing is
    limited or levelled here: peaks over full scale are kept as they are
    for the stage that cuts the dialogue and then controls them."""
    m = measure(src, target, -1.0)
    if m is None:
        die(f"could not measure {src}")
    run(
        [
            "ffmpeg",
            "-nostdin",
            "-y",
            "-i",
            src,
            "-af",
            f"volume={target - m['lufs']:.2f}dB",
            "-ar",
            RATE,
            "-c:a",
            "pcm_f32le",
            dst,
        ]
    )
    return measure(dst, target, -1.0)


def normalise(src, dst, target=-16.0, tp=-1.0, limiter=False, compress=False, in_time=False):
    """Loudness-normalise a file to a file, then measure the file.

    loudnorm's linear mode is the one that leaves dynamics alone, and it
    gives up — switching to its dynamic mode, which lands a dB or two short
    — whenever the gain it needs would push the true peak past the ceiling.
    Raw dialogue needs ten or twenty dB and its peaks would. So with
    `limiter`, the gain is applied first and the peaks caught at a dB below
    the ceiling in a pass of their own, and only the small residual is left
    for the linear pass, which then has the headroom to stay linear.

    Each pass of the limiter hands the sound back 5 ms late (its attack is
    its look-ahead) in a file of the same length, so the last 5 or 10 ms
    fall off the end. An episode ends in quiet and loses nothing by it; a
    part of a split recording ends against speech and loses the end of its
    fade. `in_time` has the limiter make up its own delay."""
    m = measure(src, target, tp)
    if m is None:
        die(f"could not measure {src}")
    work = src
    tmps = [pathlib.Path(dst).with_suffix(f".limited{i}.wav") for i in range(3)]
    if limiter:
        # alimiter's limit is linear and sample-peak: a "dB" suffix is not an
        # error, it is a limit of 1.0, and intersample peaks overshoot a
        # sample limit by up to a dB. So: linear, well under the true-peak
        # ceiling, no auto-levelling, and repeated until the residual gain
        # the linear pass needs will keep the true peak under the ceiling.
        lin = 10 ** ((tp - 2.5) / 20)
        for i in range(3):
            gain = target - m["lufs"]
            if work is not src and m["tp"] + gain <= tp - 0.05:
                break
            chain = f"volume={gain:.2f}dB"
            if compress and i == 0:
                chain += "," + COMPRESSOR
            chain += f",alimiter=limit={lin:.4f}:level=false:attack=5:release=150" + (
                ":latency=true" if in_time else ""
            )
            run(["ffmpeg", "-nostdin", "-y", "-i", work, "-af", chain, "-ar", RATE, "-c:a", "pcm_s24le", tmps[i]])
            m = measure(tmps[i], target, tp)
            work = tmps[i]
    run(
        [
            "ffmpeg",
            "-nostdin",
            "-y",
            "-i",
            work,
            "-af",
            loudnorm_filter(m, target, tp),
            "-ar",
            RATE,
            "-c:a",
            "pcm_s24le",
            dst,
        ]
    )
    for t_ in tmps:
        t_.unlink(missing_ok=True)
    return measure(dst, target, tp)


def peaks_over(path, level):
    """The moments at which a file's true peak is over `level` dBFS: [(seconds, dBFS)]. A peak between two
    samples is higher than either, so the samples within 3 dB of the level are found first and the sound around
    each is read at four times the rate, the way a true-peak meter reads it. (Having ffmpeg read a whole episode
    at 192 kHz took a minute and a half; this takes a few seconds.)"""
    import numpy as np

    info = ffprobe(path)["audio"]
    r = subprocess.run(
        ["ffmpeg", "-nostdin", "-v", "error", "-i", str(path), "-vn", "-f", "f32le", "-"], capture_output=True
    )
    if r.returncode != 0:
        die("ffmpeg failed:\n" + r.stderr.decode("utf-8", "replace")[-1500:])
    x = np.frombuffer(r.stdout, dtype=np.float32).reshape(-1, info["channels"])
    near, step = 10 ** ((level - 3) / 20), 10 * info["rate"]
    loud = [k + np.flatnonzero(np.abs(x[k : k + step]).max(axis=1) > near) for k in range(0, len(x), step)]
    out, done = [], -1
    for i in map(int, np.concatenate(loud or [[]])):
        if i < done:
            continue
        a = max(0, i - 128)
        seg = x[a : a + 512].astype(np.float64)
        up = np.abs(np.fft.irfft(np.fft.rfft(seg, axis=0), 4 * len(seg), axis=0) * 4).max(axis=1)
        mid = up[4 * 64 : 4 * (len(seg) - 64)]  # the ends of a stretch read this way ring
        if len(mid) and 20 * np.log10(mid.max()) > level:
            out.append(((a + 64 + int(mid.argmax()) / 4) / info["rate"], float(20 * np.log10(mid.max()))))
        done = a + len(seg) - 64
    return out


def dipped(src, dst, dips, flat=0.02, ramp=0.02):
    """A copy of a wav, lowered around each moment in `dips` ({seconds: dB}): the whole dip for `flat` either
    side of it, then a raised cosine back to nothing over `ramp`, so the dip has no edge to hear."""
    import numpy as np
    import soundfile as sf

    with sf.SoundFile(str(src)) as f, sf.SoundFile(str(dst), "w", f.samplerate, f.channels, f.subtype) as g:
        pos = 0
        for block in f.blocks(blocksize=f.samplerate, dtype="float64", always_2d=True):
            t = (pos + np.arange(len(block))) / f.samplerate
            down = np.zeros(len(block))
            for at, db in dips.items():
                if t[0] - 1 < at < t[-1] + 1:
                    w = np.clip((flat + ramp - np.abs(t - at)) / ramp, 0.0, 1.0)
                    down = np.maximum(down, db * (0.5 - 0.5 * np.cos(np.pi * w)))
            g.write(block * (10 ** (-down / 20))[:, None])
            pos += len(block)


def aac_under(wav, out, ceiling=-1.0, bitrate="192k", stereo=False, tries=5):
    """The audio for an mp4: the wav as AAC, its true peak held under the ceiling as read after the encode.
    Returns the dips it took to get there ({seconds: dB}), which is nearly always none.

    The mix is limited 2.5 dB under the ceiling because an encoder overshoots (normalise), and for speech that
    is room enough: the videos of episodes 2 and 3 measured -3.4 and -3.1 dBTP. A click is another matter. On
    episode 4 one sharp sound on a microphone left the encoder 4.4 dB above where it went in, at +1.0 dBTP, in a
    mix that measured -3.5. So the encode is read back, and where it is over, the wav is dipped by the excess and
    a little more, for a few hundredths of a second at that moment only, and encoded again. It aims a fifth of a
    dB under, since two true-peak meters differ by about that."""
    out = pathlib.Path(out)

    def encode(src):
        run(
            [
                "ffmpeg",
                "-nostdin",
                "-y",
                "-i",
                src,
                *(["-ac", "2"] if stereo else []),
                "-c:a",
                "aac",
                "-b:a",
                bitrate,
                out,
            ]
        )

    encode(wav)
    dips, tmp = {}, out.with_suffix(".dipped.wav")
    for _ in range(tries):
        over = peaks_over(out, ceiling - 0.2)
        if not over:
            break
        for t, db in over:
            near = next((k for k in dips if abs(k - t) < 0.03), round(t, 3))
            dips[near] = dips.get(near, 0.0) + db - ceiling + 0.7
        dipped(wav, tmp, dips)
        encode(tmp)
    tmp.unlink(missing_ok=True)
    return dips


_GPU_ENCODER = None


def gpu_encoder():
    """NVENC, if ffmpeg has it and a card answers. Checked once per process
    with a one-frame encode, because the encoder can be listed on a machine
    with no usable GPU."""
    global _GPU_ENCODER
    if _GPU_ENCODER is None:
        r = subprocess.run(
            [
                "ffmpeg",
                "-nostdin",
                "-v",
                "error",
                "-f",
                "lavfi",
                "-i",
                "color=size=256x256:rate=1",
                "-frames:v",
                "1",
                "-c:v",
                "h264_nvenc",
                "-f",
                "null",
                "-",
            ],
            capture_output=True,
            text=True,
        )
        _GPU_ENCODER = "h264_nvenc" if r.returncode == 0 else ""
    return _GPU_ENCODER


def video_codec(fast=False, cpu=False, final=True):
    """The encoder arguments for a picture. On the workstation the 2080 Ti's
    NVENC does 1080p at eight times real time where x264's slow preset on
    32 threads does two and a half; episode 1's 83 minutes of encoding took
    35 minutes on the CPU. NVENC's quantiser is not x264's: measured on
    thirty seconds of episode 1 against a lossless reference, x264 crf 18
    gave 46.6 dB at 50 MB and NVENC cq 22/25/28 gave 44.0/41.8/39.9 dB at
    42/29/20 MB, so the deliverable takes cq 24 and an intermediate (not
    `final`) cq 20, where the generation costs nothing. `cpu` forces x264;
    `fast` is the preview setting."""
    if fast:
        return ["-c:v", "libx264", "-preset", "ultrafast", "-crf", "23"]
    if not cpu and gpu_encoder():
        return [
            "-c:v",
            "h264_nvenc",
            "-preset",
            "p5",
            "-rc",
            "vbr",
            "-cq",
            "24" if final else "20",
            "-b:v",
            "0",
            "-spatial-aq",
            "1",
            "-temporal-aq",
            "1",
            "-rc-lookahead",
            "20",
        ]
    return ["-c:v", "libx264", "-preset", "slow" if final else "fast", "-crf", "18" if final else "14"]


def video_offset(p):
    """Where a participant's video file starts on the episode's timeline. A track from a timeline shares
    one offset between its WAV and its video. An aligned video from a folder of tracks carries its own wait
    as black, so it starts at zero while the WAV starts where it was found in it (ingest.py)."""
    return p["video"].get("offset", p["offset"])


def hms(t, frac=True):
    t = max(0.0, float(t))
    h, rem = divmod(t, 3600)
    m, s = divmod(rem, 60)
    if frac:
        return f"{int(h):02d}:{int(m):02d}:{s:06.3f}"
    return f"{int(h):02d}:{int(m):02d}:{int(s):02d}"


def srt_time(t):
    return hms(t).replace(".", ",")


# ── speech ────────────────────────────────────────────────────────────────────


def speech_intervals(words, merge_gap=0.3, pad=0.0, limit=None):
    """Merge word intervals into stretches of speech. `pad` widens each
    stretch so a cut never lands on the edge of a word."""
    ivs = sorted((w["t0"], w["t1"]) for w in words)
    out = []
    for a, b in ivs:
        if out and a - out[-1][1] <= merge_gap:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    res = []
    for a, b in out:
        a, b = a - pad, b + pad
        if limit:
            a, b = max(limit[0], a), min(limit[1], b)
        if res and a <= res[-1][1]:
            res[-1][1] = max(res[-1][1], b)
        else:
            res.append([a, b])
    return res


# ── quoted words ──────────────────────────────────────────────────────────────
#
# An editor points at a place in the recording by quoting what was said there: a chapter's first words
# (chapters.json), a passage to move (moves.json), a phrase to remove (removals.json), the first words of a
# part (split.py). One matcher for all of them, so the same quote always finds the same word.


def tok(w):
    return re.sub(r"[^a-z0-9']", "", w.lower())


def find_phrase(words, phrase, from_end=False):
    target = [tok(t) for t in phrase.split()]
    toks = [tok(w["w"]) for w in words]
    n = len(target)
    rng = range(len(toks) - n, -1, -1) if from_end else range(0, len(toks) - n + 1)
    for i in rng:
        if toks[i : i + n] == target:
            return i, i + n - 1
    return None


def find_quote(words, speakers, phrase, near, what, more="quote more of it, or add t0"):
    """The word indexes (first, last) of a quoted phrase, matched on
    one speaker's own run of words so a backchannel from the other
    person in the middle of it does not break the match. `speakers` are the short names on the tracks; said
    more than once, the quote is the one nearest source second `near`, and without `near` it is refused."""
    want = [tok(x) for x in phrase.split() if tok(x)]
    hits = []
    for spk in speakers:
        idx = [k for k, w in enumerate(words) if w["spk"] == spk]
        toks_ = [tok(words[k]["w"]) for k in idx]
        for k in range(len(toks_) - len(want) + 1):
            if toks_[k : k + len(want)] == want:
                hits.append((idx[k], idx[k + len(want) - 1]))
    if not hits:
        die(f"{what}: {phrase!r} is not in the transcript (check transcript/transcript.txt)")
    if len(hits) > 1:
        if near is None:
            die(
                f"{what}: {phrase!r} is said {len(hits)} times, at "
                + ", ".join(hms(words[h[0]]["t0"]) for h in hits)
                + f"; {more}"
            )
        hits.sort(key=lambda h: abs(words[h[0]]["t0"] - near))
    return hits[0]


# ── edit list ─────────────────────────────────────────────────────────────────
#
# An EDL is a list of items in output order, which is the recording's order
# unless cut.py moved a passage (the EDL then lists its `moves`, and nothing
# may assume source times rise along the list). A `src` item keeps source
# seconds t0..t1; a `card` item inserts `dur` seconds of something that is not
# the recording (a chapter card, with silence under it); a `seam` item, first
# or last in a part of a split recording, is `dur` seconds made elsewhere
# (seam.py), its sound and its picture laid in by assemble.py. Each item records
# `out`, the output second it starts at, which is derived — so it is written
# by cut.py once and read everywhere else rather than recomputed differently.


def edl_finalise(items):
    t = 0.0
    for it in items:
        it["out"] = round(t, 4)
        t += (it["t1"] - it["t0"]) if it["type"] == "src" else it["dur"]
    return round(t, 4)


def src_to_out(edl, t):
    """Where a source second lands in the output, or None if it was cut."""
    for it in edl["items"]:
        if it["type"] == "src" and it["t0"] <= t < it["t1"]:
            return it["out"] + (t - it["t0"])
    return None


def out_to_src(edl, t):
    """The source second that is heard at an output second: the inverse of src_to_out. A moment
    inside a card is the first word after it; past the end, the end."""
    last = None
    for it in sorted(edl["items"], key=lambda it: it["out"]):
        if it["type"] != "src":
            continue
        if t < it["out"]:
            return it["t0"]
        if t < it["out"] + (it["t1"] - it["t0"]):
            return it["t0"] + (t - it["out"])
        last = it
    return last["t1"] if last else None


MOMENT = re.compile(r"(?<![\d:.])(?:(\d{1,2}):)?(\d{1,2}):([0-5]\d)(?![\d:])")


def moments_in(text):
    """The moments a note names in its own words ("At 0:48 I said", "02:32 maybe remove"), in
    seconds, in the order written, each once."""
    out = []
    for h, m, s in MOMENT.findall(text or ""):
        t = int(h or 0) * 3600 + int(m) * 60 + int(s)
        if t not in out:
            out.append(t)
    return out


def said_around(words, t, before=8.0, after=8.0):
    """What was said in the source around second `t`, a line per turn: (start, speaker, words)."""
    turns = []
    for w in words:
        if w["t1"] < t - before or w["t0"] > t + after:
            continue
        if turns and turns[-1][1] == w.get("spk"):
            turns[-1][2].append(w["w"])
        else:
            turns.append((w["t0"], w.get("spk"), [w["w"]]))
    return [(t0, spk, " ".join(ws)) for t0, spk, ws in turns]


def heard_at(must, kept, cut, heard):
    """A fresh transcription of the render at an editorial join, against the edit: (missing, still).
    `must` are the words that have to be audible (the few either side of a cut, or the words an
    editor asked to keep), `kept` everything the edit leaves in the stretch listened to, `cut` what
    it took out, `heard` what the transcriber wrote. `missing` are the words of `must` it did not
    write, judged only on words of four letters or more, since a second hearing drops and merges
    the small ones; a near spelling counts ("Thompson" for "Thomson"). `still` is true when four
    words in a row of what was cut are heard and the kept words do not say the same four."""
    import difflib

    def toks(ws):
        return [t for t in (re.sub(r"[^a-z0-9']", "", w.lower()) for w in ws) if t]

    h, k, c = toks(heard), toks(kept), toks(cut)

    def there(t):
        return any(t == x or difflib.SequenceMatcher(None, t, x).ratio() >= 0.8 for x in h)

    missing = [w for w, t in ((w, "".join(toks([w]))) for w in must) if len(t) >= 4 and not there(t)]

    def grams(ts):
        return {tuple(ts[i : i + 4]) for i in range(len(ts) - 3)}

    still = bool((grams(c) & grams(h)) - grams(k))
    return missing, still


def trails_off(words, toks, i, j, fillers):
    """Is the repeat at `j` the stray one, and the first try at `i` the word? A stammer is a short
    first try and then the word, said on into the sentence. The other way round is a word said
    whole, then half of it again as the speaker runs out and stops: the repeat is half the length
    or less, and nothing of theirs follows it for half a second but a filler. Only the aligner's
    word edges are good enough to tell (Whisper's own stretch across a pause). Episode 8 had "AI
    cloning voices, voices, um" cut to the second, a seventh of a second long."""
    w, r = words[i], words[j]
    first, again = w["t1"] - w["t0"], r["t1"] - r["t0"]
    if toks[i] != toks[j] or first < 0.25 or again > first / 2:
        return False
    for k in range(j + 1, len(words)):
        if words[k]["t0"] - r["t1"] >= 0.5:
            break
        if words[k]["spk"] == r["spk"] and toks[k] and toks[k] not in fillers:
            return False
    return True


def sub_edl(edl, t0, t1):
    """The episode's edit, restricted to a clip's range: the kept stretches
    inside [t0, t1], with output times from 0. Cards are not part of a clip.
    Without an edit list the clip is the raw range."""
    items = []
    if edl:
        for it in edl["items"]:
            if it["type"] != "src" or it["t1"] <= t0 or it["t0"] >= t1:
                continue
            items.append({"type": "src", "t0": round(max(it["t0"], t0), 3), "t1": round(min(it["t1"], t1), 3)})
    if not items:
        items = [{"type": "src", "t0": t0, "t1": t1}]
    # A clip is the passage as it was said. Where the episode moved part of it
    # elsewhere (cut.py's moves), the clip keeps the order of the recording.
    items.sort(key=lambda it: it["t0"])
    dur = edl_finalise(items)
    return {"items": items, "duration": dur}


def map_words(edl, words, shift=0.0):
    """Words that survive the edit, with output times. A word is judged by
    its middle: a removed filler whose span starts a few ms before the cut
    is still removed, and must not reach the captions. Edges that fell in
    a cut are pulled to the middle."""
    out = []
    for w in words:
        mid = (w["t0"] + w["t1"]) / 2
        om = src_to_out(edl, mid)
        if om is None:
            continue
        o0 = src_to_out(edl, w["t0"])
        o1 = src_to_out(edl, max(w["t0"], w["t1"] - 1e-3))
        if o0 is None or o0 > om:
            o0 = om - min(mid - w["t0"], 0.15)
        if o1 is None or o1 < om:
            o1 = om + min(w["t1"] - mid, 0.15)
        out.append({**w, "t0": round(o0 + shift, 3), "t1": round(o1 + shift, 3)})
    if edl.get("moves"):
        # a passage was set down elsewhere: the words come back as they are heard
        out.sort(key=lambda w: w["t0"])
    return out


# ── captions ──────────────────────────────────────────────────────────────────

CAPTION_FILLERS = {"um", "uh", "er", "erm", "ah", "hmm", "mm", "mhm", "huh"}
# Whisper capitalises a word where it heard a sentence start and printed no
# stop. A closed class only: never a word that could be a name or a product.
# Lower-casing whatever also occurs in lower case elsewhere in the episode
# would take the capital off Claude, Chrome and James, which the transcripts
# also spell in lower case.
NEVER_NAMES = {
    "and",
    "but",
    "or",
    "so",
    "because",
    "if",
    "then",
    "that",
    "that's",
    "it",
    "it's",
    "you",
    "you're",
    "we",
    "we're",
    "they",
    "they're",
    "someone",
    "like",
    "yeah",
    "okay",
}


def cap_first(text):
    """The first letter capitalised, if it is a letter and lower-case."""
    m = re.search(r"[A-Za-z]", text)
    if m and text[m.start()].islower():
        return text[: m.start()] + text[m.start()].upper() + text[m.start() + 1 :]
    return text


def tidy_words(words):
    """Words as a reader expects them, for a transcript rather than a cut:
    fillers out, "i" capitalised, a capital at the start and after a stop, and
    none on one of NEVER_NAMES in the middle of a speaker's sentence. A dropped
    "um." hands its stop to the word before only if the same person said both:
    a stop on the other track's "mm-hmm." does not end this speaker's sentence.
    Times are untouched; the audio is what it is."""
    out = []
    for w in words:
        bare = re.sub(r"^[^\w]+|[^\w']+$", "", w["w"]).lower()
        if not bare or bare in CAPTION_FILLERS:
            if (
                out
                and w.get("spk") == out[-1].get("spk")
                and re.search(r"[.?!]$", w["w"])
                and not re.search(r"[.?!]$", out[-1]["w"])
            ):
                out[-1] = {**out[-1], "w": out[-1]["w"].rstrip(",;:") + w["w"][-1]}
            continue
        out.append(dict(w))
    for i, w in enumerate(out):
        t = re.sub(r"\bi\b", "I", w["w"])
        if i == 0 or re.search(r"[.?!]$", out[i - 1]["w"]):
            t = cap_first(t)
        elif w.get("spk") == out[i - 1].get("spk"):
            bare = re.sub(r"^[^\w]+|[^\w']+$", "", t)
            if bare.lower() in NEVER_NAMES and bare[1:] == bare[1:].lower():
                t = t.replace(bare[0], bare[0].lower(), 1)
        w["w"] = t
    return out


def capitalised_inside(words):
    """The words, in lower case, that tidied words spell with a capital in the
    middle of a speaker's sentence: as near as the transcript comes to knowing its names."""
    found = set()
    for before, w in zip(words, words[1:]):
        bare = re.sub(r"^[^\w]+|[^\w']+$", "", w["w"])
        if bare[:1].isupper() and before.get("spk") == w.get("spk") and not re.search(r"[.?!]$", before["w"]):
            found.add(bare.lower())
    return found


def caption_words(words):
    """The words worth captioning. Fillers are not. Nor is a brief
    interjection — three words at most, under 1.2 s — from the other person
    while a speaker holds the floor: captioned, it broke the speaker's
    sentence into one-word cues on either side of a one-word cue. The
    speaker's own few words between two such interjections are theirs and
    stay: "rather than [yeah] equals or [yeah] something like that" lost its
    "equals or" on episode 11, because by length alone they were the brief
    run between two runs of the other person. So a brief run goes only when
    one of the runs either side of it is more than an interjection itself."""
    import re as _re

    ws = [w for w in words if _re.sub(r"[^a-z]", "", w["w"].lower()) not in CAPTION_FILLERS]
    runs = []
    for w in ws:
        if runs and runs[-1][0] == w.get("spk"):
            runs[-1][1].append(w)
        else:
            runs.append([w.get("spk"), [w]])
    briefs = [len(run) <= 3 and run[-1]["t1"] - run[0]["t0"] < 1.2 for _, run in runs]
    out = []
    for k, (spk, run) in enumerate(runs):
        brief = briefs[k] and not (0 < k < len(runs) - 1 and briefs[k - 1] and briefs[k + 1])
        if brief and 0 < k < len(runs) - 1 and runs[k - 1][0] == runs[k + 1][0]:
            before, after = runs[k - 1][1][-1], runs[k + 1][1][0]
            if run[0]["t0"] - before["t1"] < 1.0 and after["t0"] - run[-1]["t1"] < 1.0:
                continue
        out.extend(run)
    return out


def caption_cues(words, max_chars=42, max_lines=2, max_dur=5.0, gap=0.7, fill=0.0):
    """Group words into caption cues. A cue never spans a speaker change, a
    long silence, or more than `max_lines` of `max_chars`. With `fill`, a
    sentence end only closes a cue that already holds that fraction of the
    room, so the cues come out two lines tall rather than one and a bit."""
    cues, cur = [], []

    def flush():
        if cur:
            cues.append(list(cur))
            cur.clear()

    for w in words:
        if cur:
            last = cur[-1]
            text = " ".join(x["w"] for x in cur) + " " + w["w"]
            # with `fill` the cue is meant for a balanced two-line wrap,
            # so it is full when that wrap would spill a line, not at a
            # character count the greedy wrap would then break into three
            full = len(wrap_two(text, max_chars)) > 2 if fill and max_lines == 2 else len(text) > max_chars * max_lines
            if (
                w.get("spk") != last.get("spk")
                or w["t0"] - last["t1"] > gap
                or w["t1"] - cur[0]["t0"] > max_dur
                or full
                or re.search(r"[.?!]$", last["w"])
                and len(text) > max(max_chars, fill * max_chars * max_lines)
            ):
                flush()
        cur.append(w)
    flush()
    return cues


def one_at_a_time(words, pause=0.5, most=0.6, around=5.0):
    """The words with each stretch of a person's speech kept whole, for captions that show one person at
    a time. The transcript is in the order the words began, so where two people talk at once their words
    alternate: "using [We] [need] MVC [to] [put] [it]". Read as it stands, that is a run of one-word
    turns, and episode 11's clips showed it so: a cue for each fragment, drawn on top of the one before
    while both were still up, and the fragments that looked like interjections ("We need", "MVC") dropped
    from sentences that needed them.

    A stretch is one person's words with no pause of `pause` seconds between them, whoever else is
    talking. The stretches come back whole, in the order they began. A caption can show only one of
    two people at a time, so of two stretches said over each other one is left out. The most
    talked-over stretch is taken first, if `most` of its length or more lies under other people's. It
    goes, unless one of those over it is well under it in turn (half of `most`) and is from somebody
    who says less in the `around` seconds either side: then that one goes, as the interjection it is
    ("Yeah, precisely. Precisely." over the start of the speaker's next sentence). The rest are judged
    again without it. A stretch talked over for less than `most` stays, and unlapped() settles who is
    on screen when. Words nobody talks over come back exactly as they were given."""
    open_, stretches = {}, []
    for w in words:
        cur = open_.get(w.get("spk"))
        if cur is not None and w["t0"] - cur[-1]["t1"] < pause:
            cur.append(w)
        else:
            open_[w.get("spk")] = cur = [w]
            stretches.append(cur)
    spans = [(s[0].get("spk"), min(w["t0"] for w in s), max(w["t1"] for w in s)) for s in stretches]
    kept = set(range(len(stretches)))

    def under(i):
        """How much of a stretch lies under the stretches of other people that are still kept."""
        spk, t0, t1 = spans[i]
        over = sorted((max(t0, spans[j][1]), min(t1, spans[j][2])) for j in kept if spans[j][0] != spk)
        covered, at = 0.0, t0
        for a, b in over:
            if b > max(a, at):
                covered += b - max(a, at)
                at = b
        if t1 <= t0:  # a word of no length: under, if it falls inside anyone's stretch
            return 1.0 if any(a <= t0 <= b for a, b in over) else 0.0
        return covered / (t1 - t0)

    def floor(i, t0, t1):
        """The seconds the person of a stretch is speaking for, around a moment."""
        mine = (w for w in words if w.get("spk") == spans[i][0])
        return sum(max(0.0, min(w["t1"], t1 + around) - max(w["t0"], t0 - around)) for w in mine)

    while kept:
        i = max(kept, key=lambda i: (under(i), -len(stretches[i]), i))
        if under(i) < most:
            break
        _, t0, t1 = spans[i]
        over = [j for j in kept if spans[j][0] != spans[i][0] and spans[j][1] < t1 and spans[j][2] > t0]
        rivals = [j for j in over if under(j) >= most / 2 and floor(j, t0, t1) < floor(i, t0, t1)]
        kept.discard(min(rivals, key=lambda j: floor(j, t0, t1)) if rivals else i)
    return [w for i, s in enumerate(stretches) if i in kept for w in s]


def unlapped(cues, hold=0.25):
    """The cues with no two on screen at once. Where one person starts before another has finished,
    the second cue begins while the first is still up; a clip draws both in the same place. The first
    cue gives way when the second begins, though not before its own last word has been lit for `hold`
    seconds, and the second comes in at that moment with the word then being said. Every word's times
    are brought inside its cue's time on screen, and a word whose moment passed while its cue was not
    up is marked `"lit": False`: it is read in the cue, and never the lit one. A cue with no time left
    on screen at all is left out. Cues that do not overlap come back as they were."""
    out, k, start = [], 0, None
    while k < len(cues):
        cue = cues[k]
        start = cue[0]["t0"] if start is None else max(cue[0]["t0"], start)
        end, nxt = cue[-1]["t1"], k + 1
        while nxt < len(cues) and cues[nxt][0]["t0"] < end:
            # the cue after this one begins before this one is done: where the one gives way to the other
            floor = cues[nxt][0]["t0"]
            if cues[nxt][0].get("spk") != cue[0].get("spk"):
                floor = max(floor, min(end, max(cue[-1]["t0"], start) + hold))
            floor = max(floor, start)
            if cues[nxt][-1]["t1"] > floor:
                end = floor
                break
            nxt += 1  # all of it was said while this one was up: it is never seen, and takes no time
        if (start, end) == (cue[0]["t0"], cue[-1]["t1"]):
            out.append(cue)
        else:
            shown = []
            for i, w in enumerate(cue):
                until = cue[i + 1]["t0"] if i + 1 < len(cue) else cue[-1]["t1"]
                x = {**w, "t0": min(max(w["t0"], start), end), "t1": min(max(w["t1"], start), end)}
                if until <= start or w["t0"] >= end:
                    x["lit"] = False
                shown.append(x)
            out.append(shown)
        k, start = nxt, end
    return out


def cue_events(cue):
    """When each word of a cue is the lit one: (its place in the cue, from, to), from its start to the
    next word's, in the order they are said. A word that is never lit (unlapped) has no entry."""
    events = []
    for i, w in enumerate(cue):
        if w.get("lit") is False:
            continue
        events.append((i, w["t0"], cue[i + 1]["t0"] if i + 1 < len(cue) else cue[-1]["t1"]))
    return events


def clip_cues(words, tidy=False):
    """A clip's captions from its words, in the clip's time: short two-line cues of one person at a
    time, none on screen with another. clips.py draws them, word by word as they are said, and
    release.py writes them beside the clip, tidied as a transcript is (`tidy`); the tidy comes after
    the stretches are made whole, so a capital follows the speaker's own stop and not the other's."""
    said = one_at_a_time(words)
    said = caption_words(tidy_words(said) if tidy else said)
    return unlapped(caption_cues(said, max_chars=26, max_lines=2, max_dur=5.0, gap=1.0, fill=0.7))


def wrap_two(text, max_chars=26):
    """Two lines as even as the words allow; one line for a single word."""
    words = text.split()
    if len(words) < 2:
        return [text] if text else []
    best = None
    for k in range(1, len(words)):
        a, b = " ".join(words[:k]), " ".join(words[k:])
        if best is None or abs(len(a) - len(b)) < best[0]:
            best = (abs(len(a) - len(b)), [a, b])
    if max(len(ln) for ln in best[1]) > max_chars:
        return wrap_lines(text, max_chars)
    return best[1]


def wrap_lines(text, max_chars=42):
    lines, cur = [], ""
    for word in text.split():
        if cur and len(cur) + 1 + len(word) > max_chars:
            lines.append(cur)
            cur = word
        else:
            cur = (cur + " " + word).strip()
    if cur:
        lines.append(cur)
    return lines


def write_srt(cues, path, max_chars=42):
    lines = []
    for i, cue in enumerate(cues, 1):
        text = " ".join(w["w"] for w in cue)
        lines += [
            str(i),
            f"{srt_time(cue[0]['t0'])} --> {srt_time(cue[-1]['t1'])}",
            "\n".join(wrap_lines(text, max_chars)),
            "",
        ]
    pathlib.Path(path).write_text("\n".join(lines))


# ── audio, for cutting ────────────────────────────────────────────────────────
#
# Word timing from Whisper is good to about 50 ms, which is enough to know
# where a word is and not enough to cut next to one. These measure the audio
# itself: an energy envelope at 2 ms, and a cut that lands on the quietest
# moment near where the words said to cut.

ENV_HOP = 96  # samples at 48 kHz: 2 ms


def dialogue_sum(d, manifest, highpass_hz=80.0):
    """Every participant's track, offset onto the shared timeline and
    summed, mono. What the listener hears before any treatment."""
    import math

    import numpy as np
    import soundfile as sf
    from scipy.signal import butter, sosfiltfilt

    n = int(math.ceil(manifest["duration"] * RATE))
    bus = np.zeros(n)
    for p in manifest["participants"]:
        x, r = sf.read(str(d / p["audio"]["file"]), dtype="float64", always_2d=True)
        if r != RATE:
            die(f"{p['audio']['file']} is {r} Hz")
        x = x.mean(axis=1)
        if highpass_hz:
            x = sosfiltfilt(butter(2, highpass_hz, "hp", fs=RATE, output="sos"), x)
        off = int(round(p["offset"] * RATE))
        seg = x[: max(0, n - off)]
        bus[off : off + len(seg)] += seg
    return bus


def envelope_db(x, hop=ENV_HOP):
    """RMS per hop, in dBFS."""
    import numpy as np

    n = len(x) // hop
    frames = x[: n * hop].reshape(n, hop)
    rms = np.sqrt((frames**2).mean(axis=1)) + 1e-9
    return 20 * np.log10(rms)


def snap_quiet(env, t, before, after, hop=ENV_HOP):
    """The quietest moment in [t+before, t+after], as seconds. `before` is
    negative. Searching asymmetrically lets a cut prefer the inside of a
    filler to the outside of the word next to it."""
    import numpy as np

    i0 = max(0, int((t + before) * RATE / hop))
    i1 = min(len(env) - 1, int((t + after) * RATE / hop))
    if i1 <= i0:
        return t
    return (i0 + int(np.argmin(env[i0 : i1 + 1]))) * hop / RATE


def cut_with_crossfades(x, items, xf=0.02, ends=None):
    """Concatenate kept stretches of a mono track with a short equal-power
    crossfade at every join, so no cut clicks and none is heard as a cut.

    Each kept stretch is taken with half the fade extra on both sides and
    the extras overlap, so the result is exactly as long as the stretches
    add up to — which is what the video, cut hard at the same points,
    expects. A `card` item is silence of its length, with the fades on
    either side of it, and so is a `seam` (its sound is not the recording's:
    assemble.py lays it into the mix). An item may name its own fades, `xf_in` and
    `xf_out`: cut.py gives a join across a pause or a chapter seam, where
    both sides are quiet, a longer one than a join against a word.

    The first stretch has nothing before it to cross with and the last
    nothing after, so half of each of those fades falls outside the result
    and is lost: the sound starts and stops at half its level. An episode
    begins and ends in the quiet cut.py looks for, where that is nothing. A
    part of a split recording begins and ends at a chapter's seam, against
    speech, where it is a tick. `ends` (seconds) is for that: the first
    stretch fades in from nothing and the last out to nothing over this
    long, inside their own length. First and last of the recording, that is:
    a seam laid before or after them is not a stretch, and leaves the
    dialogue either side of it sample for sample what it was without one."""
    import math

    import numpy as np

    def ramp(k):
        return np.sin(np.linspace(0, math.pi / 2, k)) ** 2  # equal-power

    total = sum((it["t1"] - it["t0"]) if it["type"] == "src" else it["dur"] for it in items)
    out = np.zeros(int(round(total * RATE)) + int(0.5 * RATE))
    pos = 0
    kept = [i for i, it in enumerate(items) if it["type"] == "src"]
    for i, it in enumerate(items):
        if it["type"] == "src":
            lead, trail = bool(ends) and i == kept[0], bool(ends) and i == kept[-1]
            n_in = int(float(ends if lead else it.get("xf_in", xf)) * RATE)
            n_out = int(float(ends if trail else it.get("xf_out", xf)) * RATE)
            before, after = (0 if lead else n_in // 2), (0 if trail else n_out // 2)
            a = int(round(it["t0"] * RATE)) - before
            b = int(round(it["t1"] * RATE)) + after
            seg = np.zeros(b - a)
            lo, hi = max(0, a), min(len(x), b)
            seg[lo - a : hi - a] = x[lo:hi]
            # A sliver shorter than its fade (18 ms left after a chapter card, with a 60 ms fade out)
            # takes as much of the fade as it has: the start of the fade in, the end of the fade out.
            if n_in:
                k = min(n_in, len(seg))
                seg[:k] *= ramp(n_in)[:k]
            if n_out:
                k = min(n_out, len(seg))
                seg[-k:] *= ramp(n_out)[::-1][-k:]
            start = pos - before
            if start < 0:
                seg, start = seg[-start:], 0
            out[start : start + len(seg)] += seg
            pos += int(round(it["t1"] * RATE)) - int(round(it["t0"] * RATE))
        else:
            pos += int(round(it["dur"] * RATE))
    return out[: int(round(total * RATE))]
