"""The logic of `mhd-bench try`. Only fake models answer: no real model is ever called."""

from __future__ import annotations

import json
import re
import subprocess
import sys
import threading
import time
from datetime import UTC, datetime
from pathlib import Path

import pytest

from mhd_pos_benchmark import trial
from mhd_pos_benchmark.evaluation.comparator import align_document
from mhd_pos_benchmark.modelspec import parse_model_specs
from tests.fakes_try import FakeModelError, World, tags_with_errors

ROOT = Path(__file__).resolve().parent.parent
RESAMPLES = 1000


@pytest.fixture(scope="session")
def docs():
    return trial.load_test_texts()


def specs_of(text: str):
    return parse_model_specs(text)


def run(world, text, results_dir, docs, chunk_size=None, report=None, tracker=None):
    lines: list[str] = []
    outcomes = trial.run_models(
        specs_of(text), docs, results_dir, report or lines.append,
        chunk_size=chunk_size, factory=world.factory, tracker=tracker,
    )
    return outcomes, lines


def result_of(specs, docs, outcomes, results_dir, resamples=RESAMPLES):
    def cache_for(spec):
        folder = trial.model_dir(results_dir, spec)
        return trial.route_dir(results_dir, spec), folder, trial.State.load(folder)

    return trial.evaluate_and_render(
        specs, docs, outcomes, cache_for, resamples=resamples,
        summary_path=results_dir / "summary.json",
    )


def verdicts(summary):
    return {m["name"]: m["verdict"] for m in summary["models"]}


# ---------------------------------------------------------------------------
# The rule: three classes, a gap of one point
# ---------------------------------------------------------------------------


class TestJudge:
    """Gaps are fractions: 0.01 is one point."""

    @pytest.mark.parametrize(
        "diff, upper, robust, expected",
        [
            (0.0100, 0.0200, True, trial.BEHIND),     # holds up and exactly 1 point
            (0.0099, 0.0150, True, trial.OPEN),       # holds up but under 1 point, upper end above
            (0.0150, 0.0300, False, trial.OPEN),      # over 1 point but does not hold up
            (0.0020, 0.0099, False, trial.EQUAL),     # upper end under 1 point
            (0.0020, 0.0100, False, trial.OPEN),      # upper end exactly 1 point is not under
            (0.0080, 0.0099, True, trial.EQUAL),      # holds up, still under 1 point everywhere
            (0.0, 0.0, False, trial.EQUAL),
            (0.01 - 1e-12, 0.0150, True, trial.BEHIND),  # float noise under 1 point is 1 point
            (0.0099, 0.01 - 1e-12, False, trial.OPEN),   # the same noise at the upper end
        ],
    )
    def test_same_piece_size(self, diff, upper, robust, expected):
        assert trial.judge("2000", "2000", diff, upper, robust) == expected

    @pytest.mark.parametrize(
        "diff, upper, robust, expected",
        [
            (0.0500, 0.0600, True, trial.BEHIND),
            (0.0499, 0.0600, True, trial.NOT_COMPARABLE),
            (0.0900, 0.1000, False, trial.NOT_COMPARABLE),
            (0.0000, 0.0020, False, trial.NOT_COMPARABLE),   # never "equal" across piece sizes
            (0.0200, 0.0300, True, trial.NOT_COMPARABLE),    # never "clearly behind" under 5 points
        ],
    )
    def test_other_piece_size(self, diff, upper, robust, expected):
        assert trial.judge("2000", "20", diff, upper, robust) == expected


class TestScenarios:
    def test_clearly_behind(self, tmp_path, docs):
        world = World()
        world.rate("claude:a", 0.03, 1)
        world.rate("codex:b", 0.10, 2)
        outcomes, lines = run(world, "claude:a,codex:b", tmp_path, docs)
        out, summary = result_of(specs_of("claude:a,codex:b"), docs, outcomes, tmp_path)
        assert verdicts(summary) == {"claude:a": trial.BEST, "codex:b": trial.BEHIND}
        assert out[0] == "Use claude:a."
        assert "clearly behind" in out[1]
        assert summary["use"] == ["claude:a"]
        gap = next(m for m in summary["models"] if m["name"] == "codex:b")["gap_points"]
        assert 7 < gap < 8

    def test_not_settled_says_so_and_names_no_winner(self, tmp_path, docs):
        world = World()
        world.rate("claude:a", 0.05, 1)
        world.rate("codex:b", 0.057, 2)
        outcomes, _ = run(world, "claude:a,codex:b", tmp_path, docs)
        out, summary = result_of(specs_of("claude:a,codex:b"), docs, outcomes, tmp_path)
        assert verdicts(summary)["codex:b"] == trial.OPEN
        assert not out[0].startswith("Use")
        assert out[0].startswith("claude:a scored highest")
        assert summary["use"] == []
        text = "\n".join(out)
        assert "do not settle whether codex:b is as good" in text
        assert "To find out, test on your own texts." in text
        # robust, but under 1 point: not "clearly behind"
        row = next(m for m in summary["models"] if m["name"] == "codex:b")
        assert row["holds_up"] is True and row["gap_points"] < 1.0

    def test_practically_equal_uses_any(self, tmp_path, docs):
        world = World()
        world.rate("claude:a", 0.05, 1)
        world.rate("codex:b", 0.05, 2)
        world.rate("antigravity:c", 0.052, 3)
        names = "claude:a,codex:b,antigravity:c"
        outcomes, _ = run(world, names, tmp_path, docs)
        out, summary = result_of(specs_of(names), docs, outcomes, tmp_path)
        assert out[0] == "Use any of claude:a, codex:b and antigravity:c."
        assert set(verdicts(summary).values()) == {trial.BEST, trial.EQUAL}
        assert summary["use"] == ["claude:a", "codex:b", "antigravity:c"]

    def test_equal_and_behind_together(self, tmp_path, docs):
        world = World()
        world.rate("claude:a", 0.05, 1)
        world.rate("codex:b", 0.05, 2)
        world.rate("antigravity:c", 0.12, 3)
        names = "claude:a,codex:b,antigravity:c"
        outcomes, _ = run(world, names, tmp_path, docs)
        out, summary = result_of(specs_of(names), docs, outcomes, tmp_path)
        assert out[0] == "Use any of claude:a and codex:b."
        assert "Clearly behind (1 point or more): antigravity:c." in out
        assert verdicts(summary)["antigravity:c"] == trial.BEHIND

    def test_a_single_model_gets_its_score_and_the_advice_for_a_second(self, tmp_path, docs):
        world = World()
        world.rate("claude:a", 0.05, 1)
        outcomes, _ = run(world, "claude:a", tmp_path, docs)
        out, summary = result_of(specs_of("claude:a"), docs, outcomes, tmp_path)
        assert out[0].startswith("claude:a scored ")
        assert "One model alone cannot be compared" in out[1]
        assert out[2] == "Test a second one: uv run mhd-bench try --models claude:a,<another model>"
        assert summary["models"][0]["verdict"] == trial.BEST
        assert summary["statistics"] is None

    def test_the_score_is_the_share_of_right_tags(self, tmp_path, docs):
        world = World()
        world.rate("claude:a", 0.05, 1)
        outcomes, _ = run(world, "claude:a", tmp_path, docs)
        _, summary = result_of(specs_of("claude:a"), docs, outcomes, tmp_path)
        expected = 1 - sum(
            sum(t == "WRONG" for t in tags_with_errors(d, 0.05, 1)) for d in docs
        ) / sum(len(d.mappable_tokens) for d in docs)
        assert summary["models"][0]["score"] == pytest.approx(expected)

    def test_the_summary_holds_what_the_text_says(self, tmp_path, docs):
        world = World()
        world.rate("claude:a", 0.03, 1)
        world.rate("codex:b", 0.10, 2)
        outcomes, _ = run(world, "claude:a,codex:b", tmp_path, docs)
        out, summary = result_of(specs_of("claude:a,codex:b"), docs, outcomes, tmp_path)
        assert summary["text"] == out
        assert summary["headline"][0] == "Use claude:a."
        assert summary["limits"] == list(trial.LIMITS)
        assert summary["test_texts"]["documents"] == [d.id for d in docs]
        assert summary["rule"]["gap_points"] == 1.0
        trial.write_summary(tmp_path / "summary.json", summary)
        again = json.loads((tmp_path / "summary.json").read_text(encoding="utf-8"))
        assert again["use"] == ["claude:a"]

    def test_one_model_alone_is_not_recommended(self, tmp_path, docs):
        world = World()
        world.rate("claude:a", 0.03, 1)
        outcomes, _ = run(world, "claude:a", tmp_path, docs)
        out, summary = result_of(specs_of("claude:a"), docs, outcomes, tmp_path)
        assert "One model alone cannot be compared with another." in out
        assert summary["use"] == []

    def test_progress_has_one_line_per_finished_text(self, tmp_path, docs):
        world = World()
        world.rate("claude:a", 0.05, 1)
        world.rate("codex:b", 0.05, 2)
        _, lines = run(world, "claude:a,codex:b", tmp_path, docs)
        done = [ln for ln in lines if " done (" in ln and "text " in ln]
        assert len(done) == 2 * len(docs)
        first = next(ln for ln in done if ln.startswith("claude:a: text 1 of 8"))
        assert first.startswith("claude:a: text 1 of 8 done (M033, ")
        assert "words" in first and first.endswith(" s).")
        assert "claude:a: all 8 texts done." in lines


