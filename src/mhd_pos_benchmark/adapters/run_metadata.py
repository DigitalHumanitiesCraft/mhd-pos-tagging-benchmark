"""Run metadata: a log of how each model run was made.

Every `mhd-bench evaluate` run with a model-calling adapter (`cli`, `api`)
appends one entry to `<cache_dir>/<model>/run_metadata.json`, next to the
`predictions.jsonl` it produced. The file is a log: a resumed run is appended,
never overwritten. It records the route, command template, tool version,
config hash, decoding settings, wall time, counters and token usage (where the
CLI reports it), so a published number
can be traced to the call that produced it.

Never recorded: the prompt text (only its SHA-256) and environment variables.
A custom `--cli-cmd` is stored after `redact()`, which is a best-effort filter
for values that look like keys. It cannot recognise every form: do not put a
secret on the command line of a run whose metadata you publish.

Counters come from the adapters' real code paths (see `RunRecorder`), not from
estimates.
"""

from __future__ import annotations

import json
import logging
import re
import subprocess
import tempfile
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit, urlunsplit

logger = logging.getLogger(__name__)

SCHEMA_VERSION = 1
FILE_NAME = "run_metadata.json"
VERSION_TIMEOUT_SECONDS = 15

_REDACTED = "***"

# Order matters: the Authorization pattern consumes a Bearer token first.
# A value: quoted with either quote, or bare up to the next space or quote.
_VALUE = r"""(?:"[^"]*"|'[^']*'|[^\s"']+)"""

# Words that mark a name as holding a secret, shared by both name patterns.
_SECRET_WORDS = r"(?:key|token|secret|password|passwd|credential)"

_REDACT_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (
        re.compile(r"(?i)(authorization\s*[:=]\s*)(?:bearer\s+)?" + _VALUE),
        r"\1" + _REDACTED,
    ),
    (re.compile(r"(?i)\b(bearer\s+)[^\s\"']+"), r"\1" + _REDACTED),
    (re.compile(r"\bsk-[A-Za-z0-9_\-]{4,}"), _REDACTED),
    (
        re.compile(
            r"(?i)(\b[\w-]*" + _SECRET_WORDS + r"[\w-]*\s*[=:]\s*)" + _VALUE
        ),
        r"\1" + _REDACTED,
    ),
    # A flag followed by its value: --api-key VALUE, --token VALUE, -k is not
    # recognisable and stays. Over-redacts harmless flags such as --max-tokens.
    (
        re.compile(
            r"(?i)(--?[\w-]*" + _SECRET_WORDS + r"[\w-]*\s+)"
            r"(?!-)" + _VALUE
        ),
        r"\1" + _REDACTED,
    ),
]


class RunMetadataError(RuntimeError):
    """An existing run_metadata.json cannot be read or extended safely."""


def redact(text: str) -> str:
    """Replace values that look like keys or tokens with `***`.

    Best effort. Covers `sk-...`, a name that contains key, token, secret,
    password, passwd or credential followed by `=`, `:` or, for a flag, a
    space, with the value bare or in quotes (`key=...`, `x-api-key: ...`,
    `--api-key VALUE`), `Authorization: ...` in the same forms, and a bare
    `Bearer ...`. The built-in preset templates pass through unchanged.
    Not covered: a secret behind a name without one of these words, a quoted
    value with an escaped quote inside, and anything this list does not name.
    """
    for pattern, replacement in _REDACT_PATTERNS:
        text = pattern.sub(replacement, text)
    return text


def redact_url(url: str) -> str:
    """Drop query string, fragment and credentials from a base URL."""
    parts = urlsplit(url)
    netloc = parts.netloc.rsplit("@", 1)[-1]
    return urlunsplit((parts.scheme, netloc, parts.path, "", ""))


@dataclass
class RunRecorder:
    """Counters an adapter updates from its real call paths."""

    documents: list[str] = field(default_factory=list)
    documents_from_cache: list[str] = field(default_factory=list)
    chunks_total: int = 0
    calls_total: int = 0
    retries: int = 0
    timeouts: int = 0
    failed_chunks: int = 0
    tokens_tagged: int = 0
    # Chunks halved after a failed count (API adapter, --split-on-mismatch).
    # Each of them is also in failed_chunks: it failed as sent, and the halves
    # were tagged instead.
    chunk_splits: int = 0
    # Token counts as the CLI reports them, summed over every call that
    # reported any (also a call whose answer was then rejected and retried).
    usage: dict[str, int] = field(default_factory=dict)
    usage_calls: int = 0
    # Calls whose usage object was there but not in the expected form. Their
    # tokens are missing from the sums, so the report names them.
    usage_unreadable: int = 0
    # The real model IDs the CLI reported (Claude's `modelUsage`), over all calls.
    # The model asked for can be an alias (`opus`) that names another model
    # every few months.
    model_ids: set[str] = field(default_factory=set)
    model_ids_unreadable: int = 0

    def add_model_ids(self, ids: list[str] | None) -> None:
        if ids:
            self.model_ids.update(ids)

    def add_usage(self, usage: dict[str, int] | None) -> None:
        if usage is None:
            return
        self.usage_calls += 1
        for name, value in usage.items():
            self.usage[name] = self.usage.get(name, 0) + value

    def usage_report(self) -> dict[str, int] | None:
        """Sums plus the number of calls behind them, or None if no call reported.

        `calls_unreadable` appears only when it is not zero: the sums then
        lack those calls.
        """
        if not self.usage_calls and not self.usage_unreadable:
            return None
        report = {**self.usage, "calls_reporting": self.usage_calls}
        if self.usage_unreadable:
            report["calls_unreadable"] = self.usage_unreadable
        return report

    def document(self, doc_id: str, from_cache: bool = False) -> None:
        self.documents.append(doc_id)
        if from_cache:
            self.documents_from_cache.append(doc_id)

    def counters(self) -> dict[str, int]:
        return {
            "chunks_total": self.chunks_total,
            "calls_total": self.calls_total,
            "retries": self.retries,
            "timeouts": self.timeouts,
            "failed_chunks": self.failed_chunks,
            "tokens_tagged": self.tokens_tagged,
            "chunk_splits": self.chunk_splits,
        }


