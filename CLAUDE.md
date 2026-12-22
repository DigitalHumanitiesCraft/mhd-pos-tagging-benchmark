# CLAUDE.md

## Project in One Paragraph

**Which model tags Middle High German POS best?** This benchmark answers that question by enabling direct head-to-head comparison of any POS tagger against a validated ground truth. Uses the ReM (Referenzkorpus Mittelhochdeutsch, v2.1) with HiTS POS tags (proposed by software, checked by hand) (73 tags), mapped to the MHDBDB tagset (19 defined, 16 evaluable — CNJ, IPA, DIG have no HiTS source). Technology-agnostic: two generic adapters (`--adapter api` for any OpenAI-compatible API, `--adapter cli` for any CLI tool) plus custom Python adapters. Tested with Claude Opus 4.6, Gemini 2.5 Pro, Gemini 3.1 Pro Preview. Outputs accuracy, per-tag P/R/F1, and confusion matrices. Before this benchmark, there was no way to objectively compare — the ground truth pipeline makes it possible.

## Team

- **Michael** (`michaelscho`) — TU Darmstadt, professor, medieval German studies
- **Christian** (`chsteiner`) — DHCraft OG, technical lead, builds the benchmark tooling
- **Katharina** (`wachauer`) — University of Salzburg, MHDBDB project lead, computational linguistics, ReM expertise

## Sibling Project

The MHDBDB TEI repository (`../mhdbdb-tei-only/`) contains ~670 TEI-encoded MHG texts, a Gemini CLI skill (`pos-disambiguator`) for LLM-based POS disambiguation, and detailed linguistic knowledge. Reference it for tagset definitions, disambiguation heuristics, and error patterns.

## Publication Context

- **Paper:** Head-to-head comparison of POS taggers for MHG (models interchangeable, ground truth enables the comparison)
- **DFG network application:** Benchmark serves as demonstrator
- **Edition-matching problem:** Deferred — Michael to assign HiWi for philological review
- **Next meeting:** 7.4.2026

## ReM Data

- **Location:** `ReM-v2.1_coraxml/ReM-v2.1_coraxml/cora-xml/` (406 parseable documents, gitignored)
- **Format:** CORA-XML — see [CORA-XML-FORMAT.md](docs/CORA-XML-FORMAT.md)
- **Download:** https://www.linguistics.rub.de/rem/access/index.html (106 MB)
- **Citation:** Roussel, Adam; Klein, Thomas; Dipper, Stefanie; Wegera, Klaus-Peter; Wich-Reif, Claudia (2024). Referenzkorpus Mittelhochdeutsch (1050–1350), Version 2.1. ISLRN 937-948-254-174-0.
- **ReM License:** CC BY-SA 4.0 (benchmark code is CC BY-NC-SA 4.0)

## Commands

