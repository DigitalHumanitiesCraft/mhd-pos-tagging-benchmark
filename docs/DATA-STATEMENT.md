# Data statement for `benchmark/v1`

What the test set contains, where it comes from, and what it cannot show.

## Source

The eight texts are excerpts from the Referenzkorpus Mittelhochdeutsch (ReM),
version 2.1, licensed under
[CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/):

> Roussel, Adam; Klein, Thomas; Dipper, Stefanie; Wegera, Klaus-Peter;
> Wich-Reif, Claudia (2024). Referenzkorpus Mittelhochdeutsch (1050–1350),
> Version 2.1, https://www.linguistics.ruhr-uni-bochum.de/rem/.
> ISLRN 937-948-254-174-0.

Every word in ReM has a lemma, a part of speech in the HiTS tagset and
morphology. Software proposed them, people checked them. The benchmark uses the lemma and the part of speech.

## What was changed

- Eight of the 406 documents were taken out, each with all its tokens.
- Kept from the annotation are the forms, the lemma, both part-of-speech fields
  and the sentence marks. Left out are the normalised form, the morphology
  (`infl`, `inflClass`), further lemma fields and some header fields. Whoever
  needs them finds them in ReM under the same document and token IDs.
- A field `pos_mhdbdb` was added: the HiTS tag mapped to the tagset of the
  Mittelhochdeutsche Begriffsdatenbank (MHDBDB). The mapping is in
  `src/mhd_pos_benchmark/mapping/`, its reasons in
  [TAGSET-MAPPING.md](TAGSET-MAPPING.md).
- A word that the manuscript breaks at a line end is stored as one form. The
  form that earlier runs received, cut off at the line end, is kept beside it
  ([CORA-XML-FORMAT.md](CORA-XML-FORMAT.md)).

The excerpts stay under CC BY-SA 4.0. Whoever passes them on names ReM and
keeps that license.

## The texts

Language area and time as given in the ReM headers. `12,2` is the second half of the
12th century.

| ReM | Title | Kind of text | Prose or verse | Language area | Time |
|---|---|---|---|---|---|
| M033 | Bamberger Blutsegen | Segen | PV | ostfränkisch | 12,2 |
| M174 | Predigtfragmente | Predigt | P | bairisch | 12,2 |
| M040 | Brieger Psalmenfragmente | Psalmenübersetzung | P | bairisch (?) | 12,1 |
| M255 | Pierpont Morgan-Bildbeischriften | Gebet | P | bairisch, niederdeutsch/mittelfränkisch | 13,1 |
| M226 | Pfaffe Lambrecht: Tobias | Bibeldichtung | V | not given | 13,1 |
| M021 | Auslegung des Vaterunser | Reimtheologie | V | bairisch | 12,2 |
| M114 | Idsteiner Sprüche der Väter | religiöse Unterweisung | V | rheinfränkisch | 13,1-13,2 |
| M121S | Kaiserchronik A (Fragment S) | Legenden- und Geschichtsdichtung | V | bairisch | 13,1 |

Token counts per document are in `benchmark/v1/VERSION.json`: 8,741 in all,
7,531 of them scored. The other 1,210 are:

- 921 punctuation marks (`$_`)
- 133 tokens without a tag in ReM (`--`), for example gaps in the manuscript
- 81 foreign words, mostly Latin (`FM`)
- 75 conjunctions such as `ſo` and `alſe` with the open HiTS tag `KO*`. They
  could be `SCNJ`, `CCNJ` or `ADV` depending on the sentence. Leaving them out is
  a decision of this benchmark ([TAGSET-MAPPING.md](TAGSET-MAPPING.md)).

## What the test set cannot show

- **It is not a designed sample.** The eight are what one run completed out of
  ten sampled documents in March 2026. The two longest dropped out.
- **It leans to one kind of text.** ReM lists religion as a topic for all eight.
  There is no courtly epic, no charter and no legal text, and nothing after the
  13th century.
- **The models may know the texts.** ReM and the editions behind it are public.
  Whether a model saw them in training cannot be checked from here.
- **One part of the gold is disputed.** ReM tags every form of *haben*, *sîn*
  and *wërden* as auxiliary (`VA*`, 310 scored tokens). The MHDBDB guideline
  reserves the auxiliary tag for forms with a past participle. `compare --stats
  --gold va-excluded` scores without these tokens.
- **Three MHDBDB tags never occur**, because the mapping gives them no HiTS
  source: `CNJ`, `IPA` and `DIG`.

## Contact

Errors in the mapping or the extract: open an
[issue](https://github.com/DigitalHumanitiesCraft/mhd-pos-tagging-benchmark/issues).
Errors in the annotation itself belong to the ReM team.
