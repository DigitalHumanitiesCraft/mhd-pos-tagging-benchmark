# Getting started

You have transcriptions of Middle High German texts and want a part of speech for
every word. This guide shows you which of your language models does that best, and
how to tag your texts with it. You need no programming.

If you use a coding harness such as Claude Code, Codex or OpenCode, you can let the
agent in it do all of this: copy the text in the [README](../../README.md#let-your-ai-agent-do-it).

## What you need

One of these:

- **A subscription** to language models that you can use in a coding harness, not
  only in the browser. Claude Code, Codex, the Antigravity CLI and the GitHub Copilot
  CLI are already set up here. You can
  [connect others](../../README.md#connect-another-harness).
- **An API key**, for example from OpenAI, Google or Mistral.
- **A model on your own computer** with [Ollama](https://ollama.com). Models with
  `cloud` in their name run on the servers of Ollama instead.

With the first two your texts are sent to the company behind the model. The
[start page](../../README.md#where-your-text-goes) says what that means.

## 1. Install

Install [uv](https://docs.astral.sh/uv/getting-started/installation/). It fetches
Python and everything else.

```bash
winget install --id=astral-sh.uv -e                # Windows, in PowerShell
curl -LsSf https://astral.sh/uv/install.sh | sh    # Mac and Linux
```

Close the terminal, open a new one and get the benchmark:

```bash
git clone https://github.com/DigitalHumanitiesCraft/mhd-pos-tagging-benchmark
cd mhd-pos-tagging-benchmark
uv run mhd-bench doctor
```

Without git, [download the ZIP file](https://github.com/DigitalHumanitiesCraft/mhd-pos-tagging-benchmark/archive/refs/heads/main.zip),
unpack it and open a terminal in that folder. `doctor` lists the programs and keys
it finds.

Without uv it works too, with Python 3.13 or newer: `pip install -e .`, then every
command without `uv run`.

## 2. Test your models

```bash
uv run mhd-bench try
```

The command shows which models it will test and asks before it starts. Each model
tags the eight texts of the test set. That takes several minutes per model. If it
stops, run the same command again: it continues where it stopped.

To choose the models yourself, name them as `program:model`:

```bash
uv run mhd-bench try --models claude:opus,claude:sonnet,codex:gpt-6.3-astra
uv run mhd-bench try --models gemini:gemini-3.1-pro-preview,ollama:qwen2.5:14b
```

Each tool has its own names for the models. Take the name from the tool:

| Program | Where the names are |
|---|---|
| `claude` | `opus`, `sonnet`, or a full name such as `claude-opus-5-5`. A short name stands for a fixed version, here `claude-opus-5-5` and `claude-sonnet-5-5`. For a newer version write its full name |
| `codex` | `/model` inside Codex |
| `antigravity` | `agy models`, the left column |
| `copilot` | `/model` inside Copilot. Never use `auto`, it picks a model by itself |
| `ollama` | `ollama list` |

### What the answer means

- **practically equal:** the models are less than one point apart, and the benchmark
  is sure of that. Take the one you like, for example the faster or cheaper one.
- **clearly behind:** at least one point worse than the best, and not by chance.
- **not settled:** the test texts are not enough to decide.

The test texts are religious texts of the twelfth and thirteenth centuries. For
other texts the numbers and the order can differ.

## 3. Tag your text

Save the transcription as plain text in UTF-8. In Word: Save as, Plain text, then
choose Unicode (UTF-8).

```bash
uv run mhd-bench tag my-text.txt --models claude:opus
```

In a folder `tagged` next to your text you get `my-text-tagged.xlsx` with one row
per word, and the same table as a text file (`.tsv`). Your spelling stays as it is. A word broken at the end of a line is
joined again, and punctuation gets its own row without a tag.

The models use the 16 tags listed in [MHDBDB-TAGSET.md](../MHDBDB-TAGSET.md). For
other tags write a text file with one tag per line, a tab and a short explanation:

```bash
uv run mhd-bench tag my-text.txt --models claude:opus --tags my-tags.txt
```

## 4. Check the result

Every model makes errors. There are two ways to see how many, and the guide to
[your own gold standard](OWN-GOLD-STANDARD.md) compares them.

**Decide the doubtful words.** Tag with two models, best from different companies:

```bash
uv run mhd-bench tag my-text.txt --models claude:opus,codex:gpt-6.3-astra
```

Open `my-text-decide.xlsx` before you open the tagged table. It lists the words
where the two differ. Write 1 or 2 next to each, or 0 if both are wrong. Then

```bash
uv run mhd-bench decide tagged/my-text-decide.xlsx
```

writes a table with your decisions and tells you which model was right more often.

**Use your own gold standard.** A table with the columns `word` and `tag`:

```bash
uv run mhd-bench try --gold my-gold.xlsx
```

## Going further

- Score a tagger that is not a language model, or run single evaluations: see the
  [README](../../README.md#for-developers-and-tool-builders).
- Add a tagger written in Python: [MODEL-ADAPTER-GUIDE.md](MODEL-ADAPTER-GUIDE.md).
- Something went wrong: [TROUBLESHOOTING.md](TROUBLESHOOTING.md).
