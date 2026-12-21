"""The command is the same however it was written, and what is printed can be copied.

Findings 3 and 4 of the review: the printed `--harness` option must reach the program
in cmd, PowerShell 5.1, pwsh and Git Bash with the same words, and no file or line of
output may hold a key that was written in the command.
"""

from __future__ import annotations

import base64
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from click.testing import CliRunner

from mhd_pos_benchmark import cli as cli_module
from mhd_pos_benchmark import cli_tagging, cli_try, harness
from mhd_pos_benchmark.modelspec import parse_harnesses, read_models
from mhd_pos_benchmark.preselect import Preselection
from tests.gold_helpers import make_rows, write_table
from tests.harness_helpers import PYTHON, command, option, quoted, read_log

KEY = "sk-abcdef123456"
KEYED = f" --api-key {KEY}"


def canon(text: str) -> str:
    return parse_harnesses([f"a={text}"])["a"]


class TestCanonical:
    @pytest.mark.parametrize(("written", "canonical"), [
        ("tool   -m   {model}", "tool -m {model}"),
        ('"tool" \'-m\' "{model}"', "tool -m {model}"),
        ("tool -m {model} --label \"two words\"", "tool -m {model} --label 'two words'"),
        ("tool -m {model} ''", "tool -m {model} ''"),
        ("tool -m {model} --x=a,b:c", "tool -m {model} --x=a,b:c"),
        ("tool -m {model} {prompt}", "tool -m {model} {prompt}"),
        ('tool -m {model} "it\'s"', "tool -m {model} 'it'\"'\"'s'"),
        ("tool -m {model} 'a$b'", "tool -m {model} 'a$b'"),
    ])
    def test_the_text_is_one_form_and_means_the_same_words(self, written, canonical):
        assert canon(written) == canonical
        assert harness.check_command("a", canonical) == harness.check_command("a", written)
        assert canon(canonical) == canonical, "the canonical text is its own canonical text"

    def test_the_spec_and_the_adapter_use_the_canonical_text(self, tmp_path):
        spec = read_models("a:m", ['a=tool  "-m"   {model}'])[0]
        assert spec.command == "tool -m {model}"

    def test_the_same_command_in_other_quotes_is_the_same_spec_and_the_same_digest(self):
        one = read_models("a:m", ["a=tool -m {model}"])[0]
        other = read_models("a:m", ['a="tool"   -m "{model}"'])[0]
        assert one == other
        assert harness.command_digest(one.command) == harness.command_digest(other.command)


class TestPrinted:
    def test_a_plain_command_is_printed_in_double_quotes(self):
        assert harness.option_text("a", "tool -m {model}") == ' --harness "a=tool -m {model}"'

    @pytest.mark.parametrize("written", [
        "tool -m {model} 'a$b'",          # $
        "tool -m {model} 'a`b'",          # backtick
        "tool -m {model} 'a%b'",          # %
        "tool -m {model} 'a!b'",          # !
        "tool -m {model} 'a\"b'",         # a double quote
        'tool -m {model} "it\'s"',        # a single quote inside a word
        f"tool -m {{model}} --api-key {KEY}",   # a key
    ])
    def test_a_command_that_would_break_in_a_shell_gets_the_placeholder(self, written):
        text = harness.option_text("a", canon(written))
        assert text == ' --harness "a=<your command>"'

    def test_the_hint_of_try_never_holds_a_key_and_says_where_to_put_the_command(self, tmp_path, log):
        result = try_(["--harness", option(extra=KEYED), "--models", "fake:m", "--yes",
                       "--results-dir", str(tmp_path / "res")])
        assert result.exit_code == 0, result.output
        assert KEY not in result.output
        assert '--harness "fake=<your command>" --models fake:m,<another model>' in result.output


def have(program: str) -> bool:
    return shutil.which(program) is not None


