"""Tests for run_metadata.json: written by every model-calling evaluate run.

No real CLI or API is called: subprocess.run and the OpenAI client are faked.
"""

from __future__ import annotations

import json
import subprocess
import sys
import types
import uuid
from pathlib import Path

import pytest

from mhd_pos_benchmark.adapters.prompt_template import SYSTEM_PROMPT
from mhd_pos_benchmark.adapters.run_metadata import (
    RunMetadataError,
    detect_cli_version,
    redact,
    record_run,
)
from mhd_pos_benchmark.data.corpus import Document, Token

RUN_FIELDS = {
    "adapter", "benchmark_version", "chunk_size", "cli_version", "command_template",
    "config_hash", "counters", "decoding", "documents", "documents_from_cache",
    "error", "finished_at", "isolation", "model", "prompt_sha256", "route",
    "started_at", "status", "usage", "wall_seconds",
}
COUNTER_FIELDS = {
    "chunks_total", "calls_total", "retries", "timeouts", "failed_chunks",
    "tokens_tagged", "chunk_splits",
}


def _make_document(n_tokens: int = 3, doc_id: str | None = None) -> Document:
    tokens = [
        Token(
            id=f"t{i}",
            form_diplomatic=f"wort{i}",
            form_modernized=f"wort{i}",
            pos_hits="NA",
            pos_mhdbdb="NOM",
        )
        for i in range(n_tokens)
    ]
    return Document(id=doc_id or f"test-{uuid.uuid4().hex[:8]}", title="Test", tokens=tokens)


def _ok(n: int = 3) -> subprocess.CompletedProcess:
    return subprocess.CompletedProcess(
        args=[], returncode=0, stdout=json.dumps(["NOM"] * n), stderr="",
    )


def _install_run(monkeypatch, outcomes):
    """Fake subprocess.run: pop one outcome per call (an exception is raised)."""
    calls: list[list[str]] = []
    queue = list(outcomes)

    def fake_run(cmd, **kwargs):
        calls.append(cmd)
        outcome = queue.pop(0)
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome

    monkeypatch.setattr("mhd_pos_benchmark.adapters.generic_cli.subprocess.run", fake_run)
    monkeypatch.setattr("mhd_pos_benchmark.adapters.generic_cli.time.sleep", lambda _: None)
    return calls


def _cli_adapter(monkeypatch, tmp_path, **kwargs):
    monkeypatch.setattr(
        "mhd_pos_benchmark.adapters.generic_cli.shutil.which", lambda _: "/usr/bin/fakecli"
    )
    from mhd_pos_benchmark.adapters.generic_cli import GenericCliAdapter

    kwargs.setdefault("cli_cmd", "fakecli -p")
    return GenericCliAdapter(cache_dir=tmp_path, **kwargs)


def _probe(_executable: str) -> str | None:
    return "fakecli 1.2.3"


def _read(adapter) -> dict:
    return json.loads(adapter.run_metadata_path.read_text(encoding="utf-8"))