```bash
pip install -e ".[dev]"
pytest -n 6 --dist loadgroup    # about 25 s in six processes, no model call; plain `pytest` takes about 135 s

# For researchers: which of my models is best, tag my text, decide the doubtful words
mhd-bench try [--models claude:opus,codex:gpt-6.3-astra] [--yes]
mhd-bench try --stored-runs runs/try-2026-12-19 --models claude:opus,codex:gpt-6.3-astra,antigravity:gemini-4-carbon-low
mhd-bench try --gold my-gold.xlsx [--tags my-tags.txt]      # or a ReM folder with --documents
mhd-bench tag my-text.txt --models claude:opus,codex:gpt-6.3-astra [--tags my-tags.txt]
mhd-bench decide tagged/my-text-decide.xlsx

# Corpus
mhd-bench parse ReM-v2.1_coraxml/ReM-v2.1_coraxml/cora-xml/ --stats
mhd-bench mapping --validate --corpus-dir ReM-v2.1_coraxml/ReM-v2.1_coraxml/cora-xml/

# Evaluate
mhd-bench evaluate corpus/ --adapter passthrough --subset 3
mhd-bench evaluate corpus/ --adapter cli --preset claude --model claude-opus-5-5 --subset 3
mhd-bench evaluate corpus/ --adapter api --provider gemini --model gemini-3.1-pro-preview --api-key --subset 3

# Reproducible run: name the documents instead of sampling them
mhd-bench evaluate corpus/ --adapter cli --preset claude --model claude-opus-5-5 \
  --documents M033,M174,M040

# Pin the codex reasoning level (else the model default applies)
mhd-bench evaluate corpus/ --adapter cli --preset codex --model gpt-6.3-astra \
  --reasoning-effort medium --documents M033,M174,M040

# Run-to-run variance: 3 complete runs in <cache-dir>/rep-1..rep-3/<model>/, then a summary
mhd-bench evaluate corpus/ --adapter cli --preset claude --model claude-fable-5-2 \
  --documents M033,M174,M040 --repeats 3 --cache-dir results/v2-2026-12/variance
mhd-bench repeats corpus/ --cache-dir results/v2-2026-12/variance --model claude-fable-5-2 \
  --documents M033,M174,M040          # same summary from stored repetitions, no model call

# Compare (baselines or cached results)
mhd-bench compare corpus/ --adapters passthrough,majority --subset 3

# Frozen runs: intervals, paired tests with Holm correction, VEX audit
mhd-bench compare corpus/ --cache-dir runs/paper-2026-12 --models a,b,c --documents ... --stats
mhd-bench vex-audit corpus/ --cache-dir runs/paper-2026-12 --models a,b,c --documents ...

# Two cached runs, no model call: agreement of two families, and before/after of one model
mhd-bench consensus corpus/ --cache-dir runs/v2-2026-12/c2000 --models a,b --documents ... [--gold va-excluded]
mhd-bench delta corpus/ --before-dir runs/paper-2026-12 --after-dir runs/v2-2026-12/c200 --pairs old:new,... --documents ...
bash scripts/reproduce_paper_2026_12.sh corpus/   # stats and VEX numbers of the 2026-12-18 journal entry
bash scripts/reproduce_v2_2026_12.sh corpus/      # every number of the wave 2 entry (runs/v2-2026-12)

# Test set without ReM: score a filled-in input.tsv, rebuild the extract, check it
mhd-bench score my-tags.tsv
mhd-bench export-gold <cora-xml> --documents M033,M174,M040,M255,M226,M021,M114,M121S --out benchmark/v1
python scripts/check_gold_extract.py <cora-xml>

# Web page: data from runs/, check against docs/analysis, check in a browser (needs playwright)
mhd-bench site-data --out site/data && python scripts/check_site_data.py site/data
python scripts/check_site.py && python -m http.server 8000 --directory site

# A local model that loses count: halve a chunk that keeps the wrong number of tags
mhd-bench evaluate corpus/ --adapter api --api-base http://localhost:11434/v1 --model qwen2.5:14b \
  --chunk-size 20 --split-on-mismatch --documents M033,M174,M040
```

Adapters: `passthrough`, `majority`, `api` (any OpenAI-compatible API), `cli` (any CLI tool)
CLI presets: `claude`, `antigravity`, `gemini`, `codex`, `copilot`

## Harness Reality (verified 2026-08-18)

- **Use `--preset`, not `--cli-cmd`.** Presets carry `--tools "" --strict-mcp-config`
  and run the tool in an empty temp directory. Without both, a `claude -p` call
  started in this repo reads CLAUDE.md and answers questions about the benchmark's
  own ground truth, and each chunk costs 25.782 instead of 1.814 input tokens.
