# Your own gold standard

A gold standard is a text in which every word already has the right tag. The
benchmark lets each model tag the bare words and counts how often it agrees. The
eight texts in this repository are religious texts of the twelfth and thirteenth
centuries. If yours are charters, romances or late manuscripts, a gold standard
that looks like them tells you more.

```bash
uv run mhd-bench try --gold my-gold.xlsx
```

## Do you need one?

There are two ways to check the models on your own texts.

| | Decide the doubtful words | Own gold standard |
|---|---|---|
| What you do | You tag your text with two models and choose the right tag where they differ | You give every word of some passages its tag, before you look at any model |
| Work | In our test two good models differed on 1 to 4 of 100 words | 1,000 words or more, unless you find a text that is tagged already |
| You learn | which of the two is right more often where they differ | how accurate each model is, and which tags it confuses |
| You miss | every error that both models make. In our runs the list held only about one in five of all errors | nothing on the passages you tagged |
| Next model | you start again | you run one command |

Decide the doubtful words if you want a better table of one text. Build a gold
standard if you have many similar texts, want to report an accuracy, use your own
tags, or expect to test new models later.

## First look for a text that is tagged already

| Corpus | Language | How the tags were made | License |
|---|---|---|---|
| [ReM 2.1](https://linguistics.rub.de/rem/access/index.html) | Middle High German, 1050 to 1350, 406 texts | software proposed the tags, people checked them | CC BY-SA 4.0 |
| [ReN 1.1](https://doi.org/10.25592/uhhfdm.9195) | Middle Low German and Low Rhenish, 1200 to 1650, 161 tagged texts | software proposed the tags, as a rule two people corrected them one after the other | CC BY 4.0 |
| [ReF 1.0.2](https://doi.org/10.5281/zenodo.5793616) | Early New High German, 1350 to 1650 | partly checked. Each word carries `annoType="manual"` or `"auto"`. Use only passages marked `manual` | CC BY-SA 4.0 |

**ReM is the easiest choice**, because the benchmark reads its files directly. The
[list of texts](https://linguistics.rub.de/rem/corpus/texts.html) can be sorted by
type, dialect and date. Choose texts that are close to yours, download the corpus
in the format CorA-XML, unpack it and name the texts:

```bash
uv run mhd-bench try --gold path/to/cora-xml --documents M121S,M226
```

The final check is missing for 32 of the 406 texts. Their files say so in the
field `proofreading_by`, with "Die Korrektur ist noch nicht erfolgt." or a dash.
Leave them out.

With ReM, `VRB instead of VEX` will stand at the top of the most common wrong tags.
Most of these are no errors. ReM gives every form of *haben*, *sîn* and *werden*
the auxiliary tag, while the models are told to do so only next to a past
participle. All models lose these points, so the comparison stays fair, but the
accuracy is lower than it would be with your own tags.

ReN and ReF use other tags or another structure. Turn the passages you need into
the table described below and write a tag list for them.

The Mittelhochdeutsche Begriffsdatenbank is not a gold standard for parts of
speech: many of its words still carry two or more possible tags.

## Build one yourself

**The table.** An Excel file or a tab-separated text file with these columns:

| Column | Content |
|---|---|
| `word` | one word per row, in the order of the text, as it stands in your transcription. Punctuation may have its own row |
| `tag` | the right tag. Leave it empty for punctuation, Latin and words you cannot decide. The model still sees them, they are not counted |
| `text` | optional: the name of the text, if the table holds several |
| `sentence` | optional: the number of the sentence |

**How many words.** With 300 words, an accuracy of 93 % is known only to about 3
points in either direction, with 1,000 words to about 1.6, with 3,000 to about
0.9. Good models are often less than one point apart. Around 1,000 words show you
whether a model is clearly worse. They will not settle the order of the best.

**Which words.** Take passages of 100 to 200 words from different places and
different texts, not the first pages of one. Choose them before you know how a
model does on them.

**Which tags.** Without further settings the 16 tags of the benchmark
([MHDBDB-TAGSET.md](../MHDBDB-TAGSET.md)). For other tags write a file with one tag
per line, a tab and a short explanation, and add `--tags my-tags.txt`. The models
read this explanation, so write it as you would for a student assistant.

**How to tag.**

1. Write down your rule for each difficult case the first time you meet it, for
   example *haben* as full verb or auxiliary, participles used as adjectives, or
   *daz*.
2. Tag before you look at what a model says. If you correct the output of a model,
   you will overlook its errors, and it will score too well.
3. Let a second person tag 200 words without seeing your tags. Where the two of
   you differ, the rule is unclear or the text is. No model can be expected to
   agree with you more often than you agree with each other.

## What the result says

It holds for the passages you tagged and for texts like them. With fewer than
1,000 counted words the tool recommends a model only if the others are clearly
behind.

The range behind each accuracy is calculated over sentences. Without the column
`sentence` the tool cuts the text at the marks . ! ? ; : and cuts a stretch of more
than 40 words without a mark into groups of 20 words. With fewer than 20 sentences
it gives no range and recommends nothing.

If you publish a number, name the model, the date, the number of words
and the tag list, and publish the table if you may.

The answers of the models and a file `summary.json` with all numbers are in a
folder `tested` next to your gold standard. If you correct a tag, run the command
again: it counts anew and asks no model.
