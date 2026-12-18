"""How much of the VEX error is a guideline conflict rather than a tagging error?

ReM tags the lexeme: every form of haben, sîn/wësen and wërden is VA*, whatever
it does in the sentence. The mapping sends all VA* to VEX. MHDBDB, and the
prompt given to the models, tag by function: VEX only with a past participle
(hât gesehen, ist komen, wirt geslagen), VRB for the copula and the full verb
(ist guot, hân ein hûs). So a model that follows its instructions is counted
wrong on every copula.

ReM does not annotate the function, so this module approximates it from what
ReM does annotate: participles and sentence boundaries. That is a heuristic,
not gold. It therefore reports a range over four readings instead of one
"adjusted" number:

- va-excluded: all VA* tokens dropped. Assumes nothing.
- rule-a:      each past participle claims the nearest VA* of its sentence.
- rule-b:      a VA* is an auxiliary if its sentence has any past participle.
- upper-bound: every VA* tagged VRB by the model is credited (the reading that
               is most favourable to the model).

Hand labels, once they exist, replace the heuristic (`manual`).
"""

from __future__ import annotations

import csv
import re
from collections import Counter, defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from mhd_pos_benchmark.data.corpus import Document, Token
from mhd_pos_benchmark.evaluation.comparator import AlignedPair, AlignmentResult
from mhd_pos_benchmark.evaluation.metrics import compute_metrics

PAST_PARTICIPLES = frozenset({"VVPP", "VAPP", "VMPP"})
INFINITIVES = frozenset({"VVINF", "VAINF", "VMINF"})
_PARTICIPLE_LEXEME = re.compile(r"^V.PP$")

AUX, LEXICAL, OPEN = "VEX", "VRB", "open"
LABELS = (AUX, LEXICAL, OPEN)
VARIANTS = ("raw", "va-excluded", "rule-a", "rule-b", "upper-bound")


def is_va(token: Token) -> bool:
    return token.pos_hits.startswith("VA")


def _nearest_va(tokens: Sequence[Token], i: int) -> int | None:
    """Index of the VA* that token i attaches to: same sentence, nearest by
    token distance, a VA* of the same clause preferred, never itself. On equal
    distance the one to the left wins, so the result is deterministic."""
    me = tokens[i]
    candidates = [
        j for j, t in enumerate(tokens)
        if j != i and is_va(t) and t.sentence == me.sentence
    ]
    if not candidates:
        return None
    same_clause = [j for j in candidates if tokens[j].clause == me.clause]
    pool = same_clause or candidates
    return min(pool, key=lambda j: (abs(j - i), j))


@dataclass(frozen=True)
class VaClass:
    document_id: str
    token_id: str
    rule_a: str
    rule_b: str


def classify_document(doc: Document) -> list[VaClass]:
    """Classify every VA* token of a document under both rules.

    `open` marks constructions where the guideline itself has to decide and
    this module must not: a participle used as predicative adjective (ADJD or
    ADJN whose lexeme is a past participle: stative passive or copula?), a
    present participle (VVPS), and wërden with an infinitive in its clause.
    """
    tokens = doc.tokens
    claimed_by_pp: set[int] = set()
    claimed_open: set[int] = set()
    sentences_with_pp: dict[int, list[int]] = defaultdict(list)
    for i, t in enumerate(tokens):
        if t.pos_hits in PAST_PARTICIPLES:
            sentences_with_pp[t.sentence].append(i)
            j = _nearest_va(tokens, i)
            if j is not None:
                claimed_by_pp.add(j)
        elif t.pos_hits == "VVPS" or (
            t.pos_hits in ("ADJD", "ADJN")
            and t.pos_gen is not None
            and _PARTICIPLE_LEXEME.match(t.pos_gen)
        ):
            j = _nearest_va(tokens, i)
            if j is not None:
                claimed_open.add(j)
    for i, t in enumerate(tokens):
        if is_va(t) and (t.lemma or "").startswith("wërden") and any(
            u.pos_hits in INFINITIVES and u.clause == t.clause and k != i
            for k, u in enumerate(tokens)
        ):
            claimed_open.add(i)

    classes = []
    for i, t in enumerate(tokens):
        if not is_va(t) or not t.is_mappable:
            continue
        fallback = OPEN if i in claimed_open else LEXICAL
        rule_a = AUX if i in claimed_by_pp else fallback
        other_pp = [k for k in sentences_with_pp.get(t.sentence, []) if k != i]
        rule_b = AUX if other_pp else fallback
        classes.append(VaClass(doc.id, t.id, rule_a, rule_b))
    return classes


