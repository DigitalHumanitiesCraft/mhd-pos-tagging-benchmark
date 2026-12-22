"""`try`, `try --gold` and `tag` with a harness named by `--harness`, end to end.

The adapters are the real ones and so is the program they start: a small Python
script (tests/fake_harness.py) that reads the prompt as OpenCode or Cursor would
and answers with tags. Nothing calls a model, the network or a real claude,
codex, agy or copilot.
"""

from __future__ import annotations

import json
import re
import shlex

import pytest
from click.testing import CliRunner

from mhd_pos_benchmark import cli as cli_module
from mhd_pos_benchmark import cli_tagging, cli_try, harness
from mhd_pos_benchmark.preselect import Preselection
from tests.gold_helpers import make_rows, write_table
from tests.harness_helpers import command, option, read_log

ARGS = ["--resamples", "300"]
BANNED = ("holm", "p-value", "p value", "confidence", "hash", "bootstrap", "mcnemar")


@pytest.fixture
def log(tmp_path, monkeypatch):
    """The log of the fake harness, and no terminal to answer a question."""
    folder = tmp_path / "log"
    folder.mkdir()
    monkeypatch.setenv("FAKE_HARNESS_LOG", str(folder / "harness.jsonl"))
    monkeypatch.setattr(cli_try, "_discover", lambda: Preselection())
    monkeypatch.setattr(cli_try, "_stdin_is_terminal", lambda: False)
    monkeypatch.setattr(cli_tagging, "_stdin_is_terminal", lambda: False)
    return folder / "harness.jsonl"


def try_(args, input=None):
    return CliRunner().invoke(cli_module.cli, ["try", *args, *ARGS], input=input)


def tag(args, input=None):
    return CliRunner().invoke(cli_module.cli, ["tag", *[str(a) for a in args]], input=input)


def plain(text: str) -> None:
    for mark in ("\u2014", ";", " -- "):
        assert mark not in text, mark
    for word in BANNED:
        assert word not in text.lower(), word


# ---------------------------------------------------------------------------
# try
# ---------------------------------------------------------------------------


