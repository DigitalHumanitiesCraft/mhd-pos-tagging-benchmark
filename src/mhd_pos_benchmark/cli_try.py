"""Commands to try models on the researcher's own data (`try`, later `try --gold`).

The commands of this module are added to the main program by
cli.register_groups. Heavy imports (model adapters, the statistics, the test
texts) belong inside each command, so `mhd-bench --help` stays fast.

The logic is in `trial.py`. This module only reads the options, asks the one
question and prints. Every message is for a person who does not program: short,
English, the result first.
"""

from __future__ import annotations

import sys
from pathlib import Path

import click


@click.group()
def group() -> None:
    """Holder of the commands of this module. It is never run itself."""


def _stdin_is_terminal() -> bool:
    """Whether someone can answer a question. False in a pipe, a redirect or an agent.

    On Windows `isatty` says True for the null device (stdin from NUL), which is what
    a program started without input gets. The console check below says False there.
    """
    try:
        if sys.stdin is None or not sys.stdin.isatty():
            return False
    except (ValueError, OSError):
        return False
    if sys.platform == "win32":
        import ctypes

        kernel32 = ctypes.windll.kernel32
        mode = ctypes.c_uint32()
        handle = kernel32.GetStdHandle(-10)  # standard input
        return bool(kernel32.GetConsoleMode(handle, ctypes.byref(mode)))
    return True


def _discover():
    from mhd_pos_benchmark import preselect

    return preselect.preselect()


def _echo(text: str = "") -> None:
    click.echo(text)


def _other_models(found, chosen) -> list[str]:
    """The models that were not chosen, for the line 'Other models you could add'."""
    names = {str(s) for s in chosen}
    others = []
    for spec in found.not_chosen:
        if str(spec) in names:
            continue
        note = "   (has its own usage limit)" if spec.model == "fable" else ""
        others.append(f"{spec}{note}")
    return others


@group.command("try")
@click.option(
    "--models", default=None,
    help="Models to test, written ROUTE:MODEL and separated by commas, for example "
         "claude:opus,codex:<model>. Without it, the programs on this computer decide.",
)
@click.option("--yes", "-y", "yes", is_flag=True, help="Start without asking.")
@click.option(
    "--fresh", is_flag=True,
    help="Start again for these models. Their earlier results are moved aside, not deleted.",
)
@click.option(
    "--chunk-size", type=int, default=None,
    help="Words per request. Leave it alone unless you know why: 2000 for online models, "
         "20 for Ollama.",
)
@click.option(
    "--stored-runs", type=click.Path(path_type=Path, file_okay=False), default=None, hidden=True,
    help="Show the result of runs that are already saved in this folder (one subfolder per "
         "model, named like the model). No model is asked.",
)
@click.option(
    "--results-dir", type=click.Path(path_type=Path, file_okay=False), default=None, hidden=True,
    help="Where the results are kept. Default: results/try",
)
@click.option("--resamples", type=int, default=None, hidden=True,
              help="Number of resamples of the statistics (default 10000).")
