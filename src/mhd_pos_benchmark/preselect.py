"""Which models to test when the researcher names none.

The programs on this machine decide. Every model is read from the program itself
or comes from a short fixed list, never guessed:

| found                   | one program                    | several programs (one each) |
|-------------------------|--------------------------------|-----------------------------|
| claude                  | opus, sonnet                   | opus                        |
| codex                   | two lowest `priority` among    | the first of those          |
|                         | `visibility == "list"` in      |                             |
|                         | ~/.codex/models_cache.json     |                             |
| agy (antigravity)       | first two of the preferred IDs | the first of them           |
|                         | that `agy models` lists        |                             |

The models of claude have a fixed version (`CLAUDE_VERSIONS` in modelspec.py).
Fable is never chosen: it has its own usage limit. It, and every other model that
was not chosen, is returned in `not_chosen` so it can be shown. Ollama and set API
keys are returned as `suggestions`, never run on their own.

A cache file or a model list in an unexpected shape is a DiscoveryError, not a
silent empty result. The caller turns it into a `problems` line.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path

from mhd_pos_benchmark.adapters.generic_api import PROVIDERS
from mhd_pos_benchmark.doctor import resolve_real_executable
from mhd_pos_benchmark.modelspec import CLAUDE_VERSIONS, ModelSpec

CLAUDE_CHOICES = (CLAUDE_VERSIONS["opus"], CLAUDE_VERSIONS["sonnet"])
# Shown as "not chosen" where not chosen. Fable is on the list, but is never chosen.
CLAUDE_KNOWN = tuple(CLAUDE_VERSIONS.values())
# In this order. The first two that `agy models` lists are used.
ANTIGRAVITY_PREFERRED = ("gemini-4-carbon-low", "gemini-4-neon-medium", "gemini-4-neon-low")

CODEX_CACHE = Path("~/.codex/models_cache.json")
AGY_LIST_TIMEOUT_SECONDS = 60

_MODEL_ID = re.compile(r"[A-Za-z0-9._-]+")

EXAMPLE = "mhd-bench try --models claude:opus,codex:<model>,antigravity:<model>"


class DiscoveryError(ValueError):
    """A program's model list is missing or not in the expected shape."""


@dataclass
class Preselection:
    chosen: list[ModelSpec] = field(default_factory=list)
    not_chosen: list[ModelSpec] = field(default_factory=list)
    # "route:model" lines, shown as ideas. The researcher decides.
    suggestions: list[str] = field(default_factory=list)
    # What went wrong, in words for someone who does not program.
    problems: list[str] = field(default_factory=list)
    # The programs that were found, by route.
    programs: list[str] = field(default_factory=list)


def codex_models(cache_file: Path | None = None) -> list[str]:
    """Slugs of the models codex lists, lowest `priority` first.

    Only entries with `visibility == "list"` count. The others are hidden by
    codex itself. Every entry must have a text `slug` and `visibility` and a
    number `priority`, otherwise the file is not the one this code was written
    for and the answer is DiscoveryError.
    """
    path = (cache_file or CODEX_CACHE).expanduser()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except OSError as e:
        raise DiscoveryError(
            f"The list of codex models ({path}) cannot be read: {e}. "
            f"Start codex once, then run this again."
        ) from e
    except ValueError as e:
        raise DiscoveryError(f"The list of codex models ({path}) is not valid JSON: {e}") from e
    models = data.get("models") if isinstance(data, dict) else None
    if not isinstance(models, list):
        raise DiscoveryError(f"{path} has no list 'models'. Name the codex model yourself.")
    entries: list[tuple[float, int, str]] = []
    for index, entry in enumerate(models):
        if not isinstance(entry, dict):
            raise DiscoveryError(f"{path}: entry {index} is not an object.")
        slug, visibility, priority = (
            entry.get("slug"), entry.get("visibility"), entry.get("priority"),
        )
        if not isinstance(slug, str) or not slug or not isinstance(visibility, str):
            raise DiscoveryError(f"{path}: entry {index} has no text 'slug' and 'visibility'.")
        if isinstance(priority, bool) or not isinstance(priority, (int, float)):
            raise DiscoveryError(f"{path}: entry {index} ({slug}) has no number 'priority'.")
        if visibility == "list":
            entries.append((priority, index, slug))
    entries.sort()
    return [slug for _, _, slug in entries]


