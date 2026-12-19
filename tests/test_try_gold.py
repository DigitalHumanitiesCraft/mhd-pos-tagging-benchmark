"""The command `mhd-bench try --gold`: own gold standard, tag list, ReM folder, verdict, results.

Fake models only. The real adapters and the real programs are never started.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
from click.testing import CliRunner

from mhd_pos_benchmark import cli as cli_module
from mhd_pos_benchmark import cli_try, gold_trial, tagging, trial
from mhd_pos_benchmark.adapters.prompt_template import make_tagset
from mhd_pos_benchmark.modelspec import parse_model_specs
from mhd_pos_benchmark.preselect import Preselection
from tests.fakes_try import World
from tests.gold_helpers import (
    HITS,
    behaviour,
    make_rows,
    rem_xml,
    truth_of,
    write_table,
)

ROOT = Path(__file__).resolve().parent.parent
MODELS = "claude:a,codex:b"


@pytest.fixture
def world(monkeypatch):
    w = World()
    w.tagsets = []

    def factory(spec, settings, cache_dir, tracker=None, tagset=None):
        w.tagsets.append(tagset)
        return w.factory(spec, settings, cache_dir)

    monkeypatch.setattr(trial, "make_trial_adapter", factory)
    monkeypatch.setattr(cli_try, "_discover", lambda: Preselection())
    monkeypatch.setattr(cli_try, "_stdin_is_terminal", lambda: False)
    return w


def invoke(args, input=None):
    return CliRunner().invoke(cli_module.cli, ["try", *args, "--resamples", "300"], input=input)


def gold(table, models=MODELS, *more):
    return invoke(["--gold", str(table), "--models", models, "--yes", *more])


def teach(world, rows, a=None, b=40, c=None):
    """claude:a wrong on every `a`-th word, codex:b every `b`-th, claude:c every `c`-th."""
    truth = truth_of(rows)
    world.behaviour["claude:a"] = behaviour(truth, a)
    world.behaviour["codex:b"] = behaviour(truth, b)
    world.behaviour["claude:c"] = behaviour(truth, c)
    return truth


def summary_of(table):
    found = list(Path(table).parent.glob("tested/*/*/summary.json"))
    assert len(found) == 1, found
    return json.loads(found[0].read_text(encoding="utf-8"))


def table_of(tmp_path, rows, name="my-gold.xlsx", keep=("word", "tag", "text")):
    return write_table(tmp_path / name, rows, keep=keep)


# ---------------------------------------------------------------------------
# The table
# ---------------------------------------------------------------------------


class TestTable:
    def test_empty_tags_are_sent_but_not_counted_and_bare_marks_are_not_sent(self, world, tmp_path):
        rows = make_rows(40, untagged=(3, 4, 5))
        table = table_of(tmp_path, rows, keep=("word", "tag"))
        teach(world, rows)
        seen = []
        world.behaviour["claude:a"] = behaviour(truth_of(rows), None, seen)
        result = gold(table, "claude:a")
        assert result.exit_code == 0, result.output
        assert len(seen) == 1
        forms = seen[0][1]
        assert len(forms) == 40, "all 40 words are sent, also the 3 without a tag"
        assert "." not in forms and {"w3", "w4", "w5"} <= set(forms)
        assert "Words sent to each model: 40. Words counted: 37," in result.output
        assert "Punctuation marks without a tag are not sent (5)." in result.output
        assert "ReM" not in result.output
        assert "Words without a tag are sent too, but they are not counted." in result.output
        data = summary_of(table)
        assert data["gold"]["words_sent"] == 40 and data["gold"]["words_counted"] == 37
        assert data["models"][0]["counted"] == 37

    def test_a_mark_with_a_tag_is_sent_and_counted(self, world, tmp_path):
        rows = make_rows(16)
        rows = [[w, "NOM" if w == "." else t, x, s] for w, t, x, s in rows]
        table = table_of(tmp_path, rows, keep=("word", "tag"))
        teach(world, rows)
        seen = []
        world.behaviour["claude:a"] = behaviour(truth_of(rows), None, seen)
        result = gold(table, "claude:a")
        assert result.exit_code == 0, result.output
        assert seen[0][1].count(".") == 2
        assert "Words counted: 18," in result.output

    def test_column_names_in_any_case_and_other_columns_are_ignored(self, world, tmp_path):
        rows = make_rows(24)
        table = tmp_path / "g.tsv"
        write_table(table, [[r[0], r[1], "x", "note"] for r in rows],
                    header=("Word", "TAG", "Comment", "Notes"))
        teach(world, rows)
        result = gold(table, "claude:a")
        assert result.exit_code == 0, result.output
        assert "from g.tsv." in result.output

    def test_a_missing_column_names_the_columns_that_were_found(self, world, tmp_path):
        table = tmp_path / "g.xlsx"
        write_table(table, [["a", "b"]], header=("form", "pos"))
        result = gold(table, "claude:a")
        assert result.exit_code == 1
        assert "g.xlsx: the table needs the columns word and tag. Found: form, pos. Missing: word and tag." in result.output
        assert world.requests == []

    def test_only_one_missing_column_is_named(self, world, tmp_path):
        table = tmp_path / "g.xlsx"
        write_table(table, [["a", "b"]], header=("word", "pos"))
        result = gold(table, "claude:a")
        assert "Found: word, pos. Missing: tag." in result.output
        assert world.requests == []

    def test_a_column_named_twice_in_other_case_is_refused(self, world, tmp_path):
        table = tmp_path / "g.tsv"
        write_table(table, [["a", "NOM", "NOM"]], header=("word", "tag", "TAG"))
        result = gold(table, "claude:a")
        assert result.exit_code == 1 and "tag and TAG" in result.output
        assert world.requests == []

    def test_a_tag_without_a_word_names_its_row(self, world, tmp_path):
        rows = [["a", "NOM"], ["", "VRB"]]
        table = tmp_path / "g.tsv"
        write_table(table, rows, header=("word", "tag"))
        result = gold(table, "claude:a")
        assert result.exit_code == 1
        assert "g.tsv, row 3: the tag VRB has no word." in result.output

    def test_no_tag_in_the_whole_table_is_said_before_any_request(self, world, tmp_path):
        rows = make_rows(20, untagged=range(1, 21))
        table = table_of(tmp_path, rows, keep=("word", "tag"))
        result = gold(table, "claude:a")
        assert result.exit_code == 1
        assert "the column tag is empty in every row" in result.output
        assert "Nothing was sent." in result.output and world.requests == []

    def test_a_text_without_a_single_tag_is_left_out_and_not_sent(self, world, tmp_path):
        rows = make_rows(30, "one") + make_rows(30, "two", untagged=range(1, 31)) + make_rows(30, "three")
        table = table_of(tmp_path, rows)
        teach(world, rows)
        seen = []
        world.behaviour["claude:a"] = behaviour(truth_of(rows), None, seen)
        result = gold(table, "claude:a")
        assert result.exit_code == 0, result.output
        assert sorted(title for title, _ in seen) == ["one", "three"]
        assert "to tag 2 texts from my-gold.xlsx." in result.output
        assert "Left out, because no word has a tag: two. They are not sent." in result.output
        assert summary_of(table)["gold"]["left_out"] == ["two"]

    def test_a_table_with_21_texts_runs_and_the_statistics_skip_the_exact_text_test(self, world, tmp_path):
        rows = []
        for i in range(1, 22):
            rows += make_rows(40, f"t{i:02d}")
        table = table_of(tmp_path, rows)
        teach(world, rows, a=None, b=10)
        result = gold(table)
        assert result.exit_code == 0, result.output
        assert "to tag 21 texts" in result.output
        data = summary_of(table)
        assert data["statistics"]["documents"] == 21
        assert len(data["gold"]["texts"]) == 21
        assert data["models"][1]["verdict"] in ("clearly behind", gold_trial.NOT_ENOUGH)

    def test_without_a_column_text_the_file_name_is_the_name_of_the_text(self, world, tmp_path):
        rows = make_rows(20)
        table = table_of(tmp_path, rows, keep=("word", "tag"))
        teach(world, rows)
        out = gold(table, "claude:a").output
        assert "claude:a: text 1 of 1 done (my-gold, 20 words" in out

    def test_a_text_name_that_comes_back_later_is_one_text(self, world, tmp_path):
        rows = make_rows(10, "a") + make_rows(10, "b") + make_rows(10, "a")
        rows = [[f"{r[0]}-{i}" if r[0] != "." else r[0], r[1], r[2], r[3]] for i, r in enumerate(rows)]
        table = table_of(tmp_path, rows)
        teach(world, rows)
        result = gold(table, "claude:a")
        assert "to tag 2 texts" in result.output

    def test_a_xlsx_and_a_tsv_with_the_same_name_do_not_share_results(self, world, tmp_path):
        rows = make_rows(20)
        teach(world, rows)
        one = table_of(tmp_path, rows, "same.xlsx", keep=("word", "tag"))
        two = table_of(tmp_path, rows, "same.tsv", keep=("word", "tag"))
        gold(one, "claude:a")
        before = len(world.requests)
        gold(two, "claude:a")
        assert len(world.requests) == before + 1
        assert sorted(p.name for p in (tmp_path / "tested").iterdir()) == ["same-tsv", "same-xlsx"]


class TestChangedBack:
    def test_a_word_changed_and_changed_back_keeps_the_time_of_its_answers(self, world, tmp_path):
        rows = make_rows(60)
        teach(world, rows)
        table = table_of(tmp_path, rows, keep=("word", "tag"))
        gold(table)
        state_file, = (tmp_path / "tested").glob("*/*/claude/a/try_state.json")
        state = json.loads(state_file.read_text(encoding="utf-8"))
        for record in state["documents"].values():
            record["seconds"] = 77.0
        state_file.write_text(json.dumps(state), encoding="utf-8")

        table.unlink()
        table_of(tmp_path, [["other", *rows[0][1:]], *rows[1:]], keep=("word", "tag"))
        before = len(world.requests)
        gold(table)
        assert len(world.requests) == before + 2, "a changed word is a new text for both models"
        assert summary_of(table)["models"][0]["seconds"] < 77

        table.unlink()
        table_of(tmp_path, rows, keep=("word", "tag"))
        out = gold(table).output
        assert len(world.requests) == before + 2, "the old answers are still there"
        assert "No text is sent." in out
        claude, = (m for m in summary_of(table)["models"] if m["name"] == "claude:a")
        assert claude["seconds"] == 77.0


class TestFewSentences:
    """An interval over sentences needs sentences. Without them nothing may be "practically equal"."""

    def test_a_long_text_with_one_mark_is_cut_into_groups(self, world, tmp_path):
        rows = make_rows(1500, mark_every=None) + [[".", "", "", ""]]
        teach(world, rows, a=None, b=125)
        table = table_of(tmp_path, rows, keep=("word", "tag"))
        out = gold(table).output
        assert "in 75 sentences" in out
        assert "A stretch of more than 40 words without a mark is cut into groups of 20 words." in out
        low, high = (summary_of(table)["models"][1][k] for k in ("range_low", "range_high"))
        assert low < high

    def test_a_sentence_of_40_words_stays_whole_and_one_of_41_does_not(self, world, tmp_path):
        for n, sentences in ((40, 2), (41, 4)):
            rows = make_rows(n, mark_every=n) + [["last", "NOM", "", ""]]
            got = gold_trial.read_table(table_of(tmp_path, rows, f"t{n}.xlsx", keep=("word", "tag")))
            assert got.sentences == sentences
            assert got.texts[0].long_cut is (n == 41)

    def test_many_texts_of_one_sentence_are_resampled_as_one_pool(self, world, tmp_path):
        rows = []
        for i in range(100):
            rows += make_rows(15, f"s{i:03d}", mark_every=15)
        truth = truth_of(rows)
        # codex:b is wrong on 12 words, all in the first 3 texts: 0.8 points, but badly spread
        bad = {f"s{i:03d}-w{j}" for i in range(3) for j in range(1, 5)}
        world.behaviour["claude:a"] = behaviour(truth)
        world.behaviour["codex:b"] = lambda doc, chunk: [
            ("ADV" if truth[t.form_diplomatic] != "ADV" else "NOM") if t.form_diplomatic in bad
            else truth[t.form_diplomatic] for t in doc.mappable_tokens]
        table = table_of(tmp_path, rows)
        out = gold(table).output
        data = summary_of(table)
        assert data["models"][1]["gap_points"] == 0.8
        assert data["models"][1]["gap_upper_points"] > 1
        assert data["models"][1]["verdict"] == trial.OPEN and data["use"] == []
        assert "practically equal" not in out

    def test_under_20_sentences_there_is_no_range_and_no_verdict(self, world, tmp_path):
        rows = [[f"w{i}", "NOM", "", str(1 + i // 100)] for i in range(1900)]
        truth = truth_of(rows)
        world.behaviour["claude:a"] = behaviour(truth)
        world.behaviour["codex:b"] = behaviour(truth, 3)
        table = table_of(tmp_path, rows, keep=("word", "tag", "sentence"))
        out = gold(table).output
        data = summary_of(table)
        assert data["models"][1]["verdict"] == gold_trial.NOT_ENOUGH, "33 points, but 19 sentences"
        assert data["models"][0]["range_low"] is None and data["models"][1]["holds_up"] is None
        assert data["rule"]["enough_sentences"] is False and data["use"] == []
        assert "With 1,900 counted words in 19 sentences there are too few to recommend a model" in out
        assert "1,000 words or more in 20 sentences or more are needed" in out
        assert re.search(r"claude:a +100\.0% +unknown", out)


class TestSentences:
    def lines(self, out):
        return [ln for ln in out.splitlines() if ln.startswith("Sentences")]

    def test_the_marks_cut_the_sentences_and_the_output_says_so(self, world, tmp_path):
        rows = make_rows(44, mark_every=8)
        table = table_of(tmp_path, rows, keep=("word", "tag"))
        teach(world, rows)
        out = gold(table, "claude:a").output
        assert self.lines(out) == [
            "Sentences: your table has no column sentence, so the text is cut at the marks . ! ? ; :."
        ]
        assert "in 6 sentences" in out, "5 full sentences and the last words after the final mark"

    def test_without_any_mark_groups_of_20_words(self, world, tmp_path):
        rows = make_rows(100, mark_every=None)
        table = table_of(tmp_path, rows, keep=("word", "tag"))
        teach(world, rows)
        out = gold(table, "claude:a").output
        assert "no column sentence and none of the marks . ! ? ; : found, so the words are cut " \
               "into groups of 20." in out
        assert "in 5 sentences" in out

    def test_a_column_sentence_is_used_and_an_empty_cell_goes_on_with_the_sentence_before(self, world, tmp_path):
        rows = make_rows(12, mark_every=None)
        for i, row in enumerate(rows):
            row[3] = str(1 + i // 4) if i % 4 == 0 else ""
        rows = [[w, t, x, s] for w, t, x, s in rows]
        table = table_of(tmp_path, rows, keep=("word", "tag", "sentence"))
        teach(world, rows)
        out = gold(table, "claude:a").output
        assert self.lines(out) == ["Sentences: taken from the column sentence of your table."]
        assert "in 3 sentences" in out

    def test_a_column_that_is_empty_for_one_text_falls_back_for_that_text(self, world, tmp_path):
        rows = make_rows(16, "one", mark_every=None, sentence=1) + make_rows(16, "two", mark_every=8)
        table = table_of(tmp_path, rows, keep=("word", "tag", "text", "sentence"))
        teach(world, rows)
        out = gold(table, "claude:a").output
        lines = self.lines(out)
        assert lines[0].startswith("Sentences in one: taken from the column sentence")
        assert lines[1].startswith("Sentences in two: your table has no column sentence")

    @pytest.mark.parametrize("word, ends", [
        (".", True), ("man.", True), ("man!", True), ("man?", True), ("man;", True), ("man:", True),
        ("man,", False), ("man", False), ("(man", False), (",", False), ("z.B", False),
        ("man\u2026", True),
    ])
    def test_which_cells_end_a_sentence(self, word, ends):
        assert gold_trial.ends_sentence(word) is ends


# ---------------------------------------------------------------------------
# The tag list
# ---------------------------------------------------------------------------


class TestTags:
    def test_an_unknown_tag_stops_everything_with_its_count_and_first_row(self, world, tmp_path):
        rows = make_rows(30)
        rows[6][1] = "XYZ"
        rows[11][1] = "XYZ"
        rows[20][1] = "Q"
        table = table_of(tmp_path, rows, keep=("word", "tag"))
        teach(world, rows)
        result = gold(table)
        assert result.exit_code == 1
        out = result.output
        assert "2 tags in your gold standard are not in the tag list (MHDBDB (16 tags)):" in out
        assert "  XYZ: 2 times, first in row 8" in out
        assert "  Q: 1 time, first in row 22" in out
        assert "Nothing was sent." in out and "--tags my-tags.txt" in out
        assert world.requests == [] and not (tmp_path / "tested").exists()

    def test_a_tag_in_the_wrong_case_gets_a_hint(self, world, tmp_path):
        rows = make_rows(10)
        rows[2][1] = "nom"
        table = table_of(tmp_path, rows, keep=("word", "tag"))
        out = gold(table, "claude:a").output
        assert "nom: 1 time, first in row 4 (did you mean NOM?)" in out

    def test_more_than_ten_unknown_tags_are_cut_off(self, world, tmp_path):
        rows = make_rows(30, mark_every=None)
        for i in range(12):
            rows[i][1] = f"X{i}"
        table = table_of(tmp_path, rows, keep=("word", "tag"))
        out = gold(table, "claude:a").output
        assert "12 tags in your gold standard are not in the tag list" in out
        assert "  and 2 more tags" in out

    def test_your_own_tag_list_reaches_the_models_and_the_plan_names_it(self, world, tmp_path):
        rows = [[f"w{i}", "N" if i % 2 else "V", "", ""] for i in range(1, 41)]
        table = table_of(tmp_path, rows, keep=("word", "tag"))
        tags = tmp_path / "my-tags.txt"
        tags.write_text("N\tnoun, thing or person\nV\tverb, action\n", encoding="utf-8")
        teach(world, rows)
        result = gold(table, "claude:a", "--tags", str(tags))
        assert result.exit_code == 0, result.output
        assert "Tags: my-tags (2 tags)" in result.output
        assert len(world.tagsets) == 1 and world.tagsets[0].name == "my-tags"
        assert world.tagsets[0].tags == ("N", "V")
        assert summary_of(table)["tags"]["tags"] == ["N", "V"]
        assert "MHDBDB" not in result.output

    def test_without_a_tag_list_the_default_tags_go_to_the_adapter_as_none(self, world, tmp_path):
        rows = make_rows(16)
        table = table_of(tmp_path, rows, keep=("word", "tag"))
        teach(world, rows)
        result = gold(table, "claude:a")
        assert "Tags: MHDBDB (16 tags)" in result.output
        assert world.tagsets == [None]

    def test_the_tags_of_a_morphology_list_must_all_be_in_it(self, world, tmp_path):
        rows = make_rows(10)
        table = table_of(tmp_path, rows, keep=("word", "tag"))
        tags = tmp_path / "t.txt"
        tags.write_text("NOM\tnoun\nVRB\tverb\n", encoding="utf-8")
        result = gold(table, "claude:a", "--tags", str(tags))
        assert result.exit_code == 1
        assert "DET: " in result.output and "not in the tag list (t (2 tags))" in result.output

    def test_a_broken_tag_list_is_explained(self, world, tmp_path):
        rows = make_rows(10)
        table = table_of(tmp_path, rows, keep=("word", "tag"))
        tags = tmp_path / "bad.txt"
        tags.write_text("NOM without a tab\n", encoding="utf-8")
        result = gold(table, "claude:a", "--tags", str(tags))
        assert result.exit_code == 1 and "expected the tag, a tab, then its explanation" in result.output
        assert world.requests == []

    def test_tags_without_gold_is_an_error(self, world, tmp_path):
        tags = tmp_path / "t.txt"
        tags.write_text("A\tone\nB\ttwo\n", encoding="utf-8")
        result = invoke(["--tags", str(tags), "--models", "claude:a", "--yes"])
        assert result.exit_code == 2
        assert "--tags needs --gold" in result.output
        assert world.requests == []


# ---------------------------------------------------------------------------
# A folder of ReM files
# ---------------------------------------------------------------------------


def words_of_doc(n, offset=0):
    """n words in sentences of 4, then one word of foreign material (not counted)."""
    out = []
    tags = ["NOM", "VRB", "DET", "PRO"]
    for i in range(n):
        tag = tags[i % 4]
        out.append((f"wort{offset + i}", HITS[tag], "DE" if i % 4 == 3 else None))
    out.append(("amen", "FM", None))
    return out


@pytest.fixture
def rem(tmp_path):
    folder = tmp_path / "cora-xml"
    folder.mkdir()
    (folder / "X001.xml").write_text(rem_xml("X001", words_of_doc(12)), encoding="utf-8")
    (folder / "X002.xml").write_text(
        rem_xml("X002", words_of_doc(8, 100), proofreading="Die Korrektur ist noch nicht erfolgt."),
        encoding="utf-8")
    (folder / "X003.xml").write_text(rem_xml("X003", words_of_doc(8, 200), proofreading="-"),
                                     encoding="utf-8")
    (folder / "X004.xml").write_text(rem_xml("X004", words_of_doc(8, 300), proofreading=None),
                                     encoding="utf-8")
    (folder / "X005.xml").write_text(
        rem_xml("X005", words_of_doc(8, 400), proofreading="Bochum, Thomas Klein (Bonn)"),
        encoding="utf-8")
    return folder


def rem_truth():
    truth = {}
    for offset, n in ((0, 12), (100, 8), (200, 8), (300, 8), (400, 8)):
        tags = ["NOM", "VRB", "DET", "PRO"]
        truth.update({f"wort{offset + i}": tags[i % 4] for i in range(n)})
    return truth


class TestRemFolder:
    def test_the_named_texts_are_tagged_and_the_results_lie_next_to_the_folder(self, world, rem, tmp_path):
        world.behaviour["claude:a"] = behaviour(rem_truth())
        result = invoke(["--gold", str(rem), "--documents", "X001,X005", "--models", "claude:a", "--yes"])
        assert result.exit_code == 0, result.output
        out = result.output
        assert "to tag 2 texts from cora-xml (X001, X005)." in out
        assert "Words sent to each model: 20. Words counted: 20, in 5 sentences." in out
        assert "Sentences: taken from ReM." in out
        assert "Punctuation and foreign words, which have no part of speech in ReM, are not sent (2)." in out
        assert gold_trial.REM_AUXILIARIES in out
        assert "Warning" not in out
        assert (tmp_path / "tested" / "cora-xml-X001-X005").is_dir()
        assert not list(rem.glob("tested*"))
        assert summary_of(rem)["gold"]["kind"] == "rem"

    def test_the_foreign_material_is_not_sent(self, world, rem):
        seen = []
        world.behaviour["claude:a"] = behaviour(rem_truth(), None, seen)
        invoke(["--gold", str(rem), "--documents", "X001", "--models", "claude:a", "--yes"])
        assert len(seen[0][1]) == 12 and "amen" not in seen[0][1]

    @pytest.mark.parametrize("doc, said", [
        ("X002", "proofreading_by: Die Korrektur ist noch nicht erfolgt."),
        ("X003", "proofreading_by: -"),
        ("X004", "proofreading_by: empty"),
    ])
    def test_a_text_without_a_final_check_is_warned_about(self, world, rem, doc, said):
        world.behaviour["claude:a"] = behaviour(rem_truth())
        out = invoke(["--gold", str(rem), "--documents", f"X001,{doc}", "--models", "claude:a",
                      "--yes"]).output
        assert f"Warning: ReM has no final proofreading for {doc} ({said})." in out
        assert "for X001" not in out

    def test_a_text_with_a_name_in_proofreading_by_is_not_warned_about(self, world, rem):
        world.behaviour["claude:a"] = behaviour(rem_truth())
        out = invoke(["--gold", str(rem), "--documents", "X005", "--models", "claude:a",
                      "--yes"]).output
        assert "Warning" not in out

    def test_a_folder_without_documents_says_what_to_write_and_runs_nothing(self, world, rem):
        result = invoke(["--gold", str(rem), "--models", "claude:a", "--yes"])
        assert result.exit_code == 1
        assert "holds 5 ReM texts. Name the ones you want with --documents, for example:" in result.output
        assert f"uv run mhd-bench try --gold \"{rem}\" --documents X001,X002" in result.output
        assert world.requests == []

    def test_documents_without_a_name_is_an_error(self, world, rem):
        result = invoke(["--gold", str(rem), "--documents", " , ", "--models", "claude:a", "--yes"])
        assert result.exit_code == 2 and "--documents names no text" in result.output
        assert world.requests == []

    def test_unknown_texts_are_named(self, world, rem):
        result = invoke(["--gold", str(rem), "--documents", "X001,X00,Q1", "--models", "claude:a",
                         "--yes"])
        assert result.exit_code == 1
        assert re.search(r"X00 \(did you mean X00\d, X00\d, X00\d\?\), Q1\. The folder", result.output)
        assert "The folder holds 5 texts." in result.output
        assert world.requests == []

    def test_documents_with_a_table_is_an_error(self, world, tmp_path):
        table = table_of(tmp_path, make_rows(10), keep=("word", "tag"))
        result = invoke(["--gold", str(table), "--documents", "X001", "--models", "claude:a", "--yes"])
        assert result.exit_code == 2
        assert "--documents works only when --gold is a folder of ReM files" in result.output

    def test_documents_without_gold_is_an_error(self, world):
        result = invoke(["--documents", "M033", "--models", "claude:a", "--yes"])
        assert result.exit_code == 2
        assert "--documents needs --gold with a folder of ReM files" in result.output
        assert world.requests == []

    def test_a_folder_without_xml_files_is_explained(self, world, tmp_path):
        empty = tmp_path / "empty"
        empty.mkdir()
        result = invoke(["--gold", str(empty), "--documents", "X001", "--models", "claude:a", "--yes"])
        assert result.exit_code == 1 and "holds no .xml files" in result.output

    def test_other_selections_of_one_folder_have_their_own_results(self, world, rem, tmp_path):
        world.behaviour["claude:a"] = behaviour(rem_truth())
        invoke(["--gold", str(rem), "--documents", "X001", "--models", "claude:a", "--yes"])
        invoke(["--gold", str(rem), "--documents", "X001,X005", "--models", "claude:a", "--yes"])
        assert sorted(p.name for p in (tmp_path / "tested").iterdir()) == [
            "cora-xml-X001", "cora-xml-X001-X005"]
        for name in ("cora-xml-X001", "cora-xml-X001-X005"):
            assert len(list((tmp_path / "tested" / name).glob("*/summary.json"))) == 1

    def test_the_names_of_many_texts_are_cut_to_a_short_folder_name(self, tmp_path):
        ids = [f"M{i:03d}" for i in range(30)]
        (tmp_path / "cora").mkdir()
        where = gold_trial.results_dir(tmp_path / "cora", ids, None)
        assert where.parent.name.startswith("cora-30-texts-") and len(where.parent.name) < 40


# ---------------------------------------------------------------------------
# Plan, notice and question
# ---------------------------------------------------------------------------


class TestNotice:
    def table(self, tmp_path, world, n=60):
        rows = make_rows(n)
        teach(world, rows)
        return table_of(tmp_path, rows, keep=("word", "tag"))

    def test_the_companies_come_from_the_same_function_as_for_tag(self, world, tmp_path):
        out = gold(self.table(tmp_path, world), "claude:a,codex:b,ollama:q").output
        assert "Your text will be sent to:" in out
        for spec in parse_model_specs("claude:a,codex:b"):
            assert f"  {tagging.company_of(spec)} ({spec})" in out
        assert "Whoever is named here gets a copy of your text. Only go on if you may share it." in out
        assert "On this computer, without sending it: ollama:q" in out

    def test_the_sentence_about_the_test_texts_never_appears(self, world, tmp_path):
        out = gold(self.table(tmp_path, world), MODELS).output
        assert "None of your own texts are used" not in out
        assert "test texts that come with this program" not in out
        assert "Only the" not in out

    def test_the_notice_comes_before_the_question_and_the_question_before_any_request(
        self, world, tmp_path, monkeypatch,
    ):
        monkeypatch.setattr(cli_try, "_stdin_is_terminal", lambda: True)
        table = self.table(tmp_path, world)
        result = invoke(["--gold", str(table), "--models", MODELS], input="n\n")
        assert result.exit_code == 0
        out = result.output
        assert out.index("Your text will be sent to:") < out.index("Start now? [y/N]:")
        assert out.rstrip().endswith("Nothing was started.")
        assert world.requests == [] and not (tmp_path / "tested").exists()

    def test_without_yes_and_without_a_terminal_it_says_so_and_sends_nothing(self, world, tmp_path):
        table = self.table(tmp_path, world)
        result = invoke(["--gold", str(table), "--models", MODELS])
        assert result.exit_code == 1
        assert "asks one question before it starts, and nobody can answer it here" in result.output
        assert "Your text will be sent to:" in result.output
        assert world.requests == []

    def test_a_model_on_this_computer_alone_stays_here_and_asks_per_20_words(self, world, tmp_path):
        out = gold(self.table(tmp_path, world, 100), "ollama:q").output
        assert "Your text stays on this computer (ollama:q)." in out
        assert "will be sent to" not in out and "gets a copy" not in out
        assert "ollama:q  5 requests" in out
        assert world.created == [("ollama:q", 20)]

    def test_a_finished_run_sends_nothing_and_says_so(self, world, tmp_path):
        table = self.table(tmp_path, world)
        gold(table, MODELS)
        again = gold(table, MODELS)
        assert "Everything is saved from an earlier run. No text is sent." in again.output
        assert "Your text will be sent to:" not in again.output
        assert "the text is done from an earlier run, no request needed" in again.output

    def test_the_plan_counts_the_minutes_by_the_words_of_the_gold_standard(self, world, tmp_path):
        small = gold(self.table(tmp_path, world, 60), "claude:a").output
        assert "claude:a  1 requests, about 1 minute\n" in small
        bigger = tmp_path / "b"
        bigger.mkdir()
        rows = make_rows(3000, mark_every=None)
        teach(world, rows)
        t = table_of(bigger, rows, keep=("word", "tag"))
        out = invoke(["--gold", str(t), "--models", "claude:a", "--yes"]).output
        assert "claude:a  2 requests, about 4 to 8 minutes" in out


# ---------------------------------------------------------------------------
# The result
# ---------------------------------------------------------------------------


class TestResult:
    def big(self, tmp_path, world, n=1100, **kw):
        rows = make_rows(n, mark_every=9)
        teach(world, rows, **kw)
        return table_of(tmp_path, rows, keep=("word", "tag"))

    def test_the_table_has_accuracy_range_and_no_column_of_the_test_texts(self, world, tmp_path):
        out = gold(self.big(tmp_path, world, a=None, b=40)).output
        table = [ln for ln in out.splitlines() if ln.startswith(("Model ", "claude:a ", "codex:b "))]
        assert table[0].split() == ["Model", "Accuracy", "Range", "(95%)", "Time", "Result"]
        assert re.match(r"claude:a +100\.0% +100\.0% to 100\.0% +\d+ s +best score$", table[1]), table[1]
        assert re.match(r"codex:b +97\.\d% +9\d\.\d% to 9\d\.\d% +\d+ s +clearly behind$", table[2]), table[2]
        assert "haben" not in out and "sîn" not in out and "werden" not in out
        assert "religious" not in out.lower() and "12th" not in out and "Referenzkorpus" not in out
        assert "Counted: 1,100 words in 1 text and " in out
        assert "Accuracy: the share of the counted words that got the same tag as in your gold standard." in out
        assert "Range: the accuracy probably lies inside it (95% interval, calculated over whole sentences)." in out

    def test_every_model_gets_its_five_most_common_mix_ups(self, world, tmp_path):
        rows = make_rows(1100, mark_every=9)
        truth = truth_of(rows)
        world.behaviour["claude:a"] = behaviour(truth, None)
        # codex:b writes INJ for everything: wrong for all 6 kinds of tag, and only 5 are shown.
        world.behaviour["codex:b"] = lambda doc, chunk: ["INJ"] * len(doc.mappable_tokens)
        table = table_of(tmp_path, rows, keep=("word", "tag"))
        out = gold(table).output
        block = out.split("claude:a\n", 1)[1].split("codex:b\n", 1)
        assert block[0].strip().startswith("no wrong tags")
        lines = [ln.strip() for ln in block[1].split("\n\n", 1)[0].splitlines()]
        assert len(lines) == 5
        assert all(re.fullmatch(r"INJ instead of [A-Z]+: \d+ times", ln) for ln in lines), lines
        assert len({ln.split()[3].rstrip(":") for ln in lines}) == 5, "five different right tags"
        counts = [int(re.search(r": (\d+) times", ln).group(1)) for ln in lines]
        assert counts == sorted(counts, reverse=True)

    def test_every_other_model_is_judged_against_the_best_one_not_against_each_other(self, world, tmp_path):
        rows = make_rows(1100, mark_every=9)
        truth = truth_of(rows)
        world.behaviour["claude:a"] = behaviour(truth, None)
        world.behaviour["codex:b"] = behaviour(truth, 5)
        world.behaviour["claude:c"] = behaviour(truth, 4)
        table = table_of(tmp_path, rows, keep=("word", "tag"))
        data = (gold(table, "claude:a,codex:b,claude:c"), summary_of(table))[1]
        verdicts = {m["name"]: m["verdict"] for m in data["models"]}
        assert verdicts == {"claude:a": "best score", "codex:b": "clearly behind",
                            "claude:c": "clearly behind"}
        gaps = {m["name"]: m["gap_points"] for m in data["models"]}
        assert gaps["claude:c"] > gaps["codex:b"] > 15
        assert {(p["a"], p["b"]) for p in data["statistics"]["pairs"]} >= {
            ("claude:a", "codex:b"), ("claude:a", "claude:c")}

    def test_the_smallest_text_is_asked_first_as_the_first_check(self, world, tmp_path):
        rows = make_rows(60, "big") + make_rows(10, "small") + make_rows(30, "middle")
        teach(world, rows)
        table = table_of(tmp_path, rows)
        out = gold(table, "claude:a").output
        assert "claude:a: text 1 of 3 done (small, 10 words," in out
        assert [r[1].split("-")[0] for r in world.requests][0] == "small"

    def test_a_single_mix_up_says_1_time(self, world, tmp_path):
        rows = make_rows(1100, mark_every=9)
        world.behaviour["claude:a"] = behaviour(truth_of(rows), None)
        world.behaviour["codex:b"] = behaviour(truth_of(rows), 1100)
        table = table_of(tmp_path, rows, keep=("word", "tag"))
        out = gold(table).output
        assert re.search(r"codex:b\n    (NOM instead of [A-Z]+|ADV instead of NOM): 1 time\n", out), out

    def test_from_1000_counted_words_the_old_rule_applies_and_names_equal_models(self, world, tmp_path):
        table = self.big(tmp_path, world, n=1100, a=None, b=1100)
        result = gold(table)
        out = result.output
        assert "Use any of claude:a and codex:b." in out
        assert "practically equal" in out
        assert gold_trial.NOT_ENOUGH not in out
        data = summary_of(table)
        assert data["rule"]["enough_words"] is True and data["use"] == ["claude:a", "codex:b"]

    def test_from_1000_counted_words_a_model_clearly_behind_is_named_with_the_old_wording(self, world, tmp_path):
        out = gold(self.big(tmp_path, world, a=None, b=5)).output
        assert "Use claude:a." in out
        assert "The other models are clearly behind it on your gold standard." in out

    def test_under_1000_counted_words_a_model_far_behind_is_still_called_clearly_behind(self, world, tmp_path):
        out = gold(self.big(tmp_path, world, n=300, a=None, b=3)).output
        assert "claude:a scored highest (100.0%).\nThe other models are clearly behind it." in out
        assert re.search(r"codex:b .*clearly behind\n", out)
        assert "Use claude:a." not in out and "Use any" not in out
        assert "too few" not in out
        assert summary_of(tmp_path / "my-gold.xlsx")["use"] == ["claude:a"]

    def test_under_1000_counted_words_a_small_gap_means_too_few_words_and_no_recommendation(
        self, world, tmp_path,
    ):
        table = self.big(tmp_path, world, n=300, a=None, b=100)
        out = gold(table).output
        assert "claude:a scored highest (100.0%)." in out
        assert "With 300 counted words there are too few to recommend a model: codex:b may be as " \
               "good as claude:a. 1,000 words or more are needed for a recommendation." in out
        assert "not enough text to say" in out
        assert "Not enough text to say: under 1,000 counted words this test says only 'clearly " \
               "behind', under 20 sentences nothing." in out
        for forbidden in ("Use claude", "Use any", "practically equal", "do not settle", "faster"):
            assert forbidden not in out, forbidden
        data = summary_of(table)
        assert data["rule"]["enough_words"] is False and data["use"] == []
        assert data["models"][1]["verdict"] == "not enough text to say"

    def test_the_border_is_1000_words_exactly(self, world, tmp_path):
        rows = make_rows(1000, mark_every=9)
        teach(world, rows, a=None, b=300)
        table = table_of(tmp_path, rows, keep=("word", "tag"))
        out = gold(table).output
        assert "Words counted: 1,000," in out and gold_trial.NOT_ENOUGH not in out
        assert "too few to recommend" not in out and "1,000 words or more are needed" not in out
        other = tmp_path / "x"
        other.mkdir()
        rows = [r for r in rows if r[1]][:999]
        teach(world, rows, a=None, b=300)
        t2 = table_of(other, rows, keep=("word", "tag"))
        out = invoke(["--gold", str(t2), "--models", MODELS, "--yes"]).output
        assert "Words counted: 999," in out and gold_trial.NOT_ENOUGH in out
        assert "With 999 counted words there are too few to recommend a model" in out

    def test_a_single_model_gets_its_range_and_the_hint_to_add_one(self, world, tmp_path):
        table = self.big(tmp_path, world, n=1100, a=40)
        out = gold(table, "claude:a").output
        assert re.search(r"claude:a scored 9\d\.\d% on 1,100 counted words \(range 9\d\.\d% to 9\d\.\d%\)\.", out)
        assert "One model alone cannot be compared with another." in out
        assert summary_of(table)["use"] == []
        assert f'Test a second one: uv run mhd-bench try --gold "{table}" --models claude:a,<another model>' in out
        assert "too few" not in out

    def test_a_single_model_under_1000_words_says_the_range_is_wide(self, world, tmp_path):
        out = gold(self.big(tmp_path, world, n=200), "claude:a").output
        assert "With only 200 counted words the range is wide. 1,000 words or more give a narrower one." in out

    def test_the_hint_for_a_second_model_repeats_documents_and_tags(self, world, rem, tmp_path):
        world.behaviour["claude:a"] = behaviour(rem_truth())
        tags = tmp_path / "t.txt"
        tags.write_text("\n".join(f"{t}\tx" for t in ("NOM", "VRB", "DET", "PRO")) + "\n",
                        encoding="utf-8")
        out = invoke(["--gold", str(rem), "--documents", "X001,X005", "--tags", str(tags),
                      "--models", "claude:a", "--yes"]).output
        assert f'--gold "{rem}" --documents X001,X005 --tags "{tags}" --models claude:a,' in out

    def test_progress_lines_name_the_text_without_its_hash(self, world, tmp_path):
        rows = make_rows(20, "charter") + make_rows(20, "romance")
        teach(world, rows)
        table = table_of(tmp_path, rows)
        out = gold(table, "claude:a").output
        assert re.search(r"claude:a: text 1 of 2 done \((charter|romance), 20 words, ", out)
        assert not re.search(r"done \([a-z]+-[0-9a-f]{12}", out)

    def test_a_model_that_cannot_run_is_named_and_the_others_are_scored(self, world, tmp_path):
        from tests.fakes_try import FakeModelError

        table = self.big(tmp_path, world, n=60)

        def bad(doc, chunk):
            raise FakeModelError("CLI exited with code 1: Invalid API key. Please run /login")

        world.behaviour["codex:b"] = bad
        out = gold(table).output
        assert "Could not be tested:\n  codex:b was refused: 'codex' is not signed in." in out
        assert "claude:a scored 100.0%" in out

    def test_no_model_that_works_gives_exit_1_and_no_summary(self, world, tmp_path):
        from tests.fakes_try import FakeModelError

        table = self.big(tmp_path, world, n=60)

        def bad(doc, chunk):
            raise FakeModelError("CLI exited with code 1: Invalid API key")

        world.behaviour["claude:a"] = bad
        result = gold(table, "claude:a")
        assert result.exit_code == 1 and "No model could be tested." in result.output
        assert not list(tmp_path.glob("tested/*/*/summary.json"))

    def test_the_summary_holds_the_same_numbers_as_data(self, world, tmp_path):
        table = self.big(tmp_path, world, n=1100, a=None, b=40)
        result = gold(table)
        data = summary_of(table)
        assert data["mode"] == "gold" and data["schema_version"] == 1
        text = "\n".join(data["text"])
        assert text.startswith("Counted: 1,100 words") and text in result.output
        assert data["headline"][0] in text
        assert data["gold"]["words_sent"] == 1100 and data["gold"]["words_counted"] == 1100
        assert data["gold"]["texts"][0]["sentences_from"] == "marks"
        assert data["tags"]["default"] is True and len(data["tags"]["tags"]) == 16
        first, second = data["models"]
        assert first["name"] == "claude:a" and first["accuracy"] == 1.0 and first["counted"] == 1100
        assert second["verdict"] == "clearly behind" and second["correct"] < 1100
        assert 0 < second["range_low"] < second["accuracy"] < second["range_high"] <= 1
        assert second["mix_ups"] and set(second["mix_ups"][0]) == {"written", "right", "times"}
        assert len(second["mix_ups"]) <= 5
        assert "score_without_auxiliaries" not in first
        assert data["statistics"]["sentences"] == data["gold"]["sentences"]
        assert data["limits"] and data["rule"]["min_words_for_recommendation"] == 1000


# ---------------------------------------------------------------------------
# Stored answers: what is used again and what is not
# ---------------------------------------------------------------------------


class TestStoredAnswers:
    def setup_table(self, tmp_path, world, rows):
        teach(world, rows, a=None, b=None)
        return table_of(tmp_path, rows, keep=("word", "tag", "text"))

    def rows(self):
        return make_rows(30, "one") + make_rows(30, "two")

    def test_the_same_command_again_asks_nothing(self, world, tmp_path):
        table = self.setup_table(tmp_path, world, self.rows())
        gold(table)
        first = len(world.requests)
        assert first == 4
        again = gold(table)
        assert again.exit_code == 0 and len(world.requests) == first
        assert "claude:a: text 1 of 2 was done in an earlier run (" in again.output

    def test_a_run_that_failed_on_the_second_text_asks_only_for_that_text_next_time(self, world, tmp_path):
        from tests.fakes_try import FakeModelError

        rows = self.rows()
        table = self.setup_table(tmp_path, world, rows)
        good = behaviour(truth_of(rows))
        failing = {"on": True}

        def flaky(doc, chunk):
            if failing["on"] and doc.title == "two":
                raise FakeModelError("CLI exited with code 1: Invalid API key")
            return good(doc, chunk)

        world.behaviour["claude:a"] = flaky
        first = gold(table, "claude:a")
        assert first.exit_code == 1 and "stopped at text 2 of 2 (two)" in first.output
        asked = [d for _, d, _ in world.requests]
        failing["on"] = False
        second = gold(table, "claude:a")
        assert second.exit_code == 0, second.output
        new = [d for _, d, _ in world.requests][len(asked):]
        assert len(new) == 1 and new[0].startswith("two-")
        assert "text 1 of 2 was done in an earlier run (one), kept." in second.output

    def test_a_changed_word_asks_again_for_that_text_only(self, world, tmp_path):
        rows = self.rows()
        table = self.setup_table(tmp_path, world, rows)
        gold(table, "claude:a")
        before = list(world.requests)
        assert len(before) == 2
        changed = [list(r) for r in rows]
        i = next(k for k, r in enumerate(changed) if r[0] == "two-w5")
        changed[i][0] = "two-w5x"
        world.behaviour["claude:a"] = behaviour({**truth_of(rows), "two-w5x": truth_of(rows)["two-w5"]})
        table_of(tmp_path, changed, keep=("word", "tag", "text"))
        gold(table, "claude:a")
        new = world.requests[len(before):]
        assert len(new) == 1
        assert new[0][1].startswith("two-") and new[0][1] not in {d for _, d, _ in before}

    def test_the_same_number_of_words_with_one_letter_changed_is_still_new(self, world, tmp_path):
        rows = make_rows(20)
        table = self.setup_table(tmp_path, world, rows)
        gold(table, "claude:a")
        changed = [list(r) for r in rows]
        changed[0][0] = "w1\u2019"
        world.behaviour["claude:a"] = behaviour({**truth_of(rows), "w1\u2019": truth_of(rows)["w1"]})
        table_of(tmp_path, changed, keep=("word", "tag", "text"))
        gold(table, "claude:a")
        assert len(world.requests) == 2

    def test_a_changed_tag_costs_no_request_and_changes_the_score(self, world, tmp_path):
        rows = self.rows()
        table = self.setup_table(tmp_path, world, rows)
        gold(table, "claude:a")
        assert summary_of(table)["models"][0]["accuracy"] == 1.0
        before = len(world.requests)
        changed = [list(r) for r in rows]
        for k in (0, 1, 2):
            changed[k][1] = "INJ"
        table_of(tmp_path, changed, keep=("word", "tag", "text"))
        result = gold(table, "claude:a")
        assert len(world.requests) == before, "no new request for a changed tag"
        assert "Everything is saved from an earlier run. No text is sent." in result.output
        data = summary_of(table)
        assert data["models"][0]["correct"] == 57 and data["models"][0]["counted"] == 60
        assert data["models"][0]["accuracy"] == pytest.approx(57 / 60)
        assert "INJ" in {m["right"] for m in data["models"][0]["mix_ups"]}

    def test_a_changed_tag_list_starts_new_requests_and_keeps_the_old_answers(self, world, tmp_path):
        rows = [[f"w{i}", "N" if i % 2 else "V", "", ""] for i in range(1, 41)]
        table = table_of(tmp_path, rows, keep=("word", "tag"))
        teach(world, rows)
        tags = tmp_path / "my-tags.txt"
        tags.write_text("N\tnoun\nV\tverb\n", encoding="utf-8")
        gold(table, "claude:a", "--tags", str(tags))
        assert len(world.requests) == 1
        gold(table, "claude:a", "--tags", str(tags))
        assert len(world.requests) == 1, "the same list: nothing new"
        tags.write_text("N\tnoun, thing or person\nV\tverb\n", encoding="utf-8")
        result = gold(table, "claude:a", "--tags", str(tags))
        assert len(world.requests) == 2, "another explanation is another prompt"
        assert "1 requests" in result.output
        folders = sorted(p.name for p in (tmp_path / "tested" / "my-gold-xlsx").iterdir())
        assert len(folders) == 2 and all(f.startswith("my-tags-") for f in folders)
        tags.write_text("N\tnoun\nV\tverb\n", encoding="utf-8")
        gold(table, "claude:a", "--tags", str(tags))
        assert len(world.requests) == 2, "the first list again: its old answers are used"

    def test_the_default_list_and_a_list_of_the_same_tags_do_not_share_answers(self, world, tmp_path):
        rows = make_rows(20)
        table = table_of(tmp_path, rows, keep=("word", "tag"))
        teach(world, rows)
        gold(table, "claude:a")
        tags = tmp_path / "t.txt"
        tags.write_text("".join(f"{t}\tsome tag\n" for t in
                                ("NAM", "NOM", "ADJ", "ADV", "DET", "POS", "PRO", "PRP", "NEG", "NUM",
                                 "SCNJ", "CCNJ", "VRB", "VEX", "VEM", "INJ")), encoding="utf-8")
        gold(table, "claude:a", "--tags", str(tags))
        assert len(world.requests) == 2

    def test_fresh_moves_only_the_named_model_of_this_gold_standard(self, world, tmp_path):
        rows = self.rows()
        table = self.setup_table(tmp_path, world, rows)
        gold(table)
        where = next((tmp_path / "tested").glob("*/*"))
        keep = (where / "codex" / "b" / "predictions.jsonl").read_bytes()
        before = len(world.requests)
        result = gold(table, "claude:a", "--fresh")
        assert len(world.requests) - before == 2
        assert [p.name for p in (where / "claude").iterdir() if p.name.startswith("a.old-")]
        assert (where / "codex" / "b" / "predictions.jsonl").read_bytes() == keep
        assert "Earlier results of claude:a were moved to " in result.output

    def test_another_piece_size_stops_before_any_request(self, world, tmp_path):
        table = self.setup_table(tmp_path, world, self.rows())
        gold(table, "claude:a")
        before = len(world.requests)
        result = gold(table, "claude:a", "--chunk-size", "500")
        assert result.exit_code == 1 and "--fresh" in result.output
        assert len(world.requests) == before

    def test_the_results_of_the_8_test_texts_are_not_touched(self, world, tmp_path):
        table = self.setup_table(tmp_path, world, self.rows())
        gold(table, "claude:a")
        assert not Path("results/try").exists() or not list(Path("results/try").glob("claude/a/*gold*"))
        assert (tmp_path / "tested").is_dir()


# ---------------------------------------------------------------------------
# Edges
# ---------------------------------------------------------------------------


class TestEdges:
    def test_tested_is_in_gitignore(self):
        lines = (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
        assert "tested/" in lines

    def test_stored_runs_and_results_dir_are_refused_with_gold(self, world, tmp_path):
        table = table_of(tmp_path, make_rows(10), keep=("word", "tag"))
        one = invoke(["--gold", str(table), "--stored-runs", str(tmp_path), "--models", "claude:a"])
        two = invoke(["--gold", str(table), "--results-dir", str(tmp_path), "--models", "claude:a"])
        assert one.exit_code == 2 and "--stored-runs cannot be used with --gold" in one.output
        assert two.exit_code == 2 and "--results-dir cannot be used with --gold" in two.output

    def test_a_file_that_is_not_a_table_is_explained(self, world, tmp_path):
        other = tmp_path / "g.csv"
        other.write_text("word,tag\n", encoding="utf-8")
        result = gold(other, "claude:a")
        assert result.exit_code == 1 and "tables must be .xlsx or .tsv files" in result.output

    def test_a_header_without_rows_is_explained(self, world, tmp_path):
        table = tmp_path / "g.tsv"
        write_table(table, [], header=("word", "tag"))
        result = gold(table, "claude:a")
        assert result.exit_code == 1 and "has a header row but no words" in result.output

    def test_a_word_with_a_line_break_names_its_row(self, world, tmp_path):
        table = tmp_path / "g.xlsx"
        write_table(table, [["a", "NOM"], ["b\nc", "NOM"]], header=("word", "tag"))
        result = gold(table, "claude:a")
        assert result.exit_code == 1 and "g.xlsx, row 3: a word cannot hold a line break" in result.output

    def test_ctrl_c_says_how_to_continue(self, world, tmp_path, monkeypatch):
        table = table_of(tmp_path, make_rows(10), keep=("word", "tag"))

        def interrupted(*a, **kw):
            raise KeyboardInterrupt

        monkeypatch.setattr(trial, "run_models", interrupted)
        result = gold(table, "claude:a")
        assert result.exit_code == 130
        assert "Run the same command again to continue where it stopped." in result.output

    def test_the_tag_list_key_changes_with_every_word_the_model_reads(self):
        base = make_tagset([("N", "noun"), ("V", "verb")], name="x")
        same = make_tagset([("N", "noun"), ("V", "verb")], name="x")
        text = make_tagset([("N", "noun!"), ("V", "verb")], name="x")
        order = make_tagset([("V", "verb"), ("N", "noun")], name="x")
        key = gold_trial.tagset_key
        assert key(base) == key(same)
        assert len({key(base), key(text), key(order), key(None)}) == 4
        assert key(None).startswith("mhdbdb-") and key(base).startswith("x-")

    def test_the_tag_list_reaches_the_real_adapter_and_changes_its_cache_key(self, tmp_path):
        spec, = parse_model_specs("ollama:q")
        settings = trial.default_settings(spec)
        own = make_tagset([("N", "noun"), ("V", "verb")], name="own")
        plain = trial.make_trial_adapter(spec, settings, tmp_path / "a")
        mine = trial.make_trial_adapter(spec, settings, tmp_path / "b", tagset=own)
        assert plain._tagset.is_default and mine._tagset is own
        assert plain._cache.config_hash != mine._cache.config_hash

    def test_without_gold_the_command_still_says_that_your_own_texts_are_not_used(self):
        result = CliRunner().invoke(cli_module.cli, ["try", "--help"])
        assert "Your own texts are not used." in " ".join(result.output.split())
        assert "--gold" in result.output and "--tags" in result.output and "--documents" in result.output
