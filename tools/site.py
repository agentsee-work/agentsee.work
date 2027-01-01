#!/usr/bin/env python3
"""
The podcast on the site: the feed, the show page, and a page per episode.

    ./tools/site.py                       # every staged episode whose day has come
    ./tools/site.py --as-of 2026-10-27    # what the site will say on that day

Reads build/episodes/*/out/release.json and takes an episode only once
out/staged.json says its files are on the media host AND its release date
(from `episode.py approve --release`) has arrived, London time. A staged
episode whose day is still to come is named on the show page with its date
and is otherwise absent: no page, no feed item, until a run on or after the
day puts it there. Going live is therefore: run this, commit, push. Writes:

  public/podcast/feed.xml           RSS 2.0 with the itunes and podcast namespaces
  public/podcast/index.html         the show: what it is, how to listen, the episodes
  public/podcast/<slug>/index.html  the episode: player, chapters, notes, people, transcript
  public/podcast/<slug>/art.jpg     the 1400 px episode art, from here so img-src stays 'self'
  public/assets/seymour-claims.js   whose each claimed pose and chain of Seymour's is, for /seymour/
  public/sitemap.xml                the block between its podcast markers

The masthead, the classifieds and the footer are lifted from public/index.html
when this runs, so the mark and the ads have one copy. The pages keep the
site's rules: first-party only, no cookies, usable without JavaScript. The one
script, assets/player.js, makes a chapter or transcript link seek the player;
without it the link is a time.

A guest of the show holds one of Seymour's poses or chains (AGE-159). The
engine keeps who holds what and mirrors it to the archive; `episode.py
claims` (and `notes`, and `approve`) brings that to build/seymour/claims.json,
and this script puts each name on its pad on /seymour/, linked to the guest's
episode, and the guest's Seymour beside them on their episode's page, moving
(assets/seymour-face.js; without script it holds the pose). A guest is named
only once their episode is out. Without that file the claims are the ones
each episode was rendered with (release.json). A claim made or swapped after
an episode is staged therefore needs `episode.py claims` and a run of this
to show.

One recording may go out as several episodes (AGE-164): each part is an
episode like any other here, listed in release order with whatever came out
between the parts between them, and its title already carries "(Part 1 of
2)" (release.json). What this script adds is what each part says of the
others, on its page and in its feed item, and it works that out afresh on
every run from the episodes staged at that moment: a part that is out is
linked, one that is staged with a day still to come is named with its day,
and one that is not staged yet "is coming". The parts of one recording are
found by the split they name (release.json "split": "of"), never by their
numbers, which need not be next to each other. So a first part's page and
feed item gain the next part's day, and then its link, at the next run
after each exists; a run on the morning the next part goes out is enough.

Every date is the episode's release date (`episode.py approve --release`),
at 06:00 London time in the feed. Output is deterministic: a re-run with
nothing changed writes nothing new.

Commit what it writes. The site deploys from the repository on push to main.
"""

import argparse
import datetime as dt
import email.utils
import html
import json
import pathlib
import re
import shutil
import sys
import urllib.error
import urllib.request
from zoneinfo import ZoneInfo

ROOT = pathlib.Path(__file__).resolve().parent.parent
PUBLIC = ROOT / "public"
EPISODES = ROOT / "build" / "episodes"
SHOW = ROOT / "tools" / "show.json"
LONDON = ZoneInfo("Europe/London")
COVER = "/assets/brand/show-cover.png"  # 3000 px square; Apple wants 1400 to 3000
SEYMOUR_DATA = PUBLIC / "assets" / "seymour-data.js"  # the poses and chains, as tools/eyeanim.py --export writes them
SEYMOUR_CLAIMS = PUBLIC / "assets" / "seymour-claims.js"  # whose each claimed one is, written here
BOARD = ROOT / "build" / "seymour" / "claims.json"  # the engine's board, as `episode.py claims` brought it


def esc(s):
    return html.escape(str(s), quote=True)


def clock(t):
    t = int(round(t))
    h, m, s = t // 3600, t % 3600 // 60, t % 60
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


def spoken(seconds):
    m, s = int(seconds) // 60, int(seconds) % 60
    return f"{m} min {s} s" if m else f"{s} s"


def long_date(iso):
    d = dt.date.fromisoformat(iso)
    return f"{d.day} {d.strftime('%B %Y')}"


def day_date(iso):
    d = dt.date.fromisoformat(iso)
    return f"{d.strftime('%A')} {d.day} {d.strftime('%B %Y')}"


def rfc2822(iso):
    d = dt.datetime.combine(dt.date.fromisoformat(iso), dt.time(6, 0), tzinfo=LONDON)
    return email.utils.format_datetime(d)


def iso_duration(seconds):
    t = int(round(seconds))
    h, m, s = t // 3600, t % 3600 // 60, t % 60
    return "PT" + (f"{h}H" if h else "") + (f"{m}M" if m else "") + f"{s}S"


def cdata(s):
    return "<![CDATA[" + s.replace("]]>", "]]]]><![CDATA[>") + "]]>"


def load(p):
    with open(p, encoding="utf-8") as f:
        return json.load(f)


def write(p, text):
    """Write only on change, so a no-op run leaves mtimes and git alone."""
    p.parent.mkdir(parents=True, exist_ok=True)
    if p.exists() and p.read_text(encoding="utf-8") == text:
        return False
    p.write_text(text, encoding="utf-8")
    return True


# ─── what is on the site already ─────────────────────────────────────────────
# The nameplate of the lifted masthead becomes a link home: its opening and
# closing lines, as they are written in public/index.html.
NAMEPLATE = ('  <div class="nameplate">\n', '  <p class="wordmark">AgentSee</p>\n  </div>\n')
HOME_NAMEPLATE = (
    '  <a class="nameplate home" href="/" aria-label="AgentSee, the front page">\n',
    '  <p class="wordmark">AgentSee</p>\n  </a>\n',
)


