"""Tests for the decide step: choices of a person turned into the final table.

The keys and tables here are built by hand, so each case is a few rows that can
be read at a glance. The words are invented.
"""

from __future__ import annotations

import json

import pytest
from click.testing import CliRunner

from mhd_pos_benchmark import tagging
from mhd_pos_benchmark.cli import cli
from mhd_pos_benchmark.tables import read_rows, write_rows
from mhd_pos_benchmark.tagging import DecideError, apply_decisions, sign_test_p

MODELS = {"A": "claude:opus", "B": "codex:gpt-x"}


def make_key(disputes, agreed=(), name="text"):
    """`disputes`: (word, tag_a, tag_b, first). `agreed`: (word, tag) rows both models share."""
    rows, listed = [], []
    for word, tag in agreed:
        rows.append({"no": len(rows) + 1, "line": 1, "word": word, "sent_as": "",
                     "tag_a": tag, "tag_b": tag})
    for word, tag_a, tag_b, first in disputes:
        rows.append({"no": len(rows) + 1, "line": 2, "word": word, "sent_as": "",
                     "tag_a": tag_a, "tag_b": tag_b})
        listed.append({"no": len(rows), "first": first})
    return {"format": tagging.DECIDE_FORMAT, "name": name, "models": MODELS, "tagset": "mhdbdb",
            "disputes": listed, "rows": rows}


def make_sheet(key, choices):
    """The table of the key as the tag command writes it, with `choices` filled in."""
    first = {d["no"]: d["first"] for d in key["disputes"]}
    sheet = [list(tagging.DECIDE_HEADER)]
    for row, choice in zip((r for r in key["rows"] if r["no"] in first), choices, strict=True):
        a, b = row["tag_a"], row["tag_b"]
        one, two = (a, b) if first[row["no"]] == "A" else (b, a)
        sheet.append([str(row["no"]), str(row["line"]), "", row["word"], "", one, two, choice])
    return sheet


def records_of(sheet):
    header = sheet[0]
    return [dict(zip(header, row, strict=True)) for row in sheet[1:]]


class TestSignTest:
    def test_known_values(self):
        assert sign_test_p(0, 0) == 1.0
        assert sign_test_p(3, 1) == pytest.approx(0.625)
        assert sign_test_p(6, 0) == pytest.approx(0.03125)
        assert sign_test_p(5, 0) == pytest.approx(0.0625)
        assert sign_test_p(10, 10) == 1.0
        assert sign_test_p(1, 5) == sign_test_p(5, 1)

    def test_never_above_one(self):
        assert sign_test_p(1, 1) == 1.0


class TestTurningAnswersBack:
    DISPUTES = [
        ("ſprach", "VRB", "NOM", "A"),   # answer 1 is A
        ("vil", "ADV", "ADJ", "B"),      # answer 1 is B
        ("ſwert", "NOM", "ADJ", "A"),
        ("man", "PRO", "NOM", "B"),
    ]

    def test_swapped_answers_are_credited_to_the_right_model(self):
        key = make_key(self.DISPUTES, agreed=[("Dô", "ADV")])
        # 1 -> A (VRB), 1 -> B (ADJ), 2 -> B (ADJ), 2 -> A (PRO)
        result = apply_decisions(records_of(make_sheet(key, ["1", "1", "2", "2"])), key, "t")
        tags = {r[2]: (r[4], r[5]) for r in result.final_rows[1:]}
        assert tags == {
            "Dô": ("ADV", "both models"),
            "ſprach": ("VRB", "your choice"),
            "vil": ("ADJ", "your choice"),
            "ſwert": ("ADJ", "your choice"),
            "man": ("PRO", "your choice"),
        }
        assert (result.right_a, result.right_b) == (2, 2)

    def test_the_same_choice_means_the_other_model_after_a_swap(self):
        key = make_key([("ſprach", "VRB", "NOM", "A"), ("vil", "ADV", "ADJ", "B")])
        result = apply_decisions(records_of(make_sheet(key, ["1", "1"])), key, "t")
        assert (result.right_a, result.right_b) == (1, 1)
        assert [r[4] for r in result.final_rows[1:]] == ["VRB", "ADJ"]

    def test_final_table_keeps_every_row_in_order(self):
        key = make_key(self.DISPUTES, agreed=[("Dô", "ADV"), (".", "")])
        result = apply_decisions(records_of(make_sheet(key, ["1"] * 4)), key, "t")
        assert [r[0] for r in result.final_rows[1:]] == ["1", "2", "3", "4", "5", "6"]
        assert result.final_rows[0] == ["no", "line", "word", "sent_as", "tag", "source"]
        assert result.final_rows[2][4:] == ["", ""]  # punctuation: no tag, no source