class TestWording:
    """The text is for people who do not program, and has none of the banned marks."""

    BANNED_WORDS = ("holm", "p-value", "p value", "confidence", "chunk", "hash", "bootstrap",
                    "mcnemar", "sign-flip", "best for your texts", "best model for your")

    def check(self, text):
        for mark in ("\u2014", "\u2013", ";", " -- "):
            assert mark not in text, mark
        low = text.lower()
        for word in self.BANNED_WORDS:
            assert word not in low, word

    def test_plan_progress_and_result(self, tmp_path, docs):
        world = World()
        world.rate("claude:a", 0.05, 1)
        world.rate("codex:b", 0.057, 2)
        entries = trial.build_plan(specs_of("claude:a,codex:b"), docs, tmp_path)
        plan = trial.format_plan(entries, docs, ["claude:sonnet", "claude:fable   (has its own usage limit)"],
                                 True, tmp_path)
        outcomes, lines = run(world, "claude:a,codex:b", tmp_path, docs)
        out, summary = result_of(specs_of("claude:a,codex:b"), docs, outcomes, tmp_path)
        self.check("\n".join(plan + lines + out))
        self.check(json.dumps(summary["text"], ensure_ascii=False))

    def test_failures_and_notes(self, tmp_path, docs):
        specs = specs_of("claude:a,ollama:x")
        for spec, err in (
            (specs[0], FakeModelError("CLI exited with code 1: Invalid API key. Please run /login")),
            (specs[1], FakeModelError("Failed after 2 attempts: Connection error. Could not reach ollama")),
        ):
            self.check(trial.explain_failure(spec, err))
        self.check(trial.explain_failure(specs[0], TimeoutError("timed out")))


# ---------------------------------------------------------------------------
# What went wrong, said plainly
# ---------------------------------------------------------------------------


class TestExplainFailure:
    def spec(self, text):
        return specs_of(text)[0]

    def test_a_wrong_model_name(self):
        e = FakeModelError("CLI exited with code 1: There's an issue with the selected model "
                           "(opuz). It may not exist or you may not have access to it.")
        text = trial.explain_failure(self.spec("claude:opuz"), e)
        assert "does not know the model 'opuz'" in text
        assert "Check the spelling" in text

    def test_a_wrong_name_at_ollama_points_to_the_list(self):
        e = FakeModelError("ollama does not know the model 'qwen9'. Check the spelling.")
        text = trial.explain_failure(self.spec("ollama:qwen9"), e)
        assert "ollama list" in text

    def test_not_signed_in(self):
        e = FakeModelError("CLI exited with code 1: Invalid API key. Please run /login")
        text = trial.explain_failure(self.spec("claude:opus"), e)
        assert "'claude' is not signed in" in text
        assert "sign in" in text

    def test_a_missing_api_key_is_not_a_wrong_one(self, monkeypatch, tmp_path):
        from mhd_pos_benchmark.modelspec import default_settings
        monkeypatch.delenv("OPENAI_API_KEY", raising=False)
        spec = self.spec("openai:gpt")
        with pytest.raises(OSError) as info:
            trial.make_trial_adapter(spec, default_settings(spec), tmp_path)
        text = trial.explain_failure(spec, info.value)
        assert text.startswith("openai:gpt needs an API key. Type this in")
        assert "OPENAI_API_KEY" in text and "wrong" not in text and "--api-key" not in text

    def test_a_wrong_api_key(self):
        e = FakeModelError("openai did not accept the API key. Check that the key is correct.")
        text = trial.explain_failure(self.spec("openai:gpt"), e)
        assert "the API key is wrong" in text and "Check the key." in text

    def test_no_network(self):
        e = FakeModelError("Failed after 2 attempts: Connection error. Could not reach "
                           "api.openai.com. Check your internet connection")
        text = trial.explain_failure(self.spec("openai:gpt"), e)
        assert "internet connection" in text

    def test_ollama_that_is_not_running(self):
        e = FakeModelError("Failed after 2 attempts: Connection error. Could not reach ollama")
        assert "Start the Ollama app" in trial.explain_failure(self.spec("ollama:x"), e)

    def test_the_program_is_missing(self):
        e = OSError("CLI tool 'codex' not found on PATH. Install it first.")
        text = trial.explain_failure(self.spec("codex:m"), e)
        assert "not installed" in text and "doctor" in text

    def test_a_timeout(self):
        e = subprocess.TimeoutExpired(["claude"], 900)
        assert "within 15 minutes" in trial.explain_failure(self.spec("claude:opus"), e)

    def test_a_number_inside_a_longer_number_is_no_login_problem(self):
        e = FakeModelError("CLI exited with code 1: error 14012 in the tool")
        text = trial.explain_failure(self.spec("claude:opus"), e)
        assert "not signed in" not in text
        assert "failed" in text

    def test_anything_else_keeps_both_ends_of_the_error(self):
        e = FakeModelError("something odd " * 40 + "the reason")
        text = trial.explain_failure(self.spec("claude:opus"), e)
        assert text.startswith("claude:claude-opus-5-5 failed. (something odd")
        assert text.endswith("the reason)") and len(text) < 340


