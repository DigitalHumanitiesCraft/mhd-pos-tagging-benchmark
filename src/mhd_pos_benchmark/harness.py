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
- The program starts in an empty folder, so write full paths to your own files.
  What is recognised and refused, with the full path named in the message:
  the program given by a relative path (a slash in the first word), the program
  found only in the current folder (`run.cmd` or `run.exe` there), a first word
  or another word that starts with ~ (nothing replaces it), and any other word
  that is by itself the name of an existing file with an extension (`cfg.json`).
  Not recognised: a path inside a word (`--config=cfg.json`), a file without an
  extension, and a file that does not exist yet.

Placeholders are replaced in one pass over the words of the command, so braces
inside a model name or inside the text are never replaced a second time.
"""

from __future__ import annotations

import hashlib
import os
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
    "write full paths to your own files. You can give --harness more than once."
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


def _check_paths(where: str, words: Sequence[str]) -> None:
    """The program starts in an empty folder: a relative path to a file would not be found."""
    first = words[0]
    if first.startswith("~"):
        raise ValueError(
            f"{where} starts the program with ~ ({first}). The command is not run through a "
            f"shell, so ~ is not replaced. Write the full path: "
            f"{Path(first).expanduser().as_posix()}"
        )
    if ("/" in first) and not Path(first).is_absolute():
        raise ValueError(
            f"{where} starts the program by a relative path ({first}). The program starts in "
            f"an empty folder, so write the full path: {Path(first).resolve().as_posix()}"
        )
    in_folder = _found_in_the_current_folder(first)
    if in_folder is not None:
        raise ValueError(
            f"{where} starts the program '{first}', which is found in the current folder. "
            f"The program starts in an empty folder and would not find it, so write the full "
            f"path: {in_folder}"
        )
    for word in words[1:]:
        if PROMPT in word or MODEL in word:
            continue
        if word == "~" or word.startswith("~/"):
            raise ValueError(
                f"{where} has {word}. The command is not run through a shell, so ~ is not "
                f"replaced. Write the full path: {Path(word).expanduser().as_posix()}"
            )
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


def _found_in_the_current_folder(program: str) -> str | None:
    """The full path of `program` if it is found only because the current folder is searched.

    Windows looks in the current folder first (unless NoDefaultCurrentDirectoryInExePath is
    set), and `shutil.which` then answers `.\\run.cmd`. The program starts in another folder
    and would not be found. A program on an absolute entry of PATH is fine, also when that
    entry is the current folder.
    """
    found = shutil.which(program)
    if found is None:
        return None
    path = Path(found)
    full = path.resolve()
    here = Path.cwd().resolve()
    entries = [Path(e).resolve() for e in os.environ.get("PATH", "").split(os.pathsep)
               if e and Path(e).is_absolute()]
    if full.parent == here and here not in entries:
        return full.as_posix()
    if not path.is_absolute() and full.parent not in entries:
        return full.as_posix()      # a relative entry of PATH (".", "bin")
    return None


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


def holds_secret(command: str) -> bool:
    """Whether anything in the command looks like a key, token or password.

    True if `redact` changes the canonical text, or the plain words joined with single
    spaces (quotes gone, so a value with spaces is seen as the shell sees it), or any
    single word. Then no part of the arguments is written anywhere: `redact` hides a
    value only up to the first space, so a password with spaces would be left in part.
    """
    from mhd_pos_benchmark.adapters.run_metadata import redact

    words = shlex.split(command)
    texts = [canonical(command), " ".join(words), *words]
    return any(redact(text) != text for text in texts)


def secret_pieces(command: str) -> list[str]:
    """The parts of the arguments of a command that holds a secret, longest first.

    Used to hide them in what a failing program says (it may print its arguments).
    The value of `--flag=value` and `NAME=value` counts, a flag alone does not, and a
    word with a placeholder does not. Each value counts whole and by its single words.
    """
    pieces: set[str] = set()
    for word in shlex.split(command)[1:]:
        if MODEL in word or PROMPT in word:
            continue
        if "=" in word:
            word = word.split("=", 1)[1]
        elif word.startswith("-"):
            continue
        for piece in (word, *word.split()):
            if piece:
                pieces.add(piece)
    return sorted(pieces, key=len, reverse=True)


def hide_secret(text: str, command: str) -> str:
    """`text` with the parts of the secret of `command` replaced by ***."""
    if not holds_secret(command):
        return text
    for piece in secret_pieces(command):
        text = text.replace(piece, "***")
    return text


def copyable(command: str) -> bool:
    """Whether the text can be printed for copying: it passes cmd, both PowerShells and Git Bash.

    Not if it holds a character those shells treat in double quotes (a word with a single
    quote counts), or something that looks like a key (that must never be printed).
    """
    if any(mark in command for mark in _NOT_COPYABLE):
        return False
    # A word with a single quote in it is written by `canonical` as '..'"'"'..', so the
    # double quote above already catches it.
    return not holds_secret(command)


def option_text(name: str, command: str) -> str:
    """` --harness "NAME=COMMAND"` as it is typed on a command line.

    A command that cannot be copied safely (see `copyable`) is replaced by a
    placeholder, so that nobody copies a line that fails or shows a key.
    """
    shown = command if copyable(command) else PLACEHOLDER
    return f' --harness "{name}={shown}"'


def options_text(specs: Sequence) -> str:
    """The `--harness` options a copied command needs for these specs. Empty without a harness."""
    seen: dict[str, str] = {}
    for spec in specs:
        command = getattr(spec, "command", None)
        if command is not None:
            seen.setdefault(spec.route, command)
    return "".join(option_text(name, command) for name, command in seen.items())
