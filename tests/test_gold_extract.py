"""Gold extract: export, loader, and the CLI wiring that falls back to it.

Only synthetic documents are used. No test needs the ReM corpus.
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
import shutil
from pathlib import Path

import pytest
from click.testing import CliRunner

from mhd_pos_benchmark.cli import cli
from mhd_pos_benchmark.data.corpus import INPUT_FORM_VERSION
from mhd_pos_benchmark.data.gold_extract import (
    GOLD_FILES,
    GoldExtractError,
    export_gold,
    load_gold,
)
from mhd_pos_benchmark.data.rem_parser import parse_document
from mhd_pos_benchmark.doctor import check_corpus
from mhd_pos_benchmark.mapping.tagset_mapper import TagsetMapper


PARTS_FIXTURE = Path(__file__).parent / "fixtures_parts" / "parts.xml"


def _records(extract_dir):
    text = (extract_dir / "gold.jsonl").read_text(encoding="utf-8")
    return [json.loads(line) for line in text.split("\n") if line]


def _rewrite(extract_dir, name, text):
    """Replace a file and fix SHA256SUMS, so only the content check can catch it."""
    (extract_dir / name).write_text(text, encoding="utf-8", newline="\n")
    sums = "".join(
        f"{hashlib.sha256((extract_dir / n).read_bytes()).hexdigest()}  {n}\n"
        for n in GOLD_FILES
    )
    (extract_dir / "SHA256SUMS").write_text(sums, encoding="utf-8", newline="\n")


# ----------------------------------------------------------------- export


def test_export_counts_all_tokens_and_evaluable(synthetic_corpus, tmp_path):
    version = export_gold(synthetic_corpus, ["G001", "S001"], tmp_path / "out")
    assert version["tokens"]["per_document"]["G001"] == {"total": 6, "evaluable": 5}
    assert version["tokens"]["per_document"]["S001"] == {"total": 18, "evaluable": 15}
    assert version["tokens"]["total"] == 24
    assert version["tokens"]["evaluable"] == 20
    assert version["benchmark_version"] == "v1"
    assert version["input_form_version"] == INPUT_FORM_VERSION


def test_export_keeps_excluded_tokens_with_null_mapping(extract_dir):
    g001 = _records(extract_dir)[0]
    assert g001["tokens"][-1]["id"] == "t5_m1"
    assert g001["tokens"][-1]["pos_mhdbdb"] is None
    assert g001["tokens"][-1]["punc"] == "$E"
    tsv = (extract_dir / "tokens.tsv").read_text(encoding="utf-8").split("\n")
    assert sum(1 for line in tsv if line.startswith("G001\t")) == 6


def test_export_record_layout(extract_dir):
    g001 = _records(extract_dir)[0]
    assert list(g001) == ["id", "title", "genre", "metadata", "tokens"]
    assert g001["metadata"]["time"] == "13,1"
    assert g001["metadata"]["date"] == "13"
    assert g001["metadata"]["edition"] == "Nobody (Hg.), Nothing"
    assert list(g001["tokens"][0]) == [
        "id", "token", "form", "form_v1", "form_anno", "lemma",
        "pos_hits", "pos_gen", "pos_mhdbdb", "punc", "is_multimod", "dipl_parts",
    ]
    tsv_header = (extract_dir / "tokens.tsv").read_text(encoding="utf-8").split("\n")[0]
    assert tsv_header == (
        "document_id\tid\ttoken\tform\tform_v1\tform_anno\tlemma\t"
        "pos_hits\tpos_gen\tpos_mhdbdb\tpunc\tis_multimod"
    )


def test_export_forms_for_clitic_and_broken_word(extract_dir):
    by_id = {t["id"]: t for t in _records(extract_dir)[0]["tokens"]}
    # clitic: the model saw the modernized form, both parts share the parent token
    assert by_id["t2_m1"]["form"] == "in"
    assert by_id["t2_m1"]["form_v1"] == "in"
    assert by_id["t2_m1"]["dipl_parts"] == ["inder"]
    assert by_id["t2_m1"]["token"] == by_id["t2_m2"]["token"] == "t2"
    assert by_id["t2_m1"]["is_multimod"] is True
    # word broken across a line: today all parts, version 1 the first part only
    assert by_id["t3_m1"]["form"] == "heiligo"
    assert by_id["t3_m1"]["form_v1"] == "heili"
    assert by_id["t3_m1"]["dipl_parts"] == ["heili", "go"]
    assert by_id["t3_m1"]["form_anno"] == "heiligo"


def test_input_tsv_has_evaluable_tokens_and_no_gold(extract_dir):
    lines = (extract_dir / "input.tsv").read_text(encoding="utf-8").split("\n")
    assert lines[0] == "document_id\tn\ttoken_id\tform"
    rows = [line.split("\t") for line in lines[1:] if line]
    assert len(rows) == 20
    assert all(len(r) == 4 for r in rows)
    assert rows[0] == ["G001", "1", "t1_m1", "ritter"]
    assert ["G001", "5", "t4_m1", "sprach"] in rows
    # the word broken across a line goes out whole (form, not form_v1)
    assert ["G001", "4", "t3_m1", "heiligo"] in rows
    # the excluded "." of G001 is not there
    assert not any(r[0] == "G001" and r[2] == "t5_m1" for r in rows)
    text = "\n".join(lines)
    for gold_tag in ("NOM", "VRB", "NA\t", "VVFIN", "APPR"):
        assert gold_tag not in text


def test_export_is_deterministic(synthetic_corpus, tmp_path):
    export_gold(synthetic_corpus, ["G001", "S001"], tmp_path / "a")
    export_gold(synthetic_corpus, ["G001", "S001"], tmp_path / "b")
    for name in (*GOLD_FILES, "SHA256SUMS"):
        assert (tmp_path / "a" / name).read_bytes() == (tmp_path / "b" / name).read_bytes()


def test_export_writes_lf_only(extract_dir):
    for name in (*GOLD_FILES, "SHA256SUMS"):
        assert b"\r" not in (extract_dir / name).read_bytes()


def test_export_unknown_document_is_an_error(synthetic_corpus, tmp_path):
    with pytest.raises(FileNotFoundError):
        export_gold(synthetic_corpus, ["G001", "NOPE"], tmp_path / "out")


# ----------------------------------------------------------------- loader


def test_loader_equals_parser_and_mapper(extract_dir, synthetic_corpus):
    mapper = TagsetMapper()
    loaded = load_gold(extract_dir)
    assert [d.id for d in loaded] == ["G001", "S001"]
    for doc in loaded:
        parsed = parse_document(synthetic_corpus / f"{doc.id}.xml")
        mapper.map_document(parsed)
        assert doc.title == parsed.title and doc.genre == parsed.genre
        assert {k: v for k, v in doc.metadata.items() if k != "time"} == parsed.metadata
        assert len(doc.tokens) == len(parsed.tokens)
        for a, b in zip(doc.tokens, parsed.tokens, strict=True):
            for f in dataclasses.fields(b):
                assert getattr(a, f.name) == getattr(b, f.name), (doc.id, a.id, f.name)
            assert a.form_for_tagging == b.form_for_tagging
            assert a.truncated_under_form_v1 == b.truncated_under_form_v1
        assert [t.id for t in doc.mappable_tokens] == [t.id for t in parsed.mappable_tokens]


def test_loader_equals_parser_for_words_broken_across_a_line(tmp_path):
    """Seam mark, three parts, a clitic over two parts: the loader gives the parser's tokens."""
    corpus = tmp_path / "parts_corpus"
    corpus.mkdir()
    shutil.copy(PARTS_FIXTURE, corpus / "P001.xml")
    out = tmp_path / "parts_extract"
    export_gold(corpus, ["P001"], out)
    parsed = parse_document(corpus / "P001.xml")
    TagsetMapper().map_document(parsed)
    loaded = load_gold(out)[0]
    assert [t.truncated_under_form_v1 for t in parsed.tokens].count(True) == 4
    for a, b in zip(loaded.tokens, parsed.tokens, strict=True):
        for f in dataclasses.fields(b):
            assert getattr(a, f.name) == getattr(b, f.name), (a.id, f.name)
        assert a.form_for_tagging == b.form_for_tagging
        assert a.truncated_under_form_v1 == b.truncated_under_form_v1
    by_id = {t["id"]: t for t in _records(out)[0]["tokens"]}
    assert by_id["t2_m1"]["form"] == "gesagt" and by_id["t2_m1"]["form_v1"] == "ge\u2e17"
    assert by_id["t4_m1"]["form"] == by_id["t4_m1"]["form_v1"] == "in"