class TestTryWithAHarness:
    def run_one(self, tmp_path, *extra, model="fake:m", opt=None):
        return try_(["--harness", opt or option(), "--models", model, "--yes",
                     "--results-dir", str(tmp_path / "res"), *extra])

    def test_plan_progress_result_and_the_copied_command(self, log, tmp_path):
        result = self.run_one(tmp_path)
        out = result.output
        assert result.exit_code == 0, out
        plan_calls = int(re.search(r"fake:m\s+(\d+) requests, about 5 to 30 minutes", out).group(1))
        assert len(read_log(log)) == plan_calls, "the plan counted the requests that were made"
        assert out.index("This test asks 1 model to tag 8 test texts") < out.index("Started.")
        assert "Only the 8 test texts that come with this program are sent." in out
        assert "For fake we cannot tell where the texts go. The program" in out
        assert "fake:m: all 8 texts done." in out
        assert "fake:m scored" in out
        plain(out)

        # The command the program tells you to copy must work when it is copied.
        hint = next(ln for ln in out.splitlines() if ln.startswith("Test a second one: "))
        assert f' --harness "{option()}" --models fake:m,<another model>' in hint
        words = shlex.split(hint.removeprefix("Test a second one: ").replace("<another model>", "fake:m2"))
        assert words[:4] == ["uv", "run", "mhd-bench", "try"]
        before = len(read_log(log))
        again = try_([*words[4:], "--yes", "--results-dir", str(tmp_path / "res")])
        assert again.exit_code == 0, again.output
        assert "fake:m: text 1 of 8 was done in an earlier run" in again.output
        new = read_log(log)[before:]
        assert new and {r["model"] for r in new} == {"m2"}

    def test_the_question_is_asked_as_for_a_cloud_model(self, log, tmp_path, monkeypatch):
        args = ["--harness", option(), "--models", "fake:m", "--results-dir", str(tmp_path / "res")]
        refused = try_(args)
        assert refused.exit_code == 1
        assert "asks one question before it starts, and nobody can answer it here" in refused.output
        assert "Only the 8 test texts that come with this program are sent." in refused.output
        assert read_log(log) == []
        monkeypatch.setattr(cli_try, "_stdin_is_terminal", lambda: True)
        no = try_(args, input="n\n")
        assert "Start now? [y/N]:" in no.output and no.output.rstrip().endswith("Nothing was started.")
        assert read_log(log) == []
        yes = try_(args, input="y\n")
        assert yes.exit_code == 0 and read_log(log)

    def test_the_prompt_as_an_argument_arrives_in_full(self, log, tmp_path):
        result = self.run_one(tmp_path, opt=option(prompt_argument=True))
        assert result.exit_code == 0, result.output
        records = read_log(log)
        assert records and {r["delivery"] for r in records} == {"argument"}
        for record in records:
            assert record["prompt"].startswith("Tag each word with exactly one POS tag.")
            assert record["prompt"].count("--- REFERENCE ---") == 1
            assert len(record["argv"]) == 3, "model flag, model name, one prompt argument"
        assert {r["delivery"] for r in read_log(log)} == {"argument"}

    def test_the_text_by_standard_input_arrives_in_full(self, log, tmp_path):
        assert self.run_one(tmp_path).exit_code == 0
        records = read_log(log)
        assert {r["delivery"] for r in records} == {"stdin"}
        for record in records:
            task, _, reference = record["prompt"].partition("--- REFERENCE ---")
            assert task.startswith("Tag each word with exactly one POS tag.")
            assert re.search(r"^1\. \S", task, re.M) and len(reference) > 1000, "all of the prompt arrived"

    def test_it_runs_in_an_empty_folder(self, log, tmp_path):
        self.run_one(tmp_path)
        assert {tuple(r["cwd_entries"]) for r in read_log(log)} == {()}

    def test_the_run_is_recorded_with_the_name_of_the_harness(self, log, tmp_path):
        done = self.run_one(tmp_path, opt=option(extra=" --api-key sk-abcdef123456"))
        assert done.exit_code == 0, done.output
        meta = json.loads((tmp_path / "res" / "fake" / "m" / "run_metadata.json").read_text("utf-8"))
        run = meta["runs"][0]
        assert run["route"] == "fake" and run["adapter"] == "cli"
        assert run["command_template"] == "(not recorded)"
        state = json.loads((tmp_path / "res" / "fake" / "m" / "try_state.json").read_text("utf-8"))
        assert len(state["command_sha256"]) == 64 and "command" not in state

    def test_another_command_for_the_same_model_is_stopped_with_a_message(self, log, tmp_path):
        assert self.run_one(tmp_path).exit_code == 0
        used = len(read_log(log))
        other = option(extra=" --tag ADV")
        stopped = self.run_one(tmp_path, opt=other)
        assert stopped.exit_code == 1
        assert "fake:m has results from an earlier run with another command" in stopped.output
        assert "add --fresh" in stopped.output and "Start now" not in stopped.output
        assert len(read_log(log)) == used, "nothing was asked and nothing was replayed"
        plain(stopped.output)

    def test_fresh_starts_again_with_the_new_command(self, log, tmp_path):
        assert self.run_one(tmp_path).exit_code == 0
        used = len(read_log(log))
        fresh = self.run_one(tmp_path, "--fresh", opt=option(extra=" --tag ADV"))
        assert fresh.exit_code == 0, fresh.output
        assert "Earlier results of fake:m were moved to" in fresh.output
        assert len(read_log(log)) == 2 * used
        assert list((tmp_path / "res" / "fake").glob("m.old-*"))
        assert {"--tag", "ADV"} <= set(read_log(log)[-1]["argv"])

    def test_a_changed_command_is_also_caught_by_the_adapter_without_the_notes(self, log, tmp_path):
        """No try_state.json (deleted): the saved answers themselves refuse the new command."""
        assert self.run_one(tmp_path).exit_code == 0
        (tmp_path / "res" / "fake" / "m" / "try_state.json").unlink()
        used = len(read_log(log))
        result = self.run_one(tmp_path, opt=option(extra=" --tag ADV"))
        assert result.exit_code == 1
        assert "fake:m has results that were made with another command" in result.output
        assert "Add --fresh" in result.output and len(read_log(log)) == used

    def test_a_command_line_that_is_too_long_is_a_plain_message(self, log, tmp_path, monkeypatch):
        monkeypatch.setattr(harness, "command_line_limit", lambda: 1000)
        result = self.run_one(tmp_path, opt=option(prompt_argument=True))
        assert result.exit_code == 1
        assert "fake:m cannot be started. The command for the harness 'fake' would be" in result.output
        assert "Write the command without {prompt}" in result.output
        assert "OSError" not in result.output and "Traceback" not in result.output
        assert read_log(log) == []

    def test_a_program_that_is_not_installed_is_named(self, log, tmp_path):
        result = self.run_one(tmp_path, model="nope:m",
                              opt="nope=no-such-harness-program -m {model}")
        assert result.exit_code == 1
        assert "The program 'no-such-harness-program' is not installed" in result.output
        assert "uv run mhd-bench doctor" in result.output

    def test_a_program_that_is_not_signed_in_is_explained(self, log, tmp_path, monkeypatch):
        monkeypatch.setattr("mhd_pos_benchmark.adapters.generic_cli.time.sleep", lambda _: None)
        monkeypatch.setenv("FAKE_HARNESS_FAIL", "Please log in first")
        result = self.run_one(tmp_path)
        assert result.exit_code == 1
        assert "fake:m: stopped at text 1 of 8" in result.output and "was refused" in result.output
        assert "Traceback" not in result.output

    def test_models_of_a_harness_and_of_a_built_in_route_can_be_named_together(self, log, tmp_path):
        # The built-in model is only parsed here: the plan stops at the question.
        result = try_(["--harness", option(), "--models", "fake:m,claude:opus",
                       "--results-dir", str(tmp_path / "res")])
        assert "This test asks 2 models" in result.output
        assert "claude:claude-opus-5-5" in result.output and "fake:m" in result.output
        assert read_log(log) == []