# ---------------------------------------------------------------------------
# A model fails, the others go on
# ---------------------------------------------------------------------------


class TestFailures:
    def failing(self, message):
        def behave(doc, chunk):
            raise FakeModelError(message)
        return behave

    @pytest.mark.parametrize(
        "message, expected",
        [
            ("CLI exited with code 1: There's an issue with the selected model (x). It may not exist",
             "does not know the model"),
            ("CLI exited with code 1: Invalid API key. Please run /login", "is not signed in"),
            ("Failed after 2 attempts: Connection error. Could not reach api.example.org",
             "internet connection"),
        ],
    )
    def test_the_first_check_stops_the_model_and_only_that_model(self, tmp_path, docs, message, expected):
        world = World()
        world.rate("claude:a", 0.05, 1)
        world.behaviour["codex:bad"] = self.failing(message)
        world.rate("antigravity:c", 0.05, 3)
        names = "claude:a,codex:bad,antigravity:c"
        outcomes, lines = run(world, names, tmp_path, docs)
        bad = next(o for o in outcomes if str(o.spec) == "codex:bad")
        assert not bad.ok and expected in bad.reason
        assert bad.failed_text == "first check"
        assert len(world.requests_for("codex:bad")) == 1      # not eight
        assert len(world.requests_for("claude:a")) == len(docs)
        assert len(world.requests_for("antigravity:c")) == len(docs)
        stopped = next(ln for ln in lines if ln.startswith("codex:bad: stopped at text 1 of 8 (M033)"))
        assert "The other models go on." in stopped
        out, summary = result_of(specs_of(names), docs, outcomes, tmp_path)
        assert "Could not be tested:" in out
        assert any(ln.startswith("  codex:bad ") for ln in out)
        assert [m["name"] for m in summary["models"]] == ["claude:a", "antigravity:c"] or \
            {m["name"] for m in summary["models"]} == {"claude:a", "antigravity:c"}
        assert summary["not_tested"][0]["model"] == "codex:bad"

    def test_a_failure_in_a_later_text_keeps_the_texts_before_it(self, tmp_path, docs):
        world = World()
        world.rate("claude:a", 0.05, 1)

        def behave(doc, chunk):
            if doc.id == docs[3].id:
                raise FakeModelError("CLI exited with code 1: Invalid API key. Please run /login")
            return tags_with_errors(doc, 0.05, 2)

        world.behaviour["codex:b"] = behave
        outcomes, lines = run(world, "claude:a,codex:b", tmp_path, docs)
        bad = next(o for o in outcomes if str(o.spec) == "codex:b")
        assert not bad.ok and bad.texts_done == 3 and bad.failed_text == docs[3].id
        state = trial.State.load(trial.model_dir(tmp_path, bad.spec))
        assert sorted(state.documents) == sorted(d.id for d in docs[:3])

    def test_no_model_works(self, tmp_path, docs):
        world = World()
        world.behaviour["codex:bad"] = self.failing("CLI exited with code 1: Invalid API key")
        outcomes, _ = run(world, "codex:bad", tmp_path, docs)
        out, summary = result_of(specs_of("codex:bad"), docs, outcomes, tmp_path)
        assert summary is None
        assert out[0] == "No model could be tested."
        assert "is not signed in" in out[1]

    def test_a_program_that_cannot_start_is_a_failure_not_a_traceback(self, tmp_path, docs):
        def factory(spec, settings, cache_dir):
            raise OSError("CLI tool 'codex' not found on PATH. Install it first.")

        lines = []
        outcomes = trial.run_models(specs_of("codex:m"), docs, tmp_path, lines.append, factory=factory)
        assert not outcomes[0].ok
        assert "not installed" in outcomes[0].reason
        assert any("could not start" in ln for ln in lines)


# ---------------------------------------------------------------------------
# Stop and continue, without asking twice
# ---------------------------------------------------------------------------


class TestResume:
    def test_an_interrupted_run_continues_without_a_repeated_request(self, tmp_path, docs):
        world = World()
        world.rate("claude:a", 0.05, 1)
        seen = []

        def report(line):
            seen.append(line)
            if len(seen) == 3:
                raise KeyboardInterrupt

        with pytest.raises(KeyboardInterrupt):
            run(world, "claude:a", tmp_path, docs, report=report)
        first = list(world.requests)
        assert 3 <= len(first) < len(docs)

        outcomes, lines = run(world, "claude:a", tmp_path, docs)
        assert outcomes[0].ok
        per_text = [r[1] for r in world.requests]
        assert sorted(per_text) == sorted(d.id for d in docs), "every text asked exactly once"
        kept = [ln for ln in lines if "was done in an earlier run" in ln]
        assert len(kept) == len(first)

        # a third run asks nothing at all
        before = len(world.requests)
        run(world, "claude:a", tmp_path, docs)
        assert len(world.requests) == before

    def test_continuing_gives_the_same_result_as_one_run(self, tmp_path, docs):
        world_a = World()
        world_a.rate("claude:a", 0.05, 1)
        world_a.rate("codex:b", 0.1, 2)
        out_a, _ = run(world_a, "claude:a,codex:b", tmp_path / "once", docs)
        once, _ = result_of(specs_of("claude:a,codex:b"), docs, out_a, tmp_path / "once")

        world_b = World()
        world_b.rate("claude:a", 0.05, 1)
        world_b.rate("codex:b", 0.1, 2)
        seen = []

        def report(line):
            seen.append(line)
            if len(seen) == 5:
                raise KeyboardInterrupt

        with pytest.raises(KeyboardInterrupt):
            run(world_b, "claude:a,codex:b", tmp_path / "twice", docs, report=report)
        out_b, _ = run(world_b, "claude:a,codex:b", tmp_path / "twice", docs)
        twice, _ = result_of(specs_of("claude:a,codex:b"), docs, out_b, tmp_path / "twice")
        def rows(text):
            # model, score, score without the verbs, verdict: the time column may differ
            cells = [re.split(r"\s{2,}", ln) for ln in text if "%" in ln]
            return [(c[0], c[1], c[2], c[-1]) for c in cells]

        assert rows(once) and rows(once) == rows(twice)
        assert once[0] == twice[0]

    def test_a_text_that_is_gone_from_the_cache_is_asked_again(self, tmp_path, docs):
        world = World()
        world.rate("claude:a", 0.05, 1)
        run(world, "claude:a", tmp_path, docs)
        cache = trial.model_dir(tmp_path, specs_of("claude:a")[0]) / "predictions.jsonl"
        kept = [ln for ln in cache.read_text(encoding="utf-8").splitlines() if docs[2].id not in ln]
        cache.write_text("\n".join(kept) + "\n", encoding="utf-8")
        before = len(world.requests)
        run(world, "claude:a", tmp_path, docs)
        assert [r[1] for r in world.requests[before:]] == [docs[2].id]

    def test_a_broken_notes_file_asks_for_fresh_and_keeps_the_results(self, tmp_path, docs):
        world = World()
        world.rate("claude:a", 0.05, 1)
        folder = trial.model_dir(tmp_path, specs_of("claude:a")[0])
        folder.mkdir(parents=True)
        (folder / trial.STATE_FILE).write_text("{not json", encoding="utf-8")
        outcomes, lines = run(world, "claude:a", tmp_path, docs)
        assert not outcomes[0].ok
        assert "--fresh" in outcomes[0].reason and "kept under a new name" in outcomes[0].reason
        assert world.requests == []

    def test_the_time_of_every_text_is_stored(self, tmp_path, docs):
        world = World()
        world.rate("claude:a", 0.05, 1)
        ticks = iter(range(0, 1000, 7))
        trial.run_models(
            specs_of("claude:a"), docs, tmp_path, lambda s: None,
            factory=world.factory, clock=lambda: float(next(ticks)),
            now=lambda: datetime(2026, 12, 19, 10, 0, 0, tzinfo=UTC),
        )
        state = trial.State.load(trial.model_dir(tmp_path, specs_of("claude:a")[0]))
        assert set(state.documents) == {d.id for d in docs}
        assert all(r.seconds == 7.0 for r in state.documents.values())
        assert {r.finished_at for r in state.documents.values()} == {"2026-12-19T10:00:00Z"}
        assert state.requested_chunk_size == 2000


