"""Tests for modelspec.py: ROUTE:MODEL parsing, default settings, adapter construction."""

from __future__ import annotations

import sys
import types

import pytest

from mhd_pos_benchmark.adapters.cli_presets import BUILTIN_PRESETS
from mhd_pos_benchmark.adapters.prompt_template import make_tagset
from mhd_pos_benchmark.modelspec import (
    CLAUDE_VERSIONS,
    FALLBACK_CHUNK,
    ModelSpec,
    default_settings,
    make_adapter,
    parse_model_spec,
    parse_model_specs,
    read_models,
)


class TestFixedVersions:
    """`opus` moves to a new version with an update of Claude Code, the saved answers do not (#2)."""

    @pytest.mark.parametrize("written,model", [
        ("opus", "claude-opus-5-5"),
        ("sonnet", "claude-sonnet-5-5"),
        ("haiku", "claude-haiku-5-5"),
        ("fable", "claude-fable-5-2"),
        ("Opus", "claude-opus-5-5"),
        ("opus[1m]", "claude-opus-5-5[1m]"),
        ("claude-opus-5-5", "claude-opus-5-5"),
        ("claude-opus-5-6", "claude-opus-5-6"),
    ])
    def test_a_short_name_of_claude_is_a_fixed_version(self, written, model):
        assert parse_model_spec(f"claude:{written}") == ModelSpec("claude", model)

    @pytest.mark.parametrize("written", ["best", "default", "opusplan", "opusplan[1m]"])
    def test_a_name_without_a_fixed_version_is_an_error(self, written):
        with pytest.raises(ValueError, match="has no fixed version here"):
            parse_model_spec(f"claude:{written}")

    def test_only_the_route_claude_is_changed(self):
        assert parse_model_spec("copilot:opus").model == "opus"
        own = {"mine": "tool -m {model}"}
        assert parse_model_spec("mine:opus", own).model == "opus"

    def test_the_short_and_the_full_name_are_the_same_model(self):
        with pytest.raises(ValueError, match="listed twice"):
            parse_model_specs("claude:opus,claude:claude-opus-5-5")

    def test_the_names_of_saved_runs_can_be_kept(self):
        assert [s.model for s in read_models("claude:opus,claude:claude-opus-5-5", pin=False)] == [
            "opus", "claude-opus-5-5"]

    def test_opus_is_the_default_of_the_preset(self):
        assert CLAUDE_VERSIONS["opus"] == BUILTIN_PRESETS["claude"].default_model


class TestParse:
    def test_splits_at_the_first_colon(self):
        assert parse_model_spec("claude:x") == ModelSpec("claude", "x")
        assert parse_model_spec("ollama:qwen2.5:14b") == ModelSpec("ollama", "qwen2.5:14b")
        assert str(parse_model_spec("  codex:gpt-6.3-astra ")) == "codex:gpt-6.3-astra"

    def test_every_route_of_the_plan_is_known(self):
        for route in ("claude", "codex", "antigravity", "copilot",
                      "openai", "gemini", "mistral", "groq", "ollama"):
            assert parse_model_spec(f"{route}:m").route == route

    def test_kind_and_locality(self):
        assert parse_model_spec("claude:opus").kind == "cli"
        assert parse_model_spec("gemini:g").kind == "api"
        assert parse_model_spec("ollama:q").is_local
        assert not parse_model_spec("gemini:g").is_local

    @pytest.mark.parametrize("name", ["gpt-oss:120b-cloud", "glm-4.6:cloud", "GPT-OSS:120B-Cloud"])
    def test_a_cloud_model_of_ollama_is_not_local(self, name):
        spec = parse_model_spec(f"ollama:{name}")
        assert not spec.is_local
        settings = default_settings(spec)
        assert settings.chunk_size == 2000 and not settings.split_on_mismatch

    def test_unknown_route_lists_the_valid_ones(self):
        with pytest.raises(ValueError, match="Unknown route 'cluade'") as info:
            parse_model_spec("cluade:opus")
        assert "antigravity" in str(info.value) and "ollama" in str(info.value)

    def test_agy_is_pointed_to_antigravity(self):
        with pytest.raises(ValueError, match="Did you mean antigravity"):
            parse_model_spec("agy:gemini-4-carbon-low")

    @pytest.mark.parametrize("text", ["claude", "claude:", "claude:  ", ":opus", "", "  "])
    def test_route_alone_or_empty_is_an_error(self, text):
        with pytest.raises(ValueError):
            parse_model_spec(text)

    def test_a_route_without_a_model_says_what_to_write(self):
        with pytest.raises(ValueError, match=r"Write codex:<model>"):
            parse_model_spec("codex")

    def test_list(self):
        assert parse_model_specs("claude:opus,codex:x") == [
            ModelSpec("claude", "claude-opus-5-5"), ModelSpec("codex", "x"),
        ]

    def test_list_rejects_empty_entry_and_duplicate(self):
        with pytest.raises(ValueError, match="empty entry"):
            parse_model_specs("claude:opus,,codex:x")
        with pytest.raises(ValueError, match="listed twice"):
            parse_model_specs("claude:opus,claude:opus")


