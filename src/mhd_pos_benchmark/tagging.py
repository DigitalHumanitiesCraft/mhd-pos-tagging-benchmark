"""The logic behind `mhd-bench tag` and `mhd-bench decide`.

`tag` cuts a text into pieces, lets one or two models tag every piece and
writes the result as tables. With two models it also writes a table of the
words they disagree on. The researcher picks the better tag per word, and
`decide` turns those picks into the final table.

Nothing here prints. The commands in `cli_tagging.py` do the talking.
"""

from __future__ import annotations

import json
import math
import random
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

from mhd_pos_benchmark import modelspec
from mhd_pos_benchmark.adapters.prompt_template import TagSet
from mhd_pos_benchmark.data.plain_text import (
    MAX_PIECE_WORDS,
    Item,
    ParsedText,
    cut_pieces,
    parse_text,
)
from mhd_pos_benchmark.modelspec import ModelSpec
from mhd_pos_benchmark.wordlist import word_documents

# Who receives the text when a route is used. Every route of modelspec needs an entry.
COMPANIES = {
    "claude": "Anthropic",
    "codex": "OpenAI",
    "antigravity": "Google",
    "copilot": "GitHub (Microsoft), which passes it on to the maker of the model",
    "openai": "OpenAI",
    "gemini": "Google",
    "mistral": "Mistral AI",
    "groq": "Groq",
    "ollama": "Ollama",
}

# Fixed, so the same two answers give the same table. This seed mixes the first
# rows (the first seven are B A A B B B A), so a short list is not all one way.
SWAP_SEED = 1
CONTEXT_WORDS = 5
DECIDE_FORMAT = 1

CHECK_MARK = "CHECK"
TAGGED_HEADER = ["no", "line", "word", "sent_as", "tag"]
DECIDE_HEADER = [
    "no", "line", "before", "word", "after", "answer_1", "answer_2", "your_choice",
]
FINAL_HEADER = ["no", "line", "word", "sent_as", "tag", "source"]

SOURCE_BOTH = "both models"
SOURCE_CHOICE = "your choice"
SOURCE_NEITHER = "neither is right"
SOURCE_OPEN = "open"


class TagError(RuntimeError):
    """A run that cannot go on. The message says what happened and what to do."""


class DecideError(ValueError):
    """A decision table or key file that cannot be used."""


def company_of(spec: ModelSpec) -> str:
    """Who gets the text. Only for a model that does not run on this computer."""
    if spec.is_local:
        raise ValueError(f"{spec} runs on this computer, no company gets the text")
    if spec.is_custom:
        # A harness named with --harness: nobody can say who runs it or where it sends the text.
        return f"The makers of {spec.route} and of its model"
    return COMPANIES[spec.route]


# ---------------------------------------------------------------- the text


@dataclass
class PreparedText:
    name: str
    parsed: ParsedText
    pieces: list[list[int]]  # positions in parsed.items, per piece
    documents: list  # one per piece, see wordlist.word_documents

    @property
    def items(self) -> list[Item]:
        return self.parsed.items

    @property
    def word_count(self) -> int:
        return sum(len(p) for p in self.pieces)


def piece_limit(specs: Sequence[ModelSpec]) -> int:
    """Words per piece. An answer is saved per piece, and a model on this computer
    needs one call per 20 words, so a long piece would lose a lot when it stops."""
    return modelspec.FALLBACK_CHUNK if any(s.is_local for s in specs) else MAX_PIECE_WORDS


def prepare_text(name: str, text: str, limit: int = MAX_PIECE_WORDS) -> PreparedText:
    parsed = parse_text(text)
    pieces = cut_pieces(parsed.items, limit)
    if not pieces:
        raise TagError(
            f"{name} has no words to tag. It holds only punctuation, numbers or nothing at all."
        )
    documents = word_documents(
        name, [[parsed.items[k].sent for k in piece] for piece in pieces]
    )
    return PreparedText(name, parsed, pieces, documents)


# ---------------------------------------------------------------- the models


def cache_dir_for(out: Path, name: str, spec: ModelSpec) -> Path:
    return out / "cache" / name / spec.route


