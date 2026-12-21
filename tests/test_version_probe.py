"""The probe `<program> --version` must never wait for input, and never runs for a harness.

CliRunner shares the test's own input, so it cannot show the hang. These tests start
the real command line in a child process whose standard input stays open.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from mhd_pos_benchmark.adapters.generic_cli import GenericCliAdapter
from mhd_pos_benchmark.adapters.run_metadata import record_run
from tests.harness_helpers import command

ROOT = Path(__file__).resolve().parent.parent

READER = "import sys\nsys.stdin.read()\nprint('reader 1.0')\n"
PROBE = (
    "import sys\n"
    "from mhd_pos_benchmark.adapters.run_metadata import detect_cli_version\n"
    "print(detect_cli_version(sys.argv[1]))\n"
)


def reader_program(tmp_path: Path) -> Path:
    """A program that waits for standard input whatever its arguments are."""
    script = tmp_path / "reader.py"
    script.write_text(READER, encoding="utf-8")
    if sys.platform == "win32":
        program = tmp_path / "reader.cmd"
        program.write_text(f'@"{sys.executable}" "{script}" %*\r\n', encoding="utf-8", newline="")
    else:
        program = tmp_path / "reader.sh"
        program.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{script}" "$@"\n', encoding="utf-8")
        program.chmod(0o755)
    return program


def test_the_version_probe_does_not_wait_for_the_input_of_its_parent(tmp_path):
    probe = tmp_path / "probe.py"
    probe.write_text(PROBE, encoding="utf-8")
    child = subprocess.Popen(
        [sys.executable, str(probe), str(reader_program(tmp_path))],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        env={**__import__("os").environ, "PYTHONPATH": str(ROOT / "src")},
    )
    try:
        # Not communicate(): it closes the input, and the bug is a program that waits for it.
        child.wait(timeout=8)   # the probe itself waits up to 15 s
        out, err = child.stdout.read(), child.stderr.read()
    finally:
        child.kill()
    assert out.strip() == "reader 1.0", err


def test_a_harness_is_never_started_for_its_version(tmp_path, monkeypatch):
    log = tmp_path / "log.jsonl"
    monkeypatch.setenv("FAKE_HARNESS_LOG", str(log))
    adapter = GenericCliAdapter(
        cli_cmd=command(), harness="fake", model="m", model_name="m",
        cache_dir=tmp_path / "cache", delay=0,
    )
    assert "version_executable" not in adapter.run_info()
    asked = []
    with record_run(adapter, version_probe=lambda exe: asked.append(exe) or "x"):
        pass
    assert asked == []
    run = json.loads(adapter.run_metadata_path.read_text(encoding="utf-8"))["runs"][0]
    assert run["cli_version"] is None and run["route"] == "fake"
    assert not log.exists(), "the program was not started at all"