class TestFresh:
    def test_only_the_named_models_are_moved_and_nothing_is_deleted(self, tmp_path, docs):
        world = World()
        world.rate("claude:a", 0.05, 1)
        world.rate("claude:other", 0.05, 2)
        world.rate("codex:b", 0.05, 3)
        run(world, "claude:a,claude:other,codex:b", tmp_path, docs)
        a = trial.model_dir(tmp_path, specs_of("claude:a")[0])
        old_bytes = (a / "predictions.jsonl").read_bytes()
        stranger = tmp_path / "claude" / "keep-me.txt"
        stranger.write_text("not mine", encoding="utf-8")
        other_before = (trial.model_dir(tmp_path, specs_of("claude:other")[0]) / "predictions.jsonl").read_bytes()

        moved = trial.archive_model_dir(a, datetime(2026, 12, 19, 10, 30, 0, tzinfo=UTC))
        assert moved == a.with_name("a.old-20261219-103000")
        assert not a.exists()
        assert (moved / "predictions.jsonl").read_bytes() == old_bytes
        assert stranger.read_text(encoding="utf-8") == "not mine"
        assert (trial.model_dir(tmp_path, specs_of("claude:other")[0]) / "predictions.jsonl").read_bytes() == other_before
        assert (trial.model_dir(tmp_path, specs_of("codex:b")[0]) / "predictions.jsonl").exists()

        before = len(world.requests)
        run(world, "claude:a", tmp_path, docs)
        assert len(world.requests) - before == len(docs), "a fresh start asks every text again"

    def test_a_second_archive_in_the_same_second_gets_a_new_name(self, tmp_path):
        folder = tmp_path / "claude" / "opus"
        stamp = datetime(2026, 12, 19, 10, 30, 0, tzinfo=UTC)
        folder.mkdir(parents=True)
        first = trial.archive_model_dir(folder, stamp)
        folder.mkdir()
        second = trial.archive_model_dir(folder, stamp)
        assert first != second and first.exists() and second.exists()

    def test_nothing_to_move_is_not_an_error(self, tmp_path):
        assert trial.archive_model_dir(tmp_path / "claude" / "opus") is None


# ---------------------------------------------------------------------------
# Lost count: fall back to pieces of 200 words
# ---------------------------------------------------------------------------


def test_other_models_take_one_paragraph_per_program():
    names = [f"antigravity:gemini-{i}-neon-medium" for i in range(20)]
    lines = trial._by_program(["claude:claude-sonnet-5-5", "claude:claude-fable-5-2", *names])
    assert lines[0] == "  claude: claude-sonnet-5-5, claude-fable-5-2 (has its own usage limit)"
    assert lines[1].startswith("  antigravity: gemini-0-neon-medium, gemini-1-neon-medium,")
    assert len(lines) < 10 and max(map(len, lines)) <= 90
    joined = " ".join(lines)
    assert all(n.partition(":")[2] in joined for n in names)


def test_the_advice_for_a_second_model_is_a_command_that_works(tmp_path, docs):
    world = World()
    world.rate("codex:b", 0.05, 1)
    outcomes, _ = run(world, "codex:b", tmp_path, docs)
    from mhd_pos_benchmark import cli_try
    from mhd_pos_benchmark.preselect import Preselection

    found = Preselection(not_chosen=specs_of("claude:fable"))
    others = cli_try._other_models(found, specs_of("codex:b"))
    stored = [trial.load_stored(specs_of("codex:b")[0], trial.route_dir(tmp_path, specs_of("codex:b")[0]),
                                trial.model_dir(tmp_path, specs_of("codex:b")[0]), docs)]
    results, _ = trial.evaluate_models(docs, stored)
    answer = trial.compose_answer(results, len(docs), others)
    assert answer.headline[-1].endswith("uv run mhd-bench try --models codex:b,claude:claude-fable-5-2")


class TestRealMessages:
    """What claude 2.1.353, codex 0.179.0 and agy 1.6.1 said to a wrong model name on 2026-12-19."""

    CODEX = (
        "WARNING: This thread is configured to ask a human for approval. " + "x" * 600 +
        " ERROR: The 'gpt-nosuch' model is not supported when using Codex with a ChatGPT account."
    )

    @pytest.mark.parametrize("name, message", [
        ("claude:opsu", '[claude-code:unrecognized_model] {"model":"opsu","query_source":"sdk"}'),
        ("codex:gpt-nosuch", CODEX),
        ("antigravity:gemini-nosuch", 'error: invalid model selection (--model "gemini-nosuch"): model '
                                      "gemini-nosuch is not recognized as a known model or custom model"),
    ])
    def test_a_wrong_name_is_recognised(self, name, message):
        from mhd_pos_benchmark.adapters.generic_cli import error_text

        e = RuntimeError("Failed after 2 attempts: CLI exited with code 1: " + error_text(message, ""))
        assert "Check the spelling." in trial.explain_failure(specs_of(name)[0], e)

    def test_a_model_is_not_named_twice(self, tmp_path, docs):
        world = World()

        def behave(doc, chunk):
            raise RuntimeError("CLI exited with code 1: unrecognized_model")

        world.behaviour["claude:opsu"] = behave
        outcomes, _ = run(world, "claude:opsu", tmp_path, docs)
        assert trial._failure_lines(outcomes) == [
            "  claude:opsu was not accepted: 'claude' does not know the model 'opsu'. Check the spelling."]

    def test_losing_count_for_good_is_said_plainly(self):
        e = RuntimeError("Failed after 2 attempts: Expected 20 tags, got 19")
        text = trial.explain_failure(specs_of("ollama:x")[0], e)
        assert text.startswith("ollama:x gave back the wrong number of tags")

    def test_the_log_of_the_adapters_is_quiet_only_inside(self, caplog):
        import logging
        log = logging.getLogger("mhd_pos_benchmark.adapters.generic_cli")
        with trial.quiet_adapters():
            log.warning("Attempt 1/2 failed")
        assert caplog.records == []
        log.warning("seen")
        assert [r.message for r in caplog.records] == ["seen"]


