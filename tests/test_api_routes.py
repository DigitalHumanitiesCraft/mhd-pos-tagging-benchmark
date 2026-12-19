"""API routes: ollama never reaches OpenAI, unknown providers fail, SDK errors are sorted.

The route tests use the real openai SDK with its HTTP layer replaced, so they see
what would go over the wire: address, key and timeout. Nothing leaves the machine.
"""

from __future__ import annotations

import importlib
import json
import sys
import types
from importlib.metadata import version

import pytest

from mhd_pos_benchmark.data.corpus import Document, Token

# openai 2 sends through httpx, openai 3 through httpx2. Asked by version, because
# the fixture below has to be the first to import openai.
httpx = importlib.import_module("httpx2" if int(version("openai").split(".")[0]) >= 3 else "httpx")


def _document(n=2, doc_id="D1"):
    tokens = [
        Token(id=f"t{i}", form_diplomatic=f"w{i}", form_modernized="", pos_hits="", pos_mhdbdb="X")
        for i in range(n)
    ]
    return Document(id=doc_id, tokens=tokens)


@pytest.fixture
def real_openai(monkeypatch):
    # A test double of another test must not be in the way. The original entry
    # (if any) is put back when the test ends.
    monkeypatch.delitem(sys.modules, "openai", raising=False)
    return importlib.import_module("openai")


@pytest.fixture
def wire(monkeypatch, real_openai):
    """Replace the HTTP send of the real SDK. Returns the list of requests it saw."""
    seen: list = []

    def send(self, request, **kwargs):
        seen.append(request)
        payload = {
            "id": "c1", "object": "chat.completion", "created": 0, "model": "m",
            "choices": [{
                "index": 0, "finish_reason": "stop",
                "message": {"role": "assistant", "content": '["NOM", "NOM"]'},
            }],
        }
        return httpx.Response(200, json=payload, request=request)

    monkeypatch.setattr(httpx.Client, "send", send)
    return seen


class TestOllamaRoute:
    def test_goes_to_localhost_with_the_stand_in_key(self, wire, tmp_path, monkeypatch):
        monkeypatch.setenv("OPENAI_API_KEY", "sk-REAL-OPENAI-KEY")
        from mhd_pos_benchmark.adapters.generic_api import GenericApiAdapter

        adapter = GenericApiAdapter(
            provider="ollama", model="qwen2.5:14b", chunk_size=20, cache_dir=tmp_path,
            timeout=77,
        )
        assert adapter.predict(_document()) == ["NOM", "NOM"]
        assert adapter._client.max_retries == 0  # the adapter owns the retries
        assert len(wire) == 1
        request = wire[0]
        assert request.url.host == "localhost"
        assert str(request.url) == "http://localhost:11434/v1/chat/completions"
        assert request.headers["authorization"] == "Bearer ollama"
        assert "sk-REAL" not in str(request.headers) + request.content.decode("utf-8")
        assert request.extensions["timeout"]["read"] == 77

    def test_never_asks_openai_even_without_any_key(self, wire, tmp_path, monkeypatch):
        monkeypatch.delenv("OPENAI_API_KEY", raising=False)
        from mhd_pos_benchmark.adapters.generic_api import GenericApiAdapter

        GenericApiAdapter(
            provider="ollama", model="m", cache_dir=tmp_path,
        ).predict(_document())
        assert {r.url.host for r in wire} == {"localhost"}

    def test_openai_itself_still_uses_its_own_key(self, wire, tmp_path, monkeypatch):
        monkeypatch.setenv("OPENAI_API_KEY", "sk-OWN")
        from mhd_pos_benchmark.adapters.generic_api import GenericApiAdapter

        GenericApiAdapter(provider="openai", model="m", cache_dir=tmp_path).predict(_document())
        assert wire[0].url.host == "api.openai.com"
        assert wire[0].headers["authorization"] == "Bearer sk-OWN"

    def test_needs_a_model_name(self, tmp_path):
        from mhd_pos_benchmark.adapters.generic_api import GenericApiAdapter

        with pytest.raises(ValueError, match="ollama list"):
            GenericApiAdapter(provider="ollama", cache_dir=tmp_path)


class TestUnknownProvider:
    @pytest.mark.parametrize("provider", ["", "openia", "OpenAI", "anthropic"])
    def test_is_an_error_not_a_fallback_to_openai(self, tmp_path, provider, monkeypatch):
        monkeypatch.setenv("OPENAI_API_KEY", "sk-REAL")
        from mhd_pos_benchmark.adapters.generic_api import PROVIDERS, GenericApiAdapter

        with pytest.raises(ValueError, match="Unknown API provider") as info:
            GenericApiAdapter(provider=provider, model="m", cache_dir=tmp_path)
        for known in PROVIDERS:
            assert known in str(info.value)

    def test_the_provider_list_has_ollama(self):
        from mhd_pos_benchmark.adapters.generic_api import PROVIDERS

        assert {"openai", "gemini", "mistral", "groq", "ollama"} <= set(PROVIDERS)


# --- SDK errors -------------------------------------------------------------


def _response(status):
    return httpx.Response(status, request=httpx.Request("POST", "http://x/v1/chat/completions"))


def _status_error(real_openai, cls_name, status, body=None):
    cls = getattr(real_openai, cls_name)
    return cls(f"error {status}", response=_response(status), body=body)


class _Script:
    """A chat.completions stand-in that raises or returns what a list says."""

    def __init__(self, outcomes):
        self.outcomes = list(outcomes)
        self.calls = 0

    def create(self, **kwargs):
        self.calls += 1
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, BaseException):
            raise outcome
        message = types.SimpleNamespace(content=outcome)
        return types.SimpleNamespace(choices=[types.SimpleNamespace(message=message)])