def lifted():
    """The masthead, the classifieds and the footer, from the front page; the
    masthead's nameplate made a link home, since no page written here is the
    front."""
    s = (PUBLIC / "index.html").read_text(encoding="utf-8")
    parts = {}
    for key, pat in (
        ("masthead", r'<header class="masthead">.*?</header>'),
        ("ads", r'<div class="classifieds">.*?</div>'),
        ("footer", r"<footer>.*?</footer>"),
    ):
        m = re.search(pat, s, re.S)
        if not m:
            sys.exit(f"error: public/index.html has no {key} to lift")
        parts[key] = m.group(0)
    # Every page this script writes is a page other than the front, where the
    # nameplate is a link home.
    for old in NAMEPLATE:
        if parts["masthead"].count(old) != 1:
            sys.exit("error: the masthead in public/index.html has no nameplate to make a link of")
    for old, new in zip(NAMEPLATE, HOME_NAMEPLATE):
        parts["masthead"] = parts["masthead"].replace(old, new, 1)
    return parts


def footer_for(parts, label, dated):
    f = parts["footer"]
    f = re.sub(r"<span>AgentSee &middot; Issue No\.&nbsp;\d+</span>", f"<span>{label}</span>", f, count=1)
    f = re.sub(r'<span id="colophon-date">.*?</span>', f"<span>{dated}</span>", f, count=1)
    return f


def portrait(name):
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    return f"/assets/{slug}.jpg" if (PUBLIC / "assets" / f"{slug}.jpg").exists() else None


# ─── Seymour ─────────────────────────────────────────────────────────────────
# The show's eye as markup, for a page that shows one of his poses small: the
# guest's on their episode's page here, and the board a guest claims from on
# the engine (engine/seymour.py, which loads this file as pages.py does). The
# numbers come from the export, the drawing is tools/eye.py's mark_svg and
# lid_paths, ported as public/assets/seymour.js ports them; this file stays
# standard-library only, because the engine imports it.
_seymour = {}


def seymour_data():
    """The export, parsed: axes, rest, lid, reserved, and the poses and chains by name, in the tables' order."""
    mtime = SEYMOUR_DATA.stat().st_mtime
    if _seymour.get("mtime") != mtime:
        text = SEYMOUR_DATA.read_text(encoding="utf-8")
        doc = json.loads(text[text.index("{") : text.rindex("}") + 1])
        doc["pose"] = {x["name"]: x for x in doc["poses"]}
        doc["chain"] = {x["name"]: x for x in doc["chains"]}
        doc.setdefault("reserved", {"pose": [], "chain": []})
        _seymour.update(mtime=mtime, doc=doc)
    return _seymour["doc"]


def seymour_axes(kind, name):
    """The eight numbers a still of this pose or chain shows: the pose's own, or the chain's last step's."""
    doc = seymour_data()
    step = name if kind == "pose" else doc["chain"][name]["seq"][-1]
    src = doc["pose"][step] if isinstance(step, str) else step
    return {k: float(src.get(k, doc["rest"][k])) for k in doc["axes"]}


def seymour_svg(a, uid, label="Seymour, the AgentSee eye"):
    """The mark at the eight numbers `a`. `uid` makes the clip path's id this drawing's own, since a page
    carries several and the masthead's besides.

    The pose is written as SVG attributes (a transform on the hat, the iris, the pupil and the glints, an
    opacity on each lid's margin), not as the custom properties tools/eye.py's stylesheet reads: the site and
    the engine both serve `style-src 'self'`, which refuses a style attribute. assets/seymour-face.js sets the
    same attributes when it moves him."""
    lid = seymour_data()["lid"]
    span = lid["shut"] - lid["open"]
    ty, by, t = lid["open"] + span * a["lt"], lid["shut"] - span * a["lb"], a["tilt"] * span * 0.42
    top = f"M44 142C72 {ty - t:.2f} 168 {ty + t:.2f} 196 142"
    bot = f"M44 142C72 {by - t * 0.5:.2f} 168 {by + t * 0.5:.2f} 196 142"

    def about(cx, cy, k):  # a scale about a point, as one transform
        return f"translate({cx} {cy}) scale({k:.4f}) translate({-cx} {-cy})"

    def edge(travel):  # the margin fades in over the first sliver of travel (tools/eye.py, mark_css)
        return f"{min(1.0, max(0.0, travel * 40)):.3f}"

    return (
        f'<svg viewBox="0 0 240 210" role="img" aria-label="{esc(label)}">'
        f'<defs><clipPath id="sey-{uid}"><path d="M44 142C72 104 168 104 196 142C168 178 72 178 44 142Z"/></clipPath></defs>'
        f'<g class="hat" transform="rotate({a["hat"]:.3f} 120 100)">'
        '<path class="hat-crown" d="M70 96C68 58 74 36 92 34C100 44 140 44 148 34C166 36 172 58 170 96Z"/>'
        '<path class="hat-band" d="M69 62C100 69 140 69 171 62L170 90L70 90Z"/>'
        '<path class="hat-buckle" d="M78 64L89 65.8L88.4 88L77.6 88Z"/>'
        '<ellipse class="hat-brim" cx="120" cy="96" rx="97" ry="13.5"/></g>'
        '<g class="eye"><path class="sclera" d="M44 142C72 104 168 104 196 142C168 178 72 178 44 142Z"/>'
        f'<g clip-path="url(#sey-{uid})"><g class="iris" transform="translate({a["ix"]:.3f} {a["iy"]:.3f})">'
        '<circle class="iris-outer" cx="120" cy="142" r="31"/><circle class="iris-inner" cx="120" cy="142" r="22"/>'
        f'<circle class="pupil" cx="120" cy="142" r="13.5" transform="{about(120, 142, a["ps"])}"/>'
        f'<circle class="glint" cx="109" cy="131" r="6" transform="{about(109, 131, a["gl"])}"/>'
        f'<circle class="glint sm" cx="132" cy="152" r="2.6" transform="{about(132, 152, a["gl"])}"/></g>'
        f'<g class="lid lid-top"><path class="lid-fill" d="{top} L196 -60 L44 -60 Z"/>'
        f'<path class="lid-edge" vector-effect="non-scaling-stroke" opacity="{edge(a["lt"])}" d="{top}"/></g>'
        f'<g class="lid lid-bottom"><path class="lid-fill" d="{bot} L196 340 L44 340 Z"/>'
        f'<path class="lid-edge" vector-effect="non-scaling-stroke" opacity="{edge(a["lb"])}" d="{bot}"/></g></g>'
        '<path class="eye-outline" vector-effect="non-scaling-stroke" '
        'd="M44 142C72 104 168 104 196 142C168 178 72 178 44 142Z"/></g></svg>'
    )


