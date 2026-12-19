"""Score a filled-in input.tsv against the gold extract.

An outside tagger needs no adapter: it fills the `tag` column of `input.tsv`
and `mhd-bench score` checks the file strictly, then scores it like any run.
"""

from __future__ import annotations

import hashlib
from pathlib import Path

from mhd_pos_benchmark.adapters.base import ModelAdapter
from mhd_pos_benchmark.adapters.cache import ResultCache
from mhd_pos_benchmark.adapters.prompt_template import VALID_TAGS
from mhd_pos_benchmark.data.corpus import Document

PREDICTION_COLUMNS = ("document_id", "n", "token_id", "form", "tag")

# Written into the cache entries of `score --save-as`. A fixed text, so the
# entries of every scored file share one config group in `compare`.
SCORE_CONFIG_TEXT = "score:benchmark/v1"


class PredictionsError(ValueError):
    """The predictions file is incomplete, out of order, or has an invalid tag."""


def score_config_hash() -> str:
    return hashlib.sha256(SCORE_CONFIG_TEXT.encode()).hexdigest()[:12]


def _read_text(path: Path) -> str:
    """UTF-8, or UTF-16 with a byte order mark (what Excel calls "Unicode Text")."""
    data = path.read_bytes()
    utf16 = data.startswith((b"\xff\xfe", b"\xfe\xff"))
    try:
        return data.decode("utf-16" if utf16 else "utf-8-sig")
    except UnicodeDecodeError:
        raise PredictionsError(
            f"{path}: the file is not UTF-8. Save it as UTF-8 text with tabs. "
            'In Excel choose the file type "Unicode Text".'
        ) from None


def read_predictions(
    path: Path, documents: list[Document], not_selected: frozenset[str] = frozenset()
) -> dict[str, list[str]]:
    """Read a filled-in input.tsv and return the tags per document.

    Every evaluable token of every document in `documents` needs exactly one
    row, in order. Rows of a document in `not_selected` are skipped unread: it
    is in the gold, but `--documents` left it out. Errors name the line number
    (1 is the header).
    """
    expected = {d.id: d.mappable_tokens for d in documents}
    text = _read_text(Path(path))
    lines = text.split("\n")
    while lines and not lines[-1].strip("\r"):
        lines.pop()
    if not lines:
        raise PredictionsError(f"{path}: file is empty")

    header = tuple(lines[0].rstrip("\r").split("\t"))
    if header != PREDICTION_COLUMNS:
        raise PredictionsError(
            f"{path}:1: header is {header}, expected {PREDICTION_COLUMNS}"
        )

    tags: dict[str, list[str]] = {doc_id: [] for doc_id in expected}
    for lineno, raw in enumerate(lines[1:], 2):
        line = raw.rstrip("\r")
        if not line:
            raise PredictionsError(f"{path}:{lineno}: empty line")
        cells = line.split("\t")
        if len(cells) != len(PREDICTION_COLUMNS):
            raise PredictionsError(
                f"{path}:{lineno}: {len(cells)} columns, expected {len(PREDICTION_COLUMNS)}"
            )
        doc_id, n_text, token_id, _form, tag = cells
        if doc_id in not_selected:
            continue
        if doc_id not in expected:
            raise PredictionsError(f"{path}:{lineno}: unknown document {doc_id!r}")
        try:
            n = int(n_text)
        except ValueError:
            raise PredictionsError(f"{path}:{lineno}: n {n_text!r} is not an integer") from None
        tokens = expected[doc_id]
        next_n = len(tags[doc_id]) + 1
        if n < next_n:
            raise PredictionsError(
                f"{path}:{lineno}: {doc_id} n={n} is a duplicate or out of order "
                f"(expected n={next_n})"
            )
        if n > next_n:
            raise PredictionsError(
                f"{path}:{lineno}: {doc_id} is missing row n={next_n} "
                f"(this row has n={n})"
            )
        if n > len(tokens):
            raise PredictionsError(
                f"{path}:{lineno}: {doc_id} has only {len(tokens)} evaluable tokens, "
                f"extra row n={n}"
            )
        if token_id != tokens[n - 1].id:
            raise PredictionsError(
                f"{path}:{lineno}: {doc_id} n={n} has token_id {token_id!r}, "
                f"expected {tokens[n - 1].id!r}"
            )
        if tag not in VALID_TAGS:
            raise PredictionsError(
                f"{path}:{lineno}: tag {tag!r} is not one of the {len(VALID_TAGS)} "
                f"allowed tags ({', '.join(sorted(VALID_TAGS))})"
            )
        tags[doc_id].append(tag)

    last = len(lines)
    for doc_id, tokens in expected.items():
        if len(tags[doc_id]) != len(tokens):
            raise PredictionsError(
                f"{path}:{last}: {doc_id} is missing row n={len(tags[doc_id]) + 1} "
                f"(has {len(tags[doc_id])} of {len(tokens)} rows)"
            )
    return tags


class PredictionsAdapter(ModelAdapter):
    """Replays predictions read from a TSV, so the normal evaluation runs on them."""

    def __init__(self, name: str, predictions: dict[str, list[str]]) -> None:
        self._name = name
        self._predictions = predictions

    @property
    def name(self) -> str:
        return self._name

    def predict(self, document: Document) -> list[str]:
        return self._predictions[document.id]


def saved_run_path(name: str, cache_dir: Path | None) -> Path:
    """The file `--save-as NAME` writes, named as ResultCache names it."""
    return (cache_dir or Path("results")) / ResultCache.directory_name(name) / "predictions.jsonl"


def save_predictions(
    name: str, predictions: dict[str, list[str]], cache_dir: Path | None
) -> Path:
    """Write predictions.jsonl in the cache format; never overwrite an existing run."""
    target = saved_run_path(name, cache_dir)
    if target.exists():
        raise FileExistsError(
            f"{target} already exists. A saved run is never overwritten: "
            "pick another --save-as name or delete the directory yourself."
        )
    cache = ResultCache(name, cache_dir, config_hash=score_config_hash())
    for doc_id, tags in predictions.items():
        cache.put(doc_id, tags)
    return target
