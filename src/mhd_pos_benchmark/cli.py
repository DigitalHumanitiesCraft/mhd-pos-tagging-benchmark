"""CLI entry point for mhd-bench."""

from __future__ import annotations

import json
import logging
import sys
from pathlib import Path

import click
from rich.console import Console
from rich.table import Table

console = Console()

ADAPTER_CHOICES = ["passthrough", "majority", "api", "cli"]
CLI_PRESETS = ["claude", "antigravity", "gemini", "codex", "copilot"]


def _resolve_corpus_dir(corpus_dir: Path | None, allow_extract: bool = True) -> Path:
    """Resolve corpus directory: use explicit path or auto-detect.

    An explicit directory is returned as is. With allow_extract, the bundled
    extract is the fallback when no corpus is passed or found. `_parse_and_map`
    loads a directory holding gold.jsonl with `load_gold` instead of parsing XML.
    """
    from mhd_pos_benchmark.data.gold_extract import is_gold_extract

    if corpus_dir is not None:
        if not corpus_dir.exists():
            raise click.UsageError(f"Corpus directory not found: {corpus_dir}")
        return corpus_dir

    from mhd_pos_benchmark.doctor import BUNDLED_EXTRACT, find_corpus_dir

    found = find_corpus_dir()
    if found is not None:
        console.print(f"Auto-detected corpus: [bold]{found}[/bold]")
        return found

    if allow_extract and is_gold_extract(BUNDLED_EXTRACT):
        return BUNDLED_EXTRACT

    raise click.UsageError(
        "Corpus directory not found. Either:\n"
        "  1. Pass it explicitly: mhd-bench evaluate /path/to/cora-xml/\n"
        "  2. Download from: https://www.linguistics.rub.de/rem/access/index.html\n"
        "     Extract so that ReM-v2.1_coraxml/ReM-v2.1_coraxml/cora-xml/*.xml exists"
    )


def _parse_and_map(
    corpus_dir: Path,
    subset: int | None = None,
    documents_arg: str | None = None,
):
    """Shared helper: parse corpus, map tags, optionally narrow the document set."""
    from mhd_pos_benchmark.data.rem_parser import parse_corpus
    from mhd_pos_benchmark.mapping.tagset_mapper import TagsetMapper

    if subset is not None and documents_arg:
        raise click.UsageError(
            "--subset and --documents are mutually exclusive.\n"
            "  --subset N     samples N documents (exploration)\n"
            "  --documents ID,ID  names them exactly (reproducible runs)"
        )

    from mhd_pos_benchmark.data.gold_extract import GoldExtractError, is_gold_extract, load_gold

    if is_gold_extract(corpus_dir):
        try:
            documents = load_gold(corpus_dir)
        except GoldExtractError as e:
            raise click.UsageError(f"Gold extract {corpus_dir} is not usable: {e}") from e
        from mhd_pos_benchmark.doctor import BUNDLED_EXTRACT

        kind = "bundled gold extract" if corpus_dir == BUNDLED_EXTRACT else "gold extract"
        console.print(
            f"Using the {kind} {corpus_dir.as_posix()} ({len(documents)} documents). "
            "Pass a corpus directory for the full ReM."
        )
    else:
        console.print(f"Parsing corpus from {corpus_dir}...")
        documents = parse_corpus(corpus_dir)
        console.print(f"Parsed {len(documents)} documents")

        mapper = TagsetMapper()
        for doc in documents:
            mapper.map_document(doc)

    if documents_arg:
        from mhd_pos_benchmark.data.subset import (
            describe_subset,
            parse_document_ids,
            select_by_ids,
        )

        ids = parse_document_ids(documents_arg)
        if not ids:
            raise click.UsageError("--documents was empty")
        try:
            documents = select_by_ids(documents, ids)
        except ValueError as e:
            raise click.UsageError(str(e)) from e
        console.print("\n[bold]Documents selected:[/bold]")
        console.print(describe_subset(documents))

    elif subset is not None:
        from mhd_pos_benchmark.data.subset import describe_subset, select_subset

        documents = select_subset(documents, n=subset)
        console.print("\n[bold]Subset selected:[/bold]")
        if len(documents) < subset:
            console.print(
                f"[yellow]Note: requested {subset} documents, "
                f"got {len(documents)} (genre-stratified sampling)[/yellow]"
            )
        console.print(describe_subset(documents))
        console.print(
            "[dim]For a run you intend to publish, pin the selection:[/dim]\n"
            f"[dim]  --documents {','.join(d.id for d in documents)}[/dim]"
        )

    return documents


def _resolve_api_key(api_key: str | None) -> str | None:
    """Resolve API key: prompt interactively, or return the provided value."""
    if api_key == "prompt":
        return click.prompt("API key", hide_input=True)
    return api_key


def _make_adapter(
    name: str,
    documents: list,
    api_key: str | None = None,
    cli_cmd: str | None = None,
    model: str | None = None,
    provider: str | None = None,
    api_base: str | None = None,
    preset: str | None = None,
    chunk_size: int | None = None,
    cache_dir: Path | None = None,
    reasoning_effort: str | None = None,
    split_on_mismatch: bool = False,
):
    """Instantiate an adapter by name."""
    if split_on_mismatch and name != "api":
        raise click.UsageError(
            "--split-on-mismatch is only available with --adapter api."
        )
    # Only pass chunk_size when set, so adapter defaults stay in one place
    chunk_kwargs = {} if chunk_size is None else {"chunk_size": chunk_size}
    if cache_dir is not None:
        chunk_kwargs["cache_dir"] = cache_dir
    if reasoning_effort is not None and not (name == "cli" and preset):
        raise click.UsageError(
            "--reasoning-effort needs --adapter cli with --preset codex or claude. "
            "For antigravity the level is part of the model ID "
            "(--model gemini-4-neon-medium)."
        )
    if name == "passthrough":
        from mhd_pos_benchmark.adapters.gold_passthrough import GoldPassthroughAdapter

        return GoldPassthroughAdapter()
    elif name == "majority":
        from mhd_pos_benchmark.adapters.majority_class import MajorityClassAdapter

        adapter = MajorityClassAdapter(documents)
        console.print(f"Majority tag: [bold]{adapter.majority_tag}[/bold]")
        return adapter
    elif name == "api":
        from mhd_pos_benchmark.adapters.generic_api import PROVIDERS, GenericApiAdapter

        effective_provider = provider or "openai"
        default_model = PROVIDERS.get(effective_provider, {}).get("default_model")
        if model is None and default_model:
            console.print(f"No --model specified, using default: [bold]{default_model}[/bold]")
        return GenericApiAdapter(
            provider=effective_provider,
            model=model,
            api_key=api_key,
            api_base=api_base,
            split_on_mismatch=split_on_mismatch,
            **chunk_kwargs,
        )
    elif name == "cli":
        from mhd_pos_benchmark.adapters.generic_cli import GenericCliAdapter

        if preset:
            from mhd_pos_benchmark.adapters.cli_presets import get_preset

            console.print(f"Using CLI preset: [bold]{preset}[/bold]")
            preset_config = get_preset(preset)
            if preset_config is not None and preset_config.caveat:
                console.print(f"[yellow]Note: {preset_config.caveat}[/yellow]")
            if (
                preset_config is not None
                and preset_config.reasoning_flags
                and reasoning_effort is None
            ):
                console.print(
                    f"[yellow]Warning: the reasoning level of '{preset}' is not pinned. "
                    f"The model's own default applies (the December GPT runs used "
                    f"medium from the user config unnoticed). "
                    f"Pin it with --reasoning-effort <level>.[/yellow]"
                )
            return GenericCliAdapter(
                preset=preset, model=model, model_name=model,
                reasoning_effort=reasoning_effort, **chunk_kwargs,
            )
        elif cli_cmd:
            return GenericCliAdapter(cli_cmd=cli_cmd, model_name=model, **chunk_kwargs)
        else:
            raise click.UsageError(
                "--adapter cli requires --preset or --cli-cmd.\n"
                f"  Presets: {', '.join(CLI_PRESETS)}\n"
                "  Example: --adapter cli --preset claude --model claude-opus-5-5\n"
                "  Example: --adapter cli --cli-cmd \"my-tool --flag\""
            )
    else:
        # Smart suggestions for common mistakes
        suggestions = {
            "gemini": "--adapter api --provider gemini  or  --adapter cli --preset gemini",
            "antigravity": "--adapter cli --preset antigravity",
            "openai": "--adapter api --provider openai",
            "mistral": "--adapter api --provider mistral",
            "groq": "--adapter api --provider groq",
            "claude": "--adapter cli --preset claude",
            "codex": "--adapter cli --preset codex",
            "copilot": "--adapter cli --preset copilot",
            "gpt-5.6": "--adapter api --provider openai --model gpt-5.6",
            "gpt": "--adapter api --provider openai",
            "opus": "--adapter cli --preset claude --model claude-opus-5-5",
            "sonnet": "--adapter cli --preset claude --model claude-sonnet-5-5",
            "llama": "--adapter api --api-base http://localhost:11434/v1 --model llama3",
        }
        hint = suggestions.get(name.lower(), "")
        msg = f"Unknown adapter: {name}. Valid adapters: {', '.join(ADAPTER_CHOICES)}."
        if hint:
            msg += f"\n  Did you mean: {hint}"
        msg += "\n  Run 'mhd-bench doctor' to see available tools."
        raise click.UsageError(msg)


