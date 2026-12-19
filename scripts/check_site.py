"""Open every view of the front end in a headless browser and check it.

    pip install playwright && playwright install chromium
    mhd-bench site-data --out site/data
    python scripts/check_site.py [--shots DIR]

Checks per view and window width: no console error, no failed request, no
request to another host, no sideways scrolling of the page, every table has
column headers, no "undefined" or "NaN" in the text. Then it compares what the
page shows with site/data: accuracy of every run in every group, the verdicts
of the pair table, and the word counts in the reading view. Exit 1 on any
difference.
"""

from __future__ import annotations

import argparse
import functools
import http.server
import json
import sys
import threading
from pathlib import Path

from playwright.sync_api import TimeoutError as PlaywrightTimeout
from playwright.sync_api import sync_playwright

SITE = Path(__file__).resolve().parent.parent / "site"
WIDTHS = {"wide": 1280, "narrow": 390}
VIEWS = {
    "results": "results",
    "results-paper": "results?group=paper-c200",
    "results-local": "results?group=v2-c20-local",
    "errors": "errors",
    "text": "text",
    "text-errors": "text?doc=M114&run=v2-c2000/gpt-6.3-astra&only=errors",
    "about": "about",
}


class Quiet(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *args) -> None:
        pass


def load(name: str):
    return json.loads((SITE / "data" / name).read_text(encoding="utf-8"))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--shots", type=Path, help="write a screenshot of every view here")
    args = ap.parse_args()
    if not (SITE / "data" / "meta.json").exists():
        print("site/data is missing. Run: mhd-bench site-data --out site/data", file=sys.stderr)
        return 1
    if args.shots:
        args.shots.mkdir(parents=True, exist_ok=True)

    handler = functools.partial(Quiet, directory=str(SITE))
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_port}/"
    problems: list[str] = []
    checks = 0

    def check(ok: bool, message: str) -> None:
        nonlocal checks
        checks += 1
        if not ok:
            problems.append(message)

    with sync_playwright() as p:
        browser = p.chromium.launch()
        for scheme in ("light", "dark"):
            for label, width in WIDTHS.items():
                page = browser.new_page(viewport={"width": width, "height": 900}, color_scheme=scheme)
                events: list[str] = []
                page.on("console", lambda m, e=events: e.append(m.text) if m.type == "error" else None)
                page.on("pageerror", lambda x, e=events: e.append(str(x)))
                page.on("requestfailed", lambda r, e=events: e.append(f"failed {r.url}"))
                page.on("request", lambda r, e=events: None if r.url.startswith(base) else e.append(f"foreign {r.url}"))
                for name, target in VIEWS.items():
                    where = f"{name}/{label}/{scheme}"
                    events.clear()
                    page.goto("about:blank")
                    page.goto(f"{base}#{target}")
                    page.wait_for_selector("#view h1")
                    page.evaluate("document.fonts.ready")
                    text = page.inner_text("#view")
                    check(not events, f"{where}: {events}")
                    check("undefined" not in text and "NaN" not in text, f"{where}: undefined or NaN in the text")
                    check("could not be loaded" not in text, f"{where}: {text[:200]}")
                    over = page.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth")
                    check(over <= 0, f"{where}: page is {over}px wider than the window")
                    bare = page.evaluate("[...document.querySelectorAll('#view .scroll table')].filter(t => !t.querySelector('thead th[scope=col]')).length")
                    check(bare == 0, f"{where}: {bare} tables without column headers")
                    if args.shots:
                        page.screenshot(path=args.shots / f"{name}-{label}-{scheme}.png", full_page=True)
                page.close()

        # The numbers on the page against the data files
        page = browser.new_page(viewport={"width": 1280, "height": 900})
        board = load("leaderboard.json")
        runs_seen = 0
        for key, group in board["groups"].items():
            page.goto("about:blank")
            page.goto(f"{base}#results?group={key}")
            page.wait_for_selector("#view h1")
            cells = page.eval_on_selector_all(
                "#view section:first-of-type tbody tr:not(.detail)",
                "rows => rows.map(r => [r.querySelector('th').innerText.trim(), r.querySelector('td.strong').innerText.trim()])")
            want = [[r["model"], f"{r['accuracy'] * 100:.2f}%"] for r in group["runs"]]
            check(cells == want, f"{key}: page shows {cells}, data say {want}")
            runs_seen += len(cells)
            if group["pairs"]:
                verdicts = page.eval_on_selector_all(
                    "#view section:nth-of-type(2) tbody tr",
                    "rows => rows.map(r => [r.querySelector('th').innerText.trim(), r.lastElementChild.innerText.trim()])")
                best = group["best"]
                want_v = {}
                for q in group["pairs"]:
                    if best in (q["a"], q["b"]):
                        other = (q["b"] if q["a"] == best else q["a"]).split("/")[1]
                        want_v[other] = "better" if q["robust"] else "too close to call"
                check(dict(verdicts) == want_v, f"{key}: verdicts {verdicts}, data say {want_v}")
        print(f"accuracy on the page equals the data: {runs_seen} runs in {len(board['groups'])} groups")

        docs = load("meta.json")["documents"]
        for d in docs:
            data = load(f"tokens/{d['id']}.json")
            run = board["groups"]["v2-c200"]["best"]
            i = data["runs"].index(run)
            words = [t for sent in data["sentences"] for t in sent if "p" in t]
            right = sum(data["tags"][t["p"][i]] == t["g"] for t in words)
            page.goto("about:blank")
            page.goto(f"{base}#text?doc={d['id']}&run={run}")
            page.wait_for_selector("#view h1")
            while page.locator(".more:visible").count():
                page.locator(".more").click()
            shown = page.locator("button.gl:not(.plain)").count()
            red = page.locator("button.gl.wrong").count()
            check(shown == len(words) and red == len(words) - right,
                  f"{d['id']}: {shown} words and {red} errors shown, data say {len(words)} and {len(words) - right}")
        print(f"reading view shows every scored word and every error: {len(docs)} texts")

        # Keyboard: a word opens its panel, a filter keeps the focus
        page.goto("about:blank")
        page.goto(f"{base}#text")
        page.wait_for_selector("button.gl")
        page.locator("button.gl:not(.plain)").first.focus()
        page.keyboard.press("Enter")
        check(page.locator(".word-panel h2").count() == 1, "Enter on a word does not open its panel")
        page.locator(".filters select").first.focus()
        page.locator(".filters select").first.select_option(docs[1]["id"])
        page.wait_for_function("t => document.querySelector('#view h1').innerText === t", arg=docs[1]["title"])
        check(page.evaluate("document.activeElement.tagName") == "SELECT", "focus is lost after a filter change")

        # On a phone the panel is a sheet at the bottom. It must not hide the word.
        phone = browser.new_page(viewport={"width": 390, "height": 844})
        phone.goto(f"{base}#text")
        phone.wait_for_selector("button.gl.wrong")
        phone.locator("button.gl.wrong").first.click()
        try:
            phone.wait_for_function(
                "document.querySelector('button.gl[aria-pressed=true]').getBoundingClientRect().bottom"
                " <= document.querySelector('.word-panel').getBoundingClientRect().top", timeout=3000)
            covered = False
        except PlaywrightTimeout:
            covered = True
        check(not covered, "phone: the panel covers the selected word")
        browser.close()
    server.shutdown()

    for x in problems:
        print("PROBLEM", x)
    print(f"{checks - len(problems)} of {checks} checks passed")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
