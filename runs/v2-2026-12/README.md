# Frozen runs of wave 2 (input form version 2)

Byte-identical copies of the runs made on 2026-12-18 after the parser fix, taken
from the gitignored `results/v2-2026-12/` and frozen the same day. `.gitattributes`
marks `runs/**` as `-text`, so Git does not touch the line endings. The December
runs with truncated word forms stay under `runs/paper-2026-12/` and must not be
mixed with these.

Each run is a folder with `predictions.jsonl` (one line per document, with one
exception named below:
`document_id`, the predicted MHDBDB tags in corpus order, the `config_hash`)
and `run_metadata.json` (route, command template, CLI version, decoding
settings, wall time, counters, isolation). The files contain no corpus text.

All runs cover the same 8 documents (7,531 evaluable tokens):
`M033, M174, M040, M255, M226, M021, M114, M121S`.

## Layout

| Folder | Content |
|---|---|
| `c200/<model>/` | 8 runs at chunk size 200 |
| `c2000/<model>/` | 5 full-text runs (`--chunk-size 2000`) |
| `variance/rep-1..3/<model>/` | 3 full-text repetitions each of `claude-fable-5-2` and `gemini-4-carbon-low` |
| `c20/qwen2.5-14b/` | the local model `qwen2.5:14b`, chunk size 20, `--split-on-mismatch` |

`c2000/claude-fable-5-2` and `c2000/gemini-4-carbon-low` are copies of
`variance/rep-1/`: the first repetition is the full-text run of these two models.

| Run | Route | Reasoning level |
|---|---|---|
| `claude-fable-5-2` | `claude`, isolated | model default |
| `claude-opus-5-5` | `claude`, isolated | `high` by flag |
| `claude-opus-5-5-high` | `antigravity` | in the model ID |
| `gemini-4-carbon-low`, `gemini-4-neon-low`, `gemini-4-neon-medium` | `antigravity` | in the model ID |
| `gpt-6.3-astra`, `gpt-6.2-sol` | `codex` | `medium` by flag |
| `qwen2.5:14b` | Ollama, OpenAI-compatible API | none, temperature 0 |

## What these files do not prove

- **Only the Claude Code runs are isolated from the user's setup.** The
  `codex` and `antigravity` presets load the user's global instruction file
  (`docs/isolation-probe-2026-12-18.json`). Neither CLI has a flag against it.
- **A difference below about half a point between two models is not
  established.** Three runs of `gemini-4-carbon-low` range over 0.41 points,
  and a paired test between two of them gives p = 0.0046. Outside the two
  repeated models each configuration was run once.
- **The two Claude Code runs have another config hash** than the other runs of
  the same chunk size, because that preset passes the system prompt by flag.
- **Two runs carry a failed first attempt**, kept as a failed run in their
  metadata. `c200/gemini-4-neon-medium` stopped on the subscription quota after
  M033. The completed run took M033 from that cache and made 41 calls for the
  other seven documents. `c20/qwen2.5-14b` aborted in the second document
  without `--split-on-mismatch`. Its `predictions.jsonl` therefore has 9 lines:
  the first M033 line belongs to the failed attempt and has another config
  hash, the second belongs to the complete run. The cache reads the last line
  of a document.
- **The local model is not comparable row by row:** chunk size 20, 34 spans
  halved after a wrong tag count (381 chunks were tagged as 415 spans, and
  `chunks_total` 449 counts those and the 34 in `failed_chunks`), no harness.
- **The eight documents are not a designed sample** (see `docs/JOURNAL.md`,
  2026-03-19).

## Recompute

Every number of the wave 2 entry in `docs/JOURNAL.md`, without calling a model:

```bash
bash scripts/reproduce_v2_2026_12.sh <path-to-ReM-cora-xml>
```
