"""Tests for the significance module.

Expected values come from scipy's own Wilson interval, hand-computed
textbook cases and hard-coded published figures, not from the module.
"""

import pytest
from scipy import stats

from mhd_pos_benchmark.evaluation.significance import (
    cluster_bootstrap_ci,
    holm_adjust,
    mcnemar_exact,
    paired_cluster_bootstrap,
    per_cluster_diffs,
    sign_flip_exact,
    wilson_ci,
)


def _discordant(n10, n01, concordant=5):
    """Vectors with n10 pairs (A right, B wrong), n01 (B right, A wrong)."""
    a = [1] * n10 + [0] * n01 + [1] * concordant
    b = [0] * n10 + [1] * n01 + [1] * concordant
    return a, b


# ------------------------------------------------------------------ Wilson


@pytest.mark.parametrize("k,n", [(0, 10), (10, 10), (3, 10), (6963, 7531), (1, 1000)])
def test_wilson_matches_scipy(k, n):
    expected = stats.binomtest(k, n).proportion_ci(confidence_level=0.95, method="wilson")
    low, high = wilson_ci(k, n)
    assert low == pytest.approx(expected.low, abs=1e-9)
    assert high == pytest.approx(expected.high, abs=1e-9)


def test_wilson_confidence_level_matches_scipy():
    expected = stats.binomtest(40, 100).proportion_ci(confidence_level=0.99, method="wilson")
    low, high = wilson_ci(40, 100, confidence=0.99)
    assert (low, high) == pytest.approx((expected.low, expected.high), abs=1e-9)


def test_wilson_regression_fixed_values():
    low, high = wilson_ci(6963, 7531)
    assert (round(low, 4), round(high, 4)) == (0.9184, 0.9303)


@pytest.mark.parametrize("args", [(1, 0), (-1, 5), (6, 5)])
def test_wilson_rejects_bad_input(args):
    with pytest.raises(ValueError):
        wilson_ci(*args)


# ----------------------------------------------------------------- McNemar


def test_mcnemar_counts_and_p_82_vs_61():
    a, b = _discordant(82, 61)
    res = mcnemar_exact(a, b)
    assert (res.n10, res.n01) == (82, 61)
    assert round(res.p_value, 4) == 0.0941


def test_mcnemar_155_vs_91_significant():
    a, b = _discordant(155, 91)
    assert mcnemar_exact(a, b).p_value < 0.0001


def test_mcnemar_no_discordant_pairs():
    res = mcnemar_exact([1, 0, 1], [1, 0, 1])
    assert (res.n10, res.n01, res.p_value) == (0, 0, 1.0)


def test_mcnemar_symmetric():
    a, b = _discordant(82, 61)
    ab = mcnemar_exact(a, b)
    ba = mcnemar_exact(b, a)
    assert ab.p_value == ba.p_value
    assert (ba.n10, ba.n01) == (61, 82)


def test_mcnemar_accepts_bools():
    res = mcnemar_exact([True, False], [False, False])
    assert (res.n10, res.n01) == (1, 0)
    assert res.p_value == pytest.approx(1.0)


# -------------------------------------------------------------------- Holm


def test_holm_textbook():
    got = holm_adjust([0.01, 0.04, 0.03, 0.005])
    assert got == pytest.approx([0.03, 0.06, 0.06, 0.02])


def test_holm_monotone_and_capped():
    # raw sorted: 0.02*3=0.06, 0.5*2=1.0 (capped), 0.6*1=0.6 -> lifted to 1.0
    got = holm_adjust([0.5, 0.02, 0.6])
    assert got == pytest.approx([1.0, 0.06, 1.0])


def test_holm_monotone_lift_below_cap():
    # sorted 0.01*3=0.03, 0.02*2=0.04, 0.021*1=0.021 -> lifted to 0.04
    got = holm_adjust([0.021, 0.01, 0.02])
    assert got == pytest.approx([0.04, 0.03, 0.04])


def test_holm_cap_above_one():
    # 0.6*2=1.2 and the lifted 0.7*1 -> 1.2 must both be capped at 1.0
    got = holm_adjust([0.6, 0.7, 0.02])
    assert got == pytest.approx([1.0, 1.0, 0.06])


def test_holm_empty():
    assert holm_adjust([]) == []


# --------------------------------------------------------------- bootstrap


