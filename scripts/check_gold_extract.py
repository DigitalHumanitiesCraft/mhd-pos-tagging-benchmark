"""Check that the bundled gold extract gives the same results as the ReM corpus.

    python scripts/check_gold_extract.py <cora-xml-dir> [<extract-dir>]

<extract-dir> defaults to benchmark/v1 next to this script's repository root.
Loads the eight pinned documents once from the corpus (parser plus mapper) and
once from the extract (`load_gold`), then compares:

  1. every field of every token (the full Token dataclass), form_for_tagging and
     truncated_under_form_v1 included,
  2. for every frozen run under runs/paper-2026-12 and runs/v2-2026-12 (the
     directories holding predictions.jsonl): the number of correct tokens and
     the confusion matrix.

Every line prints a count with its set. Exit 0 if all agree, 1 on any
difference or if a run directory has an unexpected number of runs. No ReM
text is printed.
"""

from __future__ import annotations

import contextlib
import dataclasses
import io
import sys
from pathlib import Path

import click

from mhd_pos_benchmark.adapters.cached import CachedAdapter
from mhd_pos_benchmark.cli import _parse_and_map
from mhd_pos_benchmark.evaluation.comparator import align_corpus
from mhd_pos_benchmark.evaluation.metrics import compute_metrics

DOCS = "M033,M174,M040,M255,M226,M021,M114,M121S"
EXPECTED_RUNS = {"runs/paper-2026-12": 12, "runs/v2-2026-12": 20}
REPO = Path(__file__).resolve().parent.parent


def _load(path: Path) -> list:
    with contextlib.redirect_stdout(io.StringIO()):
        return _parse_and_map(path, None, DOCS)


def _run_dirs(root: Path) -> list[Path]:
    return sorted(p.parent for p in root.rglob("predictions.jsonl"))


def _evaluate(documents: list, run_dir: Path):
    adapter = CachedAdapter(run_dir.name, run_dir.parent)
    result = compute_metrics(align_corpus(documents, adapter), run_dir.name)
    correct = sum(result.confusion[i][i] for i in range(len(result.confusion)))
    return correct, result.evaluated_tokens, result.confusion_labels, result.confusion


def main(argv: list[str]) -> int:
    if len(argv) not in (2, 3):
        print(__doc__)
        return 2
    corpus_dir = Path(argv[1])
    extract_dir = Path(argv[2]) if len(argv) == 3 else REPO / "benchmark" / "v1"
    failed = False

    try:
        corpus = _load(corpus_dir)
        extract = _load(extract_dir)
    except click.ClickException as e:
        print(f"FAIL: {e.format_message()}")
        return 1
    print(f"documents: {len(corpus)} from the corpus, {len(extract)} from the extract")
    if [d.id for d in corpus] != [d.id for d in extract]:
        print("FAIL: the document IDs differ")
        return 1

    pairs = [
        (a, b)
        for da, db in zip(corpus, extract, strict=True)
        for a, b in zip(da.tokens, db.tokens, strict=True)
    ]
    n_tokens = sum(len(d.tokens) for d in corpus)
    if len(pairs) != n_tokens or n_tokens != sum(len(d.tokens) for d in extract):
        print(f"FAIL: token counts differ ({n_tokens} in the corpus)")
        return 1

    def same(getter) -> int:
        return sum(1 for a, b in pairs if getter(a) == getter(b))

    n_eval = sum(len(d.mappable_tokens) for d in corpus)
    lines = [
        ("form_for_tagging", same(lambda t: t.form_for_tagging), n_tokens, "tokens"),
        ("truncated_under_form_v1", same(lambda t: t.truncated_under_form_v1), n_tokens, "tokens"),
        ("all Token fields",
         same(lambda t: dataclasses.asdict(t)), n_tokens, "tokens"),
    ]
    for name, k, n, unit in lines:
        print(f"{name} identical: {k} of {n} {unit}")
        failed |= k != n

    truncated = [sum(t.truncated_under_form_v1 for t in d.mappable_tokens) for d in corpus]
    truncated_x = [sum(t.truncated_under_form_v1 for t in d.mappable_tokens) for d in extract]
    print(
        f"truncated under form version 1: {sum(truncated)} of {n_eval} evaluable tokens "
        f"({'+'.join(map(str, truncated))}), extract {sum(truncated_x)}"
    )
    failed |= truncated != truncated_x or sum(truncated) != 235 or n_eval != 7531

    total_identical = total_runs = 0
    for rel, expected in EXPECTED_RUNS.items():
        dirs = _run_dirs(REPO / rel)
        identical = 0
        for run_dir in dirs:
            try:
                from_corpus = _evaluate(corpus, run_dir)
                from_extract = _evaluate(extract, run_dir)
            except (FileNotFoundError, ValueError) as e:
                print(f"  {run_dir.relative_to(REPO).as_posix()}: ERROR {e}")
                failed = True
                continue
            if from_corpus == from_extract:
                identical += 1
            else:
                failed = True
                print(
                    f"  {run_dir.relative_to(REPO).as_posix()}: DIFFERS, correct "
                    f"{from_corpus[0]} vs {from_extract[0]} of {from_corpus[1]}"
                )
        total_identical += identical
        total_runs += len(dirs)
        print(f"{rel}: {identical} of {len(dirs)} runs identical (correct tokens and confusion matrix)")
        if len(dirs) != expected:
            print(f"  FAIL: expected {expected} runs under {rel}, found {len(dirs)}")
            failed = True

    print(f"all runs: {total_identical} of {total_runs} runs identical")
    print("FAIL" if failed else "OK")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
