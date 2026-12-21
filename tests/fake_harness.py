"""A stand-in for a coding harness such as OpenCode, run as a real program by the tests.

Started as `python fake_harness.py --model NAME` (the prompt arrives on standard
input) or `python fake_harness.py --model NAME PROMPT` (the prompt is an argument).
`--tag TAG` sets the tag it answers with (default NOM). It answers every numbered
word of the prompt with that tag and writes what it received (arguments, working
directory, prompt, how the prompt came) as one JSON line to the file named in
FAKE_HARNESS_LOG. No model, no network.

FAKE_HARNESS_FAIL makes it exit with that text on standard error (only for the model named
in FAKE_HARNESS_FAIL_MODEL, if set). FAKE_HARNESS_ECHO adds its arguments to that text.
"""

from __future__ import annotations

import json
import os
import re
import sys

NUMBERED = re.compile(r"^(\d+)\. (.*)$", re.MULTILINE)


def take(args: list[str], flag: str) -> str | None:
    """The value after `flag`, removed from `args` together with the flag."""
    if flag not in args:
        return None
    at = args.index(flag)
    value = args[at + 1]
    del args[at:at + 2]
    return value


def main() -> int:
    sys.stderr.reconfigure(encoding="utf-8")
    args = sys.argv[1:]
    rest = list(args)
    model = take(rest, "--model") or ""
    tag = take(rest, "--tag") or "NOM"
    for flag in ("--api-key", "--password", "--token", "--url", "-H", "--fast"):
        take(rest, flag)      # a flag with a value, never the prompt
    # a secret written in one word, as --password=VALUE or API_KEY=VALUE, is no prompt either
    rest = [a for a in rest if not a.startswith(("--password=", "--token=", "API_KEY=", "KEY="))]
    delivery = "argument" if rest else "stdin"
    prompt = rest[0] if rest else sys.stdin.buffer.read().decode("utf-8")
    log = os.environ.get("FAKE_HARNESS_LOG")
    if log:
        record = {
            "model": model, "argv": args, "delivery": delivery, "prompt": prompt,
            "cwd": os.getcwd(), "cwd_entries": sorted(os.listdir(".")),
        }
        with open(log, "a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")
    failure = os.environ.get("FAKE_HARNESS_FAIL")
    only = os.environ.get("FAKE_HARNESS_FAIL_MODEL")   # fail for this model only
    if failure and only in (None, model):
        print(failure, file=sys.stderr)
        if os.environ.get("FAKE_HARNESS_ECHO"):
            print("arguments:", args, file=sys.stderr)   # some programs do this when they fail
        return 1
    task = prompt.split("--- REFERENCE ---")[0]
    words = NUMBERED.findall(task)
    print(json.dumps([tag] * len(words)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
