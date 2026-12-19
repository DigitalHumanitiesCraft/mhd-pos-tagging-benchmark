"""Which accuracy differences between runs hold up, and at which level.

One function, `analyse`, turns aligned predictions into per-run intervals and
per-pair tests. It is what `mhd-bench compare --stats` prints.

Three levels, because tokens of one text are not independent draws:

- token:    exact McNemar on discordant tokens. Treats every token as its own
            draw, so it is the most optimistic level.
- sentence: paired cluster bootstrap that resamples whole ReM sentences within
            each document. Covers dependence inside a sentence.
- document: per-document differences and an exact sign-flip test. With eight
            documents the smallest possible p is 2/256, so this level describes
            consistency across texts and cannot carry a multiple-comparison
            correction. Above 20 documents the exact test is not computed and
            its fields are None.

Families for the Holm correction are fixed by design, not by what was passed
on the command line in which order: all pairs inside one configuration group
form one family, and the explicitly named contrasts form another. Pairs across
configuration groups that were not named as a contrast are not tested.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from itertools import combinations

from mhd_pos_benchmark.data.corpus import Document
from mhd_pos_benchmark.evaluation.comparator import AlignmentResult
from mhd_pos_benchmark.evaluation.significance import (
    DEFAULT_SEED,
    MAX_SIGN_FLIP_CLUSTERS,
    cluster_bootstrap_ci,
    holm_adjust,
    mcnemar_exact,
    paired_cluster_bootstrap,
    per_cluster_diffs,
    sign_flip_exact,
    wilson_ci,
)

ALPHA = 0.05
GOLD_MODES = ("raw", "va-excluded")


def keep_token(pos_hits: str, gold_mode: str) -> bool:
    """Whether a token counts under the given gold mode.

    `va-excluded` drops every token whose HiTS tag is an auxiliary (VA*). The
    mapping sends all of them to VEX, although ReM tags the lexeme, so a copula
    or full-verb use is gold VEX too. Dropping them gives a number that does
    not depend on how that question is settled.
    """
    if gold_mode == "raw":
        return True
    if gold_mode == "va-excluded":
        return not pos_hits.startswith("VA")
    raise ValueError(f"unknown gold mode {gold_mode!r}, expected one of {GOLD_MODES}")


@dataclass(frozen=True)
class TokenFrame:
    """The evaluated tokens of one comparison, in corpus order."""

    doc_ids: tuple[str, ...]            # per token
    sentence_ids: tuple[tuple[str, int], ...]  # per token: (document, sentence)
    token_keys: tuple[tuple[str, str], ...]    # per token: (document, token id)

    def __len__(self) -> int:
        return len(self.doc_ids)


def build_frame(documents: Iterable[Document], gold_mode: str = "raw") -> TokenFrame:
    doc_ids: list[str] = []
    sentence_ids: list[tuple[str, int]] = []
    keys: list[tuple[str, str]] = []
    for doc in documents:
        for token in doc.mappable_tokens:
            if keep_token(token.pos_hits, gold_mode):
                doc_ids.append(doc.id)
                sentence_ids.append((doc.id, token.sentence))
                keys.append((doc.id, token.id))
    if not keys:
        raise ValueError("no tokens left to evaluate")
    return TokenFrame(tuple(doc_ids), tuple(sentence_ids), tuple(keys))


def correctness(frame: TokenFrame, alignments: Sequence[AlignmentResult]) -> list[bool]:
    """Per-token correctness of one run, in the order of the frame.

    Raises if the run does not cover exactly the tokens of the frame: a paired
    test over different token sets would silently compare different texts.
    """
    hit: dict[tuple[str, str], bool] = {}
    for alignment in alignments:
        for pair in alignment.pairs:
            hit[(alignment.document_id, pair.token_id)] = pair.gold == pair.predicted
    missing = [key for key in frame.token_keys if key not in hit]
    if missing:
        raise ValueError(
            f"run lacks {len(missing)} of {len(frame)} tokens, first: {missing[0]}"
        )
    return [hit[key] for key in frame.token_keys]


def tag_pairs(frame: TokenFrame, alignments: Sequence[AlignmentResult]) -> list[tuple[str, str]]:
    """(gold, predicted) per token of one run, in the order of the frame.

    Same coverage rule as `correctness`: a run that lacks a token of the frame
    is an error, never a silent gap.
    """
    seen: dict[tuple[str, str], tuple[str, str]] = {}
    for alignment in alignments:
        for pair in alignment.pairs:
            seen[(alignment.document_id, pair.token_id)] = (pair.gold, pair.predicted)
    missing = [key for key in frame.token_keys if key not in seen]
    if missing:
        raise ValueError(
            f"run lacks {len(missing)} of {len(frame)} tokens, first: {missing[0]}"
        )
    return [seen[key] for key in frame.token_keys]


def _pair_row(
    a: str,
    b: str,
    runs: dict[str, list[bool]],
    frame: TokenFrame,
    n_resamples: int,
    seed: int,
    strata: Sequence[str] | None,
) -> dict:
    ca, cb = runs[a], runs[b]
    mc = mcnemar_exact(ca, cb)
    boot = paired_cluster_bootstrap(
        ca, cb, clusters=frame.sentence_ids, strata=strata,
        n_resamples=n_resamples, seed=seed,
    )
    doc_diffs = per_cluster_diffs(ca, cb, frame.doc_ids)
    # The exact test lists all 2^k sign patterns, so it stops at k = 20. With
    # more documents it is left out (None) and the other levels stand alone.
    if len(doc_diffs) > MAX_SIGN_FLIP_CLUSTERS:
        flip_fields: dict = {
            "docs_a_better": None,
            "docs_b_better": None,
            "docs_tied": None,
            "p_sign_flip": None,
            "min_p_sign_flip": None,
        }
    else:
        flip = sign_flip_exact(list(doc_diffs.values()))
        flip_fields = {
            "docs_a_better": flip.n_positive,
            "docs_b_better": flip.n_negative,
            "docs_tied": flip.n_zero,
            "p_sign_flip": flip.p_value,
            "min_p_sign_flip": flip.min_p,
        }
    return {
        "a": a,
        "b": b,
        "diff": boot.observed_diff,
        "n10": mc.n10,
        "n01": mc.n01,
        "p_mcnemar": mc.p_value,
        "sentence_ci": [boot.ci_low, boot.ci_high],
        "p_sentence": boot.p_value,
        **flip_fields,
    }


def _adjust_family(rows: list[dict]) -> None:
    for key_in, key_out in (("p_mcnemar", "holm_token"), ("p_sentence", "holm_sentence")):
        for row, adjusted in zip(rows, holm_adjust([r[key_in] for r in rows]), strict=True):
            row[key_out] = adjusted
    for row in rows:
        # Holds up only if it survives the correction at both levels that can
        # carry one. The document level is reported next to it, not folded in.
        row["robust"] = row["holm_token"] < ALPHA and row["holm_sentence"] < ALPHA


def analyse(
    runs: dict[str, list[bool]],
    frame: TokenFrame,
    groups: dict[str, str],
    contrasts: Sequence[tuple[str, str]] = (),
    n_resamples: int = 10_000,
    seed: int = DEFAULT_SEED,
    within_documents: bool = True,
) -> dict:
    """Intervals per run and tests per pair.

    runs:      name -> per-token correctness, aligned to `frame`.
    groups:    name -> configuration label. All pairs within one label are one
               Holm family.
    contrasts: pairs across groups that were planned (same model under two
               settings). Together they are one Holm family.
    within_documents: resample the sentences inside each document. With False
               all sentences are one pool. A document with a single sentence
               always draws that sentence again and adds no spread, so many
               short documents need the pool.
    """
    strata = frame.doc_ids if within_documents else None
    for name, flags in runs.items():
        if len(flags) != len(frame):
            raise ValueError(f"{name}: {len(flags)} flags for {len(frame)} tokens")
        if name not in groups:
            raise ValueError(f"{name}: no configuration group given")
    for a, b in contrasts:
        for name in (a, b):
            if name not in runs:
                raise ValueError(f"contrast names unknown run {name!r}")
        if groups[a] == groups[b]:
            raise ValueError(
                f"contrast {a}:{b} lies inside group {groups[a]!r} and is already tested there"
            )

    n = len(frame)
    n_sentences = len(set(frame.sentence_ids))
    n_docs = len(set(frame.doc_ids))

    run_rows = []
    for name, flags in runs.items():
        correct = sum(flags)
        low, high = wilson_ci(correct, n)
        s_low, s_high = cluster_bootstrap_ci(
            flags, clusters=frame.sentence_ids, strata=strata,
            n_resamples=n_resamples, seed=seed,
        )
        run_rows.append({
            "name": name,
            "group": groups[name],
            "correct": correct,
            "tokens": n,
            "accuracy": correct / n,
            "wilson_ci": [low, high],
            "sentence_ci": [s_low, s_high],
        })
    run_rows.sort(key=lambda r: (-r["accuracy"], r["name"]))
    order = {r["name"]: i for i, r in enumerate(run_rows)}

    def ordered(a: str, b: str) -> tuple[str, str]:
        # Better run first, so `diff` is never negative by accident of input order.
        return (a, b) if order[a] <= order[b] else (b, a)

    families = []
    for label in sorted(set(groups.values())):
        members = [r["name"] for r in run_rows if r["group"] == label]
        rows = [
            _pair_row(*ordered(a, b), runs, frame, n_resamples, seed, strata)
            for a, b in combinations(members, 2)
        ]
        if rows:
            _adjust_family(rows)
            families.append({"family": f"within {label}", "kind": "group", "pairs": rows})
    if contrasts:
        rows = [_pair_row(a, b, runs, frame, n_resamples, seed, strata) for a, b in contrasts]
        _adjust_family(rows)
        families.append({"family": "planned contrasts", "kind": "contrasts", "pairs": rows})

    tested = sum(len(f["pairs"]) for f in families)
    possible = len(runs) * (len(runs) - 1) // 2
    return {
        "tokens": n,
        "sentences": n_sentences,
        "documents": n_docs,
        "n_resamples": n_resamples,
        "seed": seed,
        "alpha": ALPHA,
        "runs": run_rows,
        "families": families,
        "pairs_tested": tested,
        "pairs_possible": possible,
    }