def test_loader_assigns_sentences_and_clauses(extract_dir):
    s001 = load_gold(extract_dir)[1]
    sentences = [t.sentence for t in s001.tokens]
    assert sentences[0] == 0 and sentences[-1] == 3  # fixture: four sentences


def test_loader_rejects_pos_mhdbdb_that_disagrees_with_mapping(extract_dir):
    text = (extract_dir / "gold.jsonl").read_text(encoding="utf-8")
    old = '"pos_gen": "NA", "pos_mhdbdb": "NOM"'
    assert old in text
    _rewrite(extract_dir, "gold.jsonl", text.replace(old, old.replace("NOM", "NAM"), 1))
    with pytest.raises(GoldExtractError, match=r"t1_m1.*NAM.*NOM"):
        load_gold(extract_dir)


def test_loader_rejects_changed_file_by_checksum(extract_dir):
    gold = extract_dir / "gold.jsonl"
    gold.write_text(gold.read_text(encoding="utf-8").replace("ritter", "ritterr"),
                    encoding="utf-8", newline="\n")
    with pytest.raises(GoldExtractError, match="checksum mismatch"):
        load_gold(extract_dir)


def test_loader_rejects_changed_input_tsv_by_checksum(extract_dir):
    path = extract_dir / "input.tsv"
    path.write_text(path.read_text(encoding="utf-8") + "extra\n", encoding="utf-8", newline="\n")
    with pytest.raises(GoldExtractError, match="input.tsv.*checksum mismatch"):
        load_gold(extract_dir)


