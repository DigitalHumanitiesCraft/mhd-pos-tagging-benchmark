"""Model specs `ROUTE:MODEL` and the settings a run of such a model gets.

One string names both the way to a model and the model: `claude:opus`,
`codex:gpt-6.3-astra`, `antigravity:gemini-4-carbon-low`, `ollama:qwen2.5:14b`.
It is split at the first colon, so a model name may contain colons.

A route is one of the four CLI presets (claude, codex, antigravity, copilot) or
an API provider of generic_api (openai, gemini, mistral, groq, ollama). Anything
else is an error: a typo must never reach a different provider. The one exception
is a harness the researcher names with `--harness NAME=COMMAND` (see harness.py):
its name is a route, and the spec carries the command.

A model of `claude` always gets a fixed version: `claude:opus` is read as
`claude:claude-opus-5-5` (`CLAUDE_VERSIONS`). The model name is also the folder of
the saved answers, and Claude Code moves `opus` to a new version with an update.
Answers of two versions would then lie in one folder.

`default_settings` holds the choices of the published runs: the reasoning level
of claude and codex is pinned, a cloud model gets chunks of 2,000 words, a local
model chunks of 20 with halving on a wrong count.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path

from mhd_pos_benchmark.adapters.generic_api import PROVIDERS
from mhd_pos_benchmark.adapters.prompt_template import TagSet
from mhd_pos_benchmark.harness import (
    EXAMPLE,
    NAME_PATTERN,
    canonical,
    check_command,
    first_program,
)

CLI_ROUTES = ("claude", "codex", "antigravity", "copilot")

# The reasoning levels of the published runs (v2-2026-12). Antigravity has the
# level in the model name, copilot has none.
REASONING = {"claude": "high", "codex": "medium"}

CLOUD_CHUNK = 2000
LOCAL_CHUNK = 20
FALLBACK_CHUNK = 200

# The short names of Claude Code and the version each one stands for here. The Opus
# version is the default of the `claude` preset. A new version is entered by hand.
CLAUDE_VERSIONS = {
    "opus": "claude-opus-5-5",
    "sonnet": "claude-sonnet-5-5",
    "haiku": "claude-haiku-5-5",
    "fable": "claude-fable-5-2",
}
# Short names without a version here (code.claude.com/docs/en/model-config, read
# 2026-12-22): `default` depends on the account, `opusplan` on the mode, and `best`
# went from the model of `fable` to the model of `opus` in Claude Code 2.1.321.
CLAUDE_NO_VERSION = ("best", "default", "opusplan")

# Names people type for a route that exists under another name.
_ALIASES = {"agy": "antigravity"}


def api_routes() -> tuple[str, ...]:
    return tuple(PROVIDERS)


def all_routes() -> tuple[str, ...]:
    return CLI_ROUTES + api_routes()


@dataclass(frozen=True)
class ModelSpec:
    """A route and a model. `command` is the command of a harness named with
    `--harness` (see harness.py), and None for every built-in route."""

    route: str
    model: str
    command: str | None = None

    @property
    def is_custom(self) -> bool:
        """True for a harness the researcher named by its command."""
        return self.command is not None

    @property
    def kind(self) -> str:
        """'cli' for a program on this machine, 'api' for a provider's web service."""
        return "cli" if self.route in CLI_ROUTES or self.is_custom else "api"

    @property
    def is_local(self) -> bool:
        """True when the model runs on this machine (ollama): no text leaves it.

        Ollama also offers models that run on its own servers through the same
        local address. Their names end in `:cloud` or `-cloud`, for example
        `gpt-oss:120b-cloud`. A harness named with `--harness` is never local:
        nobody can tell where its program sends the text.
        """
        if self.is_custom:
            return False
        return self.route == "ollama" and not self.model.lower().endswith((":cloud", "-cloud"))

    @property
    def program(self) -> str:
        """The program that is started: the route for a built-in route, else the first word of the command."""
        return first_program(self.command) if self.command is not None else self.route

    def __str__(self) -> str:
        return f"{self.route}:{self.model}"


