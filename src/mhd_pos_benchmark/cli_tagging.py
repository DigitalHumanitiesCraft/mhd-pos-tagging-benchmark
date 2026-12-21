"""Commands to tag the researcher's own texts (`tag`, `decide`).

The commands of this module are added to the main program by
cli.register_groups. Heavy imports (model adapters, tables, the corpus) belong
inside each command, so `mhd-bench --help` stays fast.

The messages are for researchers who do not program: short, English, simple
words.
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
    """Whether a person can answer a question. False in a script or an agent."""
    return sys.stdin is not None and sys.stdin.isatty()


def _say(text: str, newline: bool = True) -> None:
    click.echo(text, nl=newline)


def _count(n: int, noun: str) -> str:
    return f"{n:,} {noun}{'' if n == 1 else 's'}"


def _show_text_summary(path: Path, prepared) -> None:
    parsed = prepared.parsed
    others = len(parsed.items) - prepared.word_count
    pieces = len(prepared.pieces)
    _say(
        f"{path.name}: {prepared.word_count:,} words to tag in {pieces} "
        f"piece{'s' if pieces != 1 else ''}. {others:,} other marks and numbers stay as they are "
        f"and get no tag."
    )
    if parsed.joined:
        _say(f"  {_count(parsed.joined, 'word')} split at a line end: joined for the model.")
    if parsed.unjoined:
        _say(f"  {_count(parsed.unjoined, 'hyphen')} at a line end left alone, "
             f"because no word follows on the next line.")
    if parsed.suspicious:
        examples = ", ".join(f"{w} (line {n})" for n, w in parsed.suspicious[:3])
        _say(f"  Warning: {_count(len(parsed.suspicious), 'word')} with a '?' or a broken "
             f"character, for example {examples}. The file may be saved in the wrong encoding.")


@group.command()
@click.argument("files", nargs=-1, required=True,
                type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--models", default=None,
              help="One or two models, written ROUTE:MODEL, for example claude:opus,codex:gpt-5.6")
@click.option("--harness", "harness_values", multiple=True, metavar="NAME=COMMAND",
              help=OPTION_HELP)
@click.option("--tags", "tags_file", type=click.Path(exists=True, dir_okay=False, path_type=Path),
              help="Your own tags: one line per tag, the tag, a tab, then its explanation.")
@click.option("--out", "out", type=click.Path(file_okay=False, path_type=Path),
              help="Folder for the tables. Default: the folder 'tagged' next to your text.")
@click.option("--yes", is_flag=True,
              help="Do not ask before the text is sent. The notice is still shown.")
def tag(files: tuple[Path, ...], models: str | None, harness_values: tuple[str, ...],
        tags_file: Path | None, out: Path | None, yes: bool) -> None:
    """Tag the words of your own text files with one or two models.

    Each text becomes NAME-tagged.xlsx and NAME-tagged.tsv. With two models you
    also get NAME-decide.xlsx: the words the models disagree on, so you can pick
    the better tag. Run the same command again after a stop to go on.
    """
    from mhd_pos_benchmark import tagging
    from mhd_pos_benchmark.adapters.generic_cli import ForeignCacheError, WrapperRefusedError
    from mhd_pos_benchmark.adapters.prompt_template import TagSetError, load_tagset_file
    from mhd_pos_benchmark.data.plain_text import PlainTextError, read_text_file
    from mhd_pos_benchmark.modelspec import check_harness_needs_models, read_models
    from mhd_pos_benchmark.tables import TableError, write_rows

    try:
        check_harness_needs_models(models, harness_values)
    except ValueError as e:
        raise click.UsageError(str(e)) from e
    if not models:
        raise click.UsageError("Missing option '--models'. Name one or two models, for "
                               "example --models claude:opus")
    try:
        specs = read_models(models, harness_values)
    except ValueError as e:
        raise click.UsageError(str(e)) from e
    if len(specs) > 2:
        raise click.UsageError("Use one or two models. Two models give you a list of words "
                               "to check.")
    two = len(specs) == 2
    tagset = None
    if tags_file is not None:
        try:
            tagset = load_tagset_file(tags_file)
        except TagSetError as e:
            raise click.ClickException(str(e)) from e

    # Next to the text, where its owner looks for them, and not in the folder of
    # this program, which is a public repository.
    if out is None:
        folders = {f.resolve().parent for f in files}
        if len(folders) > 1:
            raise click.ClickException(
                "The texts are in different folders. Say with --out where the tables should go."
            )
        out = folders.pop() / "tagged"

    names = [f.stem for f in files]
    if len(set(names)) != len(names):
        raise click.ClickException(
            "Two files have the same name (without the ending). Rename one of them: "
            "the tables are named after the file."
        )

    from mhd_pos_benchmark.trial import quiet_adapters

    limit = tagging.piece_limit(specs)
    prepared_texts = []
    for path in files:
        try:
            prepared = tagging.prepare_text(path.stem, read_text_file(path), limit)
        except (PlainTextError, tagging.TagError, ValueError) as e:
            raise click.ClickException(str(e)) from e
        _show_text_summary(path, prepared)
        prepared_texts.append(prepared)
    _say(f"Tags: {tagset.name + f' ({len(tagset.tags)} tags)' if tagset else 'MHDBDB (16 tags)'}")

    # Never replace a table: it may hold choices you already made.
    taken = [
        p for prepared in prepared_texts
        for p in tagging.existing_files(list(tagging.output_paths(out, prepared.name, two).values()))
    ]
    if taken:
        listing = "\n".join(f"  {p}" for p in taken)
        raise click.ClickException(
            f"These files exist already, and nothing was sent:\n{listing}\n"
            f"Move or rename them, or choose another folder with --out."
        )

    adapters: dict[tuple[str, str], object] = {}
    try:
        for prepared in prepared_texts:
            for spec in specs:
                try:
                    adapters[(prepared.name, str(spec))] = tagging.build_adapter(
                        spec, out, prepared.name, tagset)
                except ForeignCacheError as e:
                    if not spec.is_custom:
                        raise click.ClickException(
                            f"{spec} cannot be used: {e}\nRun 'uv run mhd-bench doctor' to see "
                            f"what is installed."
                        ) from e
                    # The answers saved here came from another command. Nothing is sent.
                    folder = tagging.cache_dir_for(out, prepared.name, spec)
                    raise click.ClickException(
                        f"{spec} has saved answers for {prepared.name} that were made with "
                        f"another command, and nothing was sent. Use the old command to go on, "
                        f"or move this folder away to start again with the new one:\n"
                        f"  {folder}"
                    ) from e
                except WrapperRefusedError as e:
                    if not spec.is_custom:
                        raise click.ClickException(
                            f"{spec} cannot be used: {e}\nRun 'uv run mhd-bench doctor' to see "
                            f"what is installed."
                        ) from e
                    from mhd_pos_benchmark.trial import explain_failure

                    raise click.ClickException(explain_failure(spec, e)) from e
                except Exception as e:  # noqa: BLE001 - a missing program or key is explained to the user
                    raise click.ClickException(
                        f"{spec} cannot be used: {e}\nRun 'uv run mhd-bench doctor' to see what is "
                        f"installed."
                    ) from e

        pending = {
            key: tagging.pending_pieces(adapter, prepared)
            for prepared in prepared_texts
            for spec in specs
            for key, adapter in [((prepared.name, str(spec)), adapters[(prepared.name, str(spec))])]
        }
        sending = [spec for spec in specs if any(pending[(p.name, str(spec))]
                                                  for p in prepared_texts)]
        leaving = [spec for spec in sending if not spec.is_local]
        _announce(sending, leaving)
        if leaving and not yes:
            if not _stdin_is_terminal():
                raise click.ClickException(
                    "There is no terminal to ask you, so nothing was sent. Run the command "
                    "again with --yes to confirm that your text may be sent."
                )
            if not click.confirm("Send your text to these companies?", default=False):
                raise click.ClickException("Nothing was sent.")

        try:
            for prepared in prepared_texts:
                _say(f"\n{prepared.name}")
                results = []
                for spec in specs:
                    adapter = adapters[(prepared.name, str(spec))]
                    with quiet_adapters():
                        results.append(
                            tagging.tag_with_adapter(adapter, prepared, str(spec), _say, spec)
                        )
                _write_outputs(prepared, specs, results, tagset, out, write_rows, TableError)
        except tagging.TagError as e:
            raise click.ClickException(str(e)) from e
        except KeyboardInterrupt:
            _say("\nStopped. Run the same command again to go on where it stopped.")
            raise SystemExit(130) from None
    finally:
        for adapter in adapters.values():
            close = getattr(adapter, "close", None)
            if close is not None:
                close()


def _announce(sending, leaving) -> None:
    from mhd_pos_benchmark import tagging

    if not sending:
        _say("\nEverything is saved from an earlier run. No text is sent.")
        return
    local = ", ".join(str(s) for s in sending if s.is_local)
    if not leaving:
        _say(f"\nYour text stays on this computer ({local}).")
        return
    _say("\nYour text will be sent to:")
    for spec in leaving:
        _say(f"  {tagging.company_of(spec)} ({spec})")
    for spec in leaving:
        if spec.is_custom:
            _say(f"For {spec.route} we cannot tell where the text goes. The program "
                 f"'{spec.program}' decides that. Check its settings first.")
    _say("Whoever is named here gets a copy of your text. Only go on if you may share it.")
    if local:
        _say(f"On this computer, without sending it: {local}")


def _write_outputs(prepared, specs, results, tagset, out, write_rows, table_error) -> None:
    from mhd_pos_benchmark import tagging

    two = len(specs) == 2
    paths = tagging.output_paths(out, prepared.name, two)
    tags_a = results[0]
    tags_b = results[1] if two else None
    decide = None
    if two:
        decide = tagging.build_decide(
            prepared, specs, tags_a, tags_b, tagset.name if tagset else "mhdbdb")
    again = tagging.existing_files(list(paths.values()))
    if again:
        raise tagging.TagError(
            "A file appeared while the models worked, so nothing was written: "
            + ", ".join(p.name for p in again)
        )
    rows = tagging.tagged_rows(prepared, tags_a, tags_b)
    try:
        write_rows(paths["tagged_xlsx"], rows)
        write_rows(paths["tagged_tsv"], rows)
        if decide is not None and decide.count:
            write_rows(paths["decide"], decide.rows)
            tagging.write_key(paths["key"], decide.key)
    except (table_error, OSError) as e:
        raise tagging.TagError(f"The tables could not be written: {e}") from e

    _say("\nWritten:")
    _say(f"  {paths['tagged_xlsx']}  (all words with their tags)")
    _say(f"  {paths['tagged_tsv']}  (the same as text)")
    if decide is None:
        _say("With one model there is no check column. Use two models to get one.")
        return
    flagged = sum(1 for r in rows[1:] if r[-1] == tagging.CHECK_MARK)
    if not decide.count:
        _say(f"The two models agree on every word, so there is nothing to decide "
             f"({prepared.word_count:,} words).")
    else:
        _say(f"  {paths['decide']}  ({_count(decide.count, 'word')} where the models differ)")
        _say(f"  {paths['key']}  (keep it next to the table, 'decide' needs it)")
        _say(f"\nMarked CHECK in the tagged table: {flagged:,} of {prepared.word_count:,} words.")
    _say("An empty check does not mean right. In our runs such a list caught only about "
         "one in five of all errors.")
    if tagset is not None:
        _say("We measured this with the MHDBDB tags only. For your own tags we did not.")
    if decide.count:
        _say(f"\nNext: open {paths['decide'].name}, write 1 or 2 in the column your_choice for "
             f"the better answer (0 if none is right), save it, then run:")
        _say(f'  uv run mhd-bench decide "{paths["decide"]}"')


@group.command()
@click.argument("table", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--key", "key_file", type=click.Path(path_type=Path),
              help="The key file. Default: the file NAME-decide-key.json next to the table.")
@click.option("--replace", is_flag=True,
              help="Replace a NAME-final.xlsx that exists already.")
def decide(table: Path, key_file: Path | None, replace: bool) -> None:
    """Turn your choices in NAME-decide.xlsx into NAME-final.xlsx.

    In the column your_choice, 1 or 2 picks an answer, 0 means none is right.
    An empty cell stays open.
    """
    from mhd_pos_benchmark import tagging
    from mhd_pos_benchmark.tables import TableError, read_records, write_rows

    stem = table.stem
    name = stem[: -len("-decide")] if stem.endswith("-decide") else stem
    key_path = key_file or table.with_name(f"{name}-decide-key.json")
    final = table.with_name(f"{name}-final.xlsx")
    if final.exists() and not replace:
        raise click.ClickException(
            f"{final.name} exists already, and nothing was changed. Move it away, or run the "
            f"command again with --replace."
        )
    try:
        key = tagging.load_key(key_path)
        records = read_records(table)
        result = tagging.apply_decisions(records, key, table.name)
    except (tagging.DecideError, TableError) as e:
        raise click.ClickException(str(e)) from e
    except (KeyError, TypeError, AttributeError):
        raise click.ClickException(
            f"The key file {key_path.name} is damaged. Do not edit it."
        ) from None
    try:
        write_rows(final, result.final_rows)
    except (TableError, OSError) as e:
        raise click.ClickException(f"{final.name} could not be written: {e}") from e

    _say(tagging.count_sentence(result))
    verdict = tagging.verdict_sentence(result)
    if verdict is not None:
        _say(verdict)
        _say("Words that come back often can skew this count: one word that is wrong "
             "ten times counts ten times.")
    _say(f"\nWritten: {final}")
    if result.open_count:
        _say(f"Still open: {_count(result.open_count, 'word')}, marked 'open' in the table. "
             f"Fill in your_choice for them, then run the command again with --replace.")
