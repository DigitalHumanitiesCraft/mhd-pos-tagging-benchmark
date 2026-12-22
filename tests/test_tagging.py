"""Tests for tagging.py: pieces as documents, the tagged table and the decision table.

The words are invented and only look like Middle High German.
"""

from __future__ import annotations

import pytest

from mhd_pos_benchmark import tagging
from mhd_pos_benchmark.modelspec import parse_model_specs

SPECS = parse_model_specs("claude:opus,codex:gpt-x")
TEXT = (
    "Dô ſprach der rîter, „vil ſchône ſwert.“ Unde ſîn heili⸗\n"
    "go man (daz ſprach er) ſtarc. Vil ſchône wort, daz iſt guot."
)


def words_of(prepared):
    return [prepared.items[k].text for piece in prepared.pieces for k in piece]


class TestPreparedText:
    def test_every_word_is_in_a_piece_and_documents_follow_the_pieces(self):
        prepared = tagging.prepare_text("text", TEXT, limit=8)
        assert len(prepared.documents) == len(prepared.pieces) > 1
        assert prepared.word_count == len(words_of(prepared))
        sent = [t.form_diplomatic for d in prepared.documents for t in d.tokens]
        assert sent == [prepared.items[k].sent for piece in prepared.pieces for k in piece]
        assert "heiligo" in sent and "heili⸗go" not in sent

    def test_documents_carry_a_hash_of_the_sent_forms(self):
        a = tagging.prepare_text("text", TEXT, limit=8)
        b = tagging.prepare_text("text", TEXT.replace("ſtarc", "ſtark"), limit=8)
        changed = [i for i, (x, y) in enumerate(zip(a.documents, b.documents)) if x.id != y.id]
        assert len(changed) == 1  # only the piece that holds the word

    def test_no_words_is_an_error_with_the_name(self):
        with pytest.raises(tagging.TagError, match="text has no words to tag"):
            tagging.prepare_text("text", "... 12 ,")

    def test_a_name_with_spaces_at_its_end_is_refused(self):
        with pytest.raises(ValueError):
            tagging.prepare_text(" text", TEXT)


class TestTaggedRows:
    def setup_method(self):
        self.prepared = tagging.prepare_text("text", TEXT)
        n = self.prepared.word_count
        self.a = ["NOM"] * n
        self.b = ["NOM"] * n
        self.b[1] = "VRB"

    def test_one_model_has_no_check_column(self):
        rows = tagging.tagged_rows(self.prepared, self.a)
        assert rows[0] == ["no", "line", "word", "sent_as", "tag"]
        assert all(len(r) == 5 for r in rows)

    def test_check_column_says_check_and_never_the_other_tag(self):
        rows = tagging.tagged_rows(self.prepared, self.a, self.b)
        assert rows[0][-1] == "check"
        assert {r[-1] for r in rows[1:]} == {"", "CHECK"}
        assert [r[2] for r in rows[1:] if r[-1] == "CHECK"] == ["ſprach"]
        assert not any("VRB" in r for r in rows[1:])  # tag column is model A's

    def test_sent_as_is_filled_only_for_a_joined_word(self):
        rows = tagging.tagged_rows(self.prepared, self.a)
        assert [(r[2], r[3]) for r in rows[1:] if r[3]] == [("heili⸗go", "heiligo")]

    def test_punctuation_and_numbers_get_no_tag(self):
        rows = tagging.tagged_rows(tagging.prepare_text("t", "eins 12 ."), ["NOM"])
        assert [(r[2], r[4]) for r in rows[1:]] == [("eins", "NOM"), ("12", ""), (".", "")]

    def test_wrong_number_of_tags_is_an_error(self):
        with pytest.raises(tagging.TagError):
            tagging.tagged_rows(self.prepared, self.a[:-1])


