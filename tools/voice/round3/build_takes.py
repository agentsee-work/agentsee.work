#!/usr/bin/env python3
"""Writes round3/takes.html (AGE-173): the three takes of the confirmed words nearest the voice James
chose, each in his mix, as plain players, with the chosen voice itself (seam A's words, same mix) to
compare against. Opened from file://, no network, no script.

    ../../venv-voice/bin/python build_takes.py            (after rank_takes.py)
"""

import html
import json
import pathlib
import sys

HERE = pathlib.Path(__file__).resolve().parent
PAIRS = (("D1-close", "A1-close", "Close of part 1"), ("D2-open", "A2-open", "Opening of part 2"))


def e(x):
    return html.escape(str(x), quote=True)


def main():
    r = json.loads((HERE / "takes_ranked.json").read_text(encoding="utf-8"))
    top = r["order"][:3]
    ref = r["reference"]
    out = [
        """<!doctype html>
<html lang="en-GB"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Seymour's seam: three takes of the confirmed words (AGE-173)</title>
<style>
:root { color-scheme: light dark; --bg:#faf8f4; --ink:#1a1816; --ink2:#5c554d; --line:#d9d2c7; --sig:#9a5a17; --card:#ffffff; }
@media (prefers-color-scheme: dark) { :root { --bg:#0a0a0b; --ink:#efe9e0; --ink2:#a89e91; --line:#2b2825; --sig:#e0923f; --card:#131314; } }
body { margin:0; background:var(--bg); color:var(--ink); font:16px/1.5 system-ui, -apple-system, "Segoe UI", sans-serif; }
main { max-width:960px; margin:0 auto; padding:28px 20px 80px; }
h1 { font-size:25px; margin:0 0 6px; font-weight:600; } h2 { font-size:19px; margin:0 0 4px; font-weight:600; }
p { margin:6px 0; } .dim, .num { color:var(--ink2); } .num { font-size:13.5px; font-variant-numeric:tabular-nums; }
.tag { font-size:12.5px; letter-spacing:.08em; text-transform:uppercase; color:var(--ink2); margin:12px 0 3px; }
.warn { border-left:3px solid var(--sig); padding:6px 12px; background:var(--card); }
.take { background:var(--card); border:1px solid var(--line); border-radius:10px; padding:14px 18px; margin:16px 0; }
audio { width:100%; height:40px; } blockquote { margin:6px 0; padding-left:12px; border-left:2px solid var(--line); color:var(--ink2); }
code { font:13px ui-monospace, Menlo, Consolas, monospace; }
table { border-collapse:collapse; font-size:13.5px; margin:6px 0; } th, td { text-align:left; padding:3px 14px 3px 0; border-bottom:1px solid var(--line); }
</style></head><body><main>
<h1>Seymour's seam: three takes of the confirmed words</h1>
<p class="dim">AGE-173 · made on this machine · nothing here is published, and nothing was sent anywhere</p>"""
    ]
    out.append(
        f'<p class="warn">The voice you chose (<code>{e(r["chosen"])}</code>) speaks the earlier draft of the words, and a described voice cannot be made to say '
        "other words without being made again. These are new performances from the same description, moved and mixed exactly as the one you chose, and ranked by how near they "
        "measure to it. Nobody has listened to them: which one is <em>him</em> is for ears. The reference at the bottom is the voice you chose, in the same mix, saying the old words.</p>"
    )
    out.append(
        f"<blockquote><b>Close.</b> {e(r['words']['close'])}</blockquote><blockquote><b>Opening.</b> {e(r['words']['open'])}</blockquote>"
    )
    for n in top:
        t = r["takes"][n]
        out.append(f'<div class="take"><h2>{t["rank"]}. Take of seed {t["seed"]}</h2>'
                   f'<p class="num"><code>{e(t["setting"])}</code> · distance from the chosen voice {t["distance"]:.2f} (smaller is nearer)</p>')  # fmt: skip
        out.append(
            "<table><tr><th></th><th>Pitch</th><th>Pitch spread</th><th>Formant spacing</th><th>Between men 0 and women 1</th><th>Speaking rate</th><th>Timbre cosine</th></tr>"
        )
        for tag, at, label in PAIRS:
            h, c = t["halves"][tag], ref[at]
            out.append(f"<tr><th>{label}</th><td>{h['f0_hz']} Hz</td><td>{h['f0_sd_st']} st</td><td>{h['dF']} Hz</td><td>{h['between']:.2f}</td>"
                       f"<td>{h['syllables_per_second_speaking']} syll/s</td><td>{h['timbre_cosine']:.3f}</td></tr>"
                       f"<tr class='dim'><td class='dim'>chosen voice</td><td class='dim'>{c['f0_hz']} Hz</td><td class='dim'>{c['f0_sd_st']} st</td><td class='dim'>{c['dF']} Hz</td>"
                       f"<td class='dim'>{c['between']:.2f}</td><td class='dim'>{c['syllables_per_second_speaking']} syll/s</td><td class='dim'>1</td></tr>")  # fmt: skip
        out.append("</table>")
        for tag, _, label in PAIRS:
            h = t["halves"][tag]
            strict = h["heard_mix"]["strict"]["wrong"]
            out.append(f'<p class="tag">{label}</p><audio controls preload="none" src="takes/{e(h["mix"]["file"])}"></audio>'
                       f'<p class="num">{h["mix"]["seconds"]:.1f} s · {h["mix"]["lufs"]:.1f} LUFS · {h["mix"]["tp"]:.1f} dBTP · forgiving recogniser: '
                       + (e(", ".join(f"“{b or 'nothing'}” for “{a}”" for a, b in h["heard_mix"]["forgiving"]["wrong"])) or "every word as written") + " · strict recogniser: "
                       + (e(", ".join(f"“{b or 'nothing'}” for “{a}”" for a, b in strict)) if strict else "every word as written") + "</p>")  # fmt: skip
        if t.get("passkeys_to_check"):
            out.append(f'<p class="warn"><b>Listen to “passkeys” at the end of the first sentence of the close.</b> The forgiving recogniser wrote it as '
                       f'“{e("”, “".join(t["passkeys_to_check"]))}”. That may be only its spelling of the same sounds (it did so in seven of the nine takes), or the word may be said oddly; a recogniser cannot tell.</p>')  # fmt: skip
        out.append(
            f'<p class="num">Full seam: <code>../renders/R3-{e(n)}__close.mp4</code>, <code>__open.mp4</code>, and <code>../renders/R3-{e(n)}/</code>.</p></div>'
        )
    out.append('<div class="take"><h2>Reference: the voice you chose, same mix, the old words</h2>')
    for _, at, label in PAIRS:
        out.append(f'<p class="tag">{label}</p><audio controls preload="none" src="takes/reference__{at}.wav"></audio>')
    out.append("</div>")
    dropped = [(n, t) for n, t in r["takes"].items() if t.get("dropped")]
    rest = [n for n in r["order"][3:]]
    out.append(f'<p class="num">Made: {len(r["takes"])} takes (seeds {", ".join(str(t["seed"]) for t in r["takes"].values())}). '
               + (f"Dropped because the forgiving recogniser wrote a word differently, or the pause could not be found: {e('; '.join(f'seed {t['seed']}: {t['why']}' for _, t in dropped))}. " if dropped else "None dropped. ")
               + (f"Kept but further from the chosen voice: {e(', '.join(f'seed {r['takes'][n]['seed']} ({r['takes'][n]['distance']:.2f})' for n in rest))}. " if rest else "")
               + "Pitch, pitch spread, formant spacing and speaking rate make the distance; the timbre cosine is a stand-in for a speaker embedding (none is on this machine) and is shown, not counted: "
               + e(", ".join(f"{k} {v[0]:.3f} and {v[1]:.3f}" for k, v in r["timbre_cosine_of_other_voices_against_chosen"].items()))
               + " are other voices against the chosen one, for scale. Everything is in <code>takes_ranked.json</code>.</p>")  # fmt: skip
    out.append("</main></body></html>\n")
    (HERE / "takes.html").write_text("\n".join(out), encoding="utf-8")
    print(f"takes.html: {len(top)} takes and the reference")
    return 0


if __name__ == "__main__":
    sys.exit(main())
