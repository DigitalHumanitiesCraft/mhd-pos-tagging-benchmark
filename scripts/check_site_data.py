"""Cross-check a `mhd-bench site-data` build against the committed analysis files.

    python scripts/check_site_data.py <site/data> [docs/analysis]

Compares the built files with `docs/analysis/v2-2026-12/*.json`,
`docs/analysis/2026-12-18/stats-raw.json` and the Holm text files on every
number both have, and prints one line per comparison with its set
("28 of 28 pairs equal"). Counts must be equal. Floats may differ by one part
in a billion: the last digits of a p-value depend on the platform (Windows
and Linux differ). Exit code 1 on any difference. Reads JSON only, no corpus
and no model call.
"""

from __future__ import annotations

import json
import math
import re
import sys
from pathlib import Path

failures = 0


def same(a: object, b: object) -> bool:
    """Equal, floats up to a relative difference of 1e-9, inside containers too."""
    if isinstance(a, float) and isinstance(b, float):
        return math.isclose(a, b, rel_tol=1e-9, abs_tol=0.0)
    if isinstance(a, (list, tuple)) and type(a) is type(b):
        return len(a) == len(b) and all(same(x, y) for x, y in zip(a, b, strict=True))
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(same(a[k], b[k]) for k in a)
    return a == b


def report(label: str, checks: list[tuple[str, object, object]]) -> None:
    """One line: how many of the checks agree. Each difference is listed."""
    global failures
    bad = [c for c in checks if not same(c[1], c[2])]
    print(f"{'OK  ' if not bad else 'FAIL'} {len(checks) - len(bad)} of {len(checks)} {label} equal")
    for name, expected, got in bad[:10]:
        print(f"       {name}: analysis file {expected!r}, site data {got!r}")
    if bad:
        failures += 1


def load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def p_text(value: float) -> str:
    return "<0.0001" if value < 0.0001 else f"{value:.4f}"


def holm_lines(path: Path) -> tuple[int, int, dict[frozenset, tuple]]:
    """(robust, pairs, {pair: (a, won, lost, diff, holm token, holm sentence, robust)}) of a holm-all-pairs text."""
    lines = path.read_text(encoding="utf-8").splitlines()
    head = re.search(r"robust .*: (\d+) of (\d+)", lines[1])
    assert head, lines[1]
    rows = {}
    row = re.compile(
        r"^\s+(\S+) > (\S+): diff ([+-][\d.]+) pp, won (\d+), lost (\d+), raw p (\S+), "
        r"Holm token (\S+), Holm sentence (\S+), (robust|-)$"
    )
    for line in lines[2:]:
        m = row.match(line)
        assert m, line
        a, b, diff, won, lost, _raw, h_token, h_sentence, mark = m.groups()
        rows[frozenset((a, b))] = (a, int(won), int(lost), diff, h_token, h_sentence, mark == "robust")
    return int(head.group(1)), int(head.group(2)), rows


