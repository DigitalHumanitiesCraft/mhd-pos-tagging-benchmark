"""Tests for the review set counts (`evaluation/review_sets.py`).

Six tokens, hand-counted:

    index   0    1    2    3    4    5
    gold    NOM  VRB  ADV  PRP  DET  NOM
    A       NOM  NOM  ADV  PRP  PRO  ADJ    wrong at 1, 4, 5
    B       NOM  NOM  PRP  PRP  DET  ADV    wrong at 1, 2, 5
    C       NOM  NOM  ADV  DET  PRO  ADJ    wrong at 1, 3, 4, 5

A against B differ at 2, 4, 5. A, B and C together differ at 2, 3, 4, 5.
"""

from __future__ import annotations

import pytest

from mhd_pos_benchmark.evaluation.review_sets import any_wrong, review_set, score_review_set

GOLD = ["NOM", "VRB", "ADV", "PRP", "DET", "NOM"]
A = ["NOM", "NOM", "ADV", "PRP", "PRO", "ADJ"]
B = ["NOM", "NOM", "PRP", "PRP", "DET", "ADV"]
C = ["NOM", "NOM", "ADV", "DET", "PRO", "ADJ"]


def test_two_runs_flag_the_tokens_on_which_they_differ():
    assert review_set([A, B]) == [False, False, True, False, True, True]


def test_three_runs_flag_a_token_on_which_only_the_third_differs():
    # Index 3: A and B agree, C does not.
    assert review_set([A, B, C]) == [False, False, True, True, True, True]


def test_score_against_reference_a():
    s = score_review_set(review_set([A, B]), GOLD, A)
    # Flagged 2, 4, 5. A is wrong at 4 and 5 of them, and at 1 outside the list.
    assert s["tokens"] == 6
    assert s["flagged"] == 3
    assert s["reference_errors"] == 3
    assert s["flagged_errors"] == 2
    assert s["errors_not_flagged"] == 1
    assert s["hit_rate"] == pytest.approx(2 / 3)
    assert s["catch_rate"] == pytest.approx(2 / 3)
    assert s["error_rate"] == pytest.approx(3 / 6)


def test_score_depends_on_the_reference():
    # Same list, reference C: wrong at 1, 3, 4, 5, of which 4 and 5 are flagged.
    s = score_review_set(review_set([A, B]), GOLD, C)
    assert (s["flagged_errors"], s["reference_errors"]) == (2, 4)
    assert s["hit_rate"] == pytest.approx(2 / 3)
    assert s["catch_rate"] == pytest.approx(2 / 4)


def test_empty_list_and_faultless_reference_give_no_rate():
    s = score_review_set([False] * 6, GOLD, GOLD)
    assert s["flagged"] == 0 and s["reference_errors"] == 0
    assert s["hit_rate"] is None and s["catch_rate"] is None


def test_any_wrong_counts_only_flagged_tokens():
    # A list from A and B: on each of its 3 tokens one of the two is wrong.
    assert any_wrong(review_set([A, B]), GOLD, [A, B]) == 3
    # Flag index 0 and 1 by hand: both runs right at 0, both wrong at 1.
    assert any_wrong([True, True, False, False, False, False], GOLD, [A, B]) == 1


def test_lengths_must_match():
    with pytest.raises(ValueError, match="different length"):
        review_set([A, B[:5]])
    with pytest.raises(ValueError, match="at least two"):
        review_set([A])
    with pytest.raises(ValueError, match="5 flags"):
        score_review_set([True] * 5, GOLD, A)
