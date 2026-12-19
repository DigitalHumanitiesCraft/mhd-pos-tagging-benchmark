"""`mhd-bench score`: strict reading of a filled-in input.tsv and the report."""

from __future__ import annotations

import json

import pytest
from click.testing import CliRunner

from mhd_pos_benchmark.adapters.cached import CachedAdapter
from mhd_pos_benchmark.cli import cli
from mhd_pos_benchmark.data.gold_extract import load_gold
from mhd_pos_benchmark.scoring import PredictionsError, read_predictions

HEADER = "document_id\tn\ttoken_id\tform\ttag"


def _perfect_rows(extract_dir):
    """Rows of a perfect predictions file, built from gold.jsonl (not from input.tsv)."""
    rows = []
    text = (extract_dir / "gold.jsonl").read_text(encoding="utf-8")
    for line in text.split("\n"):
        if not line:
            continue
        rec = json.loads(line)
        n = 0
        for t in rec["tokens"]:
            if t["pos_mhdbdb"] is not None:
                n += 1
                rows.append([rec["id"], str(n), t["id"], t["form"], t["pos_mhdbdb"]])
    return rows


def _write(path, rows, header=HEADER):
    lines = [header] + ["\t".join(r) for r in rows]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    return path


@pytest.fixture
def docs(extract_dir):
    return load_gold(extract_dir)


def test_round_trip_is_perfect(extract_dir, docs, tmp_path):
    rows = _perfect_rows(extract_dir)
    assert len(rows) == 20
    path = _write(tmp_path / "p.tsv", rows)
    result = CliRunner().invoke(cli, ["score", str(path), "--gold", str(extract_dir)])
    assert result.exit_code == 0, result.output
    assert "1.0000" in result.output
    assert "20" in result.output


def test_wrong_tag_lowers_accuracy(extract_dir, tmp_path):
    rows = _perfect_rows(extract_dir)
    rows[0][4] = "VRB"  # gold is NOM
    path = _write(tmp_path / "p.tsv", rows)
    result = CliRunner().invoke(cli, ["score", str(path), "--gold", str(extract_dir)])
    assert result.exit_code == 0, result.output
    assert "0.9500" in result.output


def test_missing_row_is_an_error_with_line_number(extract_dir, docs, tmp_path):
    rows = _perfect_rows(extract_dir)
    del rows[2]  # G001 n=3
    path = _write(tmp_path / "p.tsv", rows)
    with pytest.raises(PredictionsError, match=r":4: G001 is missing row n=3"):
        read_predictions(path, docs)


def test_missing_last_row_of_a_document_is_an_error(extract_dir, docs, tmp_path):
    rows = _perfect_rows(extract_dir)
    del rows[-1]  # last row of S001
    path = _write(tmp_path / "p.tsv", rows)
    with pytest.raises(PredictionsError, match="S001 is missing row n=15"):
        read_predictions(path, docs)


def test_missing_document_is_an_error(extract_dir, docs, tmp_path):
    rows = [r for r in _perfect_rows(extract_dir) if r[0] == "G001"]
    path = _write(tmp_path / "p.tsv", rows)
    with pytest.raises(PredictionsError, match="S001 is missing row n=1"):
        read_predictions(path, docs)


def test_duplicate_row_is_an_error(extract_dir, docs, tmp_path):
    rows = _perfect_rows(extract_dir)
    rows.insert(2, list(rows[1]))
    path = _write(tmp_path / "p.tsv", rows)
    with pytest.raises(PredictionsError, match=r":4: G001 n=2 is a duplicate"):
        read_predictions(path, docs)


def test_extra_row_is_an_error(extract_dir, docs, tmp_path):
    rows = _perfect_rows(extract_dir)
    last_g001 = max(i for i, r in enumerate(rows) if r[0] == "G001")
    rows.insert(last_g001 + 1, ["G001", "6", "t5_m1", ".", "NOM"])
    path = _write(tmp_path / "p.tsv", rows)
    with pytest.raises(PredictionsError, match="extra row n=6"):
        read_predictions(path, docs)


