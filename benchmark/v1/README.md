# The test set, version 1

Eight Middle High German texts with part-of-speech tags that experts checked:
8,741 tokens, 7,531 of them scored. With these files you can score a tagger and recompute
every published run without downloading the full corpus.

## License and source

**These files are not under the license of the benchmark code.** They are
excerpts from the Referenzkorpus Mittelhochdeutsch (ReM) 2.1 and stay under
[CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/). Cite the corpus:

> Roussel, Adam; Klein, Thomas; Dipper, Stefanie; Wegera, Klaus-Peter;
> Wich-Reif, Claudia (2024). Referenzkorpus Mittelhochdeutsch (1050–1350),
> Version 2.1, https://www.linguistics.ruhr-uni-bochum.de/rem/.
> ISLRN 937-948-254-174-0.

What was changed is stated in `VERSION.json` under `modification_notice`.

## Files

| File | Content |
|---|---|
| `input.tsv` | The scored words without their tags: `document_id`, `n`, `token_id`, `form` |
| `tokens.tsv` | All tokens with the gold tags, for a spreadsheet or any script |
| `gold.jsonl` | The same with document metadata and the parts of broken words. The benchmark reads this file |
| `VERSION.json` | Token counts, mapping checksum, citation, license |
| `SHA256SUMS` | Checksums, verified on every load |

In `tokens.tsv`, `pos_hits` is the tag given in ReM and `pos_mhdbdb` the tag that
is scored. It is empty where a token is not scored. `form` is what a model gets
to see. `form_v1` is what models got before 2026-12-18, when a word broken
across a line was cut off.

## Score your own tagger

Add a column `tag` to `input.tsv`, with one of the 16 tags in every row, and run:

```bash
mhd-bench score my-tags.tsv
```

Please do not train on these eight texts if you want to report a score on them.
