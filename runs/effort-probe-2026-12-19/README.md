# Probe: does `--effort high` change the thinking of Claude Code?

Six runs of `claude-opus-5-5` through the `claude` preset on one document
(M033, 94 evaluable tokens, one call each at chunk size 200), made on
2026-12-19 with Claude Code 2.1.353. `default*/` ran without
`--reasoning-effort`, `high*/` with `--reasoning-effort high`. Byte-identical
copies from the gitignored `results/effort-probe/`. The files contain no
corpus text.

| Run | Thinking tokens | Output tokens | Wall time | Right of 94 |
|---|---|---|---|---|
| `default/` | 870 | 1,354 | 10.8 s | 86 |
| `default-2/` | 941 | 1,425 | 11.5 s | 86 |
| `default-3/` | 888 | 1,369 | 10.7 s | 83 |
| `high/` | 1,034 | 1,518 | 12.2 s | 86 |
| `high-2/` | 962 | 1,446 | 11.5 s | 86 |
| `high-3/` | 922 | 1,403 | 10.8 s | 83 |

Mean thinking tokens: 899.7 without a level (870 to 941), 972.7 with `high`
(922 to 1,034). The two ranges overlap, so three calls per setting do not
separate the settings. The six runs give two tag sequences, and each occurs
under both settings: `default/`, `default-2/`, `high/` and `high-2/` give one,
`default-3/` and `high-3/` the other, 3 of 94 tags apart.

The numbers are in `run_metadata.json` under `usage`, as the CLI reports them.
See `docs/JOURNAL.md`, 2026-12-19.

Not part of any ranking. Do not mix with `runs/v2-2026-12/`.