class TestRunMetadataCli:
    def test_successful_run_writes_all_fields(self, monkeypatch, tmp_path):
        monkeypatch.setattr(
            "mhd_pos_benchmark.adapters.generic_cli.shutil.which", lambda _: "/usr/bin/claude"
        )
        from mhd_pos_benchmark.adapters.generic_cli import GenericCliAdapter

        _install_run(monkeypatch, [subprocess.CompletedProcess(
            args=[], returncode=0, stdout=json.dumps({"result": '["NOM","NOM","NOM"]'}),
            stderr="",
        )])
        adapter = GenericCliAdapter(
            preset="claude", model="claude-test-1", model_name="claude-test-1",
            chunk_size=50, cache_dir=tmp_path,
        )
        with record_run(adapter, version_probe=_probe):
            adapter.predict(_make_document(3, "D1"))

        data = _read(adapter)
        assert data["schema_version"] == 1
        assert len(data["runs"]) == 1
        run = data["runs"][0]
        assert set(run) == RUN_FIELDS
        assert set(run["counters"]) == COUNTER_FIELDS
        assert run["adapter"] == "cli"
        assert run["model"] == "claude-test-1"
        assert run["route"] == "claude"
        assert "{model}" in run["command_template"]
        assert "--tools" in run["command_template"]
        # Neither the system prompt nor any user prompt text may leak
        assert "Valid Tags" not in run["command_template"]
        assert "wort0" not in json.dumps(run)
        assert SYSTEM_PROMPT[:60] not in json.dumps(run)
        assert run["cli_version"] == "fakecli 1.2.3"
        assert run["config_hash"] == adapter._cache.config_hash
        assert run["chunk_size"] == 50
        assert len(run["prompt_sha256"]) == 64
        assert run["decoding"] == {
            "temperature": None, "note": "not controllable through this CLI",
            "reasoning_effort": None, "reasoning_effort_source": "cli default",
        }
        assert run["isolation"] == {
            "isolate_cwd": True, "probe": "docs/isolation-probe-2026-12-18.json",
        }
        assert run["started_at"].endswith("Z") and run["finished_at"].endswith("Z")
        assert isinstance(run["wall_seconds"], float)
        assert run["documents"] == ["D1"]
        assert run["documents_from_cache"] == []
        assert run["counters"] == {
            "chunks_total": 1, "calls_total": 1, "retries": 0, "timeouts": 0,
            "failed_chunks": 0, "tokens_tagged": 3, "chunk_splits": 0,
        }
        assert run["status"] == "completed" and run["error"] is None
        # This fake answer carries no usage object.
        assert run["usage"] is None

    def test_usage_is_summed_over_every_call_that_reports_it(self, monkeypatch, tmp_path):
        monkeypatch.setattr(
            "mhd_pos_benchmark.adapters.generic_cli.shutil.which", lambda _: "/usr/bin/claude"
        )
        from mhd_pos_benchmark.adapters.generic_cli import GenericCliAdapter

        def answer(tags, inp, created, read, out, thinking):
            return subprocess.CompletedProcess(args=[], returncode=0, stderr="", stdout=json.dumps({
                "result": json.dumps(tags),
                "usage": {
                    "input_tokens": inp, "cache_creation_input_tokens": created,
                    "cache_read_input_tokens": read, "output_tokens": out,
                    "output_tokens_details": {"thinking_tokens": thinking},
                    "service_tier": "standard",
                },
            }))

        # First call returns 2 tags for 3 words and is retried: its tokens were
        # spent all the same, so they count.
        _install_run(monkeypatch, [
            answer(["NOM", "NOM"], 2, 100, 10, 40, 30),
            answer(["NOM", "NOM", "NOM"], 3, 0, 110, 50, 7),
        ])
        adapter = GenericCliAdapter(
            preset="claude", model="claude-test-1", model_name="claude-test-1",
            chunk_size=50, cache_dir=tmp_path,
        )
        with record_run(adapter, version_probe=_probe):
            adapter.predict(_make_document(3, "D1"))

        run = _read(adapter)["runs"][0]
        assert run["counters"]["calls_total"] == 2
        assert run["usage"] == {
            "input_tokens": 5, "cache_creation_input_tokens": 100,
            "cache_read_input_tokens": 120, "output_tokens": 90,
            "thinking_tokens": 37, "calls_reporting": 2,
        }

    def test_unreadable_usage_keeps_the_tags_and_is_counted(self, monkeypatch, tmp_path):
        # A usage object in another form (here: the first of two calls reports
        # prompt_tokens and completion_tokens) must not cost the answer: tags
        # kept, no retry. The second call reports usage in the expected form.
        monkeypatch.setattr(
            "mhd_pos_benchmark.adapters.generic_cli.shutil.which", lambda _: "/usr/bin/claude"
        )
        from mhd_pos_benchmark.adapters.generic_cli import GenericCliAdapter

        def answer(usage):
            return subprocess.CompletedProcess(args=[], returncode=0, stderr="", stdout=json.dumps(
                {"result": '["NOM","NOM","NOM"]', "usage": usage}
            ))

        whole = {"input_tokens": 1, "cache_creation_input_tokens": 2,
                 "cache_read_input_tokens": 3, "output_tokens": 4,
                 "output_tokens_details": {"thinking_tokens": 5}}
        calls = _install_run(monkeypatch, [
            answer({"prompt_tokens": 5, "completion_tokens": 3}),
            answer(whole),
        ])
        adapter = GenericCliAdapter(
            preset="claude", model="claude-test-1", model_name="claude-test-1",
            chunk_size=50, cache_dir=tmp_path,
        )
        with record_run(adapter, version_probe=_probe):
            assert adapter.predict(_make_document(3, "D1")) == ["NOM", "NOM", "NOM"]
            assert adapter.predict(_make_document(3, "D2")) == ["NOM", "NOM", "NOM"]

        assert len(calls) == 2
        run = _read(adapter)["runs"][0]
        assert run["status"] == "completed"
        assert run["counters"]["calls_total"] == 2
        assert run["counters"]["retries"] == 0
        assert run["counters"]["failed_chunks"] == 0
        assert run["counters"]["tokens_tagged"] == 6
        assert run["usage"] == {
            "input_tokens": 1, "cache_creation_input_tokens": 2,
            "cache_read_input_tokens": 3, "output_tokens": 4, "thinking_tokens": 5,
            "calls_reporting": 1, "calls_unreadable": 1,
        }

    @pytest.mark.parametrize("bad_stdout", [
        json.dumps(["NOM", "NOM", "NOM"]),          # a list instead of an object
        json.dumps({"result": None}),               # the key without text
        json.dumps({"result": ["NOM", "NOM", "NOM"]}),  # the key with a list
        json.dumps("NOM NOM NOM"),                  # a bare string
    ])
    def test_json_answer_in_another_form_is_retried_not_fatal(
        self, monkeypatch, tmp_path, bad_stdout
    ):
        monkeypatch.setattr(
            "mhd_pos_benchmark.adapters.generic_cli.shutil.which", lambda _: "/usr/bin/claude"
        )
        from mhd_pos_benchmark.adapters.generic_cli import GenericCliAdapter

        calls = _install_run(monkeypatch, [
            subprocess.CompletedProcess(args=[], returncode=0, stderr="", stdout=bad_stdout),
            subprocess.CompletedProcess(
                args=[], returncode=0, stderr="",
                stdout=json.dumps({"result": '["NOM","NOM","NOM"]'}),
            ),
        ])
        adapter = GenericCliAdapter(
            preset="claude", model="claude-test-1", model_name="claude-test-1",
            chunk_size=50, cache_dir=tmp_path,
        )
        with record_run(adapter, version_probe=_probe):
            assert adapter.predict(_make_document(3, "D1")) == ["NOM", "NOM", "NOM"]

        assert len(calls) == 2
        run = _read(adapter)["runs"][0]
        assert run["status"] == "completed"
        assert run["counters"]["retries"] == 1
        assert run["counters"]["failed_chunks"] == 0

    def test_usage_with_a_missing_field_is_an_error_not_a_zero(self):
        from mhd_pos_benchmark.adapters.cli_presets import extract_usage, get_preset

        preset = get_preset("claude")
        whole = {"input_tokens": 1, "cache_creation_input_tokens": 2,
                 "cache_read_input_tokens": 3, "output_tokens": 4,
                 "output_tokens_details": {"thinking_tokens": 5}}
        assert extract_usage(json.dumps({"result": "[]", "usage": whole}), preset) == {
            "input_tokens": 1, "cache_creation_input_tokens": 2,
            "cache_read_input_tokens": 3, "output_tokens": 4, "thinking_tokens": 5,
        }
        no_thinking = {k: v for k, v in whole.items() if k != "output_tokens_details"}
        with pytest.raises(ValueError, match="thinking_tokens"):
            extract_usage(json.dumps({"result": "[]", "usage": no_thinking}), preset)
        no_output = {k: v for k, v in whole.items() if k != "output_tokens"}
        with pytest.raises(ValueError, match="output_tokens"):
            extract_usage(json.dumps({"result": "[]", "usage": no_output}), preset)
        # No usage object at all, or a preset that prints raw text: nothing to report.
        assert extract_usage(json.dumps({"result": "[]"}), preset) is None
        assert extract_usage(json.dumps({"usage": whole}), get_preset("codex")) is None

    def test_file_format(self, monkeypatch, tmp_path):
        _install_run(monkeypatch, [_ok()])
        adapter = _cli_adapter(monkeypatch, tmp_path)
        with record_run(adapter, version_probe=_probe):
            adapter.predict(_make_document(3))
        raw = adapter.run_metadata_path.read_bytes()
        assert b"\r" not in raw
        text = raw.decode("utf-8")
        assert text.startswith('{\n  "runs": [')
        assert text.endswith("}\n")
        assert adapter.run_metadata_path.parent == tmp_path / adapter.name

    def test_custom_route_and_redacted_template(self, monkeypatch, tmp_path):
        _install_run(monkeypatch, [_ok()])
        adapter = _cli_adapter(
            monkeypatch, tmp_path, cli_cmd="fakecli --api-key=sk-abcdef123456 -p",
        )
        with record_run(adapter, version_probe=_probe):
            adapter.predict(_make_document(3))
        run = _read(adapter)["runs"][0]
        assert run["route"] == "custom"
        assert "sk-abcdef123456" not in json.dumps(run)
        assert "***" in run["command_template"]

    def test_retries_and_timeouts_counted(self, monkeypatch, tmp_path):
        _install_run(monkeypatch, [
            subprocess.TimeoutExpired(cmd="fakecli", timeout=1),
            subprocess.CompletedProcess(args=[], returncode=1, stdout="", stderr="boom"),
            _ok(),
        ])
        adapter = _cli_adapter(monkeypatch, tmp_path)
        with record_run(adapter, version_probe=_probe):
            adapter.predict(_make_document(3))
        counters = _read(adapter)["runs"][0]["counters"]
        assert counters == {
            "chunks_total": 1, "calls_total": 3, "retries": 2, "timeouts": 1,
            "failed_chunks": 0, "tokens_tagged": 3, "chunk_splits": 0,
        }

    def test_second_run_appends(self, monkeypatch, tmp_path):
        _install_run(monkeypatch, [_ok(), _ok()])
        adapter = _cli_adapter(monkeypatch, tmp_path)
        with record_run(adapter, version_probe=_probe):
            adapter.predict(_make_document(3, "D1"))
        first = _read(adapter)["runs"][0]

        adapter2 = _cli_adapter(monkeypatch, tmp_path)
        with record_run(adapter2, version_probe=_probe):
            adapter2.predict(_make_document(3, "D2"))
        data = _read(adapter2)
        assert len(data["runs"]) == 2
        assert data["runs"][0] == first
        assert data["runs"][1]["documents"] == ["D2"]

    @pytest.mark.parametrize(
        "content",
        ["{not json", "[]", '{"schema_version": 99, "runs": []}', '{"schema_version": 1}'],
    )
    def test_broken_existing_file_is_hard_error(self, monkeypatch, tmp_path, content):
        calls = _install_run(monkeypatch, [_ok()])
        adapter = _cli_adapter(monkeypatch, tmp_path)
        adapter.run_metadata_path.write_text(content, encoding="utf-8")
        with pytest.raises(RunMetadataError):
            with record_run(adapter, version_probe=_probe):
                adapter.predict(_make_document(3))
        # Untouched, and no model call was paid for
        assert adapter.run_metadata_path.read_text(encoding="utf-8") == content
        assert calls == []

    def test_exception_in_run_writes_failed_entry(self, monkeypatch, tmp_path):
        _install_run(monkeypatch, [
            subprocess.CompletedProcess(args=[], returncode=1, stdout="", stderr="x"),
        ] * 3)
        adapter = _cli_adapter(monkeypatch, tmp_path)
        with pytest.raises(RuntimeError):
            with record_run(adapter, version_probe=_probe):
                adapter.predict(_make_document(3, "D1"))
        run = _read(adapter)["runs"][0]
        assert run["status"] == "failed"
        assert run["error"] == "RuntimeError"
        assert run["counters"]["failed_chunks"] == 1
        assert run["counters"]["calls_total"] == 3
        assert run["counters"]["retries"] == 2
        assert run["counters"]["tokens_tagged"] == 0

    def test_cached_document_makes_no_call(self, monkeypatch, tmp_path):
        _install_run(monkeypatch, [_ok()])
        adapter = _cli_adapter(monkeypatch, tmp_path)
        doc = _make_document(3, "D1")
        adapter.predict(doc)  # fills the cache, outside any recorded run

        calls = _install_run(monkeypatch, [])
        adapter2 = _cli_adapter(monkeypatch, tmp_path)
        with record_run(adapter2, version_probe=_probe):
            adapter2.predict(doc)
        run = _read(adapter2)["runs"][0]
        assert calls == []
        assert run["documents"] == ["D1"]
        assert run["documents_from_cache"] == ["D1"]
        assert run["counters"]["calls_total"] == 0
        assert run["counters"]["chunks_total"] == 0

    def test_mixed_cached_and_fresh_documents(self, monkeypatch, tmp_path):
        _install_run(monkeypatch, [_ok()])
        adapter = _cli_adapter(monkeypatch, tmp_path)
        adapter.predict(_make_document(3, "D1"))

        _install_run(monkeypatch, [_ok()])
        adapter2 = _cli_adapter(monkeypatch, tmp_path)
        with record_run(adapter2, version_probe=_probe):
            adapter2.predict(_make_document(3, "D2"))
            adapter2.predict(_make_document(3, "D1"))
        run = _read(adapter2)["runs"][0]
        assert run["documents"] == ["D2", "D1"]
        assert run["documents_from_cache"] == ["D1"]
        assert run["counters"]["calls_total"] == 1