def use_utf8_output() -> None:
    """Write stdout and stderr as UTF-8, whatever the console or a redirect says.

    Windows gives a redirected stream the legacy code page (cp1252), which has
    no check mark, no arrow and no long dash. A message with one of them then
    ended the command with a UnicodeEncodeError. Characters that still cannot
    be written are replaced, never fatal.
    """
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            reconfigure(encoding="utf-8", errors="replace")


class _Utf8Group(click.Group):
    """The command group of the program: sets up UTF-8 output before anything runs."""

    def main(self, *args, **kwargs):
        use_utf8_output()
        return super().main(*args, **kwargs)


@click.group(cls=_Utf8Group)
@click.version_option(package_name="mhd-pos-benchmark")
def cli() -> None:
    """MHD POS Tagging Benchmark — evaluate POS taggers against ReM ground truth."""


@cli.command()
@click.argument("corpus_dir", type=click.Path(path_type=Path), default=None, required=False)
@click.option("--stats", is_flag=True, help="Show corpus statistics")
def parse(corpus_dir: Path | None, stats: bool) -> None:
    """Parse ReM CORA-XML files and optionally show statistics."""
    from mhd_pos_benchmark.data.rem_parser import parse_corpus

    corpus_dir = _resolve_corpus_dir(corpus_dir, allow_extract=False)
    documents = parse_corpus(corpus_dir)
    console.print(f"Parsed {len(documents)} documents")

    if stats:
        total_tokens = sum(len(d.tokens) for d in documents)
        table = Table(title="Corpus Statistics")
        table.add_column("Metric", style="bold")
        table.add_column("Value", justify="right")
        table.add_row("Documents", str(len(documents)))
        table.add_row("Total tokens (tok_anno)", str(total_tokens))
        table.add_row(
            "Avg tokens/document",
            f"{total_tokens / len(documents):.0f}" if documents else "0",
        )

        pos_counts: dict[str, int] = {}
        for doc in documents:
            for token in doc.tokens:
                pos_counts[token.pos_hits] = pos_counts.get(token.pos_hits, 0) + 1

        table.add_row("Unique HiTS tags", str(len(pos_counts)))
        console.print(table)

        tag_table = Table(title="\nTop 20 HiTS Tags")
        tag_table.add_column("Tag", style="bold")
        tag_table.add_column("Count", justify="right")
        tag_table.add_column("%", justify="right")
        for tag, count in sorted(pos_counts.items(), key=lambda x: -x[1])[:20]:
            tag_table.add_row(tag, str(count), f"{count / total_tokens:.1%}")
        console.print(tag_table)


@cli.command()
@click.option(
    "--corpus-dir",
    type=click.Path(exists=True, path_type=Path),
    default=None,
    help="Corpus directory (for --validate)",
)
@click.option("--validate", is_flag=True, help="Check all corpus tags have mappings")
def mapping(corpus_dir: Path | None, validate: bool) -> None:
    """Show or validate the HiTS -> MHDBDB tagset mapping."""
    from mhd_pos_benchmark.mapping.tagset_mapper import TagsetMapper

    mapper = TagsetMapper()

    if validate:
        from mhd_pos_benchmark.data.rem_parser import parse_corpus

        corpus_dir = _resolve_corpus_dir(corpus_dir, allow_extract=False)
        documents = parse_corpus(corpus_dir)
        unmapped = mapper.find_unmapped(documents)

        if unmapped:
            console.print(f"[red]Found {len(unmapped)} unmapped HiTS tags:[/red]")
            for tag, count in unmapped.items():
                console.print(f"  {tag}: {count} occurrences")
            raise SystemExit(1)
        else:
            console.print("[green]All HiTS tags in corpus have mappings.[/green]")
    else:
        table = Table(title="HiTS -> MHDBDB Mapping")
        table.add_column("HiTS", style="bold")
        table.add_column("MHDBDB")
        for hits, mhdbdb in sorted(mapper.mappings.items()):
            table.add_row(hits, str(mhdbdb) if mhdbdb else "[dim]excluded[/dim]")
        console.print(table)