class TestCounting:
    def test_open_zero_and_chosen(self):
        key = make_key([("a", "VRB", "NOM", "A")] * 4, agreed=[("x", "ADV")] * 6)
        result = apply_decisions(records_of(make_sheet(key, ["1", "2", "0", ""])), key, "t")
        assert (result.right_a, result.right_b, result.neither, result.open_count) == (1, 1, 1, 1)
        assert result.words == 10 and result.disputes == 4
        assert tagging.verdict_sentence(result) is None
        assert tagging.count_sentence(result) == (
            "claude:opus was right on 1, codex:gpt-x on 1, neither on 1, 1 open. "
            "On this text that is no gap."
        )
        marked = [r for r in result.final_rows[1:] if r[5] in ("open", "neither is right")]
        assert [r[4] for r in marked] == ["", ""]

    def test_the_sentence_of_the_plan(self):
        # punctuation rows have no tag and are not words
        key = make_key([("a", "VRB", "NOM", "A")] * 50,
                       agreed=[("x", "ADV")] * 2950 + [(".", "")] * 40)
        choices = ["1"] * 24 + ["2"] * 15 + ["0"] * 6 + [""] * 5
        result = apply_decisions(records_of(make_sheet(key, choices)), key, "t")
        assert tagging.count_sentence(result) == (
            "claude:opus was right on 24, codex:gpt-x on 15, neither on 6, 5 open. "
            "On this text that is 9 words in 3,000."
        )

    def test_a_gap_of_one_word_is_not_plural(self):
        key = make_key([("a", "VRB", "NOM", "A")] * 3, agreed=[("x", "ADV")] * 7)
        result = apply_decisions(records_of(make_sheet(key, ["1", "1", "2"])), key, "t")
        assert tagging.count_sentence(result).endswith("that is 1 word in 10.")

    def test_a_clear_difference_names_the_better_model(self):
        key = make_key([("a", "VRB", "NOM", "A")] * 40)
        result = apply_decisions(records_of(make_sheet(key, ["1"] * 30 + ["2"] * 10)), key, "t")
        assert tagging.verdict_sentence(result) == (
            "On this text the tags of claude:opus were right more often."
        )

    def test_a_clear_difference_for_the_second_model(self):
        key = make_key([("a", "VRB", "NOM", "A")] * 40)
        result = apply_decisions(records_of(make_sheet(key, ["2"] * 30 + ["1"] * 10)), key, "t")
        assert "codex:gpt-x were right more often" in tagging.verdict_sentence(result)

    def test_a_small_difference_is_too_close(self):
        key = make_key([("a", "VRB", "NOM", "A")] * 39)
        result = apply_decisions(records_of(make_sheet(key, ["1"] * 24 + ["2"] * 15)), key, "t")
        assert tagging.verdict_sentence(result) == "That is too close to prefer one."

    def test_a_tie_is_too_close(self):
        key = make_key([("a", "VRB", "NOM", "A")] * 6)
        result = apply_decisions(records_of(make_sheet(key, ["1"] * 3 + ["2"] * 3)), key, "t")
        assert tagging.verdict_sentence(result) == "That is too close to prefer one."
        assert "no gap" in tagging.count_sentence(result)

    def test_everything_open_gives_no_verdict(self):
        key = make_key([("a", "VRB", "NOM", "A")] * 3)
        result = apply_decisions(records_of(make_sheet(key, ["", "", ""])), key, "t")
        assert result.open_count == 3 and tagging.verdict_sentence(result) is None


