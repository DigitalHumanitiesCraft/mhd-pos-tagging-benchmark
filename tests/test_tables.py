"""Tests for tables.py: xlsx and tsv, every cell as text."""

from __future__ import annotations

import datetime

import openpyxl
import pytest

from mhd_pos_benchmark.tables import TableError, read_records, read_rows, write_rows

# Values a spreadsheet likes to reinterpret, plus the letters Excel mangles.
TRICKY = [
    "1", "00123", "=A1", "+x", "-1", "1e5", "TRUE", "2020-01-01", "1,5", "0x1F",
    "ſîn", "⸗", "rîter", "ë", "û", "a\tb", "a\nb", 'say "hi"', " lead", "trail ", "",
]


@pytest.fixture(params=["xlsx", "tsv"])
def suffix(request):
    return request.param


def _rows():
    return [["no", "word", "tag"], *([str(i), w, "NOM"] for i, w in enumerate(TRICKY, 1))]


class TestRoundTrip:
    def test_every_cell_comes_back_as_it_went_in(self, tmp_path, suffix):
        path = tmp_path / f"t.{suffix}"
        write_rows(path, _rows())
        assert read_rows(path) == _rows()

    def test_xlsx_cells_are_text_not_numbers_or_formulas(self, tmp_path):
        path = tmp_path / "t.xlsx"
        write_rows(path, _rows())
        sheet = openpyxl.load_workbook(path).active
        for row in sheet.iter_rows():
            for cell in row:
                if cell.value is not None:
                    assert cell.data_type == "s", cell.coordinate
                    assert cell.number_format == "@"

    def test_tsv_starts_with_a_bom_so_excel_reads_utf8(self, tmp_path):
        path = tmp_path / "t.tsv"
        write_rows(path, [["a", "ſîn"]])
        raw = path.read_bytes()
        assert raw.startswith(b"\xef\xbb\xbf")
        assert "ſîn".encode("utf-8") in raw

    def test_overwrites_atomically_and_leaves_no_temp_file(self, tmp_path, suffix):
        path = tmp_path / f"t.{suffix}"
        write_rows(path, [["a"], ["1"]])
        write_rows(path, [["b"], ["2"]])
        assert read_rows(path) == [["b"], ["2"]]
        assert [p.name for p in tmp_path.iterdir()] == [path.name]

    def test_a_number_given_to_write_is_an_error(self, tmp_path, suffix):
        with pytest.raises(TableError, match="expected text"):
            write_rows(tmp_path / f"t.{suffix}", [["a", 1]])  # type: ignore[list-item]

    def test_a_cell_beyond_the_xlsx_limit_is_an_error(self, tmp_path):
        with pytest.raises(TableError, match="longer than Excel"):
            write_rows(tmp_path / "t.xlsx", [["x" * 40000]])

    def test_a_control_character_is_an_error_in_xlsx(self, tmp_path):
        with pytest.raises(TableError, match="control character"):
            write_rows(tmp_path / "t.xlsx", [["a\x01"]])


