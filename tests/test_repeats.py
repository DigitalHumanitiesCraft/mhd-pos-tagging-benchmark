"""Tests for run-to-run variance: evaluation/repeats.py and `evaluate --repeats`.

No real CLI is called: subprocess.run is faked and returns other tags per call.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest
from click.testing import CliRunner

from mhd_pos_benchmark.cli import cli
from mhd_pos_benchmark.evaluation.comparator import AlignedPair, AlignmentResult
from mhd_pos_benchmark.evaluation.repeats import format_summary, summarize_repeats

FIXTURES = Path(__file__).parent / "fixtures"


def _run(doc: str, gold: list[str], pred: list[str]) -> AlignmentResult:
    pairs = [
        AlignedPair(token_id=f"t{i}", form="w", form_diplomatic="w", gold=g, predicted=p)
        for i, (g, p) in enumerate(zip(gold, pred))
    ]
    return AlignmentResult(document_id=doc, pairs=pairs, total_tokens=len(pairs), excluded_tokens=0)


GOLD = ["A", "A", "A", "A", "A"]


class TestSummarize:
    def test_numbers_on_a_hand_computed_example(self):
        # token:        0    1    2    3    4
        r1 = _run("D", GOLD, ["A", "A", "A", "B", "B"])  # 3 correct
        r2 = _run("D", GOLD, ["A", "A", "B", "B", "B"])  # 2 correct
        r3 = _run("D", GOLD, ["A", "B", "B", "B", "C"])  # 1 correct
        s = summarize_repeats(["rep-1", "rep-2", "rep-3"], [[r1], [r2], [r3]])

        assert [r["correct"] for r in s["runs"]] == [3, 2, 1]
        assert all(r["tokens"] == 5 for r in s["runs"])
        acc = s["accuracy"]
        assert acc["mean"] == pytest.approx(0.4)
        assert (acc["min"], acc["max"]) == (0.2, 0.6)
        assert acc["range"] == pytest.approx(0.4)
        # accuracies 0.6, 0.4, 0.2: sample sd = sqrt(0.08 / 2) = 0.2, not sqrt(0.08 / 3)
        assert acc["sd"] == pytest.approx(0.2)
        pw = {(p["a"], p["b"]): p["same"] for p in s["pairwise_agreement"]}
        assert pw == {("rep-1", "rep-2"): 4, ("rep-1", "rep-3"): 2, ("rep-2", "rep-3"): 3}
        # tokens 0 (all A) and 3 (all B) agree across all three runs
        assert s["all_same"]["count"] == 2
        assert s["all_same"]["correct"] == 1
        # flip: right in one run and wrong in another: tokens 1 and 2.
        # Token 0 is always right, tokens 3 and 4 are always wrong (4 with two
        # different wrong tags, which is disagreement but no flip).
        assert s["flip"]["count"] == 2
        assert s["flip"]["tokens"] == 5

    def test_all_same_looks_at_every_run_not_only_the_first_two(self):
        r1 = _run("D", GOLD, ["A", "A", "A", "A", "A"])
        r2 = _run("D", GOLD, ["A", "A", "A", "A", "A"])
        r3 = _run("D", GOLD, ["A", "A", "A", "A", "B"])
        s = summarize_repeats(["a", "b", "c"], [[r1], [r2], [r3]])
        assert s["all_same"]["count"] == 4

    def test_always_wrong_token_is_not_a_flip(self):
        r1 = _run("D", GOLD, ["B", "A", "A", "A", "A"])
        r2 = _run("D", GOLD, ["C", "A", "A", "A", "A"])
        s = summarize_repeats(["a", "b"], [[r1], [r2]])
        assert s["flip"]["count"] == 0

    def test_identical_runs_have_zero_spread(self):
        r = _run("D", GOLD, ["A", "A", "B", "A", "A"])
        s = summarize_repeats(["a", "b"], [[r], [r]])
        assert s["accuracy"]["sd"] == 0.0
        assert s["all_same"]["share"] == 1.0
        assert s["flip"]["count"] == 0

    def test_fewer_than_two_runs_is_an_error(self):
        with pytest.raises(ValueError, match="at least 2"):
            summarize_repeats(["a"], [[_run("D", GOLD, GOLD)]])

    def test_other_tokens_are_an_error(self):
        short = _run("D", GOLD[:4], GOLD[:4])
        with pytest.raises(ValueError, match="b does not cover the same tokens"):
            summarize_repeats(["a", "b"], [[_run("D", GOLD, GOLD)], [short]])

    def test_other_gold_is_an_error(self):
        other = _run("D", ["A", "A", "A", "A", "B"], GOLD)
        with pytest.raises(ValueError, match="other gold"):
            summarize_repeats(["a", "b"], [[_run("D", GOLD, GOLD)], [other]])

    def test_every_number_in_the_text_names_its_set(self):
        r1 = _run("D", GOLD, ["A", "A", "A", "B", "B"])
        r2 = _run("D", GOLD, ["A", "A", "B", "B", "B"])
        text = "\n".join(format_summary(summarize_repeats(["a", "b"], [[r1], [r2]])))
        assert "(3 of 5)" in text
        assert "a vs b: 4 of 5" in text
        assert "in all 2 runs: 4 of 5" in text
        assert "of these correct: 2 of 4" in text
        assert "wrong in at least one: 1 of 5" in text
        assert "sample sd, n-1 = 1" in text


def _fake_cli(monkeypatch, tags_by_call: list[list[str]]):
    """Fake the codex-like CLI: call k answers tags_by_call[k]."""
    monkeypatch.setattr(
        "mhd_pos_benchmark.adapters.generic_cli.shutil.which", lambda _: "/usr/bin/fakecli"
    )
    monkeypatch.setattr("mhd_pos_benchmark.adapters.generic_cli.time.sleep", lambda _: None)
    calls: list[list[str]] = []
    queue = list(tags_by_call)

    def fake_run(cmd, **kwargs):
        # subprocess.run is one object for every module: answer the version probe too
        if cmd[-1:] == ["--version"]:
            return subprocess.CompletedProcess(args=[], returncode=0, stdout="fakecli 1\n", stderr="")
        calls.append(cmd)
        return subprocess.CompletedProcess(
            args=[], returncode=0, stdout=json.dumps(queue.pop(0)), stderr="",
        )

    monkeypatch.setattr("mhd_pos_benchmark.adapters.generic_cli.subprocess.run", fake_run)
    return calls


ALL_NOM = ["NOM"] * 7
GOLD_SAMPLE = ["NOM", "VRB", "PRP", "DET", "NOM", "PRP", "DET"]
EVAL = ["evaluate", str(FIXTURES), "--adapter", "cli", "--cli-cmd", "fakecli -p",
        "--model", "m"]


class TestEvaluateRepeats:
    def test_every_repetition_gets_its_own_directory_and_metadata(self, monkeypatch, tmp_path):
        _fake_cli(monkeypatch, [GOLD_SAMPLE, ALL_NOM, GOLD_SAMPLE])
        out = tmp_path / "out.json"
        result = CliRunner().invoke(cli, [
            *EVAL, "--cache-dir", str(tmp_path / "c"), "--repeats", "3",
            "--output", str(out),
        ])
        assert result.exit_code == 0, result.output
        for k in (1, 2, 3):
            d = tmp_path / "c" / f"rep-{k}" / "m"
            assert (d / "predictions.jsonl").exists(), k
            runs = json.loads((d / "run_metadata.json").read_text(encoding="utf-8"))["runs"]
            assert len(runs) == 1
            assert runs[0]["counters"]["calls_total"] == 1
        assert not (tmp_path / "c" / "m").exists()
        # three distinct runs, not one run written three times
        preds = [
            (tmp_path / "c" / f"rep-{k}" / "m" / "predictions.jsonl").read_text(encoding="utf-8")
            for k in (1, 2, 3)
        ]
        assert preds[0] != preds[1]
        assert preds[0] == preds[2]
        assert "Repetition 3 of 3" in result.output
        assert "7 of 7" in result.output
        assert "same tag in all 3 runs" in result.output
        data = json.loads(out.read_text(encoding="utf-8"))
        assert len(data["repeats"]) == 3
        assert data["summary"]["repetitions"] == 3
        assert data["summary"]["accuracy"]["sd_denominator"] == 2
        assert b"\r" not in out.read_bytes()

    def test_without_repeats_the_layout_is_unchanged(self, monkeypatch, tmp_path):
        _fake_cli(monkeypatch, [GOLD_SAMPLE])
        result = CliRunner().invoke(cli, [*EVAL, "--cache-dir", str(tmp_path)])
        assert result.exit_code == 0, result.output
        assert (tmp_path / "m" / "predictions.jsonl").exists()
        assert (tmp_path / "m" / "run_metadata.json").exists()
        assert list(tmp_path.glob("rep-*")) == []

    def test_a_complete_repetition_is_served_from_its_cache(self, monkeypatch, tmp_path):
        _fake_cli(monkeypatch, [GOLD_SAMPLE, ALL_NOM])
        first = CliRunner().invoke(cli, [*EVAL, "--cache-dir", str(tmp_path), "--repeats", "2"])
        assert first.exit_code == 0, first.output

        calls = _fake_cli(monkeypatch, [])
        again = CliRunner().invoke(cli, [*EVAL, "--cache-dir", str(tmp_path), "--repeats", "2"])
        assert again.exit_code == 0, again.output
        assert calls == []

    def test_one_repetition_still_uses_the_rep_layout(self, monkeypatch, tmp_path):
        _fake_cli(monkeypatch, [GOLD_SAMPLE])
        result = CliRunner().invoke(cli, [*EVAL, "--cache-dir", str(tmp_path), "--repeats", "1"])
        assert result.exit_code == 0, result.output
        assert (tmp_path / "rep-1" / "m" / "predictions.jsonl").exists()
        assert "no variance to summarise" in result.output

    @pytest.mark.parametrize("adapter", ["passthrough", "majority"])
    def test_baselines_refuse_repeats(self, adapter):
        result = CliRunner().invoke(cli, [
            "evaluate", str(FIXTURES), "--adapter", adapter, "--repeats", "2",
        ])
        assert result.exit_code == 2
        assert "--repeats needs a model adapter" in result.output

    def test_a_foreign_cache_in_one_repetition_is_refused(self, monkeypatch, tmp_path):
        _fake_cli(monkeypatch, [GOLD_SAMPLE])
        CliRunner().invoke(cli, [*EVAL, "--cache-dir", str(tmp_path), "--repeats", "1"])
        _fake_cli(monkeypatch, [GOLD_SAMPLE])
        other = CliRunner().invoke(cli, [
            "evaluate", str(FIXTURES), "--adapter", "cli", "--cli-cmd", "fakecli --x -p",
            "--model", "m", "--cache-dir", str(tmp_path), "--repeats", "1",
        ])
        assert other.exit_code == 2
        assert "different or unrecorded" in other.output


def _make_reps(monkeypatch, tmp_path, tags):
    _fake_cli(monkeypatch, tags)
    result = CliRunner().invoke(cli, [
        *EVAL, "--cache-dir", str(tmp_path), "--repeats", str(len(tags)),
    ])
    assert result.exit_code == 0, result.output
    return result


class TestRepeatsCommand:
    def test_same_numbers_as_the_evaluate_summary(self, monkeypatch, tmp_path):
        out1, out2 = tmp_path / "a.json", tmp_path / "b.json"
        _fake_cli(monkeypatch, [GOLD_SAMPLE, ALL_NOM, GOLD_SAMPLE])
        CliRunner().invoke(cli, [
            *EVAL, "--cache-dir", str(tmp_path / "c"), "--repeats", "3", "--output", str(out1),
        ])
        result = CliRunner().invoke(cli, [
            "repeats", str(FIXTURES), "--cache-dir", str(tmp_path / "c"),
            "--model", "m", "--output", str(out2),
        ])
        assert result.exit_code == 0, result.output
        s1 = json.loads(out1.read_text(encoding="utf-8"))["summary"]
        s2 = json.loads(out2.read_text(encoding="utf-8"))["summary"]
        assert s1 == s2

    def test_fewer_than_two_repetitions(self, monkeypatch, tmp_path):
        _make_reps(monkeypatch, tmp_path, [GOLD_SAMPLE])
        result = CliRunner().invoke(cli, [
            "repeats", str(FIXTURES), "--cache-dir", str(tmp_path), "--model", "m",
        ])
        assert result.exit_code == 2
        assert "at least 2 repetitions" in result.output

    def test_incomplete_repetition_names_repetition_and_document(self, monkeypatch, tmp_path):
        _make_reps(monkeypatch, tmp_path, [GOLD_SAMPLE, ALL_NOM])
        (tmp_path / "rep-2" / "m" / "predictions.jsonl").write_text("", encoding="utf-8")
        result = CliRunner().invoke(cli, [
            "repeats", str(FIXTURES), "--cache-dir", str(tmp_path), "--model", "m",
        ])
        assert result.exit_code == 2
        assert "rep-2 is incomplete" in result.output
        assert "T001" in result.output

    def test_wrong_length_counts_as_incomplete(self, monkeypatch, tmp_path):
        _make_reps(monkeypatch, tmp_path, [GOLD_SAMPLE, ALL_NOM])
        f = tmp_path / "rep-2" / "m" / "predictions.jsonl"
        entry = json.loads(f.read_text(encoding="utf-8").splitlines()[0])
        entry["predictions"] = entry["predictions"][:-1]
        f.write_text(json.dumps(entry) + "\n", encoding="utf-8")
        result = CliRunner().invoke(cli, [
            "repeats", str(FIXTURES), "--cache-dir", str(tmp_path), "--model", "m",
        ])
        assert result.exit_code == 2
        assert "rep-2 is incomplete" in result.output

    def test_different_config_hashes_are_refused(self, monkeypatch, tmp_path):
        _make_reps(monkeypatch, tmp_path, [GOLD_SAMPLE, ALL_NOM])
        f = tmp_path / "rep-2" / "m" / "predictions.jsonl"
        entry = json.loads(f.read_text(encoding="utf-8").splitlines()[0])
        entry["config_hash"] = "0" * 12
        f.write_text(json.dumps(entry) + "\n", encoding="utf-8")
        result = CliRunner().invoke(cli, [
            "repeats", str(FIXTURES), "--cache-dir", str(tmp_path), "--model", "m",
        ])
        assert result.exit_code == 2
        assert "different configs" in result.output

    def test_gap_in_numbering_is_refused(self, monkeypatch, tmp_path):
        _make_reps(monkeypatch, tmp_path, [GOLD_SAMPLE, ALL_NOM, GOLD_SAMPLE])
        import shutil

        shutil.rmtree(tmp_path / "rep-2")
        result = CliRunner().invoke(cli, [
            "repeats", str(FIXTURES), "--cache-dir", str(tmp_path), "--model", "m",
        ])
        assert result.exit_code == 2
        assert "missing: rep-2" in result.output
