#!/usr/bin/env python3
"""
Everything a publisher needs, from what the render made: release.json.

    ./tools/release.py ep1
    ./tools/release.py ep1 --no-art           # skip the episode artwork render

Reads build/episodes/<slug>/{episode,edl,clips,manifest}.json, the words,
out/qc.json and the files in out/, plus tools/show.json for the show's own
words (name, people, URLs, footer), and writes to out/:

  release.json        one manifest: the show, the episode, its people, the
                      chapters, every file with its size and hash, the clips
                      with their place in the episode, the notes in every
                      shape, the post text per clip, a day-by-day plan
  chapters.json       Podcasting 2.0 chapters (application/json+chapters)
  transcript.vtt      WebVTT with <v Speaker> voice tags: the feed, the site
  transcript.json     Podcasting 2.0 JSON transcript, for the episode page
  notes.md            the show notes, readable
  description.html    the notes as the feed's <description>, Apple's tag set
  description.txt     the same, plain
  youtube.txt         the YouTube title, then the description with the
                      chapter lines YouTube turns into timestamp links
  episode-art.png     3000x3000 episode artwork, and episode-art.jpg at 1400
  clips/NN-slug.vtt   captions per clip, in the clip's time

Nothing here is audio or video; it runs in seconds and is safe to re-run.
The free text — a summary, links worth giving, a guest — comes from a
`notes` block in episode.json, written by a person or by Claude from the
transcript:

  "notes": {"summary": "Two or three sentences.",
            "links": [{"title": "Stalwart", "url": "https://stalw.art"}],
            "guests": [{"name": "...", "who": "one line", "href": "https://..."}],
            "questions": [4, 7],
            "tags": ["email", "self-hosting"]}

Without a summary the notes still build, from the chapter list, and the
warning says so. A part of a split recording that has a seam (seam.py) lists
it under "seams", as the slice proof does, its words are in the transcripts
under its speaker's name, and when its voice is generated the notes say so
in one sentence under the summary (`notes.seam_note` words it otherwise,
and set to false leaves it out: the guest is told on the page they sign).
The episode's guid is minted here the first time and kept in episode.json:
a directory treats a changed guid as a new episode.

One part of a split recording (episode.json "split", AGE-164) is an episode
with a title, a summary, clips and a guid of its own. Its title is typed
without the part, and goes out with it: release.json's `episode.title` is
"The title (Part 1 of 2)" (eplib.marked), which is what the feed, the site,
YouTube and every post then read, and release.json's `split` keeps the
title as typed, the mark, and the part's place in the recording. Every part
after the first opens its notes with one line on what came before, written
by whoever writes the summary:

  "notes": {"before": "In part one: why security was broken long before
                       agents, and what a key costs to break.", ...}

and each part's notes name the others. What is written here cannot be
written again once it is on YouTube, so it links the parts that go out
before this one, says of the later ones only that they are coming, and
points at the episode's page; tools/site.py writes the same paragraph
afresh for the feed and the page each time it runs, with each later part's
day and then its link as they exist.

Times. Every time in release.json is in the output's time (the mp3 and the
mp4 agree), so a chapter's `start` is where YouTube, Apple and the site all
jump to, and a clip's `at` is where its first word lands in the episode.
"""

import argparse
import datetime as dt
import hashlib
import html
import re
import sys
import uuid

from eplib import (
    ROOT,
    cap_first,
    capitalised_inside,
    caption_cues,
    caption_words,
    die,
    ep_dir,
    ffprobe,
    hms,
    load_json,
    map_words,
    marked,
    part_mark,
    save_json,
    sub_edl,
    tidy_words,
)

SHOW = ROOT / "tools" / "show.json"
PI_NAMESPACE = uuid.UUID("ead4c236-bf58-58c6-a2c6-a6b28d128cb6")  # podcast:guid, per the spec
MIME = {
    ".mp3": "audio/mpeg",
    ".mp4": "video/mp4",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".srt": "application/x-subrip",
    ".vtt": "text/vtt",
    ".json": "application/json",
    ".txt": "text/plain",
    ".md": "text/markdown",
}
YT_TITLE, YT_DESC, YT_TAGS = 100, 5000, 500


def mmss(t):
    """Chapter time the way YouTube's description wants it: 02:15, or 1:02:15."""
    s = hms(t, False)
    return s[3:] if t < 3600 else s.lstrip("0")


