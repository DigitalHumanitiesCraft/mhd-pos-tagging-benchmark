"""Where two models agree, how often are they right, and where do they differ?

Two models from different families tag the same text. A token on which they
give the same tag needs a human look less often than one on which they differ.
This module puts numbers on that: the share of agreement, the accuracy inside
it, and what the disagreements look like. Pure functions, no I/O.

Every count is reported with its set (`k of n`), because "agree" and "right"
are shares of different sets: agreement is a share of all tokens, accuracy
inside agreement a share of the agreed tokens.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Sequence

from mhd_pos_benchmark.evaluation.stats_report import TokenFrame

TOP = 10


def share(k: int, n: int) -> str:
    """`k of n (xx.xx%)`, the form every number in a report takes."""
    return f"{k} of {n} ({k / n:.2%})" if n else f"{k} of {n}"


def _top(counter: Counter, limit: int = TOP) -> list[tuple]:
    # Most frequent first, ties by key, so the order never depends on input order.
    return sorted(counter.items(), key=lambda kv: (-kv[1], kv[0]))[:limit]


def consensus_report(
    frame: TokenFrame,
    gold_and_a: Sequence[tuple[str, str]],
    gold_and_b: Sequence[tuple[str, str]],
    name_a: str,
    name_b: str,
) -> dict:
    """Agreement statistics of two runs over the tokens of `frame`.

    gold_and_a, gold_and_b: per token in frame order, (gold tag, predicted tag),
    as `stats_report.tag_pairs` returns them.
    """
    n = len(frame)
    if len(gold_and_a) != n or len(gold_and_b) != n:
        raise ValueError(
            f"{len(gold_and_a)} and {len(gold_and_b)} predictions for {n} tokens"
        )
    gold = [g for g, _ in gold_and_a]
    if gold != [g for g, _ in gold_and_b]:
        raise ValueError("the two runs carry other gold tags")
    pred_a = [p for _, p in gold_and_a]
    pred_b = [p for _, p in gold_and_b]

    correct_a = sum(g == p for g, p in zip(gold, pred_a, strict=True))
    correct_b = sum(g == p for g, p in zip(gold, pred_b, strict=True))

    agree_right = agree_wrong = a_only = b_only = both_wrong = 0
    dissent_pairs: Counter = Counter()
    consensus_errors: Counter = Counter()
    per_doc: dict[str, list[int]] = {}
    for g, a, b, doc in zip(gold, pred_a, pred_b, frame.doc_ids, strict=True):
        row = per_doc.setdefault(doc, [0, 0, 0])
        row[0] += 1
        if a == b:
            row[1] += 1
            if a == g:
                agree_right += 1
            else:
                agree_wrong += 1
                consensus_errors[(g, a)] += 1
        else:
            row[2] += 1
            dissent_pairs[tuple(sorted((a, b)))] += 1
            if a == g:
                a_only += 1
            elif b == g:
                b_only += 1
            else:
                both_wrong += 1

    agreed = agree_right + agree_wrong
    dissent = a_only + b_only + both_wrong
    return {
        "tokens": n,
        "a": {"name": name_a, "correct": correct_a},
        "b": {"name": name_b, "correct": correct_b},
        "consensus": {
            "count": agreed,
            "right": agree_right,
            "wrong": agree_wrong,
        },
        "dissent": {
            "count": dissent,
            "a_right": a_only,
            "b_right": b_only,
            "both_wrong": both_wrong,
        },
        "top_dissent_pairs": [
            {"tags": list(pair), "count": c} for pair, c in _top(dissent_pairs)
        ],
        "top_consensus_errors": [
            {"gold": g, "predicted": p, "count": c} for (g, p), c in _top(consensus_errors)
        ],
        "documents": [
            {"id": doc, "tokens": r[0], "consensus": r[1], "dissent": r[2]}
            for doc, r in per_doc.items()
        ],
    }


def format_consensus(r: dict) -> list[str]:
    """Text lines for the terminal. Each number comes with its set."""
    n = r["tokens"]
    c, d = r["consensus"], r["dissent"]
    lines = [
        f"Tokens evaluated: {n}",
        f"Accuracy {r['a']['name']}: {share(r['a']['correct'], n)}",
        f"Accuracy {r['b']['name']}: {share(r['b']['correct'], n)}",
        f"Consensus (same tag): {share(c['count'], n)}",
        f"  right in consensus: {share(c['right'], n)}",
        f"  wrong in consensus (same wrong tag): {share(c['wrong'], n)}",
        f"  accuracy within consensus: {share(c['right'], c['count'])}",
        f"Dissent (different tags): {share(d['count'], n)}",
        f"  only {r['a']['name']} right: {share(d['a_right'], d['count'])}",
        f"  only {r['b']['name']} right: {share(d['b_right'], d['count'])}",
        f"  both wrong: {share(d['both_wrong'], d['count'])}",
        f"Most frequent tag pairs in dissent (top {TOP}, of {d['count']} dissent tokens):",
    ]
    lines += [
        f"  {'/'.join(p['tags'])}: {share(p['count'], d['count'])}"
        for p in r["top_dissent_pairs"]
    ]
    lines.append(
        f"Most frequent gold to predicted pairs among consensus errors (top {TOP}, "
        f"of {c['wrong']} consensus errors):"
    )
    lines += [
        f"  {p['gold']} to {p['predicted']}: {share(p['count'], c['wrong'])}"
        for p in r["top_consensus_errors"]
    ]
    lines.append("Per document (tokens, consensus, dissent):")
    lines += [
        f"  {x['id']}: {x['tokens']} tokens, consensus {share(x['consensus'], x['tokens'])}, "
        f"dissent {share(x['dissent'], x['tokens'])}"
        for x in r["documents"]
    ]
    return lines