class TestAWrapperThatWouldCutTheText:
    """A .cmd wrapper that cannot be bypassed, with {prompt}: not "not installed"."""

    @pytest.fixture
    def wrapper(self, tmp_path, monkeypatch):
        from mhd_pos_benchmark import doctor

        folder = tmp_path / "npm"
        (folder / "node_modules" / "@vendor" / "tool").mkdir(parents=True)   # no script inside
        path = folder / "tool.cmd"
        path.write_text('@ECHO off\r\n"%_prog%"  "%dp0%\\node_modules\\@vendor\\tool\\cli.js" %*\r\n',
                        encoding="utf-8", newline="")
        monkeypatch.setattr(doctor, "resolve_real_executable", lambda name: str(path))
        return path

    OPT = "tool=tool -m {model} {prompt}"

    def check(self, text):
        assert "Windows would cut the text at its first line break" in text
        assert "Write the command without {prompt}" in text
        assert "npm" not in text and "not installed" not in text and "Node.js" not in text
        assert "Traceback" not in text

    def test_try(self, log, tmp_path, wrapper):
        result = try_(["--harness", self.OPT, "--models", "tool:m", "--yes",
                       "--results-dir", str(tmp_path / "res")])
        assert result.exit_code == 1
        self.check(result.output)

    def test_tag(self, log, tmp_path, wrapper, text_file):
        result = tag([text_file, "--harness", self.OPT, "--models", "tool:m", "--yes",
                      "--out", tmp_path / "o"])
        assert result.exit_code == 1
        self.check(result.output)

    def test_a_built_in_route_keeps_its_own_text(self, tmp_path, wrapper):
        from mhd_pos_benchmark.adapters.generic_cli import GenericCliAdapter, WrapperRefusedError

        with pytest.raises(WrapperRefusedError, match="npm wrapper"):
            GenericCliAdapter(preset="copilot", model="m", cache_dir=tmp_path / "c")
        assert issubclass(WrapperRefusedError, OSError)