def test_loader_rejects_unknown_benchmark_version(extract_dir):
    version = json.loads((extract_dir / "VERSION.json").read_text(encoding="utf-8"))
    version["benchmark_version"] = "v2"
    _rewrite(extract_dir, "VERSION.json", json.dumps(version))
    with pytest.raises(GoldExtractError, match="benchmark_version"):
        load_gold(extract_dir)


def test_loader_rejects_another_input_form_version(extract_dir):
    version = json.loads((extract_dir / "VERSION.json").read_text(encoding="utf-8"))
    version["input_form_version"] = "1"
    _rewrite(extract_dir, "VERSION.json", json.dumps(version))
    with pytest.raises(GoldExtractError, match="input form version"):
        load_gold(extract_dir)


def test_loader_rejects_an_extract_without_input_form_version(extract_dir):
    version = json.loads((extract_dir / "VERSION.json").read_text(encoding="utf-8"))
    del version["input_form_version"]
    _rewrite(extract_dir, "VERSION.json", json.dumps(version))
    with pytest.raises(GoldExtractError, match="input form version"):
        load_gold(extract_dir)


def test_loader_rejects_a_form_that_is_not_what_the_code_sends(extract_dir):
    text = (extract_dir / "gold.jsonl").read_text(encoding="utf-8")
    old = '"form": "heiligo"'
    assert old in text
    _rewrite(extract_dir, "gold.jsonl", text.replace(old, '"form": "heili"', 1))
    with pytest.raises(GoldExtractError, match=r"t3_m1.*form 'heili'"):
        load_gold(extract_dir)


def test_loader_rejects_a_form_v1_that_disagrees_with_the_stored_parts(extract_dir):
    text = (extract_dir / "gold.jsonl").read_text(encoding="utf-8")
    old = '"form_v1": "heili"'
    assert old in text
    _rewrite(extract_dir, "gold.jsonl", text.replace(old, '"form_v1": "heiligo"', 1))
    with pytest.raises(GoldExtractError, match=r"t3_m1.*form_v1 'heiligo'"):
        load_gold(extract_dir)