class TestRedact:
    @pytest.mark.parametrize("secret", [
        "sk-abcdef123456", "key=abc123XYZ", "token=abc123XYZ", "api_key=abc123XYZ",
    ])
    def test_key_like_values_removed(self, secret):
        out = redact(f"tool --flag {secret} -p")
        value = secret.split("=")[-1]
        assert value not in out
        assert "***" in out

    def test_bearer_and_authorization_removed(self):
        out = redact('curl -H "Authorization: Bearer abc.def.ghi" x')
        assert "abc.def.ghi" not in out
        assert "Bearer abc" not in redact("Bearer abc.def")

    def test_normal_template_unchanged(self):
        template = (
            'claude -p --output-format json --model {model} '
            '--tools "" --strict-mcp-config --disable-slash-commands '
            '--setting-sources ""'
        )
        assert redact(template) == template

    @pytest.mark.parametrize("command", [
        "mytool --api-key AIzaSyFAKE123 -m x",
        "mytool --token AIzaSyFAKE123",
        'mytool -H "x-api-key: AIzaSyFAKE123"',
        "mytool --client-secret AIzaSyFAKE123 run",
        "mytool --api-key 'AIzaSyFAKE123' -m x",
        'mytool --api-key "AIzaSyFAKE123" -m x',
        "mytool --api-key='AIzaSyFAKE123'",
        "mytool --credential=AIzaSyFAKE123",
        "mytool --client-credential='AIzaSyFAKE123'",
        "mytool --passwd=AIzaSyFAKE123",
        """mytool -H 'Authorization: "AIzaSyFAKE123"'""",
        """mytool -H "x-api-key: 'AIzaSyFAKE123'" """,
    ])
    def test_flag_and_header_values_removed(self, command):
        out = redact(command)
        assert "AIzaSyFAKE123" not in out
        assert out.startswith("mytool ")

    def test_every_builtin_preset_template_unchanged(self):
        from mhd_pos_benchmark.adapters.cli_presets import BUILTIN_PRESETS

        for name, preset in BUILTIN_PRESETS.items():
            assert redact(preset.command) == preset.command, name

    def test_flag_without_value_does_not_eat_the_next_flag(self):
        assert redact("tool --use-token --model x") == "tool --use-token --model x"

    def test_word_ending_in_sk_not_touched(self):
        assert redact("task-runner --mask-all") == "task-runner --mask-all"


