#!/usr/bin/env python3
"""Writes round2/index.html (AGE-173): a page to mix Seymour's voice by ear, opened from file://
with no network. The layers of each base are separate time-aligned files (page-data/*.js, made by
make_stems.py); the page plays them all at once through Web Audio and only changes their gains, so
moving the slider or changing the carrier never loses the place in the line.

    ../../venv-voice/bin/python build_page.py
"""

import base64
import html
import json
import subprocess
import sys
import urllib.parse

from r2lib import HERE, NOTES, TAGS, WAVES

ROUND1 = HERE.parent / "voices"
DATA = HERE / "page-data"
WAVE_WORDS = {
    "saw": "saw: bright buzz, the classic vocoder",
    "pulse": "pulse: hollower, reedier",
    "soft": "soft: rounder and darker",
    "phase": "phase: round one's robot (42, 45), retuned",
}
NOTE_WORDS = {"E2": "E, low", "B2": "B, a fifth above", "E2+B2": "E and B together", "E3": "E, an octave up"}


def e(x):
    return html.escape(str(x), quote=True)


def read(name, default=None):
    p = HERE / name
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else default


def flac_b64(path):
    out = subprocess.run(
        ["ffmpeg", "-nostdin", "-loglevel", "error", "-i", str(path), "-ar", "24000", "-ac", "1", "-sample_fmt", "s16", "-f", "flac", "-"],
        capture_output=True, check=True,
    ).stdout  # fmt: skip
    return base64.b64encode(out).decode("ascii")


# What a weaker recogniser writes for a sound it heard correctly: the same sounds, spelt as other words.
# These are not counted as lost words.
SOUNDS_THE_SAME = (
    ("see more of", "seymour"),
    ("see more", "seymour"),
    ("seymore", "seymour"),
    ("shows i", "show's eye"),
    ("pass keys", "passkeys"),
)


def lost_words(rec, who):
    """The script words a listener really lost in one line: [[word, what was written there]], with what
    only sounds the same left out."""
    spans = []
    for word, got in rec["lost"][who]:
        if spans and spans[-1][1] == got:
            spans[-1][0].append(word)
        else:
            spans.append([[word], got])
    out = []
    for words, got in spans:
        g = got.lower()
        for a, b in SOUNDS_THE_SAME:
            g = g.replace(a, b)
        have = g.replace("'", "").split()
        for w in words:
            n = "".join(c for c in w.lower() if c.isalnum())
            if n in have:
                have.remove(n)
            else:
                out.append([w.strip(".,"), got])
    return out


def loss_table(sweep, bases):
    """For every base and robot on the page (lens off): where on the slider each listener starts losing
    words, and how many it loses with the robot alone.

    {base: {"note kind": {"strict": wet or None, "forgiving": wet or None, "lowest": lowest wet tried,
                          "what": "word as heard; ..." at the place the strict one starts,
                          "alone": [strict, forgiving], "counts": {wet: [strict, forgiving]}}}}

    "Starts losing" is the lowest place tried from which it loses at least one word of the two lines at
    that place and at every place above it: one stray miss lower down that comes back is not counted.
    Words written as others that sound the same (SOUNDS_THE_SAME) are not losses."""
    counts, what = {}, {}
    for rec in sweep.values():
        s = rec["setting"]
        if s["base"] not in bases or s["lens"] or s["wet"] == 0 or s.get("bands", 20) != 20 or s.get("sharp", 2) != 2:
            continue
        if "lost" not in rec:  # a sweep still running has heard it but not yet compared it
            continue
        key = f"{s['note']} {s['wave']}"
        c = counts.setdefault(s["base"], {}).setdefault(key, {}).setdefault(s["wet"], [0, 0])
        strict = lost_words(rec, "tiny")
        c[0] += len(strict)
        c[1] += len(lost_words(rec, "medium"))
        what.setdefault((s["base"], key, s["wet"]), []).extend(strict)
    out = {}
    for base, robots in counts.items():
        for key, by_wet in robots.items():
            wets = sorted(by_wet)
            first = [None, None]
            for who in (0, 1):
                for i, w in enumerate(wets):
                    if all(by_wet[x][who] > 0 for x in wets[i:]):
                        first[who] = w
                        break
            said = ""
            if first[0] is not None:
                seen = []
                for w, got in what[(base, key, first[0])]:
                    if got not in [g for _, g in seen]:
                        seen.append((w, got))
                said = "; ".join(
                    f"\u201c{got or 'nothing'}\u201d where the line has \u201c{w}\u201d" for w, got in seen[:3]
                )
            out.setdefault(base, {})[key] = dict(
                strict=first[0],
                forgiving=first[1],
                lowest=wets[0],
                what=said,
                alone=by_wet.get(1.0),
                counts={f"{w:.2f}": by_wet[w] for w in wets},
            )
    return out


