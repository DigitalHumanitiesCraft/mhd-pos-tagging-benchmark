"""The logic of `mhd-bench try --gold`: which model tags my own gold standard best?

A gold standard is a text in which every word already has the right tag. It
comes as a table (`word`, `tag`, and optionally `text` and `sentence`) or as a
folder of ReM files (CorA-XML) with the names of the texts to use. Every model
tags the bare words, the answers are scored against the gold tags, and the
result says in plain sentences how accurate each model is.

How this differs from the 8 test texts of `trial.py`, which it reuses:

- Every word of a text is sent. Only the words with a tag count. A punctuation
  mark without a tag is not sent (the same rule as `mhd-bench tag`).
- The gold tags are never part of what identifies a saved answer. A text is
  known by its name and a hash of the words that were sent (`wordlist.py`), so
  a changed word means new requests and a changed tag only a new scoring. The
  folder of the results carries a hash of the tag list and the prompts, so
  answers made with another tag list are never used.
- The sentences exist only for the statistics (the interval is calculated over
  whole sentences). They come from the column `sentence`, else from the
  punctuation marks, else the words are cut into groups. A long stretch without
  a mark is cut into groups too: transcriptions often have few marks, and one
  huge "sentence" would give an interval without any width.
- If a text has fewer than 10 counted sentences, the sentences of all texts are
  resampled as one pool, for the same reason.
- Under 1,000 counted words the verdict says only "clearly behind". Everything
  else means that there is too little text for a recommendation. Under 20
  counted sentences there is no interval and no verdict at all.

Nothing here prints by itself: the functions return lines or data.
"""

from __future__ import annotations

import difflib
import hashlib
import re
import unicodedata
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from mhd_pos_benchmark import trial
from mhd_pos_benchmark.adapters.prompt_template import DEFAULT_TAGSET, TagSet
from mhd_pos_benchmark.data.corpus import INPUT_FORM_VERSION, Document, Token
from mhd_pos_benchmark.data.plain_text import WORD_SYMBOLS, split_edges
from mhd_pos_benchmark.evaluation.comparator import AlignedPair, AlignmentResult
from mhd_pos_benchmark.evaluation.stats_report import (
    analyse,
    build_frame,
    correctness,
    tag_pairs,
)
from mhd_pos_benchmark.harness import options_text
from mhd_pos_benchmark.modelspec import ModelSpec
from mhd_pos_benchmark.wordlist import word_documents

TESTED_DIR = "tested"

# A text without a column `sentence` is cut after one of these marks.
SENTENCE_MARKS = ".!?;:\u2026"
SENTENCE_MARKS_SHOWN = ".!?;:"   # the ellipsis counts too, but is not printed
GROUP_WORDS = 20
LONG_STRETCH = 40   # more words than this without a mark are cut into groups

# Below this many counted words the result makes no recommendation.
MIN_WORDS_FOR_ADVICE = 1000
# Below this many counted sentences an interval over sentences means nothing.
MIN_SENTENCES = 20
# A text with fewer counted sentences is not resampled on its own.
MIN_SENTENCES_PER_TEXT = 10

# Size of the 8 test texts in words: the minutes of trial.MINUTES are for this many.
REFERENCE_WORDS = 7531

NOT_ENOUGH = "not enough text to say"

SOURCE_COLUMN = "column"
SOURCE_MARKS = "marks"
SOURCE_GROUPS = "groups"
SOURCE_REM = "rem"

LIMITS = (
    "The result holds for the passages you tagged and for texts like them.",
    "Every model ran once. A second run can score a little differently.",
    "A model can agree with your tags only as well as you would agree with a second "
    "person who tags the same words.",
)

REM_AUXILIARIES = (
    "VRB instead of VEX is mostly no error: ReM gives every form of haben, sîn and werden the "
    "auxiliary tag, the models are told to do so only next to a past participle."
)

PROOFREADING_MISSING = ("", "-", "\u2013", "\u2014")


class GoldError(trial.TrialError):
    """Something in the gold standard the researcher can fix. The message says what and how."""


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------


def _has_letter(text: str) -> bool:
    return any(unicodedata.category(c)[0] == "L" or c in WORD_SYMBOLS for c in text)


def _n(count: int, noun: str) -> str:
    return f"{count:,} {noun}{'' if count == 1 else 's'}"


def _names(names: Sequence[str], shown: int = 3) -> str:
    names = list(names)
    text = ", ".join(names[:shown])
    return text + (f" and {len(names) - shown} more" if len(names) > shown else "")


def _minutes(minutes: tuple[int, int]) -> str:
    """Like trial.format_minutes_range, but a gold standard can be small enough for one minute."""
    if minutes == (1, 1):
        return "1 minute"
    return trial.format_minutes_range(*minutes)


def _safe(name: str) -> str:
    return re.sub(r'[<>:"/\\|?*\s]+', "-", name).strip("-") or "gold"


