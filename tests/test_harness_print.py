"""The command is the same however it was written, and what is printed can be copied.

Findings 3 and 4 of the review: the printed `--harness` option must reach the program
in cmd, PowerShell 5.1, pwsh and Git Bash with the same words, and no file or line of
output may hold a key that was written in the command.
"""

from __future__ import annotations

import base64
import json
import re
import shlex
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest
from click.testing import CliRunner

from mhd_pos_benchmark import cli as cli_module
from mhd_pos_benchmark import cli_tagging, cli_try, harness
from mhd_pos_benchmark.adapters.generic_cli import WrapperRefusedError
from mhd_pos_benchmark.modelspec import ModelSpec, parse_harnesses, read_models
from mhd_pos_benchmark.preselect import Preselection
from mhd_pos_benchmark.trial import explain_failure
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


# ---------------------------------------------------------------------------
# No file holds an argument of the command, whatever it looks like
# ---------------------------------------------------------------------------

LONG_TOKEN = "tk" + "AbCdEfGhIj" * 120   # 1202 characters
# The text after "--model {model}" as the researcher writes it.
COMMANDS = [
    ' --password "plumzed vorkal quennet"',
    ' --password "pässwört mit lücken"',
    " --token -AbSecretvalue",
    " --url 'https://h/v1?model={model}&key=secretword'",
    " -H x-api-key:secretword",
    f" --token {LONG_TOKEN}",
    f" --api-key {KEY}",
    " --fast value17",   # harmless words are not recorded either
]
# ids without the words: the folder of a test is named after its id
COMMAND_PARAMS = [pytest.param(c, id=f"c{i}") for i, c in enumerate(COMMANDS)]


def words_to_look_for(extra: str) -> list[re.Pattern]:
    """Every word of the command, the program too, with the model put in, as a pattern.

    A word is not found inside a longer word or flag (`--model` inside `--models`). The
    words of a value that has spaces are looked for one by one. The JSON form of a word
    (`\\u00e4`) is looked for too, because the files are JSON.
    """
    found: set[str] = set()
    for word in shlex.split(command(extra)):
        for name in ("m", "bad"):
            filled = word.replace("{model}", name)
            found.update([filled, *filled.split()])
        if "{model}" not in word and "{prompt}" not in word:
            found.add(word)
    found = {w for w in found if w and w not in ("m", "bad")}
    found |= {json.dumps(w, ensure_ascii=True)[1:-1] for w in found}
    return [re.compile(r"(?<![\w-])" + re.escape(w) + r"(?![\w-])") for w in sorted(found)]


def everything_written_below(folder: Path) -> dict[str, str]:
    """Every file below `folder` as text (workbooks and zips member by member), except
    the log of the fake program itself, which is given the arguments on purpose."""
    texts: dict[str, str] = {}
    for p in folder.rglob("*"):
        if not p.is_file() or p.name == "harness.jsonl":
            continue
        if p.suffix in (".xlsx", ".zip"):
            with zipfile.ZipFile(p) as z:
                for member in z.namelist():
                    texts[f"{p.name}:{member}"] = z.read(member).decode("utf-8", "replace")
        else:
            texts[p.name] = p.read_bytes().decode("utf-8", "replace")
    return texts


