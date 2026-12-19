"""An npm .cmd wrapper is bypassed for every preset, so no instruction is cut.

cmd.exe passes only the first line of a multi-line argument through a batch
wrapper. The claude preset gives its system prompt as such an argument.
"""

from __future__ import annotations

import json
import shutil
import sys

import pytest

from mhd_pos_benchmark.adapters.generic_cli import GenericCliAdapter, _npm_shim_launcher
from mhd_pos_benchmark.adapters.prompt_template import SYSTEM_PROMPT
from mhd_pos_benchmark.data.corpus import Document, Token

NODE = shutil.which("node")

# What npm writes for a package, shortened to the line that starts the program.
CMD_TEXT = (
    '@ECHO off\r\nGOTO start\r\n:find_dp0\r\nSET dp0=%~dp0\r\nEXIT /b\r\n:start\r\n'
    'SETLOCAL\r\nCALL :find_dp0\r\n'
    'endLocal & goto #_undefined_# 2>NUL || title %COMSPEC% & '
    '"%_prog%"  "%dp0%\\node_modules\\@vendor\\tool\\{target}" %*\r\n'
)

# Prints what it received, so a test can see what a wrapper would have cut.
CLI_JS = """
const fs = require('fs');
const stdin = fs.readFileSync(0, 'utf8');
fs.writeFileSync(process.env.DUMP_FILE, JSON.stringify({argv: process.argv.slice(2), stdin}));
process.stdout.write(JSON.stringify({result: JSON.stringify(['NOM', 'NOM'])}));
"""


def _package(tmp_path, name="claude", target="cli.js", write_target=True):
    folder = tmp_path / "npm"
    package = folder / "node_modules" / "@vendor" / "tool"
    package.mkdir(parents=True, exist_ok=True)
    if write_target:
        (package / target).write_text(CLI_JS, encoding="utf-8")
    wrapper = folder / f"{name}.cmd"
    wrapper.write_text(CMD_TEXT.format(target=target), encoding="utf-8", newline="")
    return wrapper


def _document():
    tokens = [
        Token(id=f"t{i}", form_diplomatic=f"w{i}", form_modernized="", pos_hits="", pos_mhdbdb="X")
        for i in range(2)
    ]
    return Document(id="D1", tokens=tokens)


def _adapter(monkeypatch, tmp_path, wrapper, preset):
    monkeypatch.setattr(
        "mhd_pos_benchmark.doctor.resolve_real_executable", lambda name: str(wrapper)
    )
    return GenericCliAdapter(preset=preset, cache_dir=tmp_path / "cache", model="m", delay=0)


@pytest.mark.skipif(NODE is None, reason="node is not installed")
class TestBypass:
    @pytest.mark.parametrize("preset", ["claude", "codex", "antigravity", "copilot"])
    def test_every_preset_calls_node_with_the_script(self, monkeypatch, tmp_path, preset):
        wrapper = _package(tmp_path, name=preset)
        adapter = _adapter(monkeypatch, tmp_path, wrapper, preset)
        cmd, _ = adapter._build_command("Tag each word.")
        assert cmd[0] == NODE
        assert cmd[1].endswith("cli.js")
        assert "tool" in cmd[1]
        assert ".cmd" not in " ".join(cmd).lower()

    def test_an_exe_target_is_called_without_node(self, tmp_path):
        folder = tmp_path / "npm"
        package = folder / "node_modules" / "@vendor" / "tool" / "bin"
        package.mkdir(parents=True)
        (package / "claude.exe").write_bytes(b"MZ")
        wrapper = folder / "claude.cmd"
        wrapper.write_text(CMD_TEXT.format(target="bin\\claude.exe"), encoding="utf-8")
        launcher = _npm_shim_launcher(str(wrapper))
        assert launcher is not None
        assert len(launcher) == 1 and launcher[0].lower().endswith("claude.exe")

    @pytest.mark.skipif(sys.platform != "win32", reason="runs the wrapper through node only here")
    def test_the_whole_instruction_arrives(self, monkeypatch, tmp_path):
        """Acceptance: no part of the system prompt is lost on the way."""
        dump = tmp_path / "dump.json"
        monkeypatch.setenv("DUMP_FILE", str(dump))
        wrapper = _package(tmp_path)
        adapter = _adapter(monkeypatch, tmp_path, wrapper, "claude")
        assert adapter.predict(_document()) == ["NOM", "NOM"]
        got = json.loads(dump.read_text(encoding="utf-8"))
        flag = got["argv"].index("--system-prompt")
        assert got["argv"][flag + 1] == SYSTEM_PROMPT
        assert "\n" in SYSTEM_PROMPT and len(SYSTEM_PROMPT) > 1000
        assert "w0" in got["stdin"] and "w1" in got["stdin"]


class TestNoBypassPossible:
    """A wrapper that cannot be bypassed must not run a call that would be cut."""

    def test_the_script_is_missing_and_the_system_prompt_is_a_flag(self, monkeypatch, tmp_path):
        wrapper = _package(tmp_path, write_target=False)
        with pytest.raises(OSError, match=r"npm wrapper.*first line break.*Node\.js"):
            _adapter(monkeypatch, tmp_path, wrapper, "claude")

    def test_the_script_is_missing_and_the_prompt_is_an_argument(self, monkeypatch, tmp_path):
        wrapper = _package(tmp_path, name="copilot", write_target=False)
        with pytest.raises(OSError, match="npm wrapper"):
            _adapter(monkeypatch, tmp_path, wrapper, "copilot")

    def test_node_is_missing(self, monkeypatch, tmp_path):
        wrapper = _package(tmp_path)
        monkeypatch.setattr("mhd_pos_benchmark.adapters.generic_cli.shutil.which", lambda *a: None)
        with pytest.raises(OSError, match="npm wrapper"):
            _adapter(monkeypatch, tmp_path, wrapper, "claude")

    def test_a_stdin_only_preset_keeps_the_wrapper_and_warns(self, monkeypatch, tmp_path, caplog):
        wrapper = _package(tmp_path, name="codex", write_target=False)
        with caplog.at_level("WARNING"):
            adapter = _adapter(monkeypatch, tmp_path, wrapper, "codex")
        cmd, stdin = adapter._build_command("Tag each word.")
        assert cmd[0] == str(wrapper)
        assert stdin is not None
        assert "only the wrapper" in caplog.text

    def test_a_real_executable_is_left_alone(self, monkeypatch, tmp_path):
        exe = tmp_path / "claude.exe"
        exe.write_bytes(b"MZ")
        adapter = _adapter(monkeypatch, tmp_path, exe, "claude")
        cmd, _ = adapter._build_command("Tag each word.")
        assert cmd[0] == str(exe)
