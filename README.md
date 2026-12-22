# MHD POS Tagging Benchmark

**Which of your language models tags parts of speech in Middle High German best?**
Test the models you have access to on eight texts whose tags were checked by
experts. Then let the one you choose tag your own transcriptions. You get an Excel
table.

Web page with instructions and example results: <https://dhcraft.org/mhd-pos-tagging-benchmark/>

It runs on your own computer and needs no programming. You need one of these:

- a subscription to language models that you can use in a coding harness, not only
  in the browser. Claude Code, Codex, the Antigravity CLI and the GitHub Copilot CLI
  are already set up here. You can [connect others](#connect-another-harness).
- an API key from a provider such as OpenAI, Google or Mistral
- a model on your own computer with Ollama

## Let your AI agent do it

A coding harness is a program in which a language model works as an agent and can
run commands on your computer, for example Claude Code, Codex, Antigravity, Cursor
or OpenCode. Open the one you use in an empty folder and paste this text. The
agent runs the benchmark for you. Which models are tested is a separate choice.

```text
Help me find out which language model tags parts of speech in Middle High German best, and then tag my own texts with it. Use this tool: https://github.com/DigitalHumanitiesCraft/mhd-pos-tagging-benchmark

1. Clone the repository. If the program "uv" is missing, ask me before you install it. Run "uv run mhd-bench doctor" in the repository and tell me which models I can test.
2. Agree with me which models to test. Then run "uv run mhd-bench try --yes --models ..." in the background. It can take 20 minutes or longer and needs internet access. If it stops, run the same command again, it continues where it stopped.
3. Explain the result to me in plain words, with the limits that the tool prints.
4. Ask me for the path of my transcription (a plain text file). Do not open the file. Tell me which company the text will be sent to and wait for my yes. Then run "uv run mhd-bench tag PATH --yes --models ..." with the model I choose, or with two models to get a list of doubtful words.
5. Tell me where the Excel table is and how to read it.

Never tag words yourself, and never change the test texts. If a command fails, show me its message.
```

## Or type the commands yourself

Install [uv](https://docs.astral.sh/uv/getting-started/installation/), which fetches
Python and everything else. Then:

```bash
git clone https://github.com/DigitalHumanitiesCraft/mhd-pos-tagging-benchmark
cd mhd-pos-tagging-benchmark

uv run mhd-bench try                                      # which of my models is best?
uv run mhd-bench tag my-text.txt --models claude:opus     # tag my own text
```

`try` finds the programs you have, shows its plan and asks before it starts. The
[guide](docs/guides/GETTING-STARTED.md) explains every step, the choice of models
and your own tags.

## Check it on your own text

The test texts are religious texts of the twelfth and thirteenth centuries. On
other texts the numbers and the order can differ. Two ways to find out:

| | Decide the doubtful words | Own gold standard |
|---|---|---|
| What you do | tag with two models, choose the right tag where they differ | tag some passages by hand, or take a text that is tagged already |
| You learn | which of the two is right more often | how accurate each model is |
| Command | `uv run mhd-bench tag my-text.txt --models A,B`, then `uv run mhd-bench decide tagged/my-text-decide.xlsx` | `uv run mhd-bench try --gold my-gold.xlsx` |

The [guide to your own gold standard](docs/guides/OWN-GOLD-STANDARD.md) says how
many words it takes and where to find tagged texts.

## Where your text goes

Models that you use through a subscription or an API run on the servers of
their companies, so your transcription is sent there. Whether it may be used for
training depends on the company and on your account. The [web page](https://dhcraft.org/mhd-pos-tagging-benchmark/) lists the rules
with links. Only a model on your own computer keeps the text with you. An Ollama
model with `cloud` in its name runs on the servers of Ollama.

## Example results

We ran the benchmark with models from Anthropic, Google and OpenAI. The results are on
[the web page](https://dhcraft.org/mhd-pos-tagging-benchmark/#results), and every run, number and correction is in the
[journal](docs/JOURNAL.md).

# For developers and tool builders

The rest of this page is for those who evaluate other taggers, recompute our
numbers or reuse the test set ([benchmark/v1](benchmark/v1/README.md), with its
[data statement](docs/DATA-STATEMENT.md)).

```bash
pip install -e ".[dev]"
mhd-bench doctor                          # checks your setup, suggests the next step
mhd-bench evaluate --adapter passthrough  # sanity check, must give 100%
```

The test set is included. Only to work with other texts of ReM do you need the
[full corpus](https://www.linguistics.rub.de/rem/access/index.html) (106 MB, extract
it into the repository root). Once it is there, `evaluate` and `compare` use it
instead of the included test set, so name the documents with `--documents`.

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

<https://dhcraft.org/mhd-pos-tagging-benchmark/> is a static page with the
results, the errors and the texts word by word. Every push to `main` publishes it once
all checks have passed. To see it on your own computer:

```bash
mhd-bench site-data --out site/data
python -m http.server 8000 --directory site    # then open http://localhost:8000
```

## Connect another harness

`try` and `tag` know Claude Code, Codex, the Antigravity CLI and the GitHub Copilot
CLI. Any other program works too if it takes a prompt on the command line and prints
the answer. Give it a name and its command, then use that name with a model:

```bash
uv run mhd-bench try --harness "opencode=opencode run -m {model}" \
  --models opencode:PROVIDER/MODEL,claude:opus
```

- `{model}` stands where the name of the model goes. It is required.
- The prompt goes in through standard input. If your program wants it as an argument,
  write `{prompt}` as a word of its own.
- The program starts in an empty folder, so write full paths to your own files, with
  forward slashes.
- Do not write a key or a password into the command. Keep it in the settings of the
  program, or in an environment variable that you set before you run `mhd-bench`.
- The benchmark stores the name you gave and a fingerprint of the command, not the
  command itself. Note it down if you want to cite the run.

A harness adds instructions of its own to the prompt. The benchmark cannot switch
these off for a program it does not know, so the score is that of the model in this
harness. The example follows the source code of OpenCode and was not run here.

## Evaluate a Model

```bash
# Via CLI tool (Claude, Antigravity, Gemini CLI, Codex, Copilot, ...)
mhd-bench evaluate --adapter cli \
  --preset claude --model claude-opus-5-5 --subset 3

# Via the command of any other harness or tool: it gets the prompt as input
# and prints the answer
mhd-bench evaluate --adapter cli \
  --cli-cmd "my-tool --flag" --model my-model --subset 3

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
mhd-bench evaluate --adapter cli --preset claude --model claude-opus-5-5 --subset 8

# Publication: names the texts, so the run stays repeatable
mhd-bench evaluate --adapter cli --preset claude --model claude-opus-5-5 \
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
mhd-bench compare --models claude-opus-5-5,gemini-3.1-pro-preview --subset 3

# Compare baselines live
mhd-bench compare --adapters passthrough,majority --subset 3
```

## CLI Reference

```bash
mhd-bench doctor                                       # check setup, suggest commands
mhd-bench try [--models A,B] [--gold FILE] [--harness NAME=COMMAND]   # which of my models is best?
mhd-bench tag FILE --models A[,B] [--tags LIST] [--harness NAME=COMMAND]   # tag my own text, write Excel
mhd-bench decide FILE                                  # count my decisions on doubtful words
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
| `--harness NAME=COMMAND` | For `try` and `tag`: a program of your own, see [Connect another harness](#connect-another-harness) |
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
| [Getting Started](docs/guides/GETTING-STARTED.md) | Test your models and tag your own texts |
| [Your own gold standard](docs/guides/OWN-GOLD-STANDARD.md) | When it is worth it, where to find tagged texts, how to make one |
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
| [Validation study](docs/analysis/benchmark-validation.md) | Which errors this benchmark had and how to test for them |

## License

| What | License |
|---|---|
| Code, documentation, predictions in `runs/`, analyses | [CC BY-NC-SA 4.0](LICENSE) |
| `benchmark/v1/`, and the texts in the web page: excerpts from ReM | [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/), cite ReM |
| Typeface Junicode in `site/fonts/` | [SIL Open Font License 1.1](site/fonts/OFL.txt) |
| `site/dhcraft/`: shared files of the DHCraft websites | [MIT, fonts OFL 1.1, the logo may not be reused](site/dhcraft/LICENSE.md) |

## How to cite

> Steiner, Christian (2026). *MHD POS Tagging Benchmark* (Version 0.1.0)
> [Software]. Digital Humanities Craft.
> https://github.com/DigitalHumanitiesCraft/mhd-pos-tagging-benchmark

If you use the test texts or their tags, also cite ReM, see
[benchmark/v1](benchmark/v1/README.md). Both are in [CITATION.cff](CITATION.cff).

Thanks to Katharina Zeppezauer-Wachauer (University of Salzburg, MHDBDB), who
confirmed how the ReM tags are mapped to the MHDBDB tagset.
