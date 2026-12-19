# The run shown on the start page

`uv run mhd-bench try --yes` on 2026-12-19, in a fresh clone of commit `807704c`.
Three models, eight texts of `benchmark/v1`, 7,531 scored words, texts sent in
pieces of 2,000 words. The folders hold what the command wrote to `results/try`,
one folder per model instead of one per program and model.

| Folder | Model | Version of the program | Right |
|---|---|---|---:|
| `gemini-4-carbon-low` | `antigravity:gemini-4-carbon-low` | 1.6.1 | 92.8 % |
| `gpt-6.3-astra` | `codex:gpt-6.3-astra`, level `medium` | 0.179.0 | 92.5 % |
| `opus` | `claude:opus`, reported as `claude-opus-5-5`, effort `high` | 2.1.353 | 92.2 % |

Print the result again without asking a model:

```bash
mhd-bench try --stored-runs runs/try-2026-12-19 \
  --models claude:opus,codex:gpt-6.3-astra,antigravity:gemini-4-carbon-low
```

`summary.json` was written by the first version of the command. Its wording
differs a little from what the command prints today, its numbers do not. The
files contain tags and no corpus text.