def seymour_face(kind, name, uid, tag="span", attrs=""):
    """One of his poses or chains as an element assets/seymour-face.js plays: drawn here at the pose (a chain
    at its last step), so without script it is a picture of it. assets/seymour-face.css dresses it."""
    return (
        f'<{tag} class="seyface" data-seymour="{esc(kind)}:{esc(name)}"{attrs}>'
        f"{seymour_svg(seymour_axes(kind, name), uid, f'Seymour, {name}')}</{tag}>"
    )


def seymour_claims(eps):
    """Whose each claimed pose and chain is, for the site: {"pose": {name: entry}, "chain": {...}}, an entry
    being the owner's name, where their name links to, a word for that, and for a guest their id.

    The engine's board says who holds what today, when the workstation has it (BOARD); a host's is named, and
    a guest's once an episode of theirs is on the site, with that episode as the link. Without the board it is
    what each episode was drawn with (release.json), the latest episode of a guest winning."""
    doc = seymour_data()
    out = {"pose": {}, "chain": {}}
    of_guest = {}  # guest id → the latest episode on the site that names them
    for r, _, d in eps:
        for gid in load(d / "episode.json").get("guests") or []:
            of_guest[gid] = r["episode"]

    def entry(owner, ep=None, gid=None):
        if ep:
            e = {"owner": owner, "href": f"/podcast/{ep['slug']}/", "what": f"Episode {int(ep['number'])}"}
        else:
            e = {"owner": owner, "href": "/podcast/#people", "what": "Host"}
        if gid:
            e["guest"] = gid
        return e

    if BOARD.exists():
        hosts = [p["name"] for p in load(SHOW)["people"].values()]
        for cl in load(BOARD).get("claims") or []:
            kind, name = cl.get("kind"), cl.get("name")
            if kind not in out or name not in doc[kind]:
                continue
            if cl.get("host"):
                full = next((h for h in hosts if h.lower().startswith(str(cl["host"]).lower())), cl["host"])
                out[kind][name] = entry(full)
            elif cl.get("guest") in of_guest:
                out[kind][name] = entry(cl.get("owner") or "A guest", of_guest[cl["guest"]], cl["guest"])
        return out
    latest = {}  # guest id → (kind, name, entry), later episodes replacing earlier ones
    for r, _, _ in eps:
        sy = r["episode"].get("seymour") or {}
        owner = sy.get("owner") or {}
        if sy.get("kind") in out and sy.get("name") in doc[sy["kind"]] and owner.get("id"):
            latest[owner["id"]] = (
                sy["kind"],
                sy["name"],
                entry(owner.get("name") or "A guest", r["episode"], owner["id"]),
            )
    for kind, name, e in latest.values():
        out[kind][name] = e
    return out


def claims_js(claims):
    return (
        "// Written by tools/site.py: whose each claimed pose and chain is (AGE-159). Do not edit this.\n"
        "window.SEYMOUR_CLAIMS = " + json.dumps(claims, ensure_ascii=False, sort_keys=True, indent=1) + ";\n"
    )


def face_of(r, d, claims):
    """The Seymour to show on an episode's page: {guest's name: (kind, name)}. What the guest holds today when
    the claims know them, else what the episode was drawn with."""
    sy = r["episode"].get("seymour") or {}
    owner = sy.get("owner") or {}
    names = {}
    doc = seymour_data()
    if sy.get("kind") in ("pose", "chain") and sy.get("name") in doc[sy["kind"]] and owner.get("name"):
        names[owner["name"]] = (sy["kind"], sy["name"])
    gids = load(d / "episode.json").get("guests") or []
    for kind in ("pose", "chain"):
        for name, e in claims[kind].items():
            if e.get("guest") in gids:
                names[e["owner"]] = (kind, name)
                if owner.get("id") == e["guest"] and owner.get("name") != e["owner"]:
                    names.pop(owner.get("name"), None)
    return names


# ─── the episodes ────────────────────────────────────────────────────────────
def episodes(as_of):
    out = []
    for d in sorted(EPISODES.iterdir()) if EPISODES.exists() else []:
        rel, st = d / "out" / "release.json", d / "out" / "staged.json"
        if not rel.exists():
            continue
        if not st.exists():
            print(f"  {d.name}: not staged, left out")
            continue
        r, s = load(rel), load(st)
        stale = [k for k, v in s["media"].items() if k in r["files"] and r["files"][k]["sha256"] != v["sha256"]]
        if stale:
            print(
                f"  {d.name}: the media host has older files than the release "
                f"({', '.join(stale)}): stage again. Left out"
            )
            continue
        missing = [
            k
            for k in ("episode.mp3", "episode-art.jpg", "transcript.vtt", "transcript.json", "chapters.json")
            if k not in s["media"]
        ]
        if missing:
            print(f"  {d.name}: not on the media host: {', '.join(missing)}. Left out")
            continue
        if s.get("media_by") == "engine" and not on_media_host(s["media"]["episode.mp3"]["url"]):
            print(
                f"  {d.name}: staged to the archive, and its files are not on the media host yet: a host "
                "publishes them on the engine's Episodes screen. Left out"
            )
            continue
        out.append((r, s, d))
    out.sort(key=lambda x: (x[0]["episode"]["release"], int(x[0]["episode"]["number"])))
    due = [e for e in out if e[0]["episode"]["release"] <= as_of]
    later = [e for e in out if e[0]["episode"]["release"] > as_of]
    return due, later


def on_media_host(url):
    """The media host answers for this file. A staging that left the public files to the engine
    (stage.py without --media) says where they will be, not that they are there."""
    req = urllib.request.Request(url, method="HEAD", headers={"User-Agent": "agentsee-site/1"})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status == 200
    except urllib.error.URLError, OSError:
        return False


def media(s, relp):
    return s["media"][relp]["url"]


def notes_html(r, d):
    """release.json's notes block names the files; this is the HTML one."""
    return (d / "out" / r["notes"]["html"]).read_text(encoding="utf-8").strip()