@cli.command()
@click.argument("corpus_dir", type=click.Path(path_type=Path), default=None, required=False)
@click.option(
    "--adapter",
    type=click.Choice(ADAPTER_CHOICES),
    default="passthrough",
    help="Model adapter to use",
)
@click.option(
    "--subset",
    type=int,
    default=None,
    help="Evaluate on N representative documents (for prototyping)",
)
@click.option(
    "--documents",
    "documents_arg",
    type=str,
    default=None,
    help="Evaluate exactly these document IDs, e.g. 'M033,M174,M040'. "
         "Use this instead of --subset for runs you intend to publish.",
)
@click.option(
    "--chunk-size",
    type=int,
    default=None,
    help="Tokens per model call (default 200). Larger chunks mean fewer calls "
         "and less harness overhead, but every chunk must come back with exactly "
         "as many tags as it had tokens. Changing this invalidates cached results.",
)
@click.option(
    "--output",
    type=click.Path(path_type=Path),
    default=None,
    help="Save JSON results to this path",
)
@click.option(
    "--api-key",
    type=str,
    default=None,
    is_flag=False,
    flag_value="prompt",
    help="API key for the adapter. Pass a value, or use bare --api-key to enter interactively (masked).",
)
@click.option("-v", "--verbose", is_flag=True, help="Enable debug logging")
@click.option(
    "--continue-on-error",
    is_flag=True,
    help="Skip documents that fail instead of aborting the run",
)
@click.option(
    "--cli-cmd",
    type=str,
    default=None,
    help="CLI command for --adapter cli (e.g. 'gemini -p', 'codex exec', 'copilot -p -s').",
)
@click.option(
    "--model",
    "model_name",
    type=str,
    default=None,
    help="Model name for display/caching (e.g. 'claude-opus-5-5', 'gemini-3.1-pro-preview').",
)
@click.option(
    "--provider",
    type=click.Choice(["openai", "gemini", "mistral", "groq", "ollama"]),
    default=None,
    help="API provider for --adapter api (default: openai).",
)
@click.option(
    "--api-base",
    type=str,
    default=None,
    help="Custom API base URL (e.g. 'http://localhost:11434/v1' for ollama).",
)
@click.option(
    "--preset",
    type=str,
    default=None,
    help="CLI preset for --adapter cli (claude, gemini, codex, copilot). Knows flags, output format, etc.",
)
@click.option(
    "--cache-dir",
    type=click.Path(file_okay=False, path_type=Path),
    default=None,
    help="Where this run's predictions and run_metadata.json go, as "
    "<cache-dir>/<model>/ (default: results/). Give every new experiment its own. "
    "With --repeats: <cache-dir>/rep-<k>/<model>/.",
)
@click.option(
    "--repeats",
    type=click.IntRange(min=1),
    default=None,
    help="Run the whole evaluation N times, each repetition complete and in its own "
    "<cache-dir>/rep-<k>/<model>/ with its own run_metadata.json, then summarise how "
    "far the runs scatter. Needs a model adapter (api, cli). A repetition whose "
    "cache is already complete is served from it, which resumes an interrupted run.",
)
@click.option(
    "--reasoning-effort",
    type=str,
    default=None,
    help="Pin the reasoning level of a CLI preset that has a flag for it (codex, claude), "
    "e.g. medium. Not checked against a list, the CLI owns that. Part of the cache "
    "identity and recorded in run_metadata.json. Without it the CLI default applies.",
)
@click.option(
    "--split-on-mismatch",
    is_flag=True,
    help="API adapter only: when a chunk still returns the wrong number of tags "
    "after the retries, halve it and send each half again, down to single words. "
    "For small local models. A different protocol: part of the cache identity and "
    "recorded in run_metadata.json together with the number of splits.",
)
def evaluate(
    corpus_dir: Path | None,
    cache_dir: Path | None,
    adapter: str,
    subset: int | None,
    documents_arg: str | None,
    chunk_size: int | None,
    output: Path | None,
    api_key: str | None,
    verbose: bool,
    continue_on_error: bool,
    cli_cmd: str | None,
    model_name: str | None,
    provider: str | None,
    api_base: str | None,
    preset: str | None,
    repeats: int | None,
    reasoning_effort: str | None,
    split_on_mismatch: bool,
) -> None:
    """Run evaluation pipeline on the corpus."""
    from rich.progress import Progress

    from mhd_pos_benchmark.adapters.run_metadata import record_run
    from mhd_pos_benchmark.evaluation.comparator import align_corpus
    from mhd_pos_benchmark.evaluation.metrics import compute_metrics
    from mhd_pos_benchmark.evaluation.report import print_report, result_to_dict, save_json

    if verbose:
        logging.basicConfig(level=logging.DEBUG)

    if repeats is not None and adapter not in ("api", "cli"):
        raise click.UsageError(
            f"--repeats needs a model adapter (api or cli), not '{adapter}': "
            "a baseline makes no model call, so there is no variance to measure."
        )

    corpus_dir = _resolve_corpus_dir(corpus_dir)
    api_key = _resolve_api_key(api_key)
    documents = _parse_and_map(corpus_dir, subset, documents_arg)

    def run_once(run_cache_dir: Path | None):
        try:
            model = _make_adapter(
                adapter, documents, api_key=api_key, cli_cmd=cli_cmd, model=model_name,
                provider=provider, api_base=api_base, preset=preset,
                chunk_size=chunk_size, cache_dir=run_cache_dir,
                reasoning_effort=reasoning_effort,
                split_on_mismatch=split_on_mismatch,
            )
        except ValueError as e:
            raise click.UsageError(str(e)) from e
        try:
            console.print(f"\nRunning evaluation with adapter: [bold]{model.name}[/bold]...")
            with record_run(model):
                with Progress(console=console) as progress:
                    task = progress.add_task("Evaluating", total=len(documents))
                    alignments = align_corpus(
                        documents, model,
                        continue_on_error=continue_on_error,
                        progress_callback=lambda: progress.advance(task),
                    )
            result = compute_metrics(alignments, model.name)
            print_report(result, console)
            return result, alignments
        finally:
            close = getattr(model, "close", None)
            if close is not None:
                close()

    if repeats is None:
        result, _ = run_once(cache_dir)
        if output:
            save_json(result, output)
            console.print(f"\nResults saved to {output}")
        return

    base = cache_dir or Path("results")
    names: list[str] = []
    results = []
    alignments_by_run = []
    for k in range(1, repeats + 1):
        console.print(f"\n[bold]Repetition {k} of {repeats}[/bold] ({REPEAT_PREFIX}{k})")
        result, alignments = run_once(base / f"{REPEAT_PREFIX}{k}")
        names.append(f"{REPEAT_PREFIX}{k}")
        results.append(result)
        alignments_by_run.append(alignments)

    summary = _print_repeats_summary(names, alignments_by_run) if repeats >= 2 else None
    if summary is None:
        console.print("\n[dim]One repetition: no variance to summarise.[/dim]")
    if output:
        _write_json(output, {
            "repeats": [result_to_dict(r) for r in results],
            "summary": summary,
        })
        console.print(f"\nResults saved to {output}")


REPEAT_PREFIX = "rep-"


def _write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)


def _print_repeats_summary(names: list[str], alignments_by_run: list[list]) -> dict:
    """Summarise repeated runs, print the lines, and return the summary."""
    from mhd_pos_benchmark.evaluation.repeats import format_summary, summarize_repeats

    try:
        summary = summarize_repeats(names, alignments_by_run)
    except ValueError as e:
        raise click.UsageError(f"Cannot summarise the repetitions: {e}") from e
    console.print()
    for line in format_summary(summary):
        console.print(line, markup=False, highlight=False)
    return summary


@cli.command()
@click.argument("corpus_dir", type=click.Path(path_type=Path), default=None, required=False)
@click.option(
    "--cache-dir",
    type=click.Path(exists=True, file_okay=False, path_type=Path),
    required=True,
    help="Directory holding rep-1, rep-2, ... as written by 'evaluate --repeats'.",
)
@click.option("--model", "model_name", required=True, help="Model name (cache subfolder).")
@click.option("--subset", type=int, default=None, help="Evaluate on N sampled documents.")
@click.option(
    "--documents", "documents_arg", default=None,
    help="Comma-separated document IDs. Must be covered by every repetition.",
)
@click.option(
    "--output",
    type=click.Path(path_type=Path),
    default=None,
    help="Save the summary and the per-repetition results as JSON.",
)
def repeats(
    corpus_dir: Path | None,
    cache_dir: Path,
    model_name: str,
    subset: int | None,
    documents_arg: str | None,
    output: Path | None,
) -> None:
    """Summarise run-to-run variance from stored repetitions, without a model call.

    Reads <cache-dir>/rep-<k>/<model>/predictions.jsonl for k = 1..N. Fewer than
    two repetitions, a gap in the numbering, a repetition that lacks a document
    or has another length, and repetitions made under different configs are
    errors.
    """
    from mhd_pos_benchmark.adapters.cached import CachedAdapter
    from mhd_pos_benchmark.evaluation.comparator import align_corpus
    from mhd_pos_benchmark.evaluation.metrics import compute_metrics
    from mhd_pos_benchmark.evaluation.report import result_to_dict

    found: dict[int, Path] = {}
    for d in cache_dir.iterdir():
        if d.is_dir() and d.name.startswith(REPEAT_PREFIX):
            suffix = d.name[len(REPEAT_PREFIX):]
            if not (suffix.isascii() and suffix.isdigit() and int(suffix) >= 1):
                raise click.UsageError(f"Unexpected directory {d}: not rep-<k> with k >= 1.")
            found[int(suffix)] = d
    if len(found) < 2:
        raise click.UsageError(
            f"Need at least 2 repetitions in {cache_dir}, found {len(found)}."
        )
    expected = list(range(1, max(found) + 1))
    if sorted(found) != expected:
        missing = [f"{REPEAT_PREFIX}{k}" for k in expected if k not in found]
        raise click.UsageError(f"Repetitions are not contiguous, missing: {', '.join(missing)}.")

    corpus_dir = _resolve_corpus_dir(corpus_dir)
    documents = _parse_and_map(corpus_dir, subset, documents_arg)

    names: list[str] = []
    results = []
    alignments_by_run = []
    config_by_rep: dict[str, set] = {}
    for k in expected:
        rep = f"{REPEAT_PREFIX}{k}"
        try:
            adapter = CachedAdapter(model_name, found[k])
        except FileNotFoundError as e:
            raise click.UsageError(f"{rep}: {e}") from e
        try:
            alignments = align_corpus(documents, adapter)
        except ValueError as e:
            raise click.UsageError(f"{rep} is incomplete: {e}") from e
        config_by_rep[rep] = adapter.config_hashes
        names.append(rep)
        results.append(compute_metrics(alignments, rep))
        alignments_by_run.append(alignments)

    if len({frozenset(h) for h in config_by_rep.values()}) > 1:
        shown = "; ".join(
            f"{rep}: {', '.join(sorted(h or 'pre-hash' for h in hashes))}"
            for rep, hashes in config_by_rep.items()
        )
        raise click.UsageError(
            f"The repetitions were made under different configs ({shown}). "
            "That is no repetition of one experiment."
        )

    summary = _print_repeats_summary(names, alignments_by_run)
    if output:
        _write_json(output, {
            "repeats": [result_to_dict(r) for r in results],
            "summary": summary,
        })
        console.print(f"\nSummary saved to {output}")


