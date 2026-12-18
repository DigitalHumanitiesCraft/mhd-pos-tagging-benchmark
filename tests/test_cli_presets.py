"""Tests for built-in CLI preset isolation flags."""

from __future__ import annotations

from mhd_pos_benchmark.adapters.cli_presets import get_preset
from mhd_pos_benchmark.adapters.generic_cli import GenericCliAdapter


def test_claude_preset_disables_user_setting_sources(monkeypatch, tmp_path):
    """--setting-sources "" keeps ~/.claude/ rules and skills out of benchmark calls."""
    monkeypatch.setattr(
        "mhd_pos_benchmark.adapters.generic_cli.shutil.which",
        lambda _: "/usr/bin/claude",
    )
    preset = get_preset("claude")
    assert preset is not None
    assert "--setting-sources" in preset.command

    adapter = GenericCliAdapter(preset="claude", cache_dir=tmp_path)
    try:
        cmd, _ = adapter._build_command("Tag each word.")
        idx = cmd.index("--setting-sources")
        assert cmd[idx + 1] == ""
        assert cmd[cmd.index("--tools") + 1] == ""
        assert "--strict-mcp-config" in cmd
        assert "--disable-slash-commands" in cmd
    finally:
        adapter.close()


def _command(monkeypatch, tmp_path, preset: str, prompt: str = "Tag each word."):
    monkeypatch.setattr(
        "mhd_pos_benchmark.adapters.generic_cli.shutil.which",
        lambda name: f"/usr/bin/{name}",
    )
    adapter = GenericCliAdapter(preset=preset, cache_dir=tmp_path)
    try:
        cmd, _ = adapter._build_command(prompt)
        return cmd, adapter
    finally:
        adapter.close()


def test_codex_preset_ignores_user_config_and_rules(monkeypatch, tmp_path):
    """Without these two flags the probe could write files through codex."""
    cmd, _ = _command(monkeypatch, tmp_path, "codex")
    assert "--ignore-user-config" in cmd
    assert "--ignore-rules" in cmd
    assert "--ephemeral" in cmd
    # The prompt marker for stdin stays the last argument.
    assert cmd[-1] == "-"
    assert cmd.index("--ignore-rules") < cmd.index("-m")


def test_antigravity_preset_keeps_prompt_directly_after_p(monkeypatch, tmp_path):
    """agy ignores prompt and --model unless -p is last with the prompt after it."""
    cmd, _ = _command(monkeypatch, tmp_path, "antigravity", prompt="PROMPT-MARKER")
    assert "--disable-slash-commands" in cmd
    assert cmd[-2] == "-p"
    assert "PROMPT-MARKER" in cmd[-1]


def test_every_builtin_preset_runs_in_an_isolated_directory():
    """For codex and agy the empty directory is the only project-file isolation."""
    from mhd_pos_benchmark.adapters.cli_presets import BUILTIN_PRESETS

    assert set(BUILTIN_PRESETS) == {"claude", "gemini", "antigravity", "codex", "copilot"}
    for name, preset in BUILTIN_PRESETS.items():
        assert preset.isolate_cwd is True, name
