"""Tests for plain_text.py: reading a transcription file and cutting it into rows and pieces.

All example words are invented. They only look like Middle High German.
"""

from __future__ import annotations

import pytest

from mhd_pos_benchmark.data.plain_text import (
    PlainTextError,
    cut_pieces,
    decode_text,
    parse_text,
    read_text_file,
    split_edges,
)


def _texts(text: str) -> list[str]:
    return [i.text for i in parse_text(text).items]


def _kinds(text: str) -> list[str]:
    return [i.kind for i in parse_text(text).items]


def _squeezed(text: str) -> str:
    return "".join(text.split())


class TestSplitting:
    def test_punctuation_at_the_edge_is_its_own_row(self):
        assert _texts("Dô sprach der rîter, „ſîn wort“.") == [
            "Dô", "sprach", "der", "rîter", ",", "„", "ſîn", "wort", "“.",
        ]
        assert _kinds("rîter,") == ["word", "punct"]

    def test_punctuation_is_not_sent_and_words_are(self):
        parsed = parse_text("vil ſchône, ſwert.")
        assert [i.sent for i in parsed.words] == ["vil", "ſchône", "ſwert"]

    def test_brackets_inside_a_word_stay(self):
        assert _texts("ge[ſehen]") == ["ge[ſehen]"]
        assert _texts("[ge]ſehen") == ["[ge]ſehen"]
        assert _texts("wi{n}t") == ["wi{n}t"]

    def test_brackets_around_a_whole_word_are_punctuation(self):
        assert _texts("(vil)") == ["(", "vil", ")"]
        assert _texts("[ſchône]") == ["[", "ſchône", "]"]
        assert _texts("(daz ſprach er)") == ["(", "daz", "ſprach", "er", ")"]

    def test_row_without_a_letter_is_kept_and_not_a_word(self):
        parsed = parse_text("12 unde ſîn")
        assert [(i.text, i.kind) for i in parsed.items] == [
            ("12", "other"), ("unde", "word"), ("ſîn", "word"),
        ]
        assert [i.text for i in parse_text("12.").items] == ["12", "."]

    def test_only_punctuation_has_no_words(self):
        parsed = parse_text("... ,, ?!")
        assert [i.kind for i in parsed.items] == ["punct", "punct", "punct"]
        assert parsed.words == []

    def test_empty_and_blank_text_has_no_rows(self):
        assert parse_text("").items == []
        assert parse_text("  \n\n \t ").items == []

    def test_a_symbol_for_et_is_a_word(self):
        parsed = parse_text("man ⁊ wîp & kint")
        assert [i.text for i in parsed.words] == ["man", "⁊", "wîp", "&", "kint"]

    def test_split_edges_gives_back_the_chunk(self):
        for chunk in ["(vil)", "ge[ſehen]", "..", "\u201ewort\u201c.", "a", "wort,)"]:
            assert "".join(split_edges(chunk)) == chunk