@cli.command()
@click.argument("corpus_dir", type=click.Path(path_type=Path), default=None, required=False)
@click.option(
    "--adapters",
    type=str,
    default=None,
    help="Comma-separated adapter names to run live (e.g. 'passthrough,majority').",
)
@click.option(
    "--models",
    type=str,
    default=None,
    help="Comma-separated model names to compare from cache (e.g. 'claude-opus-5-5,gemini-3.1-pro-preview').",
)
@click.option(
    "--cache-dir",
    type=click.Path(exists=True, file_okay=False, path_type=Path),
    default=None,
    help="Directory holding <model>/predictions.jsonl for --models "
         "(default: results/). Use runs/paper-2026-12 for the frozen runs.",
)
@click.option(
    "--subset",
    type=int,
    default=None,
    help="Evaluate on N representative documents",
)
@click.option(
    "--documents",
    "documents_arg",
    type=str,
    default=None,
    help="Compare on exactly these document IDs, e.g. 'M033,M174,M040'. "
         "Use the IDs the cached runs actually cover (mhd-bench doctor lists them).",
)
@click.option(
    "--chunk-size",
    type=int,
    default=None,
    help="Tokens per model call for live adapters (default 200).",
)
@click.option(
    "--output",
    type=click.Path(path_type=Path),
    default=None,
    help="Save JSON comparison to this path",
)
@click.option(
    "--api-key",
    type=str,
    default=None,
    is_flag=False,
    flag_value="prompt",
    help="API key for API-based adapters. Pass a value, or use bare --api-key to enter interactively (masked).",
)
@click.option("-v", "--verbose", is_flag=True, help="Enable debug logging")
@click.option(
    "--continue-on-error",
    is_flag=True,
    help="Skip documents that fail instead of aborting the run",
)
@click.option(
    "--cli-cmd",
    type=str,
    default=None,
    help="CLI command for 'cli' adapter entries (e.g. 'gemini -p').",
)
@click.option(
    "--model",
    "model_name",
    type=str,
    default=None,
    help="Model name for display/caching.",
)
@click.option(
    "--provider",
    type=click.Choice(["openai", "gemini", "mistral", "groq", "ollama"]),
    default=None,
    help="API provider for 'api' adapter entries.",
)
@click.option(
    "--api-base",
    type=str,
    default=None,
    help="Custom API base URL.",
)
@click.option(
    "--preset",
    type=str,
    default=None,
    help="CLI preset for 'cli' adapter entries (claude, gemini, codex, copilot).",
)
@click.option(
    "--reasoning-effort",
    type=str,
    default=None,
    help="Pin the reasoning level of a live CLI preset that has a flag for it "
    "(codex, claude).",
)
@click.option(
    "--stats",
    is_flag=True,
    help="Add Wilson and sentence-bootstrap intervals, exact McNemar, Holm correction, "
    "and per-document consistency.",
)
@click.option(
    "--gold",
    "gold_mode",
    type=click.Choice(["raw", "va-excluded"]),
    default="raw",
    show_default=True,
    help="For --stats: 'va-excluded' drops the auxiliary tokens (HiTS VA*), whose "
    "gold tag VEX also covers copula and full-verb uses.",
)
@click.option(
    "--contrasts",
    "contrasts_arg",
    default=None,
    help="For --stats: planned pairs across configurations, e.g. 'a-c2000:a,b-c2000:b'.",
)
@click.option(
    "--resamples",
    type=click.IntRange(min=1),
    default=10_000,
    show_default=True,
    help="For --stats: bootstrap resamples.",
)
def compare(
    corpus_dir: Path | None,
    adapters: str | None,
    models: str | None,
    cache_dir: Path | None,
    subset: int | None,
    documents_arg: str | None,
    chunk_size: int | None,
    output: Path | None,
    api_key: str | None,
    verbose: bool,
    continue_on_error: bool,
    cli_cmd: str | None,
    model_name: str | None,
    provider: str | None,
    api_base: str | None,
    preset: str | None,
    reasoning_effort: str | None,
    stats: bool,
    gold_mode: str,
    contrasts_arg: str | None,
    resamples: int,
) -> None:
    """Compare multiple models side-by-side.

    Two modes:

    \b
    1. --models: Compare cached results from previous evaluate runs (recommended).
       mhd-bench compare corpus/ --models claude-opus-5-5,gemini-3.1-pro-preview

    \b
    2. --adapters: Run adapters live and compare (for baselines or single-config adapters).
       mhd-bench compare corpus/ --adapters passthrough,majority

    Both flags can be combined to mix cached and live results.

    \b
    --stats adds confidence intervals and paired tests. All pairs of runs with
    the same configuration are one Holm family. Name planned pairs across
    configurations with --contrasts a:b,c:d; other cross-configuration pairs
    are not tested.
    """
    import json

    from rich.progress import Progress

    from mhd_pos_benchmark.evaluation.comparator import align_corpus, coverage_mismatch
    from mhd_pos_benchmark.evaluation.metrics import EvaluationResult, compute_metrics
    from mhd_pos_benchmark.evaluation.report import print_report

    if not adapters and not models:
        raise click.UsageError("Provide --adapters, --models, or both.")

    if verbose:
        logging.basicConfig(level=logging.DEBUG)

    corpus_dir = _resolve_corpus_dir(corpus_dir)
    api_key = _resolve_api_key(api_key)
    documents = _parse_and_map(corpus_dir, subset, documents_arg)

    results: list[EvaluationResult] = []
    alignments_by_run: dict[str, list] = {}
    group_by_run: dict[str, str] = {}

    # 1. Cached models (from previous evaluate runs)
    if models:
        from mhd_pos_benchmark.adapters.cached import CachedAdapter

        model_names = [m.strip() for m in models.split(",")]
        config_by_model: dict[str, set[str | None]] = {}
        for mname in model_names:
            try:
                cached_adapter = CachedAdapter(mname, cache_dir)
            except FileNotFoundError as e:
                raise click.UsageError(str(e)) from e
            config_by_model[mname] = cached_adapter.config_hashes
            console.print(f"\nLoading cached results: [bold]{mname}[/bold]...")
            with Progress(console=console) as progress:
                task = progress.add_task(f"Loading {mname}", total=len(documents))
                alignments = align_corpus(
                    documents, cached_adapter,
                    continue_on_error=continue_on_error,
                    progress_callback=lambda: progress.advance(task),
                )
            result = compute_metrics(alignments, mname)
            results.append(result)
            alignments_by_run[mname] = alignments
            group_by_run[mname] = "config " + "+".join(
                sorted(h or "pre-hash" for h in cached_adapter.config_hashes)
            )
            print_report(result, console)

    # 2. Live adapters (baselines or single-config)
    if adapters:
        adapter_names = [a.strip() for a in adapters.split(",")]
        for name in adapter_names:
            try:
                model = _make_adapter(
                    name, documents, api_key=api_key, cli_cmd=cli_cmd, model=model_name,
                    provider=provider, api_base=api_base, preset=preset,
                    chunk_size=chunk_size,
                    reasoning_effort=reasoning_effort,
                )
            except ValueError as e:
                raise click.UsageError(str(e)) from e
            try:
                console.print(f"\nRunning:[bold]{model.name}[/bold]...")
                with Progress(console=console) as progress:
                    task = progress.add_task(f"Evaluating {model.name}", total=len(documents))
                    alignments = align_corpus(
                        documents, model,
                        continue_on_error=continue_on_error,
                        progress_callback=lambda: progress.advance(task),
                    )
                result = compute_metrics(alignments, model.name)
                results.append(result)
                alignments_by_run[model.name] = alignments
                group_by_run[model.name] = "live"
                print_report(result, console)
            finally:
                close = getattr(model, "close", None)
                if close is not None:
                    close()

    # Cached runs carry the settings they were produced under. Chunk size alone
    # shifted accuracy by 1.5 points in testing, so mixing configurations
    # produces a table whose columns are not the same experiment.
    if models:
        distinct = {h for hashes in config_by_model.values() for h in hashes}
        if len(distinct) > 1:
            console.print(
                "\n[yellow]Warning: these cached results were produced under "
                "different settings (chunk size, prompt, or temperature). "
                "The numbers are not a like-for-like comparison.[/yellow]"
            )
            for mname, hashes in config_by_model.items():
                shown = ", ".join(sorted(h or "pre-hash" for h in hashes))
                console.print(f"  [yellow]{mname}: config {shown}[/yellow]")
            console.print(
                "  [dim]Re-run the odd one out with the same --chunk-size, "
                "or delete its cache directory to re-tag it.[/dim]"
            )

    mismatch = coverage_mismatch(
        {r.adapter_name: set(r.document_ids) for r in results}
    )
    if mismatch is not None:
        extras, shared = mismatch
        console.print(
            "\n[yellow]Warning: these models were not scored on the same "
            "documents, so the numbers are not directly comparable.[/yellow]"
        )
        for r in results:
            extra = extras.get(r.adapter_name, [])
            console.print(
                f"  [yellow]{r.adapter_name}: {len(r.document_ids)} documents"
                + (f" (not shared: {', '.join(extra)})" if extra else "")
                + "[/yellow]"
            )
        if shared:
            console.print(
                "  [dim]For a like-for-like comparison, re-run with:[/dim]\n"
                f"  [dim]--documents {','.join(shared)}[/dim]"
            )
        else:
            console.print(
                "  [yellow]No shared documents at all: this table compares "
                "nothing.[/yellow]"
            )

    # Side-by-side summary
    console.print("\n[bold]Comparison Summary[/bold]\n")
    cmp_table = Table(title="Head-to-Head")
    cmp_table.add_column("Metric", style="bold")
    for r in results:
        cmp_table.add_column(r.adapter_name, justify="right")

    cmp_table.add_row("Accuracy", *[f"{r.accuracy:.4f}" for r in results])
    cmp_table.add_row("Macro-F1", *[f"{r.macro_f1:.4f}" for r in results])
    cmp_table.add_row("Micro-F1", *[f"{r.micro_f1:.4f}" for r in results])
    cmp_table.add_row("Evaluated tokens", *[str(r.evaluated_tokens) for r in results])
    console.print(cmp_table)

    # Per-tag comparison
    all_tags = sorted({tm.tag for r in results for tm in r.per_tag})
    tag_table = Table(title="\nPer-Tag F1 Comparison")
    tag_table.add_column("Tag", style="bold")
    for r in results:
        tag_table.add_column(r.adapter_name, justify="right")

    for tag in all_tags:
        row = [tag]
        for r in results:
            f1 = next((tm.f1 for tm in r.per_tag if tm.tag == tag), 0.0)
            row.append(f"{f1:.4f}")
        tag_table.add_row(*row)
    console.print(tag_table)

    stats_result = None
    if stats:
        stats_result = _run_stats(
            documents, alignments_by_run, group_by_run, gold_mode, contrasts_arg, resamples
        )

    if output:
        comparison = {
            "adapters": [
                {
                    "name": r.adapter_name,
                    "accuracy": r.accuracy,
                    "macro_f1": r.macro_f1,
                    "micro_f1": r.micro_f1,
                    "evaluated_tokens": r.evaluated_tokens,
                    "document_ids": r.document_ids,
                }
                for r in results
            ]
        }
        if stats_result is not None:
            comparison["stats"] = stats_result
        output.parent.mkdir(parents=True, exist_ok=True)
        with open(output, "w", encoding="utf-8", newline="\n") as f:
            json.dump(comparison, f, indent=2, ensure_ascii=False)
        console.print(f"\nComparison saved to {output}")


