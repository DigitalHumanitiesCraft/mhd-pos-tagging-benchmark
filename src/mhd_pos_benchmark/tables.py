"""Read and write tables as xlsx or tsv, every cell as text.

The tagging commands hand researchers a table and read one back after they
edited it in Excel. Two things go wrong with spreadsheets and are handled here:

- A cell must stay what it is. `1` must not become a number a program turns
  into `1.0`, and a word that starts with `=` must not become a formula. Every
  cell is written as text. A number or a formula read back is converted or
  refused, never guessed.
- Windows Excel opens a UTF-8 tsv as cp1252 unless it starts with a byte order
  mark, which turns historical letters into noise. The tsv is written with a
  BOM. On reading, UTF-8 with or without BOM and UTF-16 with BOM are accepted
  (Excel's "Unicode text" is UTF-16).

Characters are never normalised.
"""

from __future__ import annotations

import csv
import io
import os
import tempfile
from collections.abc import Sequence
from datetime import date, datetime, time
from pathlib import Path

XLSX_CELL_LIMIT = 32767
SUFFIXES = (".xlsx", ".tsv")


class TableError(ValueError):
    """A table that cannot be read or written. The message says what to do."""


def _kind(path: Path) -> str:
    suffix = path.suffix.lower()
    if suffix not in SUFFIXES:
        raise TableError(
            f"{path.name}: tables must be .xlsx or .tsv files, not '{path.suffix}'. "
            f"In Excel use Save As and pick Excel Workbook or Unicode Text."
        )
    return suffix


# ---------------------------------------------------------------- tsv


def _decode_tsv(raw: bytes, path: Path) -> str:
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        encoding = "utf-16"
    else:
        encoding = "utf-8-sig"
    try:
        return raw.decode(encoding)
    except UnicodeDecodeError as e:
        raise TableError(
            f"{path.name} is neither UTF-8 nor UTF-16. Save it as UTF-8 text or as "
            f"an Excel workbook (.xlsx) and try again."
        ) from e


def _read_tsv(path: Path) -> list[list[str]]:
    text = _decode_tsv(path.read_bytes(), path)
    return [row for row in csv.reader(io.StringIO(text, newline=""), delimiter="\t")]


def _write_tsv(path: Path, rows: Sequence[Sequence[str]]) -> bytes:
    buffer = io.StringIO(newline="")
    csv.writer(buffer, delimiter="\t", lineterminator="\r\n").writerows(rows)
    return b"\xef\xbb\xbf" + buffer.getvalue().encode("utf-8")


# ---------------------------------------------------------------- xlsx


def _cell_text(cell) -> str:
    value = cell.value
    where = cell.coordinate
    if value is None:
        return ""
    if cell.data_type == "f":
        raise TableError(
            f"Cell {where} holds a formula. Replace it by its value (copy, then Paste "
            f"Special, Values) and save again."
        )
    if isinstance(value, bool):
        raise TableError(f"Cell {where} holds TRUE or FALSE. Write it as text.")
    if isinstance(value, (datetime, date, time)):
        raise TableError(
            f"Cell {where} holds a date or time. Format the column as Text and type it again."
        )
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        return str(int(value)) if value.is_integer() else repr(value)
    if isinstance(value, str):
        return value
    raise TableError(f"Cell {where} holds a {type(value).__name__}, which is not text.")


def _read_xlsx(path: Path) -> list[list[str]]:
    import openpyxl

    try:
        workbook = openpyxl.load_workbook(path, read_only=False, data_only=False)
    except Exception as e:  # noqa: BLE001 - openpyxl raises many types for a damaged file
        raise TableError(f"{path.name} cannot be opened as an Excel workbook: {e}") from e
    try:
        if len(workbook.worksheets) != 1:
            names = ", ".join(ws.title for ws in workbook.worksheets)
            raise TableError(
                f"{path.name} has {len(workbook.worksheets)} sheets ({names}). "
                f"Keep one sheet and save again."
            )
        sheet = workbook.worksheets[0]
        return [[_cell_text(cell) for cell in row] for row in sheet.iter_rows()]
    finally:
        workbook.close()


def _write_xlsx(path: Path, rows: Sequence[Sequence[str]]) -> bytes:
    import openpyxl
    from openpyxl.utils.exceptions import IllegalCharacterError

    workbook = openpyxl.Workbook()
    sheet = workbook.active
    widths: dict[int, int] = {}
    for r, row in enumerate(rows, 1):
        for c, value in enumerate(row, 1):
            if len(value) > XLSX_CELL_LIMIT:
                raise TableError(f"Row {r}, column {c} is longer than Excel allows.")
            cell = sheet.cell(row=r, column=c)
            try:
                cell.value = value
            except IllegalCharacterError as e:
                raise TableError(
                    f"Row {r}, column {c} holds a control character Excel cannot store: "
                    f"{value!r}"
                ) from e
            # Force text: a string such as "=A1" or "1" must stay a string.
            cell.data_type = "s"
            cell.number_format = "@"
            widths[c] = max(widths.get(c, 0), min(len(value), 60))
    for c, width in widths.items():
        sheet.column_dimensions[openpyxl.utils.get_column_letter(c)].width = width + 2
    sheet.freeze_panes = "A2"
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


# ---------------------------------------------------------------- public


def _trim(rows: list[list[str]]) -> list[list[str]]:
    """Drop empty rows at the end. A row in the middle stays, so row numbers hold."""
    while rows and not any(cell != "" for cell in rows[-1]):
        rows.pop()
    return rows


def read_rows(path: Path | str) -> list[list[str]]:
    """All rows of a table as lists of text. Rows can differ in length (tsv)."""
    path = Path(path)
    kind = _kind(path)
    if not path.is_file():
        raise TableError(f"{path} does not exist.")
    return _trim(_read_xlsx(path) if kind == ".xlsx" else _read_tsv(path))


def write_rows(path: Path | str, rows: Sequence[Sequence[str]]) -> None:
    """Write rows as an xlsx or tsv table, replacing the file atomically.

    Every value must already be text: a number here is a bug of the caller and
    raises TableError, so it can never end up as a number in a cell.
    """
    path = Path(path)
    kind = _kind(path)
    for r, row in enumerate(rows, 1):
        for c, value in enumerate(row, 1):
            if not isinstance(value, str):
                raise TableError(
                    f"Row {r}, column {c}: expected text, got {type(value).__name__}"
                )
    data = _write_xlsx(path, rows) if kind == ".xlsx" else _write_tsv(path, rows)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, suffix=".tmp", prefix=path.stem + "_")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        Path(tmp).replace(path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def read_records(path: Path | str) -> list[dict[str, str]]:
    """Rows as dicts keyed by the header row.

    Raises TableError for an empty table, an empty or repeated header, and a
    row with a value beyond the header columns. Short rows are padded with "".
    """
    path = Path(path)
    rows = read_rows(path)
    if not rows:
        raise TableError(f"{path.name} is empty.")
    header = [h.strip() for h in rows[0]]
    while header and header[-1] == "":
        header.pop()
    if not header or "" in header:
        raise TableError(f"{path.name}: the first row must name every column.")
    if len(set(header)) != len(header):
        raise TableError(f"{path.name}: a column name is used twice in the first row.")
    records = []
    for number, row in enumerate(rows[1:], 2):
        extra = row[len(header):]
        if any(cell != "" for cell in extra):
            raise TableError(f"{path.name}, row {number}: a value stands right of the last column.")
        padded = list(row[:len(header)]) + [""] * (len(header) - len(row))
        records.append(dict(zip(header, padded, strict=True)))
    return records