class TestAFailedStartLeavesNoNotes:
    """Notes about a run (`try_state.json`) are written only when the adapter exists."""

    def run_one(self, tmp_path, opt, *extra, model="fake:m"):
        return try_(["--harness", opt, "--models", model, "--yes", "--results-dir",
                     str(tmp_path / "res"), *extra])

    def test_a_wrong_program_first_and_the_right_one_after_it(self, log, tmp_path):
        wrong = self.run_one(tmp_path, "fake=no-such-harness-program -m {model}")
        assert wrong.exit_code == 1 and "is not installed" in wrong.output
        right = self.run_one(tmp_path, option())
        assert right.exit_code == 0, right.output
        assert "another command" not in right.output and read_log(log)

    def test_a_refused_command_does_not_block_the_one_that_made_the_answers(self, log, tmp_path):
        assert self.run_one(tmp_path, option()).exit_code == 0
        used = len(read_log(log))
        (tmp_path / "res" / "fake" / "m" / "try_state.json").unlink()
        refused = self.run_one(tmp_path, option(extra=" --tag ADV"))
        assert refused.exit_code == 1 and "another command" in refused.output
        assert len(read_log(log)) == used, "no call for the refused command"
        back = self.run_one(tmp_path, option())
        assert back.exit_code == 0, back.output
        assert len(read_log(log)) == used, "the saved answers were used"

    def test_the_same_holds_for_the_piece_size_of_a_built_in_route(self, log, tmp_path, monkeypatch):
        from mhd_pos_benchmark import doctor

        monkeypatch.setattr(doctor, "resolve_real_executable", lambda name: None)
        monkeypatch.setattr("shutil.which", lambda *a, **k: None)
        first = try_(["--models", "claude:x", "--yes", "--chunk-size", "100",
                      "--results-dir", str(tmp_path / "res")])
        assert first.exit_code == 1, first.output
        again = try_(["--models", "claude:x", "--yes", "--results-dir", str(tmp_path / "res")])
        assert "words per request" not in again.output, again.output


BAD = [
    (["--harness", "x=tool -m {model}", "--models", "claude:opus"],
     "The harness 'x' is not used in --models"),
    (["--harness", "x=tool -m {model}"], "--harness needs --models"),
    (["--harness", "x=tool -m {model}", "--harness", "x=tool2 -m {model}", "--models", "x:a"],
     "The harness 'x' is given twice"),
    (["--harness", "claude=tool -m {model}", "--models", "claude:a"],
     "'claude' is already the name of a route"),
    (["--harness", "agy=tool -m {model}", "--models", "agy:a"],
     "'agy' is already the name of a route"),
    (["--harness", "X=tool -m {model}", "--models", "x:a"], "lowercase letters, digits"),
    (["--harness", "x=./tool -m {model}", "--models", "x:a"],
     "starts the program by a relative path (./tool). The program starts in an empty folder"),
    (["--harness", "x tool -m {model}", "--models", "x:a"], "needs a name and a command"),
    (["--harness", "x=", "--models", "x:a"], "The command of the harness 'x' is empty"),
    (["--harness", r"x=C:\Tools\tool.exe -m {model}", "--models", "x:a"], "forward slashes"),
    (["--harness", 'x=tool "oops -m {model}', "--models", "x:a"], "quotation mark that is not closed"),
    (["--harness", "x=tool -m {model} {foo}", "--models", "x:a"], "Only {model} and {prompt}"),
    (["--harness", "x=tool", "--models", "x:a"], "needs {model} where the model name goes"),
    (["--harness", "x=tool -m {model} --t={prompt}", "--models", "x:a"], "inside another word"),
    (["--harness", "x=tool -m {model}", "--models", "xx:a"], "Unknown route 'xx'"),
    (["--harness", "x=tool -m {model}", "--models", "x"], "Write x:<model>"),
]