def _run_stats(
    documents: list,
    alignments_by_run: dict[str, list],
    group_by_run: dict[str, str],
    gold_mode: str,
    contrasts_arg: str | None,
    resamples: int,
) -> dict:
    """Compute and print the --stats section of `compare`."""
    from mhd_pos_benchmark.evaluation.significance import MAX_SIGN_FLIP_CLUSTERS
    from mhd_pos_benchmark.evaluation.stats_report import analyse, build_frame, correctness

    if len(alignments_by_run) < 2:
        raise click.UsageError("--stats needs at least two runs.")
    contrasts: list[tuple[str, str]] = []
    for item in (contrasts_arg or "").split(","):
        if not item.strip():
            continue
        parts = [p.strip() for p in item.split(":")]
        if len(parts) != 2 or not all(parts):
            raise click.UsageError(f"--contrasts: expected 'a:b', got '{item}'")
        contrasts.append((parts[0], parts[1]))

    # Only documents every run was scored on can be paired.
    covered = [
        {a.document_id for a in alignments} for alignments in alignments_by_run.values()
    ]
    shared = set.intersection(*covered)
    docs = [d for d in documents if d.id in shared]
    try:
        frame = build_frame(docs, gold_mode)
        runs = {
            name: correctness(frame, [a for a in alignments if a.document_id in shared])
            for name, alignments in alignments_by_run.items()
        }
        console.print(
            f"\nComputing statistics ({len(frame)} tokens, {resamples} resamples)..."
        )
        result = analyse(runs, frame, group_by_run, contrasts, n_resamples=resamples)
    except ValueError as e:
        raise click.UsageError(f"--stats: {e}") from e
    result["gold"] = gold_mode
    result["document_ids"] = [d.id for d in docs]

    def pct(x: float) -> str:
        return f"{100 * x:.2f}"

    def pval(p: float) -> str:
        return "<0.0001" if p < 0.0001 else f"{p:.4f}"

    title = (
        f"Accuracy with 95% intervals: {result['tokens']} tokens, "
        f"{result['sentences']} sentences, {result['documents']} documents, gold={gold_mode}"
    )
    run_table = Table(title=title)
    for col in ("Run", "Group", "Correct", "Acc %", "Wilson (tokens)", "Bootstrap (sentences)"):
        run_table.add_column(col, justify="left" if col in ("Run", "Group") else "right")
    for r in result["runs"]:
        run_table.add_row(
            r["name"], r["group"], f"{r['correct']}/{r['tokens']}", pct(r["accuracy"]),
            f"{pct(r['wilson_ci'][0])} to {pct(r['wilson_ci'][1])}",
            f"{pct(r['sentence_ci'][0])} to {pct(r['sentence_ci'][1])}",
        )
    console.print(run_table)

    for family in result["families"]:
        rows = family["pairs"]
        n_robust = sum(r["robust"] for r in rows)
        table = Table(
            title=f"\nFamily '{family['family']}': {len(rows)} pairs, "
            f"{n_robust} of {len(rows)} hold after Holm at token and sentence level"
        )
        for col in ("A (better)", "B", "Diff pp", "A only/B only", "p McNemar", "Holm token",
                    "p sentence", "Holm sentence", "Docs A/B/tie", "p sign-flip", "Holds"):
            table.add_column(col, justify="left" if col in ("A (better)", "B") else "right")
        for r in sorted(rows, key=lambda r: r["holm_token"]):
            table.add_row(
                r["a"], r["b"], f"{100 * r['diff']:+.2f}", f"{r['n10']}/{r['n01']}",
                pval(r["p_mcnemar"]), pval(r["holm_token"]),
                pval(r["p_sentence"]), pval(r["holm_sentence"]),
                "-" if r["p_sign_flip"] is None
                else f"{r['docs_a_better']}/{r['docs_b_better']}/{r['docs_tied']}",
                "-" if r["p_sign_flip"] is None else pval(r["p_sign_flip"]),
                "yes" if r["robust"] else "no",
            )
        console.print(table)
    untested = result["pairs_possible"] - result["pairs_tested"]
    console.print(
        f"[dim]{result['pairs_tested']} of {result['pairs_possible']} possible pairs tested"
        + (f", {untested} across configurations not tested (name them with --contrasts)"
           if untested else "")
        + (
            f". The sign-flip test is left out for {result['documents']} documents "
            f"(it needs 20 or fewer)"
            if result["documents"] > MAX_SIGN_FLIP_CLUSTERS
            else f". Smallest possible sign-flip p with {result['documents']} documents: "
            f"{2 / 2 ** result['documents']:.4f}"
        )
        + ". One run per configuration: the tests cover "
        "sampling of tokens and sentences, not run-to-run variance.[/dim]"
    )
    return result