def pending_pieces(adapter, prepared: PreparedText) -> list[int]:
    """Numbers (1-based) of the pieces this adapter has no saved answer for."""
    cache = getattr(adapter, "_cache", None)
    pending = []
    for number, document in enumerate(prepared.documents, 1):
        if cache is None or cache.get(document.id, expected_count=len(document.tokens)) is None:
            pending.append(number)
    return pending


def tag_with_adapter(
    adapter, prepared: PreparedText, label: str,
    say: Callable[[str, bool], None], spec: ModelSpec | None = None,
) -> list[str]:
    """Tag all pieces with one adapter. Saved pieces cost no call.

    `say(text, newline)` shows progress. A failure raises TagError and names
    the piece. The pieces before it stay saved, so the same command goes on.
    `spec` is the model of the adapter. Without it the label is read as ROUTE:MODEL,
    which cannot be done for the harness of a researcher (it has no known name).
    """
    from mhd_pos_benchmark.adapters.run_metadata import record_run

    total = len(prepared.documents)
    tags: list[str] = []
    with record_run(adapter):
        for number, document in enumerate(prepared.documents, 1):
            words = len(document.tokens)
            say(f"  {label}: piece {number} of {total} ({words:,} words) ... ", False)
            try:
                answer = adapter.predict(document)
            except KeyboardInterrupt:
                say("stopped", True)
                raise
            except Exception as e:  # noqa: BLE001 - any failure of a model call is explained below
                say("failed", True)
                saved = number - 1
                from mhd_pos_benchmark.trial import explain_failure

                why = explain_failure(spec or modelspec.parse_model_spec(label), e, waited="in time")
                raise TagError(
                    f"{label} failed on piece {number} of {total}. {why}\n"
                    f"{saved} of {total} saved. Run the same command again to go on."
                ) from e
            from_cache = document.id in adapter.recorder.documents_from_cache
            say("saved from before" if from_cache else "done", True)
            if len(answer) != words:
                raise TagError(f"{label} returned {len(answer)} tags for {words} words.")
            tags.extend(answer)
    return tags


def build_adapter(
    spec: ModelSpec, out: Path, name: str, tagset: TagSet | None,
):
    settings = modelspec.default_settings(spec, max_chunk_size=MAX_PIECE_WORDS)
    return modelspec.make_adapter(
        spec, settings, cache_dir_for(out, name, spec), tagset=tagset,
    )


# ---------------------------------------------------------------- tables


def _tag_per_item(prepared: PreparedText, tags: Sequence[str]) -> dict[int, str]:
    """Tag by position in `items`."""
    positions = [k for piece in prepared.pieces for k in piece]
    if len(positions) != len(tags):
        raise TagError("The number of tags does not match the number of words.")
    return dict(zip(positions, tags, strict=True))


def tagged_rows(
    prepared: PreparedText, tags_a: Sequence[str], tags_b: Sequence[str] | None = None,
) -> list[list[str]]:
    """The table of all rows. Column `word` is the text as written."""
    by_a = _tag_per_item(prepared, tags_a)
    by_b = _tag_per_item(prepared, tags_b) if tags_b is not None else None
    header = list(TAGGED_HEADER) + (["check"] if by_b is not None else [])
    rows = [header]
    for k, item in enumerate(prepared.items):
        row = [
            str(item.number), str(item.line), item.text,
            item.sent if item.sent != item.text else "", by_a.get(k, ""),
        ]
        if by_b is not None:
            row.append(CHECK_MARK if k in by_a and by_a[k] != by_b[k] else "")
        rows.append(row)
    return rows


def _render(items: Sequence[Item]) -> str:
    text = ""
    for n, item in enumerate(items):
        text += (" " if n and not item.attached else "") + item.text
    return text


def _context(items: Sequence[Item], k: int) -> tuple[str, str]:
    """Five words before and after row `k`, with the punctuation between them."""
    start = k
    seen = 0
    while start > 0 and seen < CONTEXT_WORDS:
        start -= 1
        if items[start].taggable:
            seen += 1
    end = k
    seen = 0
    while end < len(items) - 1 and seen < CONTEXT_WORDS:
        end += 1
        if items[end].taggable:
            seen += 1
    while end < len(items) - 1 and items[end + 1].attached and not items[end + 1].taggable:
        end += 1
    return _render(items[start:k]), _render(items[k + 1:end + 1])