- **Pin model versions.** Aliases (`opus`, `sonnet`) name the cache directory and
  the published number, but point at a different model every few months. `try` and
  `tag` read `claude:opus` as a fixed version (`CLAUDE_VERSIONS` in `modelspec.py`, #2).
  A new version is entered there, `opus` together with `default_model` of the preset.
- **Pin documents with `--documents` for anything published.** `--subset` re-samples
  when the corpus or sampling code changes; that already detached the March Gemini
  cache from what `--subset 8` returns today. Every `--subset` run prints the
  equivalent `--documents` line, saved JSON carries `document_ids`, and `compare`
  warns when models were scored on different texts.
- **Gemini CLI is consumer-dead** since 2026-06-18 (`IneligibleTierError`).
  Use `--adapter api --provider gemini`, or the `antigravity` preset.
- **Four subscription paths verified end to end (2026-08-18), no API key needed:**
  `--preset claude --model claude-opus-5`, `--preset codex --model gpt-5.6-sol`,
  `--preset antigravity --model gemini-3.1-pro-high`,
  `--preset copilot --model claude-sonnet-4.6`.
- **Never guess a model ID: read it from the tool.** Each CLI has its own naming,
  none of them the API IDs. Sources: `agy models`, `~/.codex/models_cache.json`,
  and for Copilot a probe sweep (it validates `--model` only at session start).
  Full lists in [ARCHITECTURE.md](docs/ARCHITECTURE.md), read 2026-08-18.
- **Never benchmark Copilot with `--model auto`.** It picks the model itself
  (chose Claude Haiku 4.5 when tested).
- The same model is reachable by several routes: Claude Sonnet 4.6 via Copilot
  and Antigravity, Gemini 3.1 Pro Preview via Copilot and the Gemini API. If
  scores differ by route, we are measuring the harness, so record the route.
- `claude --bare` isolates best but never reads OAuth, so it requires an
  `ANTHROPIC_API_KEY`.
- **Of the three presets probed on 2026-12-18, only `claude` is isolated.**
  `codex` and `antigravity` load the user's global instruction file, and
  `antigravity` can write files. Neither CLI has a flag against it. `gemini`
  and `copilot` were not probed. Re-probe with
  `scripts/probe_isolation.py` after any CLI update, and say so next to any
  number that came through those two routes.
- **Always pin the reasoning level of `codex` and `claude` with
  `--reasoning-effort`** (`claude` passes it as `--effort`). Without
  it the model's own default applies (`evaluate` warns). The December GPT runs
  used `medium` unnoticed, taken from the user config. The level is part of the
  cache identity and stored in `run_metadata.json` under `decoding`.
- **Every new experiment gets its own `evaluate --cache-dir`.** A CLI run
  refuses a cache made with another command or call setup, because replaying it would pass
  old predictions off as the new run.
- **Results live in `runs/`, not `results/`.** `results/` is the gitignored
  working cache. A run that is cited anywhere gets frozen under `runs/` and is
  never overwritten there.
- **Until 2026-12-18 the parser sent a truncated form for words broken across a
  line** (235 of 7,531 evaluable tokens in the pinned documents: `heili` for
  `heiligo`). Since then all `<tok_dipl>` parts are joined and the line break
  mark `⸗` at a seam is dropped (`INPUT_FORM_VERSION = "2"`, see
  [CORA-XML-FORMAT.md](docs/CORA-XML-FORMAT.md)). Do not mix the December runs
  (`runs/paper-2026-12/`, version 1) with new runs. The cache config hash
  includes the version and the user prompt template, so a new run never replays
  December predictions and `compare` groups the two by hash. Whoever changes
  `form_for_tagging` raises `INPUT_FORM_VERSION`.
- **A raw p-value below 0.05 is not a result.** Use `compare --stats` and quote
  what survives Holm at token and sentence level.
- **One run per configuration cannot rank models that are half a point apart.**
  Measured 2026-12-18 on the full text: three runs of `gemini-4-carbon-low`
  range over 0.41 points (`claude-fable-5-2`: 0.17), and the paired test
  between two of them gives p = 0.0046. Use `--repeats 3` before claiming an
  order, and read a paired test as a statement about two outputs.
- **The `claude` preset has another config hash than `codex` and `antigravity`**
  at the same chunk size (system prompt by flag instead of embedded), so
  `compare --stats` tests them in separate Holm families. Name the pairs
  between them with `--contrasts` and correct over all pairs with
  `scripts/holm_all_pairs.py`.
- **Chunk size is a confounder, not a knob.** Measured on M021: 0.8981 at chunk 200
  vs 0.9135 in a single 1364-token call. Only compare models at the same
  `--chunk-size`; the cache config hash separates runs and `compare` warns on
  mixed configs. Bigger chunks are also not cheaper (more reasoning output).

## Hard Constraints

- **Python 3.13+** with lxml
- **CC BY-NC-SA 4.0** license (benchmark code)
- **The full ReM is gitignored**, user downloads separately. The eight texts of the
  test set are in `benchmark/v1` (CC BY-SA 4.0, not the code license). Never edit them
  by hand, rebuild with `mhd-bench export-gold`
- **Tagset mapping YAML** is the single source of truth for HiTS→MHDBDB conversion
- **Technology-agnostic** — adapter interface must support any POS tagger, not just LLMs
- **Docs separation:** `docs/` = promptotyping docs, `docs/guides/` = user-facing guides
- **`.claude/` is gitignored** — user-local settings, not shared

## Documentation

Promptotyping docs: [ARCHITECTURE.md](docs/ARCHITECTURE.md), [REQUIREMENTS.md](docs/REQUIREMENTS.md), [JOURNAL.md](docs/JOURNAL.md)
User guides: [GETTING-STARTED.md](docs/guides/GETTING-STARTED.md), [MODEL-ADAPTER-GUIDE.md](docs/guides/MODEL-ADAPTER-GUIDE.md), [TROUBLESHOOTING.md](docs/guides/TROUBLESHOOTING.md)
All docs → [README.md](README.md)
