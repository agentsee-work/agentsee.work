#!/usr/bin/env python3
"""Check round4/index.html in headless Chromium, from file://: every player loads its file and plays
(the element's time advances). A page opened from a file may not read the samples of its own players (the
browser hands an analyser silence), so that each file holds sound at the show's level is measured here
from the file itself. Writes check/index-check.json.

    ../../venv-voice/bin/python check_index.py
"""

import glob
import json
import os
import pathlib
import sys

from playwright.sync_api import sync_playwright

HERE = pathlib.Path(__file__).resolve().parent
JS = """async (i) => {
  const m = document.querySelectorAll('audio')[i];
  m.preload = 'auto'; m.load();
  await new Promise((ok, no) => { m.oncanplay = ok; m.onerror = () => no(new Error('cannot load ' + m.src)); setTimeout(() => no(new Error('timeout ' + m.src)), 15000); });
  m.currentTime = 2; await m.play();
  await new Promise((r) => setTimeout(r, 1500));
  const t = m.currentTime; m.pause();
  return {src: m.getAttribute('src'), duration: m.duration, advanced: t - 2, error: m.error ? m.error.code : null, muted: m.muted, volume: m.volume};
}"""


def main():
    exe = sorted(glob.glob(os.path.expanduser("~/.cache/ms-playwright/chromium-*/chrome-linux*/chrome")))
    res = {"errors": [], "players": []}
    with sync_playwright() as p:
        b = p.chromium.launch(
            headless=True, executable_path=exe[-1], args=["--autoplay-policy=no-user-gesture-required"]
        )
        res["version"] = b.version
        for scheme in ("light", "dark"):
            page = b.new_page(color_scheme=scheme, viewport={"width": 1100, "height": 900})
            reqs = []
            page.on("request", lambda r: reqs.append(r.url))  # noqa: B023
            page.on("pageerror", lambda e: res["errors"].append(str(e)))
            page.goto((HERE / "index.html").as_uri())
            page.screenshot(path=str(HERE / "check" / f"index-{scheme}.png"), full_page=True)
            if scheme == "light":
                n = page.locator("audio").count()
                for i in range(n):
                    res["players"].append(page.evaluate(JS, i))
                res["no_network"] = all(u.startswith("file://") for u in reqs)
            page.close()
        b.close()
    import r4lib  # noqa: F401
    import r3lib
    import soundfile as sf

    for x in res["players"]:
        y, sr = sf.read(HERE / x["src"], dtype="float32")
        x["file_lufs"] = round(r3lib.lufs(y, sr) - r3lib.PY_OFFSET, 2)
        x["file_true_peak_db"] = round(r3lib.true_peak_db(y), 2)
        x["file_seconds"] = round(len(y) / sr, 3)
    res["players_on_page"] = len(res["players"])
    res["ok"] = (
        bool(res["players"])
        and not res["errors"]
        and res["no_network"]
        and all(
            x["advanced"] > 1.0
            and not x["error"]
            and not x["muted"]
            and x["volume"] == 1
            and abs(x["duration"] - x["file_seconds"]) < 0.05
            and abs(x["file_lufs"] + 16) <= 0.3
            and x["file_true_peak_db"] <= -1.0
            for x in res["players"]
        )
    )
    (HERE / "check" / "index-check.json").write_text(json.dumps(res, indent=1) + "\n")
    print(json.dumps(res, indent=1))
    return 0 if res["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
