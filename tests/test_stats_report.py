"""compare --stats: token frame, Holm families and the robustness verdict."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from mhd_pos_benchmark.data.rem_parser import parse_document
from mhd_pos_benchmark.evaluation.comparator import AlignedPair, AlignmentResult
from mhd_pos_benchmark.evaluation.significance import holm_adjust, mcnemar_exact
from mhd_pos_benchmark.evaluation.stats_report import (
    _adjust_family,
    analyse,
    build_frame,
    correctness,
    keep_token,
)
from mhd_pos_benchmark.mapping.tagset_mapper import TagsetMapper

SEGMENTS_DIR = Path(__file__).parent / "fixtures_segments"


@pytest.fixture
def doc():
    d = parse_document(SEGMENTS_DIR / "segments.xml")
    TagsetMapper().map_document(d)
    return d


def _alignment(doc, wrong: set[int] = frozenset()) -> AlignmentResult:
    """A run that is right everywhere except at the given mappable positions."""
    pairs = [
        AlignedPair(t.id, t.form_modernized, t.form_diplomatic, t.pos_mhdbdb,
                    "XXX" if i in wrong else t.pos_mhdbdb)
        for i, t in enumerate(doc.mappable_tokens)
    ]
    return AlignmentResult(doc.id, pairs, len(doc.tokens), len(doc.excluded_tokens))


def test_frame_counts_tokens_and_sentences(doc):
    frame = build_frame([doc])
    assert len(frame) == 15  # 18 tokens, 3 punctuation marks excluded
    assert len(set(frame.sentence_ids)) == 4
    assert set(frame.doc_ids) == {"S001"}


def test_va_excluded_drops_exactly_the_auxiliaries(doc):
    frame = build_frame([doc], "va-excluded")
    assert len(frame) == 12  # was, hat, ist
    dropped = {k[1] for k in build_frame([doc]).token_keys} - {k[1] for k in frame.token_keys}
    assert dropped == {"t2_m1", "t8_m1", "t12_m1"}


def test_unknown_gold_mode_is_an_error():
    with pytest.raises(ValueError, match="unknown gold mode"):
        keep_token("NA", "adjusted")


def test_correctness_follows_frame_order(doc):
    frame = build_frame([doc])
    flags = correctness(frame, [_alignment(doc, wrong={0, 14})])
    assert flags == [False] + [True] * 13 + [False]


def test_correctness_refuses_a_run_with_missing_tokens(doc):
    frame = build_frame([doc])
    alignment = _alignment(doc)
    alignment.pairs.pop()
    with pytest.raises(ValueError, match="run lacks 1 of 15 tokens"):
        correctness(frame, [alignment])


def _runs(doc):
    frame = build_frame([doc])
    runs = {
        "a": correctness(frame, [_alignment(doc)]),
        "b": correctness(frame, [_alignment(doc, wrong={0, 1, 2, 3, 4, 5})]),
        "c": correctness(frame, [_alignment(doc, wrong={0, 6, 7})]),
        "d": correctness(frame, [_alignment(doc, wrong={9})]),
    }
    return frame, runs


def test_holm_family_is_the_configuration_group(doc):
    frame, runs = _runs(doc)
    groups = {"a": "g1", "b": "g1", "c": "g1", "d": "g2"}
    result = analyse(runs, frame, groups, contrasts=[("d", "a")], n_resamples=200)

    assert [f["family"] for f in result["families"]] == ["within g1", "planned contrasts"]
    assert result["pairs_tested"] == 4
    assert result["pairs_possible"] == 6

    within = result["families"][0]["pairs"]
    assert {(r["a"], r["b"]) for r in within} == {("a", "c"), ("a", "b"), ("c", "b")}
    raw = [mcnemar_exact(runs[r["a"]], runs[r["b"]]).p_value for r in within]
    assert [r["p_mcnemar"] for r in within] == pytest.approx(raw)
    # Corrected over the three pairs of the group, not over all four tested pairs.
    assert [r["holm_token"] for r in within] == pytest.approx(holm_adjust(raw))

    contrast = result["families"][1]["pairs"][0]
    assert (contrast["a"], contrast["b"]) == ("d", "a")
    assert contrast["holm_token"] == pytest.approx(contrast["p_mcnemar"])


def test_better_run_comes_first_and_counts_are_discordant_tokens(doc):
    frame, runs = _runs(doc)
    result = analyse(runs, frame, dict.fromkeys(runs, "g"), n_resamples=200)
    ab = next(r for r in result["families"][0]["pairs"] if {r["a"], r["b"]} == {"a", "b"})
    assert (ab["a"], ab["b"]) == ("a", "b")
    assert (ab["n10"], ab["n01"]) == (6, 0)
    assert ab["diff"] == pytest.approx(6 / 15)
    assert [r["name"] for r in result["runs"]] == ["a", "d", "c", "b"]
    assert result["runs"][0]["correct"] == 15


def test_contrast_inside_one_group_is_refused(doc):
    frame, runs = _runs(doc)
    with pytest.raises(ValueError, match="already tested there"):
        analyse(runs, frame, dict.fromkeys(runs, "g"), contrasts=[("a", "b")], n_resamples=50)


def test_robust_needs_both_corrected_levels():
    rows = [
        {"p_mcnemar": 0.001, "p_sentence": 0.2},
        {"p_mcnemar": 0.001, "p_sentence": 0.001},
        {"p_mcnemar": 0.4, "p_sentence": 0.001},
    ]
    _adjust_family(rows)
    assert [r["robust"] for r in rows] == [False, True, False]


def _write_cache(root: Path, model: str, doc_id: str, preds: list[str], config: str) -> None:
    (root / model).mkdir(parents=True)
    entry = {"document_id": doc_id, "predictions": preds, "config_hash": config}
    (root / model / "predictions.jsonl").write_text(json.dumps(entry) + "\n", encoding="utf-8")


def test_compare_stats_end_to_end(doc, tmp_path):
    from click.testing import CliRunner

    from mhd_pos_benchmark.cli import cli

    gold = [t.pos_mhdbdb for t in doc.mappable_tokens]
    worse = ["XXX"] * 6 + gold[6:]
    _write_cache(tmp_path, "m-right", "S001", gold, "h200")
    _write_cache(tmp_path, "m-worse", "S001", worse, "h200")
    _write_cache(tmp_path, "m-right-big", "S001", gold, "h2000")
    out = tmp_path / "cmp.json"

    result = CliRunner().invoke(cli, [
        "compare", str(SEGMENTS_DIR), "--cache-dir", str(tmp_path),
        "--models", "m-right,m-worse,m-right-big",
        "--stats", "--resamples", "200", "--contrasts", "m-right-big:m-right",
        "--gold", "va-excluded", "--output", str(out),
    ])

    assert result.exit_code == 0, result.output
    stats = json.loads(out.read_text(encoding="utf-8"))["stats"]
    assert stats["gold"] == "va-excluded"
    assert stats["tokens"] == 12
    assert stats["document_ids"] == ["S001"]
    assert [f["family"] for f in stats["families"]] == ["within config h200", "planned contrasts"]
    pair = stats["families"][0]["pairs"][0]
    # Of the 6 wrong tokens of m-worse one is an auxiliary (t2) and drops out.
    assert (pair["a"], pair["b"], pair["n10"], pair["n01"]) == ("m-right", "m-worse", 5, 0)
    assert "1 across configurations not tested" in " ".join(result.output.split())


def test_compare_stats_rejects_malformed_contrasts(doc, tmp_path):
    from click.testing import CliRunner

    from mhd_pos_benchmark.cli import cli

    gold = [t.pos_mhdbdb for t in doc.mappable_tokens]
    _write_cache(tmp_path, "m1", "S001", gold, "h")
    _write_cache(tmp_path, "m2", "S001", gold, "h")
    result = CliRunner().invoke(cli, [
        "compare", str(SEGMENTS_DIR), "--cache-dir", str(tmp_path),
        "--models", "m1,m2", "--stats", "--contrasts", "m1",
    ])
    assert result.exit_code != 0
    assert "expected 'a:b'" in result.output