def _clustered(n_clusters, tokens=5):
    clusters = [c for c in range(n_clusters) for _ in range(tokens)]
    return clusters


def test_bootstrap_identical_vectors():
    clusters = _clustered(10)
    correct = [i % 3 != 0 for i in range(len(clusters))]
    res = paired_cluster_bootstrap(correct, correct, clusters, n_resamples=500)
    assert res.observed_diff == 0
    assert (res.ci_low, res.ci_high) == (0.0, 0.0)
    assert res.p_value == 1.0
    assert res.n_clusters == 10
    assert res.n_resamples == 500
    assert res.seed == 20261218


def _noisy_pair():
    clusters = _clustered(12)
    a = [(i * 7) % 5 != 0 for i in range(len(clusters))]
    b = [(i * 3) % 4 != 0 for i in range(len(clusters))]
    return a, b, clusters


def test_bootstrap_seed_determinism():
    a, b, clusters = _noisy_pair()
    r1 = paired_cluster_bootstrap(a, b, clusters, n_resamples=500, seed=1)
    r2 = paired_cluster_bootstrap(a, b, clusters, n_resamples=500, seed=1)
    r3 = paired_cluster_bootstrap(a, b, clusters, n_resamples=500, seed=2)
    assert r1 == r2
    assert (r1.ci_low, r1.ci_high) != (r3.ci_low, r3.ci_high)


def test_bootstrap_observed_diff_is_pooled():
    # cluster 0: 2 tokens, A 2/2, B 0/2; cluster 1: 8 tokens, A 4/8, B 4/8
    clusters = [0] * 2 + [1] * 8
    a = [1, 1] + [1] * 4 + [0] * 4
    b = [0, 0] + [1] * 4 + [0] * 4
    res = paired_cluster_bootstrap(a, b, clusters, n_resamples=200)
    assert res.observed_diff == pytest.approx(2 / 10)


def test_bootstrap_clearly_better_a_minimum_p():
    clusters = _clustered(200)
    a = [1] * len(clusters)
    b = [1, 1, 1, 1, 0] * 200
    res = paired_cluster_bootstrap(a, b, clusters, n_resamples=500)
    assert res.p_value == pytest.approx(2 / 501)
    assert res.ci_low > 0


def test_bootstrap_clearly_worse_a_minimum_p():
    clusters = _clustered(200)
    a = [1, 1, 1, 1, 0] * 200
    b = [1] * len(clusters)
    res = paired_cluster_bootstrap(a, b, clusters, n_resamples=500)
    assert res.p_value == pytest.approx(2 / 501)
    assert res.ci_high < 0


def test_bootstrap_statistic_is_pooled_not_mean_of_cluster_means():
    # Two single-cluster strata, so every resample is the original data.
    # Pooled difference: 2 / 10 = 0.2. Mean of cluster diffs would be 0.5.
    clusters = ["small"] * 2 + ["big"] * 8
    strata = ["s"] * 2 + ["b"] * 8
    a = [1] * 10
    b = [0] * 2 + [1] * 8
    res = paired_cluster_bootstrap(a, b, clusters, strata, n_resamples=100)
    assert (res.ci_low, res.ci_high) == pytest.approx((0.2, 0.2))


def test_bootstrap_ci_level_two_clusters():
    # Resampled statistic is Bin(2, 0.5) / 2: P(0)=P(1)=0.25, P(0.5)=0.5.
    # A 60 percent interval therefore spans 0 to 1; a narrower one would not.
    res = paired_cluster_bootstrap(
        [1, 0], [0, 0], ["x", "y"], n_resamples=4000, confidence=0.6
    )
    assert (res.ci_low, res.ci_high) == pytest.approx((0.0, 1.0))


def test_bootstrap_strata_fix_cluster_counts():
    # One solo stratum cluster (10 tokens, A right, B wrong) plus four
    # clusters with no difference. With strata the solo cluster is drawn
    # exactly once per resample, so the statistic is constant.
    clusters = ["solo"] * 10 + [f"y{i}" for i in range(4) for _ in range(10)]
    strata = ["X"] * 10 + ["Y"] * 40
    a = [1] * 50
    b = [0] * 10 + [1] * 40
    res = paired_cluster_bootstrap(a, b, clusters, strata, n_resamples=300)
    assert res.ci_low == pytest.approx(0.2)
    assert res.ci_high == pytest.approx(0.2)
    free = paired_cluster_bootstrap(a, b, clusters, None, n_resamples=300)
    assert free.ci_low < 0.2 < free.ci_high + 1e-9
    assert free.ci_low < res.ci_low


