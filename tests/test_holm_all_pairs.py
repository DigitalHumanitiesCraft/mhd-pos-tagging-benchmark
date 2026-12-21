"""scripts/holm_all_pairs.py: every pair of the listed runs, once, and no other."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location(
    "holm_all_pairs", ROOT / "scripts" / "holm_all_pairs.py")
holm_all_pairs = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(holm_all_pairs)


def _run(tmp_path, *pairs: str, runs: str = "ABC") -> int:
    """Check a file with the given runs and pairs, one letter per run."""
    rows = [{"a": a, "b": b, "n10": 9, "n01": 1, "diff": 0.1,
             "p_mcnemar": 0.01, "p_sentence": 0.01} for a, b in pairs]
    stats = {"alpha": 0.05, "tokens": 100, "gold": "raw",
             "runs": [{"name": n} for n in runs], "families": [{"pairs": rows}]}
    path = tmp_path / "stats.json"
    path.write_text(json.dumps({"stats": stats}), encoding="utf-8")
    return holm_all_pairs.main(str(path))


def test_all_pairs_in_any_order_pass(tmp_path, capsys):
    assert _run(tmp_path, "BA", "AC", "CB") == 0
    assert "3 pairs of 3 runs as one Holm family" in capsys.readouterr().out


@pytest.mark.parametrize("wrong, named", [("AA", "A:A"), ("BX", "B:X")])
def test_a_wrong_pair_does_not_hide_a_missing_one(tmp_path, capsys, wrong, named):
    # Three rows for three runs: the number is right, but B:C is missing.
    assert _run(tmp_path, "AB", "AC", wrong) == 1
    out = capsys.readouterr()
    assert out.err.rstrip().endswith(f": {named}")
    assert out.out == ""


def test_a_run_name_listed_twice_is_refused(tmp_path, capsys):
    # A:B would count for both runs called A.
    assert _run(tmp_path, "AA", "AB", runs="AAB") == 1
    out = capsys.readouterr()
    assert "run name listed twice: A" in out.err
    assert out.out == ""


def test_missing_pairs_are_named_for_contrasts(tmp_path, capsys):
    assert _run(tmp_path, "AB") == 1
    assert "--contrasts A:C,B:C" in capsys.readouterr().err


def test_a_pair_tested_twice_is_refused(tmp_path, capsys):
    assert _run(tmp_path, "AB", "BA", "AC") == 1
    assert "1 pair(s) tested twice" in capsys.readouterr().err


@pytest.mark.parametrize("name", ["c200-raw", "c200-va-excluded", "c2000-raw", "c2000-va-excluded"])
def test_published_files_hold_every_pair(name, capsys):
    path = ROOT / "docs" / "analysis" / "v2-2026-12" / f"stats-{name}.json"
    assert holm_all_pairs.main(str(path)) == 0
