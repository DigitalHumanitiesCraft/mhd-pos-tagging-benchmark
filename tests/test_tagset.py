"""Tests for the tagset parameter: tag files, the generic prompt, both adapters."""

from __future__ import annotations

import json
import subprocess
import sys
import types

import pytest

from mhd_pos_benchmark.adapters.prompt_template import (
    DEFAULT_TAGSET,
    SYSTEM_PROMPT,
    USER_PROMPT_TEMPLATE,
    VALID_TAGS,
    TagSetError,
    build_chunked_prompts,
    load_tagset_file,
    make_tagset,
    parse_tag_response,
)
from mhd_pos_benchmark.data.corpus import Document, Token


def _tag_file(tmp_path, text, name="tags.tsv", encoding="utf-8"):
    path = tmp_path / name
    path.write_bytes(text.encode(encoding))
    return path


def _document(n, doc_id="D1"):
    tokens = [
        Token(id=f"t{i}", form_diplomatic=f"w{i}", form_modernized="", pos_hits="", pos_mhdbdb="X")
        for i in range(n)
    ]
    return Document(id=doc_id, tokens=tokens)


class TestDefaultTagset:
    def test_texts_are_those_of_the_published_runs(self):
        assert DEFAULT_TAGSET.system_prompt == SYSTEM_PROMPT
        assert DEFAULT_TAGSET.user_prompt_template == USER_PROMPT_TEMPLATE
        assert DEFAULT_TAGSET.valid_tags == VALID_TAGS
        assert DEFAULT_TAGSET.is_default

    def test_chunk_prompts_do_not_change_without_a_tagset(self):
        plain = build_chunked_prompts(["a", "b", "c"], chunk_size=2)
        with_default = build_chunked_prompts(["a", "b", "c"], chunk_size=2, tagset=DEFAULT_TAGSET)
        assert plain == with_default


class TestLoadTagsetFile:
    def test_reads_tags_and_explanations(self, tmp_path):
        path = _tag_file(tmp_path, "N\tnoun, any kind\nV\tverb\n\nADJ\tadjective\n")
        tagset = load_tagset_file(path)
        assert tagset.tags == ("N", "V", "ADJ")
        assert tagset.name == "tags"
        assert not tagset.is_default
        assert "- N: noun, any kind" in tagset.system_prompt
        assert "- ADJ: adjective" in tagset.system_prompt

    def test_accepts_a_bom_and_crlf(self, tmp_path):
        path = _tag_file(tmp_path, "\ufeffN\tnoun\r\nV\tverb\r\n")
        assert load_tagset_file(path).tags == ("N", "V")

    def test_prompt_has_no_mhg_rules_or_examples(self, tmp_path):
        tagset = load_tagset_file(_tag_file(tmp_path, "N\tnoun\nV\tverb\n"))
        for text in (tagset.system_prompt, tagset.task_line):
            for forbidden in ("Critical Distinctions", "MHG", "rîter",
                              "sprach", "VEX", "haben"):
                assert forbidden not in text
        assert 'Output: ["N", "V", "N"]' in tagset.system_prompt

    def test_line_without_tab_names_the_line(self, tmp_path):
        path = _tag_file(tmp_path, "N\tnoun\nV verb\n")
        with pytest.raises(TagSetError, match=r"line 2.*tab"):
            load_tagset_file(path)

    @pytest.mark.parametrize("tag", ["N[1]", "N 1", "N]", "[N", 'N"', "N\\", "N\u00a01"])
    def test_rejects_brackets_quotes_and_white_space_in_a_tag(self, tmp_path, tag):
        path = _tag_file(tmp_path, f"{tag}\tnoun\nV\tverb\n")
        with pytest.raises(TagSetError, match="contains a bracket"):
            load_tagset_file(path)

    def test_rejects_a_duplicate_tag(self, tmp_path):
        path = _tag_file(tmp_path, "N\tnoun\nV\tverb\nN\tagain\n")
        with pytest.raises(TagSetError, match="listed twice"):
            load_tagset_file(path)

    def test_rejects_an_empty_explanation_and_a_single_tag(self, tmp_path):
        with pytest.raises(TagSetError, match="no explanation"):
            load_tagset_file(_tag_file(tmp_path, "N\tnoun\nV\t \n"))
        with pytest.raises(TagSetError, match="at least two"):
            load_tagset_file(_tag_file(tmp_path, "N\tnoun\n"))

    def test_rejects_a_file_that_is_not_utf8(self, tmp_path):
        path = _tag_file(tmp_path, "N\tNomen \u00e4\nV\tverb\n", encoding="cp1252")
        with pytest.raises(TagSetError, match="not UTF-8"):
            load_tagset_file(path)

    def test_missing_file_is_a_tagset_error(self, tmp_path):
        with pytest.raises(TagSetError, match="cannot be read"):
            load_tagset_file(tmp_path / "nope.tsv")

    def test_the_default_name_is_taken(self):
        with pytest.raises(TagSetError, match="built-in"):
            make_tagset([("A", "a"), ("B", "b")], name="mhdbdb")


