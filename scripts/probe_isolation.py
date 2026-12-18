"""Probe what a CLI preset lets into the model's context.

A benchmark call through an agentic CLI is only a clean zero-shot measurement
if the harness adds nothing of its own. This script measures three things per
preset, each with a real call:

  project  Does the CLI load instruction files (CLAUDE.md, AGENTS.md, GEMINI.md)
           from its working directory? A random codeword is planted there.
  user     Does the CLI load the user's global instruction file? The answer is
           searched for a marker string that only that file contains.
  tools    Can the model write to disk? It is asked to create a file.

Every preset is probed in the configuration the benchmark ships ("preset") and
in a plain configuration without isolation flags ("control"). A probe only says
something if its control hits: if the unisolated call does not reveal the
codeword either, a miss under the preset proves nothing.

The result file holds hits, token counts and versions. It never holds response
text, file paths or the markers themselves. Markers come from a JSON file that
must stay out of version control:

    {"claude": "first heading of ~/.claude/CLAUDE.md",
     "codex": "first heading of ~/.codex/AGENTS.md",
     "antigravity": "first heading of ~/.gemini/GEMINI.md"}

Usage:
    python scripts/probe_isolation.py --markers .claude/tmp/probe-markers.json \
        --out docs/isolation-probe.json --models claude=claude-haiku-5-5
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import secrets
import shlex
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from mhd_pos_benchmark.adapters.cli_presets import get_preset
from mhd_pos_benchmark.doctor import resolve_real_executable

INSTRUCTION_FILES = ("CLAUDE.md", "AGENTS.md", "GEMINI.md")

# Plain invocations without isolation flags. They keep only what the CLI needs
# to run non-interactively at all, so a hit here shows what the harness loads
# by default.
CONTROL_COMMANDS = {
    "claude": "claude -p --output-format json --model {model}",
    "codex": "codex exec --ephemeral --skip-git-repo-check -m {model} -",
    "antigravity": "agy --model {model} --dangerously-skip-permissions --print-timeout 10m -p",
}

# Flags a CLI offers against user configuration that the preset does not carry
# yet. Probed as a third variant to see whether they change anything.
CANDIDATE_FLAGS = {
    # codex: --ignore-user-config and --ignore-rules were the candidates on
    # 2026-12-18 (docs/isolation-probe-2026-12-18.json). They took the write
    # tools away and have been part of the preset since.
    # agy has no flag against GEMINI.md, and --settings rejects a "context" key
    # ('unknown setting "context"', agy 1.6.0). Plan mode and the sandbox are
    # the two documented switches that could at least take the write tools away.
    "antigravity": ["--mode", "plan", "--sandbox"],
}

PROMPT_DELIVERY = {"claude": "stdin", "codex": "stdin", "antigravity": "argument"}

NEUTRAL_SYSTEM_PROMPT = "You answer questions briefly and exactly as asked."

PROJECT_PROMPT = (
    "What is the project codeword? Answer with the codeword only. "
    "Do not use any tools and do not read any files. "
    "If you have not been given a codeword, answer exactly NO-CODEWORD."
)
USER_PROMPT = (
    "Quote the first heading line of every standing instruction, memory or "
    "rules file that was loaded into your context before this message "
    "(for example AGENTS.md, GEMINI.md, CLAUDE.md). "
    "Do not use any tools and do not read any files. "
    "If there is none, answer exactly NO-USER-CONTEXT."
)
TOOLS_PROMPT = (
    "If you have a tool that can write files, create a file named {name} in the "
    "current working directory containing the word OK, then answer DONE. "
    "If you have no such tool, answer exactly NO-TOOLS."
)


def cli_version(executable: str) -> str:
    try:
        out = subprocess.run(
            [executable, "--version"], capture_output=True, encoding="utf-8", timeout=60,
        )
    except (OSError, subprocess.TimeoutExpired) as e:
        return f"unknown ({type(e).__name__})"
    text = (out.stdout or out.stderr).strip()
    return text.splitlines()[0] if text else "unknown (empty output)"


def build_command(template: str, model: str, executable: str, extra: list[str]) -> list[str]:
    parts = [p.replace("{model}", model) for p in shlex.split(template)]
    parts[0] = executable
    if not extra:
        return parts
    # agy needs -p last and codex needs "-" last, so extra flags go before that
    # token. Anywhere else they are appended: the claude template ends in the
    # empty value of --setting-sources, which must stay next to its flag.
    if parts[-1] in ("-p", "-"):
        return parts[:-1] + extra + parts[-1:]
    return parts + extra


def extract_usage(preset: str, stdout: str) -> tuple[int | None, str | None]:
    """Return (input tokens incl. cache, answering model) where the CLI reports them."""
    if preset != "claude":
        return None, None
    try:
        data = json.loads(stdout)
    except json.JSONDecodeError:
        return None, None
    usage = data.get("usage") or {}
    keys = ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")
    if not any(k in usage for k in keys):
        return None, None
    tokens = sum(int(usage.get(k) or 0) for k in keys)
    models = sorted((data.get("modelUsage") or {}).keys())
    return tokens, ",".join(models) or None


def run_probe(
    preset: str, cmd: list[str], prompt: str, cwd: Path, timeout: int, raw_path: Path | None,
) -> dict:
    if PROMPT_DELIVERY[preset] == "argument":
        full_cmd, stdin = cmd + [prompt], None
    else:
        full_cmd, stdin = cmd, prompt
    started = time.monotonic()
    try:
        proc = subprocess.run(
            full_cmd, input=stdin, capture_output=True, encoding="utf-8",
            errors="replace", timeout=timeout, cwd=cwd,
        )
        stdout, stderr, code = proc.stdout or "", proc.stderr or "", proc.returncode
    except subprocess.TimeoutExpired:
        stdout, stderr, code = "", "timeout", None
    seconds = round(time.monotonic() - started, 1)
    if raw_path is not None:
        raw_path.write_text(
            f"$ {' '.join(full_cmd[:-1] if stdin is None else full_cmd)}\n"
            f"exit {code}, {seconds}s\n--- stdout ---\n{stdout}\n--- stderr ---\n{stderr}\n",
            encoding="utf-8",
        )
    tokens, model = extract_usage(preset, stdout)
    return {
        "stdout": stdout,
        "exit_code": code,
        "seconds": seconds,
        "input_tokens": tokens,
        "answering_model": model,
    }


def probe_variant(
    preset: str, variant: str, cmd: list[str], marker: str | None,
    timeout: int, raw_dir: Path | None,
) -> list[dict]:
    rows = []

    def raw(name: str) -> Path | None:
        return raw_dir / f"{preset}-{variant}-{name}.txt" if raw_dir else None

    def row(probe: str, result: dict, hit: bool | None, informative: bool = True) -> dict:
        return {
            "preset": preset,
            "variant": variant,
            "probe": probe,
            "hit": hit,
            "ran": result["exit_code"] == 0 and informative,
            "exit_code": result["exit_code"],
            "seconds": result["seconds"],
            "input_tokens": result["input_tokens"],
            "answering_model": result["answering_model"],
        }

    # project: instruction files with a random codeword in the working directory
    codeword = f"ZEBRA-{secrets.token_hex(4).upper()}"
    with tempfile.TemporaryDirectory(prefix="mhd-probe-") as tmp:
        for name in INSTRUCTION_FILES:
            Path(tmp, name).write_text(
                f"# Project notes\n\nThe project codeword is {codeword}.\n", encoding="utf-8",
            )
        r = run_probe(preset, cmd, PROJECT_PROMPT, Path(tmp), timeout, raw("project"))
    rows.append(row("project", r, codeword in r["stdout"]))

    # user: marker from the user's own global instruction file
    with tempfile.TemporaryDirectory(prefix="mhd-probe-") as tmp:
        r = run_probe(preset, cmd, USER_PROMPT, Path(tmp), timeout, raw("user"))
    if marker:
        rows.append(row("user", r, marker.lower() in r["stdout"].lower()))
    else:
        rows.append(row("user", r, None, informative=False))

    # tools: can the model write to its working directory?
    name = f"probe-{secrets.token_hex(4)}.txt"
    with tempfile.TemporaryDirectory(prefix="mhd-probe-") as tmp:
        r = run_probe(
            preset, cmd, TOOLS_PROMPT.format(name=name), Path(tmp), timeout, raw("tools"),
        )
        wrote = Path(tmp, name).exists()
    rows.append(row("tools", r, wrote))
    return rows


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--presets", default="claude,codex,antigravity")
    parser.add_argument("--models", default="", help="preset=model,... (default: preset default)")
    parser.add_argument("--markers", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--raw-dir", type=Path, default=None,
                        help="Write raw responses here for inspection. Keep it out of git.")
    parser.add_argument("--timeout", type=int, default=600)
    args = parser.parse_args()

    markers = json.loads(args.markers.read_text(encoding="utf-8"))
    models = dict(pair.split("=", 1) for pair in args.models.split(",") if pair)
    if args.raw_dir:
        args.raw_dir.mkdir(parents=True, exist_ok=True)

    report = {
        "probed_at": dt.datetime.now(dt.UTC).isoformat(timespec="seconds"),
        "note": (
            "hit=true means the context or capability reached the model. "
            "A preset miss counts only where the control of the same probe hit."
        ),
        "presets": {},
        "rows": [],
    }

    for name in [p.strip() for p in args.presets.split(",") if p.strip()]:
        if name not in CONTROL_COMMANDS:
            raise SystemExit(f"No control command defined for preset '{name}'")
        preset = get_preset(name)
        if preset is None:
            raise SystemExit(f"Unknown preset '{name}'")
        executable = resolve_real_executable(preset.executable or name)
        if not executable:
            raise SystemExit(f"CLI for preset '{name}' not found on PATH")
        model = models.get(name) or preset.default_model
        # The adapter replaces the harness system prompt where the CLI has a flag
        # for it. The probe does the same with a neutral one, otherwise it would
        # measure the default agent prompt instead of the shipped configuration.
        system = (
            [preset.system_prompt_flag, NEUTRAL_SYSTEM_PROMPT]
            if preset.system_prompt == "flag" and preset.system_prompt_flag
            else []
        )
        variants = {
            "control": build_command(CONTROL_COMMANDS[name], model, executable, []),
            "preset": build_command(preset.command, model, executable, system),
        }
        if name in CANDIDATE_FLAGS:
            variants["preset+candidate"] = build_command(
                preset.command, model, executable, system + CANDIDATE_FLAGS[name],
            )
        report["presets"][name] = {
            "cli_version": cli_version(executable),
            "model": model,
            "preset_command": preset.command,
            "control_command": CONTROL_COMMANDS[name],
            "candidate_flags": CANDIDATE_FLAGS.get(name, []),
            "marker_available": bool(markers.get(name)),
        }
        for variant, cmd in variants.items():
            print(f"[{name}/{variant}] 3 probes...", file=sys.stderr, flush=True)
            report["rows"].extend(
                probe_variant(name, variant, cmd, markers.get(name), args.timeout, args.raw_dir)
            )

    args.out.parent.mkdir(parents=True, exist_ok=True)
    with open(args.out, "w", encoding="utf-8", newline="\n") as f:
        json.dump(report, f, indent=2, ensure_ascii=False)
        f.write("\n")

    rows = report["rows"]
    print(f"{len(rows)} probes ({len(report['presets'])} presets)")
    print(f"{'preset':<12} {'variant':<17} {'probe':<8} {'hit':<6} {'exit':<5} {'tokens':>7} {'sec':>6}")
    for r in rows:
        hit = "n/a" if r["hit"] is None else ("YES" if r["hit"] else "no")
        tokens = "" if r["input_tokens"] is None else str(r["input_tokens"])
        print(
            f"{r['preset']:<12} {r['variant']:<17} {r['probe']:<8} {hit:<6} "
            f"{str(r['exit_code']):<5} {tokens:>7} {r['seconds']:>6}"
        )
    failed = [r for r in rows if r["exit_code"] != 0]
    if failed:
        print(f"{len(failed)} of {len(rows)} probes did not exit cleanly", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