def test_unknown_document_is_an_error(extract_dir, docs, tmp_path):
    rows = _perfect_rows(extract_dir)
    rows[0][0] = "X999"
    path = _write(tmp_path / "p.tsv", rows)
    with pytest.raises(PredictionsError, match=r":2: unknown document 'X999'"):
        read_predictions(path, docs)


def test_unknown_tag_is_an_error(extract_dir, docs, tmp_path):
    rows = _perfect_rows(extract_dir)
    rows[1][4] = "NA"  # a HiTS tag, not one of the 16 MHDBDB tags
    path = _write(tmp_path / "p.tsv", rows)
    with pytest.raises(PredictionsError, match=r":3: tag 'NA' is not one of the 16"):
        read_predictions(path, docs)


def test_empty_tag_is_an_error(extract_dir, docs, tmp_path):
    rows = _perfect_rows(extract_dir)
    rows[0][4] = ""
    path = _write(tmp_path / "p.tsv", rows)
    with pytest.raises(PredictionsError, match=r":2: tag ''"):
        read_predictions(path, docs)


def test_token_id_mismatch_is_an_error(extract_dir, docs, tmp_path):
    rows = _perfect_rows(extract_dir)
    rows[0][2], rows[1][2] = rows[1][2], rows[0][2]
    path = _write(tmp_path / "p.tsv", rows)
    with pytest.raises(PredictionsError, match="has token_id"):
        read_predictions(path, docs)


def test_wrong_header_and_column_count_are_errors(extract_dir, docs, tmp_path):
    rows = _perfect_rows(extract_dir)
    path = _write(tmp_path / "p.tsv", rows, header="document_id\tn\ttoken_id\tform")
    with pytest.raises(PredictionsError, match=r":1: header"):
        read_predictions(path, docs)
    rows[0] = rows[0][:4]
    path = _write(tmp_path / "q.tsv", rows)
    with pytest.raises(PredictionsError, match=r":2: 4 columns"):
        read_predictions(path, docs)


def test_crlf_file_with_bom_is_accepted(extract_dir, docs, tmp_path):
    rows = _perfect_rows(extract_dir)
    text = "\r\n".join([HEADER] + ["\t".join(r) for r in rows]) + "\r\n"
    path = tmp_path / "p.tsv"
    path.write_bytes(b"\xef\xbb\xbf" + text.encode("utf-8"))
    tags = read_predictions(path, docs)
    assert len(tags["G001"]) == 5 and len(tags["S001"]) == 15


def test_cli_reports_the_error_as_usage_error(extract_dir, tmp_path):
    rows = _perfect_rows(extract_dir)
    del rows[2]
    path = _write(tmp_path / "p.tsv", rows)
    result = CliRunner().invoke(cli, ["score", str(path), "--gold", str(extract_dir)])
    assert result.exit_code == 2
    assert "missing row n=3" in result.output


def test_documents_option_scores_a_subset(extract_dir, tmp_path):
    rows = [r for r in _perfect_rows(extract_dir) if r[0] == "G001"]
    path = _write(tmp_path / "p.tsv", rows)
    result = CliRunner().invoke(
        cli, ["score", str(path), "--gold", str(extract_dir), "--documents", "G001"]
    )
    assert result.exit_code == 0, result.output
    assert "1.0000" in result.output


def test_save_as_writes_a_cache_that_compare_can_read(extract_dir, docs, tmp_path):
    rows = _perfect_rows(extract_dir)
    path = _write(tmp_path / "p.tsv", rows)
    cache = tmp_path / "cache"
    result = CliRunner().invoke(cli, [
        "score", str(path), "--gold", str(extract_dir),
        "--save-as", "my-tagger", "--cache-dir", str(cache),
    ])
    assert result.exit_code == 0, result.output
    entries = [json.loads(line) for line in
               (cache / "my-tagger" / "predictions.jsonl").read_text(encoding="utf-8").splitlines()]
    assert [e["document_id"] for e in entries] == ["G001", "S001"]
    assert all(set(e) == {"document_id", "predictions", "config_hash"} for e in entries)
    assert len({e["config_hash"] for e in entries}) == 1

    adapter = CachedAdapter("my-tagger", cache)
    for doc in docs:
        assert adapter.predict(doc) == [t.pos_mhdbdb for t in doc.mappable_tokens]

    compared = CliRunner().invoke(cli, [
        "compare", str(extract_dir), "--cache-dir", str(cache), "--models", "my-tagger",
        "--documents", "G001,S001",
    ])
    assert compared.exit_code == 0, compared.output
    assert "my-tagger" in compared.output
    assert "1.0000" in compared.output


