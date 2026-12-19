# Probe: does `--effort high` change the thinking of Claude Code?

Two runs of `claude-opus-5-5` through the `claude` preset on one document
(M033, 94 evaluable tokens, one call each at chunk size 200), made on
2026-12-19 with Claude Code 2.1.353. `default/` ran without
`--reasoning-effort`, `high/` with `--reasoning-effort high`. Byte-identical
copies from the gitignored `results/effort-probe/`. The files contain no
corpus text.

| Run | Thinking tokens | Output tokens | Wall time | Tags |
|---|---|---|---|---|
| `default/` | 870 | 1,354 | 10.8 s | 94 |
| `high/` | 1,034 | 1,518 | 12.2 s | the same 94 |

The numbers are in `run_metadata.json` under `usage`, as the CLI reports them.
One call per setting: the difference of 164 thinking tokens is not separated
from the variation between two calls with the same setting, which was not
measured. See `docs/JOURNAL.md`, 2026-12-19.

Not part of any ranking. Do not mix with `runs/v2-2026-12/`.
