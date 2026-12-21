"""A harness the researcher names by its command: `--harness NAME=COMMAND`.

`try` and `tag` know claude, codex, antigravity and copilot by themselves. Any
other program that can answer a prompt on the command line (OpenCode, Cursor CLI,
a script of your own) is named like this:

    --harness "opencode=opencode run -m {model}"
    --harness "cursor=cursor-agent -p --model {model} {prompt}"

and used in `--models` as `opencode:some-model`.

Rules of a command:

- It is split into words like a shell does, but it is never run through a shell.
- `{model}` must occur. It is replaced by the model name, so the model that is
  measured is always named in the command. It may stand inside a word
  (`--model={model}`).
- `{prompt}` is optional. If it occurs it must be a word of its own, and the
  text to tag is passed there. Without it the text goes in through standard input.
- No other `{...}` is allowed.
- A backslash is refused: the splitting would drop it from a Windows path.
- The first word is the program and is stored. `NAME=value` in its place is refused.
- The program starts in an empty folder, so write full paths to your own files.
  Refused, with a full path in the message:
  the first word if it is not an absolute path and contains a slash, or if
  `shutil.which` finds it at a path that is not absolute (Windows searches the
  current folder first and answers with a relative path), and any other word that is
  by itself the name of an existing file with an extension (`cfg.json`).
  Also refused: a first word that starts with ~, and `~` or a word that starts
  with `~/` anywhere else (nothing replaces it, the command is not run through
  a shell). Not recognised: a path inside a word (`--config=cfg.json`), a file
  without an extension, a file that does not exist yet, and `~name/x` as another
  word. PATH is not read.

Placeholders are replaced in one pass over the words of the command, so braces
inside a model name or inside the text are never replaced a second time.
"""

from __future__ import annotations

import hashlib
import re
import shlex
import shutil
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path

NAME_PATTERN = re.compile(r"[a-z0-9_-]+")
MODEL = "{model}"
PROMPT = "{prompt}"
EXAMPLE = '--harness "opencode=opencode run -m {model}"'
# Measured 2026-12-21 with subprocess.run: a command line of 32,766 characters starts,
# one of 32,767 fails with WinError 206.
WINDOWS_LIMIT = 32_766

_BRACES = re.compile(r"\{[^{}]*\}")
_MODEL = re.compile(re.escape(MODEL))


OPTION_HELP = (
    "A program of your own, written NAME=COMMAND, for example "
    "\"opencode=opencode run -m {model}\". Then name its models in --models as "
    "NAME:MODEL. {model} stands where the model name goes. If the command has {prompt} "
    "as a word of its own, the text is passed there, else it goes in through standard "
    "input. Write paths with forward slashes. The program starts in an empty folder, so "
    "write full paths to your own files. Do not write a key or a password into the command. "
    "You can give --harness more than once."
)


class CommandTooLongError(RuntimeError):
    """The command line would be longer than the system allows. The message says what to do."""


def check_command(name: str, command: str) -> list[str]:
    """The words of a command with its placeholders, or ValueError that says what to write."""
    where = f"The command of the harness '{name}'"
    if not command or not command.strip():
        raise ValueError(f"{where} is empty. Write it after the = sign, for example {EXAMPLE}")
    if "\\" in command:
        raise ValueError(
            f"{where} has a backslash. Write the path with forward slashes, for example "
            f"C:/Tools/opencode.exe, because a backslash would be lost when the command is read."
        )
    try:
        words = shlex.split(command)
    except ValueError:
        raise ValueError(
            f"{where} has a quotation mark that is not closed. Check the quotes."
        ) from None
    if not words or not words[0].strip():
        raise ValueError(f"{where} is empty. Write it after the = sign, for example {EXAMPLE}")
    for word in words:
        for found in _BRACES.findall(word):
            if found not in (MODEL, PROMPT):
                raise ValueError(
                    f"{where} has the placeholder {found}. Only {MODEL} and {PROMPT} can be used."
                )
    if _ASSIGNMENT.match(words[0]):
        # The value is not repeated: it may be a key, and the first word is stored as the program.
        raise ValueError(
            f"{where} starts with a variable ({words[0].split('=', 1)[0]}=...). The first word is "
            f"the program. Set the variable in the terminal before you run mhd-bench."
        )
    if MODEL in words[0] or PROMPT in words[0]:
        raise ValueError(f"{where} starts with a placeholder. The first word is the program.")
    if not any(MODEL in word for word in words):
        raise ValueError(
            f"{where} needs {MODEL} where the model name goes, so that the model you test is "
            f"named in the command. For example {EXAMPLE}"
        )
    holders = [word for word in words if PROMPT in word]
    if len(holders) > 1:
        raise ValueError(f"{where} has {PROMPT} more than once. Write it once.")
    if holders and holders[0] != PROMPT:
        raise ValueError(
            f"{where} has {PROMPT} inside another word. Write it as a word of its own, "
            f"with spaces around it."
        )
    _check_paths(where, words)
    return words


_ASSIGNMENT = re.compile(r"\w+=")

_TILDE = ("The command is not run through a shell, so ~ is not replaced. Write the full "
          "path of the home folder.")