def parse_harnesses(values: Sequence[str]) -> dict[str, str]:
    """`NAME=COMMAND` options to {name: command}. Raises ValueError that says what to write."""
    reserved = set(all_routes()) | set(_ALIASES)
    found: dict[str, str] = {}
    for value in values:
        name, equals, command = value.partition("=")
        name = name.strip()
        if not equals:
            raise ValueError(f"--harness '{value}' needs a name and a command. Write it as {EXAMPLE}")
        if not NAME_PATTERN.fullmatch(name):
            raise ValueError(
                f"The harness name '{name}' can only have lowercase letters, digits, - and _. "
                f"Write it as {EXAMPLE}"
            )
        if name in reserved:
            raise ValueError(
                f"'{name}' is already the name of a route ({', '.join(all_routes())}, agy). "
                f"Choose another name for your harness."
            )
        if name in found:
            raise ValueError(f"The harness '{name}' is given twice. Name each harness once.")
        words = check_command(name, command)
        # One text for one command, however it was quoted: spec, cache and notes use it.
        found[name] = canonical(command)
        if check_command(name, found[name]) != words:
            raise ValueError(f"The command of the harness '{name}' could not be read back. "
                             f"Write it with fewer special characters.")
    return found


def read_models(
    models: str, harness_values: Sequence[str] = (), *, pin: bool = True,
) -> list[ModelSpec]:
    """`--models` together with the `--harness` options. Raises ValueError that says what to write."""
    return parse_model_specs(models, parse_harnesses(harness_values), pin=pin)


def check_harness_needs_models(models: str | None, harness_values: Sequence[str]) -> None:
    """`--harness` without `--models` is an error: the models say which harness is used."""
    if harness_values and not models:
        raise ValueError(
            f"--harness needs --models, because the models say which harness is used. "
            f"Write both, for example {EXAMPLE} --models opencode:<model>"
        )


def fixed_claude_model(model: str) -> str:
    """The fixed version for a short name of Claude Code, every other name unchanged.

    A suffix such as `[1m]` stays. ValueError for a short name in CLAUDE_NO_VERSION.
    """
    name, bracket, suffix = model.partition("[")
    short = name.strip().lower()
    if short in CLAUDE_NO_VERSION:
        raise ValueError(
            f"'claude:{model}' has no fixed version here, Claude Code picks the model by itself. "
            f"Name the model, for example claude:opus."
        )
    if short in CLAUDE_VERSIONS:
        return CLAUDE_VERSIONS[short] + bracket + suffix
    return model


def parse_model_spec(
    text: str, harnesses: Mapping[str, str] | None = None, *, pin: bool = True,
) -> ModelSpec:
    """Split `ROUTE:MODEL` at the first colon. Raises ValueError that says what to write.

    `harnesses` maps the names of `--harness` to their commands. Such a name is a route too.
    `pin=False` keeps `claude:opus` as it is written. That is only for runs that are
    already saved in a folder named `opus`, never for a model that will be asked.
    """
    harnesses = harnesses or {}
    if not isinstance(text, str) or not text.strip():
        raise ValueError("A model is empty. Write it as ROUTE:MODEL, for example claude:opus.")
    text = text.strip()
    route, colon, model = text.partition(":")
    model = model.strip()
    if route not in all_routes() and route not in harnesses:
        hint = f" Did you mean {_ALIASES[route]}?" if route in _ALIASES else ""
        own = f", and your own: {', '.join(harnesses)}" if harnesses else ""
        raise ValueError(
            f"Unknown route '{route}' in '{text}'.{hint} Use one of: "
            f"{', '.join(all_routes())}{own}. Example: claude:opus"
        )
    if not colon or not model:
        raise ValueError(
            f"'{text}' needs a model name after the route. Write {route}:<model>, "
            f"for example claude:opus. 'mhd-bench doctor' shows what is installed."
        )
    if pin and route == "claude":
        model = fixed_claude_model(model)
    return ModelSpec(route, model, harnesses.get(route))