@dataclass
class DecideTable:
    rows: list[list[str]]
    key: dict
    count: int


def build_decide(
    prepared: PreparedText, specs: Sequence[ModelSpec],
    tags_a: Sequence[str], tags_b: Sequence[str], tagset_name: str,
) -> DecideTable:
    """The table of words the two models disagree on, with answers 1 and 2 shuffled.

    The shuffle uses a fixed seed, so the same texts give the same table. The
    key file says which answer came from which model.
    """
    by_a = _tag_per_item(prepared, tags_a)
    by_b = _tag_per_item(prepared, tags_b)
    rng = random.Random(SWAP_SEED)
    rows = [list(DECIDE_HEADER)]
    disputes = []
    for k, item in enumerate(prepared.items):
        if k not in by_a or by_a[k] == by_b[k]:
            continue
        first = "B" if rng.random() < 0.5 else "A"
        answers = (by_a[k], by_b[k]) if first == "A" else (by_b[k], by_a[k])
        before, after = _context(prepared.items, k)
        rows.append([
            str(item.number), str(item.line), before, item.text, after,
            answers[0], answers[1], "",
        ])
        disputes.append({"no": item.number, "first": first})
    key = {
        "format": DECIDE_FORMAT,
        "name": prepared.name,
        "models": {"A": str(specs[0]), "B": str(specs[1])},
        "tagset": tagset_name,
        "disputes": disputes,
        "rows": [
            {
                "no": item.number, "line": item.line, "word": item.text,
                "sent_as": item.sent if item.sent != item.text else "",
                "tag_a": by_a.get(k, ""), "tag_b": by_b.get(k, ""),
            }
            for k, item in enumerate(prepared.items)
        ],
    }
    return DecideTable(rows=rows, key=key, count=len(disputes))


# ---------------------------------------------------------------- output files


def output_paths(out: Path, name: str, two_models: bool) -> dict[str, Path]:
    paths = {
        "tagged_xlsx": out / f"{name}-tagged.xlsx",
        "tagged_tsv": out / f"{name}-tagged.tsv",
    }
    if two_models:
        paths["decide"] = out / f"{name}-decide.xlsx"
        paths["key"] = out / f"{name}-decide-key.json"
    return paths


def existing_files(paths: Sequence[Path]) -> list[Path]:
    return [p for p in paths if p.exists()]


