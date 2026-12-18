# CORA-XML Format Reference (ReM v2.1)

Reference for parsing ReM (Referenzkorpus Mittelhochdeutsch) CORA-XML files.

**Source:** https://www.linguistics.rub.de/rem/access/index.html
**Citation:** Roussel, Adam; Klein, Thomas; Dipper, Stefanie; Wegera, Klaus-Peter; Wich-Reif, Claudia (2024). Referenzkorpus Mittelhochdeutsch (1050–1350), Version 2.1. ISLRN 937-948-254-174-0.
**License:** CC BY-SA 4.0

## File Structure

```xml
<?xml version='1.0' encoding='UTF-8'?>
<!DOCTYPE text SYSTEM "cora-xml.dtd">
<text id="M321">
  <header>
    <title>Nibelungenlied</title>
    <abbr_ddd>Nib</abbr_ddd>
    <abbr_mwb>NibC</abbr_mwb>
    <topic>Poesie</topic>
    <text-type>Heldenepik</text-type>
    <genre>V</genre>                        <!-- V=Vers, P=Prosa -->
    <edition>Ursula Hennig (Hg.), ...</edition>
    <language-area>westbairisch-ostalemannisch</language-area>
    <date>ca. 1180-1210</date>
    <text-author>-</text-author>
    <annotation_by>Wiebke Wolf (Bonn)</annotation_by>
    <!-- ... more metadata fields ... -->
  </header>
  <layoutinfo>...</layoutinfo>
  <shifttags>...</shifttags>

  <!-- Tokens and comments in document order -->
  <token id="t1" trans="auentiure" type="token">...</token>
  <comment type="K">/R</comment>
  <token id="t2" trans="von" type="token">...</token>
  ...
</text>
```

## Token Structure

### Simple Token (one word)

```xml
<token id="t1" trans="auentiure" type="token">
  <tok_dipl id="t1_d1" trans="auentiure" utf="auentiure"/>
  <tok_anno id="t1_m1" ascii="auentiure" trans="auentiure" utf="auentiure">
    <norm tag="âventiure"/>
    <lemma tag="âventiure"/>
    <lemma_gen tag="âventiure"/>
    <lemma_idmwb tag="10086000"/>
    <pos tag="NA"/>                   <!-- Instance-level POS (fine-grained) -->
    <pos_gen tag="NA"/>               <!-- Generalized POS (coarser) -->
    <infl tag="Nom.Sg"/>
    <inflClass tag="*.Fem"/>
    <inflClass_gen tag="*.Fem"/>
  </tok_anno>
</token>
```

### Multi-Mod Token (clitic/split)

When a written form contains multiple words (e.g., "inalten" = "in" + "alten"):

```xml
<token id="t10" trans="inalten" type="token">
  <tok_dipl id="t10_d1" trans="inalten" utf="inalten"/>
  <tok_anno id="t10_m1" ascii="in" trans="in|" utf="in">
    <norm tag="in"/>
    <token_type tag="MS1"/>           <!-- Morphological Split, part 1 -->
    <lemma tag="in"/>
    <pos tag="APPR"/>
    <pos_gen tag="AP"/>
  </tok_anno>
  <tok_anno id="t10_m2" ascii="alten" trans="|alten" utf="alten">
    <norm tag="alten"/>
    <token_type tag="MS2"/>           <!-- Morphological Split, part 2 -->
    <lemma tag="alt"/>
    <pos tag="ADJA"/>
    <pos_gen tag="ADJ"/>
  </tok_anno>
</token>
```

**Each `<tok_anno>` with a `<pos>` child = one benchmark token.**

## Key Elements