def _check_paths(where: str, words: Sequence[str]) -> None:
    """The program starts in an empty folder: a relative path to a file would not be found."""
    first = words[0]
    if first.startswith("~"):
        raise ValueError(f"{where} has {first}. {_TILDE}")
    if ("/" in first) and not Path(first).is_absolute():
        raise ValueError(
            f"{where} starts the program by a relative path ({first}). The program starts in "
            f"an empty folder, so write the full path: {Path(first).resolve().as_posix()}"
        )
    if not Path(first).is_absolute():
        # Windows searches the current folder first, also when it is on PATH, and then
        # answers `.\run.CMD`, which does not start from the empty folder.
        found = shutil.which(first)
        if found is not None and not Path(found).is_absolute():
            raise ValueError(
                f"{where} starts '{first}', which is found in the current folder. The program "
                f"starts in an empty folder, so write the full path: "
                f"{Path(found).resolve().as_posix()}"
            )
    for word in words[1:]:
        if PROMPT in word or MODEL in word:
            continue
        if word == "~" or word.startswith("~/"):
            raise ValueError(f"{where} has {word}. {_TILDE}")
        path = Path(word)
        try:
            is_file = not path.is_absolute() and bool(path.suffix) and path.is_file()
        except OSError:
            is_file = False
        if is_file:
            raise ValueError(
                f"{where} names the file {word}, which is in the current folder. The program "
                f"starts in an empty folder and would not find it, so write the full path: "
                f"{path.resolve().as_posix()}"
            )


def takes_prompt_argument(words: Sequence[str]) -> bool:
    return PROMPT in words


def fill(words: Sequence[str], model: str, prompt: str | None) -> list[str]:
    """The command with the model (and the prompt) put in. One pass, so braces in them stay."""
    out = []
    for word in words:
        if word == PROMPT and prompt is not None:
            out.append(prompt)
        else:
            out.append(_MODEL.sub(lambda _match: model, word))
    return out


def command_line_limit() -> int | None:
    """Characters a command line may have, or None where there is no limit that matters."""
    return WINDOWS_LIMIT if sys.platform == "win32" else None


def check_length(name: str, command: Sequence[str]) -> None:
    """Raise CommandTooLongError when the system would refuse this command line."""
    limit = command_line_limit()
    if limit is None:
        return
    # The system counts 16-bit units, not characters.
    size = len(subprocess.list2cmdline(list(command)).encode("utf-16-le")) // 2
    if size > limit:
        raise CommandTooLongError(
            f"The command for the harness '{name}' would be {size:,} characters long, and "
            f"Windows allows {limit:,}. Write the command without {PROMPT}, so that the text "
            f"is passed in another way. With 'try' you can also use fewer words per request "
            f"(--chunk-size)."
        )


def first_program(command: str) -> str:
    """The program a command starts, for messages. Never raises."""
    try:
        words = shlex.split(command)
    except ValueError:
        words = command.split()
    return words[0] if words else command


_SAFE_WORD = re.compile(r"[A-Za-z0-9_@%+=:,./{}-]+")
# Characters that cmd, PowerShell or Git Bash treat in their own way inside double quotes.
_NOT_COPYABLE = ('"', "$", "`", "%", "!")
PLACEHOLDER = "<your command>"


def _quote(word: str) -> str:
    if word and _SAFE_WORD.fullmatch(word):
        return word
    return "'" + word.replace("'", "'\"'\"'") + "'"


def canonical(command: str) -> str:
    """One text for one command: the words joined with single spaces.

    A word is put in single quotes only if it needs them. Placeholders need none
    and an empty word becomes ''. `check_command(canonical(c))` gives the words of `c`.
    """
    return " ".join(_quote(word) for word in shlex.split(command))


def command_digest(command: str) -> str:
    """What is kept of a command in the notes of a run: a hash, never the text (it may hold a key)."""
    return hashlib.sha256(command.encode("utf-8")).hexdigest()


def copyable(command: str) -> bool:
    """Whether the text can be printed on the console for copying.

    It must pass cmd, both PowerShells and Git Bash unchanged: no character they treat in
    their own way inside double quotes (a word with a single quote counts, `canonical`
    writes it with a double quote), and nothing that `redact` would change.
    """
    from mhd_pos_benchmark.adapters.run_metadata import redact

    if any(mark in command for mark in _NOT_COPYABLE):
        return False
    return redact(command) == command


def option_text(name: str, command: str, *, for_file: bool = False) -> str:
    """` --harness "NAME=COMMAND"` as it is typed on a command line.

    A file never holds the command: it gets the placeholder. On the console a command that
    cannot be copied safely (see `copyable`) gets it too.
    """
    shown = command if copyable(command) and not for_file else PLACEHOLDER
    return f' --harness "{name}={shown}"'


def options_text(specs: Sequence, *, for_file: bool = False) -> str:
    """The `--harness` options a copied command needs for these specs. Empty without a harness."""
    seen: dict[str, str] = {}
    for spec in specs:
        command = getattr(spec, "command", None)
        if command is not None:
            seen.setdefault(spec.route, command)
    return "".join(option_text(name, command, for_file=for_file) for name, command in seen.items())
