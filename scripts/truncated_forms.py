"""How many evaluable tokens reach the models as a truncated form?

Until input form version 1 (runs up to 2026-12-18) the parser took the first
<tok_dipl> of a <token> as the form. A word that runs across a line break has
several, so only its first part was sent: "heili" for "heiligo". Version 2
joins all parts. This script

- counts the evaluable tokens that are still sent shorter than the joined word
  (must be 0), the <token> elements with several <tok_dipl> and the seams that
  carried the line break mark, in the pinned documents, and
- scores every frozen run on the tokens whose form was truncated under
  version 1 (more than one part, not multimod, first part different from the
  form now sent) and on the rest. The frozen December runs are version 1 runs.

    python scripts/truncated_forms.py <cora-xml-dir> runs/paper-2026-12

Prints counts and accuracies only, no ReM text.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from lxml import etree

from mhd_pos_benchmark.data.rem_parser import LINE_BREAK_MARK, join_dipl_parts, parse_document
from mhd_pos_benchmark.mapping.tagset_mapper import TagsetMapper

PINNED = "M033,M174,M040,M255,M226,M021,M114,M121S".split(",")


def main(corpus: Path, runs: Path) -> int:
    mapper = TagsetMapper()
    truncated: dict[str, list[bool]] = {}  # truncated under input form version 1
    still_cut: dict[str, list[bool]] = {}  # sent shorter than the joined word now
    gold: dict[str, list[str]] = {}
    multi_dipl_tokens = 0
    seams = 0
    seams_with_mark = 0
    for doc_id in PINNED:
        path = corpus / f"{doc_id}.xml"
        dipl_parts: dict[str, list[str]] = {}
        for tok in etree.parse(path).getroot().iter("token"):
            parts = [d.get("utf", "") for d in tok.findall("tok_dipl")]
            multi_dipl_tokens += len(parts) > 1
            seams += max(len(parts) - 1, 0)
            seams_with_mark += sum(p.endswith(LINE_BREAK_MARK) for p in parts[:-1])
            for anno in tok.findall("tok_anno"):
                dipl_parts[anno.get("id")] = parts
        doc = parse_document(path)
        mapper.map_document(doc)
        flags_v1 = []
        flags_now = []
        for t in doc.mappable_tokens:
            parts = dipl_parts[t.id]
            multi = not t.is_multimod and len(parts) > 1
            flags_v1.append(multi and t.form_for_tagging != parts[0])
            flags_now.append(multi and t.form_for_tagging != join_dipl_parts(parts))
        truncated[doc_id] = flags_v1
        still_cut[doc_id] = flags_now
        gold[doc_id] = [t.pos_mhdbdb for t in doc.mappable_tokens]

    n_all = sum(len(f) for f in truncated.values())
    n_now = sum(sum(f) for f in still_cut.values())
    n_cut = sum(sum(f) for f in truncated.values())
    print(f"<token> elements with more than one tok_dipl: {multi_dipl_tokens} (in {len(PINNED)} documents)")
    print(f"seams between tok_dipl parts: {seams}, of which with the line break mark: {seams_with_mark}")
    print(f"evaluable tokens sent truncated: {n_now} of {n_all} ({n_now / n_all:.2%})")
    print(f"evaluable tokens truncated under input form version 1: {n_cut} of {n_all} ({n_cut / n_all:.2%})")
    print("per document, truncated under version 1 of evaluable: " + ", ".join(
        f"{d} {sum(truncated[d])}/{len(truncated[d])}" for d in PINNED))

    print(f"\n{'run':<28} {'on v1-truncated forms':>22} {'on the rest':>22} {'all':>8}")
    for run in sorted(p for p in runs.iterdir() if (p / "predictions.jsonl").exists()):
        preds = {}
        for line in (run / "predictions.jsonl").read_text(encoding="utf-8").splitlines():
            if line.strip():
                entry = json.loads(line)
                preds[entry["document_id"]] = entry["predictions"]
        hit_cut = n_c = hit_rest = n_r = 0
        for d in PINNED:
            if d not in preds or len(preds[d]) != len(gold[d]):
                print(f"ERROR: {run.name} has no complete predictions for {d}")
                return 1
            for g, p, cut in zip(gold[d], preds[d], truncated[d], strict=True):
                if cut:
                    n_c += 1
                    hit_cut += g == p
                else:
                    n_r += 1
                    hit_rest += g == p
        print(
            f"{run.name:<28} {hit_cut:>4}/{n_c:<4} = {hit_cut / n_c:>7.2%}"
            f" {hit_rest:>6}/{n_r:<5} = {hit_rest / n_r:>7.2%}"
            f" {(hit_cut + hit_rest) / (n_c + n_r):>8.2%}"
        )
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 3:
        print(__doc__)
        sys.exit(2)
    sys.exit(main(Path(sys.argv[1]), Path(sys.argv[2])))