def page_notes(r, d):
    """What the directories' description carries that the page does not already
    show: the afterword, the links, and which of the site's questions the episode touched.
    The deck is the summary and the chapters have their own section. A part of a split
    recording after the first opens with its line on what came before."""
    cfg = load(d / "episode.json").get("notes") or {}
    out = []
    before = (r.get("split") or {}).get("before")
    if before:
        out.append(f"      <h3>What came before</h3>\n      <p>{esc(before)}</p>")
    after = r["episode"].get("afterword")
    if after:
        out.append(f"      <h3>After the recording</h3>\n      <p>{esc(after)}</p>")
    links = r["notes"].get("links") or []
    if links:
        out.append("      <h3>Mentioned</h3>\n      <ul>")
        out += [f'        <li><a href="{esc(l["url"])}">{esc(l["title"])}</a></li>' for l in links]
        out.append("      </ul>")
    quoted = cfg.get("questions_quoted") or {}
    nums = [str(n) for n in (r["episode"].get("questions") or []) if str(n) in quoted]
    if nums:
        out.append("      <h3>Of the questions on the site, this one touches</h3>\n      <ul>")
        out += [f'        <li><a href="/#premise">{esc(n)}.</a> {esc(quoted[n])}</li>' for n in nums]
        out.append("      </ul>")
    return "\n".join(out)


# ─── one recording in parts ──────────────────────────────────────────────────
def parts_said(split, others, page=None):
    """What one part of a split recording says of the other parts, as (text, html): the text a line to
    each part, for the notes a person reads and for YouTube; the html one paragraph in the tags Apple's
    description allows.

    `split` is the part's own {"part", "parts"}. `others` is what is known of the rest, by part number:
    {"title", "url"} with "out" true for a part that can be linked, "release" for one with a day and no
    page yet, and nothing at all for one that is not staged. A part nobody knows of yet "is coming"; it
    gains its day, and then its link, as they exist.

    `page` is this part's own page, given when the words cannot be written again later (a YouTube
    description, notes.md: tools/release.py). Those name the parts that are out, say of the rest only
    that they are coming, with no day that might move, and point at the page, which this script does
    write again. These are the only words for it; release.py loads this file to use them."""
    k, n = int(split["part"]), int(split["parts"])
    lead = f"This is part {k} of {n} of one conversation."
    text, htm, coming = [lead], [esc(lead)], []
    for j in range(1, n + 1):
        o = others.get(j) or {}
        title = o.get("title") or f"Part {j}"
        if j == k:
            continue
        if o.get("out") and o.get("url"):
            text.append(f"Part {j}: “{title}” {o['url']}")
            htm.append(f'Part {j}: <a href="{esc(o["url"])}">{esc(title)}</a>.')
        elif o.get("release") and not page:
            said = f"Part {j}, “{title}”, comes out on {day_date(o['release'])}."
            text.append(said)
            htm.append(esc(said))
        else:
            coming.append(j)
    if coming:
        names = [str(j) for j in coming]
        listed = names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]
        said = f"Part {listed} is coming." if len(names) == 1 else f"Parts {listed} are coming."
        if page:
            text.append(f"{said} This episode's page links each part once it is out: {page}")
            htm.append(f'{esc(said)} <a href="{esc(page)}">This episode\'s page</a> links each part once it is out.')
        else:
            text.append(said)
            htm.append(esc(said))
    return "\n".join(text), "<p>" + " ".join(htm) + "</p>"


def parts_of(r, due, later):
    """The other parts of the recording `r` is a part of, by part number, as parts_said takes them; None
    for an episode that is not a part. A part that is out is one in `due`; one in `later` is staged
    with its day still to come. They are matched on the split they name and on nothing else: numbers
    follow the order of release, and another episode may sit between two parts."""
    split = r.get("split") or {}
    if not split.get("of"):
        return None
    out = {}
    for is_out, eps in ((True, due), (False, later)):
        for r2, _, _ in eps:
            s2 = r2.get("split") or {}
            if s2.get("of") != split["of"] or r2["episode"]["slug"] == r["episode"]["slug"]:
                continue
            ep = r2["episode"]
            out[int(s2["part"])] = {
                "title": s2.get("title") or ep["title"],
                "url": ep["url"],
                "slug": ep["slug"],
                "release": ep["release"],
                "out": is_out,
            }
    return out


def part_notes(r, d, others):
    """The feed's description for a part: the notes as release.py wrote them, with what they say of the
    other parts (release.json "split": "said", written when nothing could be known of a later part) put
    as it stands today."""
    notes = notes_html(r, d)
    if others is None:
        return notes
    live = parts_said(r["split"], others)[1]
    frozen = ((r["split"].get("said") or {}).get("html") or "").strip()
    if frozen and frozen in notes:
        return notes.replace(frozen, live, 1)
    at = notes.find("<p>Chapters:</p>")  # notes from before they said anything of the parts: above the chapters
    return notes[:at] + live + "\n" + notes[at:] if at >= 0 else notes + "\n" + live


def part_status(r, others):
    """The line under a part's deck: every part of the recording in order, this one named and the ones
    that are out linked, in the status line's type (assets/styles.css, as on the front page)."""
    split = r["split"]
    k, n = int(split["part"]), int(split["parts"])
    cells = []
    for j in range(1, n + 1):
        o = others.get(j) or {}
        if j == k:
            cells.append(f"<b>{esc(split.get('mark') or f'Part {k} of {n}')}</b>")
        elif o.get("out"):
            cells.append(f'<a href="/podcast/{esc(o["slug"])}/">Part {j}: {esc(o["title"])}</a>')
        elif o.get("release"):
            cells.append(f"Part {j} on {esc(day_date(o['release']))}")
        else:
            cells.append(f"Part {j} is coming")
    sep = '\n      <span class="sep">/</span> '
    return f'\n    <p class="status">\n      {sep.join(cells)}\n    </p>'


# ─── the feed ────────────────────────────────────────────────────────────────
def person_tags(people, indent):
    out = []
    for p in people:
        attrs = f' role="{esc(p.get("role", "host"))}"'
        if p.get("href"):
            attrs += f' href="{esc(p["href"])}"'
        img = portrait(p["name"])
        if img:
            attrs += f' img="https://agentsee.work{img}"'
        out.append(f"{indent}<podcast:person{attrs}>{esc(p['name'])}</podcast:person>")
    return "\n".join(out)


