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