def esc_vtt(text):
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def show_config():
    if not SHOW.exists():
        die(f"{SHOW.relative_to(ROOT)} missing: the show's name, people and URLs live there")
    show = load_json(SHOW)
    if not show.get("guid"):
        bare = re.sub(r"^[a-z]+://", "", show["feed_url"])
        show["guid"] = str(uuid.uuid5(PI_NAMESPACE, bare))
    return show


def episode_guid(d, cfg):
    """Minted once, kept in episode.json. Apple and every app key episodes
    on it; a guid that changes is a duplicate episode in every listener's
    feed, so it is never derived from anything that might be edited."""
    if cfg.get("guid"):
        return cfg["guid"], False
    cfg["guid"] = str(uuid.uuid4())
    save_json(d / "episode.json", cfg)
    return cfg["guid"], True


def the_questions(show):
    """The ten questions, from the site, so notes can cite them by number
    without the text being typed a second time."""
    src = ROOT / show.get("questions_from", "public/index.html")
    if not src.exists():
        return []
    m = re.search(r'<ol class="questions">(.*?)</ol>', src.read_text(), re.S)
    if not m:
        return []
    items = re.findall(r"<li>(.*?)</li>", m.group(1), re.S)
    return [html.unescape(re.sub(r"<[^>]+>", "", q)).strip() for q in items]


def people(m, show, notes, warn):
    """Who is on the episode. The hosts are in tools/show.json; anyone on a
    track who is not is a guest, with the line and the link the notes give
    them. A guest in the notes with no track (a name read out) is listed too."""
    guests = {g["name"]: g for g in notes.get("guests", [])}
    out = []
    for p in m["participants"]:
        known = show.get("people", {}).get(p["short"]) or next(
            (v for v in show.get("people", {}).values() if v.get("name") == p["name"]), None
        )
        g = guests.pop(p["name"], None)
        if known:
            out.append(
                {
                    "name": p["name"],
                    "short": p["short"],
                    "role": known.get("role", "host"),
                    "href": known.get("href"),
                    "group": "cast",
                }
            )
            continue
        if g is None:
            warn(
                f"{p['name']} is on a track but not in tools/show.json or notes.guests: "
                f"listed as a guest with no line and no link"
            )
        out.append(
            {
                "name": p["name"],
                "short": p["short"],
                "role": "guest",
                "href": (g or {}).get("href"),
                "who": (g or {}).get("who"),
                "group": "cast",
            }
        )
    for g in guests.values():
        out.append({"name": g["name"], "role": "guest", "href": g.get("href"), "who": g.get("who"), "group": "cast"})
    return out


def file_info(path, prev, media=True):
    st = path.stat()
    key = str(path.name if path.parent.name == "out" else f"{path.parent.name}/{path.name}")
    old = (prev or {}).get(key)
    info = {"bytes": st.st_size, "type": MIME.get(path.suffix, "application/octet-stream")}
    if old and old.get("bytes") == st.st_size and old.get("mtime") == int(st.st_mtime):
        info["sha256"] = old["sha256"]
    else:
        h = hashlib.sha256()
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)
        info["sha256"] = h.hexdigest()
    info["mtime"] = int(st.st_mtime)
    if media and path.suffix in (".mp3", ".mp4"):
        pr = ffprobe(path)
        info["duration"] = round(pr["duration"], 3)
        if pr["video"]:
            info["width"], info["height"] = pr["video"]["width"], pr["video"]["height"]
    return key, info


def transcript_files(out, mapped, names, show_name):
    """The transcript as cues: a cue never spans a speaker change, a long
    silence, or more than two lines of ninety characters, and closes at a
    sentence end once it has a line's worth. Apple shows the speaker's name
    from the VTT voice tag whenever it changes."""
    cues = caption_cues(mapped, max_chars=90, max_lines=2, max_dur=8.0, gap=1.0)
    vtt = ["WEBVTT", "", f"NOTE {show_name} transcript, one speaker per cue", ""]
    segs = []
    last = None
    names_seen = capitalised_inside(mapped)
    for cue in cues:
        # A new speaker opens with a capital. A cue that only wraps the same
        # speaker's sentence does not: the site runs their cues together, and
        # tidy_words has already capitalised a word that follows a stop. A
        # name Whisper wrote in lower case here keeps the capital it gets
        # elsewhere in the episode.
        text = " ".join(w["w"] for w in cue)
        first = re.sub(r"^[^\w]+|[^\w']+$", "", cue[0]["w"]).lower()
        if cue[0].get("spk") != last or first in names_seen:
            text = cap_first(text)
        last = cue[0].get("spk")
        spk = names.get(cue[0].get("spk"), cue[0].get("spk", ""))
        t0, t1 = cue[0]["t0"], cue[-1]["t1"]
        vtt += [f"{hms(t0)} --> {hms(t1)}", f"<v {esc_vtt(spk)}>{esc_vtt(text)}", ""]
        segs.append({"speaker": spk, "startTime": t0, "endTime": t1, "body": text})
    (out / "transcript.vtt").write_text("\n".join(vtt))
    save_json(out / "transcript.json", {"version": "1.0.0", "segments": segs})
    return len(cues)