def pitch_svg(rows):
    """Where each base's pitch sits, as a strip: 75 to 205 Hz."""
    lo, hi, w, rowh = 75, 205, 760, 22
    x = lambda hz: 190 + (hz - lo) / (hi - lo) * (w - 200)  # noqa: E731
    h = 40 + rowh * len(rows)
    out = [f'<svg viewBox="0 0 {w} {h}" role="img" aria-label="Median pitch of each base" class="pitch">']
    out.append(f'<rect x="{x(155):.0f}" y="18" width="{x(165) - x(155):.0f}" height="{h - 24}" class="between"/>')
    for hz in (80, 100, 120, 140, 160, 180, 200):
        out.append(
            f'<line x1="{x(hz):.0f}" y1="18" x2="{x(hz):.0f}" y2="{h - 6}" class="grid"/><text x="{x(hz):.0f}" y="12" class="tick">{hz} Hz</text>'
        )
    for i, r in enumerate(rows):
        y = 34 + i * rowh
        out.append(f'<text x="182" y="{y + 4}" class="name">{e(r["name"])}</text>')
        out.append(f'<line x1="{x(r["close"]):.1f}" y1="{y}" x2="{x(r["open"]):.1f}" y2="{y}" class="span"/>')
        out.append(
            f'<circle cx="{x(r["close"]):.1f}" cy="{y}" r="4.5" class="dot"/><circle cx="{x(r["open"]):.1f}" cy="{y}" r="4.5" class="dot open"/>'
        )
    out.append("</svg>")
    return "".join(out)


