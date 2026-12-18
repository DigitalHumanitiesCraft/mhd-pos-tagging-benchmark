"""What changed for the same model between two conditions?

Typical case: a run before and a run after a parser fix. The tokens and the
gold are the same, only the predictions differ. For every pair this counts the
tokens that changed, how many were won (wrong, then right) and lost (right,
then wrong), and tests won against lost with the exact McNemar test.

Each number is also given for two subsets: tokens whose form was truncated
under input form version 1, and the rest. Pure functions, no I/O.

The p-values are not corrected for multiple comparisons. One line per pair.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence

from mhd_pos_benchmark.data.corpus import Document
from mhd_pos_benchmark.evaluation.consensus import share
from mhd_pos_benchmark.evaluation.significance import mcnemar_exact
from mhd_pos_benchmark.evaluation.stats_report import TokenFrame, keep_token

SUBSETS = ("all", "truncated", "rest")


def truncated_flags(documents: Iterable[Document], gold_mode: str = "raw") -> list[bool]:
    """Per token of the frame (same order and filter as `build_frame`): was the
    form truncated under input form version 1?"""
    return [
        t.truncated_under_form_v1
        for doc in documents
        for t in doc.mappable_tokens
        if keep_token(t.pos_hits, gold_mode)
    ]


def _stats(
    before: Sequence[tuple[str, str]],
    after: Sequence[tuple[str, str]],
    mask: Sequence[bool],
) -> dict:
    n = correct_before = correct_after = changed = won = lost = other = 0
    for (g, b), (g2, a), m in zip(before, after, mask, strict=True):
        if not m:
            continue
        if g != g2:
            raise ValueError("the two runs carry other gold tags")
        n += 1
        correct_before += g == b
        correct_after += g == a
        if b != a:
            changed += 1
            if a == g:
                won += 1
            elif b == g:
                lost += 1
            else:
                other += 1
    if n == 0:
        return {"tokens": 0, "before_correct": 0, "after_correct": 0, "before": None,
                "after": None, "diff_pp": None, "changed": 0, "won": 0, "lost": 0,
                "wrong_to_other_wrong": 0, "p_mcnemar": None}
    flags_before = [g == b for (g, b), m in zip(before, mask, strict=True) if m]
    flags_after = [g == a for (g, a), m in zip(after, mask, strict=True) if m]
    # n10: right after, wrong before = won. n01 = lost.
    mc = mcnemar_exact(flags_after, flags_before)
    return {
        "tokens": n,
        "before_correct": correct_before,
        "after_correct": correct_after,
        "before": correct_before / n,
        "after": correct_after / n,
        "diff_pp": 100 * (correct_after - correct_before) / n,
        "changed": changed,
        "won": mc.n10,
        "lost": mc.n01,
        "wrong_to_other_wrong": other,
        "p_mcnemar": mc.p_value,
    }


def _spread(values: list[float]) -> float | None:
    return max(values) - min(values) if values else None


def delta_report(
    frame: TokenFrame,
    truncated: Sequence[bool],
    pairs: Sequence[tuple[str, str]],
    before_tags: Sequence[Sequence[tuple[str, str]]],
    after_tags: Sequence[Sequence[tuple[str, str]]],
) -> dict:
    """Per pair and per subset, plus a summary over all pairs.

    pairs:       (before name, after name), one entry per pair.
    before_tags: per pair, (gold, predicted) per token in frame order.
    after_tags:  the same for the after run.
    """
    n = len(frame)
    if len(truncated) != n:
        raise ValueError(f"{len(truncated)} truncation flags for {n} tokens")
    if not pairs or not (len(pairs) == len(before_tags) == len(after_tags)):
        raise ValueError("need one before and one after run per pair, and at least one pair")
    for tags in (*before_tags, *after_tags):
        if len(tags) != n:
            raise ValueError(f"a run has {len(tags)} tokens, the frame {n}")

    masks = {
        "all": [True] * n,
        "truncated": list(truncated),
        "rest": [not t for t in truncated],
    }
    rows = []
    for (b_name, a_name), b, a in zip(pairs, before_tags, after_tags, strict=True):
        rows.append({
            "before": b_name,
            "after": a_name,
            **{s: _stats(b, a, masks[s]) for s in SUBSETS},
        })

    summary = {}
    for s in SUBSETS:
        stats = [r[s] for r in rows if r[s]["tokens"]]
        diffs = [x["diff_pp"] for x in stats]
        summary[s] = {
            "pairs": len(stats),
            "mean_diff_pp": sum(diffs) / len(diffs) if diffs else None,
            "min_diff_pp": min(diffs) if diffs else None,
            "max_diff_pp": max(diffs) if diffs else None,
            "range_before_pp": None if not stats else 100 * _spread([x["before"] for x in stats]),
            "range_after_pp": None if not stats else 100 * _spread([x["after"] for x in stats]),
        }
    return {"tokens": n, "truncated_tokens": sum(truncated), "pairs": rows, "summary": summary}


def _p(p: float | None) -> str:
    if p is None:
        return "n/a"
    return "<0.0001" if p < 0.0001 else f"{p:.4f}"


def format_delta(r: dict) -> list[str]:
    """Text lines for the terminal. Each number comes with its set."""
    labels = {
        "all": f"all tokens ({r['tokens']})",
        "truncated": f"tokens truncated under form version 1 ({r['truncated_tokens']} of {r['tokens']})",
        "rest": f"the remaining tokens ({r['tokens'] - r['truncated_tokens']} of {r['tokens']})",
    }
    lines = [
        "p-values are uncorrected McNemar tests on won against lost, one per line: "
        "no Holm correction here."
    ]
    for row in r["pairs"]:
        lines.append(f"{row['before']} -> {row['after']}")
        for s in SUBSETS:
            x = row[s]
            if not x["tokens"]:
                lines.append(f"  {labels[s]}: no tokens")
                continue
            lines.append(
                f"  {labels[s]}: before {share(x['before_correct'], x['tokens'])}, "
                f"after {share(x['after_correct'], x['tokens'])}, diff {x['diff_pp']:+.2f} pp, "
                f"changed {share(x['changed'], x['tokens'])}: won {x['won']}, "
                f"lost {x['lost']}, wrong to other wrong {x['wrong_to_other_wrong']}, "
                f"p {_p(x['p_mcnemar'])}"
            )
    lines.append(f"Summary over {len(r['pairs'])} pairs:")
    for s in SUBSETS:
        m = r["summary"][s]
        if not m["pairs"]:
            lines.append(f"  {labels[s]}: no tokens")
            continue
        lines.append(
            f"  {labels[s]}: mean diff {m['mean_diff_pp']:+.2f} pp over {m['pairs']} pairs, "
            f"smallest {m['min_diff_pp']:+.2f}, largest {m['max_diff_pp']:+.2f}, "
            f"accuracy range across pairs {m['range_before_pp']:.2f} pp before, "
            f"{m['range_after_pp']:.2f} pp after"
        )
    return lines
