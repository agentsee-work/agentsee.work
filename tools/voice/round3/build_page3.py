#!/usr/bin/env python3
"""Writes round3/index.html (AGE-173): round two's mixer, loaded with round three's voices and with two
more notes for the robot. Opened from file:// with no network; the layers of each voice are separate
time-aligned files (page-data/*.js, made by make_stems3.py).

    ../../venv-voice/bin/python build_page3.py

Reads page_bases.json (which voices, in what order, and which round-two voice each is set against),
candidates.json (their measurements), stems.json, sweep.json, picks/picks.json, defaults.json and
findings.json."""

import html
import json
import sys

import r3lib  # noqa: F401  (first: it repoints round two's library at this folder)
from build_page import loss_table
from r3lib import HERE, NOTE_WORDS, NOTES, ORIGINALS, TAGS, WAVES

WAVE_WORDS = {
    "saw": "saw: bright buzz, the classic vocoder",
    "pulse": "pulse: hollower, reedier",
    "soft": "soft: rounder and darker",
    "phase": "phase: round one's robot (42, 45), retuned",
}
AIM = (145, 175)


def e(x):
    return html.escape(str(x), quote=True)


def read(name, default=None):
    p = HERE / name
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else default


def pitch_svg(rows):
    """Where each voice's pitch sits, as a strip: 75 to 225 Hz."""
    lo, hi, w, rowh = 75, 225, 760, 22
    x = lambda hz: 230 + (min(max(hz, lo), hi) - lo) / (hi - lo) * (w - 240)  # noqa: E731
    h = 40 + rowh * len(rows)
    out = [f'<svg viewBox="0 0 {w} {h}" role="img" aria-label="Median pitch of each voice" class="pitch">']
    out.append(
        f'<rect x="{x(AIM[0]):.0f}" y="18" width="{x(AIM[1]) - x(AIM[0]):.0f}" height="{h - 24}" class="between"/>'
    )
    for hz in (80, 100, 120, 140, 160, 180, 200, 220):
        out.append(
            f'<line x1="{x(hz):.0f}" y1="18" x2="{x(hz):.0f}" y2="{h - 6}" class="grid"/><text x="{x(hz):.0f}" y="12" class="tick">{hz} Hz</text>'
        )
    for i, r in enumerate(rows):
        y = 34 + i * rowh
        out.append(f'<text x="222" y="{y + 4}" class="name">{e(r["name"])}</text>')
        out.append(f'<line x1="{x(r["f0"][0]):.1f}" y1="{y}" x2="{x(r["f0"][1]):.1f}" y2="{y}" class="span"/>')
        out.append(
            f'<circle cx="{x(r["f0"][0]):.1f}" cy="{y}" r="4.5" class="dot"/><circle cx="{x(r["f0"][1]):.1f}" cy="{y}" r="4.5" class="dot open"/>'
        )
    out.append("</svg>")
    return "".join(out)


def wrong_words(h):
    def one(who):
        w = [f"{a} as “{b or 'nothing'}”" for t in TAGS for a, b in h[t].get(f"words_wrong_{who}", [])]
        return ", ".join(w) if w else "none"

    return f"{one('forgiving')}; {one('strict')}"