def agy_models(executable: str, runner: Callable[..., subprocess.CompletedProcess] = subprocess.run) -> list[str]:
    """Model IDs from `agy models`: the text before the tab on each line.

    A line without a tab (the "Fetching available models..." line) carries no
    model. An ID with characters outside letters, digits, dot, dash and
    underscore is DiscoveryError. Makes no model call.
    """
    try:
        result = runner(
            [executable, "models"], capture_output=True, encoding="utf-8", errors="replace",
            timeout=AGY_LIST_TIMEOUT_SECONDS,
        )
    except (OSError, subprocess.TimeoutExpired) as e:
        raise DiscoveryError(f"'agy models' did not run: {e}") from e
    if result.returncode != 0:
        raise DiscoveryError(
            f"'agy models' failed (exit {result.returncode}): {(result.stderr or '').strip()[:300]}. "
            f"Open agy once and sign in."
        )
    ids: list[str] = []
    for line in result.stdout.splitlines():
        if "\t" not in line:
            continue
        model_id = line.split("\t", 1)[0].strip()
        if not _MODEL_ID.fullmatch(model_id):
            raise DiscoveryError(f"'agy models' printed an ID this code does not know: {line!r}")
        ids.append(model_id)
    return ids


def _api_suggestions(environ: Mapping[str, str]) -> list[str]:
    found = []
    for provider, config in PROVIDERS.items():
        env_var = config.get("env_var")
        if env_var and environ.get(env_var) and config.get("default_model"):
            found.append(f"{provider}:{config['default_model']}")
    return found


def preselect(
    *,
    which: Callable[[str], str | None] = resolve_real_executable,
    codex_cache: Path | None = None,
    list_agy: Callable[[str], list[str]] = agy_models,
    environ: Mapping[str, str] | None = None,
) -> Preselection:
    """Pick the models for `mhd-bench try` without `--models`. See the module docstring."""
    environ = os.environ if environ is None else environ
    result = Preselection()
    # (route, chosen models in order, every other model of the program)
    programs: list[tuple[str, list[str], list[str]]] = []

    if which("claude"):
        result.programs.append("claude")
        programs.append((
            "claude", list(CLAUDE_CHOICES), [m for m in CLAUDE_KNOWN if m not in CLAUDE_CHOICES],
        ))

    if which("codex"):
        result.programs.append("codex")
        try:
            listed = codex_models(codex_cache)
        except DiscoveryError as e:
            result.problems.append(f"codex: {e}")
        else:
            if not listed:
                result.problems.append(
                    "codex: the program lists no model. Name one yourself, "
                    "for example codex:<model>."
                )
            else:
                programs.append(("codex", listed[:2], listed[2:]))

    agy_path = which("agy")
    if agy_path:
        result.programs.append("antigravity")
        try:
            available = list_agy(agy_path)
        except DiscoveryError as e:
            result.problems.append(f"antigravity: {e}")
        else:
            hits = [m for m in ANTIGRAVITY_PREFERRED if m in available]
            if not hits:
                result.problems.append(
                    "antigravity: none of the usual models "
                    f"({', '.join(ANTIGRAVITY_PREFERRED)}) is listed by 'agy models'. "
                    "Name one yourself, for example antigravity:<model>."
                )
            else:
                programs.append((
                    "antigravity", hits[:2], [m for m in available if m not in hits[:2]],
                ))

    several = len(programs) > 1
    for route, picks, rest in programs:
        chosen = picks[:1] if several else picks
        result.chosen.extend(ModelSpec(route, m) for m in chosen)
        result.not_chosen.extend(ModelSpec(route, m) for m in picks if m not in chosen)
        result.not_chosen.extend(ModelSpec(route, m) for m in rest)

    if which("ollama"):
        result.suggestions.append("ollama:<model>   (a model on your own machine, see 'ollama list')")
    result.suggestions.extend(_api_suggestions(environ))

    if not result.chosen:
        result.problems.append(
            "No model could be chosen. Name the models yourself, for example: " + EXAMPLE
        )
    return result
