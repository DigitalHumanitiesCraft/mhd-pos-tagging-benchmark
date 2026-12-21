"""Shared by the tests of `--harness`: the option text for the fake harness, and its log."""

from __future__ import annotations

import json
import sys
from pathlib import Path

SCRIPT = (Path(__file__).resolve().parent / "fake_harness.py").as_posix()
PYTHON = Path(sys.executable).as_posix()


def quoted(path: str) -> str:
    return f'"{path}"' if " " in path else path


def command(extra: str = "", *, prompt_argument: bool = False) -> str:
    """The command of the fake harness, written the way a researcher writes it."""
    text = f"{quoted(PYTHON)} {quoted(SCRIPT)} --model {{model}}{extra}"
    return text + (" {prompt}" if prompt_argument else "")


def option(name: str = "fake", extra: str = "", *, prompt_argument: bool = False) -> str:
    """The value of `--harness`."""
    return f"{name}={command(extra, prompt_argument=prompt_argument)}"


def read_log(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
