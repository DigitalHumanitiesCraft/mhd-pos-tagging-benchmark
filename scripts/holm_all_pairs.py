"""Holm correction over all pairs of a `compare --stats` file as one family.

    python scripts/holm_all_pairs.py docs/analysis/v2-2026-12/stats-c200-raw.json

`compare --stats` corrects within each configuration group and within the
planned contrasts. When the groups only differ in how a preset passes the
system prompt, the question "which run is better" is one family, and this
script applies the stricter correction: every tested pair of the file, token
and sentence level, with the same rule for "robust" as the command.
"""

from __future__ import annotations

import json
import sys
from itertools import combinations
from pathlib import Path

from mhd_pos_benchmark.evaluation.significance import holm_adjust


def _p(value: float) -> str:
    return "<0.0001" if value < 0.0001 else f"{value:.4f}"


def main(path: str) -> int:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    stats = data["stats"]
    alpha = stats["alpha"]
    runs = [r["name"] for r in stats["runs"]]
    # Pairs are compared by run name, so a name may stand for one run only.
    if len(set(runs)) != len(runs):
        twice = sorted({name for name in runs if runs.count(name) > 1})
        print(f"ERROR: run name listed twice: {', '.join(twice)}", file=sys.stderr)
        return 1
    rows = [pair for family in stats["families"] for pair in family["pairs"]]
    expected = {frozenset(pair) for pair in combinations(runs, 2)}
    distinct = {frozenset((r["a"], r["b"])) for r in rows}
    if len(distinct) != len(rows):
        print(f"ERROR: {len(rows) - len(distinct)} pair(s) tested twice", file=sys.stderr)
        return 1
    # Compare the pairs, not their number: a wrong pair can hide a missing one.
    foreign = [f"{r['a']}:{r['b']}" for r in rows if frozenset((r["a"], r["b"])) not in expected]
    if foreign:
        print(f"ERROR: not a pair of two different runs of this file: {', '.join(foreign)}",
              file=sys.stderr)
        return 1
    missing = [f"{a}:{b}" for a, b in combinations(runs, 2) if frozenset((a, b)) not in distinct]
    if missing:
        print(f"ERROR: {len(rows)} pairs tested, {len(expected)} possible for {len(runs)} runs, "
              f"add with --contrasts {','.join(missing)}", file=sys.stderr)
        return 1
    token = holm_adjust([r["p_mcnemar"] for r in rows])
    sentence = holm_adjust([r["p_sentence"] for r in rows])
    table = sorted(zip(rows, token, sentence, strict=True), key=lambda t: t[1])
    robust = [t for t in table if t[1] < alpha and t[2] < alpha]
    print(f"{len(rows)} pairs of {len(runs)} runs as one Holm family, "
          f"{stats['tokens']} tokens, gold={stats['gold']}, alpha={alpha}")
    print(f"robust (Holm < {alpha} at token and sentence level): {len(robust)} of {len(rows)}")
    for row, p_token, p_sentence in table:
        mark = "robust" if p_token < alpha and p_sentence < alpha else "-"
        # A planned contrast keeps the order it was named in: put the better run first.
        a, b, won, lost, diff = row["a"], row["b"], row["n10"], row["n01"], row["diff"]
        if diff < 0:
            a, b, won, lost, diff = b, a, lost, won, -diff
        print(f"  {a} > {b}: diff {diff * 100:+.2f} pp, won {won}, lost {lost}, "
              f"raw p {_p(row['p_mcnemar'])}, Holm token {_p(p_token)}, "
              f"Holm sentence {_p(p_sentence)}, {mark}")
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    sys.exit(main(sys.argv[1]))
