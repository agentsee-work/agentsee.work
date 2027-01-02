#!/usr/bin/env python3
"""Writes index.html: one local page to play everything in this folder side by side (AGE-173).

Reads lines.json, voices/catalog.json, voices/heard.json, voices/measured.json, hosted/services.json and
each renders/<name>/<line>/seam.json. Every path in the page is relative, so it opens from file://.
Run it again after a hosted script has added samples.

    ../venv-voice/bin/python make_index.py
"""

import html
import json
import sys

from seamlib import HERE, RENDERS, VOICES, lines

GROUPS = [
    (
        "1",
        "Natural British voices (Kokoro, local)",
        "One open model, eight of its British voices, two of them mixed. No recording of a named person is used by us; the model's own training data is its authors' affair (see comparison.md).",
    ),
    (
        "2",
        "Voices learnt from research recordings (Piper, local)",
        "Each is a model of real speakers who read for a public dataset. Licensed for this, but each is somebody's voice: probably not what Seymour should be.",
    ),
    (
        "3",
        "Synthetic on purpose (espeak-ng, local)",
        "A formant synthesiser: nobody's voice, plainly a machine. The honest extreme.",
    ),
    (
        "4",
        "A natural voice, processed (local)",
        "A Kokoro or espeak voice put through effects so that it belongs to a creature, not a man.",
    ),
    (
        "5",
        "Designed from a written description (Qwen3-TTS, local)",
        "The model is given a sentence describing the speaker and makes a voice that has never existed. Both lines were spoken in one go so they are the same voice.",
    ),
    ("6", "Hosted: ElevenLabs, Gemini (only once James has run the scripts)", ""),
    ("7", "Hosted: Azure, Cartesia, Inworld (only once James has run the scripts)", ""),
    ("8", "Hosted: Polly, Deepgram (only once James has run the scripts)", ""),
]
FIRST = ["10", "12", "51", "40", "52", "30"]  # the order to listen in: see comparison.md
TREATMENTS = {
    "spoken": (
        "1. He speaks",
        "The line in a generated voice on the bed, the words lighting as he says them, the eye moving with the sound: the pupil and the glow follow the loudness, the pose changes with each sentence.",
    ),
    "caption": (
        "2. He says nothing: captions over the bed",
        "No voice. The words come up a cue at a time and he reads them, left to right. The bed is 8 dB up because nothing sits on it. In the audio feed this is music only: the listener gets no recap and no introduction.",
    ),
    "tones": (
        "3. He speaks in tones",
        "A note for every syllable, in the bed's key and on its beat, with the words on screen. His name is always the same two notes. In the audio feed this is a tune: no recap and no introduction.",
    ),
}
LOCAL_COST = "Nothing per line: it runs on this machine."


def e(x):
    return html.escape(str(x), quote=True)


def read(path, default=None):
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else default


def sounds(m):
    """One sentence from the numbers: what can be said without ears."""
    if not m:
        return "Not measured yet (run measure_voices.py)."
    bits = []
    p = m.get("pitch_hz")
    if p:
        where = (
            "very low"
            if p < 90
            else "low"
            if p < 115
            else "mid, a man's range"
            if p < 150
            else "between a man's and a woman's range"
            if p < 175
            else "a woman's range"
            if p < 240
            else "high"
        )
        span = m["pitch_span_semitones"]
        move = (
            "nearly flat"
            if span < 3
            else "a narrow range"
            if span < 6
            else "a moderate range"
            if span < 10
            else "a wide range"
        )
        bits.append(f"pitch about {p} Hz ({where}), moving over {span} semitones ({move})")
    else:
        bits.append("no steady pitch found")
    bits.append(f"{m['words_per_minute']} words a minute")
    bits.append(f"{round(m['silence_share'] * 100)}% of the line is pause")
    bits.append(f"energy centred near {m['brightness_hz']} Hz")
    return "; ".join(bits) + "."


def heard_note(h):
    if not h:
        return "Not put through the recogniser yet (run check_voices.py)."
    wrong = h.get("words_wrong") or []
    names = h.get("names_heard_as") or {}
    out = []
    if wrong:
        out.append(
            "misheard "
            + ", ".join(
                f"“{w[0]}” as “{w[1]}”" if isinstance(w, (list, tuple)) and len(w) == 2 else str(w) for w in wrong
            )
        )
    else:
        out.append("heard every ordinary word as written")
    if names:
        out.append("wrote " + ", ".join(f"“{v}” for “{k}”" for k, v in names.items()))
    return "A speech recogniser " + "; ".join(out) + "."


