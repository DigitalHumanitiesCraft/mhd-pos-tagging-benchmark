"""Open every view of the front end in a headless browser and check it.

    pip install playwright && playwright install chromium
    mhd-bench site-data --out site/data
    python scripts/check_site.py [--shots DIR]

Checks per view and window width: no console error, no failed request, no
request to another host, no sideways scrolling of the page, every table has
column headers, no "undefined" or "NaN" in the text. Then it compares what the
page shows with site/data: every cell of the result tables, of the pair tables
(for each selected model), of the repeat, setup and review tables, and the word
counts in the reading view. Exit 1 on any difference.
"""

from __future__ import annotations

import argparse
import functools
import http.server
import json
import re
import sys
import threading
from pathlib import Path

from playwright.sync_api import TimeoutError as PlaywrightTimeout
from playwright.sync_api import sync_playwright

SITE = Path(__file__).resolve().parent.parent / "site"
WIDTHS = {"wide": 1280, "narrow": 390}
VIEWS = {
    "start": "",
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


def pct(v: float, digits: int = 2) -> str:
    return f"{v * 100:.{digits}f}%"


def signed(v: float) -> str:
    return f"{v:+.2f}".replace("-", "\u2212")


def number(text: str) -> str:
    """Cell text with one kind of minus sign and without spaces at the ends."""
    return text.strip().replace("-", "\u2212") if re.fullmatch(r"\s*-[\d.]+\s*", text) else text.strip()


def name(run_id: str) -> str:
    return run_id.split("/")[-1]


def table_cells(page, selector: str) -> list[list[str]]:
    rows = page.eval_on_selector_all(
        f"{selector} tbody tr:not(.detail)", "rows => rows.map(r => [...r.children].map(c => c.innerText))")
    return [[number(c) for c in row] for row in rows]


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
                for view, target in VIEWS.items():
                    where = f"{view}/{label}/{scheme}"
                    events.clear()
                    page.goto("about:blank")
                    page.goto(f"{base}#{target}")
                    page.wait_for_selector("main h1:visible")
                    page.evaluate("document.fonts.ready")
                    text = page.inner_text("main")
                    shown = page.locator("main h1:visible").count()
                    check(shown == 1, f"{where}: {shown} main headings")
                    check(not events, f"{where}: {events}")
                    check("undefined" not in text and "NaN" not in text, f"{where}: undefined or NaN in the text")
                    check("could not be loaded" not in text, f"{where}: {text[:200]}")
                    over = page.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth")
                    check(over <= 0, f"{where}: page is {over}px wider than the window")
                    bare = page.evaluate("[...document.querySelectorAll('main .scroll table')].filter(t => !t.querySelector('thead th[scope=col]')).length")
                    check(bare == 0, f"{where}: {bare} tables without column headers")
                    if args.shots:
                        page.screenshot(path=args.shots / f"{view}-{label}-{scheme}.png", full_page=True)
                page.close()

        # The start page: no data file needed, the button copies the whole text,
        # every link inside the page leads to a view
        context = browser.new_context(permissions=["clipboard-read", "clipboard-write"])
        page = context.new_page()
        wanted: list[str] = []
        page.on("request", lambda r: wanted.append(r.url) if "/data/" in r.url else None)
        page.goto(base)
        page.wait_for_selector("#start h1")
        page.wait_for_load_state("networkidle")
        check(not wanted, f"start page loads data: {wanted}")
        page.locator("button.copy").click()
        page.wait_for_function("document.querySelector('button.copy').textContent === 'Copied'")
        copied = page.evaluate("navigator.clipboard.readText()").replace("\r\n", "\n")
        check(copied == page.locator("#agent-text").text_content().strip(), "the button copies another text")
        for target in page.eval_on_selector_all("a[href^='#']:not(.skip)", "a => [...new Set(a.map(x => x.getAttribute('href')))]"):
            view = target[1:].split("?")[0]
            page.goto("about:blank")
            page.goto(base + target)
            page.wait_for_selector("main h1:visible")
            current = page.eval_on_selector_all("header a[aria-current]", "a => a.flatMap(x => x.dataset.view.split(' '))")
            check(view in current, f"link {target} opens another view")
        context.close()
        print("start page works without data")

        # The numbers on the page against the data files
        page = browser.new_page(viewport={"width": 1280, "height": 900})
        board = load("leaderboard.json")
        runs_seen = pair_rows = 0
        for key, group in board["groups"].items():
            page.goto("about:blank")
            page.goto(f"{base}#results?group={key}")
            page.wait_for_selector("#view h1")
            robust = {frozenset((q["a"], q["b"])) for q in group["pairs"] if q["robust"]}
            want = []
            for r in group["runs"]:
                row = [r["model"], pct(r["accuracy"])]
                if group["pairs"]:
                    row.append("highest score" if r["id"] == group["best"]
                               else "behind" if frozenset((r["id"], group["best"])) in robust else "too close to call")
                want.append([*row, pct(r["va_excluded"]["correct"] / r["va_excluded"]["tokens"]), f"{r['macro_f1']:.3f}"])
            # column 2 is the plot, the last one the run time
            cells = [[*row[:2], *row[3:-1]] for row in table_cells(page, "#view section:first-of-type")]
            check(cells == want, f"{key}: page shows {cells}, data say {want}")
            runs_seen += len(cells)
            for r in group["runs"] if group["pairs"] else []:
                page.goto("about:blank")
                page.goto(f"{base}#results?group={key}&vs={r['id']}")
                page.wait_for_selector("#view h1")
                want = []
                for other in group["runs"]:
                    q = next((q for q in group["pairs"] if {q["a"], q["b"]} == {r["id"], other["id"]}), None)
                    if q is None:
                        continue
                    diff = (r["correct"] - other["correct"]) / r["tokens"] * 100
                    only = {q["a"]: q["n_a_only"], q["b"]: q["n_b_only"]}
                    verdict = ("better" if diff > 0 else "worse") if q["robust"] else "too close to call"
                    want.append([name(other["id"]), signed(diff), str(only[r["id"]]), str(only[other["id"]]), verdict])
                cells = [[*row[:4], row[-1]] for row in table_cells(page, "#view section:nth-of-type(2)")]
                check(cells == want, f"{key}, {r['id']} against the others: page shows {cells}, data say {want}")
                pair_rows += len(cells)
        print(f"result tables equal the data: {runs_seen} runs in {len(board['groups'])} groups, {pair_rows} pair rows")

        page.goto("about:blank")
        page.goto(f"{base}#results")
        page.wait_for_selector("#variance")
        # A table in a closed <details> has no visible text.
        page.eval_on_selector_all("#view details", "a => a.forEach(x => { x.open = true; })")
        want = []
        for m in load("variance.json")["models"]:
            acc = [r["correct"] / r["tokens"] for r in m["summary"]["runs"]]
            same = m["summary"]["all_same"]
            want.append([m["model"], pct(min(acc)), pct(max(acc)), f"{(max(acc) - min(acc)) * 100:.2f}",
                         f"{same['count']:,} of {same['tokens']:,}"])
        cells = [[row[0], *row[2:]] for row in table_cells(page, "#variance")]
        check(cells == want, f"three runs: page shows {cells}, data say {want}")
        deltas = load("deltas.json")
        want = [[pct(d["before_correct"] / d["tokens"]), pct(d["after_correct"] / d["tokens"]),
                 signed((d["after_correct"] - d["before_correct"]) / d["tokens"] * 100), str(d["won"]), str(d["lost"])]
                for part in ("chunk", "route", "parser") for d in deltas[part]]
        cells = [row[1:-1] for row in table_cells(page, "#variance + section")]
        check(cells == want, f"setup tables: page shows {cells}, data say {want}")
        print(f"repeat and setup tables equal the data: {len(want)} setup rows")

        page.goto(f"{base}#errors")
        page.wait_for_function("document.querySelector('#view h1').innerText.startsWith('Where')")
        review = load("review_sets.json")
        want = []
        for found in review["gold"]["va-excluded"]["sets"]:
            ref = found["references"][0]
            path = review["runs"][ref["run"]]
            rep = re.search(r"rep-(\d)", path)
            want.append([found["name"], name(path) + (f", run {rep[1]}" if rep else ""), str(ref["flagged"]),
                         str(ref["flagged_errors"]), pct(ref["flagged_errors"] / ref["flagged"], 1),
                         pct(ref["flagged_errors"] / ref["reference_errors"], 1)])
        cells = table_cells(page, "#view > section:last-of-type")
        check(cells == want, f"review table: page shows {cells}, data say {want}")
        print(f"review table equals the data: {len(want)} rows")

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