class TestLinesAndMarks:
    def test_line_numbers_of_rows(self):
        parsed = parse_text("eins zwei\n\ndrî\r\nvier\rfünf")
        assert [(i.text, i.line) for i in parsed.items] == [
            ("eins", 1), ("zwei", 1), ("drî", 3), ("vier", 4), ("fünf", 5),
        ]

    def test_blank_lines_make_no_rows(self):
        assert _texts("\n\neins\n\n\nzwei\n") == ["eins", "zwei"]

    @pytest.mark.parametrize("mark", ["⸗", "-", "=", "¬"])
    def test_hyphen_mark_joins_the_next_line(self, mark):
        parsed = parse_text(f"unde heili{mark}\ngo man")
        assert [i.text for i in parsed.items] == ["unde", f"heili{mark}go", "man"]
        joined = parsed.items[1]
        assert joined.sent == "heiligo"
        assert joined.line == 1 and joined.end_line == 2
        assert parsed.joined == 1

    def test_punctuation_after_the_joined_word_stays_its_own_row(self):
        parsed = parse_text("unde heili⸗\ngo, man")
        assert [i.text for i in parsed.items] == ["unde", "heili⸗go", ",", "man"]
        assert parsed.items[2].line == 2
        assert parsed.items[2].attached

    def test_joined_word_with_punctuation_before_it(self):
        parsed = parse_text("er sprach: (heili⸗\ngo) man")
        assert [i.text for i in parsed.items] == [
            "er", "sprach", ":", "(", "heili⸗go", ")", "man",
        ]

    def test_word_over_three_lines(self):
        parsed = parse_text("hei-\nli⸗\ngo ſprach")
        assert [i.text for i in parsed.items] == ["hei-li⸗go", "ſprach"]
        assert parsed.items[0].sent == "heiligo"
        assert parsed.items[0].end_line == 3
        assert parsed.joined == 2

    def test_mark_in_the_middle_of_a_line_is_not_a_join(self):
        parsed = parse_text("heili⸗ go\nman")
        assert [i.text for i in parsed.items] == ["heili", "⸗", "go", "man"]
        assert parsed.joined == 0

    @pytest.mark.parametrize("text", [
        "heili⸗\n\ngo",          # a blank line between
        "heili⸗\n12 go",          # a line number in between
        "heili⸗\n(go",            # the next line starts with punctuation
        "heili⸗",                 # the end of the text
    ])
    def test_mark_without_a_following_word_is_left_alone(self, text):
        parsed = parse_text(text)
        assert parsed.joined == 0
        assert parsed.unjoined == 1
        assert parsed.items[0].text == "heili"
        assert parsed.items[1].text == "⸗"

    def test_dash_alone_is_punctuation_not_a_mark(self):
        parsed = parse_text("er -\ngo")
        assert parsed.joined == 0 and parsed.unjoined == 0
        assert [i.text for i in parsed.items] == ["er", "-", "go"]

    def test_mark_followed_by_punctuation_is_not_a_join(self):
        parsed = parse_text("heili,-\ngo")
        assert parsed.joined == 0

    def test_question_mark_inside_a_word_is_reported(self):
        parsed = parse_text("er ſprach wi?t unde\nſ\ufffdn wort?")
        assert [(n, w) for n, w in parsed.suspicious] == [(1, "wi?t"), (2, "ſ\ufffdn")]

    def test_question_mark_at_the_end_is_normal(self):
        assert parse_text("wer ſprach daz?").suspicious == []

    def test_control_character_is_refused_with_its_line(self):
        with pytest.raises(PlainTextError, match="Line 2 .*U\\+0001"):
            parse_text("eins\nzw\x01ei")


class TestNothingIsLost:
    SAMPLES = [
        "Dô sprach der rîter, „ſîn wort“ ge[ſehen] (vil) [ſchône] ſwert.\n"
        "12 unde heili⸗\ngo, man (daz) =ab +x @y ⁊ ſtarc-\n\nwi?t ende-\n(x)\n",
        "ſ\u0364 o\u0364 u\u0364 ᵉ ꝛ ꝯ ſ̈ ſchône\u0323 ſîn\n",
        "\n\n  ...  \n",
        "a-\nb=\nc¬\nd⸗\ne",
    ]

    @pytest.mark.parametrize("text", SAMPLES)
    def test_rows_put_together_give_the_text_without_white_space(self, text):
        parsed = parse_text(text)
        assert "".join(i.text for i in parsed.items) == _squeezed(text)

    def test_no_character_is_normalised(self):
        # a precomposed and a decomposed letter, a long s, a superscript, a combining mark
        text = "\u00f4 o\u0302 ſ \u1d49 u\u0364 \u2e17"
        assert [i.text for i in parse_text(text).items] == [
            "\u00f4", "o\u0302", "ſ", "\u1d49", "u\u0364", "\u2e17",
        ]

    def test_row_numbers_run_without_a_gap(self):
        parsed = parse_text("eins, zwei (drî)\nvier")
        assert [i.number for i in parsed.items] == list(range(1, len(parsed.items) + 1))


