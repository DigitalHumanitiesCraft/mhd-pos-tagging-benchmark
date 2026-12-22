"""Tests for preselect.py. No program is run and no real model list is read."""

from __future__ import annotations

import json
import subprocess

import pytest

from mhd_pos_benchmark.modelspec import ModelSpec
from mhd_pos_benchmark.preselect import (
    EXAMPLE,
    DiscoveryError,
    agy_models,
    codex_models,
    preselect,
)

# A model list in the form `agy models` prints it (read 2026-12-19): a line
# without a tab first, then ID<TAB>display name.
AGY_OUTPUT = (
    "Fetching available models...\n"
    "gemini-4-neon-high\tGemini Neon (High)\n"
    "gemini-4-neon-medium\tGemini Neon (Medium)\n"
    "gemini-4-neon-low\tGemini Neon (Low)\n"
    "gemini-4-carbon-low\tGemini Carbon (Low)\n"
    "claude-opus-5-5-high\tClaude Opus 5.5 (High)\n"
)


def _codex_cache(tmp_path, entries):
    path = tmp_path / "models_cache.json"
    path.write_text(json.dumps({"models": entries}), encoding="utf-8")
    return path


def _entry(slug, priority, visibility="list"):
    return {"slug": slug, "priority": priority, "visibility": visibility}


CODEX_ENTRIES = [
    _entry("gpt-b", 3),
    _entry("hidden", 1, "hide"),
    _entry("gpt-a", 2),
    _entry("gpt-c", 9),
]


def _finder(*present):
    return lambda name: f"/fake/{name}" if name in present else None


def _agy_list(ids):
    return lambda path: list(ids)


def specs(models):
    return [str(m) for m in models]


class TestCodexModels:
    def test_lowest_priority_first_and_hidden_models_skipped(self, tmp_path):
        assert codex_models(_codex_cache(tmp_path, CODEX_ENTRIES)) == ["gpt-a", "gpt-b", "gpt-c"]

    def test_missing_file_is_a_discovery_error(self, tmp_path):
        with pytest.raises(DiscoveryError, match="cannot be read"):
            codex_models(tmp_path / "nope.json")

    @pytest.mark.parametrize("bad", [
        [{"slug": "x", "visibility": "list"}],                       # no priority
        [{"slug": "x", "priority": "1", "visibility": "list"}],      # priority is text
        [{"slug": "x", "priority": True, "visibility": "list"}],     # bool is no number
        [{"priority": 1, "visibility": "list"}],                     # no slug
        ["not an object"],
    ])
    def test_an_entry_of_unknown_shape_is_an_error_even_when_hidden(self, tmp_path, bad):
        with pytest.raises(DiscoveryError):
            codex_models(_codex_cache(tmp_path, bad))

    def test_a_file_without_models_is_an_error(self, tmp_path):
        path = tmp_path / "c.json"
        path.write_text('{"fetched_at": 1}', encoding="utf-8")
        with pytest.raises(DiscoveryError, match="no list 'models'"):
            codex_models(path)


class TestAgyModels:
    def _runner(self, stdout, returncode=0, stderr=""):
        return lambda cmd, **kw: subprocess.CompletedProcess(cmd, returncode, stdout, stderr)

    def test_takes_the_id_before_the_tab(self):
        ids = agy_models("agy", self._runner(AGY_OUTPUT))
        assert ids[0] == "gemini-4-neon-high"
        assert "Fetching available models..." not in ids
        assert len(ids) == 5

    def test_an_unknown_id_form_is_an_error(self):
        with pytest.raises(DiscoveryError, match="does not know"):
            agy_models("agy", self._runner("Gemini Neon (High)\tx y\n"))

    def test_a_failing_program_is_an_error_with_a_hint(self):
        with pytest.raises(DiscoveryError, match="sign in"):
            agy_models("agy", self._runner("", returncode=1, stderr="not logged in"))


