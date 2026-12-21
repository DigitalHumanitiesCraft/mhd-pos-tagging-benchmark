# When does a benchmark support the choice of a model?

Study of 21 December 2026, on the state `7965b2ca56f01b78ef5742839d4cdbff3149b6e7`.

**A benchmark tool should check whether a recommendation follows from the data that
was really evaluated.** The archived runs of this project hold a prediction for every
expected word. Even so, the parser had cut 235 words. In a later review, the JSON
output recommended a model although the text of the result left the decision open. Both
cases show only when several steps of the work are compared with each other.

## What changes the ranking

The [test set](../../benchmark/v1/README.md) has 7,531 scored tokens in eight
documents. The columns `form_v1` and `form` differ for 235 of them. At a line break the
old parser read only the first part of a word, for example `heili` for `heiligo` (fixed
in `27b9c43`). In all twelve [archived runs](../../runs/paper-2026-12/README.md) the
document IDs and the number of predictions per document are right. The calculation
assumes the order inside a document, because the archived lists of tags carry no token
IDs.

### Check with the same answers

Without the 235 affected tokens, 7,296 remain. For 3 of 66 unordered pairs the
difference in correct tags changes its sign. Each value is the number of correct tags
of A minus the number of B on the same tokens.

| Run A | Run B | All 7,531 | Remaining 7,296 |
|---|---|---:|---:|
| gemini-4-hydrogen-low | gpt-6.2-sol | −3 | +4 |
| gemini-4-neon-low | gpt-6.3-astra-c2000 | −10 | +3 |
| gemini-4-neon-medium | gemini-4-neon-medium-c2000 | −7 | +1 |

`gemini-4-carbon-low-c2000` stays first with 6,963 and 6,771 correct tags. The 66 pairs
include different context sizes and configurations of the same model. The check
describes how sensitive the ranking is. It does not simulate new answers.

### Check with new answers

For ten of the twelve configurations the files [c200](v2-2026-12/delta-parser-c200.json)
and [c2000](v2-2026-12/delta-parser-c2000.json) link the old runs to the
[new ones](../../runs/v2-2026-12/README.md). The recalculation uses all 7,531 tokens and
only the configurations that have both runs.

| Words per chunk, at most | Shared configurations | Pairs in reversed order | Most correct before | Most correct after |
|---|---:|---:|---|---|
| 200 | 7 | 5 of 21 | gemini-4-neon-medium (6,935) | claude-fable-5-2 (6,970) |
| 2,000 | 3 | 1 of 3 | gemini-4-carbon-low (6,963) | gemini-4-neon-medium (6,997) |