@pytest.fixture
def adapter_with(real_openai, tmp_path, monkeypatch):
    monkeypatch.setattr("mhd_pos_benchmark.adapters.generic_api.time.sleep", lambda _: None)
    from mhd_pos_benchmark.adapters.generic_api import GenericApiAdapter

    def build(outcomes, provider="gemini", **kwargs):
        adapter = GenericApiAdapter(
            provider=provider, model="m", api_key="k", cache_dir=tmp_path, **kwargs,
        )
        script = _Script(outcomes)
        adapter._client = types.SimpleNamespace(
            chat=types.SimpleNamespace(completions=script)
        )
        return adapter, script

    return build


class TestSdkErrors:
    def test_a_wrong_key_stops_at_once_with_plain_words(self, adapter_with, real_openai):
        from mhd_pos_benchmark.adapters.generic_api import ApiAccessError

        adapter, script = adapter_with(
            [_status_error(real_openai, "AuthenticationError", 401)] * 3
        )
        with pytest.raises(ApiAccessError, match="did not accept the API key"):
            adapter.predict(_document())
        assert script.calls == 1

    def test_an_unknown_model_names_ollama_list(self, adapter_with, real_openai):
        from mhd_pos_benchmark.adapters.generic_api import ApiAccessError

        adapter, script = adapter_with(
            [_status_error(real_openai, "NotFoundError", 404)], provider="ollama",
        )
        with pytest.raises(ApiAccessError, match="ollama list"):
            adapter.predict(_document())
        assert script.calls == 1

    def test_a_bad_request_is_fatal(self, adapter_with, real_openai):
        from mhd_pos_benchmark.adapters.generic_api import ApiAccessError

        adapter, script = adapter_with([_status_error(real_openai, "BadRequestError", 400)] * 3)
        with pytest.raises(ApiAccessError, match="refused the request"):
            adapter.predict(_document())
        assert script.calls == 1

    def test_used_up_quota_is_fatal_not_retried(self, adapter_with, real_openai):
        from mhd_pos_benchmark.adapters.generic_api import ApiAccessError

        error = _status_error(
            real_openai, "RateLimitError", 429, body={"code": "insufficient_quota"}
        )
        adapter, script = adapter_with([error] * 3)
        with pytest.raises(ApiAccessError, match="no credit left"):
            adapter.predict(_document())
        assert script.calls == 1

    def test_a_rate_limit_is_waited_out(self, adapter_with, real_openai):
        adapter, script = adapter_with([
            _status_error(real_openai, "RateLimitError", 429), '["NOM", "NOM"]',
        ])
        assert adapter.predict(_document()) == ["NOM", "NOM"]
        assert script.calls == 2
        assert adapter.recorder.retries == 1

    def test_a_server_error_is_retried(self, adapter_with, real_openai):
        adapter, script = adapter_with([
            _status_error(real_openai, "InternalServerError", 503), '["NOM", "NOM"]',
        ])
        assert adapter.predict(_document()) == ["NOM", "NOM"]
        assert script.calls == 2

    def test_a_timeout_is_counted_and_retried(self, adapter_with, real_openai):
        request = httpx.Request("POST", "http://x")
        adapter, script = adapter_with([
            real_openai.APITimeoutError(request=request), '["NOM", "NOM"]',
        ])
        assert adapter.predict(_document()) == ["NOM", "NOM"]
        assert adapter.recorder.timeouts == 1

    def test_no_connection_ends_with_what_to_do(self, adapter_with, real_openai):
        request = httpx.Request("POST", "http://localhost:11434/v1")
        errors = [real_openai.APIConnectionError(request=request)] * 3
        adapter, script = adapter_with(errors, provider="ollama")
        with pytest.raises(RuntimeError, match="Start the Ollama app"):
            adapter.predict(_document())
        assert script.calls == 3

    def test_no_connection_to_a_cloud_provider(self, adapter_with, real_openai):
        request = httpx.Request("POST", "https://api.mistral.ai/v1")
        adapter, _ = adapter_with(
            [real_openai.APIConnectionError(request=request)] * 3, provider="mistral",
        )
        with pytest.raises(RuntimeError, match="Check your internet connection"):
            adapter.predict(_document())

    def test_a_fatal_error_is_not_halved_by_split_on_mismatch(self, adapter_with, real_openai):
        from mhd_pos_benchmark.adapters.generic_api import ApiAccessError

        adapter, script = adapter_with(
            [_status_error(real_openai, "AuthenticationError", 401)] * 6,
            split_on_mismatch=True,
        )
        with pytest.raises(ApiAccessError):
            adapter.predict(_document(4))
        assert script.calls == 1

    def test_an_unknown_exception_passes_through(self, adapter_with):
        adapter, _ = adapter_with([KeyError("boom")])
        with pytest.raises(KeyError):
            adapter.predict(_document())

    def test_the_failed_chunk_is_counted_for_a_fatal_error(self, adapter_with, real_openai):
        from mhd_pos_benchmark.adapters.generic_api import ApiAccessError

        adapter, _ = adapter_with([_status_error(real_openai, "NotFoundError", 404)])
        with pytest.raises(ApiAccessError):
            adapter.predict(_document())
        assert adapter.recorder.failed_chunks == 1
        json.dumps(adapter.recorder.counters())


def test_default_timeout_grows_with_the_chunk(tmp_path, real_openai):
    from mhd_pos_benchmark.adapters.generic_api import GenericApiAdapter

    small = GenericApiAdapter(provider="ollama", model="m", chunk_size=20, cache_dir=tmp_path)
    large = GenericApiAdapter(provider="gemini", model="m", api_key="k", chunk_size=2000,
                              cache_dir=tmp_path)
    assert small._timeout == 300
    assert large._timeout == 1600