def voice_block(v, heard, measured, services):
    cost = LOCAL_COST
    if not v.get("made_here", True):
        s = next((s for s in services if s.get("script") and s["script"].startswith(v["engine"])), None)
        cost = f"About {s['cost_line']} a line at the list price." if s else "See the service's price list."
    star = ' <span class="first">listen first</span>' if v["id"] in FIRST else ""
    rows = []
    for tag, f in v["files"].items():
        m = measured.get(f["file"])
        h = heard.get(f["file"])
        seam, half = tag[0], ("close of part 1" if tag.endswith("close") else "opening of part 2")
        rows.append(
            f'<div class="take"><p class="tag">Seam {e(seam)} · {half}</p>'
            f'<audio controls preload="none" src="voices/{e(f["file"])}"></audio>'
            f'<p class="num">{f["seconds"]:.1f} s · {f["lufs"]:.1f} LUFS · {f["tp"]:.1f} dBTP peak</p>'
            f'<p class="read">{e(sounds(m))}</p><p class="read">{e(heard_note(h))}</p></div>'
        )
    settings = ", ".join(f"{k}: {val}" for k, val in (v.get("settings") or {}).items())
    return (
        f'<section class="voice" id="v{e(v["id"])}"><h3>{e(v["id"])} · {e(v["slug"])}{star}</h3>'
        f'<p class="range">{e(v.get("range", ""))}</p>'
        f'<p class="small"><b>Licence.</b> {e(v.get("licence", ""))}</p>'
        f'<p class="small"><b>Cost.</b> {e(cost)}</p>'
        f'<p class="small"><b>Made with.</b> {e(v["engine"])}{" · " + e(settings) if settings else ""}</p>'
        f'<div class="takes">{"".join(rows)}</div></section>'
    )


def checked(c):
    """What check_renders.py found for one film, in a sentence."""
    if not c:
        return " Not checked yet (run check_renders.py)."
    bad = [k[:-3] for k, v in c.items() if k.endswith("_ok") and not v]
    out = " Checked by measurement: size, frame rate and sound format; the captions file against the words"
    if "timing" in c:
        out += f"; each sentence's caption against where its sound starts (within {c['timing']['worst_ms']} ms); the voice's place in the film ({c['placing_ms']:+d} ms)"
    out += f". The talk beside the seam reads {c['levels']['talk_lufs']:.1f} LUFS."
    return out + (f" <b>Failed: {', '.join(bad)}.</b>" if bad else " All passed.")


def render_block(name, folder):
    checks = read(RENDERS / "checks.json", {})
    halves = []
    treatment = None
    for sub in sorted(p for p in folder.iterdir() if (p / "seam.json").exists()):
        s = read(sub / "seam.json")
        treatment = s["treatment"]
        film = s["film"]
        got, line = film["measured"], film["line_window_measured"]
        marks = ", ".join(
            f"{k.replace('_', ' ')} {f'{v:.1f}' if not isinstance(v, list) else f'{v[0]:.1f} to {v[1]:.1f}'}"
            for k, v in film["marks"].items()
        )
        follow = s.get("eye_follows_sound")
        halves.append(
            f'<div class="film"><p class="tag">{e(s["part"])} · {"the close" if s["line"].endswith("close") else "the opening"}</p>'
            f'<video controls preload="metadata" src="renders/{e(film["file"])}"></video>'
            f'<p class="num">{film["seconds"]:.1f} s · whole film {got["lufs"]:.1f} LUFS, {got["tp"]:.1f} dBTP peak · while he has the floor {line["lufs"]:.1f} LUFS</p>'
            f'<p class="read">Seconds into the film: {e(marks)}. The seam itself is {s["seam_seconds"]:.1f} s ({s["line_seconds"]:.1f} s of line).'
            + (
                f" Loudness against pupil size, frame by frame: correlation {follow['correlation_loudness_pupil']}."
                if follow
                else ""
            )
            + (f" Guest’s face: {e(s['guest_face'])}." if s.get("guest_face") else "")
            + checked(checks.get(f"{name}/{sub.name}"))
            + f'</p><p class="small">The seam alone, as it would be handed on: <a href="renders/{e(name)}/{e(sub.name)}/card.mp4">card.mp4</a>'
            + (f' · <a href="renders/{e(name)}/{e(sub.name)}/voice.wav">voice.wav</a>' if s.get("voice_file") else "")
            + f' · <a href="renders/{e(name)}/{e(sub.name)}/captions.vtt">captions.vtt</a> · <a href="renders/{e(name)}/{e(sub.name)}/seam.json">seam.json</a></p></div>'
        )
    if not halves:
        return ""
    title, what = TREATMENTS[treatment]
    if "-face-" in name:
        title = "1b. He speaks, wearing a guest's claimed pose"
        what = "The same opening with a made-up claim (the pose 'wry'), to show where a guest's Seymour goes: the sentence that names the guest, and the eye that leaves for the corner. Episode 11's guest holds no pose, so this is a demonstration only."
    return f'<section class="render"><h3>{e(title)} <span class="dim">{e(name)}</span></h3><p>{e(what)}</p><div class="films">{"".join(halves)}</div></section>'


