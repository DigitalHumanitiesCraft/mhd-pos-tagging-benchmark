"""Commands to try models on the researcher's data (`try`, and `try --gold` for an own gold standard).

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

from mhd_pos_benchmark.harness import OPTION_HELP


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
    """The models that were not chosen, as `program:model`."""
    names = {str(s) for s in chosen}
    return [str(s) for s in found.not_chosen if str(s) not in names]


@group.command("try")
@click.option(
    "--models", default=None,
    help="Models to test, written ROUTE:MODEL and separated by commas, for example "
         "claude:opus,codex:<model>. Without it, the programs on this computer decide.",
)
@click.option("--harness", "harness_values", multiple=True, metavar="NAME=COMMAND",
              help=OPTION_HELP)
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
@click.option(
    "--gold", "gold", type=click.Path(exists=True, path_type=Path), default=None,
    help="Test the models on your own gold standard: a table (.xlsx or .tsv) with the columns "
         "word and tag, or a folder of ReM files together with --documents.",
)
@click.option(
    "--tags", "tags_file", type=click.Path(exists=True, dir_okay=False, path_type=Path),
    default=None,
    help="With --gold: your own tags, one line per tag, the tag, a tab, then its explanation.",
)
@click.option(
    "--documents", "documents_arg", default=None,
    help="With --gold and a folder of ReM files: the texts to use, separated by commas, "
         "for example M121S,M226.",
)
def try_command(
    models: str | None, harness_values: tuple[str, ...], yes: bool, fresh: bool,
    chunk_size: int | None, stored_runs: Path | None, results_dir: Path | None,
    resamples: int | None, gold: Path | None, tags_file: Path | None,
    documents_arg: str | None,
) -> None:
    """Find out which of your models tags the test texts well.

    Sends the 8 test texts that come with this program to each model, compares
    the answers with the tags of ReM and says which models you can use.
    Your own texts are not used. With --gold, your own gold standard is used instead.
    """
    from mhd_pos_benchmark import trial
    from mhd_pos_benchmark.modelspec import check_harness_needs_models

    try:
        check_harness_needs_models(models, harness_values)
    except ValueError as e:
        raise click.UsageError(str(e)) from e

    results_dir_given = results_dir is not None
    results_dir = results_dir or trial.DEFAULT_RESULTS_DIR
    resamples = resamples or trial.RESAMPLES
    if chunk_size is not None and chunk_size < 1:
        raise click.UsageError("--chunk-size must be at least 1.")

    if gold is None and tags_file is not None:
        raise click.UsageError("--tags needs --gold. It is the tag list of your own gold standard.")
    if gold is None and documents_arg is not None:
        raise click.UsageError(
            "--documents needs --gold with a folder of ReM files, for example: "
            "uv run mhd-bench try --gold path/to/cora-xml --documents M121S,M226"
        )
    if gold is not None:
        if documents_arg is not None and not gold.is_dir():
            raise click.UsageError(
                "--documents works only when --gold is a folder of ReM files. "
                "A table names its texts in the column text."
            )
        if stored_runs is not None:
            raise click.UsageError("--stored-runs cannot be used with --gold.")
        if results_dir_given:
            raise click.UsageError(
                "--results-dir cannot be used with --gold. The results go to the folder tested "
                "next to your gold standard."
            )
        _try_gold(gold, tags_file, documents_arg, models, yes, fresh, chunk_size, resamples,
                  harness_values)
        return

    try:
        documents = trial.load_test_texts()
    except trial.TrialError as e:
        raise click.ClickException(str(e)) from e

    if stored_runs is not None:
        _show_stored(stored_runs, models, documents, resamples, harness_values)
        return

    specs, found = _choose_models(models, harness_values)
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

    if not _confirm_start(yes):
        return

    if fresh:
        for spec in specs:
            moved = trial.archive_model_dir(trial.model_dir(results_dir, spec))
            if moved is not None:
                _echo(f"Earlier results of {spec} were moved to {moved.as_posix()}")

    _echo("Started. One line follows for every text that is finished.")
    try:
        with trial.quiet_adapters():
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


def _choose_models(models: str | None, harness_values: tuple[str, ...] = ()):
    """The models to test and what the programs on this computer offer: (specs, found).

    `found` is None when models were named and the search for others failed.
    """
    from mhd_pos_benchmark.modelspec import read_models

    found = None
    if models:
        try:
            specs = read_models(models, harness_values)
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
                "uv run mhd-bench try --models claude:opus. "
                "'uv run mhd-bench doctor' shows what is installed."
            )
        specs = list(found.chosen)
    return specs, found


def _confirm_start(yes: bool) -> bool:
    """The one question. False means the answer was no: nothing is started."""
    if yes:
        return True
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
        return False
    return True


def others_for_second_model(others: list[str]) -> list[str]:
    """Names for the hint 'test a second model': without the notes in brackets."""
    return [o.split()[0] for o in others]


def _rerun_command(gold: Path, tags_file: Path | None, ids: list[str] | None) -> str:
    """The command the researcher typed, so that a hint can add --models to it."""
    parts = ["uv run mhd-bench try", f'--gold "{gold}"']
    if ids:
        parts.append(f"--documents {','.join(ids)}")
    if tags_file is not None:
        parts.append(f'--tags "{tags_file}"')
    return " ".join(parts)


def _try_gold(
    gold_path: Path, tags_file: Path | None, documents_arg: str | None, models: str | None,
    yes: bool, fresh: bool, chunk_size: int | None, resamples: int,
    harness_values: tuple[str, ...] = (),
) -> None:
    """`try --gold`: the same steps as `try`, on the researcher's own gold standard."""
    from mhd_pos_benchmark import gold_trial, trial
    from mhd_pos_benchmark.adapters.prompt_template import TagSetError, load_tagset_file
    from mhd_pos_benchmark.cli_tagging import _announce
    from mhd_pos_benchmark.data.subset import parse_document_ids

    tagset = None
    if tags_file is not None:
        try:
            tagset = load_tagset_file(tags_file)
        except TagSetError as e:
            raise click.ClickException(str(e)) from e

    ids = None
    if gold_path.is_dir():
        if documents_arg is None:
            count, examples = gold_trial.rem_overview(gold_path)
            example = ",".join(examples) if examples else "M121S,M226"
            raise click.ClickException(
                f"The folder {gold_path} holds {count:,} ReM texts. Name the ones you want with "
                f"--documents, for example:\n"
                f"  uv run mhd-bench try --gold \"{gold_path}\" --documents {example}\n"
                f"The list of texts is at https://linguistics.rub.de/rem/corpus/texts.html"
            )
        ids = parse_document_ids(documents_arg)
        if not ids:
            raise click.UsageError("--documents names no text. Write the names with commas, "
                                   "for example M121S,M226.")
    try:
        gold = (gold_trial.read_rem_folder(gold_path, ids) if ids is not None
                else gold_trial.read_table(gold_path))
        gold_trial.check_tags(gold, tagset)
        send = gold_trial.send_documents(gold)
    except trial.TrialError as e:
        raise click.ClickException(str(e)) from e

    specs, found = _choose_models(models, harness_values)
    others = _other_models(found, specs) if found is not None else []
    hints = list(found.suggestions) if found is not None else []
    where = gold_trial.results_dir(gold_path, ids, tagset)
    ordered = trial.smallest_first(send)

    try:
        entries = trial.build_plan(
            specs, ordered, where, chunk_size, fresh, reference_words=gold_trial.REFERENCE_WORDS,
            tagset=tagset,
        )
    except trial.TrialError as e:
        raise click.ClickException(str(e)) from e
    for entry in entries:
        if entry.conflict:
            raise click.ClickException(entry.conflict)

    for line in gold_trial.format_plan(entries, gold, tagset, others, fresh, where, hints):
        _echo(line)
    sending = [e.spec for e in entries if e.calls]
    _announce(sending, [s for s in sending if not s.is_local])
    _echo()

    if not _confirm_start(yes):
        return

    if fresh:
        for spec in specs:
            moved = trial.archive_model_dir(trial.model_dir(where, spec))
            if moved is not None:
                _echo(f"Earlier results of {spec} were moved to {moved.as_posix()}")

    _echo("Started. One line follows for every text that is finished.")
    try:
        with trial.quiet_adapters():
            outcomes = trial.run_models(
                specs, ordered, where, _echo, chunk_size=chunk_size, tagset=tagset,
                label=gold_trial.label_of,
            )
    except KeyboardInterrupt:
        _echo()
        _echo("Stopped. The programs that were started are closed. Run the same command "
              "again to continue where it stopped.")
        sys.exit(130)

    _echo()
    summary_path = where / trial.SUMMARY_FILE

    def cache_for(spec):
        folder = trial.model_dir(where, spec)
        return trial.route_dir(where, spec), folder, trial.State.load(folder)

    try:
        lines, summary = gold_trial.evaluate_and_render(
            gold, tagset, send, outcomes, cache_for, where,
            _rerun_command(gold_path, tags_file, ids), others_for_second_model(others),
            resamples=resamples, summary_path=summary_path,
        )
    except trial.TrialError as e:
        raise click.ClickException(str(e)) from e
    for line in lines:
        _echo(line)
    if summary is None:
        sys.exit(1)
    trial.write_summary(summary_path, summary)


def _show_stored(
    folder: Path, models: str | None, documents: list, resamples: int,
    harness_values: tuple[str, ...] = (),
) -> None:
    """The answer from runs that are already saved. No model is asked."""
    from mhd_pos_benchmark import trial
    from mhd_pos_benchmark.adapters.cache import ResultCache
    from mhd_pos_benchmark.modelspec import read_models

    if not models:
        raise click.UsageError("--stored-runs needs --models, so that every model has its route.")
    try:
        # The names are those of the folders. runs/try-2026-12-19 has one named `opus`.
        specs = read_models(models, harness_values, pin=False)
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
