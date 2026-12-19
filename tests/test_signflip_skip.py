"""The document-level sign-flip test is left out above 20 documents instead of aborting."""

from __future__ import annotations

import io

from rich.console import Console

from mhd_pos_benchmark.evaluation.significance import MAX_SIGN_FLIP_CLUSTERS
from mhd_pos_benchmark.evaluation.stats_report import TokenFrame, analyse

SIGN_FLIP_FIELDS = ("docs_a_better", "docs_b_better", "docs_tied", "p_sign_flip", "min_p_sign_flip")


def _frame(n_docs: int, tokens_per_doc: int = 6) -> TokenFrame:
    doc_ids, sentence_ids, keys = [], [], []
    for d in range(n_docs):
        for t in range(tokens_per_doc):
            doc_ids.append(f"D{d:02d}")
            sentence_ids.append((f"D{d:02d}", t // 3))
            keys.append((f"D{d:02d}", f"t{t}"))
    return TokenFrame(tuple(doc_ids), tuple(sentence_ids), tuple(keys))


def _runs(frame: TokenFrame) -> dict[str, list[bool]]:
    n = len(frame)
    # a is right everywhere, b misses every fourth token
    return {"a": [True] * n, "b": [i % 4 != 0 for i in range(n)]}


def _analyse(n_docs: int) -> dict:
    frame = _frame(n_docs)
    return analyse(_runs(frame), frame, {"a": "g", "b": "g"}, n_resamples=200)


def test_twenty_documents_still_get_the_test():
    pair = _analyse(MAX_SIGN_FLIP_CLUSTERS)["families"][0]["pairs"][0]
    assert pair["p_sign_flip"] is not None
    assert pair["docs_a_better"] + pair["docs_b_better"] + pair["docs_tied"] == 20
    assert pair["min_p_sign_flip"] == 2 / 2**20


def test_twenty_one_documents_skip_the_test_and_keep_everything_else():
    result = _analyse(MAX_SIGN_FLIP_CLUSTERS + 1)
    pair = result["families"][0]["pairs"][0]
    for field in SIGN_FLIP_FIELDS:
        assert pair[field] is None, field
    assert result["documents"] == 21
    assert pair["p_mcnemar"] is not None and pair["p_sentence"] is not None
    assert pair["holm_token"] is not None and "robust" in pair
    assert pair["diff"] > 0


def test_the_cli_table_prints_a_dash_for_the_skipped_test(monkeypatch):
    """compare --stats must not crash on the None values, and must say why."""
    from mhd_pos_benchmark import cli as cli_module

    frame = _frame(21)
    runs = _runs(frame)
    documents = [_FakeDocument(f"D{d:02d}") for d in range(21)]
    alignments = {name: [_FakeAlignment(d.id, name) for d in documents] for name in runs}
    monkeypatch.setattr(
        "mhd_pos_benchmark.evaluation.stats_report.build_frame",
        lambda docs, gold_mode="raw": frame,
    )
    monkeypatch.setattr(
        "mhd_pos_benchmark.evaluation.stats_report.correctness",
        lambda f, alns: runs[alns[0].run],
    )
    recorder = Console(record=True, file=io.StringIO(), width=400)
    monkeypatch.setattr(cli_module, "console", recorder)

    result = cli_module._run_stats(documents, alignments, {"a": "g", "b": "g"}, "raw", None, 200)

    assert result["families"][0]["pairs"][0]["p_sign_flip"] is None
    text = recorder.export_text()
    assert "Smallest possible sign-flip p" not in text
    assert "left out for 21 documents" in text
    row = next(line for line in text.splitlines() if line.rstrip("│ ").endswith(("yes", "no")))
    assert row.count(" - ") == 2  # the document counts and the p value


class _FakeDocument:
    def __init__(self, doc_id: str):
        self.id = doc_id


class _FakeAlignment:
    def __init__(self, document_id: str, run: str):
        self.document_id = document_id
        self.run = run
