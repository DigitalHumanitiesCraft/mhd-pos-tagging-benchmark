"""The command `mhd-bench try`: the plan, the one question, the progress, the answer.

Fake models only. The real adapters and the real programs are never started.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from click.testing import CliRunner

from mhd_pos_benchmark import cli as cli_module
from mhd_pos_benchmark import cli_try, trial
from mhd_pos_benchmark.modelspec import parse_model_specs
from mhd_pos_benchmark.preselect import Preselection
from tests.fakes_try import World

ROOT = Path(__file__).resolve().parent.parent
ARGS = ["--resamples", "300"]


@pytest.fixture
def world(monkeypatch):
    w = World()
    w.rate("claude:a", 0.03, 1)
    w.rate("codex:b", 0.10, 2)
    w.rate("claude:c", 0.03, 3)
    monkeypatch.setattr(
        trial, "make_trial_adapter",
        lambda spec, settings, cache_dir, tracker=None: w.factory(spec, settings, cache_dir),
    )
    monkeypatch.setattr(cli_try, "_discover", lambda: Preselection())
    monkeypatch.setattr(cli_try, "_stdin_is_terminal", lambda: False)
    return w


def invoke(args, input=None):
    return CliRunner().invoke(cli_module.cli, ["try", *args, *ARGS], input=input)


def specs(text):
    return parse_model_specs(text)


class TestTheQuestion:
    def test_without_yes_and_without_a_terminal_it_says_so_and_asks_nothing(self, world, tmp_path):
        result = invoke(["--models", "claude:a,codex:b", "--results-dir", str(tmp_path)])
        assert result.exit_code == 1
        assert "asks one question before it starts, and nobody can answer it here" in result.output
        assert "Run it again with --yes" in result.output
        assert "This test asks 2 models to tag 8 test texts" in result.output, "the plan is shown"
        assert world.requests == []
        assert not (tmp_path / "claude").exists()

    def test_an_answer_of_no_starts_nothing(self, world, tmp_path, monkeypatch):
        monkeypatch.setattr(cli_try, "_stdin_is_terminal", lambda: True)
        result = invoke(["--models", "claude:a", "--results-dir", str(tmp_path)], input="n\n")
        assert result.exit_code == 0
        assert "Start now? [y/N]:" in result.output
        assert result.output.rstrip().endswith("Nothing was started.")
        assert world.requests == []

    def test_input_that_ends_without_an_answer_is_the_same_message(self, world, tmp_path, monkeypatch):
        monkeypatch.setattr(cli_try, "_stdin_is_terminal", lambda: True)
        result = invoke(["--models", "claude:a", "--results-dir", str(tmp_path)], input="")
        assert result.exit_code == 1
        assert "Run it again with --yes" in result.output
        assert "Nothing was started." not in result.output and world.requests == []

    def test_a_model_that_was_chosen_is_not_listed_as_another_one(self, world, tmp_path, monkeypatch):
        found = Preselection(chosen=specs("claude:a"), not_chosen=specs("claude:a,claude:sonnet"))
        monkeypatch.setattr(cli_try, "_discover", lambda: found)
        out = invoke(["--models", "claude:a", "--yes", "--results-dir", str(tmp_path)]).output
        assert "Other models you could name with --models, written program:model\n  claude: claude-sonnet-5-5\n" in out

    def test_just_enter_is_no(self, world, tmp_path, monkeypatch):
        monkeypatch.setattr(cli_try, "_stdin_is_terminal", lambda: True)
        result = invoke(["--models", "claude:a", "--results-dir", str(tmp_path)], input="\n")
        assert "Nothing was started." in result.output and world.requests == []

    def test_an_answer_of_yes_runs_and_asks_only_once(self, world, tmp_path, monkeypatch):
        monkeypatch.setattr(cli_try, "_stdin_is_terminal", lambda: True)
        result = invoke(["--models", "claude:a,codex:b", "--results-dir", str(tmp_path)], input="y\n")
        assert result.exit_code == 0, result.output
        assert result.output.count("Start now?") == 1
        assert len(world.requests) == 16

    def test_yes_skips_the_question(self, world, tmp_path):
        result = invoke(["--models", "claude:a", "--yes", "--results-dir", str(tmp_path)])
        assert result.exit_code == 0
        assert "Start now?" not in result.output


class TestWhatIsPrinted:
    def run(self, world, tmp_path, models="claude:a,codex:b,claude:c"):
        return invoke(["--models", models, "--yes", "--results-dir", str(tmp_path)])

    def test_the_order_is_plan_then_progress_then_result(self, world, tmp_path):
        result = self.run(world, tmp_path)
        out = result.output
        positions = [
            out.index("This test asks 3 models"),
            out.index("Only the 8 test texts that come with this program are sent."),
            out.index("Started. One line follows for every text that is finished."),
            out.index("claude:a: text 1 of 8 done (M033,"),
            out.index("claude:a: all 8 texts done."),
            out.index("Use any of claude:a and claude:c."),
            out.index("Model"),
            out.index("What this test can and cannot say:"),
            out.index("All numbers are saved in"),
        ]
        assert positions == sorted(positions)

    def test_one_progress_line_for_each_finished_text(self, world, tmp_path):
        out = self.run(world, tmp_path).output
        done = [ln for ln in out.splitlines() if ": text " in ln and " done (" in ln]
        assert len(done) == 24
        assert done[0].startswith(("claude:a: text 1 of 8 done (M033,", "codex:b: text 1 of 8 done (M033,",
                                   "claude:c: text 1 of 8 done (M033,"))

    def test_the_result_names_models_and_classes(self, world, tmp_path):
        out = self.run(world, tmp_path).output
        assert "Clearly behind (1 point or more): codex:b." in out
        table = [ln for ln in out.splitlines() if ln.rstrip().endswith(("best score", "practically equal", "clearly behind"))]
        assert len(table) == 3
        assert table[-1].startswith("codex:b") and table[-1].endswith("clearly behind")

    def test_the_summary_file_is_written(self, world, tmp_path):
        self.run(world, tmp_path)
        data = json.loads((tmp_path / "summary.json").read_text(encoding="utf-8"))
        assert data["use"] == ["claude:a", "claude:c"]
        assert data["not_tested"] == []

    def test_other_models_are_listed_from_the_programs_that_were_found(self, world, tmp_path, monkeypatch):
        found = Preselection(
            chosen=specs("claude:a"), not_chosen=specs("claude:sonnet,claude:fable"),
            suggestions=["ollama:<model>   (a model on your own machine, see 'ollama list')"],
        )
        monkeypatch.setattr(cli_try, "_discover", lambda: found)
        out = invoke(["--models", "claude:a", "--yes", "--results-dir", str(tmp_path)]).output
        assert ("Other models you could name with --models, written program:model\n"
                "  claude: claude-sonnet-5-5, claude-fable-5-2 (has its own usage limit)") in out
        assert "ollama:<model>" in out
        assert out.index("Other models you could name") < out.index("Started.")

    def test_a_broken_preselection_does_not_stop_a_named_run(self, world, tmp_path, monkeypatch):
        def broken():
            raise RuntimeError("agy exploded")

        monkeypatch.setattr(cli_try, "_discover", broken)
        result = invoke(["--models", "claude:a", "--yes", "--results-dir", str(tmp_path)])
        assert result.exit_code == 0 and "Other models" not in result.output


class TestWithoutModels:
    def test_the_programs_decide(self, world, tmp_path, monkeypatch):
        found = Preselection(chosen=specs("claude:a,codex:b"), problems=["antigravity: no model listed"])
        monkeypatch.setattr(cli_try, "_discover", lambda: found)
        result = invoke(["--yes", "--results-dir", str(tmp_path)])
        assert result.exit_code == 0
        assert "antigravity: no model listed" in result.output
        assert "This test asks 2 models" in result.output

    def test_nothing_found_says_what_to_do(self, world, tmp_path, monkeypatch):
        monkeypatch.setattr(cli_try, "_discover", lambda: Preselection(problems=["No model could be chosen."]))
        result = invoke(["--yes", "--results-dir", str(tmp_path)])
        assert result.exit_code == 1
        assert "No model to test was found. Name one yourself, for example: uv run mhd-bench try --models claude:opus." in result.output
        assert "doctor" in result.output
        assert world.requests == []

    def test_an_unknown_route_is_a_usage_error_with_the_list(self, world, tmp_path):
        result = invoke(["--models", "gpt:x", "--yes", "--results-dir", str(tmp_path)])
        assert result.exit_code == 2
        assert "Unknown route 'gpt'" in result.output and "claude" in result.output
        assert world.requests == []

    def test_a_zero_piece_size_is_refused(self, world, tmp_path):
        result = invoke(["--models", "claude:a", "--chunk-size", "0", "--results-dir", str(tmp_path)])
        assert result.exit_code == 2


class TestFailuresInTheCommand:
    def test_a_model_that_fails_is_named_and_the_run_still_gives_an_answer(self, world, tmp_path):
        from tests.fakes_try import FakeModelError

        def bad(doc, chunk):
            raise FakeModelError("CLI exited with code 1: Invalid API key. Please run /login")

        world.behaviour["codex:b"] = bad
        result = invoke(["--models", "claude:a,codex:b", "--yes", "--results-dir", str(tmp_path)])
        assert result.exit_code == 0
        out = result.output
        assert "codex:b: stopped at text 1 of 8 (M033)" in out
        assert "Could not be tested:\n  codex:b was refused: 'codex' is not signed in." in out
        assert out.index("claude:a scored ") < out.index("Could not be tested:")

    def test_no_model_works_gives_exit_1_and_no_summary(self, world, tmp_path):
        from tests.fakes_try import FakeModelError

        def bad(doc, chunk):
            raise FakeModelError("CLI exited with code 1: Invalid API key")

        world.behaviour["claude:a"] = bad
        result = invoke(["--models", "claude:a", "--yes", "--results-dir", str(tmp_path)])
        assert result.exit_code == 1
        assert "No model could be tested." in result.output
        assert not (tmp_path / "summary.json").exists()

    def test_ctrl_c_says_how_to_continue_and_exits_130(self, world, tmp_path, monkeypatch):
        def interrupted(*a, **kw):
            raise KeyboardInterrupt

        monkeypatch.setattr(trial, "run_models", interrupted)
        result = invoke(["--models", "claude:a", "--yes", "--results-dir", str(tmp_path)])
        assert result.exit_code == 130
        assert "Stopped. The programs that were started are closed." in result.output
        assert "Run the same command again to continue where it stopped." in result.output
        assert "Traceback" not in result.output


class TestContinueAndFresh:
    def test_the_same_command_continues_and_asks_nothing_twice(self, world, tmp_path):
        args = ["--models", "claude:a,codex:b", "--yes", "--results-dir", str(tmp_path)]
        assert invoke(args).exit_code == 0
        first = len(world.requests)
        again = invoke(args)
        assert again.exit_code == 0
        assert len(world.requests) == first
        assert "all 8 texts are done from an earlier run, no request needed" in again.output
        assert "claude:a: text 1 of 8 was done in an earlier run (M033), kept." in again.output

    def test_fresh_moves_only_the_named_models_and_asks_again(self, world, tmp_path):
        both = ["--models", "claude:a,codex:b", "--yes", "--results-dir", str(tmp_path)]
        invoke(both)
        keep = (tmp_path / "codex" / "b" / "predictions.jsonl").read_bytes()
        other = (tmp_path / "claude" / "c")
        other.mkdir(parents=True)
        (other / "predictions.jsonl").write_text("{}\n", encoding="utf-8")
        before = len(world.requests)
        result = invoke(["--models", "claude:a", "--fresh", "--yes", "--results-dir", str(tmp_path)])
        assert result.exit_code == 0
        assert len(world.requests) - before == 8
        moved = [p.name for p in (tmp_path / "claude").iterdir() if p.name.startswith("a.old-")]
        assert len(moved) == 1
        assert "Earlier results of claude:a were moved to " in result.output
        assert (tmp_path / "codex" / "b" / "predictions.jsonl").read_bytes() == keep
        assert (other / "predictions.jsonl").read_text(encoding="utf-8") == "{}\n"
        assert "Nothing is deleted." in result.output

    def test_another_piece_size_than_the_earlier_run_stops_before_any_request(self, world, tmp_path):
        base = ["--models", "claude:a", "--yes", "--results-dir", str(tmp_path)]
        invoke(base)
        before = len(world.requests)
        result = invoke([*base, "--chunk-size", "500"])
        assert result.exit_code == 1
        assert "has results from an earlier run with 2000 words per request" in result.output
        assert len(world.requests) == before

    def test_the_old_run_date_leads_to_fresh(self, world, tmp_path):
        base = ["--models", "claude:a", "--yes", "--results-dir", str(tmp_path)]
        invoke(base)
        state_file = tmp_path / "claude" / "a" / trial.STATE_FILE
        data = json.loads(state_file.read_text(encoding="utf-8"))
        for rec in data["documents"].values():
            rec["finished_at"] = "2026-01-05T10:00:00Z"
        state_file.write_text(json.dumps(data), encoding="utf-8")
        out = invoke(base).output
        assert "The result of claude:a is from 2026-01-05," in out
        assert "Run the command again with --fresh to test it again." in out


class TestFixedVersions:
    def test_answers_saved_under_a_short_name_are_not_used_for_it(self, world, tmp_path):
        # Before #2, `opus` was the name of the folder, whichever version had answered.
        world.rate("claude:opus", 0.03)
        world.rate("claude:claude-opus-5-5", 0.03)
        args = ["--models", "claude:opus", "--yes", "--results-dir", str(tmp_path)]
        assert invoke(args).exit_code == 0
        folder = tmp_path / "claude" / "claude-opus-5-5"
        folder.rename(folder.with_name("opus"))
        before = len(world.requests)
        result = invoke(args)
        assert result.exit_code == 0, result.output
        assert len(world.requests) == before + 8
        assert folder.is_dir()


class TestStoredRuns:
    def test_the_run_that_was_saved_under_a_short_name_is_still_shown(self):
        result = CliRunner().invoke(cli_module.cli, [
            "try", "--stored-runs", str(ROOT / "runs" / "try-2026-12-19"), "--models",
            "claude:opus,codex:gpt-6.3-astra,antigravity:gemini-4-carbon-low",
        ])
        assert result.exit_code == 0, result.output
        assert "claude:opus ran as claude-opus-5-5." in result.output

    def test_the_frozen_runs_give_five_practically_equal(self):
        models = ("claude:claude-fable-5-2,claude:claude-opus-5-5,antigravity:gemini-4-carbon-low,"
                  "antigravity:gemini-4-neon-medium,codex:gpt-6.3-astra")
        result = CliRunner().invoke(cli_module.cli, [
            "try", "--stored-runs", str(ROOT / "runs" / "v2-2026-12" / "c2000"), "--models", models,
        ])
        assert result.exit_code == 0, result.output
        assert result.output.startswith("Use any of antigravity:gemini-4-neon-medium, ")
        rows = [ln for ln in result.output.splitlines() if ln.rstrip().endswith("practically equal")]
        assert len(rows) == 4
        assert "best score" in result.output

    def test_it_needs_the_models(self, tmp_path):
        result = CliRunner().invoke(cli_module.cli, ["try", "--stored-runs", str(tmp_path)])
        assert result.exit_code == 2 and "--stored-runs needs --models" in result.output

    def test_a_missing_folder_is_said_plainly(self, tmp_path):
        result = CliRunner().invoke(cli_module.cli, [
            "try", "--stored-runs", str(tmp_path / "nope"), "--models", "claude:a",
        ])
        assert result.exit_code != 0 and "does not exist" in result.output

    def test_a_model_that_is_not_in_the_folder_is_said_plainly(self, tmp_path):
        result = CliRunner().invoke(cli_module.cli, [
            "try", "--stored-runs", str(tmp_path), "--models", "claude:nothing",
        ])
        assert result.exit_code != 0
        assert "No cached results" in result.output or "not complete" in result.output
        assert "Traceback" not in result.output


FAKE_MAIN = """
import sys
sys.path.insert(0, {root!r})
from tests.fakes_try import World
from mhd_pos_benchmark import cli_try, trial
from mhd_pos_benchmark.preselect import Preselection
from mhd_pos_benchmark.cli import cli