def try_command(
    models: str | None, yes: bool, fresh: bool, chunk_size: int | None,
    stored_runs: Path | None, results_dir: Path | None, resamples: int | None,
) -> None:
    """Find out which of your models tags the test texts well.

    Sends the 8 test texts that come with this program to each model, compares
    the answers with the hand-made tags and says which models you can use.
    Your own texts are not used.
    """
    from mhd_pos_benchmark import trial
    from mhd_pos_benchmark.modelspec import parse_model_specs

    results_dir = results_dir or trial.DEFAULT_RESULTS_DIR
    resamples = resamples or trial.RESAMPLES
    if chunk_size is not None and chunk_size < 1:
        raise click.UsageError("--chunk-size must be at least 1.")

    try:
        documents = trial.load_test_texts()
    except trial.TrialError as e:
        raise click.ClickException(str(e)) from e

    if stored_runs is not None:
        _show_stored(stored_runs, models, documents, resamples)
        return

    found = None
    if models:
        try:
            specs = parse_model_specs(models)
        except ValueError as e:
            raise click.UsageError(str(e)) from e
        try:
            found = _discover()
        except Exception:  # noqa: BLE001 - the list of other models is a courtesy, never a reason to stop
            found = None
    else:
        found = _discover()
        for problem in found.problems:
            _echo(problem)
        if not found.chosen:
            raise click.ClickException(
                "No model to test was found. Name one yourself, for example: "
                "mhd-bench try --models claude:opus. 'mhd-bench doctor' shows what is installed."
            )
        specs = list(found.chosen)
    others = _other_models(found, specs) if found is not None else []
    hints = list(found.suggestions) if found is not None else []

    try:
        entries = trial.build_plan(specs, documents, results_dir, chunk_size, fresh)
    except trial.TrialError as e:
        raise click.ClickException(str(e)) from e
    for entry in entries:
        if entry.conflict:
            raise click.ClickException(entry.conflict)

    for line in trial.format_plan(entries, documents, others, fresh, results_dir, hints):
        _echo(line)
    _echo()

    if not yes:
        no_answer = click.ClickException(
            "This command asks one question before it starts, and nobody can answer it "
            "here. Run it again with --yes to start without asking."
        )
        if not _stdin_is_terminal():
            raise no_answer
        click.echo("Start now? [y/N]: ", nl=False)
        try:
            answer = sys.stdin.readline()
        except KeyboardInterrupt:
            _echo()
            _echo("Nothing was started.")
            sys.exit(130)
        if not answer:
            # The input ended without an answer (Ctrl+D, or the terminal went away).
            _echo()
            raise no_answer
        if answer.strip().lower() not in ("y", "yes"):
            _echo("Nothing was started.")
            return

    if fresh:
        for spec in specs:
            moved = trial.archive_model_dir(trial.model_dir(results_dir, spec))
            if moved is not None:
                _echo(f"Earlier results of {spec} were moved to {moved.as_posix()}")

    _echo("Started. One line follows for every text that is finished.")
    try:
        outcomes = trial.run_models(specs, documents, results_dir, _echo, chunk_size=chunk_size)
    except KeyboardInterrupt:
        _echo()
        _echo("Stopped. The programs that were started are closed. Run the same command "
              "again to continue where it stopped.")
        sys.exit(130)

    _echo()
    summary_path = results_dir / trial.SUMMARY_FILE

    def cache_for(spec):
        folder = trial.model_dir(results_dir, spec)
        return trial.route_dir(results_dir, spec), folder, trial.State.load(folder)

    try:
        lines, summary = trial.evaluate_and_render(
            specs, documents, outcomes, cache_for, others_for_second_model(others),
            resamples=resamples, summary_path=summary_path,
        )
    except trial.TrialError as e:
        raise click.ClickException(str(e)) from e
    for line in lines:
        _echo(line)
    if summary is None:
        sys.exit(1)
    trial.write_summary(summary_path, summary)


def others_for_second_model(others: list[str]) -> list[str]:
    """Names for the hint 'test a second model': without the notes in brackets."""
    return [o.split()[0] for o in others]


def _show_stored(
    folder: Path, models: str | None, documents: list, resamples: int,
) -> None:
    """The answer from runs that are already saved. No model is asked."""
    from mhd_pos_benchmark import trial
    from mhd_pos_benchmark.adapters.cache import ResultCache
    from mhd_pos_benchmark.modelspec import parse_model_specs

    if not models:
        raise click.UsageError("--stored-runs needs --models, so that every model has its route.")
    try:
        specs = parse_model_specs(models)
    except ValueError as e:
        raise click.UsageError(str(e)) from e
    if not folder.is_dir():
        raise click.ClickException(f"The folder {folder} does not exist.")
    outcomes = [trial.ModelOutcome(s, True) for s in specs]

    def cache_for(spec):
        return folder, folder / ResultCache.directory_name(spec.model), None

    try:
        lines, summary = trial.evaluate_and_render(
            specs, documents, outcomes, cache_for, resamples=resamples,
        )
    except (trial.TrialError, FileNotFoundError) as e:
        raise click.ClickException(str(e)) from e
    for line in lines:
        _echo(line)
