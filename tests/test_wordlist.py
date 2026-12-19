"""Tests for wordlist.py: documents from word lists, and what the cache does with them."""

from __future__ import annotations

import sys
import types
import unicodedata

import pytest

from mhd_pos_benchmark.wordlist import (
    PLACEHOLDER_TAG,
    documents_from_words,
    forms_hash,
    word_documents,
)

WORDS = ["Dô", "sprach", "der", "rîter", "ſîn", "swert"]


class _Completions:
    """Counts calls and answers with one NOM per numbered word of the prompt."""

    def __init__(self):
        self.prompts: list[str] = []

    def create(self, **kwargs):
        prompt = kwargs["messages"][1]["content"]
        self.prompts.append(prompt)
        n = sum(1 for line in prompt.splitlines() if line[:1].isdigit())
        message = types.SimpleNamespace(content="[" + ", ".join(['"NOM"'] * n) + "]")
        return types.SimpleNamespace(choices=[types.SimpleNamespace(message=message)])


@pytest.fixture
def adapter_factory(monkeypatch, tmp_path):
    mod = types.ModuleType("openai")
    mod.OpenAI = lambda **kwargs: types.SimpleNamespace()
    monkeypatch.setitem(sys.modules, "openai", mod)
    from mhd_pos_benchmark.adapters.generic_api import GenericApiAdapter

    completions = _Completions()

    def build(chunk_size=3):
        adapter = GenericApiAdapter(
            api_base="http://localhost:11434/v1", model="m", chunk_size=chunk_size,
            cache_dir=tmp_path,
        )
        adapter._client.chat = types.SimpleNamespace(completions=completions)
        return adapter

    build.completions = completions
    return build


def _tag_all(adapter, documents):
    return [adapter.predict(d) for d in documents]


class TestDocuments:
    def test_one_document_per_piece_every_word_is_sent(self):
        docs = documents_from_words("text", WORDS, chunk_size=4)
        assert [len(d.tokens) for d in docs] == [4, 2]
        sent = [t.form_for_tagging for d in docs for t in d.mappable_tokens]
        assert sent == WORDS

    def test_tokens_carry_no_gold(self):
        doc = documents_from_words("text", WORDS, chunk_size=10)[0]
        assert {t.pos_mhdbdb for t in doc.tokens} == {PLACEHOLDER_TAG}
        assert {t.pos_hits for t in doc.tokens} == {""}

    def test_id_holds_the_hash_of_the_forms(self):
        doc = documents_from_words("text", WORDS, chunk_size=10)[0]
        assert doc.id == f"text-{forms_hash(WORDS)}"
        assert len(forms_hash(WORDS)) == 12

    def test_characters_are_never_normalised(self):
        decomposed = unicodedata.normalize("NFD", "rîter")
        assert decomposed != unicodedata.normalize("NFC", decomposed)
        doc = word_documents("t", [[decomposed, "ſîn⸗"]])[0]
        assert [t.form_for_tagging for t in doc.tokens] == [decomposed, "ſîn⸗"]
        assert forms_hash([decomposed]) != forms_hash([unicodedata.normalize("NFC", decomposed)])

    def test_the_same_piece_twice_gets_distinct_ids(self):
        docs = word_documents("t", [["a", "b"], ["c"], ["a", "b"]])
        assert len({d.id for d in docs}) == 3
        assert docs[2].id == docs[0].id + "-2"

    def test_a_piece_keeps_its_id_when_others_move(self):
        before = word_documents("t", [["a", "b"], ["c", "d"]])
        after = word_documents("t", [["x"], ["a", "b"], ["c", "d"]])
        assert after[1].id == before[0].id and after[2].id == before[1].id

    @pytest.mark.parametrize("pieces", [[[]], [["a", ""]], [["a", "  "]], [["a\nb"]], [["a", 3]]])
    def test_bad_words_and_pieces_are_errors(self, pieces):
        with pytest.raises(ValueError):
            word_documents("t", pieces)

    @pytest.mark.parametrize("name", ["", " t", "t "])
    def test_bad_names_are_errors(self, name):
        with pytest.raises(ValueError, match="name"):
            word_documents(name, [["a"]])

    def test_empty_list_and_chunk_size_are_errors(self):
        with pytest.raises(ValueError, match="empty"):
            documents_from_words("t", [], 3)
        with pytest.raises(ValueError, match="at least 1"):
            documents_from_words("t", ["a"], 0)


class TestCacheAndCalls:
    """Acceptance: a changed word with the same word count is a new call, no change is none."""

    def test_unchanged_text_costs_no_call(self, adapter_factory):
        docs = documents_from_words("t", WORDS, chunk_size=3)
        _tag_all(adapter_factory(), docs)
        assert len(adapter_factory.completions.prompts) == 2
        # a new adapter on the same cache folder, as after a restart
        again = _tag_all(adapter_factory(), documents_from_words("t", WORDS, chunk_size=3))
        assert len(adapter_factory.completions.prompts) == 2
        assert again == [["NOM"] * 3, ["NOM"] * 3]

    def test_one_changed_word_with_the_same_count_is_one_new_call(self, adapter_factory):
        _tag_all(adapter_factory(), documents_from_words("t", WORDS, chunk_size=3))
        calls = adapter_factory.completions.prompts
        assert len(calls) == 2
        changed = list(WORDS)
        changed[1] = "sprah"  # one letter, same count of words
        assert len(changed) == len(WORDS)
        _tag_all(adapter_factory(), documents_from_words("t", changed, chunk_size=3))
        assert len(calls) == 3
        assert "sprah" in calls[2] and "swert" not in calls[2]

    def test_a_changed_word_in_the_second_piece_spares_the_first(self, adapter_factory):
        _tag_all(adapter_factory(), documents_from_words("t", WORDS, chunk_size=3))
        changed = WORDS[:5] + ["swart"]
        _tag_all(adapter_factory(), documents_from_words("t", changed, chunk_size=3))
        calls = adapter_factory.completions.prompts
        assert len(calls) == 3
        assert "swart" in calls[2] and "Dô" not in calls[2]

    def test_appended_text_only_pays_for_the_new_piece(self, adapter_factory):
        _tag_all(adapter_factory(), documents_from_words("t", WORDS, chunk_size=3))
        longer = WORDS + ["unde", "reit", "hin"]
        _tag_all(adapter_factory(), documents_from_words("t", longer, chunk_size=3))
        assert len(adapter_factory.completions.prompts) == 3

    def test_every_word_reaches_the_model_in_order(self, adapter_factory):
        _tag_all(adapter_factory(), documents_from_words("t", WORDS, chunk_size=3))
        sent = []
        for prompt in adapter_factory.completions.prompts:
            sent += [line.split(". ", 1)[1] for line in prompt.splitlines() if line[:1].isdigit()]
        assert sent == WORDS