def feed(eps, show, hosts, later=()):
    items = []
    for r, s, d in eps:
        ep = r["episode"]
        mp3 = r["files"]["episode.mp3"]
        number = int(ep["number"])
        notes = part_notes(r, d, parts_of(r, eps, later))
        lines = [
            "    <item>",
            f"      <title>{esc(ep['title'])}</title>",
            f"      <itunes:title>{esc(ep['title'])}</itunes:title>",
            f"      <link>{esc(ep['url'])}</link>",
            f'      <guid isPermaLink="false">{esc(ep["guid"])}</guid>',
            f"      <pubDate>{rfc2822(ep['release'])}</pubDate>",
            f"      <description>{cdata(notes)}</description>",
            f"      <content:encoded>{cdata(notes)}</content:encoded>",
            f'      <enclosure url="{esc(media(s, "episode.mp3"))}" length="{mp3["bytes"]}" type="audio/mpeg"/>',
            f"      <itunes:duration>{int(round(ep['duration']))}</itunes:duration>",
        ]
        # Apple wants a non-zero integer here, so episode 0 carries none: its
        # place in the run comes from the date, and its name says 0 on the site.
        if number > 0:
            lines.append(f"      <itunes:episode>{number}</itunes:episode>")
        if ep.get("season"):
            lines.append(f"      <itunes:season>{int(ep['season'])}</itunes:season>")
        if (r.get("split") or {}).get("mark"):
            # The podcast namespace has no tag that groups the parts of one recording (a season would, and
            # would file them apart from every other episode). This one only gives an app that reads it
            # the part to show beside the number; the title says it for every other app.
            shown = f"{number}: {r['split']['mark']}"[:32]  # the namespace asks for 32 characters at most
            lines.append(f'      <podcast:episode display="{esc(shown)}">{number}</podcast:episode>')
        lines += [
            f"      <itunes:episodeType>{esc(ep.get('type') or 'full')}</itunes:episodeType>",
            f"      <itunes:explicit>{'true' if ep.get('explicit') else 'false'}</itunes:explicit>",
            f'      <itunes:image href="{esc(media(s, "episode-art.jpg"))}"/>',
            f'      <podcast:transcript url="{esc(media(s, "transcript.vtt"))}" type="text/vtt" language="en"/>',
            f'      <podcast:transcript url="{esc(media(s, "transcript.json"))}" type="application/json" language="en"/>',
            f'      <podcast:chapters url="{esc(media(s, "chapters.json"))}" type="application/json+chapters"/>',
            person_tags(r["people"], "      "),
        ]
        for sb in r.get("soundbites", []):
            lines.append(
                f'      <podcast:soundbite startTime="{sb["startTime"]:.3f}" '
                f'duration="{sb["duration"]:.1f}">{esc(sb["title"])}</podcast:soundbite>'
            )
        lines.append("    </item>")
        items.append("\n".join(lines))

    desc = show["description"]
    cats = "\n".join(f'    <itunes:category text="{esc(c)}"/>' for c in show["categories"])
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0"
     xmlns:itunes="http://www.itunes.com/dtds/podcast-1.0.dtd"
     xmlns:podcast="https://podcastindex.org/namespace/1.0"
     xmlns:content="http://purl.org/rss/1.0/modules/content/"
     xmlns:atom="http://www.w3.org/2005/Atom">
  <channel>
    <title>{esc(show["name"])}</title>
    <link>{esc(show["site"])}/podcast/</link>
    <atom:link href="{esc(show["feed_url"])}" rel="self" type="application/rss+xml"/>
    <description>{esc(desc["paragraph"])}</description>
    <language>{esc(show["language"].lower())}</language>
    <image>
      <url>{esc(show["site"])}{COVER}</url>
      <title>{esc(show["name"])}</title>
      <link>{esc(show["site"])}/podcast/</link>
    </image>
    <itunes:image href="{esc(show["site"])}{COVER}"/>
    <itunes:author>{esc(show["owner"]["name"])}</itunes:author>
    <itunes:owner>
      <itunes:name>{esc(show["owner"]["name"])}</itunes:name>
      <itunes:email>{esc(show["owner"]["email"])}</itunes:email>
    </itunes:owner>
{cats}
    <itunes:explicit>{"true" if show.get("explicit") else "false"}</itunes:explicit>
    <itunes:type>episodic</itunes:type>
    <podcast:guid>{esc(show["guid"])}</podcast:guid>
    <podcast:locked owner="{esc(show["owner"]["email"])}">yes</podcast:locked>
{person_tags(hosts, "    ")}
{chr(10).join(reversed(items))}
  </channel>
</rss>
"""


# ─── the pages ───────────────────────────────────────────────────────────────
def brief(text, limit=160):
    """A summary cut down to what a search result shows: whole sentences while
    they fit, and failing that the first one cut at a word."""
    out = ""
    for sentence in re.split(r"(?<=[.?!])\s+", text.strip()):
        if len(out) + len(sentence) + 1 > limit:
            break
        out = f"{out} {sentence}".strip()
    if out:
        return out
    return text[:limit].rsplit(" ", 1)[0].rstrip(",;:") + "…"


def head(title, description, url, image, image_size, extra="", shared=None):
    """`title` and `description` are what a search engine is given. `shared`,
    a (title, description) pair, is what the card of a shared link shows when
    that should say more; without it the card says the same."""
    og_title, og_description = shared or (title, description)
    return f"""<!doctype html>
<html lang="en-GB">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{esc(title)}</title>
<meta name="description" content="{esc(description)}">
<link rel="canonical" href="{esc(url)}">
<link rel="alternate" type="application/rss+xml" title="AgentSee Podcast" href="/podcast/feed.xml">

<meta property="og:type" content="website">
<meta property="og:url" content="{esc(url)}">
<meta property="og:title" content="{esc(og_title)}">
<meta property="og:description" content="{esc(og_description)}">
<meta property="og:image" content="{esc(image)}">
<meta property="og:image:width" content="{image_size[0]}">
<meta property="og:image:height" content="{image_size[1]}">
<meta property="og:site_name" content="AgentSee">
<meta name="twitter:card" content="summary_large_image">
<meta name="twitter:image" content="{esc(image)}">

