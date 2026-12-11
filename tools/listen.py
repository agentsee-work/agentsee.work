#!/usr/bin/env python3
"""
Hear the render where an editor asked for something, and say what is heard.

    ./tools/listen.py ep8          # every cut and keep made by request, heard in out/episode.mp3
    ./tools/listen.py ep8 --cpu    # without the GPU

The rules cut.py applies by itself (fillers, stammers, pauses) are measured
on the sound and reported as it makes them. What an editor asks for is
different: "take that sentence out", "keep that word" comes from a guest's
note or a host's, it is written as seconds or a phrase in removals.json,
and whether the render then says what was meant has been a matter of a
person listening. Episode 8's guest asked for a word that a rule had
clipped to be put back, and the only check that it was audible again was to
transcribe that stretch of the render afresh. This does that for every such
place: the twelve seconds around each join are transcribed again, with
nothing of the first transcript to lean on, and compared with the edit.

For a cut, the few words either side of the join have to be heard (all but
one of them: a second hearing drops a "like" or the other speaker's quiet
"right"), and the words taken out must not be. For a keep, every word kept
has to be heard.
Each is printed with what the edit expects and what was heard; a place that
does not agree says CHECK. It is a second pair of ears, not a gate: the
transcriber mishears names and small words, so nothing here stops a run,
and a CHECK is a place to listen to before the episode goes to review.
What it found is kept in mix/listen.json.

Needs build/venv-transcribe (transcribe.py's), and the render.
"""

import argparse
import subprocess
import sys

from eplib import die, ep_dir, heard_at, hms, load_json, save_json, src_to_out

REACH = 6.0  # seconds of the render heard either side of a join
NEAR = 4  # words either side of a cut that have to be heard


def kept_words(edl, words, shift):
    """Every word the edit leaves in, as (output second, source second, word), in the order heard."""
    out = []
    for w in words:
        mid = (w["t0"] + w["t1"]) / 2
        o = src_to_out(edl, mid)
        if o is not None:
            out.append((o + shift, mid, w["w"]))
    return sorted(out)


def places(edl, words, shift):
    """Each thing asked for, as what a listener can check: where in the render, and the words."""
    kept = kept_words(edl, words, shift)
    out = []
    for r in edl.get("by_request") or []:
        t0, t1 = r["t0"], r["t1"]
        before = [k for k in kept if k[1] < t0]
        after = [k for k in kept if k[1] > t1]
        inside = [k for k in kept if t0 <= k[1] <= t1]
        if r.get("keep"):
            if not inside:
                out.append({**r, "at": None, "why": "nothing of it is in the edit: another cut took it"})
                continue
            at, must = inside[0][0], [k[2] for k in inside]
        else:
            if not before and not after:
                continue
            at = before[-1][0] if before else after[0][0]
            must = [k[2] for k in before[-NEAR:]] + [k[2] for k in after[:NEAR]]
        cut = [w["w"] for w in words if t0 <= (w["t0"] + w["t1"]) / 2 <= t1 and not r.get("keep")]
        out.append({**r, "at": round(at, 3), "must": must, "cut": cut})
    for p in out:
        if p.get("at") is not None:
            p["kept"] = [k[2] for k in kept if p["at"] - REACH <= k[0] <= p["at"] + REACH]
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("slug")
    ap.add_argument("--model", default="large-v3")
    ap.add_argument("--cpu", action="store_true")
    ap.add_argument("--edl", help="the edit the render was made from (default edl.json)")
    a = ap.parse_args()
    import transcribe

    transcribe.ensure_engine()
    if not a.cpu:
        transcribe.cuda_libs()
    d = ep_dir(a.slug)
    edl = load_json(a.edl or d / "edl.json")
    if not edl.get("by_request"):
        print("  nothing was cut or kept by request: nothing to hear")
        return 0
    audio = next((p for p in (d / "out" / "episode.mp3", d / "out" / "episode.wav") if p.exists()), None)
    if audio is None:
        die("no render to hear (out/episode.mp3): run assemble first")
    qc = load_json(d / "out" / "qc.json") if (d / "out" / "qc.json").exists() else {}
    shift = (qc.get("timings") or {}).get("dialogue_in") or 0.0
    found = places(edl, load_json(d / "transcript" / "words.json")["words"], shift)

    import numpy as np
    from faster_whisper import WhisperModel

    model = None
    for dev, ct in ([] if a.cpu else [("cuda", "float16")]) + [("cpu", "int8")]:
        try:
            model = WhisperModel(a.model, device=dev, compute_type=ct)
            break
        except Exception as e:  # noqa: BLE001
            print(f"  {dev} unavailable: {str(e).splitlines()[0][:120]}")
    if model is None:
        die("no device could load the model")

    def hear(at):
        raw = subprocess.run(
            ["ffmpeg", "-nostdin", "-v", "error", "-ss", f"{max(0.0, at - REACH):.3f}", "-t", f"{2 * REACH:.3f}"]
            + ["-i", str(audio), "-ac", "1", "-ar", "16000", "-f", "f32le", "-"],
            capture_output=True,
            check=True,
        ).stdout
        segs, _ = model.transcribe(
            np.frombuffer(raw, dtype=np.float32), language="en", beam_size=5, condition_on_previous_text=False
        )
        return " ".join(s.text.strip() for s in segs)

    check = 0
    for p in found:
        kind = "keep" if p.get("keep") else "cut"
        print(f"  {kind} {hms(p['t0'])} - {hms(p['t1'])}: {p['what'][:90]}")
        if p.get("at") is None:
            p["verdict"] = "check"
            check += 1
            print(f"    CHECK: {p['why']}")
            continue
        p["heard"] = hear(p["at"])
        missing, still = heard_at(p["must"], p["kept"], p["cut"], p["heard"].split())
        print(f"    at {hms(p['at'], frac=False)} in the render the edit says: {' '.join(p['must'])}")
        print(f"    heard: {p['heard']}")
        # One word of eight beside a cut going unwritten is what a second hearing does (a "like", the
        # other speaker's quiet "right", a false start); two is a join to listen to. A word an editor
        # asked to keep is the whole point of the keep, so one is enough there.
        said = []
        if missing and (p.get("keep") or len(missing) >= 2):
            said.append(f"not heard {'of what was kept' if p.get('keep') else 'beside the join'}: {', '.join(missing)}")
        if still:
            said.append("words that were cut are heard")
        p["missing"], p["still"], p["verdict"] = missing, still, "check" if said else "ok"
        check += bool(said)
        aside = f" (the second hearing did not write: {', '.join(missing)})" if missing and not said else ""
        print(f"    {'CHECK: ' + '; '.join(said) if said else 'ok' + aside}")
    save_json(d / "mix" / "listen.json", {"slug": a.slug, "places": found, "check": check})
    print(
        f"  {len(found)} place(s) heard, {check} to listen to" + ("" if check else ": the render says what was asked")
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
