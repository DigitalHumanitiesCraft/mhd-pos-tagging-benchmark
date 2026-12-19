"""System diagnostics and corpus auto-detection.

Used by `mhd-bench doctor` and internally by CLI commands for corpus auto-detection.
All check functions return CheckResult dataclasses and have no side effects.
"""

from __future__ import annotations

import json
import os
import shutil
import sys
from dataclasses import dataclass
from pathlib import Path


@dataclass
class CheckResult:
    """Result of a single diagnostic check."""

    name: str
    status: str  # "ok" | "warn" | "fail"
    message: str
    fix_hint: str = ""


# Corpus search paths, in priority order
_CORPUS_CANDIDATES = [
    "corpus",
    "ReM-v2.1_coraxml/ReM-v2.1_coraxml/cora-xml",
    "ReM-v2.1_coraxml/cora-xml",
    "cora-xml",
]

# The gold extract shipped with the repo, looked up relative to the working
# directory. It is not part of the installed package.
BUNDLED_EXTRACT = Path("benchmark") / "v1"

# CLI tools we know about: (binary_name, display_name, preset_name, model_name)
# The model name is None on purpose. Model names go out of date within months, so
# no suggestion carries one: `mhd-bench try` reads the models from the programs
# themselves (`agy models`, ~/.codex/models_cache.json, see preselect.py).
_CLI_TOOLS = [
    ("claude", "Claude", "claude", None),
    ("agy", "Antigravity", "antigravity", None),
    ("gemini", "Gemini", "gemini", None),
    ("codex", "Codex", "codex", None),
    ("copilot", "Copilot", "copilot", None),
]

# API keys we look for: (env_var, provider_name, default_model). No model name, see above.
_API_KEYS = [
    ("GEMINI_API_KEY", "gemini", None),
    ("OPENAI_API_KEY", "openai", None),
    ("MISTRAL_API_KEY", "mistral", None),
    ("GROQ_API_KEY", "groq", None),
]

# Programs that `mhd-bench try` finds by itself (see preselect.py).
_TRY_PROGRAMS = ("claude", "agy", "codex")

TRY_COMMAND = "uv run mhd-bench try"

# Path fragments that mark an editor-bundled launcher rather than a real CLI.
# The VS Code Copilot extension ships a copilot.ps1 that only offers to install
# the actual CLI and blocks on an interactive prompt when run headless.
_SHIM_PATH_MARKERS = (
    "globalStorage",
    "github.copilot-chat",
    ".vscode",
    "Microsoft VS Code",
)


def find_corpus_dir(base: Path | None = None) -> Path | None:
    """Search common locations for the ReM corpus directory.

    Returns the first directory containing at least one .xml file, or None.
    """
    base = base or Path(".")
    for candidate in _CORPUS_CANDIDATES:
        path = base / candidate
        if path.is_dir() and any(path.glob("*.xml")):
            return path
    return None


def check_python_version() -> CheckResult:
    v = sys.version_info
    version_str = f"{v.major}.{v.minor}.{v.micro}"
    if v >= (3, 13):
        return CheckResult("Python", "ok", version_str)
    return CheckResult(
        "Python", "fail", version_str,
        fix_hint="Python 3.13+ required. Download from https://www.python.org/downloads/",
    )


def check_corpus(base: Path | None = None) -> CheckResult:
    path = find_corpus_dir(base)
    if path is not None:
        n_files = len(list(path.glob("*.xml")))
        return CheckResult("Corpus", "ok", f"{path} ({n_files} documents)")
    extract = (base or Path(".")) / BUNDLED_EXTRACT
    if (extract / "gold.jsonl").is_file():
        # Same check as `load_gold`: report a damaged extract instead of "ok".
        from mhd_pos_benchmark.data.gold_extract import GoldExtractError, load_gold

        try:
            n_docs = len(load_gold(extract))
        except GoldExtractError as e:
            return CheckResult("Corpus", "fail", f"gold extract {extract} is not usable: {e}")
        return CheckResult(
            "Corpus", "ok",
            f"no ReM download, using the bundled gold extract {extract.as_posix()} "
            f"({n_docs} documents)",
        )
    return CheckResult(
        "Corpus", "fail", "Not found",
        fix_hint="Download from https://www.linguistics.rub.de/rem/access/index.html\n"
                 "         Extract so that ReM-v2.1_coraxml/ReM-v2.1_coraxml/cora-xml/*.xml exists",
    )