class TestCliVersion:
    def test_first_line_trimmed(self, monkeypatch):
        monkeypatch.setattr(
            "mhd_pos_benchmark.adapters.run_metadata.subprocess.run",
            lambda *a, **kw: subprocess.CompletedProcess(
                args=[], returncode=0, stdout="  2.1.352 (Claude Code)  \nsecond\n", stderr="",
            ),
        )
        assert detect_cli_version("claude") == "2.1.352 (Claude Code)"

    def test_failure_gives_none(self, monkeypatch):
        def boom(*a, **kw):
            raise subprocess.TimeoutExpired(cmd="x", timeout=15)

        monkeypatch.setattr("mhd_pos_benchmark.adapters.run_metadata.subprocess.run", boom)
        assert detect_cli_version("claude") is None

    def test_failing_probe_does_not_abort_run(self, monkeypatch, tmp_path):
        _install_run(monkeypatch, [_ok()])
        adapter = _cli_adapter(monkeypatch, tmp_path)
        with record_run(adapter, version_probe=lambda _e: None):
            adapter.predict(_make_document(3))
        assert _read(adapter)["runs"][0]["cli_version"] is None


class TestNoModelAdapters:
    def test_passthrough_and_majority_write_nothing(self, tmp_path):
        from mhd_pos_benchmark.adapters.gold_passthrough import GoldPassthroughAdapter

        adapter = GoldPassthroughAdapter()
        with record_run(adapter):
            adapter.predict(_make_document(3))
        assert list(tmp_path.iterdir()) == []


