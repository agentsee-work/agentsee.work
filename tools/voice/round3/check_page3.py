#!/usr/bin/env python3
"""Check round3/index.html the way it will be used: opened from file:// in a real browser, no network.

    ../../venv-voice/bin/python check_page3.py [chromium|chrome|firefox|webkit ...]

Loads the page, waits for the layers to decode, plays, and confirms that the slider, the carrier
buttons, the lens and the A/B button (round two's voice at the same setting) change the gains they should while the position keeps
running; that sound is reaching the output (an analyser on the master); that changing the base
keeps the place and changing the line starts again; and that the settings line says what is set.
Screenshots, light and dark, go to check/. Writes check/page-check.json."""

import glob
import json
import math
import os
import pathlib
import sys
import urllib.parse

from playwright.sync_api import sync_playwright

HERE = pathlib.Path(__file__).resolve().parent
OUT = HERE / "check"
URL = (HERE / "index.html").as_uri()


def near(a, b, tol=0.02):
    return abs(a - b) <= tol


def run(p, name):
    kind = {"chrome": p.chromium, "chromium": p.chromium, "firefox": p.firefox, "webkit": p.webkit}[name]
    opts = dict(headless=True)
    if name == "chrome":
        opts.update(channel="chrome", args=["--autoplay-policy=no-user-gesture-required"])
    elif name == "chromium":
        exe = sorted(glob.glob(os.path.expanduser("~/.cache/ms-playwright/chromium-*/chrome-linux*/chrome")))
        opts.update(executable_path=exe[-1], args=["--autoplay-policy=no-user-gesture-required"])
    elif name == "firefox":
        exe = sorted(glob.glob(os.path.expanduser("~/.cache/ms-playwright/firefox-*/firefox/firefox")))
        opts.update(executable_path=exe[-1], firefox_user_prefs={"media.autoplay.default": 0})
    elif name == "webkit":
        exe = sorted(glob.glob(os.path.expanduser("~/.cache/ms-playwright/webkit-*/pw_run.sh")))
        opts.update(executable_path=exe[-1])
    res = {"browser": name, "checks": {}, "errors": []}
    browser = kind.launch(**opts)
    res["version"] = browser.version
    try:
        for scheme in ("light", "dark"):
            page = browser.new_page(color_scheme=scheme, viewport={"width": 1180, "height": 900})
            requests = []
            page.on("request", lambda r: requests.append(r.url))  # noqa: B023
            page.on("console", lambda m: res["errors"].append(m.text) if m.type == "error" else None)
            page.on("pageerror", lambda e: res["errors"].append(str(e)))
            page.goto(URL)
            page.wait_for_function(
                "R2.state().layers !== null && document.getElementById('status').textContent === ''", timeout=180000
            )
            page.wait_for_timeout(300)
            page.screenshot(path=str(OUT / f"page-{name}-{scheme}.png"), full_page=True)
            page.locator(".panel").first.screenshot(path=str(OUT / f"mixer-{name}-{scheme}.png"))
            if scheme == "dark":
                page.close()
                continue
            c = res["checks"]
            st = page.evaluate("R2.state()")
            durs = [v[0] for v in st["layers"].values()]
            c["layers_decoded"] = len(st["layers"])
            c["layers_same_length_ms"] = round((max(durs) - min(durs)) * 1000, 2)
            c["opens_on"] = st["setting"]
            c["ab_voice"] = st["ref"]
            c["ab_layers_decoded"] = st["refLayers"]
            c["ab_has_every_layer"] = st["refLayers"] == len(st["layers"])
            c["new_notes_offered"] = (
                page.locator("#notes button[data-v='B3']").count() == 1
                and page.locator("#notes button[data-v='E4']").count() == 1
            )
            c["no_network"] = all(
                u.startswith(("file://", "blob:")) for u in requests
            )  # WebKit decodes through blob: URLs of its own
            c["files_requested"] = len(requests)
            first = st["setting"]
            c["default_setting"] = first

            page.click("#play")
            page.wait_for_timeout(1500)
            a = page.evaluate("R2.state()")
            levels = []
            for _ in range(12):
                levels.append(page.evaluate("R2.level()"))
                page.wait_for_timeout(120)
            b = page.evaluate("R2.state()")
            c["plays"] = a["playing"] and a["contextState"] == "running" and b["position"] > a["position"] + 1.0
            c["output_rms_peak"] = round(max(levels), 4)
            c["sound_at_output"] = max(levels) > 0.005

            # the slider
            page.evaluate(
                "(() => { const w = document.getElementById('wet'); w.value = 0.2; w.dispatchEvent(new Event('input', {bubbles: true})); })()"
            )
            page.wait_for_timeout(250)
            g = page.evaluate("R2.state()")
            voice_key = "lens" if " lens on" in g["setting"] else "dry"
            robot_key = g["setting"].split(" · ")[1].replace("carrier ", "")
            c["slider_sets_gains"] = near(g["gains"][voice_key][0], math.cos(0.1 * math.pi)) and near(
                g["gains"][robot_key][0], math.sin(0.1 * math.pi)
            )
            c["gains_reach_target"] = near(g["gains"][voice_key][1], g["gains"][voice_key][0], 0.03) and near(
                g["gains"][robot_key][1], g["gains"][robot_key][0], 0.03
            )
            c["only_two_layers_sound"] = sum(1 for v in g["gains"].values() if v[0] > 0) == 2

            # the carrier, without losing the place
            before = page.evaluate("R2.state().position")
            page.click("#notes button[data-v='E4']")
            page.click("#waves button[data-v='pulse']")
            page.wait_for_timeout(250)
            g = page.evaluate("R2.state()")
            c["carrier_switches"] = g["gains"]["E4 pulse"][0] > 0 and g["gains"][robot_key][0] == 0
            c["carrier_keeps_place"] = 0.2 < g["position"] - before < 1.0 and g["playing"]

            page.click("#lens")
            page.wait_for_timeout(200)
            g = page.evaluate("R2.state()")
            c["lens_swaps_voice_layer"] = (
                g["gains"]["lens"][0] > 0 and g["gains"]["dry"][0] == 0 and "lens on" in g["setting"]
            )
            page.click("#lens")

            page.click("#ab")
            page.wait_for_timeout(400)
            g = page.evaluate("R2.state()")
            lv = max(page.evaluate("R2.level()") for _ in range(6) if page.wait_for_timeout(100) is None)
            sounding = sorted(k for k, v in g["gains"].items() if v[0] > 0)
            c["ab_plays_only_round_two"] = sounding == ["ref:E4 pulse", "ref:dry"] and lv > 0.005
            c["ab_same_setting"] = near(g["gains"]["ref:dry"][0], math.cos(0.1 * math.pi)) and near(
                g["gains"]["ref:E4 pulse"][0], math.sin(0.1 * math.pi)
            )
            c["ab_button_says"] = page.inner_text("#ab")
            page.click("#ab")

            # another base keeps the place in the line; another line starts again
            frac = page.evaluate("R2.state().position / R2.state().duration")
            other = next(
                b["name"]
                for b in page.evaluate("DATA.bases")
                if b["name"] != first.split(" · ")[0] and b["name"] != b["ref"]
            )
            page.click(f"#bases button[data-v='{other}']")
            page.wait_for_function(
                f"R2.state().setting.startsWith('{other} ') && R2.state().layers !== null && R2.state().playing",
                timeout=180000,
            )
            g = page.evaluate("R2.state()")
            c["base_change_keeps_place"] = abs(g["position"] / g["duration"] - frac) < 0.08
            page.click("#lines button[data-v='A2-open']")
            page.wait_for_function(
                "R2.state().line === 'A2-open' && R2.state().layers !== null && R2.state().playing", timeout=180000
            )
            g = page.evaluate("R2.state()")
            c["line_change_restarts"] = g["position"] < 2.0
            c["setting_line"] = page.input_value("#setting")
            c["setting_says_what_is_set"] = c["setting_line"] == f"{other} · carrier E4 pulse · wet 0.20 · lens off"
            page.click("#play")
            page.wait_for_timeout(200)
            c["pauses"] = not page.evaluate("R2.state().playing")
            import r3lib

            c["setting_line_parses"] = (
                r3lib.show(r3lib.parse(c["setting_line"])) == c["setting_line"]
                and r3lib.show(r3lib.parse(first)) == first
            )
            # an original has nothing to be set against: the button says so and does nothing
            own = next(b["name"] for b in page.evaluate("DATA.bases") if b["name"] == b["ref"])
            page.click(f"#bases button[data-v='{own}']")
            page.wait_for_function(
                f"R2.state().setting.startsWith('{own} ') && R2.state().layers !== null && document.getElementById('status').textContent === ''",
                timeout=180000,
            )
            c["ab_off_for_round_two_itself"] = page.is_disabled("#ab") and page.evaluate("R2.state().refLayers") == 0

            # the mark where the strict recogniser starts mishearing: shown where it does, hidden where it does not
            loss = page.evaluate("DATA.loss")
            marked = next(
                (
                    (b, k, v["strict"])
                    for b, r in loss.items()
                    for k, v in r.items()
                    if v["strict"] is not None and v["alone"]
                ),
                None,
            )
            clean = next(
                ((b, k) for b, r in loss.items() for k, v in r.items() if v["strict"] is None and v["alone"]), None
            )
            unmeasured = next((b["name"] for b in page.evaluate("DATA.bases") if b["name"] not in loss), None)

            def choose(base, key):
                note, wave = key.split(" ")
                page.click(f"#bases button[data-v='{base}']")  # noqa: B023
                page.wait_for_function(  # noqa: B023
                    f"R2.state().setting.startsWith('{base} ') && R2.state().layers !== null && document.getElementById('status').textContent === ''",
                    timeout=180000,
                )
                page.click(f"#notes button[data-v='{note}']")  # noqa: B023
                page.click(f"#waves button[data-v='{wave}']")  # noqa: B023
                page.wait_for_timeout(150)  # noqa: B023
                return page.evaluate("(() => { const m = document.getElementById('lossmark'); const s = document.getElementById('wet').getBoundingClientRect(); "  # noqa: B023
                                     "const r = m.getBoundingClientRect(); return {shown: getComputedStyle(m).display !== 'none', at: (r.left - s.left - 8) / (s.width - 16), "
                                     "note: document.getElementById('lossnote').textContent}; })()")  # fmt: skip

            if marked:
                m = choose(marked[0], marked[1])
                c["loss_mark_shown_where_words_are_lost"] = (
                    m["shown"] and abs(m["at"] - marked[2]) < 0.03 and f"{marked[2]:.2f}" in m["note"]
                )
                c["loss_mark_example"] = f"{marked[0]} · {marked[1]}: {m['note'][:160]}"
                page.locator(".panel").first.screenshot(path=str(OUT / f"mark-{name}.png"))
            if clean:
                m = choose(clean[0], clean[1])
                c["no_mark_where_none_are_lost"] = not m["shown"] and "neither recogniser lost a word" in m["note"]
            if unmeasured:
                m = choose(unmeasured, "E2 saw")
                c["says_so_where_not_measured"] = not m["shown"] and "has not been through the recognisers" in m["note"]

            # the plain files and the films the page points at are there and load
            media = page.evaluate("[...document.querySelectorAll('audio, video')].map((m) => m.getAttribute('src'))")
            c["media_on_page"] = len(media)
            missing = [m for m in media if not (HERE / urllib.parse.unquote(m)).resolve().exists()]
            c["media_files_all_exist"] = not missing
            c["picks_on_page"] = page.locator(".picks .pick h3").count()
            first_pick = page.locator(".picks audio").first
            first_pick.evaluate("(m) => { m.preload = 'auto'; m.load(); }")
            page.wait_for_function("document.querySelector('.picks audio').readyState >= 2", timeout=20000)
            c["a_pick_loads_seconds"] = round(first_pick.evaluate("(m) => m.duration"), 2)
            page.close()
    finally:
        browser.close()
    res["ok"] = all(v for v in res["checks"].values() if isinstance(v, bool)) and not res["errors"]
    return res


def main():
    OUT.mkdir(exist_ok=True)
    names = sys.argv[1:] or ["chromium"]
    out = []
    with sync_playwright() as p:
        for name in names:
            try:
                r = run(p, name)
            except Exception as err:  # a browser build that this Playwright cannot drive is a finding, not a crash
                r = {"browser": name, "ok": False, "could_not_run": f"{type(err).__name__}: {str(err)[:400]}"}
            out.append(r)
            print(json.dumps(r, indent=1, ensure_ascii=False))
    (OUT / "page-check.json").write_text(json.dumps(out, indent=1, ensure_ascii=False) + "\n")
    return 0 if all(r["ok"] for r in out) else 1


if __name__ == "__main__":
    sys.exit(main())
