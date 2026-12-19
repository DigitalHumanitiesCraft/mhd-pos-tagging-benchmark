"""Model specs `ROUTE:MODEL` and the settings a run of such a model gets.

One string names both the way to a model and the model: `claude:opus`,
`codex:gpt-6.3-astra`, `antigravity:gemini-4-carbon-low`, `ollama:qwen2.5:14b`.
It is split at the first colon, so a model name may contain colons.

A route is one of the four CLI presets (claude, codex, antigravity, copilot) or
an API provider of generic_api (openai, gemini, mistral, groq, ollama). Anything
else is an error: a typo must never reach a different provider.

`default_settings` holds the choices of the published runs: the reasoning level
of claude and codex is pinned, a cloud model gets chunks of 2,000 words, a local
model chunks of 20 with halving on a wrong count.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from pathlib import Path

from mhd_pos_benchmark.adapters.generic_api import PROVIDERS
from mhd_pos_benchmark.adapters.prompt_template import TagSet

CLI_ROUTES = ("claude", "codex", "antigravity", "copilot")

# The reasoning levels of the published runs (v2-2026-12). Antigravity has the
# level in the model name, copilot has none.
REASONING = {"claude": "high", "codex": "medium"}

CLOUD_CHUNK = 2000
LOCAL_CHUNK = 20
FALLBACK_CHUNK = 200

# Names people type for a route that exists under another name.
_ALIASES = {"agy": "antigravity"}


def api_routes() -> tuple[str, ...]:
    return tuple(PROVIDERS)


def all_routes() -> tuple[str, ...]:
    return CLI_ROUTES + api_routes()


@dataclass(frozen=True)
class ModelSpec:
    route: str
    model: str

    @property
    def kind(self) -> str:
        """'cli' for a program on this machine, 'api' for a provider's web service."""
        return "cli" if self.route in CLI_ROUTES else "api"

    @property
    def is_local(self) -> bool:
        """True when the model runs on this machine (ollama): no text leaves it.

        Ollama also offers models that run on its own servers through the same
        local address. Their names end in `:cloud` or `-cloud`, for example
        `gpt-oss:120b-cloud`.
        """
        return self.route == "ollama" and not self.model.lower().endswith((":cloud", "-cloud"))

    def __str__(self) -> str:
        return f"{self.route}:{self.model}"


def parse_model_spec(text: str) -> ModelSpec:
    """Split `ROUTE:MODEL` at the first colon. Raises ValueError that says what to write."""
    if not isinstance(text, str) or not text.strip():
        raise ValueError("A model is empty. Write it as ROUTE:MODEL, for example claude:opus.")
    text = text.strip()
    route, colon, model = text.partition(":")
    model = model.strip()
    if route not in all_routes():
        hint = f" Did you mean {_ALIASES[route]}?" if route in _ALIASES else ""
        raise ValueError(
            f"Unknown route '{route}' in '{text}'.{hint} Use one of: "
            f"{', '.join(all_routes())}. Example: claude:opus"
        )
    if not colon or not model:
        raise ValueError(
            f"'{text}' needs a model name after the route. Write {route}:<model>, "
            f"for example claude:opus. 'mhd-bench doctor' shows what is installed."
        )
    return ModelSpec(route, model)


def parse_model_specs(text: str) -> list[ModelSpec]:
    """Comma separated specs. An empty entry or the same spec twice is an error."""
    specs: list[ModelSpec] = []
    for item in text.split(","):
        if not item.strip():
            raise ValueError(f"--models has an empty entry: '{text}'")
        spec = parse_model_spec(item)
        if spec in specs:
            raise ValueError(f"The model {spec} is listed twice.")
        specs.append(spec)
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