def main(site: Path, analysis: Path) -> int:
    v2 = analysis / "v2-2026-12"
    meta = load(site / "meta.json")
    board = load(site / "leaderboard.json")["groups"]
    runs_of = {g: {r["id"]: r for r in board[g]["runs"]} for g in board}

    # --- benchmark constants and the run files
    b = meta["benchmark"]
    print(f"benchmark: {b['documents']} documents, {b['tokens_evaluable']} evaluable tokens, "
          f"{b['tokens_va']} VA*, {b['sentences']} sentences, input form version {b['input_form_version']}")
    run_files = {p.stem: load(p) for p in sorted((site / "runs").glob("*.json"))}
    report("run files with 235 truncated tokens", [
        (n, 235, r["truncated_v1"]["tokens"]) for n, r in run_files.items()])
    report("run files with 310 VA* tokens", [(n, 310, r["va"]["tokens"]) for n, r in run_files.items()])
    report("run files whose per-document correct tokens add up to the leaderboard",
           [(rid, run["correct"], sum(d["correct"] for d in run_files[rid.replace("/", "__", 1)]["per_document"]))
            for g in runs_of for rid, run in runs_of[g].items()])
    report("run files whose truncated and rest tokens add up to the leaderboard", [
        (rid, run["correct"],
         run_files[rid.replace("/", "__", 1)]["truncated_v1"]["correct"] + run_files[rid.replace("/", "__", 1)]["rest"]["correct"])
        for g in runs_of for rid, run in runs_of[g].items()])

    # --- correct tokens and the paired counts against the stats files
    for name, group, holm in (
        ("stats-c200-raw.json", "v2-c200", "holm-all-pairs-c200-raw.txt"),
        ("stats-c2000-raw.json", "v2-c2000", "holm-all-pairs-c2000-raw.txt"),
    ):
        stats = load(v2 / name)
        mine = runs_of[group]
        report(f"run sets of {group} (names in {name})", [
            ("runs", sorted(f"{group}/{r['name']}" for r in stats["stats"]["runs"]), sorted(mine))])
        report(f"runs of {group} (correct tokens, {name})", [
            (r["name"], r["correct"], mine.get(f"{group}/{r['name']}", {}).get("correct"))
            for r in stats["stats"]["runs"]])
        report(f"runs of {group} (macro F1, {name})", [
            (a["name"], a["macro_f1"], mine[f"{group}/{a['name']}"]["macro_f1"]) for a in stats["adapters"]])
        theirs = {frozenset((p["a"], p["b"])): p
                  for fam in stats["stats"]["families"] for p in fam["pairs"]}
        pairs = {frozenset((p["a"].split("/", 1)[1], p["b"].split("/", 1)[1])): p for p in board[group]["pairs"]}
        report(f"pair sets of {group} (names in {name})", [
            ("pairs", sorted(map(sorted, theirs)), sorted(map(sorted, pairs)))])
        report(f"pairs of {group} (won and lost, {name})", [
            (sorted(k), (t["n10"], t["n01"]) if t["a"] == mine_p["a"].split("/", 1)[1] else (t["n01"], t["n10"]),
             (mine_p["n_a_only"], mine_p["n_b_only"]))
            for k, t in theirs.items() for mine_p in [pairs[k]]])
        report(f"pairs of {group} (raw McNemar p and raw sentence p)", [
            (sorted(k), (t["p_mcnemar"], t["p_sentence"]), (pairs[k]["p_mcnemar"], pairs[k]["sentence"]["p"]))
            for k, t in theirs.items()])
        robust, total, rows = holm_lines(v2 / holm)
        report(f"pairs of {group} against {holm} (orientation, won, lost, diff, Holm, robust)", [
            (sorted(k), (a, won, lost, diff, h_t, h_s, rob),
             (p["a"].split("/", 1)[1], p["n_a_only"], p["n_b_only"], f"{p['diff_pp']:+.2f}",
              p_text(p["p_holm"]), p_text(p["sentence"]["p_holm"]), p["robust"]))
            for k, (a, won, lost, diff, h_t, h_s, rob) in rows.items() for p in [pairs[k]]])
        got_robust = board[group]["robust_pairs"]
        report(f"{group} robust pairs: {got_robust} of {board[group]['family_size']}, text says {robust} of {total}",
               [(group, (robust, total), (got_robust, board[group]["family_size"]))])
        va = load(v2 / name.replace("raw", "va-excluded"))
        report(f"va-excluded accuracy of {group} (correct of tokens)", [
            (r["name"], (r["correct"], r["tokens"]),
             (mine[f"{group}/{r['name']}"]["va_excluded"]["correct"], mine[f"{group}/{r['name']}"]["va_excluded"]["tokens"]))
            for r in va["stats"]["runs"]])

    qwen = load(v2 / "local-qwen.json")["adapters"][0]
    mine = runs_of["v2-c20-local"]["v2-c20-local/qwen2.5-14b"]
    report("local model (accuracy, macro F1, tokens)", [
        ("qwen2.5:14b", (qwen["accuracy"], qwen["macro_f1"], qwen["evaluated_tokens"]),
         (mine["accuracy"], mine["macro_f1"], mine["tokens"]))])

    # --- the December runs
    paper = load(analysis / "2026-12-18" / "stats-raw.json")["stats"]
    mine_paper = {**runs_of["paper-c200"], **runs_of["paper-c2000"]}
    report(f"December runs (correct tokens of {len(paper['runs'])} runs)", [
        (r["name"], r["correct"], next((v["correct"] for k, v in mine_paper.items() if k.split("/", 1)[1] == r["name"]), None))
        for r in paper["runs"]])
    paper_pairs = {frozenset((p["a"], p["b"])): p
                   for fam in paper["families"] if fam["kind"] == "group" for p in fam["pairs"]}
    mine_pairs = {frozenset((p["a"].split("/", 1)[1], p["b"].split("/", 1)[1])): p
                  for g in ("paper-c200", "paper-c2000") for p in board[g]["pairs"]}
    report("December pairs inside a configuration (won, lost, McNemar p, Holm token, Holm sentence, robust)", [
        (sorted(k), (t["n10"], t["n01"], t["p_mcnemar"], t["holm_token"], t["holm_sentence"], t["robust"]),
         (mine_pairs[k]["n_a_only"], mine_pairs[k]["n_b_only"], mine_pairs[k]["p_mcnemar"],
          mine_pairs[k]["p_holm"], mine_pairs[k]["sentence"]["p_holm"], mine_pairs[k]["robust"]))
        for k, t in paper_pairs.items()])

    # --- VA* tokens and VEX audit
    for name, group in (("vex-audit-c200.json", "v2-c200"), ("vex-audit-c2000.json", "v2-c2000")):
        audit = load(v2 / name)
        report(f"VA* tokens of {group} (tokens, tagged VRB, tagged VEX)", [
            (r["name"], (audit["va_tokens"], r["va_predicted"].get("VRB", 0), r["va_predicted"].get("VEX", 0)),
             (run_files[f"{group}__{r['name']}"]["va"]["tokens"], run_files[f"{group}__{r['name']}"]["va"]["predicted_vrb"],
              run_files[f"{group}__{r['name']}"]["va"]["predicted_vex"]))
            for r in audit["runs"]])

    # --- deltas
    deltas = load(site / "deltas.json")
    fields = ("tokens", "before_correct", "after_correct", "changed", "won", "lost", "wrong_to_other_wrong")
    for name, key, split in (
        ("delta-parser-c200.json", "parser", True), ("delta-parser-c2000.json", "parser", True),
        ("delta-chunk.json", "chunk", False), ("delta-route-opus.json", "route", False),
    ):
        theirs = load(v2 / name)["pairs"]
        mine_rows = [r for r in deltas[key] if key != "parser" or r["chunk_size"] == (200 if "c200" in name and "c2000" not in name else 2000)]
        checks: list[tuple[str, object, object]] = [("pair count", len(theirs), len(mine_rows))]
        for t, m in zip(theirs, mine_rows, strict=False):
            checks.append((f"{t['before']} -> {t['after']} ids", True,
                           m["before"].endswith("/" + t["before"]) and m["after"].endswith("/" + t["after"])))
            for subset in ("all", "truncated", "rest") if split else ("all",):
                got = m if subset == "all" else m[subset]
                checks.append((f"{t['after']} {subset}", tuple(t[subset][f] for f in fields) + (t[subset]["p_mcnemar"],),
                               tuple(got[f] for f in fields) + (got["p_mcnemar"],)))
        report(f"comparisons of {name} (pair count, ids, then tokens, correct, changed, won, lost, other and "
               f"McNemar p of {'all, truncated and rest' if split else 'all tokens'})", checks)

    # --- repeats
    variance = {m["model"]: m for m in load(site / "variance.json")["models"]}
    for model in sorted(variance):
        theirs = load(v2 / f"repeats-{model}.json")["summary"]
        mine_s = variance[model]["summary"]
        report(f"repeats of {model} (correct per run, agreement, all-same, flip)", [
            ("runs", [(r["name"], r["correct"]) for r in theirs["runs"]], [(r["name"], r["correct"]) for r in mine_s["runs"]]),
            ("pairwise", [(p["a"], p["b"], p["same"]) for p in theirs["pairwise_agreement"]],
             [(p["a"], p["b"], p["same"]) for p in mine_s["pairwise_agreement"]]),
            ("all_same", (theirs["all_same"]["count"], theirs["all_same"]["correct"]),
             (mine_s["all_same"]["count"], mine_s["all_same"]["correct"])),
            ("flip", theirs["flip"]["count"], mine_s["flip"]["count"]),
        ])
    checks = []
    for pair in ("1-2", "1-3", "2-3"):
        theirs = load(v2 / f"delta-repeats-{pair}.json")["pairs"]
        for t in theirs:
            m = next(p for p in variance[t["before"]]["pairs"] if (p["before"], p["after"]) == tuple(f"rep-{k}" for k in pair.split("-")))
            checks.append((f"{t['before']} rep {pair}", tuple(t["all"][f] for f in fields) + (t["all"]["p_mcnemar"],),
                           tuple(m[f] for f in fields) + (m["p_mcnemar"],)))
    report("repetition pairs (changed, won, lost, McNemar p)", checks)

    # --- review sets
    theirs = load(v2 / "review-sets.json")
    report("review-set files (whole content)", [("review-sets.json", theirs, load(site / "review_sets.json"))])
    n_sets = sum(len(g["sets"]) for g in theirs["gold"].values())
    report(f"review sets ({n_sets} sets in both gold modes, flagged and rates)", [
        (f"{mode} {s['name']}", s, mine_s)
        for mode, g in theirs["gold"].items()
        for s, mine_s in zip(g["sets"], load(site / "review_sets.json")["gold"][mode]["sets"], strict=True)])

    # --- token files: decode the predictions and count the right tokens per run
    right: dict[str, int] = {}
    n_tokens = n_f1 = n_va = 0
    for doc in meta["documents"]:
        tf = load(site / "tokens" / f"{doc['id']}.json")
        for sentence in tf["sentences"]:
            for tok in sentence:
                if "p" in tok:
                    n_tokens += 1
                    n_f1 += "f1" in tok
                    n_va += "va" in tok
                    for run_id, idx in zip(tf["runs"], tok["p"], strict=True):
                        right[run_id] = right.get(run_id, 0) + (tf["tags"][idx] == tok["g"])
    report(f"runs decoded from the token files (right tokens of {n_tokens} per run, "
           f"{len(right)} runs)", [
        (rid, run["correct"], right.get(rid)) for g in runs_of for rid, run in runs_of[g].items()])
    report("repetitions 2 and 3 decoded from the token files", [
        (f"{r['name']} {model}", r["correct"], right.get(f"variance/{r['name']}/{model}"))
        for model in sorted(variance) for r in variance[model]["summary"]["runs"] if r["name"] != "rep-1"])
    report("counts in the token files (evaluable, truncated, VA* tokens: 7531, 235, 310)", [
        ("counts", (b["tokens_evaluable"], 235, b["tokens_va"]), (n_tokens, n_f1, n_va))])
    print("FAILED" if failures else "all comparisons equal")
    return 1 if failures else 0


if __name__ == "__main__":
    if len(sys.argv) not in (2, 3):
        sys.exit(__doc__)
    sys.exit(main(Path(sys.argv[1]), Path(sys.argv[2]) if len(sys.argv) == 3 else Path("docs/analysis")))
