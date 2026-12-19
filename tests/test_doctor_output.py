"""`doctor` writes UTF-8 to a file, names the isolation per program, and the groups register."""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
from pathlib import Path

import click
import pytest
from click.testing import CliRunner

from mhd_pos_benchmark import cli as cli_module
from mhd_pos_benchmark.doctor import (
    ISOLATION,
    ISOLATION_PROBED,
    CheckResult,
    check_isolation,
)

ROOT = Path(__file__).resolve().parent.parent
PROBE_FILE = ROOT / "docs" / "isolation-probe-2026-12-18.json"
PROGRAM_OF_PRESET = {"claude": "claude", "codex": "codex", "antigravity": "agy"}


class TestRedirect:
    @pytest.mark.skipif(sys.platform != "win32", reason="the legacy code page is a Windows thing")
    def test_doctor_into_a_file_ends_with_exit_0(self, tmp_path):
        """Acceptance: `python -m mhd_pos_benchmark.cli doctor > file` on Windows."""
        env = {k: v for k, v in os.environ.items() if k not in {"PYTHONIOENCODING", "PYTHONUTF8"}}
        env["PYTHONPATH"] = str(ROOT / "src")
        out = tmp_path / "doctor.txt"
        err = tmp_path / "doctor.err"
        with out.open("wb") as o, err.open("wb") as e:
            done = subprocess.run(
                [sys.executable, "-m", "mhd_pos_benchmark.cli", "doctor"],
                stdout=o, stderr=e, env=env, cwd=tmp_path, timeout=120, check=False,
            )
        assert done.returncode == 0, err.read_text(encoding="utf-8", errors="replace")
        text = out.read_text(encoding="utf-8")
        assert "System Check" in text
        assert "Isolation of the programs found" in text or "CLI Tools:" in text
        assert "UnicodeEncodeError" not in err.read_text(encoding="utf-8", errors="replace")

    @pytest.mark.skipif(sys.platform != "win32", reason="the legacy code page is a Windows thing")
    def test_characters_outside_the_legacy_code_page_reach_a_file(self, tmp_path):
        """The doctor text has no such character now, so use a command that writes them."""
        code = (
            "import sys, click\n"
            "from mhd_pos_benchmark import cli_try\n"
            "@cli_try.group.command('zz-chars')\n"
            "def chars():\n"
            "    click.echo('out \\u2713 \\u017f \\u2014')\n"
            "    click.echo('err \\u2717 \\u2192', err=True)\n"
            "    from mhd_pos_benchmark.cli import console\n"
            "    console.print('rich \\u2713 \\u2e17')\n"
            "from mhd_pos_benchmark.cli import cli\n"
            "cli()\n"
        )
        env = {k: v for k, v in os.environ.items() if k not in {"PYTHONIOENCODING", "PYTHONUTF8"}}
        env["PYTHONPATH"] = str(ROOT / "src")
        out, err = tmp_path / "o.txt", tmp_path / "e.txt"
        with out.open("wb") as o, err.open("wb") as e:
            done = subprocess.run(
                [sys.executable, "-c", code, "zz-chars"],
                stdout=o, stderr=e, env=env, cwd=tmp_path, timeout=120, check=False,
            )
        assert done.returncode == 0, err.read_text(encoding="utf-8", errors="replace")
        text = out.read_text(encoding="utf-8")
        assert "out \u2713 \u017f \u2014" in text
        assert "rich \u2713 \u2e17" in text
        assert "err \u2717 \u2192" in err.read_text(encoding="utf-8")

    def test_use_utf8_output_survives_a_legacy_stream(self, monkeypatch):
        raw = io.BytesIO()
        legacy = io.TextIOWrapper(raw, encoding="cp1252", errors="strict")
        monkeypatch.setattr(sys, "stdout", legacy)
        monkeypatch.setattr(sys, "stderr", io.TextIOWrapper(io.BytesIO(), encoding="cp1252"))
        cli_module.use_utf8_output()
        print("\u2713 \u2192 \u2014 \u017f")
        print("lone \ud800 surrogate")  # cannot be encoded at all: replaced, never fatal
        sys.stdout.flush()
        lines = raw.getvalue().decode("utf-8").splitlines()
        assert lines == ["\u2713 \u2192 \u2014 \u017f", "lone ? surrogate"]

    def test_a_stream_without_reconfigure_is_left_alone(self, monkeypatch):
        class Plain:
            def write(self, text):
                return len(text)

        monkeypatch.setattr(sys, "stdout", Plain())
        monkeypatch.setattr(sys, "stderr", Plain())
        cli_module.use_utf8_output()

    def test_main_sets_up_utf8_before_the_command_runs(self, monkeypatch):
        calls = []
        monkeypatch.setattr(cli_module, "use_utf8_output", lambda: calls.append("utf8"))
        with pytest.raises(SystemExit):
            cli_module.cli.main(["--help"], standalone_mode=True)
        assert calls == ["utf8"]


