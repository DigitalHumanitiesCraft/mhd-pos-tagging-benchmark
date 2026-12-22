"""The logic of `mhd-bench try`: which of my models tags the bundled test texts best?

The command sends the eight test texts of `benchmark/v1` to every model, scores
the answers against the tags of ReM and says in a few plain sentences which
models can be used. Nothing here prints by itself: the functions return lines or
call the `report` function they are given.

The rule behind the sentence "Use any of A, B" (measured against the best model,
a gap of one point, three classes):

- clearly behind:     the difference holds up in the statistics (`robust` of
                      stats_report.analyse) and is one point or more.
- practically equal:  the upper end of the interval of the difference is under
                      one point.
- not settled:        everything else. The texts cannot decide it, and the
                      result says so. Speed never decides.

Pieces of 200 words and more count as one setup: between 200 words and the whole
text the same model moved by 0.07 to 0.44 points (journal, 2026-12-18), less than
the gap of one point. So a model that lost count once and was asked again in
pieces of 200 is still compared, with a note. Smaller pieces (a local model gets
20 words per request) are another setup. Such a model counts as "clearly behind"
only from five points on and only if the difference holds up, otherwise it is
"other piece size, not comparable". The same holds the other way round, when
the local model has the best score.

Results live in `results/try/<route>/<model>/`: `predictions.jsonl` and
`run_metadata.json` of the adapters, and `try_state.json` of this module (time
per text, piece size per text, the piece size that was asked for, a hash of what
the model was sent), written after every text so that an interrupted run
continues where it stopped. Answers to another prompt or another version of a
text are never used again: the command says so and asks for `--fresh`.
"""

from __future__ import annotations

import hashlib
import json
import logging
import math
import os
import queue
import re
import subprocess
import tempfile
import textwrap
import threading
import time
from collections.abc import Callable, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from mhd_pos_benchmark.adapters.cache import ResultCache
from mhd_pos_benchmark.adapters.cached import CachedAdapter
from mhd_pos_benchmark.adapters.generic_cli import WrapperRefusedError
from mhd_pos_benchmark.adapters.prompt_template import DEFAULT_TAGSET, TagSet
from mhd_pos_benchmark.adapters.run_metadata import FILE_NAME as METADATA_FILE
from mhd_pos_benchmark.adapters.run_metadata import load_existing, record_run
from mhd_pos_benchmark.data.corpus import INPUT_FORM_VERSION, Document
from mhd_pos_benchmark.evaluation.comparator import align_document
from mhd_pos_benchmark.evaluation.stats_report import analyse, build_frame, correctness
from mhd_pos_benchmark.harness import CommandTooLongError, command_digest, options_text
from mhd_pos_benchmark.modelspec import (
    CLAUDE_VERSIONS,
    FALLBACK_CHUNK,
    ModelSpec,
    RunSettings,
    default_settings,
    make_adapter,
)

BENCHMARK_DIR = Path("benchmark") / "v1"
STATE_FILE = "try_state.json"
SUMMARY_FILE = "summary.json"
DEFAULT_RESULTS_DIR = Path("results") / "try"

# The rule of the recommendation, in points of accuracy.
GAP_POINTS = 1.0
GAP_OTHER_PIECES_POINTS = 5.0
OLD_AFTER_DAYS = 30
# One request may take 15 minutes. Two tries, the second one only if the first failed.
REQUEST_TIMEOUT_SECONDS = 900
ATTEMPTS = 2
# A model that is much quicker is named, but only if it is at most this share of the others.
FASTER_SHARE = 0.5
RESAMPLES = 10_000

# Minutes (low, high) for all eight texts, from the frozen runs of 2026-12-18
# (runs/v2-2026-12/c2000 and c20): rounded, measured on one machine and one
# account. An estimate for the plan, never a promise.
MINUTES = {
    "claude": (10, 20),
    "codex": (8, 15),
    "antigravity": (4, 20),
    "copilot": (10, 25),
    "openai": (3, 15),
    "gemini": (3, 15),
    "mistral": (3, 15),
    "groq": (3, 15),
    "ollama": (30, 120),
}
MINUTES_UNKNOWN = (5, 30)

# What the result says about a model.
BEST = "best score"
EQUAL = "practically equal"
BEHIND = "clearly behind"
OPEN = "not settled"
NOT_COMPARABLE = "other piece size, not comparable"

LIMITS = (
    "The 8 test texts are religious texts of the 12th and 13th century. "
    "Your own texts can behave differently.",
    "Every model ran once. A second run can score a little differently.",
    "The score changes a lot from text to text.",
    "In the test texts, merged words are already split. Real transcriptions can be harder.",
)


class TrialError(Exception):
    """Something the researcher can fix. The message says what and how."""


class TrialStopped(BaseException):
    """The run was stopped (Ctrl+C). A BaseException, so that no retry loop swallows it."""


# ---------------------------------------------------------------------------
# Test texts
# ---------------------------------------------------------------------------


def find_test_texts(start: Path | None = None) -> Path:
    """The folder `benchmark/v1`: next to the source of this program, else in the working folder."""
    candidates = [start] if start is not None else [
        Path(__file__).resolve().parents[2] / BENCHMARK_DIR,
        Path.cwd() / BENCHMARK_DIR,
    ]
    for path in candidates:
        if (path / "gold.jsonl").is_file():
            return path
    raise TrialError(
        "The test texts were not found (the folder benchmark/v1). Run this command "
        "from the folder you cloned from GitHub."
    )


def load_test_texts(path: Path | None = None) -> list[Document]:
    """The eight documents, the smallest text first: it is the first check of every model."""
    from mhd_pos_benchmark.data.gold_extract import GoldExtractError, load_gold

    try:
        documents = load_gold(find_test_texts(path))
    except GoldExtractError as e:
        raise TrialError(f"The test texts are damaged: {e}") from e
    return smallest_first(documents)


def smallest_first(documents: Sequence[Document]) -> list[Document]:
    smallest = min(documents, key=lambda d: len(d.mappable_tokens))
    return [smallest] + [d for d in documents if d is not smallest]


def words_of(document: Document) -> int:
    return len(document.mappable_tokens)


# ---------------------------------------------------------------------------
# Small text helpers
# ---------------------------------------------------------------------------