def test_loader_rejects_missing_file(extract_dir):
    (extract_dir / "tokens.tsv").unlink()
    with pytest.raises(GoldExtractError, match="tokens.tsv.*missing"):
        load_gold(extract_dir)


def test_loader_rejects_missing_checksum_file(extract_dir):
    (extract_dir / "SHA256SUMS").unlink()
    with pytest.raises(GoldExtractError, match="SHA256SUMS"):
        load_gold(extract_dir)


def test_loader_rejects_token_count_that_disagrees_with_version(extract_dir):
    version = json.loads((extract_dir / "VERSION.json").read_text(encoding="utf-8"))
    version["tokens"]["per_document"]["G001"]["evaluable"] = 99
    _rewrite(extract_dir, "VERSION.json", json.dumps(version))
    with pytest.raises(GoldExtractError, match="G001.*token counts"):
        load_gold(extract_dir)


# ----------------------------------------------------------------- CLI wiring


@pytest.fixture
def bundled(extract_dir, tmp_path, monkeypatch):
    """A working directory with benchmark/v1 and no ReM corpus."""
    work = tmp_path / "work"
    (work / "benchmark").mkdir(parents=True)
    extract_dir.rename(work / "benchmark" / "v1")
    monkeypatch.chdir(work)
    return work


def test_cli_falls_back_to_bundled_extract_without_corpus(bundled):
    result = CliRunner().invoke(cli, ["evaluate", "--adapter", "passthrough"])
    assert result.exit_code == 0, result.output
    assert "bundled gold extract" in result.output
    assert "2 documents" in result.output
    assert "1.0000" in result.output


def test_cli_does_not_fall_back_when_a_corpus_is_passed(bundled, fixtures_dir):
    result = CliRunner().invoke(
        cli, ["evaluate", str(fixtures_dir), "--adapter", "passthrough"]
    )
    assert result.exit_code == 0, result.output
    assert "bundled gold extract" not in result.output
    assert "Parsing corpus" in result.output
    assert "Parsed 1 documents" in result.output


def test_cli_loads_an_extract_passed_as_corpus_dir(bundled, tmp_path):
    result = CliRunner().invoke(
        cli, ["evaluate", str(bundled / "benchmark" / "v1"), "--adapter", "passthrough",
              "--documents", "S001"]
    )
    assert result.exit_code == 0, result.output
    assert "gold extract" in result.output
    assert "Parsing corpus" not in result.output
    assert "S001" in result.output


def test_cli_documents_option_narrows_the_extract(bundled):
    result = CliRunner().invoke(
        cli, ["evaluate", "--adapter", "passthrough", "--documents", "G001"]
    )
    assert result.exit_code == 0, result.output
    assert "Documents selected" in result.output


def test_cli_without_corpus_and_without_extract_still_fails(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    result = CliRunner().invoke(cli, ["evaluate", "--adapter", "passthrough"])
    assert result.exit_code != 0
    assert "Corpus directory not found" in result.output


def test_cli_reports_a_damaged_extract(bundled):
    gold = bundled / "benchmark" / "v1" / "gold.jsonl"
    gold.write_text(gold.read_text(encoding="utf-8") + "\n", encoding="utf-8", newline="\n")
    result = CliRunner().invoke(cli, ["evaluate", "--adapter", "passthrough"])
    assert result.exit_code != 0
    assert "checksum mismatch" in result.output


def test_doctor_reports_the_extract_instead_of_a_missing_corpus(bundled):
    result = check_corpus(bundled)
    assert result.status == "ok"
    assert "bundled gold extract" in result.message
    assert "2 documents" in result.message


def test_doctor_fails_on_a_damaged_extract(bundled):
    (bundled / "benchmark" / "v1" / "input.tsv").write_text("x", encoding="utf-8")
    result = check_corpus(bundled)
    assert result.status == "fail"


def test_cli_export_gold_command(synthetic_corpus, tmp_path):
    out = tmp_path / "cli_out"
    result = CliRunner().invoke(
        cli, ["export-gold", str(synthetic_corpus), "--documents", "G001,S001", "--out", str(out)]
    )
    assert result.exit_code == 0, result.output
    assert "20" in result.output  # evaluable total
    assert len(load_gold(out)) == 2