class _FakeCompletions:
    def __init__(self, outcomes):
        self.outcomes = list(outcomes)

    def create(self, **kwargs):
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, BaseException):
            raise outcome
        message = types.SimpleNamespace(content=outcome)
        return types.SimpleNamespace(choices=[types.SimpleNamespace(message=message)])


class TestRunMetadataApi:
    def _adapter(self, monkeypatch, tmp_path, outcomes, **kwargs):
        mod = types.ModuleType("openai")
        mod.OpenAI = lambda api_key, base_url, **kwargs: types.SimpleNamespace()
        monkeypatch.setitem(sys.modules, "openai", mod)
        monkeypatch.setattr("mhd_pos_benchmark.adapters.generic_api.time.sleep", lambda _: None)
        from mhd_pos_benchmark.adapters.generic_api import GenericApiAdapter

        adapter = GenericApiAdapter(
            api_key="sk-SECRET-KEY-VALUE", model="m-1", cache_dir=tmp_path, **kwargs,
        )
        adapter._client.chat = types.SimpleNamespace(completions=_FakeCompletions(outcomes))
        return adapter

    def test_api_entry(self, monkeypatch, tmp_path):
        adapter = self._adapter(
            monkeypatch, tmp_path,
            [TimeoutError("slow"), '["NOM","NOM","NOM"]'],
            provider="mistral", temperature=0.0,
        )
        with record_run(adapter):
            adapter.predict(_make_document(3, "D1"))
        raw = adapter.run_metadata_path.read_text(encoding="utf-8")
        assert "SECRET" not in raw
        run = json.loads(raw)["runs"][0]
        assert run["adapter"] == "api"
        assert run["route"] == "mistral"
        assert run["command_template"] is None
        assert run["cli_version"] is None
        assert run["isolation"] is None
        assert run["decoding"] == {"temperature": 0.0, "split_on_mismatch": False}
        assert run["counters"] == {
            "chunks_total": 1, "calls_total": 2, "retries": 1, "timeouts": 1,
            "failed_chunks": 0, "tokens_tagged": 3, "chunk_splits": 0,
        }

    def test_split_on_mismatch_halves_a_chunk_that_keeps_failing(self, monkeypatch, tmp_path):
        """19 tags for 4 words three times, then each half answers correctly."""
        short = '["NOM","NOM","NOM"]'
        adapter = self._adapter(
            monkeypatch, tmp_path,
            [short, short, short, '["DET","NOM"]', '["VRB","ADV"]'],
            split_on_mismatch=True,
        )
        prompts: list[str] = []
        create = adapter._client.chat.completions.create

        def recording_create(**kwargs):
            prompts.append(kwargs["messages"][-1]["content"])
            return create(**kwargs)

        adapter._client.chat.completions.create = recording_create
        with record_run(adapter):
            tags = adapter.predict(_make_document(4, "D1"))
        assert tags == ["DET", "NOM", "VRB", "ADV"]
        # Each half carries its own words, renumbered from 1.
        assert "wort0" in prompts[3] and "wort1" in prompts[3] and "wort2" not in prompts[3]
        assert "wort2" in prompts[4] and "wort3" in prompts[4] and "wort0" not in prompts[4]
        run = json.loads(adapter.run_metadata_path.read_text(encoding="utf-8"))["runs"][0]
        assert run["counters"]["chunk_splits"] == 1
        assert run["counters"]["calls_total"] == 5
        assert run["counters"]["tokens_tagged"] == 4
        assert run["decoding"]["split_on_mismatch"] is True

    def test_without_the_switch_a_failing_chunk_aborts(self, monkeypatch, tmp_path):
        short = '["NOM","NOM","NOM"]'
        adapter = self._adapter(
            monkeypatch, tmp_path, [short, short, short, '["DET","NOM"]', '["VRB","ADV"]'],
        )
        with pytest.raises(RuntimeError, match="Expected 4 tags, got 3"):
            adapter.predict(_make_document(4, "D1"))

    def test_split_stops_at_a_single_word(self, monkeypatch, tmp_path):
        """A single word that cannot be tagged is an error, never a padded tag."""
        adapter = self._adapter(
            monkeypatch, tmp_path, ['["NOM","NOM"]'] * 6, split_on_mismatch=True,
        )
        with pytest.raises(RuntimeError, match="Expected 1 tags, got 2"):
            adapter.predict(_make_document(1, "D1"))

    def test_split_switch_is_part_of_the_cache_identity(self, monkeypatch, tmp_path):
        plain = self._adapter(monkeypatch, tmp_path, [])
        split = self._adapter(monkeypatch, tmp_path, [], split_on_mismatch=True)
        assert plain._cache.config_hash != split._cache.config_hash

    def test_custom_base_url_route_has_no_query_or_credentials(self, monkeypatch, tmp_path):
        adapter = self._adapter(
            monkeypatch, tmp_path, [],
            api_base="https://user:pw@example.org/v1?api_key=abc#frag",
        )
        assert adapter.run_info()["route"] == "https://example.org/v1"


def test_written_path_is_next_to_predictions(monkeypatch, tmp_path):
    _install_run(monkeypatch, [_ok()])
    adapter = _cli_adapter(monkeypatch, tmp_path)
    with record_run(adapter, version_probe=_probe):
        adapter.predict(_make_document(3))
    assert (Path(tmp_path) / adapter.name / "predictions.jsonl").exists()
    assert (Path(tmp_path) / adapter.name / "run_metadata.json").exists()