<meta name="theme-color" content="#f7f3ea" media="(prefers-color-scheme: light)">
<meta name="theme-color" content="#0a0a0b" media="(prefers-color-scheme: dark)">

<link rel="icon" href="data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 240 210'%3E%3Cpath d='M70 96C68 60 74 40 92 38c8 10 48 10 56 0 18 2 24 22 22 58z' fill='%231a1712'/%3E%3Cellipse cx='120' cy='96' rx='97' ry='14' fill='%231a1712'/%3E%3Cpath d='M44 142c28-38 124-38 152 0-28 36-124 36-152 0z' fill='%23f7f3ea' stroke='%231a1712' stroke-width='9' stroke-linejoin='round'/%3E%3Ccircle cx='120' cy='142' r='30' fill='%23a8431d'/%3E%3Ccircle cx='120' cy='142' r='13' fill='%231a1712'/%3E%3C/svg%3E">

<link rel="apple-touch-icon" sizes="180x180" href="/apple-touch-icon.png">

<link rel="preload" href="/fonts/newsreader-latin.woff2" as="font" type="font/woff2" crossorigin>
<link rel="stylesheet" href="/assets/styles.css">
{extra}</head>
<body>

<a class="skip" href="#opening">Skip to content</a>
"""


def dateline(left, mid, right):
    return f"""
<div class="dateline">
  <span class="edge">{left}</span>
  <span class="mid">{mid}</span>
  <span class="edge">{right}</span>
</div>
"""


def people_section(kicker, people, lines, faces=None):
    """The people of an episode or of the show. `faces` is {name: (kind, name)}: a guest's own Seymour, shown
    under their line, linked to his room."""
    cards = []
    for n, p in enumerate(people):
        img = portrait(p["name"])
        pic = (
            f'<img class="portrait" src="{img}" alt="" width="256" height="256" '
            f'loading="lazy" decoding="async">\n          '
            if img
            else ""
        )
        role = (p.get("role") or "host").capitalize()
        body = lines.get(p["name"]) or p.get("line") or ""
        link = f'\n          <p class="links"><a href="{esc(p["href"])}">LinkedIn</a></p>' if p.get("href") else ""
        if (faces or {}).get(p["name"]):
            kind, name = faces[p["name"]]
            first = p["name"].split()[0]
            what = seymour_data()[kind][name]
            mark = seymour_face(kind, name, f"p{n}", "a", f' href="/seymour/#{esc(name)}"')
            link += (
                f'\n          <p class="seyown">{mark}<span><b>{esc(name)}</b> {esc(first)}&#8217;s Seymour, for good: the '
                f"{'pose' if kind == 'pose' else 'chain of poses'} {esc(first)} chose as a guest of the show. "
                f'{esc(what["note"])} <a href="/seymour/#{esc(name)}">See him pull it</a></span></p>'
            )
        cards.append(f"""      <article class="person">
        <div class="byline">
          {pic}<div>
            <h3>{esc(p["name"])}</h3>
            <p class="role">{esc(role)}</p>
          </div>
        </div>
        <div class="body">{("<p>" + esc(body) + "</p>") if body else ""}{link}
        </div>
      </article>""")
    return f"""
  <section class="section" id="people">
    <p class="kicker">{kicker}</p>
    <div class="people">
{chr(10).join(cards)}
    </div>
  </section>
"""


def classifieds(parts, kicker):
    return f"""
  <section class="section" id="contact">
    <p class="kicker">{kicker}</p>
    <h2>Everything below reaches both of us directly. No sequence, no drip, no CRM.</h2>

    {parts["ads"]}
  </section>
"""


def transcript_turns(segments):
    turns = []
    for seg in segments:
        if turns and turns[-1]["who"] == seg["speaker"]:
            turns[-1]["text"] += " " + seg["body"].strip()
        else:
            turns.append({"who": seg["speaker"], "at": seg["startTime"], "text": seg["body"].strip()})
    out = []
    for t in turns:
        at = int(t["at"])
        out.append(
            f'      <p class="turn"><a class="at" href="#t={at}" data-t="{at}">{clock(at)}</a>'
            f'<b class="who">{esc(t["who"])}</b> {esc(t["text"])}</p>'
        )
    return "\n".join(out), len(turns)


def episode_page(r, s, d, parts, show, faces=None, others=None):
    """`others` is the other parts of the recording, when this episode is one part of several (parts_of)."""
    ep = r["episode"]
    n = int(ep["number"])
    title = ep["title"]
    url = ep["url"]
    mp3 = media(s, "episode.mp3")
    art_rel = f"/podcast/{ep['slug']}/art.jpg"
    words = r["transcript"].get("words")
    segments = load(d / "out" / "transcript.json")["segments"]
    own = load(d / "episode.json")  # the edit's record: the YouTube and directory links live here
    turns_html, n_turns = transcript_turns(segments)
    youtube = (own.get("youtube") or {}).get("url")
    # The episode in each directory that lists the show (tools/directories.py
    # finds its own link there); the show's link until then, one click away.
    listed = [
        (name, (own.get("directories") or {}).get(name), show_url)
        for name, show_url in load(SHOW).get("directories", {}).items()
    ]

    chapters = "\n".join(
        f'      <li><a href="#t={int(c["start"])}" data-t="{int(c["start"])}">{clock(c["start"])}</a>'
        f"<span>{esc(c['title'])}</span></li>"
        for c in r["chapters"]
    )
    shorts = (own.get("youtube") or {}).get("clips") or {}  # clip index → its Short, once public
    moments = "\n".join(
        f'      <li><a href="#t={int(c["at"])}" data-t="{int(c["at"])}">{clock(c["at"])}</a>'
        f"<span>{esc(c['title'])}"
        + (
            f' &middot; <a href="{esc(shorts[str(int(c["index"]))])}">on YouTube</a>'
            if str(int(c["index"])) in shorts
            else ""
        )
        + "</span></li>"
        for c in r["clips"]
    )

    ld = {
        "@context": "https://schema.org",
        "@type": "PodcastEpisode",
        "url": url,
        "name": title,
        "datePublished": ep["release"],
        "description": ep["summary"],
        "duration": iso_duration(ep["duration"]),
        "image": f"https://agentsee.work{art_rel}",
        "associatedMedia": {"@type": "MediaObject", "contentUrl": mp3, "encodingFormat": "audio/mpeg"},
        "partOfSeries": {
            "@type": "PodcastSeries",
            "name": show["name"],
            "url": f"{show['site']}/podcast/",
            "webFeed": show["feed_url"],
        },
        "author": [
            {"@type": "Person", "name": p["name"], **({"url": p["href"]} if p.get("href") else {})} for p in r["people"]
        ],
    }
    if n > 0:
        ld["episodeNumber"] = n
    if any(u for _, u, _ in listed):
        ld["sameAs"] = [u for _, u, _ in listed if u]
    extra = (
        '<script type="application/ld+json">' + json.dumps(ld, ensure_ascii=False).replace("</", "<\\/") + "</script>\n"
    )
    if faces:  # a guest's Seymour is on the page: his stylesheet, and below, the script that moves him
        extra = '<link rel="stylesheet" href="/assets/seymour-face.css">\n' + extra

    listen = [f'<a href="{esc(mp3)}" download>Download the mp3</a>', '<a href="/podcast/feed.xml">RSS feed</a>']
    for name, u, show_url in reversed(listed):
        listen.insert(0, f'<a href="{esc(u or show_url)}">Listen on {esc(name)}</a>')
    if youtube:
        listen.insert(0, f'<a href="{esc(youtube)}">Watch on YouTube</a>')
    lines = {p["name"]: p.get("line") for p in load(SHOW)["people"].values() if p.get("line")}
    lines.update({g.get("name"): g.get("line") for g in (r["notes"].get("guests") or []) if g.get("name")})

    page_title = f"{title} — {show['name']}, episode {n}"
    page = head(
        page_title,
        brief(ep["summary"]),
        url,
        f"https://agentsee.work{art_rel}",
        (1400, 1400),
        extra,
        shared=(page_title, ep["summary"]),
    )
    counter = iter(range(1, 20))

    def kicker(label):
        return f"{next(counter):02d} — {label}"

    page += parts["masthead"]
    page += dateline(
        esc(show["name"]),
        f"Episode {n} &middot; {long_date(ep['release'])}",
        f"{spoken(ep['duration'])} &middot; Free, obviously",
    )
    page += f"""
