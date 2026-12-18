"""Review sets of the frozen wave 2 full-text runs: what does a dissent list find?

    python scripts/review_sets.py <cora-xml-dir> runs/v2-2026-12 [output.json]

Compares, on the same tokens and against the same reference run, the list of
tokens on which two model families differ with the list of tokens on which
repeated runs of one model differ. Once on all evaluable tokens (raw) and once
without the auxiliary tokens (va-excluded). No model call. Prints counts only,
no ReM text.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from mhd_pos_benchmark.cli import _cached_tag_pairs, _parse_and_map
from mhd_pos_benchmark.evaluation.review_sets import any_wrong, review_set, score_review_set
from mhd_pos_benchmark.evaluation.stats_report import build_frame

DOCS = "M033,M174,M040,M255,M226,M021,M114,M121S"

# label: (directory below the run root, model)
RUNS = {
    "carbon-1": ("variance/rep-1", "gemini-4-carbon-low"),
    "carbon-2": ("variance/rep-2", "gemini-4-carbon-low"),
    "carbon-3": ("variance/rep-3", "gemini-4-carbon-low"),
    "fable-1": ("variance/rep-1", "claude-fable-5-2"),
    "fable-2": ("variance/rep-2", "claude-fable-5-2"),
    "fable-3": ("variance/rep-3", "claude-fable-5-2"),
    "astra": ("c2000", "gpt-6.3-astra"),
    "neon": ("c2000", "gemini-4-neon-medium"),
}

# name, kind, runs that build the set, reference runs it is scored against
SETS = [
    ("carbon-low run 1 vs gpt-6.3-astra", "two families", ["carbon-1", "astra"], ["carbon-1", "astra"]),
    ("carbon-low run 1 vs run 2", "one model, 2 runs", ["carbon-1", "carbon-2"], ["carbon-1"]),
    ("carbon-low runs 1 to 3", "one model, 3 runs", ["carbon-1", "carbon-2", "carbon-3"], ["carbon-1"]),
    ("neon-medium vs fable run 1", "two families", ["neon", "fable-1"], ["fable-1", "neon"]),
    ("fable run 1 vs run 2", "one model, 2 runs", ["fable-1", "fable-2"], ["fable-1"]),
    ("fable runs 1 to 3", "one model, 3 runs", ["fable-1", "fable-2", "fable-3"], ["fable-1"]),
]


def _pct(k: int, n: int) -> str:
    return f"{k} of {n} ({k / n:.2%})" if n else f"{k} of {n}"


def main(corpus: Path, root: Path, output: Path | None) -> int:
    documents = _parse_and_map(corpus, None, DOCS)
    result = {"document_ids": DOCS.split(","), "runs": {k: f"{d}/{m}" for k, (d, m) in RUNS.items()}, "gold": {}}
    for gold_mode in ("raw", "va-excluded"):
        frame = build_frame(documents, gold_mode)
        gold: list[str] | None = None
        tags: dict[str, list[str]] = {}
        for label, (sub, model) in RUNS.items():
            pairs = _cached_tag_pairs(documents, frame, root / sub, model, "Run")
            run_gold = [g for g, _ in pairs]
            if gold is None:
                gold = run_gold
            elif gold != run_gold:
                print(f"ERROR: {label} carries other gold tags")
                return 1
            tags[label] = [p for _, p in pairs]
        assert gold is not None
        print(f"\ngold={gold_mode}, {len(frame)} tokens")
        rows = []
        for name, kind, members, references in SETS:
            flagged = review_set([tags[m] for m in members])
            wrong_somewhere = any_wrong(flagged, gold, [tags[m] for m in members])
            print(f"  {name} [{kind}]: {_pct(sum(flagged), len(frame))} flagged, "
                  f"at least one run wrong on {wrong_somewhere} of {sum(flagged)}")
            row = {"name": name, "kind": kind, "runs": members, "flagged": sum(flagged),
                   "flagged_any_run_wrong": wrong_somewhere, "references": []}
            for ref in references:
                s = score_review_set(flagged, gold, tags[ref])
                print(f"    reference {ref}: hit rate {_pct(s['flagged_errors'], s['flagged'])}, "
                      f"catch rate {_pct(s['flagged_errors'], s['reference_errors'])}, "
                      f"error rate of the run {_pct(s['reference_errors'], s['tokens'])}")
                row["references"].append({"run": ref, **s})
            rows.append(row)
        result["gold"][gold_mode] = {"tokens": len(frame), "sets": rows}
    if output:
        output.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
        print(f"\nWrote {output.as_posix()}")
    return 0


if __name__ == "__main__":
    if len(sys.argv) not in (3, 4):
        print(__doc__)
        sys.exit(2)
    sys.exit(main(Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3]) if len(sys.argv) == 4 else None))