def format_duration(seconds: float) -> str:
    seconds = max(0.0, seconds)
    if seconds < 90:
        return f"{round(seconds)} s"
    minutes = round(seconds / 60)
    if minutes < 90:
        return f"{minutes} min"
    hours, rest = divmod(minutes, 60)
    return f"{hours} h {rest} min" if rest else f"{hours} h"


def format_minutes_range(low: int, high: int) -> str:
    if high <= 90:
        return f"{low} to {high} minutes" if low != high else f"{low} minutes"
    return f"{low / 60:.1f} to {high / 60:.1f} hours".replace(".0 ", " ")


def format_percent(value: float) -> str:
    return f"{100 * value:.1f}%"


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _iso(moment: datetime) -> str:
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


# ---------------------------------------------------------------------------
# Places on disk
# ---------------------------------------------------------------------------


def route_dir(results_dir: Path, spec: ModelSpec) -> Path:
    """The cache folder the adapter gets: `results/try/<route>`."""
    return results_dir / spec.route


def model_dir(results_dir: Path, spec: ModelSpec) -> Path:
    """The folder of one model: `results/try/<route>/<model>`."""
    return route_dir(results_dir, spec) / ResultCache.directory_name(spec.model)


def archive_model_dir(path: Path, now: datetime | None = None) -> Path | None:
    """Move the folder of one model aside for `--fresh`. Nothing is deleted.

    Only this folder is touched. The new name is `<model>.old-<date>`, with a
    counter if that name exists. Returns the new path, or None if there was
    nothing to move.
    """
    if not path.exists():
        return None
    stamp = (now or _utc_now()).strftime("%Y%m%d-%H%M%S")
    target = path.with_name(f"{path.name}.old-{stamp}")
    counter = 1
    while target.exists():
        counter += 1
        target = path.with_name(f"{path.name}.old-{stamp}-{counter}")
    path.rename(target)
    return target


# ---------------------------------------------------------------------------
# State per model
# ---------------------------------------------------------------------------


@dataclass
class DocRecord:
    seconds: float
    chunk_size: int
    finished_at: str
    input_key: str = ""     # see input_key()


@dataclass
class State:
    """`try_state.json`: what this module knows about the texts of one model."""

    path: Path
    requested_chunk_size: int | None = None
    documents: dict[str, DocRecord] = field(default_factory=dict)
    # SHA-256 of the canonical command of a harness (--harness), None for a built-in route.
    # Never the command itself: it may hold a key.
    command_sha256: str | None = None

    @classmethod
    def load(cls, folder: Path) -> State:
        path = folder / STATE_FILE
        state = cls(path)
        if not path.exists():
            return state
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            state.requested_chunk_size = data["requested_chunk_size"]
            digest = data.get("command_sha256")
            state.command_sha256 = digest if isinstance(digest, str) else None
            for doc_id, rec in data["documents"].items():
                state.documents[doc_id] = DocRecord(
                    float(rec["seconds"]), int(rec["chunk_size"]), str(rec["finished_at"]),
                    str(rec.get("input_key", "")),
                )
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:
            raise TrialError(
                f"The notes of an earlier run ({path}) cannot be read ({e}). "
                f"Run the command again with --fresh to start over. "
                f"Your old results are kept under a new name."
            ) from e
        return state

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        data = {
            "schema_version": 1,
            "requested_chunk_size": self.requested_chunk_size,
            "documents": {
                doc_id: {"seconds": r.seconds, "chunk_size": r.chunk_size, "finished_at": r.finished_at,
                         "input_key": r.input_key}
                for doc_id, r in self.documents.items()
            },
        }
        if self.command_sha256 is not None:
            data["command_sha256"] = self.command_sha256
        fd, tmp = tempfile.mkstemp(dir=self.path.parent, suffix=".tmp", prefix="try_state_")
        try:
            with open(fd, "w", encoding="utf-8", newline="\n") as f:
                f.write(json.dumps(data, indent=2) + "\n")
            Path(tmp).replace(self.path)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise


def input_key(document: Document, tagset: TagSet | None = None) -> str:
    """A hash of what a model is told about a text: the prompts, the tags and the words."""
    chosen = tagset or DEFAULT_TAGSET
    payload = [chosen.system_prompt, chosen.task_line, chosen.user_prompt_template,
               INPUT_FORM_VERSION, *(t.form_for_tagging for t in document.mappable_tokens)]
    return hashlib.sha256(json.dumps(payload).encode("utf-8")).hexdigest()[:12]


def outdated_reason(
    spec: ModelSpec, state: State, documents: Sequence[Document], tagset: TagSet | None = None,
) -> str | None:
    """Why the saved answers of a model cannot be used, or None if they can."""
    for doc in documents:
        record = state.documents.get(doc.id)
        if record is not None and record.input_key != input_key(doc, tagset):
            return (
                f"{spec} has results from an earlier version of this program, with other "
                f"instructions or other texts. They cannot be mixed with new ones. Add --fresh to "
                f"test the model again. The old results are kept under a new name."
            )
    return None


def finished_documents(
    results_dir: Path, spec: ModelSpec, documents: Sequence[Document],
) -> dict[str, DocRecord]:
    """The texts of this model that are done: noted in the state and still in the cache."""
    folder = model_dir(results_dir, spec)
    if not folder.exists():
        return {}
    state = State.load(folder)
    if not state.documents:
        return {}
    cache = ResultCache(spec.model, route_dir(results_dir, spec))
    return {
        doc.id: state.documents[doc.id]
        for doc in documents
        if doc.id in state.documents and cache.get(doc.id, len(doc.mappable_tokens)) is not None
    }


# ---------------------------------------------------------------------------
# Plan before the start
# ---------------------------------------------------------------------------


@dataclass
class PlanEntry:
    spec: ModelSpec
    settings: RunSettings
    texts: int
    texts_done: int
    calls: int
    minutes: tuple[int, int]
    conflict: str | None = None


def estimate_calls(documents: Sequence[Document], chunk_size: int) -> int:
    return sum(math.ceil(words_of(d) / chunk_size) for d in documents if words_of(d))