class TestIsolation:
    def test_the_table_matches_the_stored_probe(self):
        """claude: every preset probe missed. codex and agy: some reached the model."""
        probe = json.loads(PROBE_FILE.read_text(encoding="utf-8"))
        assert probe["probed_at"].startswith(ISOLATION_PROBED)
        for preset, program in PROGRAM_OF_PRESET.items():
            rows = [r for r in probe["rows"] if r["preset"] == preset and r["variant"] == "preset"]
            assert len(rows) == 3, preset
            reached = any(r["hit"] for r in rows)
            expected = "leaks" if reached else "isolated"
            assert ISOLATION[program].state == expected, preset
        probed = set(probe["presets"])
        for program, iso in ISOLATION.items():
            if program not in PROGRAM_OF_PRESET.values():
                assert iso.state == "not probed", program
        assert probed == set(PROGRAM_OF_PRESET)

    def _found(self, names):
        from mhd_pos_benchmark.doctor import _CLI_TOOLS

        return [
            CheckResult(display, "ok" if binary in names else "warn", "x")
            for binary, display, _, _ in _CLI_TOOLS
        ]

    def test_one_line_per_program_found_and_none_for_the_missing(self):
        lines = check_isolation(self._found({"claude", "codex", "agy", "copilot"}))
        assert [r.name for r in lines] == ["Claude", "Antigravity", "Codex", "Copilot"]
        by_name = {r.name: r for r in lines}
        assert by_name["Claude"].status == "ok"
        assert by_name["Claude"].message.startswith("isolated")
        for name in ("Antigravity", "Codex"):
            assert by_name[name].status == "warn"
            assert by_name[name].message.startswith("NOT isolated")
        assert by_name["Copilot"].message.startswith("isolation unknown")

    def test_nothing_found_gives_no_line(self):
        assert check_isolation(self._found(set())) == []

    def test_doctor_prints_the_isolation_in_words(self, monkeypatch):
        monkeypatch.setattr(
            "mhd_pos_benchmark.doctor.resolve_real_executable",
            lambda name: f"/bin/{name}" if name in {"claude", "codex"} else None,
        )
        monkeypatch.setattr("mhd_pos_benchmark.doctor.shutil.which", lambda *a, **k: None)
        result = CliRunner().invoke(cli_module.cli, ["doctor"])
        assert result.exit_code == 0, result.output
        out = " ".join(result.output.split())
        assert "Claude: isolated" in out
        assert "Codex: NOT isolated" in out
        assert "Antigravity: " not in out
        assert "Claude found" in out and "Gemini missing" in out
        assert "\u2713" not in result.output and "\u2717" not in result.output