class TestReadingWhatExcelMade:
    def _book(self, tmp_path, rows):
        path = tmp_path / "e.xlsx"
        book = openpyxl.Workbook()
        for row in rows:
            book.active.append(row)
        book.save(path)
        return path

    def test_numbers_become_text_without_a_decimal_point(self, tmp_path):
        path = self._book(tmp_path, [["n"], [1], [2.0], [1.5], ["x"]])
        assert read_rows(path) == [["n"], ["1"], ["2"], ["1.5"], ["x"]]

    @pytest.mark.parametrize(("value", "text"), [(2.0, "2"), (-3.0, "-3"), (0.25, "0.25"), (7, "7")])
    def test_cell_text_of_a_number(self, value, text):
        """A float 2.0 cannot be made through openpyxl, but Excel files can hold one."""
        from types import SimpleNamespace

        from mhd_pos_benchmark.tables import _cell_text

        assert _cell_text(SimpleNamespace(value=value, data_type="n", coordinate="A1")) == text

    def test_trailing_blank_lines_of_a_tsv_go(self, tmp_path):
        path = tmp_path / "t.tsv"
        path.write_bytes(b"a\tb\r\n1\t2\r\n\r\n\r\n")
        assert read_rows(path) == [["a", "b"], ["1", "2"]]
        path.write_bytes(b"a\tb\r\n\r\n1\t2\r\n")
        assert read_rows(path) == [["a", "b"], [], ["1", "2"]]

    def test_a_formula_is_refused(self, tmp_path):
        path = self._book(tmp_path, [["n"], ["=1+1"]])
        with pytest.raises(TableError, match=r"Cell A2 holds a formula"):
            read_rows(path)

    @pytest.mark.parametrize("value", [datetime.datetime(2020, 1, 1), datetime.date(2020, 1, 1),
                                       datetime.time(3, 4)])
    def test_a_date_is_refused(self, tmp_path, value):
        path = self._book(tmp_path, [["n"], [value]])
        with pytest.raises(TableError, match="date or time"):
            read_rows(path)

    def test_a_boolean_is_refused(self, tmp_path):
        path = self._book(tmp_path, [["n"], [True]])
        with pytest.raises(TableError, match="TRUE or FALSE"):
            read_rows(path)

    def test_two_sheets_are_refused(self, tmp_path):
        path = tmp_path / "two.xlsx"
        book = openpyxl.Workbook()
        book.active.append(["a"])
        book.create_sheet("second").append(["b"])
        book.save(path)
        with pytest.raises(TableError, match="2 sheets"):
            read_rows(path)

    def test_trailing_empty_rows_go_but_a_gap_in_the_middle_stays(self, tmp_path):
        path = self._book(tmp_path, [["a"], ["x"], [None], ["y"], [None], [None]])
        assert read_rows(path) == [["a"], ["x"], [""], ["y"]]

    def test_a_file_that_is_no_workbook_is_an_error(self, tmp_path):
        path = tmp_path / "bad.xlsx"
        path.write_bytes(b"not a zip")
        with pytest.raises(TableError, match="cannot be opened"):
            read_rows(path)


class TestTsvEncodings:
    def test_utf8_with_and_without_bom(self, tmp_path):
        for bom in (b"", b"\xef\xbb\xbf"):
            path = tmp_path / "t.tsv"
            path.write_bytes(bom + "a\tſîn\r\nb\tû\r\n".encode("utf-8"))
            assert read_rows(path) == [["a", "ſîn"], ["b", "û"]]

    @pytest.mark.parametrize("encoding", ["utf-16", "utf-16-be"])
    def test_utf16_as_excel_unicode_text(self, tmp_path, encoding):
        path = tmp_path / "t.tsv"
        data = "a\tſîn\r\n".encode(encoding)
        if encoding == "utf-16-be":
            data = b"\xfe\xff" + data  # a BOM, as Excel writes one
        path.write_bytes(data)
        assert read_rows(path) == [["a", "ſîn"]]

    def test_cp1252_is_refused_with_advice(self, tmp_path):
        path = tmp_path / "t.tsv"
        path.write_bytes("a\tNomen \u00e4".encode("cp1252"))
        with pytest.raises(TableError, match="neither UTF-8 nor UTF-16"):
            read_rows(path)

    def test_a_quoted_cell_with_a_line_break(self, tmp_path):
        path = tmp_path / "t.tsv"
        path.write_bytes('a\t"x\ny"\r\n'.encode("utf-8"))
        assert read_rows(path) == [["a", "x\ny"]]


class TestFilesAndRecords:
    def test_other_suffixes_and_missing_files(self, tmp_path):
        with pytest.raises(TableError, match=r"\.xlsx or \.tsv"):
            read_rows(tmp_path / "t.csv")
        with pytest.raises(TableError, match="does not exist"):
            read_rows(tmp_path / "nope.xlsx")

    def test_records_by_header(self, tmp_path, suffix):
        path = tmp_path / f"r.{suffix}"
        write_rows(path, [["word", "tag"], ["a", "N"], ["b"]])
        assert read_records(path) == [{"word": "a", "tag": "N"}, {"word": "b", "tag": ""}]

    def test_records_refuse_double_headers_and_stray_values(self, tmp_path):
        path = tmp_path / "r.tsv"
        write_rows(path, [["a", "a"], ["1", "2"]])
        with pytest.raises(TableError, match="used twice"):
            read_records(path)
        write_rows(path, [["a", "b"], ["1", "2", "3"]])
        with pytest.raises(TableError, match="row 2.*right of the last column"):
            read_records(path)
        write_rows(path, [["a", "", "b"], ["1", "2", "3"]])
        with pytest.raises(TableError, match="every column"):
            read_records(path)

    def test_an_empty_table_is_an_error(self, tmp_path):
        path = tmp_path / "r.tsv"
        path.write_bytes(b"")
        with pytest.raises(TableError, match="is empty"):
            read_records(path)