def build_plan(
    specs: Sequence[ModelSpec],
    documents: Sequence[Document],
    results_dir: Path,
    chunk_size: int | None = None,
    fresh: bool = False,
    reference_words: int | None = None,
    tagset: TagSet | None = None,
) -> list[PlanEntry]:
    """What will be asked of every model, and what is already done from an earlier run.

    The minutes in MINUTES are for the 8 test texts. `reference_words` is the
    size of that set: with it the estimate grows and shrinks with the number of
    words (`try --gold`). Without it the documents given count as the whole set.
    """
    entries = []
    for spec in specs:
        settings = default_settings(spec, chunk_size=chunk_size)
        done: dict[str, DocRecord] = {}
        conflict = None
        if not fresh:
            folder = model_dir(results_dir, spec)
            if (folder / STATE_FILE).exists():
                state = State.load(folder)
                conflict = outdated_reason(spec, state, documents, tagset)
                # Notes without a finished text are no results: a start that failed
                # (wrong program, missing key) must not bind the next try.
                saved = bool(state.documents)
                if (conflict is None and saved and spec.command is not None
                        and state.command_sha256 != command_digest(spec.command)):
                    conflict = (
                        f"{spec} has results from an earlier run with another command. Use "
                        f"the old command to continue that run, or add --fresh to test the "
                        f"model again with the new one. The old results are kept under a new name."
                    )
                earlier = state.requested_chunk_size
                if (conflict is None and saved and earlier is not None
                        and earlier != settings.chunk_size):
                    conflict = (
                        f"{spec} has results from an earlier run with {earlier} words per "
                        f"request. Leave out --chunk-size to continue that run, or add --fresh "
                        f"to start again with {settings.chunk_size}."
                    )
            if conflict is None:
                done = finished_documents(results_dir, spec, documents)
        remaining = [d for d in documents if d.id not in done]
        known = spec.route != "ollama" or spec.is_local   # a cloud model of Ollama was never timed
        low, high = MINUTES.get(spec.route, MINUTES_UNKNOWN) if known else MINUTES_UNKNOWN
        share = sum(words_of(d) for d in remaining) / max(
            1, reference_words or sum(words_of(d) for d in documents))
        entries.append(PlanEntry(
            spec=spec,
            settings=settings,
            texts=len(documents),
            texts_done=len(done),
            calls=estimate_calls(remaining, settings.chunk_size),
            minutes=(max(1, round(low * share)) if remaining else 0,
                     max(1, round(high * share)) if remaining else 0),
            conflict=conflict,
        ))
    return entries


def total_minutes(entries: Sequence[PlanEntry]) -> tuple[int, int]:
    """Different programs run at the same time, the same program one model after the other."""
    per_route: dict[str, list[int]] = {}
    for e in entries:
        low_high = per_route.setdefault(e.spec.route, [0, 0])
        low_high[0] += e.minutes[0]
        low_high[1] += e.minutes[1]
    if not per_route:
        return (0, 0)
    return (max(v[0] for v in per_route.values()), max(v[1] for v in per_route.values()))


def _by_program(models: Sequence[str]) -> list[str]:
    """One paragraph per program. A program can offer dozens of models."""
    programs: dict[str, list[str]] = {}
    for m in models:
        program, _, name = m.partition(":")
        programs.setdefault(program, []).append(
            name + (" (has its own usage limit)"
                    if program == "claude" and name == CLAUDE_VERSIONS["fable"] else ""))
    lines = []
    for program, names in programs.items():
        lines.extend(textwrap.wrap(
            f"{program}: {', '.join(names)}", width=90, initial_indent="  ",
            subsequent_indent="    ", break_long_words=False, break_on_hyphens=False,
        ))
    return lines


def format_plan(
    entries: Sequence[PlanEntry],
    documents: Sequence[Document],
    other_models: Sequence[str],
    fresh: bool,
    results_dir: Path,
    suggestions: Sequence[str] = (),
) -> list[str]:
    """The plan as lines of plain text. Printed before the one question."""
    words = sum(words_of(d) for d in documents)
    lines = [f"This test asks {len(entries)} model{'s' if len(entries) != 1 else ''} "
             f"to tag {len(documents)} test texts ({words:,} words)."]
    lines.append("")
    width = max(len(str(e.spec)) for e in entries)
    for e in entries:
        if e.texts_done == e.texts:
            what = (f"{'the text is' if e.texts == 1 else f'all {e.texts} texts are'} done from an "
                    "earlier run, no request needed")
        else:
            what = f"{e.calls} requests, about {format_minutes_range(*e.minutes)}"
            if e.texts_done:
                what += f" ({e.texts_done} of {e.texts} texts are kept from an earlier run)"
        lines.append(f"  {str(e.spec):<{width}}  {what}")
    lines.append("")
    calls = sum(e.calls for e in entries)
    low, high = total_minutes(entries)
    if calls:
        lines.append(
            f"In all: {calls} requests, about {format_minutes_range(low, high)}. "
            "Different programs run at the same time."
        )
    online = [e for e in entries if not e.spec.is_local and e.calls]
    if online:
        lines.append(
            f"Only the {len(documents)} test texts that come with this program are sent. "
            "None of your own texts are used."
        )
    else:
        lines.append("Only the test texts that come with this program are used.")
    own = {e.spec.route: e.spec.program for e in entries if e.spec.is_custom and e.calls}
    for route, program in own.items():
        lines.append(f"For {route} we cannot tell where the texts go. The program "
                     f"'{program}' decides that.")
    if fresh:
        lines.append(
            f"--fresh: earlier results of these models in {results_dir.as_posix()} are moved "
            "to a folder with .old and the date in its name. Nothing is deleted."
        )
    if other_models:
        lines.append("")
        lines.append("Other models you could name with --models, written program:model")
        lines.extend(_by_program(other_models))
    for s in suggestions:
        lines.append(f"  {s}")
    return lines


# ---------------------------------------------------------------------------
# Why a model failed, in plain words
# ---------------------------------------------------------------------------

def _words(*patterns: str) -> re.Pattern[str]:
    return re.compile("|".join(patterns))


# Checked in this order against the lower-cased text of the error. A number must stand alone,
# so that 401 is not found inside 14012.
_NAME = _words(
    r"does not know the model", r"selected model", r"unknown model", r"invalid model",
    r"model[ _]not[ _]found", r"no such model", r"not a valid model", r"may not exist",
    r"model is not available", r"cannot find model",
    r"unrecognized[ _]model", r"model is not supported",
)
_LOGIN = _words(
    r"log ?in\b", r"logged in", r"sign(ed)? in", r"unauthori[sz]ed", r"authenticat", r"\b401\b",
    r"\b403\b", r"api[ _-]?key", r"credential", r"forbidden", r"permission denied",
)
_NETWORK = _words(
    r"could not reach", r"connection", r"network", r"getaddrinfo", r"name resolution",
    r"enotfound", r"unreachable", r"offline", r"\bdns\b", r"internet",
)