def ends_sentence(word: str) -> bool:
    """Whether a sentence mark stands at the end of the cell, or the cell is only such a mark."""
    lead, core, trail = split_edges(word)
    edge = trail if core else lead
    return any(ch in SENTENCE_MARKS for ch in edge)


# ---------------------------------------------------------------------------
# The gold standard in memory
# ---------------------------------------------------------------------------


@dataclass
class GoldText:
    """One text. Lists run over the words that are sent, in order."""

    name: str
    words: list[str]
    tags: list[str]             # "" for a word that is sent but not counted
    sentences: list[int]
    where: list[str]            # "row 7" or "text M121S, token e12", for messages
    source: str                 # where the sentences come from, see SOURCE_*
    marks_not_sent: int = 0     # punctuation marks without a tag, left out
    long_cut: bool = False      # a long stretch without a mark was cut into groups

    @property
    def counted(self) -> int:
        return sum(1 for tag in self.tags if tag)

    @property
    def counted_sentences(self) -> int:
        return len({s for s, tag in zip(self.sentences, self.tags, strict=True) if tag})


@dataclass
class GoldSet:
    kind: str                   # "table" or "rem"
    source: Path
    label: str                  # for the lines: the file name, or the folder with its texts
    texts: list[GoldText]       # only texts with at least one tag
    left_out: list[str] = field(default_factory=list)   # texts without any tag
    warnings: list[str] = field(default_factory=list)

    @property
    def words_sent(self) -> int:
        return sum(len(t.words) for t in self.texts)

    @property
    def words_counted(self) -> int:
        return sum(t.counted for t in self.texts)

    @property
    def sentences(self) -> int:
        return sum(t.counted_sentences for t in self.texts)

    @property
    def marks_not_sent(self) -> int:
        return sum(t.marks_not_sent for t in self.texts)

    def sentence_lines(self) -> list[str]:
        """How the sentences for the statistics were made, said once per way."""
        by_source: dict[str, list[str]] = {}
        for t in self.texts:
            by_source.setdefault(t.source, []).append(t.name)
        marks = " ".join(SENTENCE_MARKS_SHOWN)
        said = {
            SOURCE_COLUMN: "taken from the column sentence of your table.",
            SOURCE_MARKS: f"your table has no column sentence, so the text is cut at the marks {marks}.",
            SOURCE_GROUPS: f"no column sentence and none of the marks {marks} found, so the words "
                           f"are cut into groups of {GROUP_WORDS}.",
            SOURCE_REM: "taken from ReM.",
        }
        lines = []
        for source, names in by_source.items():
            if len(by_source) == 1:
                lines.append(f"Sentences: {said[source]}")
            else:
                lines.append(f"Sentences in {_names(names)}: {said[source]}")
        if any(t.long_cut for t in self.texts):
            lines.append(
                f"A stretch of more than {LONG_STRETCH} words without a mark is cut into groups "
                f"of {GROUP_WORDS} words."
            )
        return lines


# ---------------------------------------------------------------------------
# Reading a table
# ---------------------------------------------------------------------------


@dataclass
class _Row:
    number: int
    word: str
    tag: str
    sentence: str

    @property
    def is_sent(self) -> bool:
        """A word with letters, or any row that has a tag. A mark without a tag is not sent."""
        return self.tag != "" or _has_letter(self.word)


def _cut_long(numbers: Sequence[int], rows: Sequence[_Row]) -> list[int]:
    """New numbers in which a sentence of more than LONG_STRETCH sent words is cut into groups."""
    size = Counter(n for n, r in zip(numbers, rows, strict=True) if r.is_sent)
    sent: Counter[int] = Counter()
    ids: dict[tuple[int, int], int] = {}
    out = []
    for n, r in zip(numbers, rows, strict=True):
        group = sent[n] // GROUP_WORDS if size[n] > LONG_STRETCH else 0
        out.append(ids.setdefault((n, group), len(ids) + 1))
        sent[n] += r.is_sent
    return out