@cli.command("vex-audit")
@click.argument("corpus_dir", type=click.Path(path_type=Path), default=None, required=False)
@click.option("--models", required=True, help="Comma-separated cached model names.")
@click.option(
    "--cache-dir",
    type=click.Path(exists=True, file_okay=False, path_type=Path),
    default=None,
    help="Directory holding <model>/predictions.jsonl (default: results/).",
)
@click.option("--subset", type=int, default=None, help="Evaluate on N sampled documents.")
@click.option(
    "--documents", "documents_arg", default=None,
    help="Comma-separated document IDs (reproducible alternative to --subset).",
)
@click.option(
    "--manual-labels",
    type=click.Path(exists=True, dir_okay=False, path_type=Path),
    default=None,
    help="CSV with document_id, token_id, label (VEX, VRB or open) for every VA* token. "
    "Adds a 'manual' reading next to the heuristic ones.",
)
@click.option(
    "--sheet",
    type=click.Path(dir_okay=False, path_type=Path),
    default=None,
    help="Write a blind annotation sheet (one row per VA* token with its sentence). "
    "Contains ReM text under CC BY-SA 4.0: do not commit it to this repository.",
)
@click.option(
    "--output",
    type=click.Path(path_type=Path),
    default=None,
    help="Save the audit as JSON (token IDs and classes, no text).",
)
def vex_audit(
    corpus_dir: Path | None,
    models: str,
    cache_dir: Path | None,
    subset: int | None,
    documents_arg: str | None,
    manual_labels: Path | None,
    sheet: Path | None,
    output: Path | None,
) -> None:
    """Split the VEX errors into guideline conflict and tagging error.

    ReM tags every form of haben, sîn and wërden as auxiliary (VA*), and the
    mapping turns that into VEX. The MHDBDB guideline, which the models are
    given, wants VEX only with a past participle. This command approximates
    that distinction from ReM's participle tags and sentence boundaries and
    reports accuracy under four readings. It is a heuristic, not gold.
    """
    import json

    from mhd_pos_benchmark.adapters.cached import CachedAdapter
    from mhd_pos_benchmark.evaluation.comparator import align_corpus
    from mhd_pos_benchmark.evaluation.vex_audit import (
        audit,
        read_manual_labels,
        write_annotation_sheet,
    )

    corpus_dir = _resolve_corpus_dir(corpus_dir)
    documents = _parse_and_map(corpus_dir, subset, documents_arg)

    alignments_by_run = {}
    for mname in [m.strip() for m in models.split(",") if m.strip()]:
        try:
            adapter = CachedAdapter(mname, cache_dir)
        except FileNotFoundError as e:
            raise click.UsageError(str(e)) from e
        alignments_by_run[mname] = align_corpus(documents, adapter)

    try:
        manual = read_manual_labels(manual_labels) if manual_labels else None
        result = audit(documents, alignments_by_run, manual)
    except ValueError as e:
        raise click.UsageError(str(e)) from e
    result["document_ids"] = [d.id for d in documents]

    n = result["va_tokens"]
    console.print(f"\n[bold]VA* tokens (gold VEX by mapping): {n}[/bold]")
    for rule, counts in result["classes"].items():
        parts = ", ".join(f"{label} {count}" for label, count in counts.items())
        console.print(f"  {rule}: {parts} (of {n})")
    console.print(
        f"  rule-a and rule-b disagree on {result['rules_disagree']} of {n} tokens"
    )

    split = Table(title="\nVA* tokens the run tagged VRB, split by rule-a class")
    for col in ("Run", "VA* tagged VRB", "on lexical (guideline conflict)",
                "on auxiliary (error)", "on open"):
        split.add_column(col, justify="left" if col == "Run" else "right")
    for r in result["runs"]:
        v = r["vex_to_vrb"]
        split.add_row(r["name"], f"{v['total']}/{n}", str(v["on_lexical"]),
                      str(v["on_auxiliary"]), str(v["on_open"]))
    console.print(split)

    acc = Table(title="\nAccuracy % under each reading (tokens counted in brackets)")
    acc.add_column("Run")
    for variant in result["variants"]:
        first = result["runs"][0]["variants"][variant]
        acc.add_column(f"{variant} ({first['tokens']})", justify="right")
    for r in result["runs"]:
        acc.add_row(r["name"], *[
            f"{100 * r['variants'][v]['accuracy']:.2f}" for v in result["variants"]
        ])
    console.print(acc)
    console.print(
        "[dim]rule-a, rule-b and upper-bound rest on a heuristic or on the model's own "
        "output. Do not rank or test on them; va-excluded is the assumption-free number.[/dim]"
    )

    if sheet:
        rows = write_annotation_sheet(documents, sheet)
        console.print(f"\nAnnotation sheet with {rows} rows written to {sheet}")
    if output:
        output.parent.mkdir(parents=True, exist_ok=True)
        with open(output, "w", encoding="utf-8", newline="\n") as f:
            json.dump(result, f, indent=2, ensure_ascii=False)
        console.print(f"Audit saved to {output}")


def _cached_tag_pairs(documents: list, frame, cache_dir: Path, model: str, label: str) -> list:
    """(gold, predicted) per frame token for one cached run, or a usage error."""
    from mhd_pos_benchmark.adapters.cached import CachedAdapter
    from mhd_pos_benchmark.evaluation.comparator import align_corpus
    from mhd_pos_benchmark.evaluation.stats_report import tag_pairs

    try:
        adapter = CachedAdapter(model, cache_dir)
        return tag_pairs(frame, align_corpus(documents, adapter))
    except (FileNotFoundError, ValueError) as e:
        raise click.UsageError(f"{label} '{model}' in {cache_dir}: {e}") from e