def check_openai_sdk() -> CheckResult:
    try:
        import openai  # noqa: F401
        return CheckResult("openai SDK", "ok", "installed")
    except ImportError:
        return CheckResult(
            "openai SDK", "warn", "not installed",
            fix_hint="Reinstall the benchmark: pip install -e .",
        )


def check_api_keys() -> list[CheckResult]:
    results = []
    for env_var, provider, _ in _API_KEYS:
        value = os.environ.get(env_var)
        if value:
            masked = value[:3] + "..." + value[-2:] if len(value) > 8 else "***"
            results.append(CheckResult(env_var, "ok", masked))
        else:
            results.append(CheckResult(env_var, "warn", "not set"))
    return results


def is_shim(path: str) -> bool:
    """Whether a resolved executable path looks like an editor-bundled launcher."""
    return any(marker.lower() in path.lower() for marker in _SHIM_PATH_MARKERS)


def resolve_real_executable(name: str) -> str | None:
    """Find a CLI on PATH, skipping editor-bundled launchers.

    The VS Code Copilot extension installs a `copilot` launcher that shadows the
    real CLI on PATH. It only offers to install the actual tool and blocks on an
    interactive prompt, so both `doctor` and the CLI adapter have to look past it.
    """
    first_hit = shutil.which(name)
    if first_hit is None or not is_shim(first_hit):
        return first_hit

    for directory in os.environ.get("PATH", "").split(os.pathsep):
        if not directory:
            continue
        candidate = shutil.which(name, path=directory)
        if candidate and not is_shim(candidate):
            return candidate
    return None


def check_cli_tools() -> list[CheckResult]:
    results = []
    for binary, display, _, _ in _CLI_TOOLS:
        path = resolve_real_executable(binary)
        if path:
            results.append(CheckResult(display, "ok", path))
        elif shutil.which(binary):
            results.append(CheckResult(
                display, "warn", f"editor shim only ({shutil.which(binary)})",
                fix_hint=f"Install the real {display} CLI; the bundled launcher "
                         "prompts interactively and cannot be scripted.",
            ))
        else:
            results.append(CheckResult(display, "warn", "not found"))
    return results


@dataclass(frozen=True)
class Isolation:
    """Whether a program runs a call without the user's own rules and files.

    `state` is "isolated", "leaks" or "not probed". `detail` says in plain words
    what reaches the model. Measured by scripts/probe_isolation.py, stored in
    docs/isolation-probe-2026-12-18.json.
    """

    state: str
    detail: str


ISOLATION_PROBED = "2026-12-18"

# Keyed by the program name (the binary), as in _CLI_TOOLS.
ISOLATION: dict[str, Isolation] = {
    "claude": Isolation(
        "isolated",
        "runs without your rules, tools and project files",
    ),
    "codex": Isolation(
        "leaks",
        "reads your global and project instruction files (AGENTS.md) and can use "
        "tools. A number from this route may carry your own rules. Say so next to it.",
    ),
    "agy": Isolation(
        "leaks",
        "reads your global and project instruction files, and can write files. "
        "A number from this route may carry your own rules. Say so next to it.",
    ),
    "gemini": Isolation("not probed", "not tested for isolation. Treat it as not isolated."),
    "copilot": Isolation("not probed", "not tested for isolation. Treat it as not isolated."),
}


def check_isolation(cli_results: list[CheckResult]) -> list[CheckResult]:
    """One line per program that was found: does it run isolated?

    "ok" for isolated, "warn" for everything else. A program that is not
    installed gets no line.
    """
    results = []
    for (binary, display, _, _), found in zip(_CLI_TOOLS, cli_results):
        if found.status != "ok":
            continue
        iso = ISOLATION[binary]
        if iso.state == "isolated":
            results.append(CheckResult(display, "ok", f"isolated: {iso.detail}"))
        elif iso.state == "leaks":
            results.append(CheckResult(display, "warn", f"NOT isolated: {iso.detail}"))
        else:
            results.append(CheckResult(display, "warn", f"isolation unknown: {iso.detail}"))
    return results


def cached_document_ids(model: str, cache_dir: Path | None = None) -> set[str]:
    """Document IDs present in one model's prediction cache."""
    cache_dir = cache_dir or Path("results")
    pred_file = cache_dir / model / "predictions.jsonl"
    if not pred_file.exists():
        return set()

    ids: set[str] = set()
    for line in pred_file.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            entry = json.loads(line)
        except json.JSONDecodeError:
            continue
        doc_id = entry.get("document_id")
        if doc_id:
            ids.add(doc_id)
    return ids


