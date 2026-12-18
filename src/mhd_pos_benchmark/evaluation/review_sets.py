"""Does a list of disputed tokens find the errors of a run?

A review set is the list of tokens on which several runs do not give the same
tag: two models of different families, or repeated runs of one model. Whoever
checks only that list wants to know two things about the run they are about to
correct (the reference run):

- hit rate: how many tokens of the list does the reference run have wrong,
  as a share of the list;
- catch rate: how many of all errors of the reference run are on the list.

Pure functions, no I/O. Every count comes with its set.
"""

from __future__ import annotations

from collections.abc import Sequence


def review_set(runs: Sequence[Sequence[str]]) -> list[bool]:
    """Per token: do the runs give more than one tag?"""
    if len(runs) < 2:
        raise ValueError(f"a review set needs at least two runs, got {len(runs)}")
    n = len(runs[0])
    if any(len(r) != n for r in runs):
        raise ValueError(f"runs of different length: {[len(r) for r in runs]}")
    return [len(set(tags)) > 1 for tags in zip(*runs, strict=True)]


def score_review_set(
    flagged: Sequence[bool], gold: Sequence[str], reference: Sequence[str]
) -> dict:
    """Hit rate and catch rate of a review set against one reference run."""
    n = len(gold)
    if len(flagged) != n or len(reference) != n:
        raise ValueError(
            f"{len(flagged)} flags and {len(reference)} tags for {n} gold tokens"
        )
    errors = [g != p for g, p in zip(gold, reference, strict=True)]
    size = sum(flagged)
    total_errors = sum(errors)
    hits = sum(f and e for f, e in zip(flagged, errors, strict=True))
    return {
        "tokens": n,
        "flagged": size,
        "reference_errors": total_errors,
        "flagged_errors": hits,
        "errors_not_flagged": total_errors - hits,
        "hit_rate": hits / size if size else None,
        "catch_rate": hits / total_errors if total_errors else None,
        # What a list of the same size drawn at random would hit on average.
        "error_rate": total_errors / n if n else None,
    }


def any_wrong(flagged: Sequence[bool], gold: Sequence[str], runs: Sequence[Sequence[str]]) -> int:
    """Flagged tokens on which at least one of the runs is wrong.

    Runs that differ cannot all be right, so for a set built from exactly these
    runs the result equals the size of the set. It is computed, not assumed.
    """
    return sum(
        f and any(p != g for p in tags)
        for f, g, tags in zip(flagged, gold, zip(*runs, strict=True), strict=True)
    )