def write_key(path: Path, key: dict) -> None:
    """Write the key file. Refuses to replace one: it belongs to a decision table."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "x", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(key, ensure_ascii=False, indent=1) + "\n")


# ---------------------------------------------------------------- decide


def sign_test_p(a: int, b: int) -> float:
    """Two-sided exact p of a split a:b under an even chance. 1.0 when both are 0."""
    n = a + b
    if n == 0:
        return 1.0
    smaller = min(a, b)
    tail = sum(math.comb(n, i) for i in range(smaller + 1))
    return min(1.0, 2 * tail / 2 ** n)


@dataclass
class DecideResult:
    final_rows: list[list[str]]
    models: dict[str, str]
    right_a: int
    right_b: int
    neither: int
    open_count: int
    words: int
    disputes: int
    p_value: float


def load_key(path: Path) -> dict:
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        raise DecideError(
            f"The key file {path.name} is missing. The tag command wrote it next to the "
            f"decision table. Put it in the same folder, or name it with --key."
        ) from None
    except OSError as e:
        raise DecideError(f"The key file {path.name} cannot be read: {e.strerror or e}") from e
    try:
        key = json.loads(text)
        ok = (
            key["format"] == DECIDE_FORMAT
            and isinstance(key["models"]["A"], str)
            and isinstance(key["models"]["B"], str)
            and isinstance(key["name"], str)
            and isinstance(key["rows"], list)
            and isinstance(key["disputes"], list)
        )
    except (ValueError, KeyError, TypeError):
        ok = False
    if not ok:
        raise DecideError(
            f"The key file {path.name} cannot be used. It is damaged or from another "
            f"version. Do not edit it."
        )
    return key


def apply_decisions(records: Sequence[dict[str, str]], key: dict, sheet: str) -> DecideResult:
    """Combine the filled table with the key.

    Raises DecideError when the table does not belong to the key, or a
    your_choice cell is not 1, 2, 0 or empty.
    """
    needed = ("no", "word", "answer_1", "answer_2", "your_choice")
    if records:
        missing = [c for c in needed if c not in records[0]]
        if missing:
            raise DecideError(
                f"{sheet} has no column {', '.join(missing)}. Use the table the tag command "
                f"wrote and do not rename its columns."
            )
    rows = {str(r["no"]): r for r in key["rows"]}
    first = {str(d["no"]): d["first"] for d in key["disputes"]}
    seen: dict[str, tuple[int, dict[str, str]]] = {}
    for position, record in enumerate(records, 2):
        number = record["no"].strip()
        if number in seen:
            raise DecideError(f"{sheet}, row {position}: the number {number} appears twice.")
        seen[number] = (position, record)
    if set(seen) != set(first):
        raise DecideError(
            f"{sheet} does not belong to {key['name']}-decide-key.json: the two list "
            f"{len(seen)} and {len(first)} words, or other words. Use the table and the key "
            f"that the same tag run wrote."
        )

    choices: dict[str, str] = {}
    invalid: list[str] = []
    for number, (position, record) in seen.items():
        row = rows[number]
        tag_first, tag_second = (
            (row["tag_a"], row["tag_b"]) if first[number] == "A" else (row["tag_b"], row["tag_a"])
        )
        if (
            record["word"] != row["word"]
            or record["answer_1"] != tag_first
            or record["answer_2"] != tag_second
        ):
            raise DecideError(
                f"{sheet}, row {position} does not match the key file: the word or its "
                f"answers were changed. Use the table that the tag command wrote."
            )
        choice = record["your_choice"].strip()
        if choice not in ("", "0", "1", "2"):
            invalid.append(f"row {position} ({record['word']}): '{record['your_choice']}'")
        choices[number] = choice
    if invalid:
        shown = "; ".join(invalid[:8]) + (" ..." if len(invalid) > 8 else "")
        raise DecideError(
            f"{len(invalid)} value(s) in your_choice are not 1, 2 or 0: {shown}. "
            f"Write 1 or 2 for the better answer, 0 if none is right, or leave it empty."
        )

    right = {"A": 0, "B": 0}
    neither = open_count = 0
    final = [list(FINAL_HEADER)]
    for row in key["rows"]:
        number = str(row["no"])
        tag, source = "", ""
        if number not in first:
            if row["tag_a"]:
                tag, source = row["tag_a"], SOURCE_BOTH
        else:
            choice = choices[number]
            if choice == "":
                source = SOURCE_OPEN
                open_count += 1
            elif choice == "0":
                source = SOURCE_NEITHER
                neither += 1
            else:
                model = first[number] if choice == "1" else ("B" if first[number] == "A" else "A")
                tag = row["tag_a"] if model == "A" else row["tag_b"]
                source = SOURCE_CHOICE
                right[model] += 1
        final.append([
            str(row["no"]), str(row["line"]), row["word"], row["sent_as"], tag, source,
        ])
    words = sum(1 for r in key["rows"] if r["tag_a"])
    return DecideResult(
        final_rows=final, models=dict(key["models"]),
        right_a=right["A"], right_b=right["B"], neither=neither, open_count=open_count,
        words=words, disputes=len(first), p_value=sign_test_p(right["A"], right["B"]),
    )


def count_sentence(result: DecideResult) -> str:
    a, b = result.models["A"], result.models["B"]
    text = (
        f"{a} was right on {result.right_a}, {b} on {result.right_b}, "
        f"neither on {result.neither}, {result.open_count} open."
    )
    gap = abs(result.right_a - result.right_b)
    if gap:
        text += f" On this text that is {gap} {'word' if gap == 1 else 'words'} in {result.words:,}."
    else:
        text += " On this text that is no gap."
    return text


def verdict_sentence(result: DecideResult) -> str | None:
    """The verdict, or None while rows are open."""
    if result.open_count:
        return None
    if result.p_value < 0.05:
        better = result.models["A"] if result.right_a > result.right_b else result.models["B"]
        return f"On this text the tags of {better} were right more often."
    return "That is too close to prefer one."