def read_manual_labels(path: Path) -> dict[tuple[str, str], str]:
    """Read hand labels: CSV with columns document_id, token_id, label."""
    labels: dict[tuple[str, str], str] = {}
    with open(path, encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        missing = {"document_id", "token_id", "label"} - set(reader.fieldnames or [])
        if missing:
            raise ValueError(f"{path.name}: missing column(s) {', '.join(sorted(missing))}")
        for line, row in enumerate(reader, start=2):
            label = (row["label"] or "").strip()
            if label not in LABELS:
                raise ValueError(
                    f"{path.name} line {line}: label {label!r}, expected one of {', '.join(LABELS)}"
                )
            key = (row["document_id"].strip(), row["token_id"].strip())
            if key in labels:
                raise ValueError(f"{path.name} line {line}: duplicate token {key[0]} {key[1]}")
            labels[key] = label
    return labels


def _rescore(
    alignments: Sequence[AlignmentResult],
    va_keys: set[tuple[str, str]],
    variant: str,
    labels: dict[tuple[str, str], str] | None,
) -> list[AlignmentResult]:
    """Alignments as they count under one reading of the VA* tokens."""
    out = []
    for alignment in alignments:
        pairs = []
        for pair in alignment.pairs:
            key = (alignment.document_id, pair.token_id)
            if key not in va_keys or variant == "raw":
                pairs.append(pair)
            elif variant == "va-excluded":
                continue
            elif variant == "upper-bound":
                gold = LEXICAL if pair.predicted == LEXICAL else pair.gold
                pairs.append(AlignedPair(pair.token_id, pair.form, pair.form_diplomatic,
                                         gold, pair.predicted))
            else:
                assert labels is not None
                label = labels[key]
                if label == OPEN:
                    continue
                pairs.append(AlignedPair(pair.token_id, pair.form, pair.form_diplomatic,
                                         label, pair.predicted))
        out.append(AlignmentResult(alignment.document_id, pairs,
                                   alignment.total_tokens, alignment.excluded_tokens))
    return out


def _f1(result, tag: str) -> float | None:
    return next((tm.f1 for tm in result.per_tag if tm.tag == tag), None)


def audit(
    documents: Sequence[Document],
    alignments_by_run: dict[str, Sequence[AlignmentResult]],
    manual: dict[tuple[str, str], str] | None = None,
) -> dict:
    """Class counts and, per run, accuracy under every reading."""
    classes = [c for doc in documents for c in classify_document(doc)]
    va_keys = {(c.document_id, c.token_id) for c in classes}
    label_sets: dict[str, dict[tuple[str, str], str]] = {
        "rule-a": {(c.document_id, c.token_id): c.rule_a for c in classes},
        "rule-b": {(c.document_id, c.token_id): c.rule_b for c in classes},
    }
    variants = list(VARIANTS)
    if manual is not None:
        unknown = sorted(set(manual) - va_keys)
        if unknown:
            raise ValueError(
                f"manual labels name {len(unknown)} token(s) that are not VA* in these "
                f"documents, first: {unknown[0][0]} {unknown[0][1]}"
            )
        unlabelled = sorted(va_keys - set(manual))
        if unlabelled:
            raise ValueError(
                f"manual labels cover {len(manual)} of {len(va_keys)} VA* tokens, "
                f"first missing: {unlabelled[0][0]} {unlabelled[0][1]}"
            )
        label_sets["manual"] = dict(manual)
        variants.append("manual")

    runs = []
    for name, alignments in alignments_by_run.items():
        covered = {(a.document_id, p.token_id) for a in alignments for p in a.pairs}
        if not va_keys <= covered:
            raise ValueError(f"{name}: run lacks {len(va_keys - covered)} of the VA* tokens")
        predicted = Counter()
        by_class_a = Counter()
        for a in alignments:
            for p in a.pairs:
                key = (a.document_id, p.token_id)
                if key in va_keys:
                    predicted[p.predicted] += 1
                    if p.predicted == LEXICAL:
                        by_class_a[label_sets["rule-a"][key]] += 1
        row = {
            "name": name,
            "va_predicted": dict(sorted(predicted.items(), key=lambda kv: (-kv[1], kv[0]))),
            # The run tagged these VA* tokens VRB; split by what rule A says they are.
            "vex_to_vrb": {
                "total": predicted[LEXICAL],
                "on_lexical": by_class_a[LEXICAL],   # guideline conflict: model follows MHDBDB
                "on_auxiliary": by_class_a[AUX],     # tagging error under either guideline
                "on_open": by_class_a[OPEN],
            },
            "variants": {},
        }
        for variant in variants:
            scored = _rescore(alignments, va_keys, variant, label_sets.get(variant))
            result = compute_metrics(scored, name)
            correct = sum(p.gold == p.predicted for a in scored for p in a.pairs)
            row["variants"][variant] = {
                "correct": correct,
                "tokens": result.evaluated_tokens,
                "accuracy": result.accuracy,
                "macro_f1": result.macro_f1,
                "vex_f1": _f1(result, AUX),
                "vrb_f1": _f1(result, LEXICAL),
            }
        runs.append(row)

    return {
        "va_tokens": len(classes),
        "classes": {
            rule: dict(Counter(labels.values()).most_common())
            for rule, labels in label_sets.items()
        },
        "rules_disagree": sum(c.rule_a != c.rule_b for c in classes),
        "variants": variants,
        "runs": runs,
        "token_classes": [
            {"document_id": c.document_id, "token_id": c.token_id,
             "rule_a": c.rule_a, "rule_b": c.rule_b}
            for c in classes
        ],
    }


def write_annotation_sheet(documents: Sequence[Document], path: Path) -> int:
    """Write a blind sheet for hand labelling: one row per VA* token with its
    sentence, no rule classes and no model output. The sheet contains ReM text
    (CC BY-SA 4.0); keep it out of a repository under another licence."""
    rows = 0
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["document_id", "token_id", "form", "lemma", "hits_tag", "sentence", "label"])
        for doc in documents:
            by_sentence: dict[int, list[Token]] = defaultdict(list)
            for t in doc.tokens:
                by_sentence[t.sentence].append(t)
            for t in doc.tokens:
                if not is_va(t) or not t.is_mappable:
                    continue
                context = " ".join(
                    f"[[{u.form_modernized}]]" if u is t else u.form_modernized
                    for u in by_sentence[t.sentence]
                )
                writer.writerow([doc.id, t.id, t.form_modernized, t.lemma or "", t.pos_hits, context, ""])
                rows += 1
    return rows