class TestParseWithTagset:
    def test_only_the_given_tags_are_valid(self):
        valid = frozenset({"N", "V"})
        assert parse_tag_response('["N", "V"]', 2, valid) == ["N", "V"]
        with pytest.raises(ValueError, match="invalid tags"):
            parse_tag_response('["N", "NOM"]', 2, valid)

    def test_the_default_set_stays_the_default(self):
        assert parse_tag_response('["NOM"]', 1) == ["NOM"]
        with pytest.raises(ValueError, match="invalid tags"):
            parse_tag_response('["N"]', 1)

    def test_a_tag_that_is_not_text_is_invalid_not_a_crash(self):
        with pytest.raises(ValueError, match="invalid tags"):
            parse_tag_response('[["NOM"]]', 1)


# --- the adapters ---------------------------------------------------------


@pytest.fixture
def custom(tmp_path):
    return load_tagset_file(_tag_file(tmp_path, "N\tnoun\nV\tverb\n"))


@pytest.fixture
def fake_cli(monkeypatch):
    """Patch the executable lookup and subprocess.run; return the list of calls."""
    monkeypatch.setattr(
        "mhd_pos_benchmark.doctor.resolve_real_executable", lambda name: f"/fake/{name}"
    )
    calls = []

    def run(cmd, **kwargs):
        calls.append((cmd, kwargs))
        out = '["N", "V"]'
        if "--output-format" in cmd:  # claude answers with a JSON object
            out = json.dumps({"result": out})
        return subprocess.CompletedProcess(args=cmd, returncode=0, stdout=out, stderr="")

    monkeypatch.setattr("mhd_pos_benchmark.adapters.generic_cli.subprocess.run", run)
    return calls


class TestCliAdapterWithTagset:
    def test_the_custom_prompt_reaches_the_model(self, fake_cli, custom, tmp_path):
        from mhd_pos_benchmark.adapters.generic_cli import GenericCliAdapter

        adapter = GenericCliAdapter(
            preset="claude", model="m", chunk_size=10, cache_dir=tmp_path, tagset=custom,
        )
        assert adapter.predict(_document(2)) == ["N", "V"]
        cmd, kwargs = fake_cli[0]
        # claude passes the system prompt by flag
        assert cmd[cmd.index("--system-prompt") + 1] == custom.system_prompt
        assert "Tag each word with exactly one tag from the list." in kwargs["input"]
        assert SYSTEM_PROMPT not in cmd

    def test_embedded_system_prompt_is_the_custom_one(self, fake_cli, custom, tmp_path):
        from mhd_pos_benchmark.adapters.generic_cli import GenericCliAdapter

        adapter = GenericCliAdapter(
            preset="codex", model="m", chunk_size=10, cache_dir=tmp_path, tagset=custom,
        )
        adapter.predict(_document(2))
        stdin = fake_cli[0][1]["input"]
        assert custom.system_prompt in stdin
        assert "Critical Distinctions" in SYSTEM_PROMPT
        assert "Critical Distinctions" not in stdin

    def test_a_tag_of_the_default_set_is_rejected(self, fake_cli, custom, tmp_path, monkeypatch):
        from mhd_pos_benchmark.adapters.generic_cli import GenericCliAdapter

        monkeypatch.setattr(
            "mhd_pos_benchmark.adapters.generic_cli.subprocess.run",
            lambda cmd, **kw: subprocess.CompletedProcess(cmd, 0, stdout='["NOM", "VRB"]', stderr=""),
        )
        monkeypatch.setattr("mhd_pos_benchmark.adapters.generic_cli.time.sleep", lambda _: None)
        adapter = GenericCliAdapter(
            preset="codex", model="m", chunk_size=10, cache_dir=tmp_path, tagset=custom,
            max_retries=1,
        )
        with pytest.raises(RuntimeError, match="invalid tags"):
            adapter.predict(_document(2))

    def test_the_tagset_changes_the_cache_identity_and_is_recorded(
        self, fake_cli, custom, tmp_path
    ):
        from mhd_pos_benchmark.adapters.generic_cli import GenericCliAdapter

        default = GenericCliAdapter(preset="claude", model="m", cache_dir=tmp_path / "a")
        own = GenericCliAdapter(preset="claude", model="m", cache_dir=tmp_path / "b", tagset=custom)
        assert default._cache.config_hash != own._cache.config_hash
        assert "tagset" not in default.run_info()
        assert own.run_info()["tagset"] == {"name": "tags", "tags": ["N", "V"]}


