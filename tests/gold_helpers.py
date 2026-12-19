"""Builders for the tests of `mhd-bench try --gold`: tables, ReM files and fake models.

No real model is ever called. The fake models know the right tag of every word
from the table they are given, and get a chosen share of the words wrong.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from pathlib import Path

from mhd_pos_benchmark.data.corpus import Document
from mhd_pos_benchmark.tables import write_rows

TAGS = ["NOM", "VRB", "DET", "ADV", "PRO", "ADJ"]


def make_rows(
    n: int, text: str | None = None, mark_every: int | None = 8, untagged: Sequence[int] = (),
    sentence: int | None = None,
) -> list[list[str]]:
    """`n` words w<i> with a tag each, and a row `.` without a tag after every `mark_every` words.

    Rows: [word, tag, text, sentence]. `untagged` are word numbers (1-based) that get no tag.
    A text name gives every word the prefix <text>-, so words are unique across texts.
    """
    rows = []
    prefix = f"{text}-" if text else ""
    for i in range(1, n + 1):
        tag = "" if i in untagged else TAGS[i % len(TAGS)]
        rows.append([f"{prefix}w{i}", tag, text or "", "" if sentence is None else str(sentence)])
        if mark_every and i % mark_every == 0:
            rows.append([".", "", text or "", ""])
    return rows


def write_table(
    path: Path, rows: Sequence[Sequence[str]], header: Sequence[str] = ("word", "tag", "text", "sentence"),
    keep: Sequence[str] | None = None,
) -> Path:
    """Write a table. `keep` names the columns to write (default: all of the header)."""
    keep = list(keep) if keep is not None else list(header)
    index = [list(header).index(c) for c in keep]
    write_rows(path, [list(keep)] + [[r[i] for i in index] for r in rows])
    return path


def truth_of(rows: Sequence[Sequence[str]]) -> dict[str, str]:
    return {r[0]: r[1] for r in rows if r[1]}


def behaviour(
    truth: dict[str, str], wrong_every: int | None = None, seen: list | None = None,
) -> Callable[[Document, int], list[str]]:
    """A fake model: the right tag of every word, but every `wrong_every`-th word NOM instead."""

    def behave(document: Document, chunk: int) -> list[str]:
        forms = [t.form_diplomatic for t in document.mappable_tokens]
        if seen is not None:
            seen.append((document.title, forms))
        out = []
        for i, form in enumerate(forms):
            tag = truth.get(form, "NOM")
            if wrong_every and i % wrong_every == 0:
                tag = "ADV" if tag == "NOM" else "NOM"
            out.append(tag)
        return out

    return behave


def rem_xml(
    doc_id: str, words: Sequence[tuple[str, str, str | None]], proofreading: str | None = "Thomas Klein (Bonn)",
) -> str:
    """A small CorA-XML file. `words` are (form, HiTS tag, punc tag or None)."""
    header = "".join([
        "<title>Test</title>",
        "<annotation_by>Test</annotation_by>",
        "" if proofreading is None else f"<proofreading_by>{proofreading}</proofreading_by>",
    ])
    tokens = []
    for i, (form, hits, punc) in enumerate(words, 1):
        punc_el = f'<punc tag="{punc}"/>' if punc else ""
        tokens.append(
            f'<token id="t{i}" trans="{form}" type="token">'
            f'<tok_dipl id="t{i}_d1" trans="{form}" utf="{form}"/>'
            f'<tok_anno id="t{i}_m1" ascii="{form}" trans="{form}" utf="{form}">'
            f'<pos tag="{hits}"/>{punc_el}</tok_anno></token>'
        )
    return (
        "<?xml version='1.0' encoding='UTF-8'?>\n"
        f'<text id="{doc_id}"><header>{header}</header>' + "".join(tokens) + "</text>\n"
    )


# HiTS tags and the MHDBDB tag they map to, as used by rem_xml words.
HITS = {"NOM": "NA", "NAM": "NE", "VRB": "VVFIN", "DET": "DDA", "PRO": "PPER", "PRP": "APPR"}