class TestPreselect:
    def test_claude_alone_gives_opus_and_sonnet(self):
        sel = preselect(which=_finder("claude"), environ={})
        assert specs(sel.chosen) == ["claude:claude-opus-5-5", "claude:claude-sonnet-5-5"]
        assert sel.programs == ["claude"]
        assert sel.problems == []

    def test_fable_is_never_chosen_but_is_shown(self):
        sel = preselect(which=_finder("claude"), environ={})
        assert "claude:claude-fable-5-2" not in specs(sel.chosen)
        assert "claude:claude-fable-5-2" in specs(sel.not_chosen)
        assert "claude:claude-haiku-5-5" in specs(sel.not_chosen)

    def test_codex_alone_gives_the_two_lowest_priorities(self, tmp_path):
        cache = _codex_cache(tmp_path, CODEX_ENTRIES)
        sel = preselect(which=_finder("codex"), codex_cache=cache, environ={})
        assert specs(sel.chosen) == ["codex:gpt-a", "codex:gpt-b"]
        assert specs(sel.not_chosen) == ["codex:gpt-c"]

    def test_agy_alone_gives_the_first_two_preferred_hits(self):
        sel = preselect(which=_finder("agy"), list_agy=_agy_list(
            ["gemini-4-neon-high", "gemini-4-neon-low", "gemini-4-carbon-low",
             "gemini-4-neon-medium"]), environ={})
        # the order of the preference list counts, not the order of the program
        assert specs(sel.chosen) == [
            "antigravity:gemini-4-carbon-low", "antigravity:gemini-4-neon-medium",
        ]
        assert "antigravity:gemini-4-neon-low" in specs(sel.not_chosen)
        assert "antigravity:gemini-4-neon-high" in specs(sel.not_chosen)

    def test_agy_with_one_preferred_hit(self):
        sel = preselect(which=_finder("agy"), list_agy=_agy_list(
            ["gemini-4-neon-low", "claude-opus-5-5-high"]), environ={})
        assert specs(sel.chosen) == ["antigravity:gemini-4-neon-low"]

    def test_several_programs_give_one_model_each(self, tmp_path):
        cache = _codex_cache(tmp_path, CODEX_ENTRIES)
        sel = preselect(
            which=_finder("claude", "codex", "agy"), codex_cache=cache,
            list_agy=_agy_list(["gemini-4-carbon-low", "gemini-4-neon-medium"]), environ={},
        )
        assert specs(sel.chosen) == [
            "claude:claude-opus-5-5", "codex:gpt-a", "antigravity:gemini-4-carbon-low",
        ]
        assert len(sel.chosen) <= 3
        # what was not taken is shown
        assert {"claude:claude-sonnet-5-5", "codex:gpt-b", "antigravity:gemini-4-neon-medium"} <= set(
            specs(sel.not_chosen))

    def test_a_program_without_a_list_is_a_problem_and_the_others_still_run(self, tmp_path):
        sel = preselect(
            which=_finder("claude", "codex"), codex_cache=tmp_path / "missing.json", environ={},
        )
        assert specs(sel.chosen) == ["claude:claude-opus-5-5", "claude:claude-sonnet-5-5"]
        assert any(p.startswith("codex:") and "cannot be read" in p for p in sel.problems)

    def test_codex_with_only_hidden_models_is_a_problem(self, tmp_path):
        cache = _codex_cache(tmp_path, [_entry("a", 1, "hide")])
        sel = preselect(which=_finder("codex"), codex_cache=cache, environ={})
        assert sel.chosen == []
        assert any("lists no model" in p for p in sel.problems)

    def test_nothing_found_explains_with_an_example(self):
        sel = preselect(which=_finder(), environ={})
        assert sel.chosen == []
        assert any(EXAMPLE in p for p in sel.problems)

    def test_agy_without_a_usual_model_says_so(self):
        sel = preselect(which=_finder("agy"), list_agy=_agy_list(["other-model"]), environ={})
        assert sel.chosen == []
        assert any("none of the usual models" in p for p in sel.problems)
        assert any(EXAMPLE in p for p in sel.problems)

    def test_ollama_and_api_keys_are_suggested_never_chosen(self):
        sel = preselect(
            which=_finder("claude", "ollama"),
            environ={"GEMINI_API_KEY": "abc", "OPENAI_API_KEY": ""},
        )
        assert any(s.startswith("ollama:") for s in sel.suggestions)
        assert any(s.startswith("gemini:") for s in sel.suggestions)
        assert not any(s.startswith("openai:") for s in sel.suggestions)  # empty key
        assert all(m.route in ("claude",) for m in sel.chosen)

    def test_a_chosen_model_is_a_model_spec(self):
        sel = preselect(which=_finder("claude"), environ={})
        assert all(isinstance(m, ModelSpec) for m in sel.chosen + sel.not_chosen)