def test_save_as_never_overwrites_a_saved_run(extract_dir, tmp_path):
    path = _write(tmp_path / "p.tsv", _perfect_rows(extract_dir))
    args = ["score", str(path), "--gold", str(extract_dir),
            "--save-as", "run", "--cache-dir", str(tmp_path / "cache")]
    assert CliRunner().invoke(cli, args).exit_code == 0
    again = CliRunner().invoke(cli, args)
    assert again.exit_code == 2
    assert "already exists" in again.output


@pytest.mark.parametrize("second", ["my:tagger", "my?tagger", "my-tagger"])
def test_save_as_does_not_overwrite_under_a_rewritten_name(extract_dir, tmp_path, second):
    """`:` and `?` become `-` in the directory name, so these are one directory."""
    path = _write(tmp_path / "p.tsv", _perfect_rows(extract_dir))
    cache = tmp_path / "cache"
    args = ["score", str(path), "--gold", str(extract_dir), "--cache-dir", str(cache), "--save-as"]
    first = CliRunner().invoke(cli, [*args, "my:tagger"])
    assert first.exit_code == 0, first.output
    saved = cache / "my-tagger" / "predictions.jsonl"
    before = saved.read_bytes()
    again = CliRunner().invoke(cli, [*args, second])
    assert again.exit_code == 2
    assert "already exists" in again.output
    assert saved.read_bytes() == before


def test_utf16_file_is_accepted(extract_dir, docs, tmp_path):
    rows = _perfect_rows(extract_dir)
    text = "\r\n".join([HEADER] + ["\t".join(r) for r in rows]) + "\r\n"
    path = tmp_path / "p.txt"
    path.write_bytes(text.encode("utf-16"))
    assert len(read_predictions(path, docs)["S001"]) == 15


def test_other_encoding_is_an_error_that_says_what_to_do(extract_dir, tmp_path):
    rows = _perfect_rows(extract_dir)
    rows[0][3] = "\u00fbf"
    text = "\r\n".join([HEADER] + ["\t".join(r) for r in rows]) + "\r\n"
    path = tmp_path / "p.txt"
    path.write_bytes(text.encode("cp1252", errors="replace"))
    result = CliRunner().invoke(cli, ["score", str(path), "--gold", str(extract_dir)])
    assert result.exit_code == 2
    assert "not UTF-8" in result.output


def test_documents_option_takes_a_complete_file(extract_dir, tmp_path):
    rows = _perfect_rows(extract_dir)
    rows[0][4] = "VRB"  # 4 of 5 right in G001, S001 would hide it
    path = _write(tmp_path / "p.tsv", rows)
    result = CliRunner().invoke(
        cli, ["score", str(path), "--gold", str(extract_dir), "--documents", "G001"]
    )
    assert result.exit_code == 0, result.output
    assert "0.8000" in result.output


def test_documents_option_still_rejects_a_document_the_gold_lacks(extract_dir, tmp_path):
    rows = _perfect_rows(extract_dir)
    rows[-1][0] = "X999"
    path = _write(tmp_path / "p.tsv", rows)
    result = CliRunner().invoke(
        cli, ["score", str(path), "--gold", str(extract_dir), "--documents", "G001"]
    )
    assert result.exit_code == 2
    assert "unknown document 'X999'" in result.output


def test_empty_documents_option_is_an_error(extract_dir, tmp_path):
    path = _write(tmp_path / "p.tsv", _perfect_rows(extract_dir))
    result = CliRunner().invoke(
        cli, ["score", str(path), "--gold", str(extract_dir), "--documents", ","]
    )
    assert result.exit_code == 2
    assert "--documents was empty" in result.output