class TestWhatIsRefused:
    KEY = make_key([("ſprach", "VRB", "NOM", "A"), ("vil", "ADV", "ADJ", "B")])

    @pytest.mark.parametrize("bad", ["3", "x", "1,5", "yes", "-1"])
    def test_invalid_choice(self, bad):
        with pytest.raises(DecideError, match="not 1, 2 or 0.*row 3"):
            apply_decisions(records_of(make_sheet(self.KEY, ["1", bad])), self.KEY, "t")

    def test_spaces_around_a_choice_are_fine(self):
        result = apply_decisions(
            records_of(make_sheet(self.KEY, [" 1 ", "2 "])), self.KEY, "t")
        assert result.right_a + result.right_b == 2

    def test_a_table_of_another_run(self):
        other = make_key([("anders", "VRB", "NOM", "A"), ("wort", "ADV", "ADJ", "B")])
        with pytest.raises(DecideError, match="does not match the key file"):
            apply_decisions(records_of(make_sheet(other, ["1", "1"])), self.KEY, "t")

    def test_a_table_with_fewer_rows(self):
        sheet = make_sheet(self.KEY, ["1", "1"])
        with pytest.raises(DecideError, match="does not belong to text-decide-key.json"):
            apply_decisions(records_of(sheet[:2]), self.KEY, "t")

    def test_a_table_with_an_extra_row(self):
        sheet = make_sheet(self.KEY, ["1", "1"])
        sheet.append(["99", "9", "", "extra", "", "VRB", "NOM", "1"])
        with pytest.raises(DecideError, match="does not belong"):
            apply_decisions(records_of(sheet), self.KEY, "t")

    def test_a_changed_answer(self):
        sheet = make_sheet(self.KEY, ["1", "1"])
        sheet[1][5] = "ADJ"
        with pytest.raises(DecideError, match="row 2 does not match the key file"):
            apply_decisions(records_of(sheet), self.KEY, "t")

    def test_a_swapped_answer_order_is_a_mismatch(self):
        sheet = make_sheet(self.KEY, ["1", "1"])
        sheet[1][5], sheet[1][6] = sheet[1][6], sheet[1][5]
        with pytest.raises(DecideError, match="does not match the key file"):
            apply_decisions(records_of(sheet), self.KEY, "t")

    def test_a_number_twice(self):
        sheet = make_sheet(self.KEY, ["1", "1"])
        sheet[2][0] = sheet[1][0]
        with pytest.raises(DecideError, match="appears twice"):
            apply_decisions(records_of(sheet), self.KEY, "t")

    def test_a_missing_column(self):
        sheet = make_sheet(self.KEY, ["1", "1"])
        sheet[0][7] = "choice"
        with pytest.raises(DecideError, match="no column your_choice"):
            apply_decisions(records_of(sheet), self.KEY, "t")


