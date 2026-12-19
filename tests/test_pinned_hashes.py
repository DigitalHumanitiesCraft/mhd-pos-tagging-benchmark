"""The config and command hashes of the frozen runs must stay what they are.

A hash that changes silently makes every stored run look foreign: the cache
skips it and the next call pays for the same answers again. The expected values
come from the plan (table "Pakete", row P1) and from the frozen runs in
runs/v2-2026-12, and are recomputed here from the adapter code.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from mhd_pos_benchmark.adapters.generic_cli import GenericCliAdapter

ROOT = Path(__file__).resolve().parent.parent
RUNS = ROOT / "runs" / "v2-2026-12"

# (route, chunk size) -> config hash. claude passes the system prompt by flag,
# codex and antigravity embed it, so they differ at the same chunk size.
CONFIG_HASHES = {
    ("claude", 200): "03451cebf191",
    ("claude", 2000): "9c84a7d3c37e",
    ("codex", 200): "195ee49c2e9b",
    ("antigravity", 200): "195ee49c2e9b",
    ("codex", 2000): "e41c8327cffc",
    ("antigravity", 2000): "e41c8327cffc",
}

# (route, reasoning effort) -> command hash.
COMMAND_HASHES = {
    ("claude", None): "b329213647d2",
    ("claude", "high"): "b27ca1b05ff8",
    ("codex", "medium"): "251aa3fb916b",
    ("antigravity", None): "66b4ba80a3d7",
}

# split_on_mismatch -> config hash of the local-model runs in c20.
API_CONFIG_HASHES = {False: "0a679097a857", True: "5cc6facb30f4"}


@pytest.fixture
def cli_adapter(monkeypatch, tmp_path):
    monkeypatch.setattr(
        "mhd_pos_benchmark.doctor.resolve_real_executable", lambda name: f"/fake/{name}"
    )

    def build(route, chunk_size, effort):
        return GenericCliAdapter(
            preset=route, model="m", model_name="m", chunk_size=chunk_size,
            reasoning_effort=effort, cache_dir=tmp_path,
        )

    return build


@pytest.mark.parametrize(("route", "chunk_size"), sorted(CONFIG_HASHES))
def test_config_hash_of_the_plan(cli_adapter, route, chunk_size):
    adapter = cli_adapter(route, chunk_size, None)
    assert adapter._cache.config_hash == CONFIG_HASHES[(route, chunk_size)]


@pytest.mark.parametrize(("route", "effort"), sorted(COMMAND_HASHES, key=str))
def test_command_hash_of_the_plan(cli_adapter, route, effort):
    adapter = cli_adapter(route, 200, effort)
    assert adapter._cache._command_hash == COMMAND_HASHES[(route, effort)]


def _stored_hashes(model_dir: Path) -> set[tuple[str | None, str | None]]:
    pairs = set()
    for line in (model_dir / "predictions.jsonl").read_text(encoding="utf-8").splitlines():
        if line.strip():
            entry = json.loads(line)
            pairs.add((entry.get("config_hash"), entry.get("command_hash")))
    return pairs


def _stored_run_dirs() -> list[Path]:
    dirs = sorted(p.parent for p in RUNS.glob("c200*/*/predictions.jsonl")
                  if p.parent.parent.name in ("c200", "c2000"))
    return dirs


def test_the_frozen_runs_are_there():
    assert len(_stored_run_dirs()) == 13


@pytest.mark.parametrize("model_dir", _stored_run_dirs(), ids=lambda p: f"{p.parent.name}/{p.name}")
def test_adapter_reproduces_the_stored_hashes(cli_adapter, model_dir):
    """Every run in c200 and c2000: the code gives the hashes stored with it."""
    meta = json.loads((model_dir / "run_metadata.json").read_text(encoding="utf-8"))
    run = meta["runs"][0]
    effort = run["decoding"].get("reasoning_effort")
    adapter = cli_adapter(run["route"], run["chunk_size"], effort)
    assert _stored_hashes(model_dir) == {
        (adapter._cache.config_hash, adapter._cache._command_hash)
    }


@pytest.mark.parametrize("split", [False, True])
def test_api_config_hash_matches_the_local_model_runs(tmp_path, monkeypatch, split):
    import sys
    import types

    mod = types.ModuleType("openai")
    mod.OpenAI = lambda **kwargs: types.SimpleNamespace()
    monkeypatch.setitem(sys.modules, "openai", mod)
    from mhd_pos_benchmark.adapters.generic_api import GenericApiAdapter

    adapter = GenericApiAdapter(
        api_base="http://localhost:11434/v1", model="qwen2.5:14b", chunk_size=20,
        split_on_mismatch=split, cache_dir=tmp_path,
    )
    stored = _stored_hashes(RUNS / "c20" / "qwen2.5-14b")
    assert (adapter._cache.config_hash, None) in stored
    assert adapter._cache.config_hash == API_CONFIG_HASHES[split]
