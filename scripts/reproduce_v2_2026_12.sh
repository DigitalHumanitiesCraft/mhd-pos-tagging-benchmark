#!/usr/bin/env bash
# Recompute every number of the wave 2 journal entry (2026-12-18, input form
# version 2) from the frozen runs under runs/v2-2026-12.
#
#   bash scripts/reproduce_v2_2026_12.sh benchmark/v1 [out-dir]
#
# benchmark/v1 is the bundled test set. A directory with the ReM v2.1 CORA-XML
# files gives the same numbers. No model is called. With the default seed the
# JSON files are identical from run to run on one machine. On another platform the
# last digits of a p-value can differ.
set -euo pipefail

CORPUS="${1:?usage: reproduce_v2_2026_12.sh <benchmark/v1 or cora-xml-dir> [out-dir]}"
OUT="${2:-docs/analysis/v2-2026-12}"
V1="runs/paper-2026-12"
V2="runs/v2-2026-12"
DOCS="M033,M174,M040,M255,M226,M021,M114,M121S"

# The claude preset passes the system prompt by flag, the other presets embed
# it in the user prompt. That is another configuration, so `compare --stats`
# puts the two Claude Code runs in a group of their own. The pairs between the
# groups are named as contrasts, and holm_all_pairs.py then corrects over all
# pairs of a chunk size as one family.
EMBED_200="gemini-4-carbon-low,gemini-4-neon-medium,gemini-4-neon-low,gpt-6.3-astra,gpt-6.2-sol,claude-opus-5-5-high"
EMBED_2000="gemini-4-carbon-low,gemini-4-neon-medium,gpt-6.3-astra"
FLAG="claude-fable-5-2,claude-opus-5-5"

cross() {  # every pair between the flag group and an embed group
  local out="" a b
  for a in ${FLAG//,/ }; do for b in ${1//,/ }; do out="$out,$a:$b"; done; done
  echo "${out#,}"
}

mkdir -p "$OUT"
for CHUNK in 200 2000; do
  if [ "$CHUNK" = 200 ]; then EMBED="$EMBED_200"; else EMBED="$EMBED_2000"; fi
  for GOLD in raw va-excluded; do
    mhd-bench compare "$CORPUS" --cache-dir "$V2/c$CHUNK" --models "$FLAG,$EMBED" \
      --documents "$DOCS" --stats --gold "$GOLD" --contrasts "$(cross "$EMBED")" \
      --output "$OUT/stats-c$CHUNK-$GOLD.json"
    python scripts/holm_all_pairs.py "$OUT/stats-c$CHUNK-$GOLD.json" \
      > "$OUT/holm-all-pairs-c$CHUNK-$GOLD.txt"
  done
  mhd-bench vex-audit "$CORPUS" --cache-dir "$V2/c$CHUNK" --models "$FLAG,$EMBED" \
    --documents "$DOCS" --output "$OUT/vex-audit-c$CHUNK.json"
done

# Before and after the parser fix, the same model and chunk size.
mhd-bench delta "$CORPUS" --before-dir "$V1" --after-dir "$V2/c200" --documents "$DOCS" \
  --pairs "claude-fable-5-2:claude-fable-5-2,claude-opus-5-5-high:claude-opus-5-5-high,gemini-4-carbon-low:gemini-4-carbon-low,gemini-4-neon-medium:gemini-4-neon-medium,gemini-4-neon-low:gemini-4-neon-low,gpt-6.3-astra:gpt-6.3-astra,gpt-6.2-sol:gpt-6.2-sol" \
  --output "$OUT/delta-parser-c200.json"
mhd-bench delta "$CORPUS" --before-dir "$V1" --after-dir "$V2/c2000" --documents "$DOCS" \
  --pairs "gemini-4-carbon-low-c2000:gemini-4-carbon-low,gemini-4-neon-medium-c2000:gemini-4-neon-medium,gpt-6.3-astra-c2000:gpt-6.3-astra" \
  --output "$OUT/delta-parser-c2000.json"

# Chunk 200 against the full text, the same model.
mhd-bench delta "$CORPUS" --before-dir "$V2/c200" --after-dir "$V2/c2000" --documents "$DOCS" \
  --pairs "claude-fable-5-2:claude-fable-5-2,claude-opus-5-5:claude-opus-5-5,gemini-4-carbon-low:gemini-4-carbon-low,gemini-4-neon-medium:gemini-4-neon-medium,gpt-6.3-astra:gpt-6.3-astra" \
  --output "$OUT/delta-chunk.json"

# The same model by two routes: Antigravity against Claude Code.
mhd-bench delta "$CORPUS" --before-dir "$V2/c200" --after-dir "$V2/c200" --documents "$DOCS" \
  --pairs "claude-opus-5-5-high:claude-opus-5-5" --output "$OUT/delta-route-opus.json"

# Agreement of two model families on the full text.
mhd-bench consensus "$CORPUS" --cache-dir "$V2/c2000" --documents "$DOCS" \
  --models "gemini-4-carbon-low,gpt-6.3-astra" --output "$OUT/consensus-carbon-astra.json"
mhd-bench consensus "$CORPUS" --cache-dir "$V2/c2000" --documents "$DOCS" \
  --models "gemini-4-neon-medium,claude-fable-5-2" --output "$OUT/consensus-neon-fable.json"

# Run-to-run variance, three full-text runs each.
for MODEL in claude-fable-5-2 gemini-4-carbon-low; do
  mhd-bench repeats "$CORPUS" --cache-dir "$V2/variance" --model "$MODEL" \
    --documents "$DOCS" --output "$OUT/repeats-$MODEL.json"
done

# The same test that compares two models, applied to two runs of one model:
# how large a difference does the paired test flag when nothing changed?
for PAIR in 1:2 1:3 2:3; do
  mhd-bench delta "$CORPUS" --before-dir "$V2/variance/rep-${PAIR%:*}" \
    --after-dir "$V2/variance/rep-${PAIR#*:}" --documents "$DOCS" \
    --pairs "claude-fable-5-2:claude-fable-5-2,gemini-4-carbon-low:gemini-4-carbon-low" \
    --output "$OUT/delta-repeats-${PAIR%:*}-${PAIR#*:}.json"
done

# What a dissent list finds: two families against repeated runs of one model.
python scripts/review_sets.py "$CORPUS" "$V2" "$OUT/review-sets.json"

# The local model, chunk size 20 with --split-on-mismatch.
mhd-bench compare "$CORPUS" --cache-dir "$V2/c20" --models "qwen2.5:14b" \
  --documents "$DOCS" --output "$OUT/local-qwen.json"

echo "Wrote the wave 2 analysis to $OUT"