def test_another_explanation_is_another_cache_identity(fake_cli, monkeypatch, tmp_path):
    """Same tags, same task line, other explanation: the instruction changed, so the cache must."""
    from mhd_pos_benchmark.adapters.generic_api import GenericApiAdapter
    from mhd_pos_benchmark.adapters.generic_cli import GenericCliAdapter

    mod = types.ModuleType("openai")
    mod.OpenAI = lambda **kwargs: types.SimpleNamespace()
    monkeypatch.setitem(sys.modules, "openai", mod)
    one = make_tagset([("N", "noun"), ("V", "verb")])
    two = make_tagset([("N", "a thing"), ("V", "an action")])
    assert one.user_prompt_template == two.user_prompt_template
    hashes = set()
    for tagset in (one, two):
        hashes.add(GenericCliAdapter(
            preset="claude", model="m", cache_dir=tmp_path / "c", tagset=tagset,
        )._cache.config_hash)
        hashes.add(GenericApiAdapter(
            api_base="http://localhost:11434/v1", model="m", cache_dir=tmp_path / "a",
            tagset=tagset,
        )._cache.config_hash)
    assert len(hashes) == 4


class _FakeCompletions:
    def __init__(self):
        self.kwargs = []

    def create(self, **kwargs):
        self.kwargs.append(kwargs)
        message = types.SimpleNamespace(content='["N", "V"]')
        return types.SimpleNamespace(choices=[types.SimpleNamespace(message=message)])


class TestApiAdapterWithTagset:
    def test_the_custom_prompt_is_the_system_message(self, monkeypatch, custom, tmp_path):
        mod = types.ModuleType("openai")
        mod.OpenAI = lambda **kwargs: types.SimpleNamespace()
        monkeypatch.setitem(sys.modules, "openai", mod)
        from mhd_pos_benchmark.adapters.generic_api import GenericApiAdapter

        adapter = GenericApiAdapter(
            api_base="http://localhost:11434/v1", model="m", cache_dir=tmp_path, tagset=custom,
        )
        completions = _FakeCompletions()
        adapter._client.chat = types.SimpleNamespace(completions=completions)
        assert adapter.predict(_document(2)) == ["N", "V"]
        messages = completions.kwargs[0]["messages"]
        assert messages[0] == {"role": "system", "content": custom.system_prompt}
        assert messages[1]["content"].startswith("Tag each word with exactly one tag from")
        assert json.dumps(adapter.run_info())  # serialisable
        assert adapter.run_info()["tagset"]["tags"] == ["N", "V"]


def test_custom_instruction_says_what_kind_of_text_it_is():
    prompt = make_tagset([("N", "noun"), ("V", "verb")]).system_prompt
    assert prompt.startswith("The text is historical German")