class TestReading:
    TEXT = "Dô sprach der rîter ſîn wort.\nVil ſchône\n"

    def test_utf8(self):
        assert decode_text(self.TEXT.encode("utf-8"), "t.txt") == self.TEXT

    def test_utf8_with_bom_loses_only_the_bom(self):
        assert decode_text(b"\xef\xbb\xbf" + self.TEXT.encode("utf-8"), "t.txt") == self.TEXT

    @pytest.mark.parametrize("encoding", ["utf-16-le", "utf-16-be"])
    def test_utf16_with_bom(self, encoding):
        bom = b"\xff\xfe" if encoding.endswith("le") else b"\xfe\xff"
        assert decode_text(bom + self.TEXT.encode(encoding), "t.txt") == self.TEXT

    def test_wrong_encoding_is_refused_with_the_line(self):
        raw = "eins\nzwei\nschöne".encode("cp1252")
        with pytest.raises(PlainTextError, match="not saved as UTF-8.*line 3"):
            decode_text(raw, "t.txt")

    def test_utf16_without_bom_is_refused(self):
        with pytest.raises(PlainTextError, match="UTF-16 without a byte order mark"):
            decode_text("Dô sprach".encode("utf-16-le"), "t.txt")

    def test_utf32_is_refused(self):
        with pytest.raises(PlainTextError, match="UTF-32"):
            decode_text("Dô".encode("utf-32"), "t.txt")

    def test_empty_file_reads_as_empty_text(self, tmp_path):
        path = tmp_path / "leer.txt"
        path.write_bytes(b"")
        assert read_text_file(path) == ""

    def test_missing_file_has_a_plain_message(self, tmp_path):
        with pytest.raises(PlainTextError, match="cannot be read"):
            read_text_file(tmp_path / "nicht-da.txt")


def _text_of(n_words: int, every: int = 10) -> str:
    words = []
    for i in range(1, n_words + 1):
        words.append(f"wort{i}" + ("." if i % every == 0 else ""))
    return " ".join(words)


class TestPieces:
    def test_short_text_is_one_piece(self):
        parsed = parse_text(_text_of(20))
        assert [len(p) for p in cut_pieces(parsed.items, 50)] == [20]

    def test_pieces_end_at_a_punctuation_mark(self):
        parsed = parse_text(_text_of(95))
        pieces = cut_pieces(parsed.items, 33)
        assert [len(p) for p in pieces] == [30, 30, 30, 5]
        for piece in pieces[:-1]:
            assert parsed.items[piece[-1] + 1].kind == "punct"

    def test_pieces_end_at_a_line_end(self):
        lines = "\n".join(" ".join(f"w{n}x{k}" for k in range(8)) for n in range(10))
        parsed = parse_text(lines)
        pieces = cut_pieces(parsed.items, 30)
        assert [len(p) for p in pieces] == [24, 24, 24, 8]
        for piece in pieces[:-1]:
            nxt = parsed.items[piece[-1]].end_line
            assert parsed.items[piece[-1] + 1].line == nxt + 1

    def test_no_place_to_cut_gives_a_hard_cut(self):
        parsed = parse_text(" ".join(f"w{k}" for k in range(25)))
        assert [len(p) for p in cut_pieces(parsed.items, 10)] == [10, 10, 5]

    def test_a_cut_that_would_leave_half_the_limit_or_less_is_not_used(self):
        # the only mark is after word 3, far below half of 20
        parsed = parse_text("a b c. " + " ".join(f"w{k}" for k in range(40)))
        assert [len(p) for p in cut_pieces(parsed.items, 20)] == [20, 20, 3]

    def test_every_word_is_in_exactly_one_piece_in_order(self):
        parsed = parse_text(_text_of(1000, every=7))
        flat = [k for piece in cut_pieces(parsed.items, 64) for k in piece]
        assert flat == [k for k, i in enumerate(parsed.items) if i.taggable]

    def test_default_limit_is_1500_words(self):
        parsed = parse_text(_text_of(3100))
        sizes = [len(p) for p in cut_pieces(parsed.items)]
        assert max(sizes) <= 1500
        assert sum(sizes) == 3100
        assert len(sizes) == 3

    def test_changing_a_word_leaves_the_other_pieces_alone(self):
        before = parse_text(_text_of(90))
        words = _text_of(90).replace("wort45.", "ander45.")
        after = parse_text(words)
        assert cut_pieces(before.items, 33) == cut_pieces(after.items, 33)

    def test_a_joined_word_counts_once(self):
        parsed = parse_text("eins zwei hei⸗\nli drî")
        assert [len(p) for p in cut_pieces(parsed.items, 10)] == [4]

    def test_no_words_no_pieces(self):
        assert cut_pieces(parse_text("... ,").items) == []

    def test_limit_below_one_is_an_error(self):
        with pytest.raises(ValueError):
            cut_pieces([], 0)