<main>

  <article class="lead" id="opening">
    <h1>{esc(title)}</h1>
    <p class="deck">{esc(ep["summary"])}</p>{part_status(r, others) if others is not None else ""}
  </article>

  <figure class="plate">
    <audio controls preload="none" data-player src="{esc(mp3)}"></audio>
    <figcaption>Episode {n}, {clock(ep["duration"])}. Chapters and the transcript below seek the player.</figcaption>
    <p class="links listen">
      {chr(10).join("      " + a for a in listen).strip()}
    </p>
  </figure>

  <section class="section" id="chapters">
    <p class="kicker">{kicker("Chapters")}</p>
    <ol class="chapters">
{chapters}
    </ol>
  </section>
"""
    notes = page_notes(r, d)
    if notes:
        page += f"""
  <section class="section" id="notes">
    <p class="kicker">{kicker("Show notes")}</p>
    <div class="notes">
{notes}
    </div>
  </section>
"""
    if r["clips"]:
        page += f"""
  <section class="section" id="moments">
    <p class="kicker">{kicker("Moments")}</p>
    <p class="aside">The stretches that went out as clips. Each one seeks the player.</p>
    <ol class="chapters">
{moments}
    </ol>
  </section>
"""
    page += people_section(kicker("On this episode"), r["people"], lines, faces)
    page += f"""
  <section class="section" id="transcript">
    <p class="kicker">{kicker("Transcript")}</p>
    <details class="transcript">
      <summary>Read the transcript: {n_turns} turns{f", {words:,} words" if words else ""}</summary>
{turns_html}
    </details>
  </section>
"""
    page += classifieds(parts, kicker("Classifieds"))
    page += "\n</main>\n\n"
    page += footer_for(parts, f"{esc(show['name'])} &middot; Episode {n}", f"Released {long_date(ep['release'])}")
    page += '\n\n<script src="/assets/eye.js" defer></script>\n<script src="/assets/player.js" defer></script>\n'
    if faces:
        page += (
            '<script src="/assets/seymour-data.js" defer></script>\n<script src="/assets/seymour-core.js" defer></script>\n'
            '<script src="/assets/seymour-face.js" defer></script>\n'
        )
    page += "</body>\n</html>\n"
    return page


def show_page(due, later, parts, show, hosts):
    desc = show["description"]
    rows = []
    for r, s, d in reversed(later):
        ep = r["episode"]
        rows.append(f"""      <div class="issue pending">
        <span class="issue-no">Episode {int(ep["number"])}</span>
        <span class="issue-title">{esc(ep["title"])}</span>
        <span class="issue-meta">{day_date(ep["release"])}</span>
      </div>""")
    for r, s, d in reversed(due):
        ep = r["episode"]
        rows.append(f"""      <a class="issue" href="/podcast/{esc(ep["slug"])}/">
        <span class="issue-no">Episode {int(ep["number"])}</span>
        <span class="issue-title">{esc(ep["title"])}</span>
        <span class="issue-meta">{long_date(ep["release"])} &middot; {clock(ep["duration"])}</span>
      </a>""")
    eps = due
    count = f"{len(eps)} episode{'s' if len(eps) != 1 else ''}"
    so_far = f"{count} so far" if eps else f"First episode {day_date(later[0][0]['episode']['release'])}"
    paras = "\n".join(
        f"      <p{' class="drop"' if i == 0 else ''}>{esc(p)}</p>" for i, p in enumerate(desc["long"].split("\n\n"))
    )
    # The directories that have accepted the show, as links, from show.json
    # itself (not the release's copy): a directory is added when it answers,
    # with no re-release.
    directories = load(SHOW).get("directories", {})
    listed = "".join(f'\n      <a href="{esc(u)}">{esc(n)}</a>' for n, u in directories.items())
    # The show as one thing: its page here, its feed, and the same show in each
    # directory, so a search engine can tell the listings and the site apart
    # from every other "AgentSee".
    ld = {
        "@context": "https://schema.org",
        "@type": "PodcastSeries",
        "name": show["name"],
        "url": f"{show['site']}/podcast/",
        "description": desc["paragraph"],
        "webFeed": show["feed_url"],
        "image": f"{show['site']}{COVER}",
        "inLanguage": "en-GB",
        "author": [
            {"@type": "Person", "name": p["name"], **({"url": p["href"]} if p.get("href") else {})} for p in hosts
        ],
        "publisher": {"@type": "Organization", "name": "AgentSee", "url": f"{show['site']}/"},
    }
    if directories:
        ld["sameAs"] = list(directories.values())
    # What a search result shows is show.json's "page", written to fit one; a
    # shared link's card keeps the show's own line and paragraph.
    full = (f"{show['name']} — {desc['line']}", desc["paragraph"])
    found = load(SHOW).get("page", {})
    page = head(
        found.get("title", full[0]),
        found.get("description", full[1]),
        f"{show['site']}/podcast/",
        f"{show['site']}{COVER}",
        (3000, 3000),
        '<script type="application/ld+json">'
        + json.dumps(ld, ensure_ascii=False).replace("</", "<\\/")
        + "</script>\n",
        shared=full,
    )
    page += parts["masthead"]
    page += dateline("The podcast", so_far, "Audio &middot; Free, obviously")
    page += f"""