def main():
    bases = read("page_bases.json")
    cand = read("candidates.json")
    stems = read("stems.json", {})
    sweep = read("sweep.json", {})
    picks = read("picks/picks.json", [])
    defaults = read("defaults.json")
    by_name = {c["name"]: c for c in cand["candidates"]}
    by_name.update(cand["round_two_originals"])
    names = [b["name"] for b in bases]

    rows = []
    for b in bases:
        c = by_name.get(b["name"])
        if c is None:
            sys.exit(f"{b['name']} has not been measured")
        if not all((HERE / "page-data" / f"{b['name']}__{t}.js").exists() for t in TAGS):
            sys.exit(f"{b['name']} has no layers: run make_stems3.py")
        h = c["halves"]
        rows.append(dict(
            name=b["name"], what=b["what"], ref=b["ref"], same=b["ref"] == c.get("of"), h=h,
            f0=[h[t]["f0_hz"] for t in TAGS], sd=[h[t]["f0_sd_st"] for t in TAGS], dF=[h[t]["dF"] for t in TAGS],
            between=[h[t]["between"] for t in TAGS], secs=[h[t]["seconds"] for t in TAGS], wpm=[h[t]["words_per_minute"] for t in TAGS],
        ))  # fmt: skip
        assert b["ref"] in ORIGINALS and b["ref"] in names
    loss = loss_table(sweep, names)
    slider = [
        v for k, rec in stems.items() if k.split("/")[0] in names for row in rec["slider_lufs"].values() for v in row
    ]
    swept = sorted(
        {(rec["setting"]["note"], rec["setting"]["wave"]) for rec in sweep.values() if rec["setting"]["wet"] > 0}
    )
    wets = sorted({rec["setting"]["wet"] for rec in sweep.values() if rec["setting"]["wet"] > 0})
    swept_words = (
        f"{len(loss)} of the {len(names)} voices, with the robots " + ", ".join(f"{n} {w}" for n, w in swept) + ", at wet " + ", ".join(f"{w:g}" for w in wets)
        if swept else "none of these voices has been through the recognisers along the slider yet"
    )  # fmt: skip

    js_data = dict(
        bases=[dict(name=r["name"], what=r["what"], ref=r["ref"], same=r["same"], pitch=r["f0"], between=r["between"], wpm=r["wpm"]) for r in rows],
        notes=list(NOTES), waves=list(WAVES), noteWords=NOTE_WORDS, waveWords=WAVE_WORDS, tags=list(TAGS),
        loss=loss, gridBases=[], defaults=defaults,
    )  # fmt: skip
    base_rows = "".join(
        f"<tr><th>{e(r['name'])}</th><td>{e(r['what'])}</td><td>{r['f0'][0]} / {r['f0'][1]} Hz</td><td>{r['sd'][0]} / {r['sd'][1]} st</td>"
        f"<td>{r['dF'][0]} / {r['dF'][1]} Hz</td><td>{r['between'][0]:.2f} / {r['between'][1]:.2f}</td>"
        f"<td>{r['secs'][0]:.1f} / {r['secs'][1]:.1f} s</td><td>{r['wpm'][0]} / {r['wpm'][1]}</td><td>{e(wrong_words(r['h']))}</td></tr>"
        for r in rows
    )
    a = cand["anchors"]
    anchors = "; ".join(
        f"in the {'close' if t.endswith('close') else 'opening'} the men's spacing measured {a[t]['men']['dF']} Hz at {a[t]['men']['f0_hz']} Hz pitch "
        f"and the women's {a[t]['women']['dF']} Hz at {a[t]['women']['f0_hz']} Hz"
        for t in TAGS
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
    findings = read("findings.json", {})
    page = (HERE / "page.template.html").read_text(encoding="utf-8")
    page = (
        page.replace("/*DATA*/", json.dumps(js_data, ensure_ascii=False))
        .replace("<!--PITCH-->", pitch_svg(rows))
        .replace("<!--BASES-->", base_rows)
        .replace("<!--ANCHORS-->", e(anchors))
        .replace("<!--SWEPT-->", e(swept_words))
        .replace("<!--PICKS-->", pick_html or '<p class="dim">Not made yet.</p>')
        .replace("<!--FINDINGS-->", "".join(f"<li>{x}</li>" for x in findings.get("page", [])))
        .replace("<!--SLIDER-->", f"{min(slider):.1f} to {max(slider):.1f}" if slider else "not measured")
    )
    (HERE / "index.html").write_text(page, encoding="utf-8")
    print(
        f"index.html: {len(rows)} voices, {len(NOTES) * len(WAVES)} robots each, {len(picks)} picks, slider marks for {len(loss)} voices"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