@cli.command()
@click.argument("corpus_dir", type=click.Path(path_type=Path), default=None, required=False)
@click.option("--models", required=True, help="Exactly two cached model names, 'a,b'.")
@click.option(
    "--cache-dir",
    type=click.Path(exists=True, file_okay=False, path_type=Path),
    required=True,
    help="Directory holding <model>/predictions.jsonl.",
)
@click.option(
    "--cache-dir-b",
    type=click.Path(exists=True, file_okay=False, path_type=Path),
    default=None,
    help="Read the second model from this directory instead (default: --cache-dir).",
)
@click.option(
    "--documents", "documents_arg", required=True,
    help="Comma-separated document IDs, e.g. 'M033,M174'.",
)
@click.option(
    "--gold",
    "gold_mode",
    type=click.Choice(["raw", "va-excluded"]),
    default="raw",
    show_default=True,
    help="'va-excluded' drops the auxiliary tokens (HiTS VA*), as in 'compare --stats'.",
)
@click.option(
    "--output",
    type=click.Path(path_type=Path),
    default=None,
    help="Save all numbers as JSON.",
)
def consensus(
    corpus_dir: Path | None,
    models: str,
    cache_dir: Path,
    cache_dir_b: Path | None,
    documents_arg: str,
    gold_mode: str,
    output: Path | None,
) -> None:
    """How often two models agree, and how often they are right when they do.

    Reads two cached runs (ideally from different model families) and counts
    the tokens with the same tag, the accuracy inside that agreement, and the
    disagreements. No model call.
    """
    from mhd_pos_benchmark.evaluation.consensus import consensus_report, format_consensus
    from mhd_pos_benchmark.evaluation.stats_report import build_frame

    names = [m.strip() for m in models.split(",") if m.strip()]
    if len(names) != 2:
        raise click.UsageError(f"--models needs exactly two names, got {len(names)}.")
    dir_b = cache_dir_b or cache_dir
    if names[0] == names[1] and dir_b == cache_dir:
        raise click.UsageError("The two models are the same run: same name, same directory.")

    corpus_dir = _resolve_corpus_dir(corpus_dir)
    documents = _parse_and_map(corpus_dir, None, documents_arg)
    try:
        frame = build_frame(documents, gold_mode)
    except ValueError as e:
        raise click.UsageError(str(e)) from e
    tags_a = _cached_tag_pairs(documents, frame, cache_dir, names[0], "Model")
    tags_b = _cached_tag_pairs(documents, frame, dir_b, names[1], "Model")
    try:
        result = consensus_report(frame, tags_a, tags_b, names[0], names[1])
    except ValueError as e:
        raise click.UsageError(str(e)) from e
    result["gold"] = gold_mode
    result["document_ids"] = [d.id for d in documents]
    result["cache_dirs"] = [str(cache_dir), str(dir_b)]

    console.print(f"\nConsensus of {names[0]} and {names[1]}, gold={gold_mode}")
    for line in format_consensus(result):
        console.print(line, markup=False, highlight=False)
    if output:
        _write_json(output, result)
        console.print(f"\nSaved to {output}")


@cli.command()
@click.argument("corpus_dir", type=click.Path(path_type=Path), default=None, required=False)
@click.option(
    "--before-dir",
    type=click.Path(exists=True, file_okay=False, path_type=Path),
    required=True,
    help="Directory holding the 'before' runs.",
)
@click.option(
    "--after-dir",
    type=click.Path(exists=True, file_okay=False, path_type=Path),
    required=True,
    help="Directory holding the 'after' runs.",
)
@click.option(
    "--pairs", required=True,
    help="Comma-separated 'before:after' model names, e.g. 'a:a-c2000,b:b-c2000'.",
)
@click.option(
    "--documents", "documents_arg", required=True,
    help="Comma-separated document IDs, e.g. 'M033,M174'.",
)
@click.option(
    "--gold",
    "gold_mode",
    type=click.Choice(["raw", "va-excluded"]),
    default="raw",
    show_default=True,
    help="'va-excluded' drops the auxiliary tokens (HiTS VA*), as in 'compare --stats'.",
)
@click.option(
    "--output",
    type=click.Path(path_type=Path),
    default=None,
    help="Save all numbers as JSON.",
)
def delta(
    corpus_dir: Path | None,
    before_dir: Path,
    after_dir: Path,
    pairs: str,
    documents_arg: str,
    gold_mode: str,
    output: Path | None,
) -> None:
    """What changed for the same model between two conditions, e.g. a parser fix.

    For every 'before:after' pair: accuracy before and after, tokens that
    changed (won, lost, wrong to other wrong) and an exact McNemar p, for all
    tokens and separately for the tokens whose form was truncated under input
    form version 1. No model call. The p-values are not Holm-corrected.
    """
    from mhd_pos_benchmark.evaluation.delta import delta_report, format_delta, truncated_flags
    from mhd_pos_benchmark.evaluation.stats_report import build_frame

    pair_list: list[tuple[str, str]] = []
    for item in pairs.split(","):
        if not item.strip():
            continue
        parts = [p.strip() for p in item.split(":")]
        if len(parts) != 2 or not all(parts):
            raise click.UsageError(f"--pairs: expected 'before:after', got '{item}'")
        pair_list.append((parts[0], parts[1]))
    if not pair_list:
        raise click.UsageError("--pairs was empty")

    corpus_dir = _resolve_corpus_dir(corpus_dir)
    documents = _parse_and_map(corpus_dir, None, documents_arg)
    try:
        frame = build_frame(documents, gold_mode)
    except ValueError as e:
        raise click.UsageError(str(e)) from e
    flags = truncated_flags(documents, gold_mode)

    loaded: dict[tuple[Path, str], list] = {}

    def tags(directory: Path, model: str, label: str) -> list:
        key = (directory, model)
        if key not in loaded:
            loaded[key] = _cached_tag_pairs(documents, frame, directory, model, label)
        return loaded[key]

    before_tags = [tags(before_dir, b, "Before run") for b, _ in pair_list]
    after_tags = [tags(after_dir, a, "After run") for _, a in pair_list]
    try:
        result = delta_report(frame, flags, pair_list, before_tags, after_tags)
    except ValueError as e:
        raise click.UsageError(str(e)) from e
    result["gold"] = gold_mode
    result["document_ids"] = [d.id for d in documents]
    result["cache_dirs"] = {"before": str(before_dir), "after": str(after_dir)}

    console.print(f"\nDelta, gold={gold_mode}")
    for line in format_delta(result):
        console.print(line, markup=False, highlight=False)
    if output:
        _write_json(output, result)
        console.print(f"\nSaved to {output}")


@cli.command("export-gold")
@click.argument("corpus_dir", type=click.Path(path_type=Path))
@click.option(
    "--documents", "documents_arg", required=True,
    help="Comma-separated document IDs to export, in the order they are stored.",
)
@click.option(
    "--out", "out_dir", type=click.Path(path_type=Path), default=Path("benchmark/v1"),
    show_default=True, help="Directory to write the extract to.",
)
def export_gold_cmd(corpus_dir: Path, documents_arg: str, out_dir: Path) -> None:
    """Write a gold extract (gold.jsonl, tokens.tsv, input.tsv, VERSION.json) from ReM."""
    from mhd_pos_benchmark.data.gold_extract import export_gold
    from mhd_pos_benchmark.data.subset import parse_document_ids

    if not corpus_dir.is_dir():
        raise click.UsageError(f"Corpus directory not found: {corpus_dir}")
    ids = parse_document_ids(documents_arg)
    if not ids:
        raise click.UsageError("--documents was empty")
    try:
        version = export_gold(corpus_dir, ids, out_dir)
    except (FileNotFoundError, ValueError) as e:
        raise click.UsageError(str(e)) from e

    table = Table(title=f"Gold extract written to {out_dir}")
    table.add_column("Document", style="bold")
    table.add_column("Tokens", justify="right")
    table.add_column("Evaluable", justify="right")
    for doc_id, c in version["tokens"]["per_document"].items():
        table.add_row(doc_id, str(c["total"]), str(c["evaluable"]))
    table.add_row("Total", str(version["tokens"]["total"]), str(version["tokens"]["evaluable"]))
    console.print(table)


