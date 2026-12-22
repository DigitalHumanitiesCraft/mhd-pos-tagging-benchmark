"""CLI presets — per-tool configuration for LLM CLI tools.

Each preset knows how its CLI handles:
- System prompt delivery (dedicated flag, embedded in user prompt, temp file)
- User prompt delivery (stdin, CLI argument)
- Output format and response extraction (raw text, JSON key, JSONL last event)
- Extra flags for non-interactive mode
- Whether the call must run in an isolated working directory

Built-in presets: claude, gemini, antigravity, codex, copilot.
User overrides: optional cli-profiles.yaml in repo root.

## Why isolation matters

Modern coding CLIs are agentic harnesses, not bare model endpoints. Left alone
they load project instructions (CLAUDE.md, AGENTS.md, GEMINI.md), MCP servers,
skills, hooks and tool definitions into every request. For a benchmark that is
two separate defects:

1. **Contamination** — measured 2026-08-18: with the default invocation, a
   `claude -p` call started inside this repository could answer "which corpus
   and tagset does this project use?" correctly. The model under test was
   reading the benchmark's own documentation.
2. **Cost** — the same call carried 25.782 input tokens of harness overhead per
   chunk. With `--tools "" --strict-mcp-config` in an empty working directory
   it drops to 1.814, a factor of 14 on every single request.

Presets therefore carry isolation flags in the command template and set
`isolate_cwd`, which makes the adapter run the subprocess in an empty
temporary directory.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from pathlib import Path

import yaml

logger = logging.getLogger(__name__)


@dataclass
class CliPreset:
    """Configuration for a specific CLI tool."""

    # Display name
    name: str

    # Base command (without model — {model} is replaced at runtime)
    command: str

    # How system prompt is delivered: "flag", "embed", "file"
    system_prompt: str = "embed"

    # Flag name if system_prompt == "flag" (e.g. "--system-prompt")
    system_prompt_flag: str | None = None

    # How user prompt is delivered: "stdin", "argument"
    prompt_delivery: str = "stdin"

    # How to extract the response: "raw", "json_key", "jsonl_last"
    response_format: str = "raw"

    # JSON key to extract if response_format == "json_key"
    response_key: str | None = None

    # Extra flags always appended (e.g. --yolo for gemini)
    extra_flags: list[str] = field(default_factory=list)

    # Default model (used if --model not provided)
    default_model: str | None = None

    # CLI executable name (for availability check)
    executable: str | None = None

    # Run the subprocess in an empty temp dir instead of the current directory.
    # Keeps project instruction files (CLAUDE.md, AGENTS.md, ...) out of the prompt.
    isolate_cwd: bool = True

    # Shown by `mhd-bench doctor` and on adapter construction when set.
    caveat: str | None = None

    # Flags that pin the reasoning level, with {effort} for the level. They are
    # placed where the command template has the {reasoning} token, which must
    # stand before a trailing stdin marker such as `-`. Empty when the CLI has
    # no such flag or the level is part of the model ID (antigravity).
    reasoning_flags: list[str] = field(default_factory=list)


# ── Built-in presets ─────────────────────────────────────────────

BUILTIN_PRESETS: dict[str, CliPreset] = {
    # Verified working 2026-08-18 against Claude Code 2.1.234; updated 2026-12-17
    # with --setting-sources "" after measuring that user-level ~/.claude/ rules
    # and skills still added ~16k input tokens per call without it (607 tokens
    # with it, 26x reduction, zero user-rule contamination).
    # --tools "" and --strict-mcp-config only take effect together: either flag
    # alone leaves the harness prompt at ~25k tokens (see module docstring).
    # --effort pins the reasoning level (low, medium, high, xhigh, max, read from
    # `claude --help`, Claude Code 2.1.352, 2026-12-18). Without it the model's
    # default applies: --setting-sources "" keeps the user's own setting out.
    "claude": CliPreset(
        name="claude",
        command=(
            'claude -p --output-format json --model {model} {reasoning} '
            '--tools "" --strict-mcp-config --disable-slash-commands '
            '--setting-sources ""'
        ),
        reasoning_flags=["--effort", "{effort}"],
        system_prompt="flag",
        system_prompt_flag="--system-prompt",
        prompt_delivery="stdin",
        response_format="json_key",
        response_key="result",
        default_model="claude-opus-5-5",
        executable="claude",
    ),
    # Google retired the consumer tier of Gemini CLI on 2026-06-18: an OAuth
    # login now fails with IneligibleTierError. Only a paid GEMINI_API_KEY works.
    "gemini": CliPreset(
        name="gemini",
        command="gemini --yolo -m {model} -p",
        system_prompt="embed",
        prompt_delivery="argument",
        response_format="raw",
        default_model="gemini-3.1-pro-preview",
        executable="gemini",
        caveat=(
            "Gemini CLI no longer serves consumer accounts (retired 2026-06-18). "
            "Requires a paid GEMINI_API_KEY, otherwise use --adapter api "
            "--provider gemini."
        ),
    ),
    # Successor to Gemini CLI, on a Google account rather than an API key.
    # Model IDs are the left column of `agy models`, not the display names, and
    # reasoning depth is part of the ID. Full list read 2026-08-18:
    #   gemini-3.7-flash-{high,medium,low}, gemini-3.6-flash-{high,medium,low},
    #   gemini-3.5-flash-{high,medium,low}, gemini-3.1-pro-{high,low},
    #   claude-sonnet-4-6, claude-opus-4-6-thinking, gpt-oss-120b-medium
    # Note there is no gemini-3.1-pro-medium: Pro only ships high and low.
    # -p must come last with the prompt directly after it. Anywhere else (or via
    # stdin) agy silently ignores both the prompt and --model: it answered with a
    # greeting from its default model instead of the model that was requested.
    # Isolation, probed 2026-12-18 against agy 1.6.0 with
    # scripts/probe_isolation.py: this preset is NOT isolated. The call loads
    # the user's GEMINI.md, reads a GEMINI.md in the working directory, and can
    # write files. agy offers no flag against any of it: --mode plan and
    # --sandbox changed nothing, and --settings rejects a "context" key. The
    # empty working directory is the only thing keeping project files out.
    "antigravity": CliPreset(
        name="antigravity",
        command=(
            "agy --model {model} --disable-slash-commands "
            "--dangerously-skip-permissions --print-timeout 20m -p"
        ),
        system_prompt="embed",
        prompt_delivery="argument",
        response_format="raw",
        default_model="gemini-3.1-pro-high",
        executable="agy",
    ),
    # Verified working 2026-08-18 against codex-cli 0.147.0 on a ChatGPT plan
    # login (no API key needed). `codex exec -` reads the prompt from stdin and
    # prints the final message, and nothing else, to stdout.
    # --skip-git-repo-check is required because isolate_cwd runs the call in an
    # empty temp dir, which codex otherwise refuses as untrusted.
    # Authoritative model list: ~/.codex/models_cache.json, which the CLI refreshes
    # from the account. Read 2026-08-18 (client 0.147.0, ChatGPT plan), by priority:
    #   gpt-5.6-sol (1), gpt-5.6-terra (2), gpt-5.6-luna (3), gpt-5.5 (7),
    #   gpt-5.4 (16), gpt-5.4-mini (23), gpt-5.3-codex-spark (26)
    # Family names without a variant (gpt-5.6) and the older *-codex names do not
    # exist here and are rejected as "not supported when using Codex with a
    # ChatGPT account". Reasoning level is a separate setting, not part of the ID.
    # Isolation, probed 2026-12-18 against codex-cli 0.178.0 with
    # scripts/probe_isolation.py: without the two --ignore flags the call loads
    # the user's AGENTS.md, config.toml (MCP servers, sandbox mode, reasoning
    # effort) and can write files. With them it can no longer write files, but
    # it STILL loads AGENTS.md from the user's Codex home and from the working
    # directory: codex exec has no flag against that. So this preset is not
    # isolated from user instructions, only from user config and tools.
    # --ignore-user-config also drops model_reasoning_effort from config.toml,
    # so runs made before and after this change may differ in reasoning effort.
    # The level can be pinned with `-c model_reasoning_effort=<level>` (measured
    # 2026-12-18, codex-cli 0.178.0: an unknown level exits 1, high produces
    # reasoning tokens where low produces none). Without it the model's own
    # default applies, and the December GPT runs used medium unnoticed. Pin it
    # with --reasoning-effort. {reasoning} expands to those flags, or to nothing.
    "codex": CliPreset(
        name="codex",
        command=(
            "codex exec --ephemeral --skip-git-repo-check "
            "--ignore-user-config --ignore-rules -m {model} {reasoning} -"
        ),
        reasoning_flags=["-c", "model_reasoning_effort={effort}"],
        system_prompt="embed",
        prompt_delivery="stdin",
        response_format="raw",
        default_model="gpt-5.6-sol",
        executable="codex",
    ),
    # Flags verified 2026-08-18 against GitHub Copilot CLI 1.0.80.
    # -p takes the prompt as an argument (not stdin), -s trims the stats block,
    # --no-custom-instructions keeps AGENTS.md and friends out of the prompt.
    "copilot": CliPreset(
        name="copilot",
        command=(
            "copilot --model {model} --no-ask-user --no-custom-instructions "
            "--log-level none --output-format text -s -p"
        ),
        system_prompt="embed",
        prompt_delivery="argument",
        response_format="raw",
        default_model="claude-sonnet-4.6",
        executable="copilot",
        caveat=(
            "Runs on a GitHub Copilot subscription. Never use --model auto for a "
            "published number: Copilot picks the model itself (it chose Claude "
            "Haiku 4.5 when tested). Accepted names, probed 2026-08-18 against "
            "CLI 1.0.80: claude-sonnet-4.6, claude-sonnet-4.5, claude-haiku-4.5, "
            "gpt-5.4, gpt-5.3-codex, gpt-5-mini, gemini-3.1-pro-preview, "
            "gemini-3.5-flash. Every claude-opus name was rejected."
        ),
    ),
}


def _load_yaml_profiles(yaml_path: Path | None = None) -> dict[str, CliPreset]:
    """Load user-defined CLI profiles from YAML, if it exists."""
    if yaml_path is None:
        yaml_path = Path("cli-profiles.yaml")
    if not yaml_path.exists():
        return {}

    with open(yaml_path, encoding="utf-8") as f:
        data = yaml.safe_load(f)

    if not isinstance(data, dict):
        logger.warning("cli-profiles.yaml: expected dict at top level, got %s", type(data).__name__)
        return {}

    profiles: dict[str, CliPreset] = {}
    for name, config in data.items():
        if not isinstance(config, dict):
            logger.warning("cli-profiles.yaml: skipping '%s' (not a dict)", name)
            continue
        try:
            profiles[name] = CliPreset(
                name=name,
                command=config["command"],
                system_prompt=config.get("system_prompt", "embed"),
                system_prompt_flag=config.get("system_prompt_flag"),
                prompt_delivery=config.get("prompt_delivery", "stdin"),
                response_format=config.get("response_format", "raw"),
                response_key=config.get("response_key"),
                extra_flags=config.get("extra_flags", []),
                default_model=config.get("default_model"),
                executable=config.get("executable"),
                isolate_cwd=config.get("isolate_cwd", True),
                caveat=config.get("caveat"),
                reasoning_flags=config.get("reasoning_flags", []),
            )
        except KeyError as e:
            logger.warning("cli-profiles.yaml: '%s' missing required field %s", name, e)
    return profiles


def get_preset(name: str, yaml_path: Path | None = None) -> CliPreset | None:
    """Look up a CLI preset by name. User YAML overrides built-ins."""
    user_profiles = _load_yaml_profiles(yaml_path)
    return user_profiles.get(name) or BUILTIN_PRESETS.get(name)


def list_presets(yaml_path: Path | None = None) -> dict[str, CliPreset]:
    """Return all available presets (built-in + user YAML, user wins on conflict)."""
    merged = dict(BUILTIN_PRESETS)
    merged.update(_load_yaml_profiles(yaml_path))
    return merged


USAGE_FIELDS = (
    "input_tokens",
    "cache_creation_input_tokens",
    "cache_read_input_tokens",
    "output_tokens",
)


def extract_usage(stdout: str, preset: CliPreset) -> dict[str, int] | None:
    """Token counts a CLI reports next to its answer, or None if it reports none.

    Only for presets that answer with one JSON object (`json_key`). Read from
    its `usage` object, as `claude -p --output-format json` prints it:
    the four fields of USAGE_FIELDS and `output_tokens_details.thinking_tokens`.
    A field that is missing or not an integer raises ValueError instead of
    counting as zero: a sum with silent gaps would look like a measurement.
    The caller keeps the answer and counts the call as unreadable.
    """
    if preset.response_format != "json_key":
        return None
    try:
        data = json.loads(stdout.strip())
    except json.JSONDecodeError:
        return None  # extract_response reports the broken output
    usage = data.get("usage") if isinstance(data, dict) else None
    if usage is None:
        return None
    if not isinstance(usage, dict):
        raise ValueError(f"CLI usage is not an object: {type(usage).__name__}")
    details = usage.get("output_tokens_details")
    values = {name: usage.get(name) for name in USAGE_FIELDS}
    values["thinking_tokens"] = details.get("thinking_tokens") if isinstance(details, dict) else None
    bad = [k for k, v in values.items() if type(v) is not int]
    if bad:
        raise ValueError(f"CLI usage lacks integer fields: {bad}")
    return values


def extract_model_ids(stdout: str, preset: CliPreset) -> list[str] | None:
    """The model IDs a CLI says answered, or None if it names none.

    Only for presets that answer with one JSON object (`json_key`). Read from
    its `modelUsage` object, whose keys are the real model IDs, as
    `claude -p --output-format json` prints it (`claude-opus-5-5` when the
    request said `opus`). Sorted. An object that is not keyed by non-empty
    text, or empty, raises ValueError: the caller keeps the answer.
    """
    if preset.response_format != "json_key":
        return None
    try:
        data = json.loads(stdout.strip())
    except json.JSONDecodeError:
        return None  # extract_response reports the broken output
    used = data.get("modelUsage") if isinstance(data, dict) else None
    if used is None:
        return None
    if not isinstance(used, dict) or not used:
        raise ValueError("CLI modelUsage is not a non-empty object")
    if not all(isinstance(key, str) and key for key in used):
        raise ValueError("CLI modelUsage has a key that is not a model ID")
    return sorted(used)


def extract_response(stdout: str, preset: CliPreset) -> str:
    """Extract the LLM response text from stdout based on preset config."""
    text = stdout.strip()
    if not text:
        raise ValueError("CLI returned empty stdout")

    if preset.response_format == "raw":
        return text

    elif preset.response_format == "json_key":
        if not preset.response_key:
            raise ValueError(f"Preset '{preset.name}' uses json_key but has no response_key")
        data = json.loads(text)
        # Anything but an object with a text under the key is a bad answer.
        # It must be a ValueError: the adapter retries on that. Any other
        # exception would end the run, or with --continue-on-error drop the
        # document without a retry.
        if not isinstance(data, dict):
            raise ValueError(
                f"CLI response is a JSON {type(data).__name__}, expected an object "
                f"with the key '{preset.response_key}'"
            )
        if preset.response_key not in data:
            raise ValueError(
                f"No '{preset.response_key}' in CLI response: {list(data.keys())}"
            )
        value = data[preset.response_key]
        if not isinstance(value, str):
            raise ValueError(
                f"'{preset.response_key}' in the CLI response is a "
                f"{type(value).__name__}, expected text"
            )
        return value

    elif preset.response_format == "jsonl_last":
        # Take the last non-empty line that parses as JSON
        for line in reversed(text.splitlines()):
            line = line.strip()
            if not line:
                continue
            try:
                data = json.loads(line)
                # Look for content in common JSONL event formats
                if isinstance(data, dict):
                    for key in ("content", "text", "result", "message"):
                        if key in data:
                            return str(data[key])
                return line  # Return raw JSON line if no known key
            except json.JSONDecodeError:
                continue
        raise ValueError("No valid JSONL events in CLI output")

    else:
        raise ValueError(f"Unknown response_format: {preset.response_format}")
