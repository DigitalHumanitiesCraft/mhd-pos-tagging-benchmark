"""A stand-in for the openai SDK, so tests of `tag` run real adapters without a model.

The adapters under test are the real ones (cache, config hash, chunking). Only
the web call is replaced. `Provider` answers each numbered word of the prompt
with the tag its `rules[model]` gives, else `default`.
"""

from __future__ import annotations

import json
import re
import sys
import types

_NUMBERED = re.compile(r"^(\d+)\. (.*)$", re.MULTILINE)


class Provider:
    def __init__(self):
        self.rules: dict[str, dict[str, str]] = {}
        self.default = "NOM"
        self.calls: list[tuple[str, list[str]]] = []
        self.fail = None  # callable(model, forms) -> bool, raises RuntimeError when true

    def calls_for(self, model: str) -> list[list[str]]:
        return [forms for m, forms in self.calls if m == model]

    def _create(self, **kwargs):
        model = kwargs["model"]
        forms = [m[1] for m in _NUMBERED.findall(kwargs["messages"][1]["content"])]
        if self.fail is not None and self.fail(model, forms):
            raise RuntimeError("the network is gone")
        self.calls.append((model, forms))
        rules = self.rules.get(model, {})
        content = json.dumps([rules.get(f, self.default) for f in forms])
        message = types.SimpleNamespace(content=content)
        return types.SimpleNamespace(choices=[types.SimpleNamespace(message=message)])

    def install(self, monkeypatch) -> None:
        provider = self

        class FakeOpenAI:
            def __init__(self, **kwargs):
                completions = types.SimpleNamespace(create=provider._create)
                self.chat = types.SimpleNamespace(completions=completions)

        module = types.ModuleType("openai")
        module.OpenAI = FakeOpenAI
        monkeypatch.setitem(sys.modules, "openai", module)
        monkeypatch.setenv("GROQ_API_KEY", "test-key")
        monkeypatch.setenv("MISTRAL_API_KEY", "test-key")