def test_bootstrap_cluster_in_two_strata():
    with pytest.raises(ValueError, match="stratum"):
        paired_cluster_bootstrap(
            [1, 0, 1, 0], [0, 0, 1, 1], ["c", "c", "d", "d"], ["X", "Y", "X", "X"]
        )


def test_bootstrap_rejects_bad_input():
    with pytest.raises(ValueError):
        paired_cluster_bootstrap([1, 0], [1], ["a", "a"])
    with pytest.raises(ValueError):
        paired_cluster_bootstrap([1, 0], [1, 0], ["a"])
    with pytest.raises(ValueError):
        paired_cluster_bootstrap([], [], [])
    with pytest.raises(ValueError):
        paired_cluster_bootstrap([1, 0], [1, 0], ["a", "b"], ["x"])


def test_cluster_bootstrap_ci_contains_point_and_is_deterministic():
    clusters = _clustered(20)
    correct = [(i * i) % 7 < 3 for i in range(len(clusters))]
    low, high = cluster_bootstrap_ci(correct, clusters, n_resamples=500, seed=3)
    assert (low, high) == cluster_bootstrap_ci(correct, clusters, n_resamples=500, seed=3)
    acc = sum(correct) / len(correct)
    assert low < acc < high
    assert 0.0 <= low and high <= 1.0


def test_cluster_bootstrap_ci_constant():
    assert cluster_bootstrap_ci([1] * 10, _clustered(2), n_resamples=100) == (1.0, 1.0)


def test_cluster_bootstrap_ci_errors():
    with pytest.raises(ValueError):
        cluster_bootstrap_ci([1, 0], ["a"])
    with pytest.raises(ValueError):
        cluster_bootstrap_ci([], [])


# --------------------------------------------------------------- sign flip


def test_sign_flip_all_same_sign():
    res = sign_flip_exact([0.01] * 8)
    assert res.p_value == pytest.approx(2 / 256)
    assert res.min_p == pytest.approx(2 / 256)
    assert (res.n_positive, res.n_negative, res.n_zero, res.k) == (8, 0, 0, 8)


def test_sign_flip_symmetric():
    assert sign_flip_exact([1.0, -1.0]).p_value == 1.0


def test_sign_flip_ties_count_as_extreme():
    # [1, 2, 3]: |sum| = 6 reached only by all-plus and all-minus -> 2/8
    assert sign_flip_exact([1.0, 2.0, 3.0]).p_value == pytest.approx(0.25)
    # [1, 1]: patterns give 2, 0, 0, 2; observed 2 -> 2/4 (needs >=, not >)
    assert sign_flip_exact([1.0, 1.0]).p_value == pytest.approx(0.5)


def test_sign_flip_float_tolerance():
    # 0.1+0.2 vs 0.3 differ in floating point; they must still tie
    res = sign_flip_exact([0.1, 0.2, -0.3, 0.3])
    # sums over patterns: observed |0.3|; hand count: 12 of 16 patterns reach 0.3 or more
    assert res.p_value == pytest.approx(12 / 16)


def test_sign_flip_counts_zero():
    res = sign_flip_exact([0.5, 0.0, -0.1])
    assert (res.n_positive, res.n_negative, res.n_zero) == (1, 1, 1)


def test_sign_flip_limits():
    with pytest.raises(ValueError):
        sign_flip_exact([0.1] * 21)
    with pytest.raises(ValueError):
        sign_flip_exact([])
    assert sign_flip_exact([0.1] * 20).k == 20


# ------------------------------------------------------- per_cluster_diffs


def test_per_cluster_diffs_hand_example():
    clusters = ["d1", "d1", "d1", "d1", "d2", "d2"]
    a = [1, 1, 1, 0, 1, 0]
    b = [1, 0, 0, 0, 1, 1]
    got = per_cluster_diffs(a, b, clusters)
    assert got == pytest.approx({"d1": 0.5, "d2": -0.5})


def test_per_cluster_diffs_errors():
    with pytest.raises(ValueError):
        per_cluster_diffs([1], [1, 0], ["a", "a"])
    with pytest.raises(ValueError):
        per_cluster_diffs([], [], [])
    with pytest.raises(ValueError):
        per_cluster_diffs([2], [1], ["a"])