class TestSettings:
    def test_reasoning_is_pinned_as_in_the_published_runs(self):
        assert default_settings(ModelSpec("claude", "opus")).reasoning_effort == "high"
        assert default_settings(ModelSpec("codex", "x")).reasoning_effort == "medium"
        assert default_settings(ModelSpec("antigravity", "x")).reasoning_effort is None
        assert default_settings(ModelSpec("copilot", "x")).reasoning_effort is None
        assert default_settings(ModelSpec("gemini", "x")).reasoning_effort is None

    def test_cloud_gets_2000_and_local_gets_20_with_halving(self):
        cloud = default_settings(ModelSpec("claude", "opus"))
        assert (cloud.chunk_size, cloud.split_on_mismatch) == (2000, False)
        api = default_settings(ModelSpec("gemini", "g"))
        assert (api.chunk_size, api.split_on_mismatch) == (2000, False)
        local = default_settings(ModelSpec("ollama", "q"))
        assert (local.chunk_size, local.split_on_mismatch) == (20, True)

    def test_max_chunk_only_lowers(self):
        assert default_settings(ModelSpec("claude", "opus"), max_chunk_size=1500).chunk_size == 1500
        assert default_settings(ModelSpec("ollama", "q"), max_chunk_size=1500).chunk_size == 20

    def test_explicit_chunk_wins_and_is_checked(self):
        assert default_settings(ModelSpec("claude", "opus"), chunk_size=300).chunk_size == 300
        with pytest.raises(ValueError):
            default_settings(ModelSpec("claude", "opus"), chunk_size=0)

    def test_fallback_is_200_for_cloud_and_changes_nothing_for_local(self):
        cloud = default_settings(ModelSpec("claude", "opus")).fallback()
        assert cloud.chunk_size == FALLBACK_CHUNK == 200
        assert cloud.reasoning_effort == "high"
        assert default_settings(ModelSpec("ollama", "q")).fallback().chunk_size == 20


class TestMakeAdapter:
    @pytest.fixture(autouse=True)
    def _fake_programs(self, monkeypatch):
        monkeypatch.setattr(
            "mhd_pos_benchmark.doctor.resolve_real_executable", lambda name: f"/fake/{name}"
        )

    @pytest.mark.parametrize(
        ("spec", "config_hash", "command_hash"),
        [
            ("claude:claude-opus-5-5", "9c84a7d3c37e", "b27ca1b05ff8"),
            ("codex:gpt-6.3-astra", "e41c8327cffc", "251aa3fb916b"),
            ("antigravity:gemini-4-neon-medium", "e41c8327cffc", "66b4ba80a3d7"),
        ],
    )
    def test_defaults_reproduce_the_frozen_c2000_runs(
        self, tmp_path, spec, config_hash, command_hash
    ):
        spec = parse_model_spec(spec)
        adapter = make_adapter(spec, default_settings(spec), tmp_path)
        assert adapter._cache.config_hash == config_hash
        assert adapter._cache._command_hash == command_hash

    def test_fallback_reproduces_the_frozen_c200_runs(self, tmp_path):
        spec = parse_model_spec("claude:claude-opus-5-5")
        adapter = make_adapter(spec, default_settings(spec).fallback(), tmp_path)
        assert adapter._cache.config_hash == "03451cebf191"

    def test_local_model_reproduces_the_frozen_c20_run(self, tmp_path, monkeypatch):
        mod = types.ModuleType("openai")
        mod.OpenAI = lambda **kwargs: types.SimpleNamespace()
        monkeypatch.setitem(sys.modules, "openai", mod)
        spec = parse_model_spec("ollama:qwen2.5:14b")
        adapter = make_adapter(spec, default_settings(spec), tmp_path)
        assert adapter._cache.config_hash == "5cc6facb30f4"  # chunk 20 with halving
        assert adapter._chunk_size == 20 and adapter._split_on_mismatch

    def test_the_cache_sits_in_the_given_folder_under_the_model_name(self, tmp_path):
        spec = parse_model_spec("codex:gpt-6.3-astra")
        adapter = make_adapter(spec, default_settings(spec), tmp_path / "try" / "codex")
        assert adapter._cache.directory == tmp_path / "try" / "codex" / "gpt-6.3-astra"

    def test_the_tagset_reaches_both_kinds_of_adapter(self, tmp_path, monkeypatch):
        mod = types.ModuleType("openai")
        mod.OpenAI = lambda **kwargs: types.SimpleNamespace()
        monkeypatch.setitem(sys.modules, "openai", mod)
        own = make_tagset([("N", "noun"), ("V", "verb")])
        for text in ("claude:opus", "ollama:q"):
            spec = parse_model_spec(text)
            adapter = make_adapter(spec, default_settings(spec), tmp_path, tagset=own)
            assert adapter._tagset is own

    def test_timeout_is_passed_on(self, tmp_path):
        spec = parse_model_spec("codex:x")
        assert make_adapter(spec, default_settings(spec), tmp_path, timeout=900)._timeout == 900
