"""A harness named with `--harness NAME=COMMAND`: the command, the spec and the adapter.

The adapter runs a real program, a small Python script (tests/fake_harness.py) that
reads the prompt the way OpenCode or Cursor would and answers with tags. No model,
no network, no claude, codex or agy.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys

import pytest

from mhd_pos_benchmark import harness, tagging
from mhd_pos_benchmark.adapters.generic_cli import ForeignCacheError, GenericCliAdapter
from mhd_pos_benchmark.data.corpus import Document, Token
from mhd_pos_benchmark.modelspec import (
    ModelSpec,
    check_harness_needs_models,
    default_settings,
    make_adapter,
    parse_harnesses,
    parse_model_spec,
    parse_model_specs,
    read_models,
)
from tests.harness_helpers import PYTHON, SCRIPT, command, option, read_log

NODE = shutil.which("node")


def document(words=("Dô", "ſprach", "der")) -> Document:
    tokens = [
        Token(id=f"t{i}", form_diplomatic=w, form_modernized="", pos_hits="", pos_mhdbdb="NOM")
        for i, w in enumerate(words)
    ]
    return Document(id="D1", tokens=tokens)


class TestCheckCommand:
    def test_a_good_command_is_split_into_words(self):
        assert harness.check_command("o", "opencode run -m {model}") == [
            "opencode", "run", "-m", "{model}",
        ]

    def test_the_model_may_stand_inside_a_word_and_the_prompt_stands_alone(self):
        words = harness.check_command("c", "cursor -p --model={model} {prompt}")
        assert words == ["cursor", "-p", "--model={model}", "{prompt}"]
        assert harness.takes_prompt_argument(words)
        assert not harness.takes_prompt_argument(harness.check_command("o", "x -m {model}"))

    def test_quotes_keep_words_together(self):
        words = harness.check_command("o", 'tool --label "two words" -m {model}')
        assert words[2] == "two words"

    @pytest.mark.parametrize("text", ["", "   ", '""'])
    def test_an_empty_command_says_where_to_write_it(self, text):
        with pytest.raises(ValueError, match=r"is empty. Write it after the = sign"):
            harness.check_command("o", text)

    def test_a_backslash_is_refused_with_the_way_out(self):
        with pytest.raises(ValueError, match=r"backslash.*forward slashes.*C:/Tools"):
            harness.check_command("o", r"C:\Tools\opencode.exe run -m {model}")

    def test_an_unclosed_quote_is_a_plain_message(self):
        with pytest.raises(ValueError, match="quotation mark that is not closed"):
            harness.check_command("o", 'tool --label "oops -m {model}')

    @pytest.mark.parametrize("found", ["{foo}", "{}", "{Model}", "--x={model-x}"])
    def test_any_other_placeholder_is_refused(self, found):
        with pytest.raises(ValueError, match="Only {model} and {prompt} can be used"):
            harness.check_command("o", f"tool -m {{model}} {found}")

    def test_the_model_must_occur(self):
        with pytest.raises(ValueError, match=r"needs \{model\} where the model name goes"):
            harness.check_command("o", "opencode run")

    def test_the_prompt_is_a_word_of_its_own_and_comes_once(self):
        with pytest.raises(ValueError, match="inside another word"):
            harness.check_command("o", "tool -m {model} --text={prompt}")
        with pytest.raises(ValueError, match="more than once"):
            harness.check_command("o", "tool -m {model} {prompt} {prompt}")

    def test_the_program_cannot_be_a_placeholder(self):
        with pytest.raises(ValueError, match="starts with a placeholder"):
            harness.check_command("o", "{model} run")


class TestRelativePaths:
    """The program starts in an empty folder, so a relative path would not be found."""

    def test_a_program_by_a_relative_path_is_refused_with_the_full_path(self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        with pytest.raises(ValueError) as info:
            harness.check_command("o", "./tools/run.sh -m {model}")
        full = (tmp_path / "tools" / "run.sh").as_posix()
        text = str(info.value)
        assert full in text and "empty folder" in text and "full path" in text

    def test_a_relative_file_in_another_word_is_refused(self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        (tmp_path / "script.py").write_text("print(1)", encoding="utf-8")
        with pytest.raises(ValueError, match="script.py") as info:
            harness.check_command("o", "python script.py -m {model}")
        assert (tmp_path / "script.py").as_posix() in str(info.value)

    def test_what_is_fine(self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        (tmp_path / "data").mkdir()                      # a folder is no file
        (tmp_path / "noext").write_text("x", encoding="utf-8")   # no file extension
        full = (tmp_path / "script.py").as_posix()
        (tmp_path / "script.py").write_text("print(1)", encoding="utf-8")
        for text in (f"python {full} -m {{model}}", "opencode run -m {model} data", "tool noext -m {model}",
                     "tool -m {model} missing.py", "tool -m {model} --flag=x.y"):
            harness.check_command("o", text)


@pytest.mark.skipif(sys.platform != "win32", reason="Windows starts programs of the current folder")
class TestProgramInTheCurrentFolder:
    """`run.cmd` or `run` in the current folder: which() answers `.\\run.cmd`, and the program
    then starts in the empty folder and is not found."""

    @pytest.fixture(autouse=True)
    def current_folder_is_searched(self, monkeypatch):
        # This shell sets the variable, and that hides the problem.
        monkeypatch.delenv("NoDefaultCurrentDirectoryInExePath", raising=False)

    @pytest.fixture
    def log(self, tmp_path, monkeypatch):
        path = tmp_path / "harness-log.jsonl"
        monkeypatch.setenv("FAKE_HARNESS_LOG", str(path))
        return path

    @pytest.fixture
    def here(self, tmp_path, monkeypatch):
        folder = tmp_path / "here"
        folder.mkdir()
        monkeypatch.chdir(folder)
        return folder

    @pytest.mark.parametrize("written", ["run.cmd --model {model}", "run --model {model}"])
    def test_a_cmd_file_of_the_current_folder_is_refused_with_the_full_path(self, here, written):
        (here / "run.cmd").write_text("@echo off\r\n", encoding="utf-8")
        with pytest.raises(ValueError) as info:
            harness.check_command("o", written)
        text = str(info.value)
        assert (here / "run.cmd").as_posix() in text and "empty folder" in text

    @pytest.mark.parametrize("written", ["run.exe --model {model}", "run --model {model}"])
    def test_an_exe_file_of_the_current_folder_is_refused(self, here, written):
        (here / "run.exe").write_bytes(b"MZ")
        with pytest.raises(ValueError, match="run.exe"):
            harness.check_command("o", written)

    def test_a_program_on_the_path_passes(self, here, tmp_path, monkeypatch):
        tools = tmp_path / "tools"
        tools.mkdir()
        (tools / "tool.cmd").write_text("@echo off\r\n", encoding="utf-8")
        monkeypatch.setenv("PATH", f"{tools}{os.pathsep}{os.environ['PATH']}")
        assert harness.check_command("o", "tool --model {model}")[0] == "tool"

    def test_a_program_that_is_not_found_anywhere_is_left_to_the_start(self, here):
        assert harness.check_command("o", "no-such-program-here --model {model}")

    def test_a_relative_entry_of_the_path_is_refused_too(self, here, monkeypatch):
        (here / "bin").mkdir()
        (here / "bin" / "tool.cmd").write_text("@echo off\r\n", encoding="utf-8")
        monkeypatch.setenv("PATH", f"bin{os.pathsep}{os.environ['PATH']}")
        with pytest.raises(ValueError, match="bin/tool.cmd"):
            harness.check_command("o", "tool --model {model}")

    def test_a_cmd_file_of_the_current_folder_is_refused_also_when_the_folder_is_on_the_path(
            self, here, monkeypatch):
        # Windows searches the current folder first, so the PATH entry makes no difference.
        (here / "run.cmd").write_text("@echo off\r\n", encoding="utf-8")
        monkeypatch.setenv("PATH", f"{here}{os.pathsep}{os.environ['PATH']}")
        with pytest.raises(ValueError, match="empty folder"):
            harness.check_command("o", "run --model {model}")

    def test_the_full_path_from_the_message_is_accepted_and_runs(self, here, tmp_path, monkeypatch, log):
        script = here / "run.cmd"
        script.write_text(f'@"{PYTHON}" "{SCRIPT}" %*\r\n', encoding="utf-8", newline="")
        with pytest.raises(ValueError) as info:
            harness.check_command("o", "run --model {model}")
        full = str(info.value).rsplit("write the full path: ", 1)[1]
        words = harness.check_command("o", f"{full} --model {{model}}")
        assert words[0] == full
        monkeypatch.chdir(tmp_path)         # as the adapter does: another folder
        adapter = GenericCliAdapter(
            cli_cmd=f"{full} --model {{model}}", harness="o", model="m", model_name="m",
            cache_dir=tmp_path / "cache", delay=0)
        assert adapter.predict(document()) == ["NOM", "NOM", "NOM"]
        assert {tuple(r["cwd_entries"]) for r in read_log(log)} == {()}, "it ran in the empty folder"

    def test_a_symlink_on_the_path_passes(self, here, tmp_path, monkeypatch):
        target = tmp_path / "real.cmd"
        target.write_text("@echo off\r\n", encoding="utf-8")
        links = tmp_path / "links"
        links.mkdir()
        try:
            (links / "linked.cmd").symlink_to(target)
        except OSError:
            pytest.skip("no right to make a symbolic link")
        monkeypatch.setenv("PATH", f"{links}{os.pathsep}{os.environ['PATH']}")
        assert harness.check_command("o", "linked --model {model}")[0] == "linked"


class TestVariableInFrontOfTheProgram:
    """`API_KEY=... tool` is how a shell sets a variable. The first word is stored, so it is refused."""

    @pytest.mark.parametrize("command", [
        "API_KEY=secretword tool -m {model}", "'API_KEY=secret word' tool -m {model}", "x=secretword -m {model}"])
    def test_it_is_refused_and_the_value_is_not_repeated(self, command):
        with pytest.raises(ValueError, match="starts with a variable") as error:
            harness.check_command("o", command)
        assert "secret" not in str(error.value)

    def test_an_assignment_after_the_program_is_fine(self):
        assert harness.check_command("o", "env API_KEY=x tool -m {model}")[0] == "env"


class TestTilde:
    def test_a_program_in_the_home_folder(self):
        with pytest.raises(ValueError, match="~/bin/tool.*not run through a shell"):
            harness.check_command("o", "~/bin/tool --model {model}")

    def test_a_file_in_the_home_folder_as_another_word(self):
        with pytest.raises(ValueError, match=r"~/cfg\.json.*not run through a shell"):
            harness.check_command("o", "tool --model {model} ~/cfg.json")

    def test_a_tilde_alone_as_another_word(self):
        with pytest.raises(ValueError, match="not run through a shell"):
            harness.check_command("o", "tool --model {model} ~")

    def test_the_name_of_another_user_is_refused_without_a_traceback(self):
        with pytest.raises(ValueError, match="not run through a shell"):
            harness.check_command("o", "~nobody9/bin/t --model {model}")

    def test_a_tilde_inside_a_word_is_left_alone(self):
        assert harness.check_command("o", "tool --model {model} a~b --x=~ ~x")


class TestFill:
    WORDS = ["tool", "--model={model}", "{prompt}"]

    def test_model_and_prompt_are_put_in(self):
        assert harness.fill(self.WORDS, "m1", "TEXT") == ["tool", "--model=m1", "TEXT"]

    def test_braces_in_the_model_name_are_not_expanded_again(self):
        got = harness.fill(self.WORDS, "{prompt}", "TEXT")
        assert got == ["tool", "--model={prompt}", "TEXT"]

    def test_braces_in_the_text_are_not_expanded_again(self):
        got = harness.fill(self.WORDS, "m", "say {model} and {prompt} and {x}")
        assert got[2] == "say {model} and {prompt} and {x}" and got[1] == "--model=m"

    def test_a_model_name_with_spaces_stays_one_argument(self):
        got = harness.fill(["tool", "-m", "{model}"], "Gemini 3.1 Pro (High)", None)
        assert got == ["tool", "-m", "Gemini 3.1 Pro (High)"]


class TestLength:
    def test_a_command_over_the_limit_is_a_clear_error(self, monkeypatch):
        monkeypatch.setattr(harness, "command_line_limit", lambda: 100)
        with pytest.raises(harness.CommandTooLongError) as info:
            harness.check_length("opencode", ["tool", "x" * 200])
        text = str(info.value)
        assert "'opencode'" in text and "without {prompt}" in text and "--chunk-size" in text
        assert "characters long" in text and "100" in text

    def test_a_short_command_passes(self, monkeypatch):
        monkeypatch.setattr(harness, "command_line_limit", lambda: 100)
        harness.check_length("opencode", ["tool", "x" * 20])

    def test_no_limit_no_check(self, monkeypatch):
        monkeypatch.setattr(harness, "command_line_limit", lambda: None)
        harness.check_length("opencode", ["x" * 100_000])

    def test_the_limit_of_windows(self, monkeypatch):
        monkeypatch.setattr(harness.sys, "platform", "win32")
        assert harness.command_line_limit() == 32_766
        monkeypatch.setattr(harness.sys, "platform", "linux")
        assert harness.command_line_limit() is None


@pytest.mark.skipif(sys.platform != "win32", reason="the limit of Windows")
class TestTheRealLimitOfWindows:
    """Measured 2026-12-21: 32,766 characters start, 32,767 fail with WinError 206."""

    @staticmethod
    def command_of(size: int) -> list[str]:
        base = [sys.executable, "-c", "pass"]
        pad = size - len(subprocess.list2cmdline(base)) - 1   # a space comes before the argument
        return [*base, "x" * pad]

    def test_the_longest_command_is_accepted_and_starts(self):
        cmd = self.command_of(32_766)
        assert len(subprocess.list2cmdline(cmd)) == 32_766
        harness.check_length("fake", cmd)
        subprocess.run(cmd, check=True)

    def test_one_more_character_is_refused_before_the_system_does(self):
        cmd = self.command_of(32_767)
        assert len(subprocess.list2cmdline(cmd)) == 32_767
        with pytest.raises(harness.CommandTooLongError, match="Windows allows 32,766"):
            harness.check_length("fake", cmd)
        with pytest.raises(OSError, match="206"):
            subprocess.run(cmd, check=True)


class TestOptionsText:
    def test_without_a_harness_nothing_is_added(self):
        assert harness.options_text([parse_model_spec("claude:opus")]) == ""

    def test_each_harness_is_named_once_with_its_command(self):
        specs = read_models("o:a,o:b,claude:x", ["o=opencode run -m {model}"])
        assert harness.options_text(specs) == ' --harness "o=opencode run -m {model}"'

    def test_a_word_with_a_space_is_in_single_quotes_inside_the_double_ones(self):
        text = harness.option_text("o", harness.canonical('tool --label "a b" -m {model}'))
        assert text == ''' --harness "o=tool --label 'a b' -m {model}"'''


class TestParseHarnesses:
    def test_a_name_and_a_command(self):
        assert parse_harnesses(["opencode=opencode run -m {model}"]) == {
            "opencode": "opencode run -m {model}",
        }

    def test_the_command_may_contain_equal_signs(self):
        assert parse_harnesses(["a=tool --opt=1 -m {model}"])["a"] == "tool --opt=1 -m {model}"

    def test_no_equal_sign(self):
        with pytest.raises(ValueError, match=r"needs a name and a command. Write it as --harness"):
            parse_harnesses(["opencode run -m {model}"])

    @pytest.mark.parametrize("name", ["", "OpenCode", "open code", "open.code", "öl"])
    def test_a_name_has_lowercase_letters_digits_dash_and_underscore(self, name):
        with pytest.raises(ValueError, match="lowercase letters, digits, - and _"):
            parse_harnesses([f"{name}=tool -m {{model}}"])

    @pytest.mark.parametrize("name", ["claude", "codex", "antigravity", "copilot", "ollama", "groq", "agy"])
    def test_the_name_of_a_route_is_refused(self, name):
        with pytest.raises(ValueError, match=f"'{name}' is already the name of a route"):
            parse_harnesses([f"{name}=tool -m {{model}}"])

    def test_the_same_name_twice(self):
        with pytest.raises(ValueError, match="given twice"):
            parse_harnesses(["a=tool -m {model}", "a=other -m {model}"])

    def test_a_bad_command_is_named_after_its_harness(self):
        with pytest.raises(ValueError, match="The command of the harness 'a' needs"):
            parse_harnesses(["a=tool"])

    def test_digits_dash_and_underscore_are_fine(self):
        assert set(parse_harnesses(["my_tool-2=t -m {model}"])) == {"my_tool-2"}


class TestSpecOfAHarness:
    def spec(self, text="opencode:provider/some-model"):
        return read_models(text, ["opencode=opencode run -m {model}"])[0]

    def test_the_spec_keeps_the_command_and_prints_as_before(self):
        spec = self.spec()
        assert spec.command == "opencode run -m {model}" and spec.is_custom
        assert str(spec) == "opencode:provider/some-model"
        assert parse_model_spec("claude:opus").command is None
        assert not parse_model_spec("claude:opus").is_custom

    def test_a_harness_is_a_cli_that_is_never_local(self):
        spec = self.spec()
        assert spec.kind == "cli" and not spec.is_local
        assert spec.program == "opencode"
        assert parse_model_spec("claude:opus").program == "claude"

    def test_settings_are_the_cloud_defaults_without_a_reasoning_level(self):
        settings = default_settings(self.spec())
        assert (settings.chunk_size, settings.reasoning_effort, settings.split_on_mismatch) == (
            2000, None, False)
        assert default_settings(self.spec(), max_chunk_size=1500).chunk_size == 1500

    def test_the_company_line_reads_well_where_it_is_printed(self):
        assert tagging.company_of(self.spec()) == "The makers of opencode and of its model"

    def test_models_of_built_in_routes_and_a_harness_can_be_mixed(self):
        specs = read_models("opencode:x,claude:opus", ["opencode=opencode run -m {model}"])
        assert [str(s) for s in specs] == ["opencode:x", "claude:opus"]
        assert [s.is_custom for s in specs] == [True, False]

    def test_the_model_name_may_hold_colons_and_slashes(self):
        assert self.spec("opencode:a/b:c").model == "a/b:c"

    def test_the_same_model_twice_is_an_error(self):
        with pytest.raises(ValueError, match="listed twice"):
            read_models("opencode:x,opencode:x", ["opencode=opencode run -m {model}"])

    def test_a_harness_that_no_model_uses_is_a_typo(self):
        with pytest.raises(ValueError, match=r"The harness 'opencode' is not used in --models.*opencode:<model>"):
            read_models("claude:opus", ["opencode=opencode run -m {model}"])

    def test_a_misspelled_route_names_the_harnesses_you_gave(self):
        with pytest.raises(ValueError, match=r"Unknown route 'opencdoe'.*and your own: opencode"):
            read_models("opencdoe:x", ["opencode=opencode run -m {model}"])

    def test_a_harness_route_needs_a_model(self):
        with pytest.raises(ValueError, match=r"Write opencode:<model>"):
            read_models("opencode", ["opencode=opencode run -m {model}"])

    def test_without_the_option_the_name_is_an_unknown_route(self):
        with pytest.raises(ValueError, match="Unknown route 'opencode'"):
            parse_model_specs("opencode:x")

    def test_harness_without_models_says_how_to_write_it(self):
        with pytest.raises(ValueError, match=r"--harness needs --models.*--models opencode:<model>"):
            check_harness_needs_models(None, ["a=tool -m {model}"])
        check_harness_needs_models(None, [])
        check_harness_needs_models("a:x", ["a=tool -m {model}"])


class TestAdapter:
    """The real adapter and a real program. What reaches the program is read from its log."""

    @pytest.fixture
    def log(self, tmp_path, monkeypatch):
        path = tmp_path / "harness-log.jsonl"
        monkeypatch.setenv("FAKE_HARNESS_LOG", str(path))
        return path

    def adapter(self, tmp_path, *, prompt_argument=False, extra="", model="the model", **kw):
        return GenericCliAdapter(
            cli_cmd=command(extra, prompt_argument=prompt_argument), harness="fake",
            model=model, model_name=model, chunk_size=2000, cache_dir=tmp_path / "cache",
            delay=0, **kw,
        )

    def test_the_text_goes_in_through_standard_input_without_prompt(self, tmp_path, log):
        adapter = self.adapter(tmp_path)
        assert adapter.predict(document()) == ["NOM", "NOM", "NOM"]
        (record,) = read_log(log)
        assert record["delivery"] == "stdin"
        assert record["model"] == "the model", "the model name is one argument"
        # Windows writes a line break to a program's input as CR LF, as it does for every route.
        prompt = record["prompt"].replace("\r\n", "\n")
        assert "1. Dô\n2. ſprach\n3. der" in prompt, "the full prompt arrived"
        assert "--- REFERENCE ---" in prompt

    def test_the_text_goes_into_the_prompt_word_of_the_command(self, tmp_path, log):
        adapter = self.adapter(tmp_path, prompt_argument=True)
        assert adapter.predict(document()) == ["NOM", "NOM", "NOM"]
        (record,) = read_log(log)
        assert record["delivery"] == "argument"
        assert "1. Dô\n2. ſprach\n3. der" in record["prompt"], "all lines of the prompt arrived"
        assert record["prompt"].count("--- REFERENCE ---") == 1
        assert record["argv"][:2] == ["--model", "the model"] and len(record["argv"]) == 3

    def test_braces_in_the_model_name_and_the_text_stay_as_they_are(self, tmp_path, log):
        adapter = self.adapter(tmp_path, prompt_argument=True, model="{prompt}")
        words = ("{model}", "a{b}c", "{prompt}")
        adapter.predict(document(words))
        (record,) = read_log(log)
        assert record["model"] == "{prompt}"
        for number, word in enumerate(words, 1):
            assert f"{number}. {word}\n" in record["prompt"] + "\n"

    def test_it_runs_in_an_empty_working_directory(self, tmp_path, log):
        adapter = self.adapter(tmp_path)
        adapter.predict(document())
        (record,) = read_log(log)
        assert record["cwd_entries"] == []
        assert "mhd-bench-cli-" in record["cwd"]
        adapter.close()

    def test_the_metadata_names_the_harness_and_hides_a_key(self, tmp_path, log):
        adapter = GenericCliAdapter(
            cli_cmd=command(" --api-key sk-abcdef123456"), harness="fake", model="m",
            model_name="m", cache_dir=tmp_path / "cache", delay=0,
        )
        info = adapter.run_info()
        assert info["route"] == "fake" and info["adapter"] == "cli"
        assert info["command_template"] == f"{PYTHON} (arguments not recorded)"
        assert info["isolation"]["isolate_cwd"] is True

    def test_metadata_of_a_plain_cli_cmd_is_unchanged(self, tmp_path, monkeypatch):
        monkeypatch.setattr("mhd_pos_benchmark.doctor.resolve_real_executable", lambda n: "/x/" + n)
        adapter = GenericCliAdapter(cli_cmd="fakecli -p", model_name="m", cache_dir=tmp_path)
        assert adapter.run_info()["route"] == "custom"
        assert adapter._words is None

    def test_another_command_does_not_replay_the_old_answers(self, tmp_path, log):
        self.adapter(tmp_path).predict(document())
        with pytest.raises(ForeignCacheError, match="different or unrecorded command"):
            self.adapter(tmp_path, extra=" --other")

    def test_another_delivery_is_another_command(self, tmp_path, log):
        self.adapter(tmp_path).predict(document())
        with pytest.raises(ForeignCacheError):
            self.adapter(tmp_path, prompt_argument=True)

    def test_the_same_command_replays_without_a_call(self, tmp_path, log):
        self.adapter(tmp_path).predict(document())
        again = self.adapter(tmp_path)
        assert again.predict(document()) == ["NOM", "NOM", "NOM"]
        assert len(read_log(log)) == 1

    def test_a_harness_needs_its_command_and_no_preset(self, tmp_path):
        with pytest.raises(ValueError, match="needs its command"):
            GenericCliAdapter(preset="claude", harness="x", cache_dir=tmp_path)
        with pytest.raises(ValueError, match="needs its command"):
            GenericCliAdapter(harness="x", cache_dir=tmp_path)

    def test_the_adapter_checks_the_command_again(self, tmp_path):
        with pytest.raises(ValueError, match="needs {model}"):
            GenericCliAdapter(cli_cmd="tool run", harness="x", cache_dir=tmp_path)

    def test_a_missing_program_is_said_plainly(self, tmp_path):
        with pytest.raises(OSError, match="'no-such-harness-program' not found on PATH"):
            GenericCliAdapter(
                cli_cmd="no-such-harness-program -m {model}", harness="x", model="m",
                cache_dir=tmp_path,
            )

    def test_a_command_line_that_is_too_long_stops_before_any_call(self, tmp_path, log, monkeypatch):
        monkeypatch.setattr(harness, "command_line_limit", lambda: 1000)
        adapter = self.adapter(tmp_path, prompt_argument=True)
        with pytest.raises(harness.CommandTooLongError, match="Write the command without {prompt}"):
            adapter.predict(document())
        assert read_log(log) == []

    def test_the_same_text_by_standard_input_has_no_limit_problem(self, tmp_path, log, monkeypatch):
        monkeypatch.setattr(harness, "command_line_limit", lambda: 1000)
        assert self.adapter(tmp_path).predict(document()) == ["NOM", "NOM", "NOM"]

    def test_make_adapter_builds_it_from_the_spec(self, tmp_path, log):
        spec = ModelSpec("fake", "m1", command())
        adapter = make_adapter(spec, default_settings(spec), tmp_path / "try" / "fake")
        assert adapter.predict(document()) == ["NOM", "NOM", "NOM"]
        assert adapter._cache.directory == tmp_path / "try" / "fake" / "m1"
        assert adapter.run_info()["route"] == "fake"

    def test_an_option_value_of_the_helper_parses(self):
        assert parse_harnesses([option()])["fake"] == command()


NPM_CMD = (
    '@ECHO off\r\nSETLOCAL\r\n'
    '"%_prog%"  "%dp0%\\node_modules\\@vendor\\tool\\cli.js" %*\r\n'
)


class TestNpmWrapper:
    """A harness that starts through an npm .cmd wrapper, as OpenCode does on Windows."""

    def wrapper(self, tmp_path, *, with_script):
        folder = tmp_path / "npm"
        package = folder / "node_modules" / "@vendor" / "tool"
        package.mkdir(parents=True)
        if with_script:
            (package / "cli.js").write_text("// fake", encoding="utf-8")
        path = folder / "tool.cmd"
        path.write_text(NPM_CMD, encoding="utf-8", newline="")
        return path

    def adapter(self, monkeypatch, tmp_path, wrapper, text):
        monkeypatch.setattr("mhd_pos_benchmark.doctor.resolve_real_executable", lambda n: str(wrapper))
        return GenericCliAdapter(
            cli_cmd=text, harness="tool", model="m", cache_dir=tmp_path / "cache", delay=0)

    def test_the_prompt_as_an_argument_is_refused_when_the_wrapper_cannot_be_bypassed(
        self, monkeypatch, tmp_path
    ):
        wrapper = self.wrapper(tmp_path, with_script=False)
        with pytest.raises(OSError, match=r"npm wrapper.*first line break.*without \{prompt\}"):
            self.adapter(monkeypatch, tmp_path, wrapper, "tool -m {model} {prompt}")

    def test_standard_input_through_a_wrapper_is_allowed(self, monkeypatch, tmp_path):
        wrapper = self.wrapper(tmp_path, with_script=False)
        adapter = self.adapter(monkeypatch, tmp_path, wrapper, "tool -m {model}")
        cmd, stdin = adapter._build_command("Tag.")
        assert cmd[0].endswith("tool.cmd") and stdin is not None

    @pytest.mark.skipif(NODE is None, reason="node is not installed")
    def test_a_wrapper_that_can_be_bypassed_is_called_through_node(self, monkeypatch, tmp_path):
        wrapper = self.wrapper(tmp_path, with_script=True)
        adapter = self.adapter(monkeypatch, tmp_path, wrapper, "tool -m {model} {prompt}")
        cmd, stdin = adapter._build_command("Tag each word.")
        assert cmd[0] == NODE and cmd[1].endswith("cli.js") and stdin is None
        assert cmd[2:4] == ["-m", "m"] and cmd[4].startswith("Tag each word.")
        assert ".cmd" not in " ".join(cmd).lower()