def main():
    data = lines()
    catalog = read(VOICES / "catalog.json", {})
    heard = read(VOICES / "heard.json", {})
    measured = read(VOICES / "measured.json", {})
    hosted = read(HERE / "hosted" / "services.json", {"services": [], "platforms": []})

    seams = []
    for key, s in data["seams"].items():
        seams.append(
            f'<section class="seam"><h3>Seam {e(key)} · {e(s["name"])}</h3>'
            f'<p class="tag">He closes part 1</p><blockquote>{e(s["close"])}</blockquote>'
            f'<p class="tag">He opens part 2</p><blockquote>{e(s["open"])}</blockquote></section>'
        )

    renders = []
    if RENDERS.exists():
        for folder in sorted(p for p in RENDERS.iterdir() if p.is_dir()):
            renders.append(render_block(folder.name, folder))

    groups = []
    for digit, title, note in GROUPS:
        vs = [v for k, v in sorted(catalog.items()) if k.startswith(digit)]
        if not vs:
            continue
        groups.append(
            f'<h3 class="group">{e(title)}</h3>'
            + (f"<p>{e(note)}</p>" if note else "")
            + "".join(voice_block(v, heard, measured, hosted["services"]) for v in vs)
        )

    order = " → ".join(f'<a href="#v{k}">{e(k)} {e(catalog[k]["slug"])}</a>' for k in FIRST if k in catalog)

    rows = []
    for s in hosted["services"]:
        links = " ".join(f'<a href="{e(u)}">[{n + 1}]</a>' for n, u in enumerate(s.get("urls", [])))
        script = (
            f'<code>hosted/{e(s["script"])}</code><br><span class="dim">{e(s["env"])}</span>'
            if s.get("script")
            else '<span class="dim">no script</span>'
        )
        rows.append(
            f'<tr><th>{e(s["name"])}</th><td>{e(s["status"])}<br><span class="dim">{e(s["voices"])}</span></td>'
            f"<td>{e(s['commercial'])}</td><td>{e(s['disclosure'])}</td><td>{e(s['cost_line'])}</td><td>{script}</td><td>{e(s['read'])} {links}</td></tr>"
        )
    plats = "".join(
        f'<li><b>{e(p["name"])}.</b> {e(p["says"])} <a href="{e(p["url"])}">[source]</a></li>'
        for p in hosted.get("platforms", [])
    )

    page = f"""<!doctype html>
<html lang="en-GB">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Seymour's voice: the seam of episode 11 (AGE-173)</title>
<style>
:root {{ color-scheme: light dark; --bg:#faf8f4; --ink:#1a1816; --ink2:#5c554d; --line:#d9d2c7; --sig:#9a5a17; --card:#ffffff; }}
@media (prefers-color-scheme: dark) {{ :root {{ --bg:#0a0a0b; --ink:#efe9e0; --ink2:#a89e91; --line:#2b2825; --sig:#e0923f; --card:#131314; }} }}
* {{ box-sizing: border-box; }}
body {{ margin:0; background:var(--bg); color:var(--ink); font:16px/1.5 system-ui, -apple-system, "Segoe UI", sans-serif; }}
main {{ max-width:1180px; margin:0 auto; padding:28px 20px 80px; }}
h1 {{ font-size:28px; margin:0 0 6px; font-weight:600; }}
h2 {{ font-size:21px; margin:44px 0 10px; padding-top:18px; border-top:1px solid var(--line); font-weight:600; }}
h3 {{ font-size:17px; margin:0 0 4px; font-weight:600; }}
h3.group {{ margin:30px 0 4px; color:var(--sig); }}
a {{ color:var(--sig); }}
p {{ margin:6px 0; }}
nav a {{ margin-right:14px; }}
blockquote {{ margin:4px 0 12px; padding:8px 14px; border-left:3px solid var(--sig); background:var(--card); font-family: Georgia, "Times New Roman", serif; font-size:18px; }}
.dim, .small, .num, .read {{ color:var(--ink2); }}
.small, .num, .read {{ font-size:13.5px; }}
.num {{ font-variant-numeric: tabular-nums; }}
.tag {{ font-size:12.5px; letter-spacing:.08em; text-transform:uppercase; color:var(--ink2); margin:8px 0 2px; }}
.range {{ margin:0 0 6px; }}
.first {{ font-size:12px; font-weight:500; border:1px solid var(--sig); color:var(--sig); border-radius:10px; padding:1px 8px; margin-left:6px; vertical-align:2px; }}
.seam, .voice, .render {{ background:var(--card); border:1px solid var(--line); border-radius:8px; padding:14px 16px; margin:12px 0; }}
.takes, .films {{ display:grid; grid-template-columns:repeat(auto-fit, minmax(330px, 1fr)); gap:6px 22px; }}
.films {{ grid-template-columns:repeat(auto-fit, minmax(420px, 1fr)); }}
.film {{ max-width:620px; }}
audio {{ width:100%; height:38px; }}
video {{ width:100%; aspect-ratio:16/9; background:#000; border-radius:4px; display:block; }}
table {{ border-collapse:collapse; width:100%; font-size:13.5px; }}
th, td {{ text-align:left; vertical-align:top; padding:8px 10px 8px 0; border-bottom:1px solid var(--line); }}
thead th {{ font-size:12px; letter-spacing:.06em; text-transform:uppercase; color:var(--ink2); }}
code, pre {{ font:13px/1.45 ui-monospace, "SF Mono", Menlo, Consolas, monospace; }}
pre {{ background:var(--card); border:1px solid var(--line); border-radius:6px; padding:10px 12px; overflow-x:auto; }}
.warn {{ border-left:3px solid var(--sig); padding:6px 12px; background:var(--card); }}
</style>
</head>
<body>
<main>
<h1>Seymour's voice: the seam of episode 11</h1>
<p class="dim">AGE-173 · made on this machine on 1 January 2027 · nothing here is published, and nothing was sent to any service</p>
<p class="warn">Whoever made this page cannot hear. Every file was measured (level, peak, length, pitch, pace) and put through a speech recogniser to check the words, and every film was checked frame by frame; whether a voice is <em>right</em> for Seymour is for ears. The full account is in <a href="comparison.md">comparison.md</a>; the words and where each claim comes from are in <a href="lines.md">lines.md</a>.</p>
<nav><a href="#lines">The words</a><a href="#renders">The seam on screen</a><a href="#voices">The voices</a><a href="#hosted">Hosted services</a></nav>

<h2 id="lines">The words</h2>
<p>Three complete seams. Each closes part 1 and opens part 2 (the divide is at 40:06 of the render), says who Seymour is and that his voice is generated, and names nothing about the guest beyond the episode and his own line in the notes.</p>
{"".join(seams)}

<h2 id="renders">The seam on screen</h2>
<p>Each film is a test of seam A on episode 11's own picture and sound. The close: the last ten seconds of part 1, Seymour's close, then the outro and the end card. The opening: the title card and the sting, Seymour's opening, then the first ten seconds of part 2. He is full screen, where the end card's eye sits, and leaves for the corner when the talk starts.</p>
{"".join(renders) or '<p class="warn">No renders yet: run seam_render.py.</p>'}

<h2 id="voices">The voices</h2>
<p>All at the show's dialogue level (−16 LUFS, peaks under −1 dBTP), so a difference you hear is the voice and not the volume. Suggested order: {order}. Every voice speaks seam A; some also speak B and C.</p>
{"".join(groups)}

<h2 id="hosted">Hosted services</h2>
<p>{e(hosted.get("note", ""))}</p>
<table><thead><tr><th>Service</th><th>What it offers</th><th>Podcast and YouTube use</th><th>Telling listeners</th><th>A line costs</th><th>Script and key</th><th>Read</th></tr></thead>
<tbody>{"".join(rows)}</tbody></table>
<h3 style="margin-top:22px">What the platforms ask</h3>
<ul>{plats}</ul>
<h3 style="margin-top:22px">To add a hosted voice to this page</h3>
<p>The scripts send the two lines of seam A, which name the guest, to the service. The key comes from the environment (for instance through <code>op run</code>), never from the command line. <code>--dry-run</code> prints what would be sent and sends nothing.</p>
<pre>cd build/seymour-voice
../venv-voice/bin/python hosted/elevenlabs.py --dry-run
../venv-voice/bin/python hosted/elevenlabs.py --design "A dry, warm British man in his fifties, unhurried, quietly amused"
../venv-voice/bin/python check_voices.py 6 7 8 &amp;&amp; ../venv-voice/bin/python measure_voices.py 6 7 8
../venv-voice/bin/python make_index.py</pre>
</main>
<script>
// one thing plays at a time
document.addEventListener("play", function (ev) {{
  document.querySelectorAll("audio, video").forEach(function (m) {{ if (m !== ev.target) m.pause(); }});
}}, true);
</script>
</body>
</html>
"""
    (HERE / "index.html").write_text(page, encoding="utf-8")
    n_audio = sum(len(v["files"]) for v in catalog.values())
    print(
        f"index.html: {len(data['seams'])} seams, {len(catalog)} voices, {n_audio} samples, {sum(1 for r in renders if r)} renders"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
