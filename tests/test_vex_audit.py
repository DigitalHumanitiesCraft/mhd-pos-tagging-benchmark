"""vex-audit: which VA* tokens are auxiliaries, and what accuracy follows."""

from __future__ import annotations

import csv
import json
from pathlib import Path

import pytest

from mhd_pos_benchmark.data.corpus import Document, Token
from mhd_pos_benchmark.data.rem_parser import parse_document
from mhd_pos_benchmark.evaluation.comparator import AlignedPair, AlignmentResult
from mhd_pos_benchmark.evaluation.vex_audit import (
    audit,
    classify_document,
    read_manual_labels,
    write_annotation_sheet,
)
from mhd_pos_benchmark.mapping.tagset_mapper import TagsetMapper

SEGMENTS_DIR = Path(__file__).parent / "fixtures_segments"


@pytest.fixture
def doc():
    d = parse_document(SEGMENTS_DIR / "segments.xml")
    TagsetMapper().map_document(d)
    return d


def _doc(*specs) -> Document:
    """Build a document from (pos, sentence, clause[, pos_gen[, lemma]]) tuples."""
    tokens = []
    for i, spec in enumerate(specs, start=1):
        pos, sentence, clause, *rest = spec
        tokens.append(Token(
            id=f"t{i}_m1", form_diplomatic=f"w{i}", form_modernized=f"w{i}", pos_hits=pos,
            pos_mhdbdb="VEX" if pos.startswith("VA") else "NOM",
            pos_gen=rest[0] if rest else pos,
            lemma=rest[1] if len(rest) > 1 else None,
            sentence=sentence, clause=clause,
        ))
    return Document(id="D1", tokens=tokens)


def _classes(document) -> dict[str, tuple[str, str]]:
    return {c.token_id: (c.rule_a, c.rule_b) for c in classify_document(document)}


def test_fixture_copula_auxiliary_and_participle_in_the_next_sentence(doc):
    assert _classes(doc) == {
        "t2_m1": ("VRB", "VRB"),    # er was guot: copula
        "t8_m1": ("VEX", "VEX"),    # hat er gesungen: auxiliary
        "t12_m1": ("VRB", "VRB"),   # waz ist daz: the participle is one sentence earlier
    }


def test_one_participle_claims_one_auxiliary_under_rule_a_only():
    d = _doc(("VAFIN", 0, 0), ("NA", 0, 0), ("VAFIN", 0, 1), ("VVPP", 0, 1))
    assert _classes(d) == {"t1_m1": ("VRB", "VEX"), "t3_m1": ("VEX", "VEX")}


def test_participle_does_not_reach_across_a_sentence_boundary():
    d = _doc(("VAFIN", 0, 0), ("VVPP", 1, 1))
    assert _classes(d) == {"t1_m1": ("VRB", "VRB")}


def test_same_clause_beats_distance():
    # The participle sits right after the first VA*, but belongs to the clause of the second.
    d = _doc(("VAFIN", 0, 0), ("VVPP", 0, 1), ("NA", 0, 1), ("NA", 0, 1), ("VAFIN", 0, 1))
    assert _classes(d) == {"t1_m1": ("VRB", "VEX"), "t5_m1": ("VEX", "VEX")}


def test_auxiliary_participle_does_not_claim_itself():
    # ist gewesen: the VAPP makes "ist" an auxiliary and is itself lexical.
    d = _doc(("VAFIN", 0, 0), ("VAPP", 0, 0))
    assert _classes(d) == {"t1_m1": ("VEX", "VEX"), "t2_m1": ("VRB", "VRB")}


def test_open_constructions_are_not_decided():
    participle_adjective = _doc(("VAFIN", 0, 0), ("ADJD", 0, 0, "VVPP"))
    plain_adjective = _doc(("VAFIN", 0, 0), ("ADJD", 0, 0, "ADJ"))
    present_participle = _doc(("VAFIN", 0, 0), ("VVPS", 0, 0))
    future = _doc(("VAFIN", 0, 0, "VAFIN", "wërden"), ("VVINF", 0, 0))
    haben_infinitive = _doc(("VAFIN", 0, 0, "VAFIN", "haben"), ("VVINF", 0, 0))
    assert _classes(participle_adjective)["t1_m1"] == ("open", "open")
    assert _classes(plain_adjective)["t1_m1"] == ("VRB", "VRB")
    assert _classes(present_participle)["t1_m1"] == ("open", "open")
    assert _classes(future)["t1_m1"] == ("open", "open")
    assert _classes(haben_infinitive)["t1_m1"] == ("VRB", "VRB")


def test_participle_wins_over_open():
    d = _doc(("VAFIN", 0, 0, "VAFIN", "wërden"), ("VVPP", 0, 0), ("VVINF", 0, 0))
    assert _classes(d)["t1_m1"] == ("VEX", "VEX")


def _alignment(doc, predictions: dict[str, str]) -> AlignmentResult:
    pairs = [
        AlignedPair(t.id, t.form_modernized, t.form_diplomatic, t.pos_mhdbdb,
                    predictions.get(t.id, t.pos_mhdbdb))
        for t in doc.mappable_tokens
    ]
    return AlignmentResult(doc.id, pairs, len(doc.tokens), len(doc.excluded_tokens))