class TestTheCommand:
    def setup_files(self, tmp_path, key, choices, name="text"):
        write_rows(tmp_path / f"{name}-decide.xlsx", make_sheet(key, choices))
        tagging.write_key(tmp_path / f"{name}-decide-key.json", key)
        return tmp_path / f"{name}-decide.xlsx"

    def run(self, *args):
        return CliRunner().invoke(cli, ["decide", *[str(a) for a in args]])

    def test_complete_decisions(self, tmp_path):
        key = make_key([("ſprach", "VRB", "NOM", "A")] * 6 + [("vil", "ADV", "ADJ", "B")] * 6)
        table = self.setup_files(tmp_path, key, ["1"] * 12)  # answer 1 is A for six, B for six
        result = self.run(table)
        print(result.output)
        assert result.exit_code == 0, result.output
        assert "claude:opus was right on 6, codex:gpt-x on 6, neither on 0, 0 open." in result.output
        assert "too close to prefer one" in result.output
        assert "Words that come back often can skew this count" in result.output
        assert (tmp_path / "text-final.xlsx").exists()

    def test_open_rows_leave_a_marked_table_and_no_verdict(self, tmp_path):
        key = make_key([("ſprach", "VRB", "NOM", "A")] * 3)
        table = self.setup_files(tmp_path, key, ["1", "", "0"])
        result = self.run(table)
        assert result.exit_code == 0, result.output
        assert "1 open" in result.output and "too close" not in result.output
        assert "more often" not in result.output
        sources = [r[5] for r in read_rows(tmp_path / "text-final.xlsx")[1:]]
        assert sources == ["your choice", "open", "neither is right"]

    def test_invalid_choice_writes_nothing(self, tmp_path):
        key = make_key([("ſprach", "VRB", "NOM", "A")] * 2)
        table = self.setup_files(tmp_path, key, ["1", "zwei"])
        result = self.run(table)
        assert result.exit_code == 1
        assert "not 1, 2 or 0" in result.output and "row 3" in result.output
        assert not (tmp_path / "text-final.xlsx").exists()

    def test_missing_key_file(self, tmp_path):
        key = make_key([("ſprach", "VRB", "NOM", "A")])
        table = self.setup_files(tmp_path, key, ["1"])
        (tmp_path / "text-decide-key.json").unlink()
        result = self.run(table)
        assert result.exit_code == 1
        assert "The key file text-decide-key.json is missing" in result.output
        assert "--key" in result.output
        assert not (tmp_path / "text-final.xlsx").exists()

    def test_key_from_another_run(self, tmp_path):
        key = make_key([("ſprach", "VRB", "NOM", "A"), ("vil", "ADV", "ADJ", "B")])
        table = self.setup_files(tmp_path, key, ["1", "1"])
        other = make_key([("anders", "VRB", "NOM", "A"), ("wort", "ADV", "ADJ", "B")])
        (tmp_path / "text-decide-key.json").unlink()
        tagging.write_key(tmp_path / "text-decide-key.json", other)
        result = self.run(table)
        assert result.exit_code == 1
        assert "does not match the key file" in result.output
        assert not (tmp_path / "text-final.xlsx").exists()

    def test_key_with_other_rows(self, tmp_path):
        key = make_key([("ſprach", "VRB", "NOM", "A"), ("vil", "ADV", "ADJ", "B")])
        table = self.setup_files(tmp_path, key, ["1", "1"])
        smaller = make_key([("ſprach", "VRB", "NOM", "A")])
        (tmp_path / "text-decide-key.json").unlink()
        tagging.write_key(tmp_path / "text-decide-key.json", smaller)
        result = self.run(table)
        assert result.exit_code == 1 and "does not belong" in result.output

    def test_damaged_key_file(self, tmp_path):
        key = make_key([("ſprach", "VRB", "NOM", "A")])
        table = self.setup_files(tmp_path, key, ["1"])
        (tmp_path / "text-decide-key.json").write_text("{not json", encoding="utf-8")
        result = self.run(table)
        assert result.exit_code == 1 and "cannot be used" in result.output

    def test_key_with_a_missing_field(self, tmp_path):
        key = make_key([("ſprach", "VRB", "NOM", "A")])
        table = self.setup_files(tmp_path, key, ["1"])
        damaged = json.loads((tmp_path / "text-decide-key.json").read_text(encoding="utf-8"))
        del damaged["rows"][0]["tag_b"]
        (tmp_path / "text-decide-key.json").write_text(json.dumps(damaged), encoding="utf-8")
        result = self.run(table)
        assert result.exit_code == 1 and "is damaged" in result.output

    def test_key_option_names_another_place(self, tmp_path):
        key = make_key([("ſprach", "VRB", "NOM", "A")])
        table = self.setup_files(tmp_path, key, ["1"])
        moved = tmp_path / "elsewhere.json"
        (tmp_path / "text-decide-key.json").replace(moved)
        assert self.run(table).exit_code == 1
        assert self.run(table, "--key", moved).exit_code == 0

    def test_choices_typed_as_numbers_in_excel(self, tmp_path):
        import openpyxl

        key = make_key([("ſprach", "VRB", "NOM", "A"), ("vil", "ADV", "ADJ", "B")])
        table = self.setup_files(tmp_path, key, ["", ""])
        book = openpyxl.load_workbook(table)
        sheet = book.active
        sheet["H2"].value = 1        # a number cell, as Excel makes of a typed 1
        sheet["H3"].value = 1.0      # answer 1 of this row is model B
        book.save(table)
        result = self.run(table)
        assert result.exit_code == 0, result.output
        assert "claude:opus was right on 1, codex:gpt-x on 1" in result.output

    def test_table_saved_as_tsv(self, tmp_path):
        key = make_key([("ſprach", "VRB", "NOM", "A")])
        tagging.write_key(tmp_path / "text-decide-key.json", key)
        table = tmp_path / "text-decide.tsv"
        write_rows(table, make_sheet(key, ["2"]))
        result = self.run(table)
        assert result.exit_code == 0, result.output
        assert "codex:gpt-x on 1" in result.output

    def test_table_without_the_ending_decide(self, tmp_path):
        key = make_key([("ſprach", "VRB", "NOM", "A")], name="mein")
        write_rows(tmp_path / "mein.xlsx", make_sheet(key, ["1"]))
        tagging.write_key(tmp_path / "mein-decide-key.json", key)
        result = self.run(tmp_path / "mein.xlsx")
        assert result.exit_code == 0, result.output
        assert (tmp_path / "mein-final.xlsx").exists()

    def test_every_route_of_the_models_names_a_company(self):
        from mhd_pos_benchmark import modelspec

        assert set(modelspec.all_routes()) == set(tagging.COMPANIES)
