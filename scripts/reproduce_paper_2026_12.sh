#!/usr/bin/env bash
# Recompute the accuracy, significance and VEX numbers of the 2026-12-18
# journal entry from the frozen runs.
#
#   bash scripts/reproduce_paper_2026_12.sh <path-to-ReM-cora-xml> [out-dir]
#
# Takes benchmark/v1 (the bundled test set) or the ReM v2.1 CORA-XML files: no model is
# called. Writes three JSON files; with the default seed they are identical
# from run to run.
set -euo pipefail

CORPUS="${1:?usage: reproduce_paper_2026_12.sh <cora-xml-dir> [out-dir]}"
OUT="${2:-docs/analysis/2026-12-18}"
RUNS="runs/paper-2026-12"
DOCS="M033,M174,M040,M255,M226,M021,M114,M121S"
MODELS="gemini-4-carbon-low-c2000,gemini-4-neon-medium-c2000,gemini-4-neon-medium,gemini-4-carbon-low,gpt-6.3-astra-c2000,gemini-4-neon-low,gpt-6.3-astra,claude-fable-5-2,gpt-6.2-sol,gemini-4-hydrogen-low,gemini-3.1-pro-preview,claude-opus-5-5-high"
# The same model at chunk size 2000 against chunk size 200.
CONTRASTS="gemini-4-carbon-low-c2000:gemini-4-carbon-low,gemini-4-neon-medium-c2000:gemini-4-neon-medium,gpt-6.3-astra-c2000:gpt-6.3-astra"

mkdir -p "$OUT"
for GOLD in raw va-excluded; do
  mhd-bench compare "$CORPUS" --cache-dir "$RUNS" --models "$MODELS" --documents "$DOCS" \
    --stats --gold "$GOLD" --contrasts "$CONTRASTS" --output "$OUT/stats-$GOLD.json"
done
mhd-bench vex-audit "$CORPUS" --cache-dir "$RUNS" --models "$MODELS" --documents "$DOCS" \
  --output "$OUT/vex-audit.json"
