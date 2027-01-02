#!/usr/bin/env python3
"""Writes round4/index.html (AGE-173): each way of giving Seymour one fixed voice, saying three texts with
several seeds in the chosen mix, as plain players, with the voice James chose at the top to compare against
and what was measured. Opened from file://, no network, no script.

    ../../venv-voice/bin/python build_index.py            (after compare.py; verdict.json is written by hand)
"""

import html
import json
import pathlib
import sys

HERE = pathlib.Path(__file__).resolve().parent
LABEL = {"D1-close": "Close of part 1", "D2-open": "Opening of part 2", "T3-third": "A third text, not seen before"}
ROUTES = {
    "icl-orig": ("A1. Cloned from the unmoved voice, with its words; moved after",
                 "Qwen3-TTS Base is given noir-cool as it was made (seam A's close and opening, 45 s) and its exact words, and carries on from it. The result is then moved as the chosen voice was (4.5 semitones, formants 12%)."),
    "icl-orig-t6": ("A1 cooler. The same, sampled at temperature 0.6", "As A1, with both of the model's samplers at temperature 0.6 instead of its default 0.9."),
    "icl-orig-t6-pin": ("A1 cooler, pitch pinned. The same takes as A1 cooler, each moved to one fixed median pitch",
                        "The very same takes as “A1 cooler”. Instead of raising every take by 4.5 semitones, the move puts each take's median pitch at the chosen voice's own, so a take the model happened to say lower or higher lands in the same place. Formants 12% up, as before."),
    "icl-orig-pin": ("A1, pitch pinned", "The same takes as A1 (temperature 0.9), each moved to the one fixed median pitch."),
    "icl-moved": ("A2. Cloned from the chosen sound itself, with its words; no move after",
                  "The reference is noir-cool-up4.5-f12, the moved voice, and nothing is done to the result but the mix."),
    "icl-moved-t6": ("A2 cooler. The same, sampled at temperature 0.6", "As A2, at temperature 0.6."),
    "xv-orig": ("A3. Speaker embedding only, from the unmoved voice; moved after",
                "The model is given only its own 2048-number summary of the unmoved reference: no words, no sound to carry on from. Moved after."),
    "xv-orig-t6": ("A3 cooler. The same, sampled at temperature 0.6", "As A3, at temperature 0.6."),
    "xv-orig-pin": ("A3, pitch pinned", "The same takes as A3, each moved to the one fixed median pitch."),
    "xv-moved": ("A4. Speaker embedding only, from the chosen sound; no move after", "As A3, from the moved voice, with no move after."),
    "kokoro-orig": ("C. Kokoro, for comparison only: bm_lewis 0.7 + bf_lily 0.3, moved after",
                    "The Kokoro voice or blend nearest the chosen sound out of 44 tried (kokoro_search.json), moved the same way. Kokoro does not sample: the two “seeds” are two runs and are the same samples."),
}  # fmt: skip


def e(x):
    return html.escape(str(x), quote=True)


def wrong(w):
    return e(", ".join(f"“{b or 'nothing'}” for “{a}”" for a, b in w)) or "every word as written"


