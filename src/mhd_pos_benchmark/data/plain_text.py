"""Read a plain text file of a transcription and cut it into rows and pieces.

The researcher brings a text file. It is cut into rows: a word, a punctuation
mark, or something without letters (a line number). Every character of the file
ends up in exactly one row, in order, so the rows put together again give the
text without its white space. Nothing is normalised: a long s, a superscript
letter or a combining mark stays as it was typed.

What counts as what:

- A word is a run of characters between white space. Punctuation at its edges
  becomes its own row, and is never sent to a model. A bracket inside a word
  stays in the word: `ge[sehen]` is one word, `(vil)` is a bracket, a word and
  a bracket.
- A row without a letter (`12`, a line number) is kept and gets no tag.
- A hyphen mark (`⸗ - = ¬`) at the end of a line joins the word with the first
  word of the next line. The table shows the word as written (`heili⸗go`), the
  form that goes to the model has the mark dropped (`heiligo`).

The text is cut into pieces of at most 1,500 words, at a punctuation mark or a
line end. A piece is the unit that is sent and saved, see `wordlist.py`.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

# Hyphen marks at the end of a line that continue the word on the next line.
HYPHEN_MARKS = "⸗-=¬"

# Symbols that stand for a word in a transcription (Tironian et, ampersand).
# They are not punctuation, and they count as letters.
WORD_SYMBOLS = "⁊&"

MAX_PIECE_WORDS = 1500

_PAIRS = {"(": ")", "[": "]", "{": "}", "⟨": "⟩", "⟦": "⟧", "⸢": "⸣", "⸤": "⸥"}
_OPENERS = {v: k for k, v in _PAIRS.items()}

_LINE_BREAK = re.compile(r"\r\n|\n|\r")

# Characters Excel cannot store in a cell.
_EXCEL_ILLEGAL = re.compile(r"[\x00-\x08\x0e-\x1b]")


class PlainTextError(ValueError):
    """A text file that cannot be used. The message says what to do."""


# ---------------------------------------------------------------- reading


def decode_text(raw: bytes, name: str) -> str:
    """UTF-8 (with or without BOM) or UTF-16 with BOM. Anything else is an error."""
    if raw.startswith(b"\xff\xfe\x00\x00") or raw.startswith(b"\x00\x00\xfe\xff"):
        raise PlainTextError(
            f"{name} is saved as UTF-32, which is not supported. Save it as UTF-8 text and "
            f"try again."
        )
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        try:
            return raw.decode("utf-16")
        except UnicodeDecodeError as e:
            raise PlainTextError(
                f"{name} looks like UTF-16 but is damaged. Save it again as UTF-8 text."
            ) from e
    if b"\x00" in raw:
        raise PlainTextError(
            f"{name} looks like UTF-16 without a byte order mark. Save it as UTF-8 text "
            f"(in Notepad: Save As, Encoding UTF-8)."
        )
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError as e:
        line = raw[: e.start].count(b"\n") + 1
        raise PlainTextError(
            f"{name} is not saved as UTF-8: a byte in line {line} is not a valid character. "
            f"Open the file, use Save As and pick UTF-8 as the encoding."
        ) from e


def read_text_file(path: Path | str) -> str:
    path = Path(path)
    try:
        raw = path.read_bytes()
    except OSError as e:
        raise PlainTextError(f"{path} cannot be read: {e.strerror or e}") from e
    return decode_text(raw, path.name)


# ---------------------------------------------------------------- rows


@dataclass(frozen=True)
class Item:
    """One row of the table: a word, a punctuation mark, or a piece without letters."""

    number: int  # 1-based, over all rows
    line: int  # line of the first character
    end_line: int  # line of the last character (differs for a word joined across lines)
    text: str  # exactly as in the file
    sent: str  # the form sent to a model, differs from text only for a joined word
    kind: str  # "word", "punct" or "other"
    attached: bool  # no white space between this row and the one before

    @property
    def taggable(self) -> bool:
        return self.kind == "word"


@dataclass
class ParsedText:
    items: list[Item]
    joined: int = 0  # words joined across a line end
    unjoined: int = 0  # hyphen marks at a line end that were left alone
    suspicious: list[tuple[int, str]] = field(default_factory=list)  # (line, word)

    @property
    def words(self) -> list[Item]:
        return [i for i in self.items if i.taggable]


def _is_letter(ch: str) -> bool:
    return unicodedata.category(ch)[0] == "L" or ch in WORD_SYMBOLS


def _has_letter(text: str) -> bool:
    return any(_is_letter(c) for c in text)


def _is_punct(ch: str) -> bool:
    return unicodedata.category(ch)[0] in "PS" and ch not in WORD_SYMBOLS


def _bracket_belongs_to_word(s: str, index: int, low: int) -> bool:
    """Whether the bracket at `index` pairs with one inside the word and so is part of it.

    `[ge]sehen` and `ge[sehen]`: yes. `(vil)` and `[sehen]`: no, the whole word
    stands inside the bracket, so the brackets are punctuation.
    """
    ch = s[index]
    if ch in _PAIRS:
        k = s.find(_PAIRS[ch], index + 1)
        return k != -1 and _has_letter(s[k + 1:])
    if ch in _OPENERS:
        k = s.rfind(_OPENERS[ch], low, index)
        return k != -1 and _has_letter(s[low:k])
    return False


def split_edges(chunk: str) -> tuple[str, str, str]:
    """(punctuation before, the word, punctuation after). Joined they give `chunk`."""
    n = len(chunk)
    i = 0
    while i < n and _is_punct(chunk[i]) and not _bracket_belongs_to_word(chunk, i, 0):
        i += 1
    if i == n:
        return chunk, "", ""
    j = n
    while j > i and _is_punct(chunk[j - 1]) and not _bracket_belongs_to_word(chunk, j - 1, i):
        j -= 1
    return chunk[:i], chunk[i:j], chunk[j:]


def _reject_excel_characters(text: str) -> None:
    match = _EXCEL_ILLEGAL.search(text)
    if match:
        line = len(_LINE_BREAK.findall(text[: match.start()])) + 1
        raise PlainTextError(
            f"Line {line} holds a control character (U+{ord(match.group()):04X}) that Excel "
            f"cannot store. Remove it and try again."
        )


def _lone_mark_at_line_end(chunks: list[list[str]], li: int, ci: int, trail: str) -> bool:
    return ci == len(chunks[li]) - 1 and len(trail) == 1 and trail in HYPHEN_MARKS


def parse_text(text: str) -> ParsedText:
    """Cut a text into rows. Never changes a character."""
    _reject_excel_characters(text)
    chunks = [line.split() for line in _LINE_BREAK.split(text)]
    result = ParsedText(items=[])
    consumed: set[tuple[int, int]] = set()

    def add(line: int, end_line: int, shown: str, sent: str, kind: str, attached: bool) -> None:
        result.items.append(Item(
            number=len(result.items) + 1, line=line, end_line=end_line,
            text=shown, sent=sent, kind=kind, attached=attached,
        ))

    def tail_of(li: int, ci: int, trail: str) -> str | None:
        """The chunk a hyphen mark at the end of line `li` continues with, if any."""
        if not _lone_mark_at_line_end(chunks, li, ci, trail):
            return None
        nxt = li + 1
        if nxt >= len(chunks) or not chunks[nxt] or not _is_letter(chunks[nxt][0][0]):
            return None
        return chunks[nxt][0]

    for li, line_chunks in enumerate(chunks):
        for ci, chunk in enumerate(line_chunks):
            if (li, ci) in consumed:
                continue
            lead, core, trail = split_edges(chunk)
            if lead:
                add(li + 1, li + 1, lead, lead, "punct", False)
            if not core:
                continue
            verbatim = sent = piece = core
            end_line = li + 1
            cur_li, cur_ci, cur_trail = li, ci, trail
            while _has_letter(piece):
                tail = tail_of(cur_li, cur_ci, cur_trail)
                if tail is None:
                    if _lone_mark_at_line_end(chunks, cur_li, cur_ci, cur_trail):
                        result.unjoined += 1
                    break
                consumed.add((cur_li + 1, 0))
                _, piece, new_trail = split_edges(tail)
                verbatim += cur_trail + piece
                sent += piece
                result.joined += 1
                cur_li, cur_ci, cur_trail = cur_li + 1, 0, new_trail
                end_line = cur_li + 1
            if "?" in verbatim or "\ufffd" in verbatim:
                result.suspicious.append((li + 1, verbatim))
            kind = "word" if _has_letter(verbatim) else "other"
            add(li + 1, end_line, verbatim, sent, kind, bool(lead))
            if cur_trail:
                add(cur_li + 1, cur_li + 1, cur_trail, cur_trail, "punct", True)
    return result


# ---------------------------------------------------------------- pieces


def cut_pieces(items: list[Item], limit: int = MAX_PIECE_WORDS) -> list[list[int]]:
    """Cut the words into pieces of at most `limit` words.

    Returns, for each piece, the positions of its words in `items`. A piece ends
    at the last place a punctuation mark or a line end allows, as long as the
    piece then keeps at least half of `limit` words. Else it is cut at `limit`.
    Cuts depend only on the text from the start of a piece, so a changed word
    never moves the cuts of the pieces before it.
    """
    if limit < 1:
        raise ValueError("limit must be at least 1")
    where = [k for k, item in enumerate(items) if item.taggable]
    m = len(where)

    def good_cut(c: int) -> bool:
        """Whether a piece may end after the c-th word (1-based), c < m."""
        before, after = where[c - 1], where[c]
        if items[after].line > items[before].end_line:
            return True
        return any(items[k].kind == "punct" for k in range(before + 1, after))

    pieces: list[list[int]] = []
    start = 0
    while start < m:
        if m - start <= limit:
            end = m
        else:
            end = start + limit
            for c in range(start + limit, start + limit // 2 - 1, -1):
                if good_cut(c):
                    end = c
                    break
        pieces.append(where[start:end])
        start = end
    return pieces