class TestHintsAfterTheDependencyChange:
    """openai and openpyxl are base dependencies, so no hint sends anyone to the extra."""

    def test_missing_openai_points_to_a_plain_reinstall(self, monkeypatch):
        from mhd_pos_benchmark.doctor import check_openai_sdk

        monkeypatch.setitem(sys.modules, "openai", None)
        result = check_openai_sdk()
        assert result.status == "warn"
        assert "[api]" not in result.fix_hint
        assert "pip install -e ." in result.fix_hint

    def test_the_nothing_found_advice_has_no_extra(self):
        from mhd_pos_benchmark.doctor import suggest_commands

        text = "\n".join(suggest_commands([], [], [], corpus_found=True))
        assert "No taggers detected" in text
        assert "[api]" not in text

    def test_pyproject_lists_both_as_base_dependencies(self):
        import tomllib

        data = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
        base = " ".join(data["project"]["dependencies"])
        assert "openai>=" in base and "openpyxl>=" in base
        assert any(d.startswith("openai") for d in data["project"]["optional-dependencies"]["api"])


class TestRegisteredGroups:
    def test_modules_exist_and_hold_a_group(self):
        from mhd_pos_benchmark import cli_tagging, cli_try

        assert isinstance(cli_try.group, click.Group)
        assert isinstance(cli_tagging.group, click.Group)

    def test_a_command_of_a_group_reaches_the_program(self):
        root = click.Group("root")
        group = click.Group("g")

        @group.command("hello")
        def hello():
            click.echo("hi")

        cli_module.register_groups(root, group)
        result = CliRunner().invoke(root, ["hello"])
        assert result.exit_code == 0
        assert result.output.strip() == "hi"

    def test_cli_registers_both_modules_at_import(self):
        from mhd_pos_benchmark import cli_tagging, cli_try

        @cli_try.group.command("zz-probe-try")
        def probe_try():
            click.echo("try")

        @cli_tagging.group.command("zz-probe-tag")
        def probe_tag():
            click.echo("tag")

        try:
            cli_module.register_groups(cli_module.cli, cli_try.group, cli_tagging.group)
            for name, word in (("zz-probe-try", "try"), ("zz-probe-tag", "tag")):
                result = CliRunner().invoke(cli_module.cli, [name])
                assert result.output.strip() == word
        finally:
            cli_module.cli.commands.pop("zz-probe-try", None)
            cli_module.cli.commands.pop("zz-probe-tag", None)
            cli_try.group.commands.pop("zz-probe-try", None)
            cli_tagging.group.commands.pop("zz-probe-tag", None)

    def test_importing_cli_registers_what_the_modules_hold(self):
        """A fresh interpreter: commands added before cli is imported are in the program."""
        code = (
            "import click\n"
            "from mhd_pos_benchmark import cli_try, cli_tagging\n"
            "cli_try.group.add_command(click.Command('aa', callback=lambda: None))\n"
            "cli_tagging.group.add_command(click.Command('bb', callback=lambda: None))\n"
            "from mhd_pos_benchmark.cli import cli\n"
            "print(sorted(n for n in cli.commands if n in ('aa', 'bb')))"
        )
        env = {**os.environ, "PYTHONPATH": str(ROOT / "src")}
        done = subprocess.run(
            [sys.executable, "-c", code], capture_output=True, text=True, env=env, timeout=120,
        )
        assert done.returncode == 0, done.stderr
        assert done.stdout.strip() == "['aa', 'bb']"


@pytest.mark.parametrize("system, command", [
    ("nt", '$env:GEMINI_API_KEY = "your-key"'), ("posix", "export GEMINI_API_KEY=your-key"),
])
def test_the_command_for_a_key_fits_the_system(monkeypatch, system, command):
    from types import SimpleNamespace

    from mhd_pos_benchmark.adapters import generic_api
    monkeypatch.setattr(generic_api, "os", SimpleNamespace(name=system))
    assert command in generic_api.how_to_set_key("GEMINI_API_KEY")


def test_doctor_says_how_to_set_a_key(monkeypatch):
    from click.testing import CliRunner

    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    out = CliRunner().invoke(cli_module.cli, ["doctor"]).output
    assert "To set a key, for example:" in out
    assert "GEMINI_API_KEY = " in out or "export GEMINI_API_KEY=" in out