class TestMistakesAreSaidPlainly:
    @pytest.mark.parametrize(("args", "message"), BAD)
    def test_try(self, log, tmp_path, args, message):
        result = try_([*args, "--yes", "--results-dir", str(tmp_path / "res")])
        assert result.exit_code == 2, result.output
        assert message in result.output
        assert "Traceback" not in result.output
        assert read_log(log) == [] and not (tmp_path / "res").exists()
        plain(result.output)

    @pytest.mark.parametrize(("args", "message"), BAD)
    def test_tag(self, log, tmp_path, args, message):
        text = tmp_path / "t.txt"
        text.write_text("Dô ſprach der rîter.\n", encoding="utf-8")
        result = tag([text, *args, "--yes", "--out", tmp_path / "o"])
        assert result.exit_code == 2, result.output
        assert message in result.output
        assert "Traceback" not in result.output
        assert read_log(log) == [] and not (tmp_path / "o").exists()

    def test_tag_without_models_still_says_so(self, log, tmp_path):
        text = tmp_path / "t.txt"
        text.write_text("Dô ſprach der rîter.\n", encoding="utf-8")
        result = tag([text])
        assert result.exit_code == 2 and "Missing option '--models'" in result.output

    def test_harness_with_stored_runs_but_without_models(self, log, tmp_path):
        result = try_(["--harness", option(), "--stored-runs", str(tmp_path)])
        assert result.exit_code == 2 and "--harness needs --models" in result.output

    def test_stored_runs_with_a_harness_ask_no_program(self, log, tmp_path):
        made = try_(["--harness", option(), "--models", "fake:m", "--yes",
                     "--results-dir", str(tmp_path / "res")])
        assert made.exit_code == 0, made.output
        used = len(read_log(log))
        again = try_(["--stored-runs", str(tmp_path / "res" / "fake"), "--harness", option(),
                      "--models", "fake:m"])
        assert again.exit_code == 0, again.output
        assert "fake:m" in again.output and "scored" in again.output
        assert len(read_log(log)) == used, "no program was started"

    def test_stored_runs_with_a_harness_that_is_not_named(self, log, tmp_path):
        again = try_(["--stored-runs", str(tmp_path), "--models", "fake:m"])
        assert again.exit_code == 2 and "fake" in again.output and "Traceback" not in again.output


# ---------------------------------------------------------------------------
# try --gold
# ---------------------------------------------------------------------------


class TestGoldWithAHarness:
    def table(self, tmp_path):
        rows = make_rows(60)
        return write_table(tmp_path / "my-gold.xlsx", rows, keep=("word", "tag"))

    def test_notice_question_and_the_copied_command(self, log, tmp_path):
        table = self.table(tmp_path)
        refused = try_(["--gold", str(table), "--harness", option(), "--models", "fake:m"])
        assert refused.exit_code == 1
        assert "Your text will be sent to:" in refused.output
        assert "  The makers of fake and of its model (fake:m)" in refused.output
        assert "For fake we cannot tell where the text goes." in refused.output
        assert "Whoever is named here gets a copy of your text." in refused.output
        assert "asks one question" in refused.output and read_log(log) == []

        done = try_(["--gold", str(table), "--harness", option(), "--models", "fake:m", "--yes"])
        assert done.exit_code == 0, done.output
        assert read_log(log) and {r["delivery"] for r in read_log(log)} == {"stdin"}
        hint = next(ln for ln in done.output.splitlines() if ln.startswith("Test a second one: "))
        assert f'--gold "{table}" --harness "{option()}" --models fake:m,<another model>' in hint
        words = shlex.split(hint.removeprefix("Test a second one: ").replace("<another model>", "fake:m2"))
        again = try_([*words[4:], "--yes"])
        assert again.exit_code == 0, again.output

    def test_the_prompt_as_an_argument(self, log, tmp_path):
        table = self.table(tmp_path)
        done = try_(["--gold", str(table), "--harness", option(prompt_argument=True),
                     "--models", "fake:m", "--yes"])
        assert done.exit_code == 0, done.output
        assert {r["delivery"] for r in read_log(log)} == {"argument"}
        assert all("1. w1\n" in r["prompt"] for r in read_log(log))

    def test_another_command_is_stopped_and_fresh_helps(self, log, tmp_path):
        table = self.table(tmp_path)
        first = ["--gold", str(table), "--models", "fake:m", "--yes"]
        assert try_([*first, "--harness", option()]).exit_code == 0
        used = len(read_log(log))
        other = option(extra=" --tag ADV")
        stopped = try_([*first, "--harness", other])
        assert stopped.exit_code == 1 and "with another command" in stopped.output
        assert len(read_log(log)) == used
        assert try_([*first, "--fresh", "--harness", other]).exit_code == 0