<main>

  <article class="lead" id="opening">
    <h1>{esc(show["name"])}</h1>
    <p class="deck">{esc(desc["line"])}</p>
  </article>

  <section class="section" id="about">
    <p class="kicker">01 — What it is</p>
    <div class="cols two">
{paras}
    </div>
  </section>

  <section class="section" id="listen">
    <p class="kicker">02 — How to listen</p>
    <h2>In any podcast app, by its feed. The directories follow.</h2>
    <p class="aside">Paste <code>{esc(show["feed_url"])}</code> into the app's "add by URL". Every episode page
      has a player, the chapters, the notes and the transcript. The video of each episode is on YouTube.</p>
    <p class="links listen">
      <a href="/podcast/feed.xml">RSS feed</a>{listed}
      <a href="https://www.youtube.com/@agentseework">YouTube</a>
    </p>
  </section>

  <section class="section" id="episodes">
    <p class="kicker">03 — Episodes</p>
    <div class="register">
{chr(10).join(rows)}
    </div>
  </section>
"""
    page += people_section("04 — Hosts", hosts, {})
    page += classifieds(parts, "05 — Classifieds")
    page += "\n</main>\n\n"
    page += footer_for(parts, f"{esc(show['name'])}", so_far)
    page += '\n\n<script src="/assets/eye.js" defer></script>\n</body>\n</html>\n'
    return page


# ─── the sitemap ─────────────────────────────────────────────────────────────
OPEN, CLOSE = "  <!-- podcast: written by tools/site.py -->", "  <!-- /podcast -->"


def sitemap(eps, show):
    p = PUBLIC / "sitemap.xml"
    s = p.read_text(encoding="utf-8")
    urls = [f"{show['site']}/podcast/"] + [r["episode"]["url"] for r, _, _ in eps]
    block = "\n".join([OPEN] + [f"  <url>\n    <loc>{esc(u)}</loc>\n  </url>" for u in urls] + [CLOSE])
    if OPEN in s:
        s = re.sub(re.escape(OPEN) + r".*?" + re.escape(CLOSE), block, s, count=1, flags=re.S)
    else:
        s = s.replace("</urlset>", block + "\n</urlset>")
    return write(p, s)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument(
        "--as-of",
        default=dt.datetime.now(LONDON).date().isoformat(),
        help="the day to write the site for (default today, London)",
    )
    a = ap.parse_args()
    due, later = episodes(a.as_of)
    if not due and not later:
        sys.exit("error: no staged episode to put on the site")
    eps = due
    # The show as release.py wrote it (name, guid, feed URL, description), which
    # is the shape the publisher reads too; the people from show.json itself.
    show = (due or later)[-1][0]["show"]
    hosts = [
        {"name": p["name"], "role": p.get("role", "host"), "href": p.get("href"), "line": p.get("line")}
        for p in load(SHOW)["people"].values()
    ]
    parts = lifted()
    changed = []
    claims = seymour_claims(eps)
    for r, s, d in eps:
        slug = r["episode"]["slug"]
        page = episode_page(r, s, d, parts, show, face_of(r, d, claims), parts_of(r, due, later))
        if write(PUBLIC / "podcast" / slug / "index.html", page):
            changed.append(f"podcast/{slug}/index.html")
        art = PUBLIC / "podcast" / slug / "art.jpg"
        src = d / "out" / "episode-art.jpg"
        if not art.exists() or art.read_bytes() != src.read_bytes():
            shutil.copyfile(src, art)
            changed.append(f"podcast/{slug}/art.jpg")
    # A page that went up for an earlier date, or a preview, comes down again.
    for r, s, d in later:
        slug = r["episode"]["slug"]
        for name in ("index.html", "art.jpg"):
            f = PUBLIC / "podcast" / slug / name
            if f.exists():
                f.unlink()
                changed.append(f"podcast/{slug}/{name} removed")
        if (PUBLIC / "podcast" / slug).is_dir() and not any((PUBLIC / "podcast" / slug).iterdir()):
            (PUBLIC / "podcast" / slug).rmdir()
    if write(PUBLIC / "podcast" / "index.html", show_page(due, later, parts, show, hosts)):
        changed.append("podcast/index.html")
    if write(PUBLIC / "podcast" / "feed.xml", feed(eps, show, hosts, later)):
        changed.append("podcast/feed.xml")
    if sitemap(eps, show):
        changed.append("sitemap.xml")
    if write(SEYMOUR_CLAIMS, claims_js(claims)):
        changed.append("assets/seymour-claims.js")
    print(
        f"as of {a.as_of}: {len(eps)} episode{'s' if len(eps) != 1 else ''} on the site"
        + (": " + ", ".join(r["episode"]["slug"] for r, _, _ in eps) if eps else "")
        + (
            (
                "; still to come: "
                + ", ".join(f"{r['episode']['slug']} on {r['episode']['release']}" for r, _, _ in later)
            )
            if later
            else ""
        )
    )
    print("  written: " + (", ".join(changed) if changed else "nothing, already current"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