@cli.command()
@click.argument("predictions", type=click.Path(path_type=Path, exists=True, dir_okay=False))
@click.option(
    "--gold", "gold_dir", type=click.Path(path_type=Path), default=Path("benchmark/v1"),
    show_default=True, help="Gold extract directory.",
)
@click.option(
    "--documents", "documents_arg", default=None,
    help="Score only these document IDs (default: every document of the extract).",
)
@click.option("--save-as", "save_as", default=None, help="Save the predictions under this name.")
@click.option(
    "--cache-dir", type=click.Path(path_type=Path), default=None,
    help="Parent directory for --save-as (default: results/).",
)
def score(
    predictions: Path,
    gold_dir: Path,
    documents_arg: str | None,
    save_as: str | None,
    cache_dir: Path | None,
) -> None:
    """Score a filled-in input.tsv (columns document_id, n, token_id, form, tag).

    Take benchmark/v1/input.tsv, add a `tag` column with one of the 16 MHDBDB
    tags per row, and run: mhd-bench score my-tagger.tsv
    """
    from mhd_pos_benchmark.data.gold_extract import GoldExtractError, load_gold
    from mhd_pos_benchmark.evaluation.comparator import align_corpus
    from mhd_pos_benchmark.evaluation.metrics import compute_metrics
    from mhd_pos_benchmark.evaluation.report import print_report
    from mhd_pos_benchmark.scoring import (
        PredictionsAdapter,
        PredictionsError,
        read_predictions,
        save_predictions,
        saved_run_path,
    )

    try:
        documents = load_gold(gold_dir)
    except GoldExtractError as e:
        raise click.UsageError(f"Gold extract {gold_dir} is not usable: {e}") from e
    not_selected: frozenset[str] = frozenset()
    if documents_arg is not None:
        from mhd_pos_benchmark.data.subset import parse_document_ids, select_by_ids

        ids = parse_document_ids(documents_arg)
        if not ids:
            raise click.UsageError("--documents was empty")
        in_gold = {d.id for d in documents}
        try:
            documents = select_by_ids(documents, ids)
        except ValueError as e:
            raise click.UsageError(str(e)) from e
        not_selected = frozenset(in_gold - {d.id for d in documents})

    if save_as is not None:
        target = saved_run_path(save_as, cache_dir)
        if target.exists():
            raise click.UsageError(
                f"{target} already exists. A saved run is never overwritten: "
                "pick another --save-as name."
            )

    try:
        tags = read_predictions(predictions, documents, not_selected)
    except PredictionsError as e:
        raise click.UsageError(str(e)) from e

    name = save_as or predictions.stem
    model = PredictionsAdapter(name, tags)
    alignments = align_corpus(documents, model)
    result = compute_metrics(alignments, name)
    print_report(result, console)

    if save_as is not None:
        saved = save_predictions(save_as, tags, cache_dir)
        console.print(f"\nPredictions saved to {saved}")


@cli.command("site-data")
@click.argument("corpus_dir", type=click.Path(path_type=Path), default=None, required=False)
@click.option(
    "--out",
    "out_dir",
    type=click.Path(file_okay=False, path_type=Path),
    default=Path("site/data"),
    show_default=True,
    help="Folder for the JSON files (created, JSON files of an earlier build are replaced).",
)
@click.option(
    "--runs-dir",
    type=click.Path(exists=True, file_okay=False, path_type=Path),
    default=Path("runs"),
    show_default=True,
    help="The frozen runs.",
)
def site_data(corpus_dir: Path | None, out_dir: Path, runs_dir: Path) -> None:
    """Build every number of the web page from the frozen runs. No model call.

    The page computes nothing except 'gold tag equals predicted tag'. Documents
    are always the eight pinned ones. Two builds on one machine are
    byte-identical. On another platform the last digits of a p-value can differ.
    """
    from mhd_pos_benchmark.evaluation.site_data import (
        PINNED_DOCUMENTS,
        build_payloads,
        write_site_data,
    )

    corpus_dir = _resolve_corpus_dir(corpus_dir)
    documents = _parse_and_map(corpus_dir, None, PINNED_DOCUMENTS)
    try:
        payloads = build_payloads(documents, runs_dir)
    except ValueError as e:
        raise click.UsageError(f"site-data: {e}") from e
    written = write_site_data(out_dir, payloads)
    size = sum(p.stat().st_size for p in written)
    console.print(f"\nWrote {len(written)} files ({size} bytes) to {out_dir.as_posix()}")


@cli.command()
def doctor() -> None:
    """Check prerequisites, detect available tools, suggest next steps."""
    from mhd_pos_benchmark.doctor import (
        check_api_keys,
        check_cache_status,
        check_cli_tools,
        check_corpus,
        check_isolation,
        check_openai_sdk,
        check_python_version,
        suggest_commands,
    )

    console.print("\n[bold]MHD POS Tagging Benchmark: System Check[/bold]\n")

    # Core checks
    for check in [check_python_version(), check_corpus(), check_openai_sdk()]:
        icon = {"ok": "[green]OK[/green]", "warn": "[yellow]WARN[/yellow]", "fail": "[red]FAIL[/red]"}[check.status]
        console.print(f"  {icon:>16s}  {check.name}: {check.message}")
        if check.fix_hint:
            for line in check.fix_hint.splitlines():
                console.print(f"           {line}")

    # CLI tools (compact). Words, not only symbols, so the text can be read in
    # a file or a screen reader.
    cli_results = check_cli_tools()
    cli_line = "  CLI Tools:  " + "  ".join(
        f"{r.name} [green]found[/green]" if r.status == "ok" else f"{r.name} [dim]missing[/dim]"
        for r in cli_results
    )
    console.print(f"\n{cli_line}")

    # Which of the found programs run without the user's own rules.
    isolation = check_isolation(cli_results)
    if isolation:
        console.print("\n  Isolation of the programs found:")
        for r in isolation:
            colour = "green" if r.status == "ok" else "yellow"
            console.print(f"    [{colour}]{r.name}: {r.message}[/{colour}]", soft_wrap=True)

    # A detected editor shim looks like a missing tool in the compact line above,
    # so spell out why it does not count as installed.
    for r in cli_results:
        if r.status == "warn" and "shim" in r.message:
            console.print(f"    [yellow]{r.name}: {r.message}[/yellow]")
            if r.fix_hint:
                console.print(f"    [dim]{r.fix_hint}[/dim]")

    # API keys (compact)
    api_results = check_api_keys()
    api_line = "  API Keys:   " + "  ".join(
        f"{r.name} [green]set[/green]" if r.status == "ok" else f"{r.name} [dim]not set[/dim]"
        for r in api_results
    )
    console.print(api_line)
    missing = next((r.name for r in api_results if r.status != "ok"), None)
    if missing:
        from mhd_pos_benchmark.adapters.generic_api import how_to_set_key

        console.print("  To set a key, for example:")
        console.print(f"    {how_to_set_key(missing)}", soft_wrap=True, markup=False, highlight=False)

    # Cache status
    cache_results = check_cache_status()
    if cache_results:
        cache_line = "  Cache:      " + ", ".join(f"{r.name} ({r.message})" for r in cache_results)
        console.print(f"\n{cache_line}")

    # Suggestions
    corpus_ok = check_corpus().status == "ok"
    suggestions = suggest_commands(cli_results, api_results, cache_results, corpus_ok)
    if suggestions:
        console.print("\n  [bold]Suggested next steps:[/bold]\n")
        for suggestion in suggestions:
            for line in suggestion.splitlines():
                console.print(f"    {line}")
            console.print()


def register_groups(root: click.Group, *groups: click.Group) -> None:
    """Add every command of each group to `root`.

    The command modules (cli_try, cli_tagging) keep their heavy imports inside
    their commands, so importing them here costs nothing.
    """
    for group in groups:
        for command in group.commands.values():
            root.add_command(command)


from mhd_pos_benchmark import cli_tagging, cli_try  # noqa: E402

register_groups(cli, cli_try.group, cli_tagging.group)


if __name__ == "__main__":
    # `python -m mhd_pos_benchmark.cli ...` used to exit 0 without doing anything.
    cli()