# ---------------------------------------------------------------------------
# tag
# ---------------------------------------------------------------------------

TEXT = "Dô ſprach der rîter, „vil ſchône ſwert.“\nunde man (daz ſprach er) ſtarc.\n"


@pytest.fixture
def text_file(tmp_path):
    path = tmp_path / "text.txt"
    path.write_text(TEXT, encoding="utf-8")
    return path


class TestTagWithAHarness:
    def run_one(self, text_file, tmp_path, *extra, opt=None, models="fake:m", input=None):
        return tag([text_file, "--harness", opt or option(), "--models", models,
                    "--out", tmp_path / "o", *extra], input=input)

    def test_notice_tables_and_the_text_that_arrived(self, log, text_file, tmp_path):
        result = self.run_one(text_file, tmp_path, "--yes")
        out = result.output
        assert result.exit_code == 0, out
        assert "Your text will be sent to:" in out
        assert "  The makers of fake and of its model (fake:m)" in out
        assert "For fake we cannot tell where the text goes." in out
        assert "Whoever is named here gets a copy of your text. Only go on if you may share it." in out
        assert "fake:m: piece 1 of 1 (13 words) ... done" in out
        tsv = (tmp_path / "o" / "text-tagged.tsv").read_text(encoding="utf-8")
        assert "ſprach\t\tNOM" in tsv
        (record,) = read_log(log)
        assert record["delivery"] == "stdin" and record["cwd_entries"] == []
        # Windows writes a line break to a program's input as CR LF, as it does for every route.
        assert "1. Dô\n2. ſprach\n3. der\n4. rîter\n" in record["prompt"].replace("\r\n", "\n")
        assert record["model"] == "m"

    def test_the_question_is_asked_as_for_a_cloud_model(self, log, text_file, tmp_path, monkeypatch):
        refused = self.run_one(text_file, tmp_path)
        assert refused.exit_code == 1
        assert "There is no terminal to ask you, so nothing was sent." in refused.output
        assert read_log(log) == []
        monkeypatch.setattr(cli_tagging, "_stdin_is_terminal", lambda: True)
        no = self.run_one(text_file, tmp_path, input="n\n")
        assert "Send your text to these companies? [y/N]:" in no.output
        assert "Nothing was sent." in no.output and read_log(log) == []
        yes = self.run_one(text_file, tmp_path, input="y\n")
        assert yes.exit_code == 0 and len(read_log(log)) == 1

    def test_the_prompt_as_an_argument_arrives_in_full(self, log, text_file, tmp_path):
        result = self.run_one(text_file, tmp_path, "--yes", opt=option(prompt_argument=True))
        assert result.exit_code == 0, result.output
        (record,) = read_log(log)
        assert record["delivery"] == "argument"
        assert "1. Dô\n2. ſprach\n3. der\n4. rîter\n" in record["prompt"]
        assert record["prompt"].count("--- REFERENCE ---") == 1

    def test_two_harnesses_make_a_decision_table_with_their_names(self, log, text_file, tmp_path):
        result = tag([text_file, "--harness", option("aa", " --tag VRB"),
                      "--harness", option("bb", " --tag ADV"), "--models", "aa:x,bb:y",
                      "--out", tmp_path / "o", "--yes"])
        assert result.exit_code == 0, result.output
        assert "The makers of aa and of its model (aa:x)" in result.output
        assert "The makers of bb and of its model (bb:y)" in result.output
        key = json.loads((tmp_path / "o" / "text-decide-key.json").read_text(encoding="utf-8"))
        assert key["models"] == {"A": "aa:x", "B": "bb:y"}
        done = CliRunner().invoke(cli_module.cli, ["decide", str(tmp_path / "o" / "text-decide.xlsx")])
        assert done.exit_code == 0, done.output
        assert "aa:x was right on 0, bb:y on 0" in done.output

    def test_a_built_in_model_and_a_harness_can_be_asked_together(
        self, log, text_file, tmp_path, monkeypatch
    ):
        from mhd_pos_benchmark import doctor

        found = doctor.resolve_real_executable
        monkeypatch.setattr(doctor, "resolve_real_executable", lambda n: found(n) or f"/fake/{n}")
        result = self.run_one(text_file, tmp_path, models="fake:m,claude:opus")
        assert "Your text will be sent to:" in result.output
        assert "The makers of fake and of its model (fake:m)" in result.output
        assert "Anthropic (claude:claude-opus-5-5)" in result.output

    def test_another_command_for_saved_answers_is_stopped_before_anything_is_sent(
        self, log, text_file, tmp_path
    ):
        assert self.run_one(text_file, tmp_path, "--yes").exit_code == 0
        for name in ("text-tagged.xlsx", "text-tagged.tsv"):
            (tmp_path / "o" / name).unlink()
        used = len(read_log(log))
        stopped = self.run_one(text_file, tmp_path, "--yes", opt=option(extra=" --tag ADV"))
        assert stopped.exit_code == 1
        assert "fake:m has saved answers for text that were made with another command" in stopped.output
        assert "nothing was sent" in stopped.output.lower() and "Use the old command" in stopped.output
        assert (tmp_path / "o" / "cache" / "text" / "fake").as_posix() in stopped.output.replace("\\", "/")
        assert "evaluate" not in stopped.output and "--cache-dir" not in stopped.output
        assert len(read_log(log)) == used
        plain(stopped.output)

    def test_moving_the_cache_folder_away_starts_again_with_the_new_command(
        self, log, text_file, tmp_path
    ):
        assert self.run_one(text_file, tmp_path, "--yes").exit_code == 0
        for name in ("text-tagged.xlsx", "text-tagged.tsv"):
            (tmp_path / "o" / name).unlink()
        (tmp_path / "o" / "cache" / "text" / "fake").rename(tmp_path / "o" / "old-cache")
        again = self.run_one(text_file, tmp_path, "--yes", opt=option(extra=" --tag ADV"))
        assert again.exit_code == 0, again.output
        assert "ADV" in (tmp_path / "o" / "text-tagged.tsv").read_text(encoding="utf-8")

    def test_the_same_command_goes_on_with_saved_pieces(self, log, text_file, tmp_path):
        assert self.run_one(text_file, tmp_path, "--yes").exit_code == 0
        for name in ("text-tagged.xlsx", "text-tagged.tsv"):
            (tmp_path / "o" / name).unlink()
        used = len(read_log(log))
        again = self.run_one(text_file, tmp_path, "--yes")
        assert again.exit_code == 0, again.output
        assert "saved from before" in again.output and len(read_log(log)) == used
        assert "Everything is saved from an earlier run. No text is sent." in again.output

    def test_a_program_that_is_not_signed_in_is_explained(self, log, text_file, tmp_path, monkeypatch):
        monkeypatch.setattr("mhd_pos_benchmark.adapters.generic_cli.time.sleep", lambda _: None)
        monkeypatch.setenv("FAKE_HARNESS_FAIL", "Please log in first")
        result = self.run_one(text_file, tmp_path, "--yes")
        assert result.exit_code == 1
        assert "fake:m failed on piece 1 of 1. fake:m was refused" in result.output
        assert "0 of 1 saved. Run the same command again to go on." in result.output
        assert "Traceback" not in result.output

    def test_a_program_that_is_not_installed_is_named(self, log, text_file, tmp_path):
        result = self.run_one(text_file, tmp_path, "--yes", models="nope:m",
                              opt="nope=no-such-harness-program -m {model}")
        assert result.exit_code == 1
        assert "nope:m cannot be used" in result.output
        assert "no-such-harness-program" in result.output and "doctor" in result.output

    def test_a_command_line_that_is_too_long_is_a_plain_message(
        self, log, text_file, tmp_path, monkeypatch
    ):
        monkeypatch.setattr(harness, "command_line_limit", lambda: 1000)
        result = self.run_one(text_file, tmp_path, "--yes", opt=option(prompt_argument=True))
        assert result.exit_code == 1
        assert "fake:m failed on piece 1 of 1. fake:m cannot be started." in result.output
        assert "Write the command without {prompt}" in result.output
        assert "OSError" not in result.output and read_log(log) == []


def test_the_command_of_the_fake_harness_has_no_backslash():
    assert "\\" not in command()