def main():
    bases = read("page_bases.json")
    info = read("bases.json", {})
    described = read("described.json", {})
    stems = read("stems.json", {})
    sweep = read("sweep.json", {})
    picks = read("picks/picks.json", [])
    pace = read("pace/pace.json", {})
    defaults = read("defaults.json", {"base": "lewis", "note": "E3", "wave": "phase", "wet": 0.6, "lens": False})
    names = [b["name"] for b in bases]

    # round one's 45, for the A/B button
    ref = {tag: flac_b64(ROUND1 / f"45-lewis-vocoder__{tag}.wav") for tag in TAGS}
    DATA.mkdir(exist_ok=True)
    (DATA / "ref45.js").write_text(f"R2.ref({json.dumps(ref)});\n")

    rows = []
    for b in bases:
        halves = {}
        for tag in TAGS:
            m = info.get(f"{b['name']}/{tag}")
            if m is None:  # a described voice
                m = next(
                    (r["halves"][tag] for k, r in described.items() if k.startswith(b["name"] + " seed") and r["kept"]),
                    None,
                )
            halves[tag] = m
        if not all(halves.values()):
            sys.exit(f"{b['name']} has not been measured")
        rows.append(dict(
            name=b["name"], what=b["what"], close=halves["A1-close"]["pitch_hz"], open=halves["A2-open"]["pitch_hz"],
            wpm=[halves[t]["words_per_minute"] for t in TAGS], secs=[halves[t]["seconds"] for t in TAGS],
            bright=round(sum(halves[t]["brightness_hz"] for t in TAGS) / 2),
            names=sorted({f"{k}→{v}" for t in TAGS for k, v in halves[t]["names_heard_as"].items()}),
            wrong=[w for t in TAGS for w in halves[t]["words_wrong"]],
        ))  # fmt: skip
    loss = loss_table(sweep, names)
    slider = [
        v for k, rec in stems.items() if k.split("/")[0] in names for row in rec["slider_lufs"].values() for v in row
    ]
    measured_grid = sorted(
        b for b in loss if len(loss[b]) == len(NOTES) * len(WAVES) and all(v["alone"] for v in loss[b].values())
    )

    js_data = dict(
        bases=[dict(name=r["name"], what=r["what"], pitch=[r["close"], r["open"]], wpm=r["wpm"]) for r in rows],
        notes=list(NOTES), waves=list(WAVES), noteWords=NOTE_WORDS, waveWords=WAVE_WORDS, tags=list(TAGS),
        loss=loss, gridBases=measured_grid, defaults=defaults,
    )  # fmt: skip

    base_rows = "".join(
        f"<tr><th>{e(r['name'])}</th><td>{e(r['what'])}</td><td>{r['close']} / {r['open']} Hz</td><td>{r['wpm'][0]} / {r['wpm'][1]}</td>"
        f"<td>{r['secs'][0]:.1f} / {r['secs'][1]:.1f} s</td><td>{r['bright']} Hz</td>"
        f"<td>{e(', '.join(r['names']) or 'as written')}{'; misheard ' + e('; '.join(f'{a} as {b}' for a, b in r['wrong'])) if r['wrong'] else ''}</td></tr>"
        for r in rows
    )
    pick_html = "".join(
        f'<div class="pick"><h3>{e(p["rank"])}. {e(p["setting"])}</h3><p>{e(p["why"])}</p>'
        + "".join(
            f'<p class="tag">{"close of part 1" if t.endswith("close") else "opening of part 2"}</p><audio controls preload="none" src="picks/{e(f["file"])}"></audio>'
            f'<p class="num">{f["seconds"]:.1f} s · {f["lufs"]:.1f} LUFS · {f["tp"]:.1f} dBTP · recogniser: {e(f["heard_note"])}</p>'
            for t, f in p["files"].items()
        )
        + "</div>"
        for p in picks
    )
    pace_html = "".join(
        f'<div class="pick"><p class="tag">{e(name.split("__")[0])} · speed {int(name.split("speed")[1][:3]) / 100:.2f}</p>'
        f'<audio controls preload="none" src="pace/{e(name)}"></audio><p class="num">{m["seconds"]:.1f} s · {m["words_per_minute"]} words a minute</p></div>'
        for name, m in sorted(pace.items())
    )
    films = []
    # Lewis first: he is the nearer to round one's favourite
    for sj in sorted(
        (HERE.parent / "renders").glob("R2-spoken-*/*/seam.json"),
        key=lambda q: (not q.parent.parent.name.startswith("R2-spoken-lewis_"), str(q)),
    ):
        m = json.loads(sj.read_text(encoding="utf-8"))
        half = "close of part 1" if sj.parent.name.endswith("close") else "opening of part 2"
        films.append(
            f'<div class="pick"><p class="tag">{e(m.get("voice_setting") or sj.parent.parent.name)} · {half}</p>'
            f'<video controls preload="none" src="../renders/{e(urllib.parse.quote(m["film"]["file"]))}"></video>'
            f'<p class="num">{m["film"]["seconds"]:.1f} s · <code>renders/{e(sj.parent.parent.name)}/{e(sj.parent.name)}/</code></p></div>'
        )
    findings = read("findings.json", {})
    finding_html = "".join(f"<li>{x}</li>" for x in findings.get("page", []))

    page = (HERE / "page.template.html").read_text(encoding="utf-8")
    page = (
        page.replace("/*DATA*/", json.dumps(js_data, ensure_ascii=False))
        .replace("<!--PITCH-->", pitch_svg(rows))
        .replace("<!--BASES-->", base_rows)
        .replace("<!--PICKS-->", pick_html or '<p class="dim">Not made yet.</p>')
        .replace("<!--FILMS-->", "".join(films) or '<p class="dim">Not made yet.</p>')
        .replace("<!--PACE-->", pace_html or '<p class="dim">Not made yet.</p>')
        .replace("<!--FINDINGS-->", finding_html)
        .replace("<!--SLIDER-->", f"{min(slider):.1f} to {max(slider):.1f}" if slider else "not measured")
    )
    (HERE / "index.html").write_text(page, encoding="utf-8")
    print(
        f"index.html: {len(rows)} bases, {len(NOTES) * len(WAVES)} robots each, {len(picks)} picks, grid measured for {len(measured_grid)} bases"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
