#!/usr/bin/env python3
"""
The show's furniture — cover art, cards, thumbnail, clip plate.

    ./tools/show.py --all                    # render the set
    ./tools/show.py cover                    # one asset
    ./tools/show.py titlecard --title "Running our own mail server" --number 1
    ./tools/show.py chapter --title "Why mail at all" --number 2 --out build/x.png
    ./tools/show.py --sheet                  # contact sheet for approval
    ./tools/show.py --list

Same argument as banner.py: composed once and laid out per ratio, drawn through
headless Chrome against the shared theme table, so a colour change moves every
asset at once instead of leaving eight PNGs to drift apart in a folder.

Expressions come from eye.py. Each asset has a default that matches its job —
the standby card dozes, the end card closes, the title card is curious — which
is the whole reason the lids exist. A layout can also be given the eye's axes
directly, as a dict, which is how cards.py animates a card frame by frame
without a second copy of the layout.

A guest's episode wears the guest's own Seymour (AGE-159): the pose or chain
they claimed in the office, which episode.json carries as "seymour". face()
reads it, and every tool that draws the mark for an episode asks it rather
than taking the asset's default; an episode with no claim gets the defaults,
as before.

Cover art is the one with a hard external constraint. Podcast apps draw it at
about 55px in a list, so `--proof` renders it at the sizes that actually matter
and lets you see what survives. Everything else here is checked by eye.
"""

import argparse
import json
import pathlib
import sys

from banner import OUTDIR, ROOT, THEMES, render
from eye import EXPRESSIONS, REST, expr_mark, expr_vars, font_b64, mark_css, mark_svg

# The standing credits. A guest is an argument; the hosts are the show.
HOSTS = "James Hartt & Abrar Mahmood"
EMAIL = "hello@agentsee.work"
SITE = "agentsee.work"


def credits(on=None):
    """The credits line under an episode's title: the show's hosts (tools/show.json), or those of
    them `on` the episode, by the manifest's short names, when one records without the other. A
    guest is never in it, and an episode with none of the hosts on it carries the show's line."""
    people = json.loads((ROOT / "tools" / "show.json").read_text()).get("people", {})
    hosts = [(k, p["name"]) for k, p in people.items() if p.get("role", "host") == "host"]
    there = [name for k, name in hosts if on is None or k in on]
    return " & ".join(there or [name for _, name in hosts]) or HOSTS


# name -> (w, h, basis, expression, note)
#
# `basis` is the height the type scale is derived from, so a 3000px cover and a
# 720p thumbnail get proportionate furniture rather than the same pixel sizes.
ASSETS = {
    "cover": (3000, 3000, 1400, "attentive", "Podcast cover. Square, must read at 55px."),
    "titlecard": (1920, 1080, 620, "curious", "Episode title, top of show."),
    "chapter": (1920, 1080, 620, "curious", "Chapter card, between segments."),
    "seam": (1920, 1080, 620, "attentive", "A seam's words, when it came with no picture of its own."),
    "standby": (1920, 1080, 620, "asleep", "'Starting soon' holding card."),
    "endcard": (1920, 1080, 620, "closed", "Sign-off."),
    "thumbnail": (1280, 720, 520, "sceptical", "YouTube. Read as a small rectangle in a feed."),
    "episodeart": (3000, 3000, 1400, "curious", "Per-episode artwork for the directories. Square, beside the cover."),
    "clip": (1080, 1920, 560, "attentive", "9:16 plate. Two stacked panels, captions below."),
}

# Where the clip plate's zones are, in pixels of the 1080x1920 frame. clips.py
# reads these so the video and the captions land where the plate left room.
CLIP_ZONES = {"head": (0, 200), "band": (200, 1550), "captions": (1550, 1830), "foot": (1830, 1920)}