def clip_vtt(path, ws):
    cues = caption_cues(caption_words(ws), max_chars=26, max_lines=2, max_dur=5.0, gap=1.0, fill=0.7)
    lines = ["WEBVTT", ""]
    for cue in cues:
        lines += [f"{hms(cue[0]['t0'])} --> {hms(cue[-1]['t1'])}", esc_vtt(" ".join(w["w"] for w in cue)), ""]
    path.write_text("\n".join(lines))
    return len(cues)


def clips_out(d, out, edl, words, din, clips, show, ep, names, prev, warn):
    res = []
    for i, c in enumerate(clips, 1):
        slug = c.get("slug") or f"clip-{i:02d}"
        base = f"{i:02d}-{slug}"
        mp4 = out / "clips" / f"{base}.mp4"
        if not mp4.exists():
            warn(f"clip {base}: not rendered (out/clips/{base}.mp4 missing); run clips.py")
            continue
        t0, t1 = c["t0"], c["t1"]
        cw = [w for w in words if t0 <= w["t0"] < t1]
        local = sub_edl(edl, t0, t1)
        ws = tidy_words(map_words(local, cw))
        in_ep = map_words(edl, cw, shift=din)
        at = in_ep[0]["t0"] if in_ep else None
        end = in_ep[-1]["t1"] if in_ep else None
        if at is None:
            warn(f"clip {base}: none of its words survive the episode's cut; no episode time")
        text = " ".join(w["w"] for w in ws)
        _, finfo = file_info(mp4, prev)
        dur = finfo.get("duration", local["duration"])
        n_cues = clip_vtt(mp4.with_suffix(".vtt"), ws)
        cast = " and ".join(n for n in names.values())
        # A review render has no number yet (it is minted at approval, AGE-112).
        which = f", episode {ep['number']}" if ep.get("number") is not None else ""
        alt = f"{cast} on the {show['name']}{which}: {text}"
        if len(alt) > 1000:
            alt = alt[:997].rsplit(" ", 1)[0] + "..."
        hook = c.get("hook") or c["title"]
        tags = list(dict.fromkeys(show.get("hashtags", []) + c.get("tags", [])))
        entry = {
            "index": i,
            "slug": slug,
            "title": c["title"],
            "hook": hook,
            "file": f"clips/{base}.mp4",
            "poster": f"clips/{base}.png",
            "poster_jpg": f"clips/{base}.jpg",
            "captions": f"clips/{base}.vtt",
            "caption_cues": n_cues,
            "source": {"t0": t0, "t1": t1},
            "at": at,
            "end": end,
            "at_hms": mmss(at) if at is not None else None,
            "duration": round(dur, 3),
            "text": text,
            "alt": alt,
            "hashtags": tags,
            "post": {
                "text": f"{hook}\n\nFrom {show['name']}{' episode ' + str(ep['number']) if ep.get('number') is not None else ''}, "
                f"“{ep['title']}”.",
                "link": ep["url"],
                "link_at": f"{ep['url']}#t={int(at)}" if at is not None else ep["url"],
                "at_hms": mmss(at) if at is not None else None,
            },
            **{k: v for k, v in finfo.items() if k != "mtime"},
        }
        if c.get("carried"):
            # a clip that came with a part from the recording it was split from (split.py), under the
            # name the guest knew it by there: the office shows their earlier choice, and does not ask again
            entry["carried"] = c["carried"]
        if not 15 <= dur <= 120:
            warn(f"clip {base}: {dur:.1f}s is outside the 15-120s a podcast:soundbite allows")
        if not 3 <= dur <= 900 or finfo.get("bytes", 0) > 300e6:
            warn(
                f"clip {base}: {dur:.1f}s, {finfo.get('bytes', 0) / 1e6:.0f} MB; Instagram takes a Reel of 3 s to "
                "15 min under 300 MB"
            )
        if not (out / f"clips/{base}.jpg").exists():
            warn(f"clip {base}: no JPEG poster (clips.py writes one since AGE-132); Instagram will use the first frame")
        res.append(entry)
    return res