world = World()
world.rate("claude:a", 0.05, 1)
world.rate("codex:b", 0.05, 2)
trial.make_trial_adapter = lambda spec, settings, cache_dir, tracker=None: world.factory(spec, settings, cache_dir)
cli_try._discover = lambda: Preselection()
cli()
"""


class TestRedirectedOutput:
    """What an agent reads: the output of the command in a file, on Windows with the legacy code page."""

    def env(self):
        env = {k: v for k, v in os.environ.items() if k not in {"PYTHONIOENCODING", "PYTHONUTF8"}}
        env["PYTHONPATH"] = os.pathsep.join([str(ROOT / "src"), str(ROOT)])
        return env

    @pytest.mark.skipif(sys.platform != "win32", reason="the legacy code page is a Windows thing")
    def test_the_whole_run_into_files(self, tmp_path):
        out, err = tmp_path / "out.txt", tmp_path / "err.txt"
        with out.open("wb") as o, err.open("wb") as e:
            done = subprocess.run(
                [sys.executable, "-c", FAKE_MAIN.format(root=str(ROOT)), "try",
                 "--models", "claude:a,codex:b", "--yes", "--results-dir", str(tmp_path / "res"),
                 "--resamples", "200"],
                stdout=o, stderr=e, stdin=subprocess.DEVNULL, env=self.env(), cwd=tmp_path,
                timeout=300, check=False,
            )
        assert done.returncode == 0, err.read_text(encoding="utf-8", errors="replace")
        text = out.read_text(encoding="utf-8")
        assert "Without haben/s\u00een/werden" in text, "the letter outside the legacy code page arrived"
        assert "UnicodeEncodeError" not in err.read_text(encoding="utf-8", errors="replace")
        assert "\x1b" not in text, "no colour codes in a file"
        lines = text.splitlines()
        assert sum(1 for ln in lines if ": text " in ln and " done (" in ln) == 16
        assert lines[0].startswith("This test asks 2 models")
        assert "Use any of claude:a and codex:b." in lines

    def test_no_terminal_and_no_yes_ends_with_a_message_and_does_not_hang(self, tmp_path):
        done = subprocess.run(
            [sys.executable, "-c", FAKE_MAIN.format(root=str(ROOT)), "try",
             "--models", "claude:a,codex:b", "--results-dir", str(tmp_path / "res")],
            capture_output=True, stdin=subprocess.DEVNULL, env=self.env(), cwd=tmp_path,
            timeout=120, check=False,
        )
        assert done.returncode == 1
        assert b"--yes" in done.stderr
        assert b"Start now?" not in done.stdout, "the question must not even be asked"
        assert b"This test asks 2 models" in done.stdout
        assert not (tmp_path / "res" / "claude").exists()