PAGE = """<!doctype html><meta charset="utf-8"><title>{name}</title>
<style>
@font-face {{
  font-family: 'Newsreader';
  src: url('data:font/woff2;base64,{font}') format('woff2');
  font-weight: 300 700; font-style: normal;
}}
* {{ box-sizing: border-box; margin: 0; }}
html, body {{ width: {w}px; height: {h}px; overflow: hidden; }}
body {{
  background: {paper}; color: {ink};
  font-family: 'Newsreader', Georgia, serif;
  position: relative;
}}
body::before {{
  content: ''; position: absolute; inset: 0;
  background: radial-gradient(ellipse 52% 40% at 50% 6%, {wash}, transparent 72%);
}}
.mark {{ width: var(--mark-w); flex: none;
         filter: drop-shadow(0 0 {glowblur}px {glow}); }}
.wordmark {{ font-weight: 600; letter-spacing: -.022em; line-height: 1; }}
.rule {{ border-top: {rule3}px double {rule}; opacity: .85; }}
.rule.hair {{ border-top: 1px solid {rule}; opacity: .5; }}
.strip {{
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  letter-spacing: .18em; text-transform: uppercase;
  color: {ink_3}; white-space: nowrap;
}}
.strip b {{ color: {signal}; font-weight: 400; }}
.hosts {{ color: {ink_2}; font-weight: 300; letter-spacing: -.01em; }}
{mark_css}
{layout}
</style>
{body}"""


def page(name, theme, w, h, basis, expr, layout, body):
    t = THEMES[theme]
    u = basis / 500
    return PAGE.format(
        name=name,
        font=font_b64(),
        w=w,
        h=h,
        mark_css=mark_css(t),
        layout=layout,
        body=body,
        glowblur=round(34 * u),
        rule3=max(2, round(3 * u)),
        **t,
    )


def _mark(expr, extra=""):
    """An expression by name, or the eye's axes as a dict for one animation
    frame. Both produce the same markup; only where the numbers come from
    differs."""
    if isinstance(expr, dict):
        a = expr
        vars_ = f"--iris-x:{a['ix']:.3f}; --iris-y:{a['iy']:.3f}; --pupil-s:{a['ps']:.4f}; --glint-s:{a['gl']:.3f};"
        svg = mark_svg(a["lt"], a["lb"], a["tilt"], a["hat"])
    else:
        vars_, svg = expr_vars(expr), expr_mark(expr)
    return f'<div class="mark" style="{vars_}{extra}">{svg}</div>'


def _esc(s):
    return (s or "").replace("&", "&amp;").replace("<", "&lt;")


def _titled(title, placeholder):
    """The title's HTML. The directories and the feed take one string, so an
    episode with a subtitle carries it after a colon ("Shortform, begone: a
    lock you can't pick", episode 5); the title card and the episode art set
    the two parts as two lines, the second smaller, instead of breaking
    wherever the wrap happens to fall and leaving an "a" at the end of a
    line. A title without ": " is one line as before."""
    title = title or placeholder
    head, sep, sub = title.partition(": ")
    if not sep or not sub.strip():
        return f'<p class="title">{_esc(title)}</p>'
    return f'<p class="title">{_esc(head)}</p>\n<p class="subtitle">{_esc(sub.strip())}</p>'


