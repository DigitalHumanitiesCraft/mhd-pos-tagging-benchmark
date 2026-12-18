"""Significance tests and confidence intervals for paired POS tagging results.

Pure functions on sequences / numpy arrays, no I/O. Inputs are per-token
correctness flags (bool or 0/1), one cluster id per token (the document) and
optionally one stratum id per token.
"""

from __future__ import annotations

from collections.abc import Hashable, Sequence
from dataclasses import dataclass

import numpy as np
from scipy import stats

DEFAULT_SEED = 20261218
MAX_SIGN_FLIP_CLUSTERS = 20


@dataclass(frozen=True)
class McNemarResult:
    n10: int  # A correct, B wrong
    n01: int  # B correct, A wrong
    p_value: float


@dataclass(frozen=True)
class BootstrapResult:
    observed_diff: float
    ci_low: float
    ci_high: float
    p_value: float
    n_clusters: int
    n_resamples: int
    seed: int


@dataclass(frozen=True)
class SignFlipResult:
    p_value: float
    n_positive: int
    n_negative: int
    n_zero: int
    k: int
    min_p: float


# ---------------------------------------------------------------- validation


def _as_flags(values: Sequence, name: str) -> np.ndarray:
    arr = np.asarray(values)
    if arr.ndim != 1:
        raise ValueError(f"{name} must be one-dimensional")
    if arr.size == 0:
        raise ValueError(f"{name} is empty")
    if arr.dtype != bool:
        if not np.isin(arr, (0, 1)).all():
            raise ValueError(f"{name} must contain only bool or 0/1 values")
        arr = arr.astype(bool)
    return arr


def _check_same_length(**arrays: Sequence) -> None:
    lengths = {name: len(a) for name, a in arrays.items()}
    if len(set(lengths.values())) > 1:
        raise ValueError(f"inputs differ in length: {lengths}")


def _factorize(labels: Sequence[Hashable], name: str) -> tuple[np.ndarray, list]:
    """Map labels to consecutive integer codes in order of first appearance."""
    if len(labels) == 0:
        raise ValueError(f"{name} is empty")
    index: dict = {}
    codes = np.empty(len(labels), dtype=np.int64)
    for i, label in enumerate(labels):
        codes[i] = index.setdefault(label, len(index))
    return codes, list(index)


def _aggregate(
    values: np.ndarray, clusters: Sequence[Hashable], strata: Sequence[Hashable] | None
) -> tuple[np.ndarray, np.ndarray, np.ndarray, list[np.ndarray]]:
    """Per-cluster sum of `values` (rows) and token count.

    Returns (sums[n_rows, n_clusters], counts[n_clusters], cluster_codes,
    groups) where groups lists the cluster indices of each stratum.
    """
    codes, _ = _factorize(clusters, "clusters")
    n_clusters = int(codes.max()) + 1
    counts = np.bincount(codes, minlength=n_clusters).astype(float)
    sums = np.vstack([np.bincount(codes, weights=row, minlength=n_clusters) for row in values])
    if strata is None:
        groups = [np.arange(n_clusters)]
    else:
        s_codes, _ = _factorize(strata, "strata")
        cluster_stratum = np.full(n_clusters, -1, dtype=np.int64)
        for c, s in zip(codes, s_codes, strict=True):
            if cluster_stratum[c] == -1:
                cluster_stratum[c] = s
            elif cluster_stratum[c] != s:
                raise ValueError("a cluster appears in more than one stratum")
        groups = [np.flatnonzero(cluster_stratum == s) for s in range(int(s_codes.max()) + 1)]
    return sums, counts, codes, groups


def _draw(
    rng: np.random.Generator, groups: list[np.ndarray], n_resamples: int
) -> np.ndarray:
    """Cluster indices drawn with replacement within each group.

    Shape (n_resamples, total clusters); each group contributes as many
    draws as it has clusters.
    """
    parts = [g[rng.integers(0, len(g), size=(n_resamples, len(g)))] for g in groups]
    return np.concatenate(parts, axis=1)


def _check_resampling_args(n_resamples: int, confidence: float) -> None:
    if n_resamples < 1:
        raise ValueError("n_resamples must be at least 1")
    if not 0.0 < confidence < 1.0:
        raise ValueError("confidence must be strictly between 0 and 1")


# ------------------------------------------------------------------- Wilson


def wilson_ci(successes: int, n: int, confidence: float = 0.95) -> tuple[float, float]:
    """Wilson score interval for a binomial proportion."""
    if n <= 0:
        raise ValueError("n must be positive")
    if not 0 <= successes <= n:
        raise ValueError("successes must be between 0 and n")
    if not 0.0 < confidence < 1.0:
        raise ValueError("confidence must be strictly between 0 and 1")
    z = float(stats.norm.ppf(1 - (1 - confidence) / 2))
    p = successes / n
    denom = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / denom
    half = z * np.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    return max(0.0, float(centre - half)), min(1.0, float(centre + half))


# ----------------------------------------------------------------- McNemar


def mcnemar_exact(correct_a: Sequence, correct_b: Sequence) -> McNemarResult:
    """Exact two-sided McNemar test (binomial test on discordant pairs)."""
    _check_same_length(correct_a=correct_a, correct_b=correct_b)
    a = _as_flags(correct_a, "correct_a")
    b = _as_flags(correct_b, "correct_b")
    n10 = int(np.sum(a & ~b))
    n01 = int(np.sum(~a & b))
    if n10 + n01 == 0:
        return McNemarResult(n10, n01, 1.0)
    p = float(stats.binomtest(n10, n10 + n01, 0.5).pvalue)
    return McNemarResult(n10, n01, min(1.0, p))