class TestNoArgumentIsWrittenInAnyFile:
    def settle(self, monkeypatch, fail: bool):
        if fail:
            # the same attempts, without the real pauses between them
            monkeypatch.setattr("mhd_pos_benchmark.adapters.generic_cli.time.sleep", lambda _: None)
            monkeypatch.setenv("FAKE_HARNESS_FAIL", "Something broke")
            monkeypatch.setenv("FAKE_HARNESS_FAIL_MODEL", "bad")
            monkeypatch.setenv("FAKE_HARNESS_ECHO", "1")

    @pytest.mark.parametrize("fail", [False, True], ids=["run", "fails"])
    @pytest.mark.parametrize("flow", ["try", "gold", "tag"])
    @pytest.mark.parametrize("extra", COMMAND_PARAMS)
    def test_nothing_of_the_command_is_in_a_file(self, log, tmp_path, monkeypatch, flow, fail, extra):
        self.settle(monkeypatch, fail)
        models = "fake:m,fake:bad" if fail else "fake:m"
        harness_option = option(extra=extra)
        if flow == "try":
            result = try_(["--harness", harness_option, "--models", models, "--yes",
                           "--results-dir", str(tmp_path / "res")])
        elif flow == "gold":
            table = write_table(tmp_path / "g.xlsx", make_rows(60), keep=("word", "tag"))
            result = try_(["--gold", str(table), "--harness", harness_option,
                           "--models", models, "--yes"])
        else:
            text = tmp_path / "t.txt"
            text.write_text("Dô ſprach der rîter.\n", encoding="utf-8")
            result = CliRunner().invoke(cli_module.cli, [
                "tag", str(text), "--harness", harness_option, "--models", models,
                "--yes", "--out", str(tmp_path / "o")])
        assert not isinstance(result.exception, (OSError, KeyError, AttributeError)), result.output
        assert read_log(log), "the program did run"
        patterns = words_to_look_for(extra)
        written = everything_written_below(tmp_path)
        assert written, "files were written"
        leaks = [f"{name}: {p.pattern}" for name, text in written.items()
                 for p in patterns if p.search(text)]
        assert leaks == []

    def test_the_metadata_holds_no_word_of_the_command(self, log, tmp_path):
        result = try_(["--harness", option(extra=" --fast value17"), "--models", "fake:m",
                       "--yes", "--results-dir", str(tmp_path / "res")])
        assert result.exit_code == 0, result.output
        meta = json.loads((tmp_path / "res" / "fake" / "m" / "run_metadata.json").read_text("utf-8"))
        assert meta["runs"][0]["command_template"] == "(not recorded)"
        state = json.loads((tmp_path / "res" / "fake" / "m" / "try_state.json").read_text("utf-8"))
        assert len(state["command_sha256"]) == 64

    @pytest.mark.parametrize("flow", ["try", "gold"])
    @pytest.mark.parametrize("bad", [
        pytest.param(c, id=f"b{i}") for i, c in enumerate([
            '$env:API_KEY="secretword"; tool -m {model}',
            "='secretword'; tool -m {model}",
            '"set API_KEY=secretword" && tool -m {model}',
            "API-KEY=secretword tool -m {model}",
            "secretword -m {model}",
        ])])
    def test_a_first_word_that_is_no_program_is_in_no_file(self, log, tmp_path, bad, flow):
        args = ["--harness", option(), "--harness", f"bad={bad}", "--models", "fake:m,bad:m", "--yes"]
        if flow == "try":
            args += ["--results-dir", str(tmp_path / "res")]
        else:
            args += ["--gold", str(write_table(tmp_path / "g.xlsx", make_rows(60), keep=("word", "tag")))]
        result = try_(args)
        written = everything_written_below(tmp_path)
        assert "The program 'bad' is not installed" in written["summary.json"], result.output
        assert [name for name, text in written.items() if "secretword" in text] == []

    @pytest.mark.parametrize("error", [
        RuntimeError("No API key provided. --key secretword"),
        RuntimeError("unknown model, --key secretword"),
        RuntimeError("401 unauthorized --key secretword"),
        RuntimeError("--key secretword"),
        FileNotFoundError("secretword"),
        harness.CommandTooLongError("secretword"),
        WrapperRefusedError("secretword"),
    ], ids=[f"e{i}" for i in range(7)])
    def test_no_explanation_for_a_file_repeats_the_command_or_the_output(self, error):
        spec = ModelSpec(route="mine", model="m", command="secretword --key secretword -m {model}")
        assert "secretword" not in explain_failure(spec, error, show_output=False)

    def test_the_follow_up_line_in_a_file_has_the_placeholder_and_the_console_the_command(
            self, log, tmp_path):
        result = try_(["--harness", option(extra=" --fast value17"), "--models", "fake:m",
                       "--yes", "--results-dir", str(tmp_path / "res")])
        assert result.exit_code == 0, result.output
        assert "--fast value17" in result.output, "the console may show the command"
        summary = json.loads((tmp_path / "res" / "summary.json").read_text("utf-8"))
        follow_up = [ln for ln in summary["text"] if "Test a second one" in ln]
        assert follow_up and all('--harness "fake=<your command>"' in ln for ln in follow_up)
        assert any('--harness "fake=<your command>"' in ln for ln in summary["headline"])

    def test_a_failing_program_may_print_to_the_console_but_not_to_the_summary(
            self, log, tmp_path, monkeypatch):
        self.settle(monkeypatch, True)
        result = try_(["--harness", option(extra=" --fast value17"), "--models", "fake:m,fake:bad",
                       "--yes", "--results-dir", str(tmp_path / "res")])
        assert "Something broke" in result.output and "value17" in result.output
        summary = json.loads((tmp_path / "res" / "summary.json").read_text("utf-8"))
        assert summary["not_tested"] and "Something broke" not in json.dumps(summary)


def test_helpers_are_the_same_as_in_the_other_tests():
    assert quoted(PYTHON) in command()