class TestDecideTable:
    def build(self, disputes):
        prepared = tagging.prepare_text("text", TEXT)
        n = prepared.word_count
        a, b = ["NOM"] * n, ["NOM"] * n
        for i in disputes:
            b[i] = "VRB"
        return prepared, tagging.build_decide(prepared, SPECS, a, b, "mhdbdb")

    def test_only_disputes_are_listed_with_five_words_of_context_each_side(self):
        prepared, table = self.build([5])
        assert table.count == 1
        row = dict(zip(table.rows[0], table.rows[1], strict=True))
        assert row["word"] == words_of(prepared)[5] == "ſchône"
        assert row["before"] == "Dô ſprach der rîter, „vil"
        assert row["after"] == "ſwert.“ Unde ſîn heili⸗go man"

    def test_a_mark_stuck_to_the_last_context_word_comes_along(self):
        # five words after "ſîn" end on "er", and the bracket after it belongs to "er"
        prepared, table = self.build([8])
        row = dict(zip(table.rows[0], table.rows[1], strict=True))
        assert row["word"] == words_of(prepared)[8] == "ſîn"
        assert row["after"] == "heili⸗go man (daz ſprach er)"

    def test_context_stops_at_the_ends_of_the_text(self):
        _, table = self.build([0])
        row = dict(zip(table.rows[0], table.rows[1], strict=True))
        assert row["before"] == ""
        last = len(words_of(tagging.prepare_text("text", TEXT))) - 1
        _, table = self.build([last])
        row = dict(zip(table.rows[0], table.rows[1], strict=True))
        assert row["after"].endswith(".") and row["word"] == "guot"

    def test_the_same_answers_give_the_same_table(self):
        _, first = self.build([1, 3, 5, 7, 9, 11])
        _, second = self.build([1, 3, 5, 7, 9, 11])
        assert first.rows == second.rows and first.key == second.key

    def test_answers_are_shuffled_and_the_key_remembers_how(self):
        _, table = self.build(list(range(0, 20)))
        firsts = [d["first"] for d in table.key["disputes"]]
        assert {"A", "B"} <= set(firsts)
        for d, row in zip(table.key["disputes"], table.rows[1:], strict=True):
            rows = {r["no"]: r for r in table.key["rows"]}[d["no"]]
            expected = (rows["tag_a"], rows["tag_b"]) if d["first"] == "A" else (
                rows["tag_b"], rows["tag_a"])
            assert (row[5], row[6]) == expected

    def test_key_holds_every_row_and_the_models(self):
        prepared, table = self.build([2])
        assert table.key["models"] == {"A": "claude:claude-opus-5-5", "B": "codex:gpt-x"}
        assert [r["word"] for r in table.key["rows"]] == [i.text for i in prepared.items]
        assert table.key["tagset"] == "mhdbdb"

    def test_decide_columns_do_not_show_the_model_names(self):
        _, table = self.build([2])
        assert not any("claude" in c or "codex" in c for row in table.rows for c in row)


class TestKeyFile:
    def test_a_key_file_is_never_replaced(self, tmp_path):
        path = tmp_path / "text-decide-key.json"
        tagging.write_key(path, {"format": 1})
        with pytest.raises(FileExistsError):
            tagging.write_key(path, {"format": 2})
        assert '"format": 1' in path.read_text(encoding="utf-8")


class TestCompanies:
    @pytest.mark.parametrize("spec,company", [
        ("claude:opus", "Anthropic"), ("codex:x", "OpenAI"), ("antigravity:x", "Google"),
        ("openai:x", "OpenAI"), ("gemini:x", "Google"), ("mistral:x", "Mistral AI"),
        ("groq:x", "Groq"),
    ])
    def test_company_of_a_route(self, spec, company):
        assert tagging.company_of(parse_model_specs(spec)[0]) == company

    def test_a_cloud_model_of_ollama_goes_to_ollama_and_a_local_one_to_no_company(self):
        assert tagging.company_of(parse_model_specs("ollama:gpt-oss:120b-cloud")[0]) == "Ollama"
        with pytest.raises(ValueError, match="runs on this computer"):
            tagging.company_of(parse_model_specs("ollama:qwen2.5:14b")[0])

    def test_copilot_names_github(self):
        assert "GitHub" in tagging.company_of(parse_model_specs("copilot:x")[0])