def is_miscount(error: BaseException) -> bool:
    """A model that kept answering with the wrong number of tags."""
    return isinstance(error, RuntimeError) and "tags, got" in str(error)


@contextmanager
def quiet_adapters():
    """Keep the log lines of the adapters away: every failure is explained in plain words."""
    log = logging.getLogger("mhd_pos_benchmark.adapters")
    before = log.level
    log.setLevel(logging.ERROR)
    try:
        yield
    finally:
        log.setLevel(before)


def explain_failure(
    spec: ModelSpec, error: BaseException,
    waited: str = f"within {REQUEST_TIMEOUT_SECONDS // 60} minutes",
    show_output: bool = True,
) -> str:
    """One or two plain sentences: what went wrong and what to do.

    `show_output=False` is for a file. For a harness command no word of the command and
    nothing the program printed is repeated: the harness goes by the name it was given.
    """
    raw = " ".join(str(error).split())
    low = raw.lower()
    short = raw if len(raw) <= 300 else f"{raw[:80]} [...] {raw[-200:]}"
    shown = f" ({short})" if show_output else ""
    hidden = spec.is_custom and not show_output
    program = spec.route if hidden else spec.program
    if isinstance(error, CommandTooLongError):
        return f"{spec} cannot be started. " + ("The command is too long." if hidden else raw)
    if isinstance(error, WrapperRefusedError) and spec.is_custom:
        return (f"{spec} cannot be started. Windows would cut the text at its first line "
                f"break, because '{program}' starts through a wrapper file. Write the command "
                f"without {{prompt}}, so that the text is passed in another way.")
    if "already holds predictions" in low:
        if spec.is_custom:
            return (f"{spec} has results that were made with another command. Add --fresh to "
                    f"test the model again with the new command. The old results are kept "
                    f"under a new name.")
        return (f"{spec} has results from an earlier version of this program, which called the "
                f"model in another way. Add --fresh to test the model again.")
    if "no api key provided" in low and not hidden:
        return f"{spec} needs an API key. {raw.partition('provided. ')[2]}"
    if is_miscount(error):
        return (f"{spec} gave back the wrong number of tags, also when it was asked again. "
                f"Choose another model.")
    if isinstance(error, FileNotFoundError) or (
        isinstance(error, OSError) and not isinstance(error, TimeoutError)
        and ("not found on path" in low or "install" in low)
    ):
        return (f"The program '{program}' is not installed, or the computer cannot find it. "
                f"'uv run mhd-bench doctor' shows what is installed.{shown}")
    if isinstance(error, subprocess.TimeoutExpired) or "timed out" in low:
        return (f"{spec} did not answer {waited}. "
                f"Try again later, or choose another model.")
    if _NAME.search(low):
        extra = (" The command 'ollama list' shows the names you can use."
                 if spec.route == "ollama" else "")
        return (f"{spec} was not accepted: '{program}' does not know the model "
                f"'{spec.model}'. Check the spelling.{extra}")
    if spec.route == "ollama" and _LOGIN.search(low):
        return f"{spec} was refused: you are not signed in to Ollama. Type 'ollama signin' first."
    if _LOGIN.search(low):
        where = "the API key is wrong" if spec.kind == "api" else f"'{program}' is not signed in"
        fix = ("Check the key." if spec.kind == "api"
               else f"Open '{program}' once, sign in, and run this command again.")
        return f"{spec} was refused: {where}. {fix}"
    if _NETWORK.search(low):
        if spec.route == "ollama":
            return "Ollama is not running. Start the Ollama app and run this command again."
        return (f"{spec} could not be reached. Check your internet connection "
                f"and run this command again.")
    return f"{spec} failed.{shown}"


# ---------------------------------------------------------------------------
# Programs that can be stopped
# ---------------------------------------------------------------------------