def questions_quoted(d, cfg, notes, show, warn):
    """The questions an episode touched, by number in the notes, quoted into
    episode.json the first time so the wording is the episode's own. The list
    on the site expands and contracts; a number may come to mean another
    question, and the notes must not change under an old episode."""
    site = the_questions(show)
    quoted = dict(notes.get("questions_quoted", {}))
    pairs, changed = [], False
    for n in notes.get("questions", []):
        key = str(n)
        if key in quoted:
            if 1 <= n <= len(site) and site[n - 1] != quoted[key]:
                warn(
                    f"question {n} on the site now reads differently; the notes keep the wording "
                    f"quoted when the episode was made"
                )
            pairs.append((n, quoted[key]))
        elif 1 <= n <= len(site):
            quoted[key] = site[n - 1]
            pairs.append((n, site[n - 1]))
            changed = True
        else:
            warn(f"notes.questions: no question {n} on the site")
    if changed:
        cfg.setdefault("notes", {})["questions_quoted"] = quoted
        save_json(d / "episode.json", cfg)
    return pairs


def site_words():
    """tools/site.py, for the words it has about the parts of a split recording (parts_said). Loaded by
    file, as the engine loads it: by name it is the standard library's own `site`."""
    import importlib.util

    spec = importlib.util.spec_from_file_location("agentsee_site", ROOT / "tools" / "site.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def part_words(d, cfg, ep, show, notes):
    """What a part's notes say of the recording it is a part of: release.json's "split".

    The other parts are found from the split itself, the parent's list of its parts (split.py), never
    from a number. Only the parts ahead of this one are linked: a part never goes out before the one
    ahead of it, so their pages exist by the time anyone reads this, and their addresses come from
    their slugs. A later part may have no date yet, or one that moves, and these words go where they
    cannot be changed afterwards, so they say it is coming and point at this part's page."""
    split = cfg["split"]
    k, n = int(split["part"]), int(split["parts"])
    parent = d.parent / split["of"] / "episode.json"
    slugs = (load_json(parent).get("parts") if parent.exists() else None) or [
        f"{split['of']}-{j}" for j in range(1, n + 1)
    ]
    others = {}
    for j, slug in enumerate(slugs[: k - 1], 1):
        own = d.parent / slug / "episode.json"
        others[j] = {
            "title": load_json(own).get("title") if own.exists() else None,
            "url": show["episode_url"].format(slug=slug),
            "out": True,
        }
    text, htm = site_words().parts_said(split, others, page=ep["url"])
    return {
        "of": split["of"],
        "part": k,
        "parts": n,
        "mark": part_mark(split),
        "title": cfg["title"],
        "before": (notes.get("before") or "").strip() or None,
        "said": {"text": text, "html": htm},
    }


def build_notes(ep, show, chapters, links, q_pairs, people_, warn, part=None):
    """The notes in the AGE-61 shape: who, what, the chapters with times,
    what was mentioned, where to find the guest, the standing footer.

    `part` is release.json's "split" for one part of a split recording
    (part_words): its line on what came before opens the notes, ahead of the
    summary, and what it says of the other parts is a paragraph of its own
    above the chapters."""
    before = (part or {}).get("before")
    others = (part or {}).get("said") or {}
    hosts = [p for p in people_ if p["role"] == "host"]
    guests = [p for p in people_ if p["role"] == "guest"]
    summary = ep.get("summary")
    if not summary:
        warn("notes.summary missing from episode.json: the notes open with the chapter list only")
        summary = "In this episode: " + "; ".join(c["title"] for c in chapters if c["title"] != "Outro") + "."
    guest_line = None
    if guests:
        guest_line = (
            "With " + ", ".join(f"{g['name']}" + (f", {g['who']}" if g.get("who") else "") for g in guests) + "."
        )
    # What someone on the episode wanted said and did not say on the day (notes.afterword): a paragraph
    # of its own under the summary, everywhere the summary goes.
    afterword = ep.get("afterword")
    # A generated voice at a seam is said to be one (seam.note), in a paragraph of its own after those.
    told = ep.get("seam_note")
    chap_lines = [f"{c['hms']} {c['title']}" for c in chapters]
    q_lines = [f"{n}. {text}" for n, text in q_pairs]
    footer = [ln.format(site=show["site"], feed_url=show["feed_url"]) for ln in show.get("footer", [])]
    cast_lines = [f"{p['name']}" + (f" — {p['href']}" if p.get("href") else "") for p in hosts + guests]

    # markdown, for reading
    md = [
        f"# {ep['title']}",
        "",
        f"{show['name']}{', episode ' + str(ep['number']) if ep.get('number') is not None else ''} · "
        f"{ep['date']} · {ep['duration_hms']}",
        "",
        *([before, ""] if before else []),
        summary,
        "",
    ]
    if guest_line:
        md += [guest_line, ""]
    if afterword:
        md += [afterword, ""]
    if told:
        md += [told, ""]
    if others:
        md += [others["text"].replace("\n", "  \n"), ""]
    md += ["## Chapters", ""] + chap_lines + [""]
    if links:
        md += ["## Mentioned", ""] + [f"- [{l['title']}]({l['url']})" for l in links] + [""]
    if q_lines:
        md += ["## Of the questions on the site, this one touches", ""] + q_lines + [""]
    md += ["## Who", ""] + cast_lines + ["", "---", ""] + footer
    markdown = "\n".join(md) + "\n"

    # plain text: the feed's fallback and most of the socials
    txt = [*([before, ""] if before else []), summary]
    if guest_line:
        txt.append(guest_line)
    if afterword:
        txt += ["", afterword]
    if told:
        txt += ["", told]
    if others:
        txt += ["", others["text"]]
    txt += ["", "Chapters:"] + chap_lines
    if links:
        txt += ["", "Mentioned:"] + [f"{l['title']}: {l['url']}" for l in links]
    if q_lines:
        txt += ["", "Of the questions on the site, this one touches:"] + q_lines
    txt += [""] + footer
    text = "\n".join(txt) + "\n"

    # html, in the tag set Apple's description allows: p, ol, ul, li, a
    h = [*([f"<p>{html.escape(before)}</p>"] if before else []), f"<p>{html.escape(summary)}</p>"]
    if guest_line:
        h.append(f"<p>{html.escape(guest_line)}</p>")
    if afterword:
        h.append(f"<p>{html.escape(afterword)}</p>")
    if told:
        h.append(f"<p>{html.escape(told)}</p>")
    if others:
        h.append(others["html"])
    h.append("<p>Chapters:</p><ul>" + "".join(f"<li>{html.escape(ln)}</li>" for ln in chap_lines) + "</ul>")
    if links:
        h.append(
            "<p>Mentioned:</p><ul>"
            + "".join(
                f'<li><a href="{html.escape(l["url"], quote=True)}">{html.escape(l["title"])}</a></li>' for l in links
            )
            + "</ul>"
        )
    if q_lines:
        h.append(
            "<p>Of the questions on the site, this one touches:</p><ul>"
            + "".join(f"<li>{html.escape(q)}</li>" for q in q_lines)
            + "</ul>"
        )
    for ln in footer:
        ln_h = html.escape(ln)
        for url in re.findall(r"https?://\S+", ln):
            ln_h = ln_h.replace(html.escape(url), f'<a href="{html.escape(url, quote=True)}">{html.escape(url)}</a>')
        h.append(f"<p>{ln_h}</p>")
    htm = "\n".join(h) + "\n"

    # youtube: the title line, a blank, then the description. Chapter lines
    # starting at 0:00, three or more, ten seconds apart, become the chapter
    # bar and timestamp links; the rules are checked below.
    # Without a number (a review render) the title is the title and the show.
    yt_title = (
        show["youtube"]["title"].format(title=ep["title"], show=show["name"], number=ep["number"])
        if ep.get("number") is not None
        else f"{ep['title']} | {show['name']}"
    )
    yt = [*([before, ""] if before else []), summary]
    if guest_line:
        yt.append(guest_line)
    if afterword:
        yt += ["", afterword]
    if told:
        yt += ["", told]
    if others:
        yt += ["", others["text"]]
    yt += ["", "Chapters:"] + chap_lines
    if links:
        yt += ["", "Mentioned:"] + [f"{l['title']}: {l['url']}" for l in links]
    if q_lines:
        yt += ["", "Of the questions on the site, this one touches:"] + q_lines
    yt += ["", f"Episode page and transcript: {ep['url']}"] + footer
    yt += ["", " ".join("#" + t for t in show.get("hashtags", []))]
    yt_desc = "\n".join(yt) + "\n"
    if len(yt_title) > YT_TITLE:
        warn(f"YouTube title is {len(yt_title)} characters; the limit is {YT_TITLE}")
    if len(yt_desc) > YT_DESC:
        warn(f"YouTube description is {len(yt_desc)} characters; the limit is {YT_DESC}")
    tags = show["youtube"].get("tags", []) + ep.get("tags", [])
    if len(",".join(tags)) > YT_TAGS:
        warn(f"YouTube tags run to {len(','.join(tags))} characters; the limit is {YT_TAGS}")
    if len(chapters) < 3:
        warn("fewer than three chapters: YouTube shows no chapter bar")
    for a, b in zip(chapters, chapters[1:]):
        if b["start"] - a["start"] < 10:
            warn(f"chapters {a['title']!r} and {b['title']!r} are under 10s apart: YouTube drops the bar")
    if chapters and chapters[0]["start"] != 0:
        warn("the first chapter does not start at 0:00: YouTube shows no chapter bar")
    return {
        "markdown": markdown,
        "text": text,
        "html": htm,
        "summary": summary,
        "youtube": {
            "title": yt_title,
            "description": yt_desc,
            "tags": tags,
            "category": show["youtube"].get("category"),
            "playlist": show["youtube"].get("playlist"),
        },
    }


def episode_art(out, ep, theme, prev, force, guest=None, part=None):
    """The episode's artwork, drawn again when its title, its number, the theme or its eye changed. `guest` is
    the episode's face (show.face): the guest's Seymour on a guest's episode. `part` is the mark of one part of
    a split recording ("Part 1 of 2"), drawn under the title, which `ep` then carries without it. An episode
    with neither keeps the signature it always had, so nothing is redrawn for it."""
    sig = {"title": ep["title"], "number": ep["number"], "theme": theme}
    if guest:
        sig["seymour"] = f"{guest['kind']}:{guest['name']}"
    if part:
        sig["part"] = part
    png, jpg = out / "episode-art.png", out / "episode-art.jpg"
    if not force and png.exists() and jpg.exists() and (prev or {}).get("art") == sig:
        return sig, False
    from banner import render
    from show import build

    html_, w, h = build(
        "episodeart",
        theme,
        ep["title"],
        guest["pose"] if guest else None,
        number=ep["number"] if ep.get("number") is not None else "",
        part=part,
    )
    render(html_, png, w, h)
    from PIL import Image

    Image.open(png).convert("RGB").resize((1400, 1400), Image.LANCZOS).save(jpg, quality=90)
    return sig, True


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("slug")
    ap.add_argument("--no-art", action="store_true", help="do not render the episode artwork")
    ap.add_argument("--art", action="store_true", help="render the artwork even if it is current")
    ap.add_argument("--theme", default="noir", help="noir (default) or newsprint")
    a = ap.parse_args()

    d = ep_dir(a.slug)
    out = d / "out"
    for f in ("episode.json", "edl.json", "manifest.json", "transcript/words.json", "out/qc.json"):
        if not (d / f).exists():
            die(f"{f} missing: release comes after assemble")
    cfg, edl, m = load_json(d / "episode.json"), load_json(d / "edl.json"), load_json(d / "manifest.json")
    words, qc = load_json(d / "transcript/words.json"), load_json(out / "qc.json")
    clips = load_json(d / "clips.json") if (d / "clips.json").exists() else []
    show = show_config()
    prev = load_json(out / "release.json") if (out / "release.json").exists() else {}
    notes = cfg.get("notes", {})
    warnings = []

    def warn(msg):
        warnings.append(msg)
        print(f"  warning: {msg}")

    if any(v.startswith("TO BE WRITTEN") for v in show.get("description", {}).values()):
        warn("the show description in tools/show.json is a placeholder (AGE-59)")
    # By name when it runs, as split is below: the suite loads this file alone, for its notes and transcripts.
    from seam import load as seam_records
    from seam import told as seam_told
    from seam import with_words

    seams = []
    if cfg.get("split"):
        # a part of a split recording must not go out under the title of the whole of it
        from split import proof, unwritten

        for key, line in unwritten(d, cfg):
            if key == "title":
                warn(line)
        # its seams, as the slice proof lists them: what is said, by whom, in what voice, and where in the render
        seams = [x for x in proof(d, cfg)["additions"] if x.get("type") == "seam"]
        for x in seams:
            if x.get("starts") is None:
                warn(
                    f"the seam at the {x['at']} is in the edit and not in the render (out/qc.json): "
                    f"`episode.py run {a.slug} --from assemble` before anyone hears it"
                )
            if not x.get("allowed"):
                warn(f"the seam {x.get('name')} is not where two parts join: the proof calls this part a fresh edit")
        if re.search(r"\bpart\s+\d", cfg["title"], re.I):
            warn(
                f"the title in episode.json names a part itself ({cfg['title']!r}): every output adds "
                f"“({part_mark(cfg['split'])})” to it, so take it out of the title"
            )
        if int(cfg["split"]["part"]) > 1 and not (notes.get("before") or "").strip():
            warn(
                f"notes.before missing from episode.json: {part_mark(cfg['split']).lower()} opens with no line on "
                "what came before"
            )

    guid, minted = episode_guid(d, cfg)
    if minted:
        print(f"  guid minted and kept in episode.json: {guid}")
    din = qc["timings"]["dialogue_in"]
    names = words.get("speakers", {})
    total = qc.get("episode_mp4_duration") or qc["timings"]["total"]
    ep = {
        "number": cfg.get("number"),
        "season": cfg.get("season"),
        "type": cfg.get("type", "full"),
        "title": marked(cfg["title"], cfg.get("split")),  # a part's title goes out with its mark, everywhere
        "slug": a.slug,
        "guid": guid,
        "date": cfg["date"],
        "release": cfg.get("release") or cfg["date"],
        "explicit": bool(cfg.get("explicit", show.get("explicit", False))),
        "duration": round(total, 3),
        "duration_hms": mmss(total),
        "url": show["episode_url"].format(slug=a.slug),
        "media_url": show["media_url"].format(slug=a.slug),
        "summary": notes.get("summary"),
        **({"afterword": notes["afterword"]} if notes.get("afterword") else {}),
        **({"seam_note": seam_told(notes, seams)} if seam_told(notes, seams) else {}),
        "questions": notes.get("questions", []),
        "tags": notes.get("tags", []),
        "approved": {k: v for k, v in (cfg.get("approved") or {}).items() if k != "files"} or None,
    }
    # The guest's Seymour (AGE-159): the pose or chain the episode was drawn
    # with and whose it is, for the site's page and for approve, which renders
    # again when the claim in episode.json is no longer this one.
    from show import face

    guest_face = face(cfg, warn)
    if guest_face:
        ep["seymour"] = {"kind": guest_face["kind"], "name": guest_face["name"]}
        if guest_face.get("owner"):
            ep["seymour"]["owner"] = guest_face["owner"]

    # chapters, from the render's own list, so the mp3's ID3 chapters, the
    # video's chapter cards, YouTube and the feed all say the same times
    chapters = [{"title": c["title"], "start": c["t"], "hms": mmss(c["t"])} for c in qc["chapters"]]
    save_json(
        out / "chapters.json",
        {
            "version": "1.2.0",
            "title": ep["title"],
            "podcastName": show["name"],
            "chapters": [{"startTime": c["start"], "title": c["title"]} for c in chapters],
        },
    )

    print("transcript")
    mapped = map_words(edl, words["words"], shift=din)
    mapped = tidy_words(with_words(mapped, edl, seam_records(d), shift=din))  # a seam's words, under its speaker
    n_cues = transcript_files(out, mapped, names, show["name"])
    print(f"  {n_cues} cues, {len(mapped)} words, {len(names)} speakers")

    print("clips")
    people_ = people(m, show, notes, warn)
    clip_entries = clips_out(d, out, edl, words["words"], din, clips, show, ep, names, prev.get("files"), warn)
    for c in clip_entries:
        print(
            f"  {c['index']:02d} {c['slug']:<28} at {c['at_hms'] or '--:--':>6}  {c['duration']:.1f}s  {c['caption_cues']} cues"
        )

    print("notes")
    links = notes.get("links", [])
    part = part_words(d, cfg, ep, show, notes) if cfg.get("split") else None
    notes_out = build_notes(
        ep, show, chapters, links, questions_quoted(d, cfg, notes, show, warn), people_, warn, part=part
    )
    if part:
        over = len(ep["title"]) - 60
        print(
            f"  {part['mark'].lower()} of {part['of']}: the title goes out as “{ep['title']}”"
            + (f", {over} characters past the 60 or so an app shows before it cuts a title" if over > 0 else "")
        )
    (out / "notes.md").write_text(notes_out["markdown"])
    (out / "description.txt").write_text(notes_out["text"])
    (out / "description.html").write_text(notes_out["html"])
    (out / "youtube.txt").write_text(notes_out["youtube"]["title"] + "\n\n" + notes_out["youtube"]["description"])
    print(
        f"  youtube title {len(notes_out['youtube']['title'])} chars, description {len(notes_out['youtube']['description'])}; "
        f"{len(chapters)} chapters, {len(links)} links"
    )

    art = prev.get("art")
    if not a.no_art:
        art, made = episode_art(
            out, {**ep, "title": cfg["title"]}, a.theme, prev, a.art, guest_face, part_mark(cfg.get("split"))
        )
        print(f"  episode-art.png {'rendered' if made else 'current'}")

    print("files")
    files = {}
    for name in (
        "episode.mp3",
        "episode.mp4",
        "captions.srt",
        "transcript.vtt",
        "transcript.json",
        "chapters.json",
        "thumbnail.png",
        "episode-art.png",
        "episode-art.jpg",
    ):
        p = out / name
        if p.exists():
            k, info = file_info(p, prev.get("files"))
            files[k] = info
        elif name in ("episode.mp3", "episode.mp4"):
            warn(f"{name} missing: assemble has not rendered it")
    off = (qc.get("picture") or {}).get("wrong") or []
    if off:
        warn(
            f"episode.mp4: the picture is not the one the edit asks for at {len(off)} of "
            f"{qc['picture']['checked']} moments checked (out/qc.json): render it again before anyone watches it"
        )
    for c in clip_entries:
        for key in ("file", "poster", "poster_jpg", "captions"):
            p = out / c[key]
            if p.exists():
                k, info = file_info(p, prev.get("files"))
                files[k] = info
    files["chapters.json"]["type"] = "application/json+chapters"
    for k in ("episode.mp3", "episode.mp4"):
        if k in files:
            print(
                f"  {k:<14} {files[k]['bytes'] / 1e6:8.1f} MB  {files[k].get('duration', 0):.1f}s  {files[k]['sha256'][:12]}"
            )
    print(f"  {len(files)} files listed")

    # a day-by-day plan the publisher can follow or override: the episode on
    # the release day, then one clip a day
    day0 = dt.date.fromisoformat(ep["release"])
    plan = [{"asset": "episode", "day": 0, "date": day0.isoformat()}]
    for i, c in enumerate(clip_entries, 1):
        plan.append(
            {"asset": f"clip:{c['index']:02d}-{c['slug']}", "day": i, "date": (day0 + dt.timedelta(days=i)).isoformat()}
        )

    rel = {
        "slug": a.slug,
        "generated": dt.datetime.now().isoformat(timespec="seconds"),
        "show": {
            k: show.get(k)
            for k in (
                "name",
                "subtitle",
                "guid",
                "site",
                "feed_url",
                "language",
                "categories",
                "explicit",
                "owner",
                "description",
                "hashtags",
            )
        },
        "episode": ep,
        "people": people_,
        "chapters": chapters,
        **({"seams": seams} if seams else {}),
        "soundbites": [
            {"startTime": c["at"], "duration": round(c["duration"], 1), "title": c["title"]}
            for c in clip_entries
            if c["at"] is not None
        ],
        "transcript": {
            "vtt": "transcript.vtt",
            "json": "transcript.json",
            "srt": "captions.srt",
            "txt": "transcript.txt",
            "cues": n_cues,
            "words": len(mapped),
        },
        "notes": {
            "summary": notes_out["summary"],
            "markdown": "notes.md",
            "html": "description.html",
            "text": "description.txt",
            "youtube": "youtube.txt",
            "links": links,
        },
        "youtube": notes_out["youtube"],
        "art": art,
        "files": files,
        "clips": clip_entries,
        "plan": plan,
        "warnings": warnings,
    }
    if part:
        # which part of which recording this is, the title as typed, and what the notes say of the other
        # parts: the site finds an episode's neighbours by "of", and puts "said" as it stands on the day
        rel["split"] = part
    save_json(out / "release.json", rel)
    print(f"{(out / 'release.json').relative_to(ROOT)}  {len(warnings)} warning{'s' if len(warnings) != 1 else ''}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
