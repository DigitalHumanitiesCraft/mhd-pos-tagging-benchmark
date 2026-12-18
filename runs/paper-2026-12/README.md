# Frozen runs behind the December 2026 results

Byte-identical copies of the twelve complete runs in `results/` (which is
gitignored), frozen on 2026-12-18 so that the accuracy, significance
and VEX numbers can be recomputed from versioned data. `.gitattributes` marks `runs/**` as `-text`,
so Git does not touch the line endings.

Each `predictions.jsonl` holds one line per document: `document_id`, the list
of predicted MHDBDB tags in corpus order (one per evaluable token), and the
`config_hash` of the run. The files contain no corpus text.

All twelve runs cover the same 8 documents (7,531 evaluable tokens):
`M033, M174, M040, M255, M226, M021, M114, M121S`.

| Run | Chunk size | Config hash | File date | Route (source: paper draft) |
|---|---:|---|---|---|
| `claude-fable-5-2` | 200 | `61fec1cb475f` | 2026-12-17 | `claude`, isolated |
| `claude-opus-5-5-high` | 200 | `61fec1cb475f` | 2026-12-17 | `antigravity` |
| `gemini-3.1-pro-preview` | 200 | `61fec1cb475f` | 2026-04-08 | not recorded |
| `gemini-4-carbon-low` | 200 | `61fec1cb475f` | 2026-12-17 | `antigravity` |
| `gemini-4-carbon-low-c2000` | 2000 | `1bb8c9cd9028` | 2026-12-17 | `antigravity` |
| `gemini-4-hydrogen-low` | 200 | `61fec1cb475f` | 2026-12-17 | `antigravity` |
| `gemini-4-neon-low` | 200 | `61fec1cb475f` | 2026-12-17 | `antigravity` |
| `gemini-4-neon-medium` | 200 | `61fec1cb475f` | 2026-12-17 | `antigravity` |
| `gemini-4-neon-medium-c2000` | 2000 | `1bb8c9cd9028` | 2026-12-17 | `antigravity` |
| `gpt-6.2-sol` | 200 | `61fec1cb475f` | 2026-12-17 | `codex` |
| `gpt-6.3-astra` | 200 | `61fec1cb475f` | 2026-12-17 | `codex` |
| `gpt-6.3-astra-c2000` | 2000 | `1bb8c9cd9028` | 2026-12-17 | `codex` |

## What these files do not prove

- **Ten of the twelve runs were very likely not isolated from the user's
  setup.** A probe on 2026-12-18 (`docs/isolation-probe-2026-12-18.json`)
  found that the `codex` and `antigravity` presets load the user's global
  instruction file and give the model tools, with the CLI versions of that
  day. The versions of the day before, when the runs were made, were not
  logged. Of the three presets probed, only `claude` keeps both out. Whether
  any score moved is not known.
- **235 of the 7,531 tokens were sent as a truncated form.** Words broken
  across a line reached the models as their first part only
  (`scripts/truncated_forms.py`). The runs score 64 to 82 % on those tokens and
  91 to 93 % on the rest.
- **The route is not recorded in the data.** The column above is taken from the
  paper draft (Section 3, Table 2). Nothing in this repository logged which CLI
  produced which file. Runs made after 2026-12-18 carry a `run_metadata.json`
  that records it.
- **Retries, timeouts, runtimes and CLI versions were not logged** for these
  twelve runs. The paper draft gives runtimes and timeouts from the session that
  made the runs. They cannot be checked here.
- **File date is not run date.** The `gemini-3.1-pro-preview` predictions were
  produced on 2026-03-19 (see `docs/JOURNAL.md`), and its route is undocumented.
- **The eight documents are not a designed sample.** They are the 8 of 10
  documents from a `--subset 10` selection that the March run completed. The two
  longest texts (M345, M408) dropped out. See `docs/JOURNAL.md`, 2026-03-19.
- **Each configuration was run once.** The files say nothing about run-to-run
  variation.

## Recompute

```bash
mhd-bench compare --cache-dir runs/paper-2026-12 \
  --models gemini-4-carbon-low,gpt-6.3-astra \
  --documents M033,M174,M040,M255,M226,M021,M114,M121S
```

The accuracy, significance and VEX numbers of `docs/JOURNAL.md` (2026-12-18)
in one step and without calling a model:

```bash
bash scripts/reproduce_paper_2026_12.sh <path-to-ReM-cora-xml>
```
