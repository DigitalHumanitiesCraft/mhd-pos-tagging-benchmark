"""Tests for `mhd-bench consensus` and `mhd-bench delta`.

Synthetic corpus only: tests/fixtures_parts/parts.xml, copied into tmp_path.
Its eight evaluable tokens (gold NOM VRB ADV PRP DET NOM NOM VEX):

    index  token  note
    0      t1_m1  truncated under input form version 1 (two parts)
    1      t2_m1  truncated
    2      t3_m1  truncated
    3      t4_m1  multimod, never truncated
    4      t4_m2  multimod, never truncated
    5      t5_m1  one part
    6      t6_m1  truncated
    7      t7_m1  gold VEX, the only VA* token
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest
from click.testing import CliRunner

from mhd_pos_benchmark.cli import cli
from mhd_pos_benchmark.data.rem_parser import parse_document
from mhd_pos_benchmark.evaluation.consensus import consensus_report, format_consensus
from mhd_pos_benchmark.evaluation.delta import delta_report, format_delta, truncated_flags
from mhd_pos_benchmark.evaluation.stats_report import TokenFrame, build_frame, keep_token
from mhd_pos_benchmark.mapping.tagset_mapper import TagsetMapper

PARTS_XML = Path(__file__).parent / "fixtures_parts" / "parts.xml"
GOLD = ["NOM", "VRB", "ADV", "PRP", "DET", "NOM", "NOM", "VEX"]

#              0      1      2      3      4      5      6      7
A = ["NOM", "NOM", "ADV", "PRP", "PRO", "NOM", "ADJ", "VEX"]
B = ["NOM", "NOM", "PRP", "PRP", "DET", "NOM", "ADV", "VRB"]
# consensus: 0 1 3 5 (right 0 3 5, wrong 1). dissent: 2 (a right), 4 (b right),
# 6 (both wrong), 7 (a right).

BEFORE = ["ADJ", "VRB", "PRP", "PRP", "DET", "ADV", "ADJ", "VEX"]
AFTER = ["NOM", "NOM", "PRP", "PRP", "DET", "NOM", "ADV", "VEX"]
# won: 0 (truncated), 5 (rest). lost: 1 (truncated). wrong to other wrong: 6.
OTHER = ["NOM", "VRB", "PRP", "PRP", "DET", "NOM", "NOM", "VEX"]  # 7 of 8 right, no change


@pytest.fixture
def documents():
    doc = parse_document(PARTS_XML)
    TagsetMapper().map_document(doc)
    assert [t.pos_mhdbdb for t in doc.mappable_tokens] == GOLD
    return [doc]


@pytest.fixture
def corpus(tmp_path):
    d = tmp_path / "corpus"
    d.mkdir()
    shutil.copy(PARTS_XML, d / "P001.xml")
    return d


def write_cache(root: Path, model: str, tags: list[str]) -> None:
    path = root / model / "predictions.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    entry = {"document_id": "P001", "predictions": tags, "config_hash": "h"}
    path.write_text(json.dumps(entry) + "\n", encoding="utf-8")


def tags_of(pred: list[str], indices=range(8)) -> list[tuple[str, str]]:
    return [(GOLD[i], pred[i]) for i in indices]


def frame_of(documents, gold_mode="raw") -> TokenFrame:
    return build_frame(documents, gold_mode)


def invoke(args):
    return CliRunner().invoke(cli, args)


# ---------------------------------------------------------------- consensus


class TestConsensusReport:
    def report(self, documents, gold_mode="raw"):
        frame = frame_of(documents, gold_mode)
        keep = [i for i in range(8) if keep_token(["NA", "VVPP", "PTKA", "APPR", "DDART",
                                                    "NA", "NA", "VAFIN"][i], gold_mode)]
        return consensus_report(frame, tags_of(A, keep), tags_of(B, keep), "a", "b")

    def test_numbers_on_a_hand_computed_example(self, documents):
        r = self.report(documents)
        assert r["tokens"] == 8
        assert (r["a"]["correct"], r["b"]["correct"]) == (5, 4)
        assert r["consensus"] == {"count": 4, "right": 3, "wrong": 1}
        assert r["dissent"] == {"count": 4, "a_right": 2, "b_right": 1, "both_wrong": 1}

    def test_consensus_and_dissent_partition_the_tokens(self, documents):
        r = self.report(documents)
        d = r["dissent"]
        assert r["consensus"]["count"] + d["count"] == r["tokens"]
        assert d["a_right"] + d["b_right"] + d["both_wrong"] == d["count"]

    def test_tokens_with_different_tags_are_no_consensus(self, documents):
        # a and b differ on index 2 (gold ADV) and both are wrong
        frame = frame_of(documents)
        a = tags_of(["NOM", "NOM", "ADJ", "PRP", "DET", "NOM", "NOM", "VEX"])
        b = tags_of(["NOM", "NOM", "PRP", "PRP", "DET", "NOM", "NOM", "VEX"])
        r = consensus_report(frame, a, b, "a", "b")
        assert r["consensus"]["count"] == 7
        assert r["dissent"] == {"count": 1, "a_right": 0, "b_right": 0, "both_wrong": 1}

    def test_accuracy_within_consensus_divides_by_the_consensus_tokens(self, documents):
        lines = format_consensus(self.report(documents))
        assert "  accuracy within consensus: 3 of 4 (75.00%)" in lines

    def test_top_pairs_are_unordered_and_sorted(self, documents):
        r = self.report(documents)
        assert r["top_dissent_pairs"] == [
            {"tags": ["ADJ", "ADV"], "count": 1},
            {"tags": ["ADV", "PRP"], "count": 1},
            {"tags": ["DET", "PRO"], "count": 1},
            {"tags": ["VEX", "VRB"], "count": 1},
        ]
        assert r["top_consensus_errors"] == [{"gold": "VRB", "predicted": "NOM", "count": 1}]

    def test_swapped_models_give_the_same_pairs(self, documents):
        frame = frame_of(documents)
        r = consensus_report(frame, tags_of(B), tags_of(A), "b", "a")
        assert [p["tags"] for p in r["top_dissent_pairs"]] == [
            ["ADJ", "ADV"], ["ADV", "PRP"], ["DET", "PRO"], ["VEX", "VRB"],
        ]
        assert r["dissent"]["a_right"] == 1 and r["dissent"]["b_right"] == 2

    def test_per_document_counts(self, documents):
        r = self.report(documents)
        assert r["documents"] == [{"id": "P001", "tokens": 8, "consensus": 4, "dissent": 4}]

    def test_va_excluded_drops_the_auxiliary_token(self, documents):
        r = self.report(documents, "va-excluded")
        assert r["tokens"] == 7
        assert (r["a"]["correct"], r["b"]["correct"]) == (4, 4)
        assert r["dissent"] == {"count": 3, "a_right": 1, "b_right": 1, "both_wrong": 1}

    def test_every_number_in_the_text_names_its_set(self, documents):
        text = "\n".join(format_consensus(self.report(documents)))
        assert "Consensus (same tag): 4 of 8 (50.00%)" in text
        assert "Dissent (different tags): 4 of 8 (50.00%)" in text
        assert "only a right: 2 of 4 (50.00%)" in text
        assert "both wrong: 1 of 4 (25.00%)" in text
        assert "VRB to NOM: 1 of 1 (100.00%)" in text

    def test_mismatching_lengths_are_an_error(self, documents):
        with pytest.raises(ValueError, match="7 and 8 predictions for 8 tokens"):
            consensus_report(frame_of(documents), tags_of(A, range(7)), tags_of(B), "a", "b")


class TestConsensusCli:
    def run(self, corpus, tmp_path, a=A, b=B, extra=(), models="ma,mb"):
        write_cache(tmp_path / "caches", "ma", a)
        write_cache(tmp_path / "caches", "mb", b)
        out = tmp_path / "out.json"
        result = invoke(["consensus", str(corpus), "--cache-dir", str(tmp_path / "caches"),
                         "--models", models, "--documents", "P001",
                         "--output", str(out), *extra])
        return result, out

    def test_json_output(self, corpus, tmp_path):
        result, out = self.run(corpus, tmp_path)
        assert result.exit_code == 0, result.output
        data = json.loads(out.read_text(encoding="utf-8"))
        assert data["consensus"] == {"count": 4, "right": 3, "wrong": 1}
        assert data["gold"] == "raw"
        assert b"\r\n" not in out.read_bytes()

    def test_va_excluded_filters(self, corpus, tmp_path):
        result, out = self.run(corpus, tmp_path, extra=("--gold", "va-excluded"))
        assert result.exit_code == 0, result.output
        data = json.loads(out.read_text(encoding="utf-8"))
        assert data["tokens"] == 7
        assert data["dissent"]["count"] == 3

    def test_second_directory(self, corpus, tmp_path):
        write_cache(tmp_path / "other", "ma", B)
        result, out = self.run(corpus, tmp_path, extra=("--cache-dir-b", str(tmp_path / "other")),
                               models="ma,ma")
        assert result.exit_code == 0, result.output
        data = json.loads(out.read_text(encoding="utf-8"))
        assert data["a"]["correct"] == 5 and data["b"]["correct"] == 4

    def test_same_model_in_the_same_directory_is_an_error(self, corpus, tmp_path):
        result, _ = self.run(corpus, tmp_path, models="ma,ma")
        assert result.exit_code == 2
        assert "same run" in result.output

    def test_not_two_models_is_an_error(self, corpus, tmp_path):
        result, _ = self.run(corpus, tmp_path, models="ma,mb,mc")
        assert result.exit_code == 2
        assert "exactly two" in result.output

    def test_too_short_predictions_are_an_error(self, corpus, tmp_path):
        result, out = self.run(corpus, tmp_path, b=B[:7])
        assert result.exit_code == 2
        assert "mb" in result.output
        assert not out.exists()

    def test_too_long_predictions_are_an_error(self, corpus, tmp_path):
        result, _ = self.run(corpus, tmp_path, b=[*B, "NOM"])
        assert result.exit_code == 2

    def test_missing_model_is_an_error(self, corpus, tmp_path):
        result, _ = self.run(corpus, tmp_path, models="ma,nope")
        assert result.exit_code == 2
        assert "nope" in result.output


# -------------------------------------------------------------------- delta


def pair_tags(before, after):
    return [tags_of(before)], [tags_of(after)]


class TestDeltaReport:
    def report(self, documents, pairs=None, before=None, after=None):
        frame = frame_of(documents)
        pairs = pairs or [("b1", "a1")]
        before = before or [tags_of(BEFORE)]
        after = after or [tags_of(AFTER)]
        return delta_report(frame, truncated_flags(documents), pairs, before, after)

    def test_numbers_on_a_hand_computed_example(self, documents):
        x = self.report(documents)["pairs"][0]["all"]
        assert (x["tokens"], x["before_correct"], x["after_correct"]) == (8, 4, 5)
        assert x["diff_pp"] == pytest.approx(12.5)
        assert (x["changed"], x["won"], x["lost"], x["wrong_to_other_wrong"]) == (4, 2, 1, 1)
        assert x["won"] + x["lost"] + x["wrong_to_other_wrong"] == x["changed"]
        # exact two-sided binomial test, 2 of 3: p = 1.0
        assert x["p_mcnemar"] == pytest.approx(1.0)

    def test_won_and_lost_are_not_swapped(self, documents):
        x = self.report(documents)["pairs"][0]["all"]
        assert (x["won"], x["lost"]) == (2, 1)
        reverse = self.report(documents, before=[tags_of(AFTER)], after=[tags_of(BEFORE)])
        y = reverse["pairs"][0]["all"]
        assert (y["won"], y["lost"]) == (1, 2)
        assert y["diff_pp"] == pytest.approx(-12.5)

    def test_truncated_subset_has_only_the_truncated_tokens(self, documents):
        r = self.report(documents)
        assert r["truncated_tokens"] == 4
        t = r["pairs"][0]["truncated"]
        assert t["tokens"] == 4
        assert (t["before_correct"], t["after_correct"]) == (1, 1)
        assert (t["won"], t["lost"], t["wrong_to_other_wrong"]) == (1, 1, 1)

    def test_rest_subset_is_the_complement(self, documents):
        p = self.report(documents)["pairs"][0]
        rest = p["rest"]
        assert rest["tokens"] == 4
        assert (rest["before_correct"], rest["after_correct"]) == (3, 4)
        assert rest["diff_pp"] == pytest.approx(25.0)
        for key in ("tokens", "before_correct", "after_correct", "changed", "won", "lost"):
            assert p["truncated"][key] + rest[key] == p["all"][key]

    def test_multimod_tokens_are_not_in_the_truncated_subset(self, documents):
        flags = truncated_flags(documents)
        assert flags == [True, True, True, False, False, False, True, False]

    def test_va_excluded_flags_follow_the_frame(self, documents):
        assert len(truncated_flags(documents, "va-excluded")) == len(frame_of(documents, "va-excluded")) == 7

    def test_summary_over_pairs(self, documents):
        r = self.report(
            documents,
            pairs=[("b1", "a1"), ("b2", "a2")],
            before=[tags_of(BEFORE), tags_of(OTHER)],
            after=[tags_of(AFTER), tags_of(OTHER)],
        )
        s = r["summary"]["all"]
        assert s["pairs"] == 2
        assert s["mean_diff_pp"] == pytest.approx(6.25)
        assert (s["min_diff_pp"], s["max_diff_pp"]) == (pytest.approx(0.0), pytest.approx(12.5))
        # before: 50.0 and 87.5, after: 62.5 and 87.5
        assert s["range_before_pp"] == pytest.approx(37.5)
        assert s["range_after_pp"] == pytest.approx(25.0)

    def test_text_names_sets_and_says_there_is_no_holm(self, documents):
        text = "\n".join(format_delta(self.report(documents)))
        assert "no Holm correction" in text
        assert "before 4 of 8 (50.00%), after 5 of 8 (62.50%), diff +12.50 pp" in text
        assert "changed 4 of 8 (50.00%): won 2, lost 1, wrong to other wrong 1" in text
        assert "(4 of 8)" in text

    def test_a_run_with_too_few_tokens_is_an_error(self, documents):
        with pytest.raises(ValueError, match="a run has 7 tokens, the frame 8"):
            self.report(documents, before=[tags_of(BEFORE, range(7))])

    def test_no_pairs_is_an_error(self, documents):
        with pytest.raises(ValueError, match="at least one pair"):
            delta_report(frame_of(documents), truncated_flags(documents), [], [], [])

    def test_other_gold_is_an_error(self, documents):
        wrong = [("XXX", p) for _, p in tags_of(AFTER)]
        with pytest.raises(ValueError, match="other gold"):
            self.report(documents, after=[wrong])


class TestDeltaCli:
    def run(self, corpus, tmp_path, pairs="mb:ma", before=BEFORE, after=AFTER, extra=()):
        write_cache(tmp_path / "before", "mb", before)
        write_cache(tmp_path / "after", "ma", after)
        out = tmp_path / "out.json"
        result = invoke(["delta", str(corpus), "--before-dir", str(tmp_path / "before"),
                         "--after-dir", str(tmp_path / "after"), "--pairs", pairs,
                         "--documents", "P001", "--output", str(out), *extra])
        return result, out

    def test_json_output(self, corpus, tmp_path):
        result, out = self.run(corpus, tmp_path)
        assert result.exit_code == 0, result.output
        data = json.loads(out.read_text(encoding="utf-8"))
        x = data["pairs"][0]["all"]
        assert (x["won"], x["lost"]) == (2, 1)
        assert data["pairs"][0]["truncated"]["tokens"] == 4
        assert b"\r\n" not in out.read_bytes()

    def test_va_excluded_filters(self, corpus, tmp_path):
        result, out = self.run(corpus, tmp_path, extra=("--gold", "va-excluded"))
        assert result.exit_code == 0, result.output
        assert json.loads(out.read_text(encoding="utf-8"))["pairs"][0]["all"]["tokens"] == 7

    def test_pair_without_colon_is_a_usage_error(self, corpus, tmp_path):
        result, _ = self.run(corpus, tmp_path, pairs="mb")
        assert result.exit_code == 2
        assert "before:after" in result.output

    def test_too_short_before_run_is_an_error(self, corpus, tmp_path):
        result, out = self.run(corpus, tmp_path, before=BEFORE[:7])
        assert result.exit_code == 2
        assert "mb" in result.output
        assert not out.exists()

    def test_too_long_after_run_is_an_error(self, corpus, tmp_path):
        result, _ = self.run(corpus, tmp_path, after=[*AFTER, "NOM"])
        assert result.exit_code == 2

    def test_missing_run_is_an_error(self, corpus, tmp_path):
        result, _ = self.run(corpus, tmp_path, pairs="mb:nope")
        assert result.exit_code == 2
        assert "nope" in result.output