class TestFallback:
    def lose_count_once(self, world, name, bad_doc, seed):
        def behave(doc, chunk):
            if doc.id == bad_doc and chunk > 200:
                raise RuntimeError("Failed after 2 attempts: Expected 423 tags, got 400")
            return tags_with_errors(doc, 0.05, seed)

        world.behaviour[name] = behave

    def test_a_text_that_cannot_be_counted_is_asked_again_in_pieces_of_200(self, tmp_path, docs):
        world = World()
        self.lose_count_once(world, "claude:a", "M174", 1)
        world.rate("codex:b", 0.05, 2)
        outcomes, lines = run(world, "claude:a,codex:b", tmp_path, docs)
        assert all(o.ok for o in outcomes)
        asked = world.requests_for("claude:a")
        assert [(d, c) for _, d, c in asked if d == "M174"] == [("M174", 2000), ("M174", 200)]
        assert any("claude:a: text 2 of 8 (M174): the model lost count, asking again in pieces of "
                   "200 words." == ln for ln in lines)
        state = trial.State.load(trial.model_dir(tmp_path, specs_of("claude:a")[0]))
        assert state.documents["M174"].chunk_size == 200
        assert state.documents["M033"].chunk_size == 2000
        assert ("claude:a", 200) in world.created

    @pytest.mark.parametrize("pieces, expected", [
        ("2000", "long pieces"), ("200", "long pieces"), ("200+2000", "long pieces"),
        ("199", "199"), ("20", "20"), ("20+2000", "20+2000"),
        ("0", "0"),  # size not known: never counted as long
    ])
    def test_pieces_of_200_and_more_are_one_setup(self, pieces, expected):
        assert trial.setup_of(pieces) == expected

    def test_the_result_names_it_and_still_compares(self, tmp_path, docs):
        world = World()
        self.lose_count_once(world, "claude:a", "M174", 1)
        world.rate("codex:b", 0.05, 2)
        outcomes, _ = run(world, "claude:a,codex:b", tmp_path, docs)
        out, summary = result_of(specs_of("claude:a,codex:b"), docs, outcomes, tmp_path)
        by_name = {m["name"]: m for m in summary["models"]}
        assert by_name["claude:a"]["pieces"] == "200+2000"
        assert by_name["codex:b"]["pieces"] == "2000"
        assert by_name["claude:a"]["texts_in_smaller_pieces"] == 1
        # one slip must not take a good model out of the comparison
        other = next(m for m in summary["models"] if m["verdict"] != trial.BEST)
        assert other["verdict"] in (trial.EQUAL, trial.OPEN)
        text = "\n".join(out)
        assert "cannot be compared" not in text
        assert "lost count on 1 of 8 texts" in text

    def test_a_second_run_after_the_fallback_asks_nothing(self, tmp_path, docs):
        world = World()
        self.lose_count_once(world, "claude:a", "M174", 1)
        run(world, "claude:a", tmp_path, docs)
        before = len(world.requests)
        run(world, "claude:a", tmp_path, docs)
        assert len(world.requests) == before

    def test_a_local_model_does_not_fall_back(self, tmp_path, docs):
        world = World()

        def behave(doc, chunk):
            raise RuntimeError("Failed after 2 attempts: Expected 3 tags, got 2")

        world.behaviour["ollama:x"] = behave
        outcomes, _ = run(world, "ollama:x", tmp_path, docs)
        assert not outcomes[0].ok
        assert [c for _, _, c in world.requests] == [20]
        # also with a piece size above 200, where a cloud model would fall back
        world.requests.clear()
        outcomes, _ = run(world, "ollama:x", tmp_path / "big", docs, chunk_size=500)
        assert not outcomes[0].ok
        assert [c for _, _, c in world.requests] == [500]

    def test_another_kind_of_error_does_not_trigger_the_fallback(self, tmp_path, docs):
        world = World()

        def behave(doc, chunk):
            raise RuntimeError("Failed after 2 attempts: 3 invalid tags: [(1, 'X')]")

        world.behaviour["claude:a"] = behave
        outcomes, _ = run(world, "claude:a", tmp_path, docs)
        assert not outcomes[0].ok and len(world.requests) == 1


# ---------------------------------------------------------------------------
# Ollama: pieces of 20 words
# ---------------------------------------------------------------------------