def main():
    r = json.loads((HERE / "compare.json").read_text(encoding="utf-8"))
    v = json.loads((HERE / "verdict.json").read_text(encoding="utf-8")) if (HERE / "verdict.json").exists() else {}
    ref = r["reference"]
    out = [
        """<!doctype html>
<html lang="en-GB"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Seymour's one voice: which way holds it (AGE-173, round four)</title>
<style>
:root { color-scheme: light dark; --bg:#faf8f4; --ink:#1a1816; --ink2:#5c554d; --line:#d9d2c7; --sig:#9a5a17; --card:#ffffff; }
@media (prefers-color-scheme: dark) { :root { --bg:#0a0a0b; --ink:#efe9e0; --ink2:#a89e91; --line:#2b2825; --sig:#e0923f; --card:#131314; } }
body { margin:0; background:var(--bg); color:var(--ink); font:16px/1.5 system-ui, -apple-system, "Segoe UI", sans-serif; }
main { max-width:1000px; margin:0 auto; padding:28px 20px 80px; }
h1 { font-size:25px; margin:0 0 6px; font-weight:600; } h2 { font-size:19px; margin:0 0 4px; font-weight:600; }
p { margin:6px 0; } .dim, .num { color:var(--ink2); } .num { font-size:13.5px; font-variant-numeric:tabular-nums; }
.tag { font-size:12.5px; letter-spacing:.08em; text-transform:uppercase; color:var(--ink2); margin:14px 0 3px; }
.warn { border-left:3px solid var(--sig); padding:6px 12px; background:var(--card); }
.take { background:var(--card); border:1px solid var(--line); border-radius:10px; padding:14px 18px; margin:16px 0; }
.best { border-color:var(--sig); border-width:2px; }
audio { width:100%; height:40px; } blockquote { margin:6px 0; padding-left:12px; border-left:2px solid var(--line); color:var(--ink2); }
code { font:13px ui-monospace, Menlo, Consolas, monospace; }
.scroll { overflow-x:auto; } table { border-collapse:collapse; font-size:13.5px; margin:6px 0; font-variant-numeric:tabular-nums; }
th, td { text-align:left; padding:3px 14px 3px 0; border-bottom:1px solid var(--line); white-space:nowrap; }
</style></head><body><main>
<h1>Seymour's one voice: which way holds it</h1>
<p class="dim">AGE-173, round four · made on this machine · nothing here is published, and no words or sound were sent anywhere</p>"""
    ]
    out.append(f'<p class="warn">The voice you chose is <code>{e(r["chosen"])}</code>. It was a described voice, and a described voice comes out different for every text. '
               "Here the chosen voice is <em>cloned</em> instead, so that one fixed set of files says any text. Each way below says three texts with three seeds. "
               "Nobody has listened to any of it: the numbers say whether the clips are one voice, and only ears say whether it is <em>him</em>.</p>")  # fmt: skip
    if v.get("summary"):
        out.append("".join(f"<p>{e(p)}</p>" for p in v["summary"]))
    out.append(
        '<div class="take"><h2>Reference: the voice you chose, in your mix, saying seam A (the earlier words)</h2>'
    )
    for at, label in (("A1-close", "Close"), ("A2-open", "Opening")):
        m = ref[at]
        out.append(f'<p class="tag">{label}</p><audio controls preload="none" src="mixes/{e(m["mix"]["file"])}"></audio>'
                   f'<p class="num">{m["mix"]["seconds"]:.1f} s · pitch {m["f0_hz"]} Hz · pitch spread {m["f0_sd_st"]} st · formant spacing {m["dF"]} Hz · '
                   f'{m["syllables_per_second_speaking"]} syllables a second</p>')  # fmt: skip
    out.append("</div>")

    out.append('<h2>The numbers, one row a way</h2><div class="scroll"><table><tr><th>Way</th><th>Clips</th><th>Alike, clip to clip<br>(mean, worst pair)</th>'
               "<th>Like the chosen voice<br>(mean, worst)</th><th>Median pitch<br>lowest to highest</th><th>Pitch against<br>the chosen</th>"
               "<th>Words wrong<br>forgiving / strict</th></tr>")  # fmt: skip
    for key, (title, _) in ROUTES.items():
        if key not in r["routes"]:
            continue
        x = r["routes"][key]
        c, a, f = x["cosine_between_clips"]["all"], x["cosine_against_chosen"], x["f0_hz"]
        out.append(f"<tr><td>{e(title.split('. ')[0])}{' ★' if v.get('best') == key else ''}</td><td>{x['clips']}</td><td>{c['mean']:.3f}, {c['min']:.3f}</td><td>{a['mean']:.3f}, {a['min']:.3f}</td>"
                   f"<td>{f['min']} to {f['max']} Hz ({f['range_st']:.1f} st)</td><td>{f['against_chosen_st']:+.1f} st</td><td>{x['forgiving_wrong']} / {x['strict_wrong']}</td></tr>")  # fmt: skip
    out.append("</table></div>")
    s = r["scale"]
    out.append('<p class="num"><b>How to read “alike”.</b> It is the cosine between two speaker embeddings (WeSpeaker ResNet34-LM, a model that tells voices apart whatever the words; 1 is identical). '
               "On this scale, measured here: " + e("; ".join(f"{k}: own two halves {x['own_halves']:.3f}" + (f", against the chosen voice {x['against_chosen']:.3f}" if "against_chosen" in x else "") for k, x in s.items()))
               + ". So two halves of one take score about 0.90 to 0.96, and a different voice scores under 0.7 against the chosen one. "
               "Words wrong are counted over all of a way's clips in the final mix; “pasqui's” or “paskey's” for “passkeys” and “3” for “three” are in the count and are most likely the recogniser's spelling.</p>")  # fmt: skip

    for key, (title, what) in ROUTES.items():
        if key not in r["routes"]:
            continue
        x = r["routes"][key]
        out.append(
            f'<div class="take{" best" if v.get("best") == key else ""}"><h2>{e(title)}{" (the one say.py uses)" if v.get("best") == key else ""}</h2><p class="dim">{e(what)}</p>'
        )
        pc = x["cosine_between_clips"]
        out.append('<p class="num">Alike, clip to clip: same text, other seed '
                   + (f"{pc['same_text_other_seed']['mean']:.3f} (worst {pc['same_text_other_seed']['min']:.3f})" if pc["same_text_other_seed"] else "n/a")
                   + f" · other text, same seed {pc['other_text_same_seed']['mean']:.3f} (worst {pc['other_text_same_seed']['min']:.3f})"
                   + (f" · other text, other seed {pc['other_text_other_seed']['mean']:.3f} (worst {pc['other_text_other_seed']['min']:.3f})" if pc["other_text_other_seed"] else "")
                   + f" · pitch spread {x['f0_sd_st']['min']} to {x['f0_sd_st']['max']} st</p>")  # fmt: skip
        for tag, label in LABEL.items():
            clips = sorted(
                (c for c in r["clips"].values() if c["route"] == key and c["tag"] == tag), key=lambda c: c["seed"]
            )
            if not clips:
                continue
            out.append(f'<p class="tag">{label}</p>')
            for c in clips:
                out.append(f'<audio controls preload="none" src="mixes/{e(c["mix"]["file"])}"></audio>'
                           f'<p class="num">seed {c["seed"]} · {c["mix"]["seconds"]:.1f} s · pitch {c["f0_hz"]} Hz · spread {c["f0_sd_st"]} st · formant spacing {c["dF"]} Hz · '
                           f'{c["syllables_per_second_speaking"]} syll/s · like the chosen voice {c["cos_chosen"]:.3f} · forgiving: {wrong(c["heard_mix"]["forgiving"]["wrong"])} · '
                           f'strict: {wrong(c["heard_mix"]["strict"]["wrong"])}</p>')  # fmt: skip
        out.append("</div>")
    out.append(
        "<h2>The three texts</h2>"
        + "".join(f"<blockquote><b>{e(LABEL[t])}.</b> {e(x)}</blockquote>" for t, x in r["texts"].items())
    )
    if v.get("notes"):
        out.append("<h2>What else to know</h2><ul>" + "".join(f"<li>{e(n)}</li>" for n in v["notes"]) + "</ul>")
    out.append(
        '<p class="num">Every figure is in <code>compare.json</code>; the Kokoro search in <code>kokoro_search.json</code>; the fixed voice in <code>voice/</code>.</p>'
    )
    out.append("</main></body></html>\n")
    (HERE / "index.html").write_text("\n".join(out), encoding="utf-8")
    print(f"index.html: {sum(1 for k in ROUTES if k in r['routes'])} ways, {len(r['clips']) + 2} players")
    return 0


if __name__ == "__main__":
    sys.exit(main())