| Element | Description | Use for Benchmark |
|---------|-------------|-------------------|
| `<tok_dipl>` | Diplomatic transcription (as in manuscript), one per manuscript line the word touches | **The form sent to taggers.** All parts of a `<token>` are joined, see [Words broken across a line](#words-broken-across-a-line) |
| `<tok_anno>` | Annotatable unit (modernized) | **Primary — POS tags live here** |
| `<pos tag="..."/>` | Instance-level POS (fine-grained, e.g., DDART, ADJA, VVFIN) | **Use this** |
| `<pos_gen tag="..."/>` | Generalized POS (coarser, e.g., DD, ADJ, VV) | Secondary reference |
| `<norm tag="..."/>` | Normalized form | Useful for alignment |
| `<lemma tag="..."/>` | Lemma | Useful for analysis |
| `<lemma_gen tag="..."/>` | Generalized lemma | Secondary |
| `<lemma_idmwb tag="..."/>` | MWB lemma ID | Cross-reference |
| `<infl tag="..."/>` | Inflection (case, number, etc.) | Future use |
| `<token_type tag="..."/>` | MS1/MS2 for morphological splits | Detect multi-mod tokens |

## Words broken across a line

A word that the manuscript breaks at a line end is one `<token>` with several `<tok_dipl>` (2 to 8 parts). Across all 406 files, 64,831 `<token>` elements have more than one. In the 8 pinned documents (`M033,M174,M040,M255,M226,M021,M114,M121S`) there are 271, with 278 seams between parts.

**Joining.** `form_diplomatic` is the concatenation of the `utf` values of all `<tok_dipl>` of the `<token>`, in document order, without a separator. The raw parts stay available as `Token.dipl_parts`. For multi-mod tokens (several `<tok_anno>`) nothing changes: the modernized form of each sub-token is sent.

**The line break mark `⸗` (U+2E17).** It is the manuscript's hyphen at a line end. The parser removes it when it is the last character of a non-final part, that is, exactly at the seam. Reasons:

- It only says that the manuscript splits the word there. It is not part of the word.
- Most split words do not carry one. Of 63,016 seams whose preceding part ends in a letter or in `⸗`, 48,691 (77 %) end in a letter and 14,325 in `⸗`. Keeping the mark would give the same word two forms depending on where the line happened to fall.
- Inside the 8 pinned documents `⸗` occurs 17 times at a seam and never inside a single part.

A `⸗` anywhere else stays as it is (inside a part, or at the end of the last part). Editorial brackets and combining characters are not touched, they were already part of unbroken forms. `<tok_anno utf>` also holds the joined word, but without editorial brackets and with `⸗`, so it is not used for the diplomatic form.

**Effect.** Until 2026-12-18 only the first part was sent (`heili` for `heiligo`, `be⸗` for `be⸗[uan]gen`): 235 of 7,531 evaluable tokens in the pinned documents. That input is `INPUT_FORM_VERSION = "1"`, the joined word is version 2. The version is part of the cache config hash, so a run under version 2 never replays version 1 predictions. `scripts/truncated_forms.py` reports both counts. Over the whole corpus 57,771 of 2,122,630 evaluable tokens get another form.

## Metadata Fields (in `<header>`)

| Field | Example | Use |
|-------|---------|-----|
| `<title>` | Nibelungenlied | Text identification |
| `<abbr_ddd>` | Nib | ReM sigle |
| `<genre>` | V (Vers), P (Prosa) | Genre stratification |
| `<text-type>` | Heldenepik | Subgenre |
| `<edition>` | Ursula Hennig (Hg.), ... | Edition matching with MHDBDB |
| `<language-area>` | westbairisch-ostalemannisch | Dialect analysis |
| `<date>` | ca. 1180-1210 | Dating |
| `<annotation_by>` | Wiebke Wolf (Bonn) | Annotator provenance |

## POS Tag Suffix System

HiTS tags use functional suffixes (A/S/D/N/ART) on determiners, cardinals, and pronominal adverbs. See [HITS-TAGSET.md](HITS-TAGSET.md) for the full inventory and [TAGSET-MAPPING.md](TAGSET-MAPPING.md) for how suffixes map to MHDBDB tags.

## Important Notes

1. **Element names differ from CORA-XML docs:** Actual files use `tok_anno` (not `mod`) and `tok_dipl` (not `dipl`)
2. **Two POS layers:** `<pos>` is instance-level (fine: DDART, APPR, ADJA), `<pos_gen>` is generalized (coarse: DD, AP, ADJ). **Use `<pos>` for evaluation.**
3. **`<comment>` elements** between tokens are structural markers (e.g., `/R` for line breaks). Skip them.
4. **Entity encoding:** `&lt;` `&gt;` in `trans` attributes (e.g., `Nib&lt;e&gt;lungen`). The `utf` attribute has the decoded form.
5. **406 parseable files** in ReM v2.1 CORA-XML corpus (407 in directory).
6. **`$_` is the dominant punctuation tag** (286k occurrences). The HiTS-documented variants `$.`, `$,`, `$(` etc. do not appear in ReM v2.1.
7. **`--` means untagged** (122k tokens). These have no POS annotation and are excluded from evaluation.
8. **`KO*` / `AVD-KO*`** — asterisk marks ambiguous annotation (22k + 500 tokens). Resolution strategy TBD.