class TestOllama:
    def test_a_local_model_gets_pieces_of_20_and_is_not_compared_when_close(self, tmp_path, docs):
        world = World()
        world.rate("claude:a", 0.05, 1)
        world.rate("ollama:qwen2.5:14b", 0.052, 2)
        names = "claude:a,ollama:qwen2.5:14b"
        outcomes, _ = run(world, names, tmp_path, docs)
        assert {c for n, _, c in world.requests if n.startswith("ollama")} == {20}
        assert {c for n, _, c in world.requests if n.startswith("claude")} == {2000}
        out, summary = result_of(specs_of(names), docs, outcomes, tmp_path)
        by_name = {m["name"]: m for m in summary["models"]}
        assert by_name["ollama:qwen2.5:14b"]["pieces"] == "20"
        losers = [m for m in summary["models"] if m["verdict"] != trial.BEST]
        assert losers[0]["verdict"] == trial.NOT_COMPARABLE
        assert ("claude:a got the texts in pieces of 2000 words, ollama:qwen2.5:14b in pieces of "
                "20 words. So the score cannot be compared.") in out

    def test_a_local_model_with_the_best_score_is_the_one_with_small_pieces(self, tmp_path, docs):
        world = World()
        world.rate("claude:a", 0.08, 1)
        world.rate("ollama:big", 0.05, 2)
        names = "claude:a,ollama:big"
        outcomes, _ = run(world, names, tmp_path, docs)
        out, summary = result_of(specs_of(names), docs, outcomes, tmp_path)
        assert verdicts(summary) == {"ollama:big": trial.BEST, "claude:a": trial.NOT_COMPARABLE}
        assert ("ollama:big got the texts in pieces of 20 words, claude:a in pieces of 2000 words. "
                "So the score cannot be compared.") in out
        assert "smaller" not in "\n".join(out)
        assert summary["use"] == []

    def test_a_local_model_that_is_far_behind_is_clearly_behind(self, tmp_path, docs):
        world = World()
        world.rate("claude:a", 0.03, 1)
        world.rate("ollama:qwen2.5:14b", 0.20, 2)
        names = "claude:a,ollama:qwen2.5:14b"
        outcomes, _ = run(world, names, tmp_path, docs)
        out, summary = result_of(specs_of(names), docs, outcomes, tmp_path)
        assert verdicts(summary)["ollama:qwen2.5:14b"] == trial.BEHIND
        assert out[0] == "Use claude:a."

    def test_the_folder_name_has_no_colon(self, tmp_path, docs):
        world = World()
        world.rate("ollama:qwen2.5:14b", 0.05, 1)
        run(world, "ollama:qwen2.5:14b", tmp_path, docs)
        assert (tmp_path / "ollama" / "qwen2.5-14b" / "predictions.jsonl").exists()

    def test_the_plan_counts_requests_in_pieces_of_20(self, docs):
        entries = trial.build_plan(specs_of("ollama:x,claude:opus"), docs, Path("nowhere"))
        local, cloud = entries
        assert local.settings.chunk_size == 20 and cloud.settings.chunk_size == 2000
        assert local.calls == sum(-(-len(d.mappable_tokens) // 20) for d in docs)
        assert cloud.calls == len(docs)


# ---------------------------------------------------------------------------
# The plan before the start
# ---------------------------------------------------------------------------


class TestPlan:
    def test_models_requests_time_and_what_is_sent(self, docs, tmp_path):
        entries = trial.build_plan(specs_of("claude:opus,codex:m"), docs, tmp_path)
        lines = trial.format_plan(entries, docs, ["claude:sonnet"], False, tmp_path)
        text = "\n".join(lines)
        assert lines[0] == "This test asks 2 models to tag 8 test texts (7,531 words)."
        assert "claude:claude-opus-5-5  8 requests, about 10 to 20 minutes" in text
        assert "codex:m                 8 requests, about 8 to 15 minutes" in text
        assert "In all: 16 requests, about 10 to 20 minutes. Different programs run at the same time." in text
        assert ("Only the 8 test texts that come with this program are sent. "
                "None of your own texts are used.") in text
        assert "Other models you could name with --models, written program:model\n  claude: sonnet" in text

    def test_the_same_program_one_after_the_other(self, docs, tmp_path):
        entries = trial.build_plan(specs_of("claude:opus,claude:sonnet,codex:m"), docs, tmp_path)
        assert trial.total_minutes(entries) == (20, 40)   # two claude models in a row

    def test_what_is_done_from_an_earlier_run_is_not_asked_again(self, docs, tmp_path):
        world = World()
        world.rate("claude:a", 0.05, 1)
        seen = []

        def report(line):
            seen.append(line)
            if len(seen) == 3:
                raise KeyboardInterrupt

        with pytest.raises(KeyboardInterrupt):
            run(world, "claude:a", tmp_path, docs, report=report)
        entry = trial.build_plan(specs_of("claude:a"), docs, tmp_path)[0]
        assert 3 <= entry.texts_done < 8
        assert entry.calls == 8 - entry.texts_done
        text = "\n".join(trial.format_plan([entry], docs, [], False, tmp_path))
        assert f"({entry.texts_done} of 8 texts are kept from an earlier run)" in text

    def test_all_done_needs_no_request(self, docs, tmp_path):
        world = World()
        world.rate("claude:a", 0.05, 1)
        run(world, "claude:a", tmp_path, docs)
        entry = trial.build_plan(specs_of("claude:a"), docs, tmp_path)[0]
        assert entry.calls == 0
        text = "\n".join(trial.format_plan([entry], docs, [], False, tmp_path))
        assert "all 8 texts are done from an earlier run, no request needed" in text
        assert "requests, about" not in text

    def test_another_piece_size_than_the_earlier_run_is_refused(self, docs, tmp_path):
        world = World()
        world.rate("claude:a", 0.05, 1)
        run(world, "claude:a", tmp_path, docs)
        entry = trial.build_plan(specs_of("claude:a"), docs, tmp_path, chunk_size=500)[0]
        assert "from an earlier run with 2000 words per request" in entry.conflict
        assert "--fresh" in entry.conflict
        assert trial.build_plan(specs_of("claude:a"), docs, tmp_path, chunk_size=500, fresh=True)[0].conflict is None

    def test_answers_to_another_prompt_are_refused_and_not_used_again(self, docs, tmp_path, monkeypatch):
        world = World()
        world.rate("claude:a", 0.05, 1)
        run(world, "claude:a", tmp_path, docs)
        assert trial.build_plan(specs_of("claude:a"), docs, tmp_path)[0].conflict is None
        monkeypatch.setattr(trial, "INPUT_FORM_VERSION", "next")
        entry = trial.build_plan(specs_of("claude:a"), docs, tmp_path)[0]
        assert "other instructions or other texts" in entry.conflict and "--fresh" in entry.conflict
        assert entry.texts_done == 0
        outcomes, lines = run(world, "claude:a", tmp_path, docs)
        assert not outcomes[0].ok and "--fresh" in outcomes[0].reason
        assert not any("kept" in ln and "text" in ln and "earlier run" in ln for ln in lines)

    def test_the_key_of_a_text_changes_with_a_word_and_with_the_tags(self, docs):
        from dataclasses import replace as changed

        from mhd_pos_benchmark.adapters.prompt_template import make_tagset
        doc = docs[0]
        key = trial.input_key(doc)
        token = changed(doc.mappable_tokens[0], form_diplomatic="other", form_modernized="other")
        tokens = [token if t is doc.mappable_tokens[0] else t for t in doc.tokens]
        assert trial.input_key(changed(doc, tokens=tokens)) != key
        assert trial.input_key(doc, make_tagset([("N", "noun"), ("V", "verb")])) != key

    def test_results_of_another_call_are_explained(self):
        e = ValueError("results/x already holds predictions for 8 document(s) of this configuration")
        assert "Add --fresh" in trial.explain_failure(specs_of("claude:a")[0], e)

    def test_fresh_says_that_nothing_is_deleted(self, docs, tmp_path):
        entries = trial.build_plan(specs_of("claude:a"), docs, tmp_path, fresh=True)
        text = "\n".join(trial.format_plan(entries, docs, [], True, tmp_path))
        assert "Nothing is deleted." in text and ".old" in text

    def test_a_local_model_alone_says_that_no_text_leaves_the_computer_not_at_all(self, docs, tmp_path):
        """Even with a local model only the test texts are used."""
        entries = trial.build_plan(specs_of("ollama:x"), docs, tmp_path)
        text = "\n".join(trial.format_plan(entries, docs, [], False, tmp_path))
        assert "Only the test texts that come with this program are used." in text

    def test_the_smallest_text_is_first(self, docs):
        sizes = [len(d.mappable_tokens) for d in docs]
        assert docs[0].id == "M033" and sizes[0] == min(sizes)
        shuffled = list(reversed(docs))
        assert shuffled[0].id != "M033"
        ordered = trial.smallest_first(shuffled)
        assert ordered[0].id == "M033" and sorted(d.id for d in ordered) == sorted(d.id for d in docs)


class TestFormatting:
    @pytest.mark.parametrize(
        "seconds, text",
        [(0, "0 s"), (44.6, "45 s"), (89, "89 s"), (90, "2 min"), (678.7, "11 min"),
         (5340, "89 min"), (5400, "1 h 30 min"), (5980, "1 h 40 min"), (7200, "2 h")],
    )
    def test_duration(self, seconds, text):
        assert trial.format_duration(seconds) == text

    def test_minutes_range(self):
        assert trial.format_minutes_range(10, 20) == "10 to 20 minutes"
        assert trial.format_minutes_range(30, 120) == "0.5 to 2 hours"
        assert trial.format_minutes_range(5, 5) == "5 minutes"

    def test_the_test_texts_are_found_from_the_source_and_a_clear_error_otherwise(self, tmp_path):
        with pytest.raises(trial.TrialError, match="benchmark/v1"):
            trial.find_test_texts(tmp_path)
        assert (trial.find_test_texts() / "gold.jsonl").is_file()


class TestFaster:
    def result(self, name, seconds, retries=0, fallback=0):
        return trial.ModelResult(
            name=name, accuracy=0.9, accuracy_without_auxiliaries=0.9, seconds=seconds,
            retries=retries, pieces="2000", verdict=trial.EQUAL, fallback_texts=fallback,
        )

    def test_half_as_long_and_no_repeat_is_named(self):
        rs = [self.result("a", 600), self.result("b", 300), self.result("c", 700)]
        assert trial.faster_model(rs, ["a", "b", "c"]) == "b"

    def test_a_little_faster_is_not_named(self):
        rs = [self.result("a", 600), self.result("b", 301)]
        assert trial.faster_model(rs, ["a", "b"]) is None

    def test_exactly_half_is_named(self):
        rs = [self.result("a", 600), self.result("b", 300)]
        assert trial.faster_model(rs, ["a", "b"]) == "b"

    def test_a_repeat_or_a_fallback_rules_it_out(self):
        assert trial.faster_model([self.result("a", 600), self.result("b", 100, retries=1)], ["a", "b"]) is None
        assert trial.faster_model([self.result("a", 600), self.result("b", 100, fallback=1)], ["a", "b"]) is None

    def test_a_model_without_a_time_is_never_named(self):
        assert trial.faster_model([self.result("a", None), self.result("b", 100)], ["a", "b"]) is None
        assert trial.faster_model([self.result("a", 600), self.result("b", None)], ["a", "b"]) is None

    def test_only_the_models_of_the_recommendation_count(self):
        rs = [self.result("a", 600), self.result("b", 590), self.result("fast-but-behind", 10)]
        assert trial.faster_model(rs, ["a", "b"]) is None

    def test_one_model_is_never_faster(self):
        assert trial.faster_model([self.result("a", 10)], ["a"]) is None

    def test_the_sentence(self, tmp_path, docs):
        world = World()
        world.rate("claude:a", 0.05, 1)
        world.rate("codex:b", 0.05, 2)
        outcomes, _ = run(world, "claude:a,codex:b", tmp_path, docs)
        ticks = {"claude:a": 600.0, "codex:b": 100.0}
        for spec in specs_of("claude:a,codex:b"):
            folder = trial.model_dir(tmp_path, spec)
            state = trial.State.load(folder)
            for rec in state.documents.values():
                rec.seconds = ticks[str(spec)] / len(docs)
            state.save()
        out, summary = result_of(specs_of("claude:a,codex:b"), docs, outcomes, tmp_path)
        assert summary["faster"] == "codex:b"
        assert "codex:b was also faster: 2 min, while the others took 10 min or more." in out


class TestOldResults:
    def test_a_result_from_30_days_ago_points_to_fresh(self):
        r = trial.ModelResult("a", 0.9, 0.9, 10.0, 0, "2000", trial.BEST, finished="2026-11-19")
        old = trial.compose_answer([r], 8, now=datetime(2026, 12, 19, tzinfo=UTC))
        assert any("from 2026-11-19, 30 days ago" in n and "--fresh" in n for n in old.notes)
        young = trial.compose_answer([r], 8, now=datetime(2026, 12, 18, tzinfo=UTC))
        assert not any("--fresh" in n for n in young.notes)

    def test_the_real_model_id_is_named_when_known(self):
        r = trial.ModelResult("claude:opus", 0.9, 0.9, 10.0, 0, "2000", trial.BEST,
                              model_ids=["claude-opus-5-5"])
        answer = trial.compose_answer([r], 8)
        assert "claude:opus ran as claude-opus-5-5." in answer.notes
        none = trial.ModelResult("claude:opus", 0.9, 0.9, 10.0, 0, "2000", trial.BEST)
        assert not any("ran as" in n for n in trial.compose_answer([none], 8).notes)


# ---------------------------------------------------------------------------
# Ctrl+C ends the programs that were started
# ---------------------------------------------------------------------------

SLEEPER = [sys.executable, "-c", "import time; time.sleep(60)"]


class TestProcessTracker:
    def test_run_returns_what_subprocess_run_returns(self):
        tracker = trial.ProcessTracker()
        done = tracker.run(
            [sys.executable, "-c", "import sys; sys.stdout.write(sys.stdin.read().upper())"],
            input="abc", capture_output=True, encoding="utf-8", timeout=30, cwd=None,
        )
        assert done.returncode == 0 and done.stdout == "ABC" and done.stderr == ""

    def test_stop_ends_a_running_program(self):
        tracker = trial.ProcessTracker()
        result: dict = {}

        def call():
            try:
                tracker.run(SLEEPER, input=None, capture_output=True, encoding="utf-8",
                            timeout=60, cwd=None)
            except BaseException as e:  # noqa: BLE001
                result["error"] = e

        thread = threading.Thread(target=call)
        thread.start()
        deadline = time.monotonic() + 20
        while not tracker._running and time.monotonic() < deadline:
            time.sleep(0.05)
        process = next(iter(tracker._running))
        assert process.poll() is None
        assert tracker.stop() == 1
        thread.join(timeout=20)
        assert not thread.is_alive()
        assert process.poll() is not None, "the program was not ended"
        assert isinstance(result["error"], trial.TrialStopped)

    def test_nothing_starts_after_stop(self):
        tracker = trial.ProcessTracker()
        tracker.stop()
        with pytest.raises(trial.TrialStopped):
            tracker.run(SLEEPER, input=None, capture_output=True, encoding="utf-8", timeout=5, cwd=None)
        assert not tracker._running

    def test_a_timeout_ends_the_program_and_raises(self):
        tracker = trial.ProcessTracker()
        with pytest.raises(subprocess.TimeoutExpired):
            tracker.run(SLEEPER, input=None, capture_output=True, encoding="utf-8", timeout=0.5, cwd=None)
        assert not tracker._running

    def test_trial_stopped_is_not_caught_by_the_retry_loops(self):
        assert not issubclass(trial.TrialStopped, Exception)


class TestInterrupt:
    def test_ctrl_c_ends_the_programs_of_another_route_and_stops_the_run(self, tmp_path, docs):
        tracker = trial.ProcessTracker()
        world = World()
        world.rate("claude:fast", 0.05, 1)
        children: list[subprocess.Popen] = []

        def slow(doc, chunk):
            # a model that waits on a started program, like a real CLI call
            tracker.run(SLEEPER, input=None, capture_output=True, encoding="utf-8", timeout=60, cwd=None)
            return tags_with_errors(doc, 0.05, 2)

        world.behaviour["codex:slow"] = slow

        def wait_for_child(name, doc_id, chunk):
            # the fast model's second text: by now the slow model has started its program
            if name == "claude:fast" and doc_id == docs[1].id:
                deadline = time.monotonic() + 20
                while not tracker._running and time.monotonic() < deadline:
                    time.sleep(0.05)
                children.extend(tracker._running)

        world.on_request = wait_for_child
        seen = []

        def report(line):
            seen.append(line)
            if line.startswith("claude:fast: text 2 of 8 done"):
                raise KeyboardInterrupt

        with pytest.raises(KeyboardInterrupt):
            run(world, "claude:fast,codex:slow", tmp_path, docs, report=report, tracker=tracker)
        assert children, "the slow model never started its program"
        deadline = time.monotonic() + 20
        while any(c.poll() is None for c in children) and time.monotonic() < deadline:
            time.sleep(0.05)
        assert all(c.poll() is not None for c in children), "a started program is still running"
        assert tracker.stopped.is_set()
        before = len(world.requests)
        time.sleep(0.5)
        assert len(world.requests) == before, "a model went on asking after Ctrl+C"

    def test_the_cli_adapter_uses_the_runner_it_is_given(self, tmp_path, monkeypatch):
        monkeypatch.setattr(
            "mhd_pos_benchmark.adapters.generic_cli.shutil.which", lambda _: "/usr/bin/fakecli"
        )
        from mhd_pos_benchmark.adapters.generic_cli import GenericCliAdapter
        from mhd_pos_benchmark.data.corpus import Document, Token

        def must_not_run(*a, **kw):
            raise AssertionError("subprocess.run was used")

        monkeypatch.setattr("mhd_pos_benchmark.adapters.generic_cli.subprocess.run", must_not_run)
        adapter = GenericCliAdapter(cli_cmd="fakecli -p", cache_dir=tmp_path, delay=0)
        calls = []

        def runner(cmd, **kw):
            calls.append((cmd, kw["input"]))
            return subprocess.CompletedProcess(cmd, 0, '["NOM"]', "")

        adapter.runner = runner
        doc = Document(id="Z1", tokens=[Token("t0", "w", "w", "NA", pos_mhdbdb="NOM")])
        assert adapter.predict(doc) == ["NOM"]
        assert len(calls) == 1 and calls[0][0][0].endswith("fakecli")

    def test_the_default_adapter_gets_the_tracker_for_cli_routes_only(self, tmp_path, monkeypatch):
        seen = {}

        class Fake:
            runner = None

        def fake_make(spec, settings, cache_dir, timeout=None, max_retries=3):
            seen["timeout"], seen["tries"] = timeout, max_retries
            return Fake()

        monkeypatch.setattr(trial, "make_adapter", fake_make)
        tracker = trial.ProcessTracker()
        spec, = specs_of("claude:opus")
        settings = trial.default_settings(spec)
        cli = trial.make_trial_adapter(spec, settings, tmp_path, tracker)
        assert cli.runner == tracker.run
        assert seen == {"timeout": 900, "tries": 2}
        api = trial.make_trial_adapter(specs_of("openai:m")[0], settings, tmp_path, tracker)
        assert api.runner is None


# ---------------------------------------------------------------------------
# Acceptance: the frozen runs of the paper
# ---------------------------------------------------------------------------


@pytest.mark.xdist_group("frozen_runs")
class TestFrozenRuns:
    STORED = ROOT / "runs" / "v2-2026-12" / "c2000"
    MODELS = ("claude:claude-fable-5-2,claude:claude-opus-5-5,antigravity:gemini-4-carbon-low,"
              "antigravity:gemini-4-neon-medium,codex:gpt-6.3-astra")

    @pytest.fixture(scope="class")
    @classmethod
    def evaluated(cls, docs):
        specs = specs_of(cls.MODELS)
        stored = []
        for spec in specs:
            folder = cls.STORED / spec.model
            stored.append(trial.load_stored(spec, cls.STORED, folder, docs, None))
        return trial.evaluate_models(docs, stored)

    def test_all_five_are_practically_equal_to_the_best(self, evaluated):
        results, _ = evaluated
        assert [r.verdict for r in results] == [trial.BEST] + [trial.EQUAL] * 4
        assert results[0].name == "antigravity:gemini-4-neon-medium"

    def test_the_largest_upper_end_is_0_98_for_opus_against_neon_medium(self, evaluated):
        results, analysis = evaluated
        uppers = {r.name: r.gap_upper_points for r in results[1:]}
        assert max(uppers.values()) == pytest.approx(0.98, abs=0.005)
        assert max(uppers, key=uppers.get) == "claude:claude-opus-5-5"
        pair = next(
            row for fam in analysis["families"] for row in fam["pairs"]
            if {row["a"], row["b"]} == {"claude:claude-opus-5-5", "antigravity:gemini-4-neon-medium"}
        )
        assert 100 * pair["sentence_ci"][1] == pytest.approx(0.98, abs=0.005)

    def test_the_time_comes_from_the_stored_metadata(self, evaluated):
        results, _ = evaluated
        by_name = {r.name: r for r in results}
        assert by_name["claude:claude-opus-5-5"].seconds == pytest.approx(678.7)
        assert by_name["antigravity:gemini-4-carbon-low"].seconds == pytest.approx(225.7)
        assert by_name["claude:claude-opus-5-5"].finished == "2026-12-18"
        assert {r.pieces for r in results} == {"2000"}

    def test_the_first_sentence_names_all_five(self, evaluated, docs):
        results, _ = evaluated
        answer = trial.compose_answer(results, len(docs))
        assert answer.headline[0].startswith("Use any of antigravity:gemini-4-neon-medium, ")
        assert len(answer.use) == 5
        assert answer.faster == "antigravity:gemini-4-carbon-low"


# ---------------------------------------------------------------------------
# Different checks of the data in the plan
# ---------------------------------------------------------------------------


class TestState:
    def test_round_trip_and_atomic_file(self, tmp_path):
        state = trial.State(tmp_path / "m" / trial.STATE_FILE, requested_chunk_size=2000)
        state.documents["M033"] = trial.DocRecord(1.5, 2000, "2026-12-19T10:00:00Z")
        state.save()
        again = trial.State.load(tmp_path / "m")
        assert again.documents["M033"] == trial.DocRecord(1.5, 2000, "2026-12-19T10:00:00Z")
        assert again.requested_chunk_size == 2000
        assert [p.name for p in (tmp_path / "m").iterdir()] == [trial.STATE_FILE]

    def test_a_missing_file_is_an_empty_state(self, tmp_path):
        assert trial.State.load(tmp_path).documents == {}

    @pytest.mark.parametrize("text", ["{", "[]", '{"documents": 3}', '{"requested_chunk_size": 1}'])
    def test_a_file_in_another_shape_is_an_error_with_advice(self, tmp_path, text):
        (tmp_path / trial.STATE_FILE).write_text(text, encoding="utf-8")
        with pytest.raises(trial.TrialError, match="--fresh"):
            trial.State.load(tmp_path)


def test_alignment_uses_the_gold_tags(docs, tmp_path):
    """A model that copies the gold tags scores 100 percent: the scoring path is the one of `compare`."""
    world = World()
    world.behaviour["claude:perfect"] = lambda doc, chunk: [t.pos_mhdbdb for t in doc.mappable_tokens]
    outcomes, _ = run(world, "claude:perfect", tmp_path, docs)
    _, summary = result_of(specs_of("claude:perfect"), docs, outcomes, tmp_path)
    assert summary["models"][0]["score"] == 1.0
    adapter = world.factory(specs_of("claude:perfect")[0], trial.default_settings(specs_of("claude:perfect")[0]),
                            trial.route_dir(tmp_path, specs_of("claude:perfect")[0]))
    assert align_document(docs[0], adapter).evaluated_tokens == len(docs[0].mappable_tokens)