def check_cache_status(cache_dir: Path | None = None) -> list[CheckResult]:
    cache_dir = cache_dir or Path("results")
    results = []
    if cache_dir.exists():
        for model_dir in sorted(cache_dir.iterdir()):
            pred_file = model_dir / "predictions.jsonl"
            if model_dir.is_dir() and pred_file.exists():
                n_lines = sum(1 for line in pred_file.read_text(encoding="utf-8").splitlines() if line.strip())
                results.append(CheckResult(model_dir.name, "ok", f"{n_lines} documents cached"))
    return results


def suggest_commands(
    cli_results: list[CheckResult],
    api_key_results: list[CheckResult],
    cache_results: list[CheckResult],
    corpus_found: bool,
    cache_dir: Path | None = None,
) -> list[str]:
    """Suggest the next steps. `mhd-bench try` always comes first, then the rest.

    1. A program that `try` finds by itself (claude, codex, agy): `uv run mhd-bench try`.
       Otherwise, if a Copilot program or an API key is found, `try` with that model,
       written with a placeholder for the name (a name written here would go out of
       date, and `try` shows the names it knows).
    2. If >=2 cached models share documents: compare command.
    3. Nothing found: how to get a first model.
    """
    if not corpus_found:
        return []

    suggestions: list[str] = []

    # 1. try. Names of models never appear in a suggestion.
    found_programs = {
        binary for (binary, _, _, _), result in zip(_CLI_TOOLS, cli_results)
        if result.status == "ok"
    }
    if found_programs & set(_TRY_PROGRAMS):
        suggestions.append(
            "# Find out which of your models tags the test texts well "
            "(asks you once before it starts):\n" + TRY_COMMAND
        )
    else:
        for (binary, display, preset, _), result in zip(_CLI_TOOLS, cli_results):
            if result.status == "ok" and binary == "copilot":
                suggestions.append(
                    f"# Test {display}. Name the model, the program 'copilot' lists them:\n"
                    f"{TRY_COMMAND} --models {preset}:<model name>"
                )
                break
        else:
            for (env_var, provider, _), result in zip(_API_KEYS, api_key_results):
                if result.status == "ok":
                    suggestions.append(
                        f"# Test a model of {provider.title()}. Name the model, "
                        f"your {provider.title()} account lists them:\n"
                        f"{TRY_COMMAND} --models {provider}:<model name>"
                    )
                    break

    # 3. Compare cached results — only models that actually share documents.
    # Comparing disjoint caches aborts on the first missing document, so an
    # unchecked suggestion here sends people straight into a traceback.
    cached_models = [r.name for r in cache_results]
    if len(cached_models) >= 2:
        doc_ids = {m: cached_document_ids(m, cache_dir) for m in cached_models}
        comparable = [
            m for m in cached_models
            if any(
                other != m and doc_ids[m] & doc_ids[other]
                for other in cached_models
            )
        ]
        if len(comparable) >= 2:
            selected = comparable[:4]  # cap at 4 for readability
            shared = sorted(set.intersection(*(doc_ids[m] for m in selected)))
            model_list = ",".join(selected)
            # Name the shared documents outright: --subset would re-sample and
            # could pick documents no cache covers.
            suggestions.append(
                f'# Compare your cached results ({len(shared)} shared documents):\n'
                f'mhd-bench compare --models {model_list} \\\n'
                f'  --documents {",".join(shared)}'
            )
        else:
            suggestions.append(
                '# Cached models share no documents, so they cannot be compared.\n'
                '# Re-run evaluate for one of them on the same subset, e.g.:\n'
                '#   mhd-bench evaluate --adapter cli --preset claude --subset 8'
            )

    # 4. Nothing found at all
    if not suggestions:
        is_windows = sys.platform == "win32"
        export_cmd = "set GEMINI_API_KEY=your-key-here" if is_windows else "export GEMINI_API_KEY=your-key-here"
        suggestions.append(
            'No taggers detected. Quickest way to start:\n'
            '  1. Get a free Gemini API key: https://aistudio.google.com/apikey\n'
            '  2. pip install -e .  (once, in the benchmark folder)\n'
            f'  3. {export_cmd}\n'
            f'  4. {TRY_COMMAND} --models gemini:<model name from Google AI Studio>'
        )

    return suggestions


def run_all_checks(base: Path | None = None) -> dict:
    """Run all diagnostic checks. Returns dict with all results."""
    return {
        "python": check_python_version(),
        "corpus": check_corpus(base),
        "openai_sdk": check_openai_sdk(),
        "api_keys": check_api_keys(),
        "cli_tools": check_cli_tools(),
        "cache": check_cache_status(),
    }
