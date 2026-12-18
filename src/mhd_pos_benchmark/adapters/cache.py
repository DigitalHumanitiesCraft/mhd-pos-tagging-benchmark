"""Result caching — JSONL per document+adapter+version.

Stores one JSON line per document so expensive LLM calls aren't repeated.
Cache key: (adapter_name, document_id). Cache dir: results/<adapter_name>/
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import tempfile
from pathlib import Path

logger = logging.getLogger(__name__)


class ResultCache:
    """File-based cache for adapter predictions."""

    def __init__(
        self,
        adapter_name: str,
        cache_dir: Path | None = None,
        config_hash: str | None = None,
        command_hash: str | None = None,
    ) -> None:
        self._adapter_name = adapter_name
        self._config_hash = config_hash
        # Identifies the command that produces the predictions (CLI adapter).
        # Kept apart from config_hash, which names the protocol (chunk size,
        # prompt) and is what `compare` groups runs by.
        self._command_hash = command_hash
        # Documents whose cached entry was made with another command, or with
        # an unknown one. Never loaded; the adapter decides what to do.
        self.foreign_documents: list[str] = []
        self._cache_dir = (cache_dir or Path("results")) / self.directory_name(adapter_name)
        self._cache_dir.mkdir(parents=True, exist_ok=True)
        self._cache_file = self._cache_dir / "predictions.jsonl"
        self._cache: dict[str, list[str]] = self._load()

    @staticmethod
    def directory_name(adapter_name: str) -> str:
        """Directory for a model name.

        Ollama tags carry a colon (`qwen2.5:14b`), which Windows refuses in a
        directory name. Every character Windows forbids there becomes `-`, so a
        run made on one system can be read on another. A slash stays: it has
        always meant a subdirectory (`openai/gpt-oss-120b`).
        """
        return re.sub(r'[<>:"|?*]', "-", adapter_name)

    def _load(self) -> dict[str, list[str]]:
        cache: dict[str, list[str]] = {}
        self._loaded_hashes: set[str | None] = set()
        # Raw lines of entries this cache does not load (another config or
        # command, or unreadable). _flush writes them back untouched, so a run
        # under a new config never deletes the predictions of an older one.
        self._kept_lines: list[str] = []
        if self._cache_file.exists():
            for lineno, line in enumerate(
                self._cache_file.read_text(encoding="utf-8").splitlines(), 1
            ):
                if not line.strip():
                    continue
                try:
                    entry = json.loads(line)
                except json.JSONDecodeError:
                    logger.warning(
                        "Skipping corrupt cache line %d in %s",
                        lineno, self._cache_file,
                    )
                    self._kept_lines.append(line)
                    continue
                # Skip entries from different config (chunk_size, prompt, etc.)
                if (
                    self._config_hash
                    and entry.get("config_hash")
                    and entry["config_hash"] != self._config_hash
                ):
                    self._kept_lines.append(line)
                    continue
                if self._command_hash and entry.get("command_hash") != self._command_hash:
                    self.foreign_documents.append(entry["document_id"])
                    self._kept_lines.append(line)
                    continue
                cache[entry["document_id"]] = entry["predictions"]
                self._loaded_hashes.add(entry.get("config_hash"))
        return cache

    @property
    def directory(self) -> Path:
        """Directory holding predictions.jsonl (and run_metadata.json)."""
        return self._cache_dir

    @property
    def config_hash(self) -> str | None:
        return self._config_hash

    @property
    def loaded_config_hashes(self) -> set[str | None]:
        """Config hashes of the entries actually loaded.

        More than one value means the cache mixes runs made under different
        settings (chunk size, prompt, temperature). Chunk size alone moved
        accuracy by 1.5 points in testing, so a mixed cache is not one result.
        """
        return set(self._loaded_hashes)

    def get(self, document_id: str, expected_count: int | None = None) -> list[str] | None:
        cached = self._cache.get(document_id)
        if cached is not None and expected_count is not None:
            if len(cached) != expected_count:
                logger.warning(
                    "Cache length mismatch for %s: cached %d, expected %d — ignoring",
                    document_id, len(cached), expected_count,
                )
                return None
        return cached

    def put(self, document_id: str, predictions: list[str]) -> None:
        already_cached = document_id in self._cache
        self._cache[document_id] = predictions
        if already_cached:
            # Rewrite entire file to avoid duplicate entries
            self._flush()
        else:
            entry = {"document_id": document_id, "predictions": predictions}
            if self._config_hash:
                entry["config_hash"] = self._config_hash
            if self._command_hash:
                entry["command_hash"] = self._command_hash
            line = json.dumps(entry, ensure_ascii=False)
            with open(self._cache_file, "a", encoding="utf-8") as f:
                f.write(line + "\n")

    def _flush(self) -> None:
        """Rewrite the cache file from the in-memory dict (compaction).

        Lines this cache did not load (other config or command) are written
        back first, unchanged. Writes to a temporary file first, then renames
        atomically to avoid data loss if the process crashes mid-write.
        """
        tmp_fd, tmp_path = tempfile.mkstemp(
            dir=self._cache_dir, suffix=".tmp", prefix="predictions_",
        )
        try:
            with open(tmp_fd, "w", encoding="utf-8") as f:
                for kept in self._kept_lines:
                    f.write(kept + "\n")
                for doc_id, preds in self._cache.items():
                    entry = {"document_id": doc_id, "predictions": preds}
                    if self._config_hash:
                        entry["config_hash"] = self._config_hash
                    if self._command_hash:
                        entry["command_hash"] = self._command_hash
                    f.write(json.dumps(entry, ensure_ascii=False) + "\n")
            Path(tmp_path).replace(self._cache_file)
        except BaseException:
            # Clean up temp file on failure
            Path(tmp_path).unlink(missing_ok=True)
            raise

    def has(self, document_id: str) -> bool:
        return document_id in self._cache

    @property
    def size(self) -> int:
        return len(self._cache)

    @staticmethod
    def make_config_hash(
        chunk_size: int,
        prompt_text: str,
        *,
        input_form_version: str,
        user_prompt_template: str,
        temperature: float | None = None,
    ) -> str:
        """Create a hash from configuration that affects results.

        Everything the model receives is part of it: the system prompt, the
        user prompt template, the form of each token (INPUT_FORM_VERSION) and
        the chunking. Both added parameters are required so that no caller can
        leave them out and replay predictions made on other input.
        """
        data = (
            f"chunk_size={chunk_size}\nprompt={prompt_text}"
            f"\ninput_form_version={input_form_version}"
            f"\nuser_prompt_template={user_prompt_template}"
        )
        if temperature is not None:
            data += f"\ntemperature={temperature}"
        return hashlib.sha256(data.encode()).hexdigest()[:12]
