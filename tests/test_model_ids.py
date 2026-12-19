"""The real model ID from Claude's `modelUsage` goes into run_metadata.json."""

from __future__ import annotations

import json
import subprocess

import pytest

from mhd_pos_benchmark.adapters.cli_presets import extract_model_ids, get_preset
from mhd_pos_benchmark.adapters.run_metadata import record_run
from mhd_pos_benchmark.data.corpus import Document, Token


def _document(doc_id, n=2):
    tokens = [
        Token(id=f"t{i}", form_diplomatic=f"w{i}", form_modernized="", pos_hits="", pos_mhdbdb="X")
        for i in range(n)
    ]
    return Document(id=doc_id, tokens=tokens)


def _answer(model_usage="absent", n=2):
    body = {"result": json.dumps(["NOM"] * n)}
    if model_usage != "absent":
        body["modelUsage"] = model_usage
    return subprocess.CompletedProcess(args=[], returncode=0, stdout=json.dumps(body), stderr="")


@pytest.fixture
def run_with(monkeypatch, tmp_path):
    monkeypatch.setattr(
        "mhd_pos_benchmark.doctor.resolve_real_executable", lambda name: f"/fake/{name}"
    )

    def go(answers, preset="claude"):
        queue = list(answers)
        monkeypatch.setattr(
            "mhd_pos_benchmark.adapters.generic_cli.subprocess.run",
            lambda cmd, **kw: queue.pop(0),
        )
        from mhd_pos_benchmark.adapters.generic_cli import GenericCliAdapter

        adapter = GenericCliAdapter(
            preset=preset, model="opus", model_name="opus", chunk_size=50, cache_dir=tmp_path,
            delay=0,
        )
        with record_run(adapter, version_probe=lambda exe: None):
            for i in range(len(answers)):
                assert adapter.predict(_document(f"D{i}")) == ["NOM", "NOM"]
        return json.loads(adapter.run_metadata_path.read_text(encoding="utf-8"))["runs"][0]

    return go


class TestExtract:
    def test_keys_of_model_usage_sorted(self):
        out = json.dumps({"result": "[]", "modelUsage": {"b-2": {}, "a-1": {}}})
        assert extract_model_ids(out, get_preset("claude")) == ["a-1", "b-2"]

    def test_none_when_the_cli_names_no_model(self):
        assert extract_model_ids(json.dumps({"result": "[]"}), get_preset("claude")) is None
        assert extract_model_ids("not json", get_preset("claude")) is None
        assert extract_model_ids(json.dumps(["x"]), get_preset("claude")) is None

    def test_none_for_a_preset_with_raw_output(self):
        out = json.dumps({"modelUsage": {"gpt": {}}})
        assert extract_model_ids(out, get_preset("codex")) is None

    @pytest.mark.parametrize("bad", ["text", [], {}, ["a"], 3, {"": {}}])
    def test_a_modelusage_of_another_form_is_an_error(self, bad):
        with pytest.raises(ValueError):
            extract_model_ids(json.dumps({"modelUsage": bad}), get_preset("claude"))


class TestRecorded:
    def test_the_real_id_is_recorded_next_to_the_alias(self, run_with):
        run = run_with([_answer({"claude-opus-5-5": {"inputTokens": 1}})])
        assert run["model"] == "opus"
        assert run["reported_model_ids"] == ["claude-opus-5-5"]
        assert "model_ids_unreadable_calls" not in run

    def test_ids_of_all_calls_are_joined(self, run_with):
        run = run_with([
            _answer({"claude-opus-5-5": {}, "claude-haiku-5-5": {}}),
            _answer({"claude-opus-5-5": {}}),
        ])
        assert run["reported_model_ids"] == ["claude-haiku-5-5", "claude-opus-5-5"]

    def test_no_field_when_nothing_was_reported(self, run_with):
        run = run_with([_answer()])
        assert "reported_model_ids" not in run

    def test_a_modelusage_of_another_form_keeps_the_tags_and_is_counted(self, run_with):
        run = run_with([_answer("opus"), _answer({}), _answer({"claude-opus-5-5": {}})])
        assert run["reported_model_ids"] == ["claude-opus-5-5"]
        assert run["model_ids_unreadable_calls"] == 2
        assert run["counters"]["retries"] == 0
        assert run["counters"]["tokens_tagged"] == 6

    def test_a_raw_preset_records_nothing(self, run_with):
        raw = subprocess.CompletedProcess(
            args=[], returncode=0, stdout=json.dumps(["NOM", "NOM"]), stderr="",
        )
        run = run_with([raw], preset="codex")
        assert "reported_model_ids" not in run
