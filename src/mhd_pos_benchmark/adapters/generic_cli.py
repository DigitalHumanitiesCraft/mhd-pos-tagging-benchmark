"""Generic CLI adapter — POS tagging via any LLM CLI tool.

Supports two modes:
1. **Preset mode** (recommended): `--preset claude`, `--preset gemini`, etc.
   Each preset knows how its CLI handles system prompts, output format, and flags.
2. **Custom mode** (fallback): `--cli-cmd "my-tool --flag"` for unknown CLIs.
   System prompt is embedded in the user prompt, output parsed as raw text.

Presets are defined in cli_presets.py (built-in) and optionally overridden
via cli-profiles.yaml in the repo root.

Calls run in an empty temporary directory unless the preset opts out. Agentic
CLIs pick up project instruction files from their working directory, which
would let the tagger read the benchmark's own documentation. See the
cli_presets module docstring for the measurements behind this.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import shlex
import shutil
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any

from mhd_pos_benchmark.adapters.base import ModelAdapter
from mhd_pos_benchmark.adapters.cache import ResultCache
from mhd_pos_benchmark.adapters.cli_presets import (
    CliPreset,
    extract_model_ids,
    extract_response,
    extract_usage,
    get_preset,
)
from mhd_pos_benchmark.adapters.run_metadata import FILE_NAME, RunRecorder, redact
from mhd_pos_benchmark.adapters.prompt_template import (
    DEFAULT_TAGSET,
    SYSTEM_PROMPT,  # noqa: F401  (tests import it from here)
    TagSet,
    build_chunked_prompts,
    parse_tag_response,
)
from mhd_pos_benchmark.data.corpus import INPUT_FORM_VERSION, Document
from mhd_pos_benchmark.harness import (
    check_command,
    check_length,
    fill,
    hide_secret,
    holds_secret,
    takes_prompt_argument,
)

logger = logging.getLogger(__name__)

ISOLATION_PROBE = "docs/isolation-probe-2026-12-18.json"

REASONING_TOKEN = "{reasoning}"
# Only these characters reach the argument list. The CLI owns the list of
# valid levels and changes it, so the value is not checked against one.
_EFFORT_PATTERN = re.compile(r"[a-z0-9_-]+")


def _check_reasoning_effort(preset: CliPreset, effort: str | None) -> str | None:
    """Validate a reasoning level for this preset, or raise ValueError."""
    if effort is None:
        return None
    if not _EFFORT_PATTERN.fullmatch(effort):
        raise ValueError(
            f"Invalid --reasoning-effort {effort!r}: only lowercase letters, "
            f"digits, '_' and '-' are allowed."
        )
    if preset.name == "custom":
        raise ValueError(
            "--reasoning-effort needs --preset: a custom --cli-cmd has no known "
            "flag for it. Put the flag into the command and name the run yourself."
        )
    if not preset.reasoning_flags or REASONING_TOKEN not in shlex.split(preset.command):
        raise ValueError(
            f"Preset '{preset.name}' has no reasoning flag, so --reasoning-effort "
            f"does nothing here. For antigravity the level is part of the model ID "
            f"(--model gemini-4-neon-medium). Only presets with reasoning_flags "
            f"(codex, claude) take the flag."
        )
    return effort


def _build_combined_prompt(system_prompt: str, user_prompt: str) -> str:
    """Embed system prompt into user prompt for CLIs without system prompt support.

    Task-first structure: the immediate task comes first so agentic CLIs
    (Gemini, Codex, Copilot) execute it instead of treating the prompt
    as session setup. The system prompt follows as reference material.
    """
    return (
        f"{user_prompt}\n\n"
        f"--- REFERENCE ---\n"
        f"{system_prompt}"
    )


def _npm_shim_launcher(executable_path: str) -> list[str] | None:
    """Turn an npm .CMD/.BAT wrapper into a direct invocation of its target.

    On Windows, npm installs CLIs as batch wrappers. cmd.exe mangles a long
    multi-line argument passed through such a wrapper: measured 2026-08-18, the
    Copilot CLI received only the first line of the tagging prompt and answered
    nothing usable, while the same call through node returned correct tags.
    The same cut hits the system prompt that claude takes as a flag (133 of its
    2,317 characters arrived). A timeout also ends only the wrapper, not the
    program behind it, so every preset goes through the target directly.

    The target is a script (`node <script>`) or, for packages that ship a native
    program, an `.exe` (called as is). Returns None when the path is not an npm
    wrapper or the target cannot be found, in which case the caller keeps the
    original path.
    """
    path = Path(executable_path)
    if path.suffix.lower() not in {".cmd", ".bat"}:
        return None

    try:
        content = path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return None

    match = re.search(
        r'["\']?%~?dp0%?[\\/]?([^"\'\s%]*node_modules[^"\'\s%]*\.(?:js|exe))',
        content, re.IGNORECASE,
    )
    if not match:
        return None

    script = (path.parent / match.group(1).replace("\\", "/")).resolve()
    if not script.exists():
        return None

    if script.suffix.lower() == ".exe":
        logger.info("Bypassing npm wrapper %s, calling %s directly", path, script)
        return [str(script)]

    node = shutil.which("node")
    if not node:
        return None

    logger.info("Bypassing npm wrapper %s, calling %s directly", path, script)
    return [node, str(script)]


def _is_batch_wrapper(executable_path: str) -> bool:
    return Path(executable_path).suffix.lower() in {".cmd", ".bat"}


# Fallback preset for --cli-cmd mode (embed everything, stdin, raw output)
_CUSTOM_PRESET = CliPreset(
    name="custom",
    command="",  # filled from cli_cmd
    system_prompt="embed",
    prompt_delivery="stdin",
    response_format="raw",
)


class WrapperRefusedError(OSError):
    """An npm .cmd wrapper that cannot be bypassed would cut the instructions."""


class ForeignCacheError(ValueError):
    """The cache folder holds answers that another command or call setup made."""


def error_text(stderr: str | None, stdout: str | None) -> str:
    """What a program said when it failed: both ends of it.

    codex prints a header of several hundred characters and the reason last. Some
    programs write the reason to stdout and leave stderr empty.
    """
    text = (stderr or "").strip() or (stdout or "").strip()
    return text if len(text) <= 1000 else f"{text[:400]} [...] {text[-600:]}"


class GenericCliAdapter(ModelAdapter):
    """POS tagger using any CLI tool, configured via presets or custom command.

    Preset mode (recommended):
        GenericCliAdapter(preset="claude", model="claude-opus-5")
        GenericCliAdapter(preset="gemini", model="gemini-3.1-pro-preview")

    Custom mode (fallback):
        GenericCliAdapter(cli_cmd="my-tool --flag", model_name="my-model")

    `runner` is None for the normal call (`subprocess.run`). A caller that must be
    able to end the started programs (`mhd-bench try` on Ctrl+C) sets a function
    with the same arguments and result, see trial.ProcessTracker.
    """

    runner = None

    def __init__(
        self,
        preset: str | None = None,
        cli_cmd: str | None = None,
        model: str | None = None,
        model_name: str | None = None,
        chunk_size: int = 200,
        cache_dir: Path | None = None,
        max_retries: int = 3,
        timeout: int | None = None,
        delay: float = 1.0,
        isolate_cwd: bool | None = None,
        reasoning_effort: str | None = None,
        tagset: TagSet | None = None,
        harness: str | None = None,
    ) -> None:
        self._tagset = tagset or DEFAULT_TAGSET
        # A harness named with `--harness` (see harness.py): `cli_cmd` is its command
        # with {model}, and {prompt} where the text goes as an argument. `harness`
        # is its name, which run_info records as the route.
        self._words: list[str] | None = None
        if harness is not None and (preset or not cli_cmd):
            raise ValueError("A harness needs its command (cli_cmd) and no preset.")
        # Resolve preset or custom command
        if preset:
            self._preset = get_preset(preset)
            if self._preset is None:
                from mhd_pos_benchmark.adapters.cli_presets import list_presets

                available = ", ".join(sorted(list_presets()))
                raise ValueError(
                    f"Unknown CLI preset: '{preset}'. "
                    f"Available: {available}. "
                    f"Or use --cli-cmd for custom CLIs."
                )
            self._model = model or self._preset.default_model or "default"
            if self._preset.caveat:
                logger.warning("Preset '%s': %s", preset, self._preset.caveat)
        elif cli_cmd:
            delivery = "stdin"
            if harness is not None:
                self._words = check_command(harness, cli_cmd)
                if takes_prompt_argument(self._words):
                    delivery = "argument"
            self._preset = CliPreset(
                name=harness or "custom",
                command=cli_cmd,
                system_prompt="embed",
                prompt_delivery=delivery,
                response_format="raw",
            )
            self._model = model or model_name or f"cli-{shlex.split(cli_cmd)[0]}"
        else:
            raise ValueError("Either --preset or --cli-cmd is required")

        self._reasoning_effort = _check_reasoning_effort(self._preset, reasoning_effort)

        # model_name for display/cache (--model overrides)
        self._model_name = model_name or self._model
        self._chunk_size = chunk_size
        self._max_retries = max_retries
        # Time per call scales with chunk size: a 1364-token chunk took 363 s
        # against Claude Opus 5, which the previous fixed 300 s would have
        # killed on every attempt. 300 s stays the floor for small chunks.
        self._timeout = timeout if timeout is not None else max(300, int(chunk_size * 0.8))
        self._delay = delay
        self._isolate_cwd = (
            self._preset.isolate_cwd if isolate_cwd is None else isolate_cwd
        )
        # Empty directory the CLI is invoked from, so it finds no project files.
        # Created lazily on first call and reused for the whole run.
        self._workdir: tempfile.TemporaryDirectory[str] | None = None

        # Resolve executable
        self._executable = self._preset.executable or shlex.split(self._preset.command)[0]
        from mhd_pos_benchmark.doctor import resolve_real_executable

        resolved = resolve_real_executable(self._executable)
        if not resolved:
            shadowed = shutil.which(self._executable)
            if shadowed:
                raise OSError(
                    f"Only an editor-bundled launcher was found for "
                    f"'{self._executable}' ({shadowed}). Install the real CLI; "
                    f"the launcher prompts interactively and cannot be scripted."
                )
            raise OSError(
                f"CLI tool '{self._executable}' not found on PATH. "
                f"Install it first."
            )
        self._resolved_executable = resolved
        # An npm wrapper (.cmd) is bypassed for every preset: cmd.exe cuts a
        # multi-line argument at its first line break, and a timeout ends only
        # the wrapper. Where that cannot be done, a call that passes the
        # instructions as an argument must not run at all.
        self._launcher = _npm_shim_launcher(resolved)
        if self._launcher is None and _is_batch_wrapper(resolved):
            if self._preset.system_prompt == "flag" or self._preset.prompt_delivery == "argument":
                raise WrapperRefusedError(
                    f"'{self._executable}' starts through the npm wrapper {resolved}. "
                    f"Windows cuts the instructions at their first line break in such a "
                    f"wrapper, so the model would see only a part of them. The wrapper "
                    f"could not be bypassed (Node.js missing, or the wrapper points to a "
                    f"file that is not there). Install Node.js, or install "
                    f"{self._executable} again the way its maker describes for Windows."
                    + (" Or write the command without {prompt}, so that the text is passed "
                       "in another way." if self._words is not None else "")
                )
            logger.warning(
                "'%s' starts through the npm wrapper %s. A timeout will end only the "
                "wrapper, not the program behind it.", self._executable, resolved,
            )

        # What reaches the model: in embed mode the user prompt is wrapped
        # together with the system prompt, otherwise it is sent as is.
        user_template = self._tagset.user_prompt_template
        user_prompt_template = (
            _build_combined_prompt("", user_template)
            if self._preset.system_prompt == "embed"
            else user_template
        )
        config_hash = ResultCache.make_config_hash(
            chunk_size, self._tagset.system_prompt,
            input_form_version=INPUT_FORM_VERSION,
            user_prompt_template=user_prompt_template,
        )
        # How the CLI is called is part of the experiment: isolation flags, the
        # empty working directory and the way the system prompt is delivered
        # change what the model sees, the response format changes how its
        # answer is read. A cache made with another setup must not be replayed
        # as this run's result.
        # The {reasoning} token is left out of the hashed command, so a run
        # without a pinned level keeps the hash it had before the token existed.
        setup: dict[str, Any] = {
            "command": " ".join(
                p for p in self._preset.command.split(" ") if p != REASONING_TOKEN
            ),
            "extra_flags": list(self._preset.extra_flags),
            "isolate_cwd": self._isolate_cwd,
            "system_prompt": self._preset.system_prompt,
            "system_prompt_flag": self._preset.system_prompt_flag,
            "prompt_delivery": self._preset.prompt_delivery,
            "response_format": self._preset.response_format,
            "response_key": self._preset.response_key,
        }
        if self._reasoning_effort is not None:
            setup["reasoning_effort"] = self._reasoning_effort
        self._setup = setup
        command_hash = hashlib.sha256(
            json.dumps(setup, sort_keys=True).encode("utf-8")
        ).hexdigest()[:12]
        self._cache = ResultCache(
            self._model_name, cache_dir, config_hash=config_hash, command_hash=command_hash,
        )
        if self._cache.foreign_documents:
            n = len(self._cache.foreign_documents)
            raise ForeignCacheError(
                f"{self._cache.directory} already holds predictions for {n} document(s) "
                f"of this configuration that were made with a different or unrecorded "
                f"command or call setup (first: {self._cache.foreign_documents[0]}). "
                f"Replaying or overwriting them would mix two experiments. Run the new "
                f"experiment with 'mhd-bench evaluate --cache-dir <new directory>' and "
                f"compare the stored runs with 'compare --cache-dir ... --models ...'."
            )
        self.recorder = RunRecorder()

    @property
    def name(self) -> str:
        return self._model_name

    @property
    def run_metadata_path(self) -> Path:
        return self._cache.directory / FILE_NAME

    def _shown_command(self) -> str:
        """The command as it may be written down. Hidden except for its program if it holds a secret."""
        if self._words is not None and holds_secret(self._preset.command):
            return f"{self._words[0]} ***"
        return redact(self._preset.command)

    def _hide(self, text: str) -> str:
        """What a failing program said, without the secret words of a harness command."""
        if self._words is None:
            return text
        return hide_secret(text, self._preset.command)

    def run_info(self) -> dict[str, Any]:
        """Static fields for run_metadata.json. Never the prompt text or a key."""
        info: dict[str, Any] = {
            "adapter": "cli",
            "model": self._model_name,
            "route": self._preset.name,
            "command_template": self._shown_command(),
            "config_hash": self._cache.config_hash,
            "chunk_size": self._chunk_size,
            "prompt_sha256": hashlib.sha256(
                self._tagset.system_prompt.encode("utf-8")
            ).hexdigest(),
            "decoding": {
                "temperature": None,
                "note": "not controllable through this CLI",
                "reasoning_effort": self._reasoning_effort,
                "reasoning_effort_source": (
                    "flag" if self._reasoning_effort is not None else "cli default"
                ),
            },
            "isolation": {
                "isolate_cwd": self._isolate_cwd,
                "probe": ISOLATION_PROBE,
            },
        }
        # A harness of the researcher is never started for its version: only the
        # command they wrote is run. Its cli_version stays null.
        if self._words is None:
            info["version_executable"] = self._resolved_executable
        if not self._tagset.is_default:
            info["tagset"] = {"name": self._tagset.name, "tags": list(self._tagset.tags)}
        return info

    def _build_command(self, user_prompt: str) -> tuple[list[str], str | None]:
        """Build the subprocess command and optional stdin input.

        Returns (cmd_list, stdin_input_or_none).
        """
        preset = self._preset

        # Build the combined prompt (system + user) for embed mode
        if preset.system_prompt == "embed":
            full_prompt = _build_combined_prompt(self._tagset.system_prompt, user_prompt)
        else:
            full_prompt = user_prompt

        # A harness of the researcher: the words of its command are checked and
        # filled in one pass, so braces in the model name or the text stay as they are.
        if self._words is not None:
            in_argument = takes_prompt_argument(self._words)
            cmd = fill(self._words, self._model, full_prompt if in_argument else None)
            cmd[:1] = self._launcher or [self._resolved_executable]
            check_length(preset.name, cmd)
            return cmd, None if in_argument else full_prompt

        # Split first, substitute after: model names may contain spaces
        # (e.g. Antigravity's "Gemini 3.1 Pro (High)") and must stay one argument.
        # {reasoning} stands for the reasoning flags, or for nothing when no
        # level is pinned, so that it can sit before a trailing `-`.
        reasoning_argv = [
            flag.replace("{effort}", self._reasoning_effort)
            for flag in preset.reasoning_flags
        ] if self._reasoning_effort is not None else []
        cmd: list[str] = []
        for part in shlex.split(preset.command):
            if part == REASONING_TOKEN:
                cmd.extend(reasoning_argv)
            else:
                cmd.append(part.replace("{model}", self._model))

        # Resolve executable path. An npm batch wrapper is bypassed for every
        # preset (see __init__), because it truncates multi-line arguments.
        cmd[:1] = self._launcher or [self._resolved_executable]

        # Add system prompt flag if separate
        if preset.system_prompt == "flag" and preset.system_prompt_flag:
            cmd.extend([preset.system_prompt_flag, self._tagset.system_prompt])

        # Add extra flags
        cmd.extend(preset.extra_flags)

        # Prompt delivery: stdin or appended as argument
        if preset.prompt_delivery == "argument":
            cmd.append(full_prompt)
            stdin = None
        else:
            stdin = full_prompt

        return cmd, stdin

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

        for chunk_idx, (start, end, user_prompt) in enumerate(chunks):
            expected_count = end - start
            logger.info(
                "Document %s: chunk %d/%d (tokens %d-%d)",
                document.id, chunk_idx + 1, len(chunks), start, end,
            )

            tags = self._call_cli(user_prompt, expected_count)
            all_tags.extend(tags)

            if chunk_idx < len(chunks) - 1:
                time.sleep(self._delay)

        if len(all_tags) != len(forms):
            raise ValueError(
                f"Document {document.id}: expected {len(forms)} tags, got {len(all_tags)}"
            )

        self._cache.put(document.id, all_tags)
        return all_tags

    def _get_workdir(self) -> str | None:
        """Return the working directory for the subprocess, or None for the current one."""
        if not self._isolate_cwd:
            return None
        if self._workdir is None:
            self._workdir = tempfile.TemporaryDirectory(prefix="mhd-bench-cli-")
            logger.debug("Isolated working directory: %s", self._workdir.name)
        return self._workdir.name

    def close(self) -> None:
        """Remove the isolated working directory, if one was created."""
        if self._workdir is not None:
            self._workdir.cleanup()
            self._workdir = None

    def _call_cli(self, user_prompt: str, expected_count: int) -> list[str]:
        """Call the CLI tool with retries and response validation."""
        cmd, stdin_input = self._build_command(user_prompt)
        cwd = self._get_workdir()
        last_error: Exception | None = None
        rec = self.recorder
        rec.chunks_total += 1

        for attempt in range(1, self._max_retries + 1):
            rec.calls_total += 1
            try:
                result = (self.runner or subprocess.run)(
                    cmd,
                    input=stdin_input,
                    capture_output=True,
                    encoding="utf-8",
                    timeout=self._timeout,
                    cwd=cwd,
                )

                if result.returncode != 0:
                    raise RuntimeError(
                        f"CLI exited with code {result.returncode}: "
                        f"{self._hide(error_text(result.stderr, result.stdout))}"
                    )

                # Usage is metadata. An unreadable usage object must never
                # cost the answer it came with, so it is counted and the
                # tags are kept.
                try:
                    rec.add_usage(extract_usage(result.stdout, self._preset))
                except ValueError as e:
                    rec.usage_unreadable += 1
                    if rec.usage_unreadable == 1:
                        logger.warning("Token usage not recorded: %s", e)
                try:
                    rec.add_model_ids(extract_model_ids(result.stdout, self._preset))
                except ValueError as e:
                    rec.model_ids_unreadable += 1
                    if rec.model_ids_unreadable == 1:
                        logger.warning("Model ID not recorded: %s", e)
                response_text = extract_response(result.stdout, self._preset)
                tags = parse_tag_response(
                    response_text, expected_count, self._tagset.valid_tags,
                )
                rec.tokens_tagged += len(tags)
                return tags

            except subprocess.TimeoutExpired as e:
                last_error = e
                rec.timeouts += 1
                logger.warning(
                    "Attempt %d/%d timed out after %ds",
                    attempt, self._max_retries, self._timeout,
                )

            except (ValueError, RuntimeError) as e:
                last_error = e
                logger.warning(
                    "Attempt %d/%d failed: %s", attempt, self._max_retries, e,
                )

            if attempt < self._max_retries:
                rec.retries += 1
                time.sleep(min(2 ** attempt, 60))

        rec.failed_chunks += 1
        raise RuntimeError(
            f"Failed after {self._max_retries} attempts: {last_error}"
        ) from last_error