def _room(title, per_line, line, room):
    """How much smaller a title is set to leave room for a part's line under it: 1.0 when it fits as it is.

    A card with "Part 1 of 2" on it is a line taller, and a title that filled the card before would push
    the mark off the top and the strip off the foot. So the title's lines are counted, roughly and on the
    generous side, from how many characters a line of it holds (`per_line`: the title's, its subtitle's)
    and how tall a line is (`line`: the same two, the subtitle's gap with it), and the type is scaled to
    the `room` there is. All three are in the layout's units. Smaller type wraps less, so the guess errs
    towards a title that is a little small, not one that is cut."""
    head, sep, sub = (title or "").partition(": ")
    need = -(-len(head) // per_line[0]) * line[0]
    if sep and sub.strip():
        need += -(-len(sub.strip()) // per_line[1]) * line[1] + line[2]
    return min(1.0, room / need) if need else 1.0


# ─────────────────────────────────────────────────────────────────────────────
# Layouts. Each returns (css, html).


def lay_cover(u, expr, **kw):
    """Square. Everything that is not the mark is a bet that the listener is
    looking at it larger than 55px, so there is very little of it."""
    css = f"""
body {{ display: grid; place-items: center; }}
.stack {{ display: flex; flex-direction: column; align-items: center;
          gap: {round(38 * u)}px; position: relative; }}
/* Sized off the 55px proof, not the 3000px render. At list size the mark
   carries it and the wordmark is the first thing to go illegible, so both
   run larger than they would if this were only ever seen full size. */
.mark {{ --mark-w: {round(640 * u)}px; }}
.wordmark {{ font-size: {round(212 * u)}px; }}
.rule {{ width: {round(760 * u)}px; }}
.strip {{ font-size: {round(30 * u)}px; }}
"""
    body = f"""<div class="stack">
  {_mark(expr)}
  <p class="wordmark">AgentSee</p>
  <div class="rule"></div>
  <p class="strip">The agents see the work &nbsp;·&nbsp; <b>a podcast</b></p>
</div>"""
    return css, body


def lay_titlecard(u, expr, title="", hosts=HOSTS, email=EMAIL, number="", part="", **kw):
    """Episode number above the title, the hosts under it, and the two ways
    to reach the show in the strip. The names are on the card because a title
    card is the one frame a clip of the show is guaranteed to carry.

    `part` is the mark of one part of a split recording ("Part 1 of 2",
    eplib.part_mark): a line of its own between the title and the hosts, in
    the signal colour, so it cannot run into the number above the title or
    the names below it however the title wraps."""
    css = f"""
body {{ display: flex; flex-direction: column; justify-content: center;
        padding: {round(120 * u)}px {round(140 * u)}px; }}
.head {{ display: flex; align-items: center; gap: {round(34 * u)}px;
         margin-bottom: {round(46 * u)}px; }}
.mark {{ --mark-w: {round(150 * u)}px; }}
.wordmark {{ font-size: {round(76 * u)}px; }}
.number {{ font-size: {round(24 * u)}px; margin-bottom: {round(18 * u)}px; }}
.title {{ font-size: {round(108 * u)}px; font-weight: 300; line-height: 1.1;
          letter-spacing: -.02em; max-width: 88%; }}
.subtitle {{ font-size: {round(62 * u)}px; font-weight: 300; line-height: 1.15;
             letter-spacing: -.01em; margin-top: {round(16 * u)}px; max-width: 88%; }}
.hosts {{ font-size: {round(44 * u)}px; margin-top: {round(26 * u)}px; }}
.rule {{ width: {round(300 * u)}px; margin: {round(44 * u)}px 0 {round(32 * u)}px; }}
.strip {{ font-size: {round(25 * u)}px; line-height: 1; }}
.strip + .strip {{ margin-top: {round(22 * u)}px; }}
"""
    part_html = ""
    if part:
        # With a part's line the card is a line taller, so the gaps round the head and the rule give some back,
        # and a title longer than two lines (or two and a subtitle's one) is set smaller.
        k = _room(title, (23, 39), (119, 71, 16), 335)
        css += f"""
.part {{ font-size: {round(50 * u)}px; font-weight: 400; line-height: 1.1; letter-spacing: -.01em;
         color: {{signal}}; margin-top: {round(20 * u)}px; }}
.head {{ margin-bottom: {round(32 * u)}px; }}
.rule {{ margin: {round(30 * u)}px 0 {round(26 * u)}px; }}
"""
        if k < 1:
            css += (
                f".title {{ font-size: {round(108 * u * k)}px; }}\n.subtitle {{ font-size: {round(62 * u * k)}px; }}\n"
            )
        part_html = f'<p class="part">{_esc(part)}</p>\n'
    number_html = f'<p class="strip number"><b>Episode {_esc(str(number))}</b></p>' if number != "" else ""
    hosts_html = f'<p class="hosts">{_esc(hosts)}</p>' if hosts else ""
    body = f"""<div class="head">{_mark(expr)}<p class="wordmark">AgentSee</p></div>
{number_html}
{_titled(title, "Episode title goes here")}
{part_html}{hosts_html}
<div class="rule hair"></div>
<p class="strip">Two people building in public</p>
<p class="strip"><b>{SITE}</b> &nbsp;·&nbsp; <b>{email}</b></p>"""
    return css, body


def lay_chapter(u, expr, title="", number="", **kw):
    """Between segments, for the length of the button cue. The mark sits
    small and up; the chapter name is the only thing on the card."""
    css = f"""
body {{ display: grid; place-items: center; }}
.stack {{ display: flex; flex-direction: column; align-items: center;
          gap: {round(30 * u)}px; text-align: center; padding: 0 {round(140 * u)}px; }}
.mark {{ --mark-w: {round(170 * u)}px; margin-bottom: {round(10 * u)}px; }}
.number {{ font-size: {round(24 * u)}px; }}
.title {{ font-size: {round(86 * u)}px; font-weight: 300; line-height: 1.12;
          letter-spacing: -.018em; max-width: 1500px; }}
"""
    number_html = (
        f'<p class="strip number"><b>Chapter {_esc(str(number))}</b></p>'
        if number != ""
        else '<p class="strip number"><b>Chapter</b></p>'
    )
    body = f"""<div class="stack">
  {_mark(expr)}
  {number_html}
  <p class="title">{_esc(title) or "Chapter title goes here"}</p>
</div>"""
    return css, body


def lay_seam(u, expr, title="", speaker="", **kw):
    """What a seam of a split recording shows when it was made as sound alone (seam.py): the mark, whose
    words they are, and the words being said, a caption's worth to a card. The words have two lines' room
    whatever their length, so the mark does not move when one card gives way to the next."""
    css = f"""
body {{ display: grid; place-items: center; }}
.stack {{ display: flex; flex-direction: column; align-items: center;
          gap: {round(30 * u)}px; text-align: center; padding: 0 {round(140 * u)}px; }}
.mark {{ --mark-w: {round(170 * u)}px; margin-bottom: {round(10 * u)}px; }}
.number {{ font-size: {round(24 * u)}px; }}
.title {{ font-size: {round(58 * u)}px; font-weight: 300; line-height: 1.2;
          letter-spacing: -.012em; max-width: 1500px; height: 2.4em; }}
"""
    body = f"""<div class="stack">
  {_mark(expr)}
  <p class="strip number"><b>{_esc(speaker)}</b></p>
  <p class="title">{_esc(title)}</p>
</div>"""
    return css, body


def lay_standby(u, expr, title="Starting soon", **kw):
    css = f"""
body {{ display: grid; place-items: center; }}
.stack {{ display: flex; flex-direction: column; align-items: center;
          gap: {round(40 * u)}px; }}
.mark {{ --mark-w: {round(300 * u)}px; }}
.title {{ font-size: {round(92 * u)}px; font-weight: 300; letter-spacing: -.015em; }}
.strip {{ font-size: {round(26 * u)}px; }}
"""
    body = f"""<div class="stack">
  {_mark(expr)}
  <p class="title">{_esc(title)}</p>
  <p class="strip"><b>{SITE}</b></p>
</div>"""
    return css, body


def lay_endcard(u, expr, title="", email=EMAIL, **kw):
    css = f"""
body {{ display: grid; place-items: center; }}
.stack {{ display: flex; flex-direction: column; align-items: center;
          gap: {round(38 * u)}px; }}
.mark {{ --mark-w: {round(280 * u)}px; }}
.wordmark {{ font-size: {round(96 * u)}px; }}
.rule {{ width: {round(420 * u)}px; }}
.strip {{ font-size: {round(27 * u)}px; line-height: 2; text-align: center; }}
"""
    body = f"""<div class="stack">
  {_mark(expr)}
  <p class="wordmark">AgentSee</p>
  <div class="rule"></div>
  <p class="strip"><b>{SITE}</b><br><b>{email}</b><br>Hove &amp; London</p>
</div>"""
    return css, body


def lay_thumbnail(u, expr, title="", part="", **kw):
    """A feed draws this about 360px wide. Few words, large, high contrast.

    `part` ("Part 1 of 2") sits at the right of the foot, over the site's
    address, in the signal colour and large enough to read at that width. The
    foot is a row of its own under the title, so the two never meet."""
    css = f"""
body {{ display: flex; flex-direction: column; justify-content: space-between;
        padding: {round(72 * u)}px {round(82 * u)}px; }}
.title {{ font-size: {round(118 * u)}px; font-weight: 600; line-height: 1.04;
          letter-spacing: -.028em; max-width: 78%; }}
.foot {{ display: flex; align-items: center; gap: {round(26 * u)}px; }}
.mark {{ --mark-w: {round(132 * u)}px; }}
.wordmark {{ font-size: {round(58 * u)}px; }}
.spacer {{ flex: 1; }}
.strip {{ font-size: {round(24 * u)}px; }}
"""
    site_html = f'<p class="strip"><b>{SITE}</b></p>'
    if part:
        css += f"""
.tail {{ display: flex; flex-direction: column; align-items: flex-end; gap: {round(18 * u)}px; }}
.part {{ font-size: {round(66 * u)}px; font-weight: 600; line-height: 1; letter-spacing: -.02em;
         color: {{signal}}; white-space: nowrap; }}
"""
        site_html = f'<div class="tail"><p class="part">{_esc(part)}</p>{site_html}</div>'
    body = f"""<p class="title">{_esc(title) or "Three words max"}</p>
<div class="foot">
  {_mark(expr)}
  <p class="wordmark">AgentSee</p>
  <div class="spacer"></div>
  {site_html}
</div>"""
    return css, body


def lay_clip(u, expr, title="", email=EMAIL, **kw):
    """Background plate for a vertical clip.

    The band is 4:5, not 16:9: two hosts stacked, each a 1080x675 crop of a
    720p camera, fill it exactly with no upscaling — which is what AGE-58
    asked for when it said compose rather than crop. Captions take the zone
    below the band. Both zones are left empty on purpose; anything drawn
    there is something the video has to cover. The zones are published as
    CLIP_ZONES so clips.py lands things where the plate left room.
    """
    z = CLIP_ZONES
    css = f"""
body {{ display: flex; flex-direction: column; align-items: center; }}
.top {{ height: {z["head"][1]}px; display: flex; align-items: center;
        justify-content: center; gap: {round(22 * u)}px; }}
.mark {{ --mark-w: {round(118 * u)}px; }}
.wordmark {{ font-size: {round(54 * u)}px; }}
/* paper_2 against paper is nearly invisible in noir, which is right for the
   plate and useless as a guide. The hairlines mark where the panels land. */
.band {{ width: 100%; height: {z["band"][1] - z["band"][0]}px; background: {{paper_2}};
         border-top: 1px solid {{hair}}; border-bottom: 1px solid {{hair}}; }}
.captions {{ height: {z["captions"][1] - z["captions"][0]}px; }}
.foot {{ flex: 1; display: flex; align-items: center; justify-content: center; }}
.strip {{ font-size: {round(22 * u)}px; }}
"""
    body = f"""<div class="top">{_mark(expr)}<p class="wordmark">AgentSee</p></div>
<div class="band"></div>
<div class="captions"></div>
<div class="foot"><p class="strip"><b>{SITE}</b> &nbsp;·&nbsp; <b>{email}</b></p></div>"""
    return css, body


def lay_episodeart(u, expr, title="", number="", part="", **kw):
    """Per-episode artwork, for the directories that show one beside the
    cover in an episode list. The cover's mark and wordmark, smaller, then
    the episode number and the title; the title is the point of it, so it
    takes the room.

    `part` ("Part 1 of 2") is the last line, under the title and any
    subtitle, heavier than the title and in the signal colour: an app draws
    this art small, and the number's strip is the first thing to go."""
    css = f"""
body {{ display: grid; place-items: center; }}
.stack {{ display: flex; flex-direction: column; align-items: center; text-align: center;
          gap: {round(28 * u)}px; padding: 0 {round(110 * u)}px; position: relative; width: 100%; }}
.mark {{ --mark-w: {round(300 * u)}px; }}
.wordmark {{ font-size: {round(100 * u)}px; }}
.rule {{ width: {round(520 * u)}px; margin: {round(8 * u)}px 0; }}
.number {{ font-size: {round(30 * u)}px; }}
.title {{ font-size: {round(100 * u)}px; font-weight: 300; line-height: 1.1;
          letter-spacing: -.02em; max-width: 94%; }}
.subtitle {{ font-size: {round(60 * u)}px; font-weight: 300; line-height: 1.15;
             letter-spacing: -.01em; max-width: 94%; margin-top: {round(-10 * u)}px; }}
"""
    part_html = ""
    if part:
        k = _room(title, (19, 33), (110, 69, 18), 360)  # three lines of title, or two and a subtitle's one
        css += f"""
.part {{ font-size: {round(84 * u)}px; font-weight: 600; line-height: 1; letter-spacing: -.02em;
         color: {{signal}}; margin-top: {round(10 * u)}px; }}
"""
        if k < 1:
            css += (
                f".title {{ font-size: {round(100 * u * k)}px; }}\n.subtitle {{ font-size: {round(60 * u * k)}px; }}\n"
            )
        part_html = f'\n  <p class="part">{_esc(part)}</p>'
    number_html = f'<p class="strip number"><b>Episode {_esc(str(number))}</b></p>' if number != "" else ""
    body = f"""<div class="stack">
  {_mark(expr)}
  <p class="wordmark">AgentSee</p>
  <div class="rule"></div>
  {number_html}
  {_titled(title, "Episode title goes here")}{part_html}
</div>"""
    return css, body


LAYOUTS = {
    "cover": lay_cover,
    "titlecard": lay_titlecard,
    "chapter": lay_chapter,
    "seam": lay_seam,
    "standby": lay_standby,
    "endcard": lay_endcard,
    "thumbnail": lay_thumbnail,
    "clip": lay_clip,
    "episodeart": lay_episodeart,
}


# --title is an episode's title, so it belongs only on the assets that carry
# one. Routing it everywhere put "Running our own mail server" on the card that
# should have said "Starting soon".
TITLED = {"titlecard", "thumbnail", "chapter", "seam", "episodeart"}


def build(name, theme, title="", expr=None, **fields):
    """The page for one asset. `expr` is an expression name or an axes dict;
    `fields` are the per-episode words (hosts, email, number, and the mark
    of a part of a split recording) a layout may take, and are ignored by
    the ones that do not."""
    w, h, basis, default_expr, _ = ASSETS[name]
    kw = {"title": title} if name in TITLED else {}
    kw.update({k: v for k, v in fields.items() if v is not None})
    css, body = LAYOUTS[name](basis / 500, expr or default_expr, **kw)
    for k in ("paper_2", "hair", "signal"):
        css = css.replace("{" + k + "}", THEMES[theme][k])
    return page(name, theme, w, h, basis, expr or default_expr, css, body), w, h


def face(cfg, warn=None):
    """The guest's Seymour for an episode, from episode.json's "seymour"
    ({"kind": "pose"|"chain", "name"}); None when the episode has none, which
    is every episode of the hosts' own.

    Returns the kind and the name as claimed, the chain's name when it is a
    chain, and `pose`: what a still draws, which is the pose itself or the
    chain's last step (a name, or the eye's axes when that step has none). A
    name the tables do not have is not drawn: the episode renders as the
    show's, and `warn` is told, so a claim on a pose that was renamed is seen
    rather than guessed at."""
    s = (cfg or {}).get("seymour") or {}
    kind, name = s.get("kind"), s.get("name")
    if not kind and not name:
        return None
    if kind == "pose" and name in EXPRESSIONS:
        return {"kind": "pose", "name": name, "pose": name, "chain": None, "owner": s.get("owner")}
    if kind == "chain":
        from eyeanim import CHAINS

        if name in CHAINS:
            last = CHAINS[name]["seq"][-1]
            pose = last if isinstance(last, str) else {**REST, **last}
            return {"kind": "chain", "name": name, "pose": pose, "chain": name, "owner": s.get("owner")}
    if warn:
        warn(f'episode.json "seymour" names the {kind} {name!r}, which tools/eye.py and eyeanim.py do not have')
    return None


def face_key(f):
    """A face as a word, for the records that say what a card or the art was drawn with."""
    return f"{f['kind']}:{f['name']}" if f else None


def proof(cover_path, theme):
    """Cover art at the sizes a podcast app actually draws it. A cover that
    works at 3000px and dies at 55px is the normal failure, and the only way
    to know is to look at 55px."""
    from PIL import Image

    t = THEMES[theme]
    src = Image.open(cover_path).convert("RGB")
    sizes = [55, 120, 300, 600]
    pad, gap = 60, 50
    w = pad * 2 + sum(sizes) + gap * (len(sizes) - 1)
    h = pad * 2 + max(sizes)
    sheet = Image.new("RGB", (w, h), t["paper_2"])
    x = pad
    for s in sizes:
        sheet.paste(src.resize((s, s), Image.LANCZOS), (x, pad + (max(sizes) - s) // 2))
        x += s + gap
    out = cover_path.parent / f"{cover_path.stem}-proof.png"
    sheet.save(out)
    return out, sizes


def sheet(theme, title):
    """Everything at once, scaled to a common width. Assets get approved as a
    set or not at all — one at a time you lose track of whether they look like
    each other."""
    from PIL import Image

    t = THEMES[theme]
    cell, pad, gap = 520, 54, 44
    imgs = []
    for name in ASSETS:
        p = OUTDIR / f"show-{name}{'' if theme == 'noir' else '-newsprint'}.png"
        if not p.exists():
            continue
        im = Image.open(p).convert("RGB")
        im.thumbnail((cell, cell), Image.LANCZOS)
        imgs.append((name, im))
    cols = 3
    rows = (len(imgs) + cols - 1) // cols
    cw = cell + gap
    ch = cell + gap + 30
    out_im = Image.new("RGB", (pad * 2 + cols * cw - gap, pad * 2 + rows * ch - gap), t["paper_2"])
    for i, (name, im) in enumerate(imgs):
        cx = pad + (i % cols) * cw + (cell - im.width) // 2
        cy = pad + (i // cols) * ch + (cell - im.height) // 2
        out_im.paste(im, (cx, cy))
    out = OUTDIR / f"show-contact{'' if theme == 'noir' else '-newsprint'}.png"
    out_im.save(out)
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("asset", nargs="?", choices=sorted(ASSETS))
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--sheet", action="store_true", help="contact sheet of what is rendered")
    ap.add_argument("--proof", action="store_true", help="cover art at podcast-app sizes")
    ap.add_argument("--title", default="", help="text for titlecard / thumbnail / chapter")
    ap.add_argument("--number", default="", help="episode or chapter number")
    ap.add_argument("--part", default=None, help='the mark of a part of a split recording, "Part 1 of 2"')
    ap.add_argument("--hosts", default=None, help=f'credits line (default "{HOSTS}")')
    ap.add_argument("--email", default=None, help=f"contact address (default {EMAIL})")
    ap.add_argument("--expression", choices=sorted(EXPRESSIONS))
    ap.add_argument("--newsprint", action="store_true", help="light theme (default is noir)")
    ap.add_argument("--out", help="write one asset here instead of public/assets/brand/")
    ap.add_argument("--list", action="store_true")
    a = ap.parse_args()

    if a.list or not (a.asset or a.all or a.sheet):
        for k, (w, h, _b, e, note) in ASSETS.items():
            print(f"  {k:<10} {w}x{h:<5} {e:<11} {note}")
        return 0

    theme = "newsprint" if a.newsprint else "noir"
    suffix = "" if theme == "noir" else "-newsprint"
    fields = {"hosts": a.hosts, "email": a.email, "number": a.number or None, "part": a.part}
    if a.out and (a.all or not a.asset):
        sys.exit("--out takes exactly one asset")
    OUTDIR.mkdir(parents=True, exist_ok=True)

    names = list(ASSETS) if a.all else ([a.asset] if a.asset else [])
    for name in names:
        html, w, h = build(name, theme, a.title, a.expression, **fields)
        out = pathlib.Path(a.out) if a.out else OUTDIR / f"show-{name}{suffix}.png"
        out.parent.mkdir(parents=True, exist_ok=True)
        render(html, out, w, h)
        rel = out.relative_to(ROOT) if out.is_relative_to(ROOT) else out
        print(f"{rel}  {w}x{h}  {out.stat().st_size:,} bytes")
        if a.proof and name == "cover":
            p, sizes = proof(out, theme)
            print(f"  proof {p.relative_to(ROOT)}  at {', '.join(str(s) for s in sizes)}px")

    if a.sheet:
        print(f"{sheet(theme, a.title).relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