def _number_sentences(rows: Sequence[_Row]) -> tuple[list[int], str]:
    """The sentence of every row, and where the numbers come from."""
    if any(r.sentence for r in rows):
        ids: dict[str, int] = {}
        out = []
        previous = ""
        for r in rows:
            label = r.sentence or previous
            previous = label
            out.append(ids.setdefault(label, len(ids) + 1))
        return out, SOURCE_COLUMN
    if any(ends_sentence(r.word) for r in rows):
        number = 1
        out = []
        for r in rows:
            out.append(number)
            if ends_sentence(r.word):
                number += 1
        return out, SOURCE_MARKS
    sent_so_far = 0
    out = []
    for r in rows:
        out.append(sent_so_far // GROUP_WORDS + 1)
        if r.is_sent:
            sent_so_far += 1
    return out, SOURCE_GROUPS


def _text_from_rows(name: str, rows: Sequence[_Row]) -> GoldText:
    sentences, source = _number_sentences(rows)
    long_cut = False
    if source == SOURCE_MARKS:
        shorter = _cut_long(sentences, rows)
        long_cut, sentences = len(set(shorter)) > len(set(sentences)), shorter
    kept = [(r, s) for r, s in zip(rows, sentences, strict=True) if r.is_sent]
    return GoldText(
        name=name,
        words=[r.word for r, _ in kept],
        tags=[r.tag for r, _ in kept],
        sentences=[s for _, s in kept],
        where=[f"row {r.number}" for r, _ in kept],
        source=source,
        marks_not_sent=len(rows) - len(kept),
        long_cut=long_cut,
    )


def _column(header: Sequence[str], wanted: str, path: Path) -> str | None:
    found = [h for h in header if h.lower() == wanted]
    if len(found) > 1:
        raise GoldError(
            f"{path.name}: the columns {' and '.join(found)} are the same name. "
            f"Keep one column {wanted}."
        )
    return found[0] if found else None


def read_table(path: Path) -> GoldSet:
    """Read a gold standard table (.xlsx or .tsv). Raises GoldError with what to fix."""
    from mhd_pos_benchmark.tables import TableError, read_records

    try:
        records = read_records(path)
    except TableError as e:
        raise GoldError(str(e)) from e
    if not records:
        raise GoldError(f"{path.name} has a header row but no words below it.")
    header = list(records[0])
    word_col, tag_col = _column(header, "word", path), _column(header, "tag", path)
    if word_col is None or tag_col is None:
        missing = [n for n, c in (("word", word_col), ("tag", tag_col)) if c is None]
        raise GoldError(
            f"{path.name}: the table needs the columns word and tag. "
            f"Found: {', '.join(header)}. Missing: {' and '.join(missing)}."
        )
    text_col, sentence_col = _column(header, "text", path), _column(header, "sentence", path)

    by_text: dict[str, list[_Row]] = {}
    current = path.stem
    for position, record in enumerate(records):
        number = position + 2
        word, tag = record[word_col].strip(), record[tag_col].strip()
        if not word:
            if tag:
                raise GoldError(f"{path.name}, row {number}: the tag {tag} has no word.")
            continue
        if len(word.splitlines()) != 1:
            raise GoldError(f"{path.name}, row {number}: a word cannot hold a line break: {word!r}")
        if text_col is not None and record[text_col].strip():
            current = record[text_col].strip()
        sentence = record[sentence_col].strip() if sentence_col is not None else ""
        by_text.setdefault(current, []).append(_Row(number, word, tag, sentence))
    if not by_text:
        raise GoldError(f"{path.name} has no words.")

    texts: list[GoldText] = []
    left_out: list[str] = []
    for name, rows in by_text.items():
        text = _text_from_rows(name, rows)
        if text.counted:
            texts.append(text)
        else:
            left_out.append(name)
    if not texts:
        raise GoldError(
            f"{path.name}: the column tag is empty in every row, so there is nothing to count. "
            f"Nothing was sent."
        )
    return GoldSet("table", path, path.name, texts, left_out)


# ---------------------------------------------------------------------------
# Reading ReM files
# ---------------------------------------------------------------------------


def rem_files(folder: Path) -> list[str]:
    """The names (without .xml) of the texts in a folder of ReM files."""
    return sorted(p.stem for p in folder.glob("*.xml"))


def rem_overview(folder: Path) -> tuple[int, list[str]]:
    """How many texts the folder holds, and two names as an example."""
    names = rem_files(folder)
    return len(names), names[:2]


def _proofreading(path: Path) -> str | None:
    """The field proofreading_by of a ReM file, or None if it holds a real name."""
    from lxml import etree

    value = ""
    # proofreading_by ends before its header does, so the first event is the answer.
    with open(path, "rb") as handle:
        for _, element in etree.iterparse(handle, events=("end",), tag=("proofreading_by", "header")):
            if element.tag == "proofreading_by":
                value = (element.text or "").strip()
            break
    if value in PROOFREADING_MISSING or "noch nicht erfolgt" in value:
        return value
    return None


def read_rem_folder(folder: Path, ids: Sequence[str]) -> GoldSet:
    """The named texts of a folder of ReM files (CorA-XML), tagged with MHDBDB tags."""
    from lxml import etree

    from mhd_pos_benchmark.data.rem_parser import parse_document
    from mhd_pos_benchmark.mapping.tagset_mapper import TagsetMapper

    known = rem_files(folder)
    if not known:
        raise GoldError(f"The folder {folder} holds no .xml files. Name the folder with the ReM files.")
    unknown = [i for i in ids if i not in set(known)]
    if unknown:
        hints = []
        by_lower = {k.lower(): k for k in known}
        for name in unknown[:5]:
            close = sorted(by_lower[k] for k in difflib.get_close_matches(name.lower(), by_lower, n=3))
            hints.append(f"{name} (did you mean {', '.join(close)}?)" if close else name)
        raise GoldError(
            f"These texts are not in the folder {folder}: {', '.join(hints)}"
            f"{' and more' if len(unknown) > 5 else ''}. The folder holds {_n(len(known), 'text')}."
        )
    mapper = TagsetMapper()
    texts: list[GoldText] = []
    warnings: list[str] = []
    for doc_id in ids:
        path = folder / f"{doc_id}.xml"
        try:
            document = mapper.map_document(parse_document(path))
        except (etree.LxmlError, ValueError, OSError) as e:
            raise GoldError(f"{path.name} cannot be read as a ReM file: {e}") from e
        words, tags, sentences, where = [], [], [], []
        for token in document.mappable_tokens:
            form = token.form_for_tagging
            if not form.strip() or len(form.splitlines()) != 1:
                raise GoldError(
                    f"{path.name}, token {token.id}: the word is empty or holds a line break."
                )
            words.append(form)
            tags.append(token.pos_mhdbdb)
            sentences.append(token.sentence + 1)
            where.append(f"text {document.id}, token {token.id}")
        if not words:
            raise GoldError(f"{path.name} has no words with a tag.")
        texts.append(GoldText(
            name=document.id, words=words, tags=tags, sentences=sentences, where=where,
            source=SOURCE_REM, marks_not_sent=len(document.excluded_tokens),
        ))
        said = _proofreading(path)
        if said is not None:
            warnings.append(
                f"Warning: ReM has no final proofreading for {document.id} "
                f"(proofreading_by: {said or 'empty'}). Its tags may hold errors "
                f"that count against the models."
            )
    return GoldSet("rem", folder, f"{folder.name} ({_names(ids, 4)})", texts, [], warnings)


# ---------------------------------------------------------------------------
# The tag list
# ---------------------------------------------------------------------------


def tag_list_name(tagset: TagSet | None) -> str:
    if tagset is None or tagset.is_default:
        return f"MHDBDB ({len(DEFAULT_TAGSET.tags)} tags)"
    return f"{tagset.name} ({len(tagset.tags)} tags)"


def check_tags(gold: GoldSet, tagset: TagSet | None) -> None:
    """Every tag must be in the tag list. Else GoldError, before any request."""
    valid = (tagset or DEFAULT_TAGSET).valid_tags
    seen: dict[str, tuple[int, str]] = {}
    for text in gold.texts:
        for tag, where in zip(text.tags, text.where, strict=True):
            if tag and tag not in valid:
                count, first = seen.get(tag, (0, where))
                seen[tag] = (count + 1, first)
    if not seen:
        return
    lowered: dict[str, list[str]] = {}
    for tag in valid:
        lowered.setdefault(tag.lower(), []).append(tag)
    lines = []
    for tag, (count, first) in list(seen.items())[:10]:
        close = lowered.get(tag.lower(), [])
        hint = f" (did you mean {close[0]}?)" if len(close) == 1 else ""
        lines.append(f"  {tag}: {_n(count, 'time')}, first in {first}{hint}")
    if len(seen) > 10:
        lines.append(f"  and {len(seen) - 10} more tags")
    raise GoldError(
        f"{_n(len(seen), 'tag')} in your gold standard {'is' if len(seen) == 1 else 'are'} not "
        f"in the tag list ({tag_list_name(tagset)}):\n" + "\n".join(lines)
        + "\nNothing was sent. Correct the tags, or write a tag list that holds them and "
          "add --tags my-tags.txt."
    )


def tagset_key(tagset: TagSet | None) -> str:
    """The name of the folder for this tag list: its name and a hash of what the model is told.

    A change of the tag list or of a prompt gives another folder, so answers made
    under the old wording are never used again.
    """
    chosen = tagset or DEFAULT_TAGSET
    payload = "\n".join([
        chosen.system_prompt, chosen.task_line, chosen.user_prompt_template, INPUT_FORM_VERSION,
    ])
    return f"{_safe(chosen.name)}-{hashlib.sha256(payload.encode('utf-8')).hexdigest()[:8]}"


def results_dir(gold: Path, documents: Sequence[str] | None, tagset: TagSet | None) -> Path:
    """`tested/<gold standard>/<tag list>` next to the gold file or the ReM folder."""
    gold = gold.resolve()
    if gold.is_dir():
        ids = sorted(documents or [])
        joined = "-".join(ids)
        selection = joined if len(joined) <= 40 else (
            f"{len(ids)}-texts-{hashlib.sha256(joined.encode('utf-8')).hexdigest()[:8]}")
        name = f"{gold.name}-{selection}"
    else:
        name = f"{gold.stem}-{gold.suffix.lstrip('.').lower()}"
    return gold.parent / TESTED_DIR / _safe(name) / tagset_key(tagset)


# ---------------------------------------------------------------------------
# Documents for the models and for the scoring
# ---------------------------------------------------------------------------


def send_documents(gold: GoldSet) -> list[Document]:
    """One document per text, in the order of the gold set. Every sent word has a stand-in tag."""
    documents: list[Document] = []
    for text in gold.texts:
        try:
            documents.extend(word_documents(text.name, [text.words]))
        except ValueError as e:
            raise GoldError(f"The text {text.name} cannot be sent: {e}") from e
    return documents


def score_documents(gold: GoldSet) -> list[Document]:
    """The counted words with their gold tag and sentence. Token IDs are w<position among the sent words>."""
    documents = []
    for text in gold.texts:
        tokens = [
            Token(
                id=f"w{i}", form_diplomatic=word, form_modernized=word, pos_hits="",
                pos_mhdbdb=tag, sentence=sentence,
            )
            for i, (word, tag, sentence) in enumerate(
                zip(text.words, text.tags, text.sentences, strict=True), 1)
            if tag
        ]
        documents.append(Document(id=text.name, title=text.name, tokens=tokens))
    return documents


def align_run(
    gold: GoldSet, send: Sequence[Document], alignments: Sequence[AlignmentResult],
) -> list[AlignmentResult]:
    """The answers of one model on the counted words, paired with the gold tags."""
    by_id = {a.document_id: a for a in alignments}
    out = []
    for text, document in zip(gold.texts, send, strict=True):
        answer = by_id[document.id]
        if len(answer.pairs) != len(text.words):
            raise GoldError(
                f"The saved answers for {text.name} hold {len(answer.pairs)} tags for "
                f"{len(text.words)} words. Run the command again with --fresh."
            )
        pairs = [
            AlignedPair(
                token_id=f"w{i}", form=word, form_diplomatic=word, gold=tag,
                predicted=pair.predicted,
            )
            for i, (word, tag, pair) in enumerate(
                zip(text.words, text.tags, answer.pairs, strict=True), 1)
            if tag
        ]
        out.append(AlignmentResult(
            document_id=text.name, pairs=pairs, total_tokens=len(text.words),
            excluded_tokens=len(text.words) - len(pairs),
        ))
    return out


# ---------------------------------------------------------------------------
# Plan before the start
# ---------------------------------------------------------------------------


def format_plan(
    entries: Sequence[trial.PlanEntry],
    gold: GoldSet,
    tagset: TagSet | None,
    other_models: Sequence[str],
    fresh: bool,
    where: Path,
    suggestions: Sequence[str] = (),
) -> list[str]:
    """The plan as lines of plain text. The notice about who gets the text follows it."""
    lines = [
        f"This test asks {_n(len(entries), 'model')} to tag {_n(len(gold.texts), 'text')} "
        f"from {gold.label}.",
        f"Words sent to each model: {gold.words_sent:,}. Words counted: {gold.words_counted:,}, "
        f"in {_n(gold.sentences, 'sentence')}.",
    ]
    if gold.words_sent > gold.words_counted:
        lines.append("Words without a tag are sent too, but they are not counted.")
    if gold.marks_not_sent:
        what = ("Punctuation and foreign words, which have no part of speech in ReM,"
                if gold.kind == "rem" else "Punctuation marks without a tag")
        lines.append(f"{what} are not sent ({gold.marks_not_sent:,}).")
    lines.append(f"Tags: {tag_list_name(tagset)}")
    lines.extend(gold.sentence_lines())
    if gold.left_out:
        lines.append(
            f"Left out, because no word has a tag: {_names(gold.left_out)}. They are not sent."
        )
    lines.extend(gold.warnings)
    lines.append("")
    width = max(len(str(e.spec)) for e in entries)
    for e in entries:
        if e.texts_done == e.texts:
            what = (f"{'the text is' if e.texts == 1 else f'all {e.texts} texts are'} done from an "
                    "earlier run, no request needed")
        else:
            what = f"{e.calls} requests, about {_minutes(e.minutes)}"
            if e.texts_done:
                what += f" ({e.texts_done} of {e.texts} texts are kept from an earlier run)"
        lines.append(f"  {str(e.spec):<{width}}  {what}")
    lines.append("")
    calls = sum(e.calls for e in entries)
    low, high = trial.total_minutes(entries)
    if calls:
        lines.append(
            f"In all: {calls} requests, about {_minutes((low, high))}. "
            "Different programs run at the same time."
        )
    lines.append(f"The answers are kept in {where.as_posix()}")
    if fresh:
        lines.append(
            f"--fresh: earlier results of these models in {where.as_posix()} are moved "
            "to a folder with .old and the date in its name. Nothing is deleted."
        )
    if other_models:
        lines.append("")
        lines.append("Other models you could name with --models, written program:model")
        lines.extend(trial._by_program(other_models))
    for s in suggestions:
        lines.append(f"  {s}")
    return lines


# ---------------------------------------------------------------------------
# Scoring
# ---------------------------------------------------------------------------


@dataclass
class GoldModelResult:
    name: str
    accuracy: float
    correct: int
    counted: int
    interval: tuple[float, float] | None  # 95 % interval over whole sentences, None: too few
    seconds: float | None
    retries: int
    pieces: str
    verdict: str
    mix_ups: list[tuple[str, str, int]] # (tag the model wrote, right tag, times), most common first
    gap_points: float | None = None
    gap_upper_points: float | None = None
    holds: bool | None = None
    finished: str | None = None
    model_ids: list[str] = field(default_factory=list)
    fallback_texts: int = 0


MIX_UPS_SHOWN = 5


def _mix_ups(pairs: Sequence[tuple[str, str]]) -> list[tuple[str, str, int]]:
    wrong = Counter((predicted, gold) for gold, predicted in pairs if gold != predicted)
    ranked = sorted(wrong.items(), key=lambda item: (-item[1], item[0]))
    return [(predicted, gold, n) for (predicted, gold), n in ranked[:MIX_UPS_SHOWN]]


def evaluate_models(
    gold: GoldSet, send: Sequence[Document], stored: Sequence[trial.StoredModel],
    resamples: int = trial.RESAMPLES,
) -> tuple[list[GoldModelResult], dict]:
    """Score every model on the counted words and judge the others against the best one."""
    frame = build_frame(score_documents(gold), "raw")
    aligned = {str(m.spec): align_run(gold, send, m.alignments) for m in stored}
    runs = {name: correctness(frame, al) for name, al in aligned.items()}
    by_name = {str(m.spec): m for m in stored}
    groups = {name: trial.setup_of(by_name[name].pieces) for name in runs}
    ranked = sorted(runs, key=lambda n: (-sum(runs[n]), n))
    best = ranked[0]
    contrasts = [(best, n) for n in ranked[1:] if groups[n] != groups[best]]
    analysis = analyse(
        runs, frame, groups, contrasts, n_resamples=resamples,
        within_documents=all(t.counted_sentences >= MIN_SENTENCES_PER_TEXT for t in gold.texts),
    )
    measurable = gold.sentences >= MIN_SENTENCES
    intervals = {r["name"]: tuple(r["sentence_ci"]) if measurable else None
                 for r in analysis["runs"]}
    pairs: dict[str, dict] = {}
    for family in analysis["families"]:
        for row in family["pairs"]:
            if row["a"] == best:
                pairs[row["b"]] = row
    enough = len(frame) >= MIN_WORDS_FOR_ADVICE

    def result(name: str, verdict: str) -> GoldModelResult:
        m = by_name[name]
        return GoldModelResult(
            name=name, accuracy=sum(runs[name]) / len(runs[name]), correct=sum(runs[name]),
            counted=len(frame), interval=intervals[name], seconds=m.seconds, retries=m.retries,
            pieces=m.pieces, verdict=verdict, mix_ups=_mix_ups(tag_pairs(frame, aligned[name])),
            finished=m.finished, model_ids=m.model_ids, fallback_texts=m.fallback_texts,
        )

    results = [result(best, trial.BEST)]
    for name in ranked[1:]:
        row = pairs[name]
        verdict = trial.judge(groups[best], groups[name], row["diff"], row["sentence_ci"][1], row["robust"])
        if not measurable or (not enough and verdict != trial.BEHIND):
            verdict = NOT_ENOUGH
        r = result(name, verdict)
        r.gap_points = round(100 * row["diff"], 2)
        if measurable:
            r.gap_upper_points = round(100 * row["sentence_ci"][1], 2)
            r.holds = row["robust"]
        results.append(r)
    return results, analysis


def _range(interval: tuple[float, float] | None) -> str:
    if interval is None:
        return "unknown"
    return f"{trial.format_percent(interval[0])} to {trial.format_percent(interval[1])}"


def compose_answer(
    results: Sequence[GoldModelResult], counted: int, texts: int, rerun: str,
    other_models: Sequence[str] = (), now: datetime | None = None, sentences: int = MIN_SENTENCES,
) -> trial.Answer:
    """The sentences that come first. `rerun` is the command the researcher typed, without --models."""
    best = results[0]
    pct = trial.format_percent
    measurable = sentences >= MIN_SENTENCES
    enough = counted >= MIN_WORDS_FOR_ADVICE and measurable
    amount = f"{counted:,} counted words" + ("" if measurable else f" in {_n(sentences, 'sentence')}")
    needed = (f"{MIN_WORDS_FOR_ADVICE:,} words or more"
              + ("" if measurable else f" in {MIN_SENTENCES} sentences or more"))
    faster = None
    if len(results) == 1:
        headline = [
            f"{best.name} scored {pct(best.accuracy)} on {counted:,} counted words "
            + (f"(range {_range(best.interval)})." if measurable else "(range unknown)."),
            "One model alone cannot be compared with another.",
            f"Test a second one: {rerun} --models {best.name},"
            f"{other_models[0] if other_models else '<another model>'}",
        ]
        if not enough:
            headline.append(
                f"With only {amount} the range is {'wide' if measurable else 'unknown'}. "
                f"{needed} give a {'narrower' if measurable else 'usable'} one."
            )
        use = []    # one model alone is no recommendation
    else:
        behind = [r.name for r in results if r.verdict == trial.BEHIND]
        if not enough:
            headline = [f"{best.name} scored highest ({pct(best.accuracy)})."]
            rest = [r.name for r in results[1:] if r.verdict != trial.BEHIND]
            use = [] if rest else [best.name]   # a program that reads the summary must not see advice
            if behind and not rest:
                headline.append("The other models are clearly behind it.")
            else:
                if behind:
                    headline.append(f"Clearly behind (1 point or more): {trial._join(behind)}.")
                headline.append(
                    f"With {amount} there are too few to recommend a model: "
                    f"{trial._join(rest)} may be as good as {best.name}. "
                    f"{needed} are needed for a recommendation."
                )
        else:
            equal = [r.name for r in results if r.verdict == trial.EQUAL]
            unsettled = [r.name for r in results if r.verdict == trial.OPEN]
            smaller = [r.name for r in results if r.verdict == trial.NOT_COMPARABLE]
            use = [best.name] + equal if equal or not (unsettled or smaller) else []
            if equal:
                headline = [
                    f"Use any of {trial._join(use)}.",
                    "On your gold standard they are practically equal: the others are less than "
                    f"1 point behind {best.name}.",
                ]
            elif unsettled or smaller:
                headline = [f"{best.name} scored highest ({pct(best.accuracy)})."]
            else:
                headline = [f"Use {best.name}.",
                            "The other models are clearly behind it on your gold standard."]
            if behind and (equal or unsettled or smaller):
                headline.append(f"Clearly behind (1 point or more): {trial._join(behind)}.")
            if unsettled:
                headline.append(
                    f"Your gold standard does not settle whether {trial._join(unsettled)} "
                    f"{'is' if len(unsettled) == 1 else 'are'} as good. Tag more words to find out."
                )
            if smaller:
                headline.append(trial.other_pieces_sentence(results, smaller, "accuracy"))
            faster = trial.faster_model(results, use)
            if faster:
                mine = next(r for r in results if r.name == faster)
                others = [r for r in results if r.name in use and r.name != faster]
                slowest = min(o.seconds for o in others)
                headline.append(
                    f"{faster} was also faster: {trial.format_duration(mine.seconds)}, while the "
                    f"others took {trial.format_duration(slowest)} or more."
                )
    return trial.Answer(headline, use, faster, trial.result_notes(results, texts, now))


def format_table(results: Sequence[GoldModelResult]) -> list[str]:
    head = ("Model", "Accuracy", "Range (95%)", "Time", "Result")
    rows = [
        (
            r.name, trial.format_percent(r.accuracy), _range(r.interval),
            "unknown" if r.seconds is None else trial.format_duration(r.seconds), r.verdict,
        )
        for r in results
    ]
    widths = [max(len(h), *(len(row[i]) for row in rows)) for i, h in enumerate(head)]
    lines = ["  ".join(h.ljust(w) for h, w in zip(head, widths, strict=True)).rstrip()]
    lines.extend(
        "  ".join(c.ljust(w) for c, w in zip(row, widths, strict=True)).rstrip() for row in rows
    )
    return lines


def mix_up_line(predicted: str, right: str, times: int) -> str:
    return f"{predicted} instead of {right}: {_n(times, 'time')}"


def render_result(
    gold: GoldSet, results: Sequence[GoldModelResult], answer: trial.Answer,
    failures: Sequence[trial.ModelOutcome], summary_path: Path | None,
) -> list[str]:
    lines = [
        f"Counted: {_n(gold.words_counted, 'word')} in {_n(len(gold.texts), 'text')} and "
        f"{_n(gold.sentences, 'sentence')}.",
        "",
    ]
    lines.extend(answer.headline)
    lines.append("")
    lines.extend(format_table(results))
    lines.append("")
    lines.append("The most common wrong tags (the tag the model wrote, instead of the right one):")
    for r in results:
        lines.append(f"  {r.name}")
        if r.mix_ups:
            lines.extend(f"    {mix_up_line(*m)}" for m in r.mix_ups)
        else:
            lines.append("    no wrong tags")
    if gold.kind == "rem":
        lines.append(REM_AUXILIARIES)
    lines.append("")
    lines.append("Accuracy: the share of the counted words that got the same tag as in your gold standard.")
    lines.append(
        "Range: the accuracy probably lies inside it (95% interval, calculated over whole sentences)."
    )
    if any(r.verdict == trial.EQUAL for r in results):
        lines.append("Practically equal: the difference to the best accuracy is under 1 point.")
    lines.append("Clearly behind: the difference is 1 point or more and holds up in the test.")
    if any(r.verdict == NOT_ENOUGH for r in results):
        lines.append(
            f"{NOT_ENOUGH.capitalize()}: under {MIN_WORDS_FOR_ADVICE:,} counted words this test "
            f"says only 'clearly behind', under {MIN_SENTENCES} sentences nothing."
        )
    if failures:
        lines.append("")
        lines.append("Could not be tested:")
        lines.extend(trial._failure_lines(failures))
    if answer.notes:
        lines.append("")
        lines.extend(answer.notes)
    lines.append("")
    lines.append("What this test can and cannot say:")
    lines.extend(f"  - {item}" for item in LIMITS)
    if summary_path is not None:
        lines.append("")
        lines.append(f"All numbers are saved in {summary_path.as_posix()}")
    return lines


def build_summary(
    gold: GoldSet, tagset: TagSet | None, where: Path, results: Sequence[GoldModelResult],
    answer: trial.Answer, failures: Sequence[trial.ModelOutcome], lines: Sequence[str],
    analysis: dict, now: datetime | None = None,
) -> dict:
    """Everything the text says, as data."""
    chosen = tagset or DEFAULT_TAGSET
    return {
        "schema_version": 1,
        "created_at": trial._iso(now or trial._utc_now()),
        "mode": "gold",
        "gold": {
            "source": gold.source.resolve().as_posix(),
            "kind": gold.kind,
            "words_sent": gold.words_sent,
            "words_counted": gold.words_counted,
            "sentences": gold.sentences,
            "texts": [
                {
                    "name": t.name, "words_sent": len(t.words), "words_counted": t.counted,
                    "sentences": t.counted_sentences, "sentences_from": t.source,
                }
                for t in gold.texts
            ],
            "left_out": gold.left_out,
            "warnings": gold.warnings,
        },
        "tags": {
            "name": chosen.name, "tags": list(chosen.tags), "folder": where.name,
            "default": chosen.is_default,
        },
        "rule": {
            "gap_points": trial.GAP_POINTS,
            "gap_other_pieces_points": trial.GAP_OTHER_PIECES_POINTS,
            "min_words_for_recommendation": MIN_WORDS_FOR_ADVICE,
            "enough_words": gold.words_counted >= MIN_WORDS_FOR_ADVICE,
            "min_sentences": MIN_SENTENCES,
            "enough_sentences": gold.sentences >= MIN_SENTENCES,
            "classes": [trial.EQUAL, trial.BEHIND, trial.OPEN, trial.NOT_COMPARABLE, NOT_ENOUGH],
        },
        "use": answer.use,
        "faster": answer.faster,
        "headline": answer.headline,
        "models": [
            {
                "name": r.name, "verdict": r.verdict, "accuracy": r.accuracy,
                "correct": r.correct, "counted": r.counted,
                "range_low": r.interval[0] if r.interval else None,
                "range_high": r.interval[1] if r.interval else None,
                "seconds": r.seconds, "repeats": r.retries, "pieces": r.pieces,
                "gap_points": r.gap_points, "gap_upper_points": r.gap_upper_points,
                "holds_up": r.holds, "finished": r.finished, "model_ids": r.model_ids,
                "texts_in_smaller_pieces": r.fallback_texts,
                "mix_ups": [
                    {"written": written, "right": right, "times": times}
                    for written, right, times in r.mix_ups
                ],
            }
            for r in results
        ],
        "not_tested": [{"model": str(f.spec), "reason": f.reason} for f in failures],
        "notes": answer.notes,
        "limits": list(LIMITS),
        "text": list(lines),
        "statistics": {
            "tokens": analysis["tokens"], "sentences": analysis["sentences"],
            "documents": analysis["documents"], "resamples": analysis["n_resamples"],
            "pairs": [
                {k: row[k] for k in ("a", "b", "diff", "sentence_ci", "robust")}
                for fam in analysis["families"] for row in fam["pairs"]
            ],
        },
    }


def evaluate_and_render(
    gold: GoldSet,
    tagset: TagSet | None,
    send: Sequence[Document],
    outcomes: Sequence[trial.ModelOutcome],
    cache_for: Callable[[ModelSpec], tuple[Path, Path, trial.State | None]],
    where: Path,
    rerun: str,
    other_models: Sequence[str] = (),
    resamples: int = trial.RESAMPLES,
    summary_path: Path | None = None,
    now: datetime | None = None,
) -> tuple[list[str], dict | None]:
    """From the finished runs to the lines of the result, and the summary data (None if no model finished)."""
    failures = [o for o in outcomes if not o.ok]
    ok_specs = [o.spec for o in outcomes if o.ok]
    if not ok_specs:
        lines = ["No model could be tested."]
        lines.extend(trial._failure_lines(failures))
        return lines, None
    stored = []
    for spec in ok_specs:
        cache_dir, folder, state = cache_for(spec)
        stored.append(trial.load_stored(spec, cache_dir, folder, send, state))
    results, analysis = evaluate_models(gold, send, stored, resamples)
    # The hint repeats the command, so it needs the --harness option of a harness that finished.
    answer = compose_answer(
        results, gold.words_counted, len(gold.texts), rerun + options_text(ok_specs),
        other_models, now, gold.sentences)
    lines = render_result(gold, results, answer, failures, summary_path)
    # The file gets its own text: no command of a harness and nothing a harness printed.
    file_answer = compose_answer(
        results, gold.words_counted, len(gold.texts),
        rerun + options_text(ok_specs, for_file=True), other_models, now, gold.sentences)
    file_failures = trial.for_files(failures)
    file_lines = render_result(gold, results, file_answer, file_failures, summary_path)
    return lines, build_summary(
        gold, tagset, where, results, file_answer, file_failures, file_lines, analysis, now)


def label_of(document: Document) -> str:
    """How a text is named in the progress lines: its name, without the hash."""
    return document.title or document.id