class ProcessTracker:
    """Starts the programs of the CLI adapters and can end every one of them.

    `run` has the arguments and the result of `subprocess.run`, so it can be put
    in place of it (GenericCliAdapter.runner). Ctrl+C calls `stop`: every
    started program is ended, and the next call raises TrialStopped.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._running: set[subprocess.Popen] = set()
        self.stopped = threading.Event()

    def run(
        self, cmd, *, input=None, capture_output=True, encoding="utf-8", timeout=None, cwd=None,
        **_ignored,
    ) -> subprocess.CompletedProcess:
        if self.stopped.is_set():
            raise TrialStopped()
        process = subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE if input is not None else subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            encoding=encoding, errors="replace", cwd=cwd,
        )
        with self._lock:
            self._running.add(process)
        try:
            out, err = process.communicate(input=input, timeout=timeout)
        except subprocess.TimeoutExpired:
            self._end(process)
            process.communicate()
            raise
        except BaseException:
            self._end(process)
            raise
        finally:
            with self._lock:
                self._running.discard(process)
        if self.stopped.is_set():
            raise TrialStopped()
        return subprocess.CompletedProcess(cmd, process.returncode, out, err)

    @staticmethod
    def _end(process: subprocess.Popen) -> None:
        """End the program and, on Windows, everything it started."""
        if process.poll() is not None:
            return
        try:
            if os.name == "nt":
                subprocess.run(
                    ["taskkill", "/F", "/T", "/PID", str(process.pid)],
                    capture_output=True, check=False, timeout=15,
                )
            process.kill()
        except (OSError, subprocess.SubprocessError):
            pass

    def stop(self) -> int:
        """End every started program. Returns how many were still running."""
        self.stopped.set()
        with self._lock:
            running = list(self._running)
        for process in running:
            self._end(process)
        return len(running)


def make_trial_adapter(
    spec: ModelSpec, settings: RunSettings, cache_dir: Path, tracker: ProcessTracker | None = None,
    tagset: TagSet | None = None,
):
    """The adapter of the published runs: 15 minutes per request, two tries.

    `tagset` is for `try --gold` with its own tag list. None keeps the MHDBDB tags.
    """
    own_tags = {} if tagset is None else {"tagset": tagset}
    adapter = make_adapter(
        spec, settings, cache_dir, timeout=REQUEST_TIMEOUT_SECONDS, max_retries=ATTEMPTS,
        **own_tags,
    )
    if tracker is not None and spec.kind == "cli":
        adapter.runner = tracker.run
    return adapter


# ---------------------------------------------------------------------------
# Running the models
# ---------------------------------------------------------------------------


@dataclass
class ModelOutcome:
    spec: ModelSpec
    ok: bool
    reason: str | None = None
    texts_done: int = 0
    failed_text: str | None = None
    # For a file: the same reason without what the program printed (set for a harness only).
    reason_for_files: str | None = None


def for_files(failures: Sequence[ModelOutcome]) -> list[ModelOutcome]:
    """The failures as a file may hold them: nothing a harness program printed."""
    return [replace(f, reason=f.reason_for_files or f.reason) for f in failures]


AdapterFactory = Callable[[ModelSpec, RunSettings, Path], Any]


class _Worker:
    """Runs the models of one route, one after the other, and reports every text."""

    def __init__(
        self, specs: Sequence[ModelSpec], documents: Sequence[Document], results_dir: Path,
        chunk_size: int | None, factory: AdapterFactory, events: queue.Queue,
        tracker: ProcessTracker, clock: Callable[[], float], now: Callable[[], datetime],
        n_models: int, label: Callable[[Document], str] | None = None,
        tagset: TagSet | None = None,
    ) -> None:
        self.tagset = tagset
        self.n_models = n_models
        self.label = label or (lambda document: document.id)
        self.specs, self.documents, self.results_dir = specs, documents, results_dir
        self.chunk_size, self.factory, self.events = chunk_size, factory, events
        self.tracker, self.clock, self.now = tracker, clock, now
        self.outcomes: list[ModelOutcome] = []

    def say(self, text: str) -> None:
        self.events.put(text)

    def run(self) -> None:
        try:
            for spec in self.specs:
                self.outcomes.append(self._model(spec))
        except TrialStopped:
            return

    def _model(self, spec: ModelSpec) -> ModelOutcome:
        total = len(self.documents)
        settings = default_settings(spec, chunk_size=self.chunk_size)
        folder = model_dir(self.results_dir, spec)
        cache_dir = route_dir(self.results_dir, spec)
        adapters: dict[int, Any] = {}

        def adapter_for(size: int):
            if size not in adapters:
                adapters[size] = self.factory(spec, replace_chunk(settings, size), cache_dir)
            return adapters[size]

        try:
            state = State.load(folder)
            outdated = outdated_reason(spec, state, self.documents, self.tagset)
            if outdated:
                raise TrialError(outdated)
            done = finished_documents(self.results_dir, spec, self.documents)
            # Forget a text whose answer is gone. Keep the notes on texts that are not in this
            # run: with --gold a corrected word makes a new text, and it may be changed back.
            now_asked = {d.id for d in self.documents}
            state.documents = {k: r for k, r in state.documents.items()
                               if k in done or k not in now_asked}
            # The adapter first: it refuses a program that is missing and answers saved
            # with another command. The notes are written only when it exists.
            primary = adapter_for(settings.chunk_size)
            state.requested_chunk_size = settings.chunk_size
            if spec.command is not None:
                state.command_sha256 = command_digest(spec.command)
            state.save()
            count = 0
            with record_run(primary):
                for index, doc in enumerate(self.documents, 1):
                    if self.tracker.stopped.is_set():
                        raise TrialStopped()
                    if doc.id in done:
                        count += 1
                        self.say(f"{spec}: text {index} of {total} was done in an earlier run "
                                 f"({self.label(doc)}), kept.")
                        continue
                    started = self.clock()
                    size = settings.chunk_size
                    try:
                        try:
                            align_document(doc, adapter_for(size))
                        except RuntimeError as e:
                            # A local model halves its pieces by itself (split_on_mismatch).
                            if spec.is_local or not is_miscount(e) or size <= FALLBACK_CHUNK:
                                raise
                            size = FALLBACK_CHUNK
                            self.say(f"{spec}: text {index} of {total} ({self.label(doc)}): the model "
                                     f"lost count, asking again in pieces of {size} words.")
                            fallback = adapter_for(size)
                            with record_run(fallback):
                                align_document(doc, fallback)
                    except TrialStopped:
                        raise
                    except Exception as e:  # noqa: BLE001 - reported in plain words, never a traceback
                        first = index == 1
                        why = explain_failure(spec, e)
                        self.say(f"{spec}: stopped at text {index} of {total} ({self.label(doc)}). {why}"
                                 + (" The other models go on." if self.n_models > 1 else ""))
                        return ModelOutcome(
                            spec, False, why, texts_done=count,
                            failed_text="first check" if first else self.label(doc),
                            reason_for_files=explain_failure(spec, e, show_output=False),
                        )
                    seconds = self.clock() - started
                    state.documents[doc.id] = DocRecord(
                        round(seconds, 1), size, _iso(self.now()), input_key(doc, self.tagset))
                    state.save()
                    count += 1
                    self.say(f"{spec}: text {index} of {total} done ({self.label(doc)}, "
                             f"{words_of(doc):,} words, {format_duration(seconds)}).")
            self.say(f"{spec}: all {total} texts done.")
            return ModelOutcome(spec, True, texts_done=count)
        except TrialStopped:
            raise
        except TrialError as e:
            self.say(f"{spec}: {e}")
            return ModelOutcome(spec, False, str(e))
        except Exception as e:  # noqa: BLE001
            why = explain_failure(spec, e)
            self.say(f"{spec}: could not start. {why}")
            return ModelOutcome(spec, False, why,
                                reason_for_files=explain_failure(spec, e, show_output=False))
        finally:
            for adapter in adapters.values():
                close = getattr(adapter, "close", None)
                if close is not None:
                    try:
                        close()
                    except Exception:  # noqa: BLE001
                        pass


def replace_chunk(settings: RunSettings, size: int) -> RunSettings:
    return replace(settings, chunk_size=size)


def run_models(
    specs: Sequence[ModelSpec],
    documents: Sequence[Document],
    results_dir: Path,
    report: Callable[[str], None],
    *,
    chunk_size: int | None = None,
    factory: AdapterFactory | None = None,
    tracker: ProcessTracker | None = None,
    clock: Callable[[], float] = time.monotonic,
    now: Callable[[], datetime] = _utc_now,
    tagset: TagSet | None = None,
    label: Callable[[Document], str] | None = None,
) -> list[ModelOutcome]:
    """Ask every model for every text. Programs of different routes run at the same time.

    `report` gets one line per finished text and is called from this thread, so
    an exception raised in it (Ctrl+C) reaches the caller. On KeyboardInterrupt
    every started program is ended and the exception goes on.

    `tagset` (your own tag list) and `label` (how a text is named in the lines)
    are for `try --gold`. Without them nothing differs.
    """
    tracker = tracker or ProcessTracker()
    if factory is None:
        def factory(spec, settings, cache_dir):  # noqa: E306
            if tagset is None:
                return make_trial_adapter(spec, settings, cache_dir, tracker)
            return make_trial_adapter(spec, settings, cache_dir, tracker, tagset=tagset)
    events: queue.Queue = queue.Queue()
    by_route: dict[str, list[ModelSpec]] = {}
    for spec in specs:
        by_route.setdefault(spec.route, []).append(spec)
    workers = [
        _Worker(group, documents, results_dir, chunk_size, factory, events, tracker, clock, now,
                len(specs), label, tagset)
        for group in by_route.values()
    ]
    threads = [threading.Thread(target=w.run, daemon=True, name=f"try-{g}")
               for w, g in zip(workers, by_route)]
    for t in threads:
        t.start()
    try:
        while any(t.is_alive() for t in threads) or not events.empty():
            try:
                line = events.get(timeout=0.1)
            except queue.Empty:
                continue
            report(line)
    except BaseException:
        # Ctrl+C, or anything the report function raised: end the programs, then go on raising.
        tracker.stop()
        for t in threads:
            t.join(timeout=10)
        raise
    outcomes = {o.spec: o for w in workers for o in w.outcomes}
    return [outcomes[s] for s in specs if s in outcomes]


# ---------------------------------------------------------------------------
# Reading the results and the statistics
# ---------------------------------------------------------------------------


@dataclass
class StoredModel:
    spec: ModelSpec
    alignments: list
    pieces: str                 # "2000" or "200+2000"
    seconds: float | None
    retries: int
    finished: str | None        # date of the last entry, "2026-12-18"
    model_ids: list[str]
    fallback_texts: int = 0


def _metadata(folder: Path) -> dict[str, Any]:
    path = folder / METADATA_FILE
    runs = load_existing(path)["runs"] if path.exists() else []
    retries = sum(
        r.get("counters", {}).get("retries", 0) + r.get("counters", {}).get("timeouts", 0)
        + r.get("counters", {}).get("chunk_splits", 0)
        for r in runs
    )
    walls = [r.get("wall_seconds") for r in runs if r.get("status") == "completed"]
    finished = [r["finished_at"] for r in runs if r.get("finished_at")]
    ids: set[str] = set()
    for r in runs:
        ids.update(r.get("reported_model_ids") or [])
    sizes = {r["chunk_size"] for r in runs if r.get("chunk_size") and r.get("counters", {}).get("calls_total")}
    return {
        "retries": retries,
        "wall": sum(walls) if walls and all(isinstance(w, (int, float)) for w in walls) else None,
        "finished": max(finished)[:10] if finished else None,
        "ids": sorted(ids),
        "sizes": sizes,
    }


def setup_of(pieces: str) -> str:
    """Runs with the same setup are compared with each other, see the module text."""
    return "long pieces" if all(int(s) >= FALLBACK_CHUNK for s in pieces.split("+")) else pieces


def pieces_label(sizes: Sequence[int]) -> str:
    return "+".join(str(s) for s in sorted(set(sizes)))


def load_stored(
    spec: ModelSpec, cache_dir: Path, folder: Path, documents: Sequence[Document],
    state: State | None = None,
) -> StoredModel:
    """The saved answers of one model, aligned with the tags of the test texts."""
    adapter = CachedAdapter(spec.model, cache_dir)
    try:
        alignments = [align_document(doc, adapter) for doc in documents]
    except ValueError as e:
        raise TrialError(f"The saved results of {spec} are not complete: {e}") from e
    meta = _metadata(folder)
    records = [state.documents[d.id] for d in documents if d.id in state.documents] if state else []
    if records:
        sizes = [r.chunk_size for r in records]
        seconds = sum(r.seconds for r in records) if len(records) == len(documents) else meta["wall"]
        fallback = sum(1 for r in records if r.chunk_size == FALLBACK_CHUNK)
        finished = max((r.finished_at for r in records), default=None)
        finished = finished[:10] if finished else meta["finished"]
    else:
        sizes = sorted(meta["sizes"]) or [0]
        seconds, fallback, finished = meta["wall"], 0, meta["finished"]
    return StoredModel(
        spec=spec, alignments=alignments, pieces=pieces_label(sizes), seconds=seconds,
        retries=meta["retries"], finished=finished, model_ids=meta["ids"],
        fallback_texts=fallback,
    )


@dataclass
class ModelResult:
    name: str
    accuracy: float
    accuracy_without_auxiliaries: float
    seconds: float | None
    retries: int
    pieces: str
    verdict: str
    gap_points: float | None = None        # to the best model, in points
    gap_upper_points: float | None = None  # upper end of the interval of the gap
    holds: bool | None = None
    finished: str | None = None
    model_ids: list[str] = field(default_factory=list)
    fallback_texts: int = 0


def judge(
    best_setup: str, setup: str, diff: float, upper: float, robust: bool,
) -> str:
    """The class of one model against the best one. Gaps are fractions (0.01 is one point)."""
    diff_points = round(diff * 100, 6)
    upper_points = round(upper * 100, 6)
    if setup != best_setup:
        if robust and diff_points >= GAP_OTHER_PIECES_POINTS:
            return BEHIND
        return NOT_COMPARABLE
    if robust and diff_points >= GAP_POINTS:
        return BEHIND
    if upper_points < GAP_POINTS:
        return EQUAL
    return OPEN


def evaluate_models(
    documents: Sequence[Document], stored: Sequence[StoredModel], resamples: int = RESAMPLES,
) -> tuple[list[ModelResult], dict | None]:
    """Score every model, and judge the others against the best one.

    Returns the results in the order best first, and the raw output of
    `analyse` (None for a single model). One model alone gets no verdict but BEST.
    """
    frame = build_frame(documents, "raw")
    frame_plain = build_frame(documents, "va-excluded")
    runs = {str(m.spec): correctness(frame, m.alignments) for m in stored}
    plain = {str(m.spec): correctness(frame_plain, m.alignments) for m in stored}
    by_name = {str(m.spec): m for m in stored}

    def result(name: str, verdict: str) -> ModelResult:
        m = by_name[name]
        return ModelResult(
            name=name,
            accuracy=sum(runs[name]) / len(runs[name]),
            accuracy_without_auxiliaries=sum(plain[name]) / len(plain[name]),
            seconds=m.seconds, retries=m.retries, pieces=m.pieces, verdict=verdict,
            finished=m.finished, model_ids=m.model_ids, fallback_texts=m.fallback_texts,
        )

    if len(stored) == 1:
        only = str(stored[0].spec)
        return [result(only, BEST)], None

    groups = {name: setup_of(by_name[name].pieces) for name in runs}
    ranked = sorted(runs, key=lambda n: (-sum(runs[n]), n))
    best = ranked[0]
    contrasts = [(best, n) for n in ranked[1:] if groups[n] != groups[best]]
    analysis = analyse(runs, frame, groups, contrasts, n_resamples=resamples)
    pairs: dict[str, dict] = {}
    for family in analysis["families"]:
        for row in family["pairs"]:
            if row["a"] == best:
                pairs[row["b"]] = row
            elif row["b"] == best:  # cannot happen: the best run comes first. Kept as a guard.
                raise AssertionError("the best run must be the first of every pair")
    results = [result(best, BEST)]
    for name in ranked[1:]:
        row = pairs[name]
        verdict = judge(groups[best], groups[name], row["diff"], row["sentence_ci"][1], row["robust"])
        r = result(name, verdict)
        r.gap_points = round(100 * row["diff"], 2)
        r.gap_upper_points = round(100 * row["sentence_ci"][1], 2)
        r.holds = row["robust"]
        results.append(r)
    return results, analysis


# ---------------------------------------------------------------------------
# The answer in words
# ---------------------------------------------------------------------------


def _join(names: Sequence[str]) -> str:
    names = list(names)
    if len(names) <= 1:
        return "".join(names)
    return ", ".join(names[:-1]) + " and " + names[-1]


def other_pieces_sentence(results: Sequence[Any], names: Sequence[str], measure: str) -> str:
    """Why these models cannot be compared with the best one, with the sizes of both sides."""
    best = results[0]
    sizes = {r.name: r.pieces.replace("+", " and ") for r in results}
    theirs = _join([f"{n} in pieces of {sizes[n]} words" for n in names])
    return (f"{best.name} got the texts in pieces of {sizes[best.name]} words, {theirs}. "
            f"So the {measure} cannot be compared.")


@dataclass
class Answer:
    headline: list[str]         # the sentences that come first
    use: list[str]              # the models that are recommended, empty if the test cannot say
    faster: str | None
    notes: list[str]            # old results, model IDs, pieces


def faster_model(results: Sequence[ModelResult], use: Sequence[str]) -> str | None:
    """A model among `use` that took at most half as long as each of the others, with no repeat."""
    if len(use) < 2:
        return None
    by_name = {r.name: r for r in results}
    for name in use:
        me = by_name[name]
        if me.seconds is None or me.retries or me.fallback_texts:
            continue
        others = [by_name[o] for o in use if o != name]
        if all(o.seconds is not None and me.seconds <= FASTER_SHARE * o.seconds for o in others):
            return name
    return None


def compose_answer(
    results: Sequence[ModelResult], documents_count: int, other_models: Sequence[str] = (),
    now: datetime | None = None, harness_options: str = "",
) -> Answer:
    """`harness_options` are the `--harness` options of the command the researcher
    typed, so that the command named in the hint works when it is copied."""
    best = results[0]
    if len(results) == 1:
        headline = [
            f"{best.name} scored {format_percent(best.accuracy)} on the {documents_count} test texts.",
            "One model alone cannot be compared with another.",
        ]
        if other_models:
            headline.append(f"Test a second one: uv run mhd-bench try{harness_options} "
                            f"--models {best.name},{other_models[0]}")
        else:
            headline.append(f"Test a second one: uv run mhd-bench try{harness_options} --models "
                            f"{best.name},<another model>")
        use = []    # one model alone is no recommendation
        faster = None
    else:
        equal = [r.name for r in results if r.verdict == EQUAL]
        behind = [r.name for r in results if r.verdict == BEHIND]
        unsettled = [r.name for r in results if r.verdict == OPEN]
        smaller = [r.name for r in results if r.verdict == NOT_COMPARABLE]
        undecided = bool(unsettled or smaller)
        # Empty when nothing is recommended: a program that reads the summary must not see advice.
        use = [best.name] + equal if equal or not undecided else []
        if equal:
            headline = [
                f"Use any of {_join(use)}.",
                "On these texts they are practically equal: the others are less than "
                f"1 point behind {best.name}.",
            ]
        elif undecided:
            headline = [f"{best.name} scored highest ({format_percent(best.accuracy)})."]
        else:
            headline = [f"Use {best.name}.",
                        "The other models are clearly behind it on these texts."]
        if behind and (equal or undecided):
            headline.append(f"Clearly behind (1 point or more): {_join(behind)}.")
        if unsettled:
            headline.append(
                f"These texts do not settle whether {_join(unsettled)} "
                f"{'is' if len(unsettled) == 1 else 'are'} as good. "
                "To find out, test on your own texts."
            )
        if smaller:
            headline.append(other_pieces_sentence(results, smaller, "score"))
        faster = faster_model(results, use)
        if faster:
            mine = next(r for r in results if r.name == faster)
            others = [r for r in results if r.name in use and r.name != faster]
            slowest = min(o.seconds for o in others)
            headline.append(
                f"{faster} was also faster: {format_duration(mine.seconds)}, while the "
                f"others took {format_duration(slowest)} or more."
            )
    notes = result_notes(results, documents_count, now)
    return Answer(headline, use, faster, notes)


def result_notes(
    results: Sequence[Any], documents_count: int, now: datetime | None = None,
) -> list[str]:
    """Old results, model IDs and texts that were asked again in smaller pieces."""
    notes: list[str] = []
    current = now or _utc_now()
    for r in results:
        if r.finished:
            try:
                age = (current.date() - datetime.strptime(r.finished, "%Y-%m-%d").date()).days
            except ValueError:
                age = None
            if age is not None and age >= OLD_AFTER_DAYS:
                notes.append(
                    f"The result of {r.name} is from {r.finished}, {age} days ago. Models change. "
                    "Run the command again with --fresh to test it again."
                )
    for r in results:
        if r.model_ids:
            notes.append(f"{r.name} ran as {_join(r.model_ids)}.")
        if r.fallback_texts:
            notes.append(
                f"{r.name} lost count on {r.fallback_texts} of {documents_count} texts and "
                f"was asked again in pieces of {FALLBACK_CHUNK} words."
            )
    return notes


def format_table(results: Sequence[ModelResult]) -> list[str]:
    head = ("Model", "Score", "Without haben/sîn/werden", "Time", "Result")
    rows = [
        (
            r.name, format_percent(r.accuracy), format_percent(r.accuracy_without_auxiliaries),
            "unknown" if r.seconds is None else format_duration(r.seconds), r.verdict,
        )
        for r in results
    ]
    widths = [max(len(h), *(len(row[i]) for row in rows)) for i, h in enumerate(head)]
    lines = ["  ".join(h.ljust(w) for h, w in zip(head, widths)).rstrip()]
    lines.extend("  ".join(c.ljust(w) for c, w in zip(row, widths)).rstrip() for row in rows)
    return lines


def _failure_lines(failures: Sequence[ModelOutcome]) -> list[str]:
    """The reason names the model already, or the program: then the name comes first."""
    return [f"  {f.reason}" if str(f.reason).startswith(str(f.spec)) else f"  {f.spec}: {f.reason}"
            for f in failures]


def render_result(
    results: Sequence[ModelResult], answer: Answer, failures: Sequence[ModelOutcome],
    documents_count: int, summary_path: Path | None,
) -> list[str]:
    lines: list[str] = []
    lines.extend(answer.headline)
    lines.append("")
    lines.extend(format_table(results))
    lines.append("")
    lines.append("Score: the share of the words that got the same tag as in the Referenzkorpus Mittelhochdeutsch.")
    lines.append(
        "Without haben/sîn/werden: the same score with these verbs left out, "
        "because the tag of these verbs is handled differently in the reference data."
    )
    lines.append("Practically equal: the difference to the best score is under 1 point.")
    lines.append("Clearly behind: the difference is 1 point or more and holds up in the test.")
    if failures:
        lines.append("")
        lines.append("Could not be tested:")
        lines.extend(_failure_lines(failures))
    if answer.notes:
        lines.append("")
        lines.extend(answer.notes)
    lines.append("")
    lines.append("What this test can and cannot say:")
    lines.extend(f"  - {item}" for item in LIMITS)
    if summary_path is not None:
        lines.append("")
        lines.append(f"All numbers are saved in {summary_path.as_posix()}")
    return lines


def build_summary(
    results: Sequence[ModelResult], answer: Answer, failures: Sequence[ModelOutcome],
    documents: Sequence[Document], lines: Sequence[str], analysis: dict | None,
    now: datetime | None = None,
) -> dict:
    """Everything the text says, as data."""
    return {
        "schema_version": 1,
        "created_at": _iso(now or _utc_now()),
        "test_texts": {
            "folder": BENCHMARK_DIR.as_posix(),
            "documents": [d.id for d in documents],
            "words": sum(words_of(d) for d in documents),
        },
        "rule": {
            "gap_points": GAP_POINTS,
            "gap_other_pieces_points": GAP_OTHER_PIECES_POINTS,
            "classes": [EQUAL, BEHIND, OPEN, NOT_COMPARABLE],
        },
        "use": answer.use,
        "faster": answer.faster,
        "headline": answer.headline,
        "models": [
            {
                "name": r.name, "verdict": r.verdict,
                "score": r.accuracy, "score_without_auxiliaries": r.accuracy_without_auxiliaries,
                "seconds": r.seconds, "repeats": r.retries, "pieces": r.pieces,
                "gap_points": r.gap_points, "gap_upper_points": r.gap_upper_points,
                "holds_up": r.holds, "finished": r.finished, "model_ids": r.model_ids,
                "texts_in_smaller_pieces": r.fallback_texts,
            }
            for r in results
        ],
        "not_tested": [{"model": str(f.spec), "reason": f.reason} for f in failures],
        "notes": answer.notes,
        "limits": list(LIMITS),
        "text": list(lines),
        "statistics": None if analysis is None else {
            "tokens": analysis["tokens"], "sentences": analysis["sentences"],
            "documents": analysis["documents"], "resamples": analysis["n_resamples"],
            "pairs": [
                {k: row[k] for k in ("a", "b", "diff", "sentence_ci", "robust")}
                for fam in analysis["families"] for row in fam["pairs"]
            ],
        },
    }


def write_summary(path: Path, summary: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, suffix=".tmp", prefix="summary_")
    try:
        with open(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(json.dumps(summary, indent=2, ensure_ascii=False) + "\n")
        Path(tmp).replace(path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def evaluate_and_render(
    specs: Sequence[ModelSpec],
    documents: Sequence[Document],
    outcomes: Sequence[ModelOutcome],
    cache_for: Callable[[ModelSpec], tuple[Path, Path, State | None]],
    other_models: Sequence[str] = (),
    resamples: int = RESAMPLES,
    summary_path: Path | None = None,
    now: datetime | None = None,
) -> tuple[list[str], dict | None]:
    """From the finished runs to the lines of the result, and the summary data.

    `cache_for(spec)` gives (cache folder, model folder, state or None). Models
    that failed are named under "Could not be tested". Returns (lines, summary),
    the summary is None when no model finished.
    """
    failures = [o for o in outcomes if not o.ok]
    ok_specs = [o.spec for o in outcomes if o.ok]
    if not ok_specs:
        lines = ["No model could be tested."]
        lines.extend(_failure_lines(failures))
        return lines, None
    stored = []
    for spec in ok_specs:
        cache_dir, folder, state = cache_for(spec)
        stored.append(load_stored(spec, cache_dir, folder, documents, state))
    results, analysis = evaluate_models(documents, stored, resamples)
    answer = compose_answer(results, len(documents), other_models, now, options_text(ok_specs))
    lines = render_result(results, answer, failures, len(documents), summary_path)
    # The file gets its own text: no command of a harness and nothing a harness printed.
    file_answer = compose_answer(
        results, len(documents), other_models, now, options_text(ok_specs, for_file=True))
    file_failures = for_files(failures)
    file_lines = render_result(results, file_answer, file_failures, len(documents), summary_path)
    return lines, build_summary(
        results, file_answer, file_failures, documents, file_lines, analysis, now)