def parse_model_specs(
    text: str, harnesses: Mapping[str, str] | None = None, *, pin: bool = True,
) -> list[ModelSpec]:
    """Comma separated specs. An empty entry or the same spec twice is an error.

    A harness that no model uses is an error too: it is most likely a typo.
    """
    specs: list[ModelSpec] = []
    for item in text.split(","):
        if not item.strip():
            raise ValueError(f"--models has an empty entry: '{text}'")
        spec = parse_model_spec(item, harnesses, pin=pin)
        if spec in specs:
            raise ValueError(f"The model {spec} is listed twice.")
        specs.append(spec)
    unused = [name for name in (harnesses or {}) if name not in {s.route for s in specs}]
    if unused:
        raise ValueError(
            f"The harness '{unused[0]}' is not used in --models. Write a model as "
            f"{unused[0]}:<model>, or check the spelling of the name."
        )
    return specs


@dataclass(frozen=True)
class RunSettings:
    chunk_size: int
    reasoning_effort: str | None
    split_on_mismatch: bool

    def fallback(self) -> RunSettings:
        """The smaller chunks to use when a cloud model keeps miscounting."""
        return replace(self, chunk_size=min(self.chunk_size, FALLBACK_CHUNK))


def default_settings(
    spec: ModelSpec, *, chunk_size: int | None = None, max_chunk_size: int | None = None,
) -> RunSettings:
    """Settings of the published runs for this model.

    `chunk_size` replaces the default. `max_chunk_size` only lowers it (the `tag`
    command cuts texts into pieces of at most 1,500 words).
    """
    if chunk_size is not None and chunk_size < 1:
        raise ValueError("The chunk size must be at least 1.")
    size = chunk_size or (LOCAL_CHUNK if spec.is_local else CLOUD_CHUNK)
    if max_chunk_size is not None and chunk_size is None:
        size = min(size, max_chunk_size)
    return RunSettings(
        chunk_size=size,
        reasoning_effort=REASONING.get(spec.route),
        split_on_mismatch=spec.is_local,
    )


def make_adapter(
    spec: ModelSpec,
    settings: RunSettings,
    cache_dir: Path,
    *,
    tagset: TagSet | None = None,
    timeout: float | None = None,
    max_retries: int = 3,
):
    """The adapter for a spec. Needs the program or the key, else it raises.

    The cache lives in `cache_dir/<model>/`. The caller picks `cache_dir`, for
    example `results/try/<route>`.
    """
    if spec.kind == "cli":
        from mhd_pos_benchmark.adapters.generic_cli import GenericCliAdapter

        if spec.command is not None:
            # A harness the researcher named: no preset, so no pinned reasoning level.
            return GenericCliAdapter(
                cli_cmd=spec.command,
                harness=spec.route,
                model=spec.model,
                model_name=spec.model,
                chunk_size=settings.chunk_size,
                cache_dir=cache_dir,
                tagset=tagset,
                timeout=None if timeout is None else int(timeout),
                max_retries=max_retries,
            )
        return GenericCliAdapter(
            preset=spec.route,
            model=spec.model,
            model_name=spec.model,
            chunk_size=settings.chunk_size,
            cache_dir=cache_dir,
            reasoning_effort=settings.reasoning_effort,
            tagset=tagset,
            timeout=None if timeout is None else int(timeout),
            max_retries=max_retries,
        )
    from mhd_pos_benchmark.adapters.generic_api import GenericApiAdapter

    return GenericApiAdapter(
        provider=spec.route,
        model=spec.model,
        chunk_size=settings.chunk_size,
        cache_dir=cache_dir,
        split_on_mismatch=settings.split_on_mismatch,
        tagset=tagset,
        timeout=timeout,
        max_retries=max_retries,
    )