# -------------------------------------------------------------------- Holm


def holm_adjust(p_values: Sequence[float]) -> list[float]:
    """Holm-Bonferroni adjusted p-values, in input order."""
    m = len(p_values)
    if m == 0:
        return []
    order = sorted(range(m), key=lambda i: p_values[i])
    adjusted = [0.0] * m
    running = 0.0
    for rank, i in enumerate(order):
        running = max(running, (m - rank) * p_values[i])
        adjusted[i] = min(1.0, running)
    return adjusted


# --------------------------------------------------------------- bootstrap


def paired_cluster_bootstrap(
    correct_a: Sequence,
    correct_b: Sequence,
    clusters: Sequence[Hashable],
    strata: Sequence[Hashable] | None = None,
    n_resamples: int = 10_000,
    seed: int = DEFAULT_SEED,
    confidence: float = 0.95,
) -> BootstrapResult:
    """Paired cluster bootstrap of the pooled accuracy difference A - B."""
    _check_same_length(correct_a=correct_a, correct_b=correct_b, clusters=clusters)
    if strata is not None:
        _check_same_length(correct_a=correct_a, strata=strata)
    _check_resampling_args(n_resamples, confidence)
    a = _as_flags(correct_a, "correct_a").astype(float)
    b = _as_flags(correct_b, "correct_b").astype(float)
    sums, counts, _, groups = _aggregate(np.vstack([a - b]), clusters, strata)
    diff_sum = sums[0]
    observed = float(diff_sum.sum() / counts.sum())

    rng = np.random.default_rng(seed)
    idx = _draw(rng, groups, n_resamples)
    boot = diff_sum[idx].sum(axis=1) / counts[idx].sum(axis=1)

    alpha = (1 - confidence) / 2
    ci_low, ci_high = np.quantile(boot, [alpha, 1 - alpha])
    le = int(np.sum(boot <= 0)) + 1
    ge = int(np.sum(boot >= 0)) + 1
    p = min(1.0, 2 * min(le, ge) / (n_resamples + 1))
    return BootstrapResult(
        observed_diff=observed,
        ci_low=float(ci_low),
        ci_high=float(ci_high),
        p_value=float(p),
        n_clusters=len(counts),
        n_resamples=n_resamples,
        seed=seed,
    )


def cluster_bootstrap_ci(
    correct: Sequence,
    clusters: Sequence[Hashable],
    strata: Sequence[Hashable] | None = None,
    n_resamples: int = 10_000,
    seed: int = DEFAULT_SEED,
    confidence: float = 0.95,
) -> tuple[float, float]:
    """Percentile cluster-bootstrap CI of one model's pooled accuracy."""
    _check_same_length(correct=correct, clusters=clusters)
    if strata is not None:
        _check_same_length(correct=correct, strata=strata)
    _check_resampling_args(n_resamples, confidence)
    c = _as_flags(correct, "correct").astype(float)
    sums, counts, _, groups = _aggregate(np.vstack([c]), clusters, strata)
    rng = np.random.default_rng(seed)
    idx = _draw(rng, groups, n_resamples)
    boot = sums[0][idx].sum(axis=1) / counts[idx].sum(axis=1)
    alpha = (1 - confidence) / 2
    low, high = np.quantile(boot, [alpha, 1 - alpha])
    return float(low), float(high)


# --------------------------------------------------------------- sign flip


def sign_flip_exact(cluster_diffs: Sequence[float]) -> SignFlipResult:
    """Exact two-sided sign-flip randomisation test over k cluster differences."""
    diffs = np.asarray(cluster_diffs, dtype=float)
    k = int(diffs.size)
    if k == 0:
        raise ValueError("cluster_diffs is empty")
    if k > MAX_SIGN_FLIP_CLUSTERS:
        raise ValueError(
            f"sign_flip_exact supports at most {MAX_SIGN_FLIP_CLUSTERS} clusters, got {k}"
        )
    # All 2^k sign patterns: bit j of the pattern number gives the sign of diff j.
    patterns = np.arange(2**k)[:, None] >> np.arange(k)[None, :] & 1
    signs = 1.0 - 2.0 * patterns
    totals = np.abs(signs @ diffs)
    observed = abs(float(diffs.sum()))
    tol = 1e-12 * max(1.0, float(np.abs(diffs).sum()))
    p = float(np.mean(totals >= observed - tol))
    return SignFlipResult(
        p_value=p,
        n_positive=int(np.sum(diffs > 0)),
        n_negative=int(np.sum(diffs < 0)),
        n_zero=int(np.sum(diffs == 0)),
        k=k,
        min_p=2 / 2**k,
    )


# ------------------------------------------------------------ per cluster


def per_cluster_diffs(
    correct_a: Sequence, correct_b: Sequence, clusters: Sequence[Hashable]
) -> dict[Hashable, float]:
    """Accuracy of A minus accuracy of B within each cluster."""
    _check_same_length(correct_a=correct_a, correct_b=correct_b, clusters=clusters)
    a = _as_flags(correct_a, "correct_a").astype(float)
    b = _as_flags(correct_b, "correct_b").astype(float)
    codes, labels = _factorize(clusters, "clusters")
    sums, counts, _, _ = _aggregate(np.vstack([a - b]), clusters, None)
    return {label: float(sums[0][i] / counts[i]) for i, label in enumerate(labels)}
