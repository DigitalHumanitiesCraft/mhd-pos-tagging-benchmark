# MHD POS Tagging Benchmark

Model-agnostic benchmark for Part-of-Speech tagging of Middle High German texts against [ReM](https://www.linguistics.rub.de/rem/) ground truth. Evaluates any POS tagger (LLM, encoder, classical) via a pluggable adapter interface.

## What you can do with this repository

| You want to | Start here |
|---|---|
| see the results | [The web page](#the-web-page), or the tables in the [journal](docs/JOURNAL.md) |
| score your own tagger | [Score a tagger](#score-a-tagger), no corpus download needed |
| run a language model | [Evaluate a Model](#evaluate-a-model) |
| recompute the published numbers | [Recompute the results](#recompute-the-results) |
| reuse the test set | [benchmark/v1](benchmark/v1/README.md) and its [data statement](docs/DATA-STATEMENT.md) |

## Quick Start

```bash
git clone https://github.com/DigitalHumanitiesCraft/mhd-pos-tagging-benchmark
cd mhd-pos-tagging-benchmark
pip install -e ".[dev]"

mhd-bench doctor                          # checks your setup, suggests the next step
mhd-bench evaluate --adapter passthrough  # sanity check, must give 100%
```

The test set of eight texts is included. Only to work with other texts of ReM do
you need the [full corpus](https://www.linguistics.rub.de/rem/access/index.html)
(106 MB, extract it into the repository root). Once it is there, the commands use
it instead of the included test set, so name the documents
with `--documents`.

## Score a tagger

For any tagger, in any language: add a column `tag` to
[`benchmark/v1/input.tsv`](benchmark/v1/input.tsv), fill it, and run

```bash
mhd-bench score my-tags.tsv
```

## Recompute the results

Every published run is stored under `runs/`, so no model is called:

```bash
mhd-bench compare --cache-dir runs/v2-2026-12/c200 --stats \
  --models claude-fable-5-2,gemini-4-carbon-low,gpt-6.3-astra \
  --documents M033,M174,M040,M255,M226,M021,M114,M121S
```

`bash scripts/reproduce_v2_2026_12.sh benchmark/v1` prints every number of the
current results.

## The web page

A static page with the results, the errors and the texts word by word:

```bash
mhd-bench site-data --out site/data
python -m http.server 8000 --directory site    # then open http://localhost:8000
```

## Evaluate a Model

```bash
# Via CLI tool (Claude, Antigravity, Gemini CLI, Codex, Copilot, ...)
mhd-bench evaluate --adapter cli \
  --preset claude --model claude-opus-5 --subset 3

# Via API (OpenAI, Gemini, Mistral, Groq, Ollama, ...)
mhd-bench evaluate --adapter api \
  --provider gemini --model gemini-3.1-pro-preview --api-key --subset 3

# Via custom adapter (BERT, CRF, HMM, ...)
# See docs/guides/MODEL-ADAPTER-GUIDE.md
```

Prefer `--preset` over `--cli-cmd`: presets carry the flags that keep the coding
harness out of the measurement, and they run the tool in an empty directory so it
cannot read the benchmark's own documentation. See
[CLI presets](docs/ARCHITECTURE.md#cli-presets).

Always pass an explicit, versioned `--model` for results you intend to publish.
Aliases like `opus` point at a different model every few months, which makes a
cached result impossible to attribute later.

For the same reason, pin the documents once you leave exploration:

```bash
# Exploration: samples the corpus, and prints the pinned equivalent
mhd-bench evaluate --adapter cli --preset claude --model claude-opus-5 --subset 8

# Publication: names the texts, so the run stays repeatable
mhd-bench evaluate --adapter cli --preset claude --model claude-opus-5 \
  --documents M033,M174,M040,M255,M226,M021,M114,M121S
```

`--subset` re-samples whenever the corpus or the sampling code changes, which
quietly detaches earlier cached runs. Every saved JSON result records the
`document_ids` it covers, and `compare` warns when models were not scored on the
same texts.

Results are cached in `results/<model>/predictions.jsonl` and reused automatically.

## Compare Models

```bash
# Compare cached results from previous evaluate runs — instant, no API calls
mhd-bench compare --models claude-opus-5,gemini-3.1-pro-preview --subset 3

# Compare baselines live
mhd-bench compare --adapters passthrough,majority --subset 3
```

## CLI Reference

```bash
mhd-bench doctor                                       # check setup, suggest commands
mhd-bench parse [corpus_dir] [--stats]                 # parse corpus (auto-detected)
mhd-bench mapping [--validate]                         # show/validate tagset mapping
mhd-bench evaluate [corpus_dir] --adapter NAME [...]   # run evaluation
mhd-bench compare [corpus_dir] --models a,b [...]      # compare cached results
mhd-bench score FILE                                   # score a filled-in input.tsv
mhd-bench site-data [corpus_dir] --out site/data       # data of the web page
```

Corpus directory is auto-detected if omitted.

| Flag | Description |
|------|-------------|
| `--adapter` | `passthrough`, `majority`, `api`, `cli` |
| `--models A,B` | Compare cached results from previous evaluate runs |
| `--subset N` | Sample N representative documents (exploration) |
| `--documents ID,ID` | Evaluate exactly these documents (reproducible runs) |
| `--chunk-size N` | Tokens per model call (default 200) |
| `--model NAME` | Model name for display and caching |
| `--preset NAME` | `claude`, `antigravity`, `gemini`, `codex`, `copilot` (for `--adapter cli`) |
| `--cli-cmd CMD` | Custom CLI command, when no preset fits |
| `--provider NAME` | `openai`, `gemini`, `mistral`, `groq` (for `--adapter api`) |
| `--api-key [VALUE]` | API key; bare flag prompts interactively |
| `--api-base URL` | Custom API base URL (for local models) |
| `--output PATH` | Save JSON results |
| `--continue-on-error` | Skip failed documents |
| `-v` | Debug logging |

## Documentation

| | |
|---|---|
| **Guides** | |
| [Getting Started](docs/guides/GETTING-STARTED.md) | Installation, first run, first model |
| [Troubleshooting](docs/guides/TROUBLESHOOTING.md) | Common errors and fixes |
| [Model Adapter Guide](docs/guides/MODEL-ADAPTER-GUIDE.md) | Add your own model (BERT, CRF, etc.) |
| **Reference** | |
| [Architecture](docs/ARCHITECTURE.md) | Pipeline, data model, modules |
| [Requirements](docs/REQUIREMENTS.md) | User stories, epics, success criteria |
| [Tagset Mapping](docs/TAGSET-MAPPING.md) | HiTS → MHDBDB mapping rationale |
| [MHDBDB Tagset](docs/MHDBDB-TAGSET.md) | Target: 16 evaluable tags |
| [HiTS Tagset](docs/HITS-TAGSET.md) | Source: 73 tags with frequencies |
| [CORA-XML Format](docs/CORA-XML-FORMAT.md) | ReM data format |
| [Research Context](docs/RESEARCH.md) | Related work, research gap |
| [Data Statement](docs/DATA-STATEMENT.md) | What the test set contains and cannot show |
| [Journal](docs/JOURNAL.md) | Every run, result and correction, by date |

## License

| What | License |
|---|---|
| Code, documentation, predictions in `runs/`, analyses | [CC BY-NC-SA 4.0](LICENSE) |
| `benchmark/v1/`, and the texts in the web page: excerpts from ReM | [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/), cite ReM |
| Typeface Junicode in `site/fonts/` | [SIL Open Font License 1.1](site/fonts/OFL.txt) |

To cite the benchmark, see [CITATION.cff](CITATION.cff).