def test_accuracy_under_each_reading(doc):
    # The run follows the MHDBDB guideline on both copulas, misses the real
    # auxiliary, and makes one unrelated error.
    run = _alignment(doc, {"t2_m1": "VRB", "t12_m1": "VRB", "t8_m1": "VRB", "t1_m1": "XXX"})
    result = audit([doc], {"m": [run]})

    assert result["va_tokens"] == 3
    assert result["classes"]["rule-a"] == {"VRB": 2, "VEX": 1}
    row = result["runs"][0]
    assert row["vex_to_vrb"] == {"total": 3, "on_lexical": 2, "on_auxiliary": 1, "on_open": 0}
    got = {v: (r["correct"], r["tokens"]) for v, r in row["variants"].items()}
    assert got == {
        "raw": (11, 15),          # 4 wrong
        "va-excluded": (11, 12),  # the 3 VA* dropped, the unrelated error stays
        "rule-a": (13, 15),       # both copulas now right, auxiliary still wrong
        "rule-b": (13, 15),
        "upper-bound": (14, 15),  # even the missed auxiliary is credited
    }


def test_predicting_vex_on_a_copula_becomes_an_error(doc):
    """Rescoring cuts both ways: it is not a bonus for the model."""
    result = audit([doc], {"m": [_alignment(doc, {})]})  # predicts gold VEX everywhere
    variants = result["runs"][0]["variants"]
    assert result["runs"][0]["vex_to_vrb"] == {
        "total": 0, "on_lexical": 0, "on_auxiliary": 0, "on_open": 0,
    }
    assert (variants["raw"]["correct"], variants["raw"]["tokens"]) == (15, 15)
    assert (variants["rule-a"]["correct"], variants["rule-a"]["tokens"]) == (13, 15)
    assert (variants["upper-bound"]["correct"], variants["upper-bound"]["tokens"]) == (15, 15)


@pytest.mark.filterwarnings("ignore:A single label was found")
def test_open_tokens_count_neither_way():
    d = _doc(("VAFIN", 0, 0), ("VVPS", 0, 0), ("NA", 0, 0))
    run = _alignment(d, {"t1_m1": "VRB"})
    variants = audit([d], {"m": [run]})["runs"][0]["variants"]
    assert (variants["rule-a"]["correct"], variants["rule-a"]["tokens"]) == (2, 2)
    assert (variants["raw"]["correct"], variants["raw"]["tokens"]) == (2, 3)


def _labels_csv(path: Path, rows: list[tuple[str, str, str]]) -> Path:
    with open(path, "w", encoding="utf-8", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["document_id", "token_id", "label"])
        writer.writerows(rows)
    return path


def test_manual_labels_add_a_reading(doc, tmp_path):
    path = _labels_csv(tmp_path / "labels.csv", [
        ("S001", "t2_m1", "VRB"), ("S001", "t8_m1", "VEX"), ("S001", "t12_m1", "open"),
    ])
    run = _alignment(doc, {"t2_m1": "VRB", "t12_m1": "VRB"})
    result = audit([doc], {"m": [run]}, read_manual_labels(path))
    manual = result["runs"][0]["variants"]["manual"]
    assert (manual["correct"], manual["tokens"]) == (14, 14)
    assert result["classes"]["manual"] == {"VRB": 1, "VEX": 1, "open": 1}


def test_manual_labels_must_cover_every_va_token(doc, tmp_path):
    path = _labels_csv(tmp_path / "labels.csv", [("S001", "t2_m1", "VRB")])
    with pytest.raises(ValueError, match="cover 1 of 3 VA\\* tokens"):
        audit([doc], {"m": [_alignment(doc, {})]}, read_manual_labels(path))


def test_manual_labels_reject_non_va_tokens_and_bad_labels(doc, tmp_path):
    stray = _labels_csv(tmp_path / "stray.csv", [
        ("S001", "t2_m1", "VRB"), ("S001", "t8_m1", "VEX"), ("S001", "t12_m1", "VRB"),
        ("S001", "t1_m1", "VRB"),
    ])
    with pytest.raises(ValueError, match="not VA\\* in these documents"):
        audit([doc], {"m": [_alignment(doc, {})]}, read_manual_labels(stray))
    bad = _labels_csv(tmp_path / "bad.csv", [("S001", "t2_m1", "copula")])
    with pytest.raises(ValueError, match="line 2: label 'copula'"):
        read_manual_labels(bad)
    twice = _labels_csv(tmp_path / "twice.csv", [("S001", "t2_m1", "VRB"), ("S001", "t2_m1", "VEX")])
    with pytest.raises(ValueError, match="duplicate token"):
        read_manual_labels(twice)


def test_annotation_sheet_is_blind(doc, tmp_path):
    path = tmp_path / "sheet.csv"
    assert write_annotation_sheet([doc], path) == 3
    with open(path, encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    assert list(rows[0]) == ["document_id", "token_id", "form", "lemma", "hits_tag", "sentence", "label"]
    assert rows[1]["token_id"] == "t8_m1"
    assert rows[1]["sentence"] == "do er kam [[hat]] er gesungen"
    assert {r["label"] for r in rows} == {""}


def test_vex_audit_command(doc, tmp_path):
    from click.testing import CliRunner

    from mhd_pos_benchmark.cli import cli

    preds = [t.pos_mhdbdb for t in doc.mappable_tokens]
    (tmp_path / "m").mkdir()
    (tmp_path / "m" / "predictions.jsonl").write_text(
        json.dumps({"document_id": "S001", "predictions": preds}) + "\n", encoding="utf-8"
    )
    out = tmp_path / "audit.json"
    result = CliRunner().invoke(cli, [
        "vex-audit", str(SEGMENTS_DIR), "--cache-dir", str(tmp_path), "--models", "m",
        "--output", str(out),
    ])
    assert result.exit_code == 0, result.output
    saved = json.loads(out.read_text(encoding="utf-8"))
    assert saved["va_tokens"] == 3
    assert saved["document_ids"] == ["S001"]
    assert {c["token_id"]: c["rule_a"] for c in saved["token_classes"]} == {
        "t2_m1": "VRB", "t8_m1": "VEX", "t12_m1": "VRB",
    }
    assert "gesungen" not in out.read_text(encoding="utf-8")  # IDs and classes, no text
