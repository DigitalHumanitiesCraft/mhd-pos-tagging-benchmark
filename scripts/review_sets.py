"""Review sets of the frozen wave 2 full-text runs: what does a dissent list find?

    python scripts/review_sets.py <cora-xml-dir> runs/v2-2026-12 [output.json]

Compares, on the same tokens and against the same reference run, the list of
tokens on which two model families differ with the list of tokens on which
repeated runs of one model differ. Once on all evaluable tokens (raw) and once
without the auxiliary tokens (va-excluded). No model call. Prints counts only,
no ReM text.

The run and set tables and the computation live in
`mhd_pos_benchmark.evaluation.site_data`, which `mhd-bench site-data` uses for
the same numbers.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from mhd_pos_benchmark.cli import _parse_and_map
from mhd_pos_benchmark.evaluation.site_data import (
    PINNED_DOCUMENTS,
    REVIEW_RUNS,
    REVIEW_SETS,
    load_tag_pairs,
    review_sets_result,
)


def _pct(k: int, n: int) -> str:
    return f"{k} of {n} ({k / n:.2%})" if n else f"{k} of {n}"


def main(corpus: Path, root: Path, output: Path | None) -> int:
    documents = _parse_and_map(corpus, None, PINNED_DOCUMENTS)
    try:
        pairs = {
            label: load_tag_pairs(documents, root / sub, model)
            for label, (sub, model) in REVIEW_RUNS.items()
        }
        result = review_sets_result(documents, pairs, REVIEW_RUNS, REVIEW_SETS)
    except ValueError as e:
        print(f"ERROR: {e}")
        return 1
    for gold_mode, block in result["gold"].items():
        n = block["tokens"]
        print(f"\ngold={gold_mode}, {n} tokens")
        for row in block["sets"]:
            print(f"  {row['name']} [{row['kind']}]: {_pct(row['flagged'], n)} flagged, "
                  f"at least one run wrong on {row['flagged_any_run_wrong']} of {row['flagged']}")
            for ref in row["references"]:
                print(f"    reference {ref['run']}: hit rate {_pct(ref['flagged_errors'], ref['flagged'])}, "
                      f"catch rate {_pct(ref['flagged_errors'], ref['reference_errors'])}, "
                      f"error rate of the run {_pct(ref['reference_errors'], ref['tokens'])}")
    if output:
        output.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
        print(f"\nWrote {output.as_posix()}")
    return 0


if __name__ == "__main__":
    if len(sys.argv) not in (3, 4):
        print(__doc__)
        sys.exit(2)
    sys.exit(main(Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3]) if len(sys.argv) == 4 else None))
