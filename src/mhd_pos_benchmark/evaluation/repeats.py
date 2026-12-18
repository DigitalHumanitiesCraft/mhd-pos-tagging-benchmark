"""Run-to-run variance: summarise repeated, complete runs of one configuration.

A model call is not deterministic, so one run is one draw. `evaluate --repeats N`
makes N complete runs, and these pure functions say how far they scatter:
accuracy per run, its spread, how often two runs agree token by token, and how
many tokens are stable or flip between right and wrong.

Pure functions, no click and no I/O. Every run must score exactly the same
tokens in the same order, otherwise the comparison would be of different texts
and the function raises ValueError.
"""

from __future__ import annotations

import math
from itertools import combinations

from mhd_pos_benchmark.evaluation.comparator import AlignmentResult


def _flatten(alignments: list[AlignmentResult]) -> tuple[list[str], list[str], list[str]]:
    """Token keys (document:token), gold tags and predicted tags, in order."""
    keys: list[str] = []
    gold: list[str] = []
    pred: list[str] = []
    for a in alignments:
        for pair in a.pairs:
            keys.append(f"{a.document_id}:{pair.token_id}")
            gold.append(pair.gold)
            pred.append(pair.predicted)
    return keys, gold, pred


def _share(count: int, total: int) -> float:
    return count / total if total else 0.0


def summarize_repeats(
    names: list[str], alignments_by_run: list[list[AlignmentResult]]
) -> dict:
    """Spread of N >= 2 runs over the same tokens.

    `names[i]` labels `alignments_by_run[i]`. Raises ValueError for fewer than
    two runs, for names and runs of different length, and when two runs do not
    cover the same tokens, gold tags and order (the first difference is named).
    """
    if len(names) != len(alignments_by_run):
        raise ValueError(
            f"{len(names)} names for {len(alignments_by_run)} runs"
        )
    n = len(names)
    if n < 2:
        raise ValueError(f"Variance needs at least 2 runs, got {n}")

    flat = [_flatten(a) for a in alignments_by_run]
    keys, gold, _ = flat[0]
    if not keys:
        raise ValueError(f"{names[0]}: no evaluated tokens")
    for name, (k, g, _p) in zip(names[1:], flat[1:]):
        if k != keys:
            raise ValueError(
                f"{name} does not cover the same tokens as {names[0]} "
                f"({len(k)} against {len(keys)} tokens)"
            )
        if g != gold:
            raise ValueError(f"{name} has other gold tags than {names[0]}")
    total = len(keys)
    preds = [p for _k, _g, p in flat]

    runs = []
    correct_by_run: list[list[bool]] = []
    for name, pred in zip(names, preds):
        ok = [p == g for p, g in zip(pred, gold)]
        correct_by_run.append(ok)
        correct = sum(ok)
        runs.append({
            "name": name, "correct": correct, "tokens": total,
            "accuracy": correct / total,
        })

    accs = [r["accuracy"] for r in runs]
    mean = sum(accs) / n
    sd = math.sqrt(sum((a - mean) ** 2 for a in accs) / (n - 1))

    pairwise = []
    for i, j in combinations(range(n), 2):
        same = sum(1 for a, b in zip(preds[i], preds[j]) if a == b)
        pairwise.append({
            "a": names[i], "b": names[j], "same": same, "tokens": total,
            "share": same / total,
        })

    all_same = 0
    all_same_correct = 0
    flip = 0
    for t in range(total):
        tags = {pred[t] for pred in preds}
        if len(tags) == 1:
            all_same += 1
            if correct_by_run[0][t]:
                all_same_correct += 1
        flags = {ok[t] for ok in correct_by_run}
        if len(flags) == 2:
            flip += 1

    return {
        "repetitions": n,
        "tokens": total,
        "runs": runs,
        "accuracy": {
            "mean": mean, "min": min(accs), "max": max(accs),
            "range": max(accs) - min(accs), "sd": sd,
            "sd_denominator": n - 1,
        },
        "pairwise_agreement": pairwise,
        "all_same": {
            "count": all_same, "tokens": total, "share": _share(all_same, total),
            "correct": all_same_correct,
            "correct_share_of_all_same": _share(all_same_correct, all_same),
        },
        "flip": {"count": flip, "tokens": total, "share": _share(flip, total)},
    }


def format_summary(summary: dict) -> list[str]:
    """Plain text lines, each number next to the set it is counted over."""
    n = summary["repetitions"]
    total = summary["tokens"]
    acc = summary["accuracy"]
    lines = [f"Variance over {n} runs, {total} tokens each"]
    for r in summary["runs"]:
        lines.append(
            f"  {r['name']}: accuracy {r['accuracy']:.4f} ({r['correct']} of {r['tokens']})"
        )
    lines.append(
        f"  accuracy over {n} runs: mean {acc['mean']:.4f}, min {acc['min']:.4f}, "
        f"max {acc['max']:.4f}, range {100 * acc['range']:.2f} pp, "
        f"sd {100 * acc['sd']:.3f} pp (sample sd, n-1 = {acc['sd_denominator']})"
    )
    for p in summary["pairwise_agreement"]:
        lines.append(
            f"  same tag, {p['a']} vs {p['b']}: {p['same']} of {p['tokens']} "
            f"({100 * p['share']:.2f}%)"
        )
    s = summary["all_same"]
    lines.append(
        f"  same tag in all {n} runs: {s['count']} of {s['tokens']} "
        f"({100 * s['share']:.2f}%), of these correct: {s['correct']} of {s['count']} "
        f"({100 * s['correct_share_of_all_same']:.2f}%)"
    )
    f = summary["flip"]
    lines.append(
        f"  right in at least one run and wrong in at least one: "
        f"{f['count']} of {f['tokens']} ({100 * f['share']:.2f}%)"
    )
    return lines