def detect_cli_version(executable: str) -> str | None:
    """First line of `<executable> --version`, or None if it cannot be read."""
    try:
        result = subprocess.run(
            [executable, "--version"],
            stdin=subprocess.DEVNULL,   # a program that waits for input must not hold us up
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            timeout=VERSION_TIMEOUT_SECONDS,
        )
    except Exception as e:  # noqa: BLE001 - a failed probe must never abort the run
        logger.debug("Could not determine CLI version of %s: %s", executable, e)
        return None
    if result.returncode != 0:
        return None
    lines = (result.stdout or "").strip().splitlines()
    return redact(lines[0].strip()) if lines and lines[0].strip() else None


def _benchmark_version() -> str | None:
    try:
        from importlib.metadata import version

        return version("mhd-pos-benchmark")
    except Exception:  # noqa: BLE001
        return None


def load_existing(path: Path) -> dict[str, Any]:
    """Load the log at `path`, or an empty log if there is none.

    A file that is not valid JSON, not an object, or carries another
    schema_version is a hard error: silently replacing it would destroy the
    record of earlier runs.
    """
    if not path.exists():
        return {"schema_version": SCHEMA_VERSION, "runs": []}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise RunMetadataError(
            f"{path} exists but is not valid JSON ({e}). Refusing to overwrite "
            f"the run log; fix or move the file."
        ) from e
    if not isinstance(data, dict) or not isinstance(data.get("runs"), list):
        raise RunMetadataError(
            f"{path} has no 'runs' list. Refusing to overwrite the run log; "
            f"fix or move the file."
        )
    if data.get("schema_version") != SCHEMA_VERSION:
        raise RunMetadataError(
            f"{path} has schema_version {data.get('schema_version')!r}, "
            f"expected {SCHEMA_VERSION}. Refusing to overwrite the run log."
        )
    return data


def _write(path: Path, data: dict[str, Any]) -> None:
    text = json.dumps(data, indent=2, ensure_ascii=False, sort_keys=True) + "\n"
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, suffix=".tmp", prefix="run_metadata_")
    try:
        with open(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
        Path(tmp).replace(path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def _utc_now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


@contextmanager
def record_run(
    adapter: object,
    *,
    version_probe: Callable[[str], str | None] = detect_cli_version,
) -> Iterator[None]:
    """Append one entry to the adapter's run_metadata.json when the block ends.

    Adapters without `run_info()` (passthrough, majority, cached) make no model
    call and write nothing. The entry is written on success and on exception
    (`status` "completed" or "failed", `error` the exception class name).
    """
    run_info = getattr(adapter, "run_info", None)
    path = getattr(adapter, "run_metadata_path", None)
    if run_info is None or path is None:
        yield
        return

    path = Path(path)
    # Fail before any model call is paid for if the existing log is unusable.
    load_existing(path)

    info: dict[str, Any] = dict(run_info())
    executable = info.pop("version_executable", None)
    cli_version = version_probe(executable) if executable else None
    recorder: RunRecorder = adapter.recorder  # type: ignore[attr-defined]

    started_at = _utc_now()
    t0 = time.monotonic()
    status = "completed"
    error: str | None = None
    try:
        yield
    except BaseException as e:
        status = "failed"
        error = type(e).__name__
        raise
    finally:
        entry = {
            "benchmark_version": _benchmark_version(),
            **info,
            "cli_version": cli_version,
            "started_at": started_at,
            "finished_at": _utc_now(),
            "wall_seconds": round(time.monotonic() - t0, 1),
            "documents": list(recorder.documents),
            "documents_from_cache": list(recorder.documents_from_cache),
            "counters": recorder.counters(),
            "usage": recorder.usage_report(),
            "status": status,
            "error": error,
        }
        # Only when a CLI reported them, so entries of other routes keep their form.
        if recorder.model_ids:
            entry["reported_model_ids"] = sorted(recorder.model_ids)
        if recorder.model_ids_unreadable:
            entry["model_ids_unreadable_calls"] = recorder.model_ids_unreadable
        data = load_existing(path)
        data["runs"].append(entry)
        _write(path, data)