With 200 words, Fable is afterwards exactly one correct tag ahead of Carbon (6,969).
With 2,000 words, Neon Medium is 23 ahead of Carbon (6,974). The archived sentence
intervals of both differences include zero ([c200](v2-2026-12/stats-c200-raw.json),
[c2000](v2-2026-12/stats-c2000-raw.json)). So the two first places alone justify no
recommendation. The [journal](../JOURNAL.md#before-and-after-the-parser-fix) also
records changes in how the models were called, and differences from run to run. How much
the parser alone contributed remains open.

## How the cases were chosen

The study went through the subject lines of all 154 commits that were reachable
locally in the state named above. For changes to the input, the model call, the evaluation and the
recommendation, the evidence came from commit messages, selected diffs, tests, the
journal and archived data. The table groups related changes by the cause of the error.
It includes risks that were noticed before anything was published. Installation, usage and
layout are left out. The number of cases does not allow an estimate of how frequent such
errors are.

**Measurement** means a recalculation on archived data. **Run** means a real run
described in the project. **Finding** means a documented finding from code, a test or a
review, without damage to published results shown here. **Expert question** needs a
judgement about the task itself. The checks in the last column are proposals for a
reusable set of tests. The commit documents the occasion.

| Step | Evidence | What went wrong | Targeted check |
|---|---|---|---|
| Sample | Finding `08a7483` | With fewer documents requested than there are genres, the selection could run forever. | Two groups, one example requested. The selection must end and return exactly one ID. |
| Input | Measurement `27b9c43` | A part of a word disappeared while the number of tokens stayed the same. | Follow an example with a line break, checked independently of the import function, into the request to the model. |
| Mapping of units | Finding `2727559` | With several annotations per word, each unit needs its own form. | Check two units of one word in the expected order. A swap must be noticed. |
| Reference | Expert question `f485e33` | The mapping gives VEX also where the guideline in the prompt wants VRB. | Compare borderline cases decided by experts, and report the effect of disputed cases separately. |
| Subset | Finding `62f7fa6` | A complete answer file failed when single documents were selected. | Treat selected IDs, known IDs that were not selected, and unknown IDs separately. |
| Transport | Finding `78c806a` | A Windows wrapper could cut instructions of several lines. | A local test program returns the arguments and the stdin it received. Compare beginning, end and line breaks. |
| Identity of the model | Finding `0afa757`, [issue 1](https://github.com/DigitalHumanitiesCraft/mhd-pos-tagging-benchmark/issues/1) | An alias alone leaves open which version was used. | Store the requested and the reported ID separately. Mark a change or a missing value. |
| Cache | Finding `08a7483`, `ae18d71`, `53b9670` | The temperature, the way of calling or a change of the text with the same length could be ignored. | Change one parameter at a time. An old answer may return only for the unchanged control case. |
| Resuming | Finding `fc577d1` | After a return to an earlier version of the text the run time was missing. Zero seconds favoured a model. | Text A, B, A again. The original time must belong to A. An unknown time must give no advantage in speed. |
| Length of the answer | Run `fbe49f0` | 20 words got 19 tags, also when asked again. | Insert a gap. After a split, both halves must cover exactly the original IDs. Report the changed context. |
| Form of the answer | Finding `64f1b58` | Valid JSON of the wrong type ended the run. | Return a list, null and a wrong field type before a valid answer. Check the error state and the retries. |
| Usage data | Finding `1252271` | Unreadable metadata could discard a valid answer. | Keep valid data with a broken usage field, and report the gap in the costs. |
| Denominator | Finding `6291d56` | A document without any scored pair counted as evaluated. | Add an empty document. The number of evaluated documents and the accuracy must stay the same. |
| Paired comparisons | Finding `b7fd5e4`, `27464a8` | The number was right also with a duplicate pair or a wrong pair in place of a missing one. | Compare planned and observed pairs as sets, and count duplicates as well. |
| Statistics | Finding `ed06a4d` | Above 20 documents an exact test ended the whole evaluation. | With 20 and 21 documents, check which tests are available. Skipped values must appear as missing. |
| Uncertainty | Finding `9fb9c4e` | With one sentence per text the resampling always drew the same sentence. The method reported practical equality. | Check whether the design of the sample allows variation at all. If not, the verdict stays open. |
| Recommendation | Finding `805e461`, `a246c3e` | The JSON held a suggestion although the result was undecided or there was only one model. | No comparison, too little evidence, a tie and a clear advantage as separate test cases. Text and JSON must express the same decision. |
| Display | Finding `c13c99f` | A caption gave the errors to the wrong model. | Follow two deliberately different error counts into the row of the table that is shown. |

### A gap found by this study

[holm_all_pairs.py](../../scripts/holm_all_pairs.py) noticed duplicate pairs and a
wrong total. With the runs A, B and C it still accepted AB, AC, AA and also AB, AC, BX.
BC is missing in both. Since `27464a8` the script builds the expected set from the
names of the runs and names every pair that is wrong or missing. For planned partial
comparisons the expected set has to come from the plan of the study.

The four archived files `v2-2026-12/stats-*.json` each hold the complete set (28 of 28
pairs twice and 10 of 10 twice). The two older files in `2026-12-18/` each hold 42
different pairs of 66 possible ones. That alone is no error, because this evaluation
groups the comparisons by configuration.

## What can be reused

This assessment rests on the documentation of the two frameworks. A practical
comparison with installed versions has not been done. A configurable check counts as
protection only when a faulty test case really triggers it.

| Task | Promptfoo | Inspect AI | What the project has to supply |
|---|---|---|---|
| References, formats, matches | [Assertions](https://www.promptfoo.dev/docs/configuration/expected-outputs/) for equality, JSON and own functions | [Scorers](https://inspect.aisi.org.uk/scorers.html) compare outputs with target values | A mapping that is right in the field, and rules for missing answers |
| Controls before the run | The [eval skill](https://www.promptfoo.dev/docs/integrations/agent-skill/) asks for positive and negative controls | [Datasets](https://inspect.aisi.org.uk/datasets.html) carry IDs, target values and typed metadata | Independently checked examples from the source data to the input that is really sent |
| Reuse of answers | The [cache](https://www.promptfoo.dev/docs/configuration/caching/) takes the request and the provider configuration into account | The [cache](https://inspect.aisi.org.uk/caching.html) takes the model, the messages and the generation parameters into account, among others | Evidence which external CLI settings and actual model versions are covered |
| Decision | The [export](https://www.promptfoo.dev/docs/configuration/outputs/) gives results for checking | [Scoring](https://inspect.aisi.org.uk/scorers.html) allows own aggregated metrics | Planned comparisons, a suitable sampling unit and the same recommendation in every output |

## The smallest useful experiment

A set of tests with fixed answers is enough to begin with. The coding agent sets up the
concrete task. An expert confirms the expected inputs and outputs for a few examples.
The check must not derive its expectations from the parser that it checks.

1. One run without errors serves as the control. Then the test changes exactly one
   thing, for example a part of a word, an ID, a cache parameter or a pair.
2. Both frameworks get the same cases. For each case the experiment records whether the
   default configuration, a documented setting or only own code finds the error. A
   crash of any kind does not count as a correct diagnosis.
3. The report states separately which data was checked, which cases are missing and
   whether the evidence supports a recommendation. Without a gold standard the
   judgements come from blind comparisons by people. The assignment of answers, their
   order and abstentions stay open to checking. How good the judgement is in the field
   cannot be derived from that alone.

Only the gaps that remain in both frameworks justify a library of its own. Two checks
come first: the input that is really sent, and the match between evidence and
recommendation. Both can be tested without paid model calls.

## Recalculating the rankings

Python 3.10 or later, started in the root of the repository with assertions switched on.
The example reads the versioned files and checks the assignment per document. It also
checks the old and new numbers of correct tags against the archived delta files.

```python
import csv, json
from collections import defaultdict
from itertools import combinations
from pathlib import Path

gold = defaultdict(list)
with open("benchmark/v1/tokens.tsv", encoding="utf-8", newline="") as f:
    for t in csv.DictReader(f, delimiter="\t"):
        if t["pos_mhdbdb"]:
            gold[t["document_id"]].append((t["pos_mhdbdb"], t["form_v1"] != t["form"]))
print(len(gold), sum(map(len, gold.values())), sum(c for doc in gold.values() for _, c in doc))
scores = {}
for path in sorted(Path("runs/paper-2026-12").glob("*/predictions.jsonl")):
    rows = [json.loads(s) for s in path.read_text("utf-8").splitlines() if s.strip()]
    pred = {r["document_id"]: r["predictions"] for r in rows}
    assert len(rows) == len(pred) and pred.keys() == gold.keys()
    hits = [cut for d in gold for (tag, cut), p in zip(gold[d], pred[d], strict=True) if tag == p]
    scores[path.parent.name] = (len(hits), hits.count(False))
pairs = list(combinations(scores, 2))
print(len(scores), len(pairs))
for i in (0, 1):
    best = max(v[i] for v in scores.values())
    print(best, [k for k, v in scores.items() if v[i] == best])
for a, b in pairs:
    x, y = scores[a]
    u, v = scores[b]
    if (x-u)*(y-v) < 0:
        print(a, b, x-u, y-v)

for size in ("c200", "c2000"):
    delta = Path("docs/analysis/v2-2026-12") / f"delta-parser-{size}.json"
    matches = []
    for r in json.loads(delta.read_text("utf-8"))["pairs"]:
        p = Path("runs/v2-2026-12") / size / r["after"] / "predictions.jsonl"
        rows = [json.loads(s) for s in p.read_text("utf-8").splitlines() if s.strip()]
        pred = {e["document_id"]: e["predictions"] for e in rows}
        assert len(rows) == len(pred) and pred.keys() == gold.keys()
        now = sum(tag == v for d in gold for (tag, _), v in zip(gold[d], pred[d], strict=True))
        old = scores[r["before"]][0]
        assert (old, now) == (r["all"]["before_correct"], r["all"]["after_correct"])
        matches.append((old, now, r["after"]))
    print(size, sorted(matches, reverse=True))
    print(sum((a-c)*(b-d) < 0 for (a,b,_),(c,d,_) in combinations(matches, 2)))
```
