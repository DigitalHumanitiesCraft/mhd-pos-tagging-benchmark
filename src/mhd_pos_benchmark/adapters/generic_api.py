"""Generic API adapter — POS tagging via any OpenAI-compatible LLM API.

Works with any provider that offers an OpenAI-compatible chat completions endpoint:
  - OpenAI:  gpt-5.6, gpt-5.6-terra, gpt-5.6-luna, ...
  - Gemini:  gemini-3.1-pro-preview, gemini-3.7-flash, ...
  - Mistral: mistral-large-latest, ...
  - Groq:    openai/gpt-oss-120b, ...
  - Local:   ollama, vLLM, llama.cpp, ...

One SDK (openai), one adapter. Just needs --provider, --model, --api-key.

Model IDs move fast. The defaults below were verified on 2026-08-18; pass
--model explicitly for anything you intend to publish, so the result is tied
to a named model version rather than to whatever a default pointed at.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import time
from pathlib import Path
from typing import Any

from mhd_pos_benchmark.adapters.base import ModelAdapter
from mhd_pos_benchmark.adapters.cache import ResultCache
from mhd_pos_benchmark.adapters.run_metadata import FILE_NAME, RunRecorder, redact_url
from mhd_pos_benchmark.adapters.prompt_template import (
    DEFAULT_TAGSET,
    TagSet,
    build_chunked_prompts,
    build_tagging_prompt,
    parse_tag_response,
)
from mhd_pos_benchmark.data.corpus import INPUT_FORM_VERSION, Document

logger = logging.getLogger(__name__)

# Known providers with their base URLs and env var names for API keys.
# Users can also pass --api-base directly for unlisted providers.
PROVIDERS: dict[str, dict[str, str]] = {
    "openai": {
        "base_url": "https://api.openai.com/v1",
        "env_var": "OPENAI_API_KEY",
        "default_model": "gpt-5.6",
    },
    "gemini": {
        "base_url": "https://generativelanguage.googleapis.com/v1beta/openai/",
        "env_var": "GEMINI_API_KEY",
        "default_model": "gemini-3.1-pro-preview",
    },
    "mistral": {
        "base_url": "https://api.mistral.ai/v1",
        "env_var": "MISTRAL_API_KEY",
        "default_model": "mistral-large-latest",
    },
    "groq": {
        "base_url": "https://api.groq.com/openai/v1",
        # llama-3.3-70b-versatile was deprecated on 2026-06-17
        "env_var": "GROQ_API_KEY",
        "default_model": "openai/gpt-oss-120b",
    },
}


class GenericApiAdapter(ModelAdapter):
    """POS tagger using any OpenAI-compatible LLM API.

    Uses the openai SDK to talk to any provider. Provider presets handle
    base URLs and env var names; --api-base overrides for custom endpoints.

    Examples:
        GenericApiAdapter(provider="openai", model="gpt-5.6", api_key="sk-...")
        GenericApiAdapter(provider="gemini", model="gemini-3.1-pro-preview", api_key="AI...")
        GenericApiAdapter(provider="mistral", model="mistral-large-latest", api_key="...")
        GenericApiAdapter(api_base="http://localhost:11434/v1", model="llama3")
    """

    def __init__(
        self,
        provider: str = "openai",
        model: str | None = None,
        api_key: str | None = None,
        api_base: str | None = None,
        chunk_size: int = 200,
        cache_dir: Path | None = None,
        temperature: float = 0.0,
        max_retries: int = 3,
        split_on_mismatch: bool = False,
        tagset: TagSet | None = None,
    ) -> None:
        self._tagset = tagset or DEFAULT_TAGSET
        # Resolve provider config
        provider_config = PROVIDERS.get(provider, {})
        self._base_url = api_base or provider_config.get("base_url", "https://api.openai.com/v1")
        self._model = model or provider_config.get("default_model", "gpt-5.6")

        # Resolve API key: explicit > env var > error
        env_var = provider_config.get("env_var", "OPENAI_API_KEY")
        api_key = api_key or os.environ.get(env_var)
        if not api_key:
            # For local endpoints (ollama etc.) an API key may not be needed
            if "localhost" in self._base_url or "127.0.0.1" in self._base_url:
                api_key = "not-needed"
            else:
                raise OSError(
                    f"No API key provided. Use --api-key or set {env_var}."
                )

        try:
            from openai import OpenAI
        except ImportError:
            raise ImportError(
                "The 'openai' package is required for --adapter api. "
                "Install with: pip install mhd-pos-benchmark[api]"
            ) from None

        self._client = OpenAI(api_key=api_key, base_url=self._base_url)
        self._chunk_size = chunk_size
        self._temperature = temperature
        self._max_retries = max_retries
        # A small local model can return 19 tags for 20 words, and at
        # temperature 0 every retry gives the same answer. With this switch a
        # chunk that still fails after the retries is halved and each half is
        # sent again, down to single words. No tag is ever invented or padded.
        # It is another protocol (some words are tagged with less context), so
        # it goes into the config hash and into run_metadata.json.
        self._split_on_mismatch = split_on_mismatch
        config_hash = ResultCache.make_config_hash(
            chunk_size, self._tagset.system_prompt,
            input_form_version=INPUT_FORM_VERSION,
            user_prompt_template=(
                self._tagset.user_prompt_template
                + ("\nsplit_on_mismatch" if split_on_mismatch else "")
            ),
            temperature=temperature,
        )
        self._cache = ResultCache(self.name, cache_dir, config_hash=config_hash)
        self._provider = provider
        self._custom_base = api_base is not None
        self.recorder = RunRecorder()

    @property
    def name(self) -> str:
        return self._model

    @property
    def run_metadata_path(self) -> Path:
        return self._cache.directory / FILE_NAME

    def run_info(self) -> dict[str, Any]:
        """Static fields for run_metadata.json. Never the prompt text or the key."""
        info: dict[str, Any] = {
            "adapter": "api",
            "model": self._model,
            "route": redact_url(self._base_url) if self._custom_base else self._provider,
            "command_template": None,
            "config_hash": self._cache.config_hash,
            "chunk_size": self._chunk_size,
            "prompt_sha256": hashlib.sha256(
                self._tagset.system_prompt.encode("utf-8")
            ).hexdigest(),
            # _call_api sends the temperature and nothing else
            "decoding": {
                "temperature": self._temperature,
                "split_on_mismatch": self._split_on_mismatch,
            },
            "isolation": None,
        }
        if not self._tagset.is_default:
            info["tagset"] = {"name": self._tagset.name, "tags": list(self._tagset.tags)}
        return info

    def predict(self, document: Document) -> list[str]:
        mappable = document.mappable_tokens
        cached = self._cache.get(document.id, expected_count=len(mappable))
        if cached is not None:
            logger.info("Cache hit for %s", document.id)
            self.recorder.document(document.id, from_cache=True)
            return cached
        self.recorder.document(document.id)
        forms = [t.form_for_tagging for t in mappable]

        if not forms:
            return []

        all_tags: list[str] = []
        chunks = build_chunked_prompts(
            forms, chunk_size=self._chunk_size, tagset=self._tagset,
        )

        for chunk_idx, (start, end, prompt) in enumerate(chunks):
            logger.info(
                "Document %s: chunk %d/%d (tokens %d-%d)",
                document.id, chunk_idx + 1, len(chunks), start, end,
            )

            all_tags.extend(self._tag_span(forms[start:end], prompt))

        if len(all_tags) != len(forms):
            raise ValueError(
                f"Document {document.id}: expected {len(forms)} tags, got {len(all_tags)}"
            )

        self._cache.put(document.id, all_tags)
        return all_tags

    def _tag_span(self, forms: list[str], prompt: str | None = None) -> list[str]:
        """Tag a run of words, halving it when the model cannot keep the count."""
        if prompt is None:
            prompt = build_tagging_prompt(forms, tagset=self._tagset)
        try:
            return self._call_api(prompt, len(forms))
        except RuntimeError:
            if not self._split_on_mismatch or len(forms) < 2:
                raise
        self.recorder.chunk_splits += 1
        middle = len(forms) // 2
        logger.warning("Splitting a chunk of %d words into %d and %d",
                       len(forms), middle, len(forms) - middle)
        return self._tag_span(forms[:middle]) + self._tag_span(forms[middle:])

    def _call_api(self, prompt: str, expected_count: int) -> list[str]:
        """Call the API with retries and response validation."""
        last_error: Exception | None = None
        rec = self.recorder
        rec.chunks_total += 1
        for attempt in range(1, self._max_retries + 1):
            rec.calls_total += 1
            try:
                response = self._client.chat.completions.create(
                    model=self._model,
                    messages=[
                        {"role": "system", "content": self._tagset.system_prompt},
                        {"role": "user", "content": prompt},
                    ],
                    temperature=self._temperature,
                )

                text = response.choices[0].message.content
                if text is None:
                    raise ValueError("API response has no content (possibly filtered)")
                tags = parse_tag_response(text, expected_count, self._tagset.valid_tags)
                rec.tokens_tagged += len(tags)
                return tags

            except (json.JSONDecodeError, ValueError) as e:
                last_error = e
                logger.warning(
                    "Attempt %d/%d failed: %s", attempt, self._max_retries, e
                )
                if attempt < self._max_retries:
                    rec.retries += 1
                    time.sleep(min(2 ** attempt, 60))

            except OSError as e:
                last_error = e
                if isinstance(e, TimeoutError):
                    rec.timeouts += 1
                logger.warning(
                    "API error attempt %d/%d: %s", attempt, self._max_retries, e
                )
                if attempt < self._max_retries:
                    rec.retries += 1
                    time.sleep(min(2 ** attempt, 60))

        rec.failed_chunks += 1
        raise RuntimeError(
            f"Failed after {self._max_retries} attempts: {last_error}"
        ) from last_error