PROBE = "import json, sys\nsys.stdout.write(json.dumps(sys.argv[1:]))\n"
SAMPLES = [
    "tool -m {model}",
    "tool --label 'two words' -m {model}",
    "tool -m {model} --x=a,b:c",
    "tool -m {model} ''",
    "tool -m {model} {prompt}",
    "tool -m {model} 'a (b) & c'",
    "tool -m {model} 'x|y;z'",
]


def run_in(shell: str, line: str, tmp_path: Path) -> str:
    if shell == "cmd":
        script = tmp_path / "run.cmd"
        script.write_text(f"@{line}\r\n", encoding="utf-8", newline="")
        done = subprocess.run(["cmd", "/c", str(script)], capture_output=True, text=True, timeout=60)
    elif shell in ("powershell", "pwsh"):
        encoded = base64.b64encode(f"& {line}".encode("utf-16-le")).decode("ascii")
        done = subprocess.run([shell, "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded],
                              capture_output=True, text=True, timeout=60)
    else:
        done = subprocess.run(["bash", "-c", line], capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr
    return done.stdout


@pytest.mark.skipif(sys.platform != "win32", reason="cmd and the two PowerShells")
class TestCopiedIntoAShell:
    @pytest.mark.parametrize("shell", ["cmd", "powershell", "pwsh", "bash"])
    @pytest.mark.parametrize("written", SAMPLES)
    def test_the_words_arrive_as_written(self, shell, written, tmp_path):
        if not have(shell):
            pytest.skip(f"{shell} is not on this machine")
        probe = tmp_path / "argv.py"
        probe.write_text(PROBE, encoding="utf-8")
        canonical = canon(written)
        printed = harness.option_text("a", canonical)
        assert "<your command>" not in printed
        launch = "'" if shell in ("powershell", "pwsh") else '"'
        line = f"{launch}{PYTHON}{launch} {launch}{probe.as_posix()}{launch}{printed}"
        got = json.loads(run_in(shell, line, tmp_path))
        assert got == ["--harness", f"a={canonical}"]
        assert harness.check_command("a", got[1].partition("=")[2]) == harness.check_command("a", written)


# ---------------------------------------------------------------------------
# The key stays out of every file and every line
# ---------------------------------------------------------------------------


@pytest.fixture
def log(tmp_path, monkeypatch):
    folder = tmp_path / "log"
    folder.mkdir()
    monkeypatch.setenv("FAKE_HARNESS_LOG", str(folder / "harness.jsonl"))
    monkeypatch.setattr(cli_try, "_discover", lambda: Preselection())
    monkeypatch.setattr(cli_try, "_stdin_is_terminal", lambda: False)
    monkeypatch.setattr(cli_tagging, "_stdin_is_terminal", lambda: False)
    return folder / "harness.jsonl"


def try_(args):
    return CliRunner().invoke(cli_module.cli, ["try", *args, "--resamples", "300"])


def files_with_the_key(folder: Path) -> list[str]:
    """Every file below `folder` that holds the key, except the log of the fake program itself
    (the program is given the key on purpose, so it may write it down)."""
    return [str(p.relative_to(folder)) for p in folder.rglob("*")
            if p.is_file() and p.name != "harness.jsonl" and KEY.encode() in p.read_bytes()]


class TestNoKeyInClearText:
    def test_try_holds_no_key_in_any_file_or_line(self, log, tmp_path):
        result = try_(["--harness", option(extra=KEYED), "--models", "fake:m", "--yes",
                       "--results-dir", str(tmp_path / "res")])
        assert result.exit_code == 0 and KEY not in result.output
        assert files_with_the_key(tmp_path / "res") == []
        state = json.loads((tmp_path / "res" / "fake" / "m" / "try_state.json").read_text("utf-8"))
        assert len(state["command_sha256"]) == 64 and "command" not in state
        meta = (tmp_path / "res" / "fake" / "m" / "run_metadata.json").read_text("utf-8")
        assert KEY not in meta and f"{PYTHON} ***" in meta

    def test_try_when_the_program_fails_and_echoes_its_arguments(self, log, tmp_path, monkeypatch):
        monkeypatch.setenv("FAKE_HARNESS_FAIL", "Something broke")
        monkeypatch.setenv("FAKE_HARNESS_ECHO", "1")
        result = try_(["--harness", option(extra=KEYED), "--models", "fake:m", "--yes",
                       "--results-dir", str(tmp_path / "res")])
        assert result.exit_code == 1
        assert read_log(log), "the program did run and echo"
        assert KEY not in result.output
        assert files_with_the_key(tmp_path / "res") == []

    def test_try_gold_holds_no_key(self, log, tmp_path, monkeypatch):
        table = write_table(tmp_path / "g.xlsx", make_rows(60), keep=("word", "tag"))
        for fail in (False, True):
            if fail:
                monkeypatch.setenv("FAKE_HARNESS_FAIL", "Something broke")
                monkeypatch.setenv("FAKE_HARNESS_ECHO", "1")
            result = try_(["--gold", str(table), "--harness", option(extra=KEYED),
                           "--models", "fake:m", "--yes", *(["--fresh"] if fail else [])])
            assert KEY not in result.output, result.output
        assert files_with_the_key(tmp_path) == []

    def test_tag_holds_no_key(self, log, tmp_path, monkeypatch):
        text = tmp_path / "t.txt"
        text.write_text("Dô ſprach der rîter.\n", encoding="utf-8")
        for fail in (False, True):
            if fail:
                monkeypatch.setenv("FAKE_HARNESS_FAIL", "Something broke")
                monkeypatch.setenv("FAKE_HARNESS_ECHO", "1")
            result = CliRunner().invoke(cli_module.cli, [
                "tag", str(text), "--harness", option(extra=KEYED), "--models", "fake:m",
                "--yes", "--out", str(tmp_path / ("o2" if fail else "o"))])
            assert KEY not in result.output, result.output
        assert files_with_the_key(tmp_path) == []


# (the text after the program, the parts of the secret that must be found nowhere)
SECRETS = [
    (' --password="plumzed vorkal quennet"', ["plumzed", "vorkal", "quennet"]),
    (' --password "it\'s zandrik"', ["it's", "zandrik"]),
    (" --password=\"it's brolvex\"", ["it's", "brolvex"]),
    (" --token 'tarmoq wibble fendar'", ["tarmoq", "wibble", "fendar"]),
    (" --token=ulvrix", ["ulvrix"]),
    (" API_KEY='gorvane hultz'", ["gorvane", "hultz"]),
    (" --api-key skrinvel", ["skrinvel"]),
]


# ids without the secret: the folder of a test is named after its id
PARAMS = [pytest.param(e, p, id=f"s{i}") for i, (e, p) in enumerate(SECRETS)]


class TestHoldsSecret:
    @pytest.mark.parametrize(("extra", "parts"), SECRETS)
    def test_a_secret_is_seen_in_any_form(self, extra, parts):
        assert harness.holds_secret(canon(f"tool -m {{model}}{extra}"))

    @pytest.mark.parametrize("plain", [
        "tool -m {model}", "tool -m {model} --label 'two words'", "tool -m {model} {prompt}",
        "opencode run -m {model} --format json",
    ])
    def test_a_plain_command_holds_none(self, plain):
        assert not harness.holds_secret(canon(plain))

    def test_copyable_and_holds_secret_agree(self):
        for extra, _ in SECRETS:
            text = canon(f"tool -m {{model}}{extra}")
            assert harness.option_text("a", text) == ' --harness "a=<your command>"'


def texts_below(*folders: Path) -> str:
    """Everything written below the folders, except the log of the fake program itself."""
    out = []
    for folder in folders:
        for p in folder.rglob("*"):
            if p.is_file() and p.name != "harness.jsonl":
                out.append(p.read_text(encoding="utf-8", errors="replace"))
    return "\n".join(out)


def the_parts_are_hidden(text: str, parts: list[str]) -> list[str]:
    return [f"{part}: ...{text[max(0, text.find(part) - 60):text.find(part) + 60]}..."
            for part in parts if part in text]


class TestNoSecretAnywhere:
    @pytest.mark.parametrize(("extra", "parts"), PARAMS)
    def test_try(self, log, tmp_path, extra, parts):
        result = try_(["--harness", option(extra=extra), "--models", "fake:m", "--yes",
                       "--results-dir", str(tmp_path / "res")])
        assert result.exit_code == 0, result.output
        assert the_parts_are_hidden(result.output + texts_below(tmp_path / "res"), parts) == []
        meta = json.loads((tmp_path / "res" / "fake" / "m" / "run_metadata.json").read_text("utf-8"))
        assert meta["runs"][0]["command_template"] == f"{PYTHON} ***"

    @pytest.mark.parametrize(("extra", "parts"), PARAMS)
    def test_try_when_the_program_fails_and_echoes_its_arguments(
            self, log, tmp_path, monkeypatch, extra, parts):
        monkeypatch.setenv("FAKE_HARNESS_FAIL", "Something broke")
        monkeypatch.setenv("FAKE_HARNESS_ECHO", "1")
        result = try_(["--harness", option(extra=extra), "--models", "fake:m", "--yes",
                       "--results-dir", str(tmp_path / "res")])
        assert result.exit_code == 1
        assert read_log(log), "the program did run and echo"
        assert the_parts_are_hidden(result.output + texts_below(tmp_path / "res"), parts) == []

    @pytest.mark.parametrize(("extra", "parts"), PARAMS[:3])
    def test_try_gold(self, log, tmp_path, monkeypatch, extra, parts):
        table = write_table(tmp_path / "g.xlsx", make_rows(60), keep=("word", "tag"))
        shown = ""
        for fail in (False, True):
            if fail:
                monkeypatch.setenv("FAKE_HARNESS_FAIL", "Something broke")
                monkeypatch.setenv("FAKE_HARNESS_ECHO", "1")
            result = try_(["--gold", str(table), "--harness", option(extra=extra),
                           "--models", "fake:m", "--yes", *(["--fresh"] if fail else [])])
            shown += result.output
        assert the_parts_are_hidden(shown + texts_below(tmp_path), parts) == []

    @pytest.mark.parametrize(("extra", "parts"), PARAMS[:3])
    def test_tag(self, log, tmp_path, monkeypatch, extra, parts):
        text = tmp_path / "t.txt"
        text.write_text("Dô ſprach der rîter.\n", encoding="utf-8")
        shown = ""
        for fail in (False, True):
            if fail:
                monkeypatch.setenv("FAKE_HARNESS_FAIL", "Something broke")
                monkeypatch.setenv("FAKE_HARNESS_ECHO", "1")
            result = CliRunner().invoke(cli_module.cli, [
                "tag", str(text), "--harness", option(extra=extra), "--models", "fake:m",
                "--yes", "--out", str(tmp_path / ("o2" if fail else "o"))])
            shown += result.output
        assert the_parts_are_hidden(shown + texts_below(tmp_path), parts) == []

    def test_a_command_without_a_secret_is_recorded_as_before(self, log, tmp_path):
        result = try_(["--harness", option(), "--models", "fake:m", "--yes",
                       "--results-dir", str(tmp_path / "res")])
        assert result.exit_code == 0, result.output
        meta = json.loads((tmp_path / "res" / "fake" / "m" / "run_metadata.json").read_text("utf-8"))
        assert "--model {model}" in meta["runs"][0]["command_template"]


def test_helpers_are_the_same_as_in_the_other_tests():
    assert quoted(PYTHON) in command()
