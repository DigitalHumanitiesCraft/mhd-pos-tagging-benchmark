"""Tests for `mhd-bench site-data` (evaluation/site_data.py).

Synthetic runs only, except the golden test at the end, which needs the ReM
corpus and is skipped without it.

The synthetic document P001 has 300 evaluable tokens (t0..t299 in sentences of
ten) and one non-evaluable token (n1) behind t2:

    t0   truncated under input form version 1 (two parts), gold NOM
    t1   VA* token (HiTS VAFIN), gold VEX
    n1   not evaluable
    t2.. gold cycles NOM, VRB, ADV, PRP by index

Runs, with the indices they get wrong (index = position among the 300):

    claude-a      none                         route claude, 300 correct
    gemini-d-low  8                            route antigravity, 299
    gpt-b         i % 7 == 3 (43 tokens)       route codex, 257
    qwen-c        i % 7 == 5, 0, 1 (45)        route http endpoint, own config hash, 255
"""

from __future__ import annotations

import json
import os
import shutil
from pathlib import Path

import pytest
from click.testing import CliRunner

from mhd_pos_benchmark.cli import cli
from mhd_pos_benchmark.data.corpus import Document, Token
from mhd_pos_benchmark.evaluation.significance import holm_adjust
from mhd_pos_benchmark.evaluation.site_data import (
    GroupSpec,
    SiteConfig,
    build_payloads,
    discover_runs,
    dumps,
    parse_paper_readme,
    review_sets_result,
    write_site_data,
)

CYCLE = ["NOM", "VRB", "ADV", "PRP"]
N = 300


def make_document() -> Document:
    tokens = []
    for i in range(N):
        gold = CYCLE[i % 4]
        hits = {0: "NA"}.get(i, "VVFIN")
        form, parts, lemma = f"w{i}", (), f"l{i}"
        if i == 0:
            form, parts = "heiligo", ("heili", "go")
        if i == 1:
            hits, gold = "VAFIN", "VEX"
        tokens.append(Token(
            id=f"t{i}", form_diplomatic=form, form_modernized=form, pos_hits=hits,
            pos_mhdbdb=gold, lemma=lemma, sentence=i // 10, dipl_parts=parts,
        ))
    tokens.insert(3, Token(
        id="n1", form_diplomatic="$.", form_modernized="$.", pos_hits="$.", pos_mhdbdb=None,
        lemma=None, sentence=0,
    ))
    return Document(id="P001", title="Synthetic text", genre="P", tokens=tokens)


GOLD = [t.pos_mhdbdb for t in make_document().mappable_tokens]


def predictions(wrong: set[int]) -> list[str]:
    return ["ADJ" if i in wrong else g for i, g in enumerate(GOLD)]


WRONG = {
    "claude-a": set(),
    "gemini-d-low": {8},
    "gpt-b": {i for i in range(N) if i % 7 == 3},
    "qwen-c": {i for i in range(N) if i % 7 == 5} | {0, 1},
}


def write_run(folder: Path, preds: list[str], config_hash: str, entries: list[dict] | None = None) -> None:
    folder.mkdir(parents=True)
    line = {"document_id": "P001", "predictions": preds, "config_hash": config_hash}
    (folder / "predictions.jsonl").write_text(json.dumps(line) + "\n", encoding="utf-8")
    if entries is not None:
        (folder / "run_metadata.json").write_text(
            json.dumps({"runs": entries, "schema_version": 1}), encoding="utf-8")


def entry(model, route, config_hash, status="completed", calls=3, decoding=None, started="2026-12-18T10:00:00Z"):
    return {
        "status": status, "model": model, "route": route, "chunk_size": 200,
        "config_hash": config_hash, "wall_seconds": 12.5, "counters": {"calls_total": calls},
        "documents_from_cache": [], "decoding": decoding or {}, "started_at": started,
    }


README = """\
# Frozen runs

| Run | Chunk size | Config hash | File date | Route |
|---|---:|---|---|---|
| `m-a` | 200 | `a1b2` | 2026-12-17 | `codex`, not isolated |
| `m-b` | 200 | `a1b2` | 2026-04-08 | not recorded |
"""

OLD_WRONG = {"m-a": {0, 7}, "m-b": {20}}


def make_runs(runs: Path) -> None:
    main = runs / "v2" / "c200"
    write_run(main / "claude-a", predictions(WRONG["claude-a"]), "h1",
              [entry("claude-a", "claude", "h1")])
    write_run(main / "gemini-d-low", predictions(WRONG["gemini-d-low"]), "h1",
              [entry("gemini-d-low", "antigravity", "h1",
                     decoding={"reasoning_effort": None, "reasoning_effort_source": "cli default"})])
    write_run(main / "gpt-b", predictions(WRONG["gpt-b"]), "h1",
              [entry("gpt-b", "codex", "h1", status="failed", calls=1),
               entry("gpt-b", "codex", "h1", calls=9, started="2026-12-18T11:00:00Z",
                     decoding={"reasoning_effort": "medium", "reasoning_effort_source": "flag"}),
               entry("gpt-b", "codex", "h1", calls=0, started="2026-12-18T12:00:00Z")])
    write_run(main / "qwen-c", predictions(WRONG["qwen-c"]), "h2",
              [entry("qwen:c", "http://localhost:11434/v1", "h2")])
    old = runs / "old"
    old.mkdir(parents=True)
    (old / "README.md").write_text(README, encoding="utf-8")
    for name, wrong in OLD_WRONG.items():
        write_run(old / name, predictions(wrong), "a1b2")
    (runs / "scratch").mkdir()          # an unknown folder directly under runs/ is ignored


CONFIG = SiteConfig(
    document_ids=("P001",),
    groups=(
        GroupSpec("g-main", "Main", "2", 200, False, "v2/c200", True),
        GroupSpec("g-old", "Old", "1", 200, True, "old", False),
    ),
    strict_roots=("v2",),
    variance_path=None, variance_models=(), variance_reps=3,
    delta_parser=(), delta_chunk=(), delta_route=(), review_root=None,
)


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    runs = tmp_path_factory.mktemp("runs")
    make_runs(runs)
    return runs, build_payloads([make_document()], runs, CONFIG)


# ------------------------------------------------------------------ discovery


def test_groups_and_run_ids(built):
    meta = built[1]["meta.json"]
    assert [g["key"] for g in meta["groups"]] == ["g-main", "g-old"]
    assert [g["archived"] for g in meta["groups"]] == [False, True]
    assert meta["groups"][0]["runs"] == [
        "g-main/claude-a", "g-main/gemini-d-low", "g-main/gpt-b", "g-main/qwen-c"]
    assert meta["groups"][1]["runs"] == ["g-old/m-b", "g-old/m-a"]
    assert meta["benchmark"] == {
        "documents": 1, "tokens_evaluable": 300, "tokens_va": 1, "sentences": 30,
        "input_form_version": "2",
    }
    assert meta["documents"] == [{
        "id": "P001", "title": "Synthetic text", "genre": "P",
        "tokens_total": 301, "tokens_evaluable": 300, "sentences": 30}]
    assert set(GOLD) <= set(meta["tags"])
    # the files: five general ones, one per run, one per document
    assert sorted(built[1]) == sorted([
        "meta.json", "leaderboard.json", "deltas.json", "variance.json", "review_sets.json",
        *(f"runs/g-main__{m}.json" for m in WRONG), "runs/g-old__m-a.json", "runs/g-old__m-b.json",
        "tokens/P001.json"])


def test_unknown_subfolder_of_a_strict_root_is_an_error(tmp_path):
    make_runs(tmp_path)
    (tmp_path / "v2" / "extra").mkdir()
    with pytest.raises(ValueError, match="unknown sub-folder v2/extra"):
        discover_runs(tmp_path, CONFIG)


def test_a_run_folder_without_predictions_is_an_error(tmp_path):
    make_runs(tmp_path)
    (tmp_path / "v2" / "c200" / "empty").mkdir()
    with pytest.raises(ValueError, match="empty has no predictions.jsonl"):
        discover_runs(tmp_path, CONFIG)


def test_unknown_folder_directly_under_runs_is_ignored(tmp_path):
    make_runs(tmp_path)
    (tmp_path / "effort-probe").mkdir()
    assert len(discover_runs(tmp_path, CONFIG)) == 6


def test_a_run_without_readme_row_is_an_error(tmp_path):
    make_runs(tmp_path)
    write_run(tmp_path / "old" / "m-z", predictions(set()), "a1b2")
    with pytest.raises(ValueError, match="no row for m-z"):
        discover_runs(tmp_path, CONFIG)


def test_documents_must_be_the_pinned_ones(built):
    other = make_document()
    other.id = "P002"
    with pytest.raises(ValueError, match="not the pinned"):
        build_payloads([other], built[0], CONFIG)


# ------------------------------------------------------------- leaderboard rows


def rows(built, group="g-main"):
    return {r["id"].split("/")[1]: r for r in built[1]["leaderboard.json"]["groups"][group]["runs"]}


def test_run_row_fields(built):
    a, d, b, c = (rows(built)[m] for m in ("claude-a", "gemini-d-low", "gpt-b", "qwen-c"))
    assert [r["id"] for r in built[1]["leaderboard.json"]["groups"]["g-main"]["runs"]] == [
        "g-main/claude-a", "g-main/gemini-d-low", "g-main/gpt-b", "g-main/qwen-c"]
    assert (a["tokens"], a["correct"], a["accuracy"]) == (300, 300, 1.0)
    assert (d["correct"], b["correct"], c["correct"]) == (299, 257, 255)
    assert a["va_excluded"] == {
        "tokens": 299, "correct": 299, "accuracy": 1.0, "wilson": a["va_excluded"]["wilson"]}
    assert c["va_excluded"]["tokens"] == 299 and c["va_excluded"]["correct"] == 255
    assert 0.0 < a["wilson"][0] < 1.0 <= a["wilson"][1] + 1e-12
    assert (a["family"], d["family"], b["family"], c["family"]) == ("claude", "gemini", "gpt", "local")
    assert (a["route"], d["route"], b["route"], c["route"]) == ("claude", "antigravity", "codex", "api")
    assert (a["isolated"], d["isolated"], b["isolated"], c["isolated"]) == (True, False, False, None)
    assert (a["reasoning"], a["reasoning_source"]) == (None, "not recorded")
    assert (d["reasoning"], d["reasoning_source"]) == ("low", "model id")
    assert (b["reasoning"], b["reasoning_source"]) == ("medium", "flag")
    assert (c["reasoning"], c["reasoning_source"]) == (None, "not recorded")
    assert [r["config_hash"] for r in (a, d, b, c)] == ["h1", "h1", "h1", "h2"]
    assert a["route_source"] == "logged"
    assert a["date"] == "2026-12-18" and a["wall_seconds"] == 12.5
    # gpt-b has a failed attempt, a completed run with 9 calls and a later replay with none
    assert (b["calls"], b["failed_attempts"]) == (9, 1)
    assert (a["calls"], a["failed_attempts"], a["usage"], a["documents_from_cache"]) == (3, 0, None, [])
    assert a["macro_f1"] == 1.0 and c["macro_f1"] < 1.0


def test_archived_rows_come_from_the_readme(built):
    m_a, m_b = rows(built, "g-old")["m-a"], rows(built, "g-old")["m-b"]
    assert (m_a["route"], m_a["route_source"], m_a["isolated"]) == ("codex", "paper draft, not logged", False)
    assert (m_b["route"], m_b["isolated"], m_b["date"]) == (None, None, "2026-04-08")
    assert (m_a["config_hash"], m_a["chunk_size"], m_a["date"]) == ("a1b2", 200, "2026-12-17")
    assert (m_a["wall_seconds"], m_a["calls"], m_a["failed_attempts"], m_a["usage"]) == (None,) * 4
    assert (m_a["reasoning"], m_a["reasoning_source"]) == (None, "not recorded")
    assert m_a["correct"] == 298 and m_b["correct"] == 299


def test_readme_table_is_parsed():
    rows_ = parse_paper_readme(README)
    assert rows_["m-a"] == {"chunk_size": 200, "config_hash": "a1b2", "date": "2026-12-17", "route": "codex"}
    assert rows_["m-b"]["route"] is None
    with pytest.raises(ValueError, match="no run table"):
        parse_paper_readme("nothing here")


# ------------------------------------------------------------------- pairs, Holm


def test_holm_is_one_family_over_all_pairs_of_the_group(built):
    group = built[1]["leaderboard.json"]["groups"]["g-main"]
    pairs = group["pairs"]
    # qwen-c has another config hash, and still all 6 pairs of 4 runs are one family
    assert group["family_size"] == len(pairs) == 6
    assert len({frozenset((p["a"], p["b"])) for p in pairs}) == 6
    assert holm_adjust([p["p_mcnemar"] for p in pairs]) == [p["p_holm"] for p in pairs]
    assert holm_adjust([p["sentence"]["p"] for p in pairs]) == [p["sentence"]["p_holm"] for p in pairs]
    smallest = min(pairs, key=lambda p: p["p_mcnemar"])
    assert (smallest["a"], smallest["b"]) == ("g-main/claude-a", "g-main/qwen-c")
    assert smallest["p_holm"] == pytest.approx(6 * smallest["p_mcnemar"])
    by = {(p["a"].split("/")[1], p["b"].split("/")[1]): p for p in pairs}
    assert (by["claude-a", "qwen-c"]["n_a_only"], by["claude-a", "qwen-c"]["n_b_only"]) == (45, 0)
    assert by["claude-a", "qwen-c"]["diff_pp"] == pytest.approx(100 * 45 / 300)
    assert (by["gpt-b", "qwen-c"]["n_a_only"], by["gpt-b", "qwen-c"]["n_b_only"]) == (45, 43)
    robust = {k for k, p in by.items() if p["robust"]}
    assert robust == {("claude-a", "gpt-b"), ("claude-a", "qwen-c"),
                      ("gemini-d-low", "gpt-b"), ("gemini-d-low", "qwen-c")}
    assert group["robust_pairs"] == 4
    # a is the run with more correct tokens
    assert all(rows(built)[p["a"].split("/")[1]]["correct"] >= rows(built)[p["b"].split("/")[1]]["correct"]
               for p in pairs)


def test_indistinguishable_from_best(built):
    group = built[1]["leaderboard.json"]["groups"]["g-main"]
    assert group["best"] == "g-main/claude-a"
    flags = {r["id"].split("/")[1]: r["indistinguishable_from_best"] for r in group["runs"]}
    assert flags == {"claude-a": True, "gemini-d-low": True, "gpt-b": False, "qwen-c": False}


def test_a_group_with_one_run_has_no_pairs(tmp_path):
    make_runs(tmp_path)
    for name in ("gemini-d-low", "gpt-b", "qwen-c"):
        shutil.rmtree(tmp_path / "v2" / "c200" / name)
    group = build_payloads([make_document()], tmp_path, CONFIG)["leaderboard.json"]["groups"]["g-main"]
    assert (group["pairs"], group["family_size"], group["robust_pairs"]) == ([], 0, 0)
    assert group["runs"][0]["indistinguishable_from_best"] is True


# ------------------------------------------------------------------- run files


def test_run_file(built):
    run = built[1]["runs/g-main__qwen-c.json"]
    assert run["id"] == "g-main/qwen-c"
    assert [t["tag"] for t in run["per_tag"]] == sorted(t["tag"] for t in run["per_tag"])
    assert {"ADJ", "VEX"} <= {t["tag"] for t in run["per_tag"]}
    counts = [c["count"] for c in run["confusions"]]
    assert counts == sorted(counts, reverse=True)
    assert sum(counts) == 45 and all(c["gold"] != c["predicted"] for c in run["confusions"])
    assert run["per_document"] == [
        {"id": "P001", "tokens": 300, "correct": 255, "accuracy": 255 / 300}]
    # the one VA* token is wrong (tagged ADJ) and is one of 45 errors
    assert run["va"] == {"tokens": 1, "predicted_vrb": 0, "predicted_vex": 0, "predicted_other": 1,
                         "share_of_errors": 1 / 45}
    # t0 is the only truncated token and qwen-c has it wrong
    assert run["truncated_v1"] == {"tokens": 1, "correct": 0}
    assert run["rest"] == {"tokens": 299, "correct": 255}
    clean = built[1]["runs/g-main__claude-a.json"]
    assert clean["va"]["predicted_vex"] == 1 and clean["va"]["share_of_errors"] is None


# ------------------------------------------------------------------ token files


def test_token_file_shape(built):
    tf = built[1]["tokens/P001.json"]
    assert tf["runs"] == [
        "g-main/claude-a", "g-main/gemini-d-low", "g-main/gpt-b", "g-main/qwen-c",
        "g-old/m-a", "g-old/m-b"]
    assert tf["tags"] == sorted(set(GOLD) | {"ADJ"})
    assert [len(s) for s in tf["sentences"]] == [11] + [10] * 29
    first = tf["sentences"][0]
    t0, t1, t2, n1 = first[0], first[1], first[2], first[3]
    assert t0["f"] == "heiligo" and t0["f1"] == "heili"
    assert "f1" not in t1 and "f1" not in t2
    assert t1["va"] is True and "va" not in t0 and "va" not in t2
    assert (t1["g"], t1["h"], t1["l"]) == ("VEX", "VAFIN", "l1")
    # the non-evaluable token stays in the sentence, without gold and predictions
    assert n1 == {"i": "n1", "f": "$.", "g": None, "h": "$.", "l": None}
    # p indexes tags, one per run, in the order of "runs"
    assert [tf["tags"][i] for i in t0["p"]] == ["NOM", "NOM", "NOM", "ADJ", "ADJ", "NOM"]
    assert [tf["tags"][i] for i in t1["p"]] == ["VEX", "VEX", "VEX", "ADJ", "VEX", "VEX"]
    assert sum("p" in t for s in tf["sentences"] for t in s) == 300
    assert sum("f1" in t for s in tf["sentences"] for t in s) == 1


# --------------------------------------------------------------- write, determinism


def test_two_builds_are_byte_identical(built, tmp_path):
    write_site_data(tmp_path / "one", built[1])
    write_site_data(tmp_path / "two", build_payloads([make_document()], built[0], CONFIG))
    files = sorted(p.relative_to(tmp_path / "one").as_posix() for p in (tmp_path / "one").rglob("*.json"))
    assert len(files) == 12
    for rel in files:
        assert (tmp_path / "one" / rel).read_bytes() == (tmp_path / "two" / rel).read_bytes(), rel


def test_output_format(built, tmp_path):
    write_site_data(tmp_path, built[1])
    raw = (tmp_path / "meta.json").read_bytes()
    assert raw.endswith(b"}\n") and b"\r" not in raw
    assert raw.decode("utf-8") == dumps(built[1]["meta.json"])
    assert raw.startswith(b'{\n "benchmark": {\n  "documents": 1,')
    assert str(tmp_path) not in raw.decode("utf-8")


def test_write_replaces_json_files_of_an_earlier_build(built, tmp_path):
    (tmp_path / "runs").mkdir()
    (tmp_path / "runs" / "stale__run.json").write_text("{}", encoding="utf-8")
    (tmp_path / "keep.txt").write_text("x", encoding="utf-8")
    write_site_data(tmp_path, built[1])
    assert not (tmp_path / "runs" / "stale__run.json").exists()
    assert (tmp_path / "keep.txt").exists()


# ------------------------------------------ deltas, variance, review sets (full config)

FULL = SiteConfig(
    document_ids=("P001",),
    groups=CONFIG.groups,
    strict_roots=("v2",),
    variance_path="v2/variance", variance_models=("claude-a",), variance_reps=3,
    delta_parser=(("g-old/m-a", "g-main/claude-a", 200),),
    delta_chunk=(("g-old/m-b", "g-main/claude-a"),),
    delta_route=(("g-main/gpt-b", "g-main/claude-a"),),
    review_root="v2",
    review_runs={"r1": ("variance/rep-1", "claude-a"), "r2": ("variance/rep-2", "claude-a")},
    review_sets=(("one model, two runs", "one model, 2 runs", ("r1", "r2"), ("r1",)),),
)
REPS = {1: set(), 2: {1, 20}, 3: {20, 30}}


@pytest.fixture(scope="module")
def full(tmp_path_factory):
    runs = tmp_path_factory.mktemp("runs_full")
    make_runs(runs)
    for k, wrong in REPS.items():
        write_run(runs / "v2" / "variance" / f"rep-{k}" / "claude-a", predictions(wrong), "h1")
    return build_payloads([make_document()], runs, FULL)


def test_parser_delta_splits_truncated_and_rest(full):
    (row,) = full["deltas.json"]["parser"]
    assert (row["before"], row["after"], row["chunk_size"]) == ("g-old/m-a", "g-main/claude-a", 200)
    # m-a is wrong on t0 (truncated) and t7, claude-a is right on both
    assert (row["tokens"], row["before_correct"], row["after_correct"]) == (300, 298, 300)
    assert (row["changed"], row["won"], row["lost"], row["wrong_to_other_wrong"]) == (2, 2, 0, 0)
    assert row["diff_pp"] == pytest.approx(100 * 2 / 300) and 0 < row["p_mcnemar"] < 1
    assert (row["truncated"]["tokens"], row["truncated"]["won"]) == (1, 1)
    assert (row["rest"]["tokens"], row["rest"]["won"]) == (299, 1)


def test_chunk_and_route_deltas(full):
    (chunk,) = full["deltas.json"]["chunk"]
    assert (chunk["before"], chunk["after"], chunk["won"], chunk["lost"]) == ("g-old/m-b", "g-main/claude-a", 1, 0)
    assert "truncated" not in chunk
    (route,) = full["deltas.json"]["route"]
    assert (route["before_correct"], route["after_correct"], route["won"]) == (257, 300, 43)


def test_unknown_run_in_a_delta_is_an_error(tmp_path):
    make_runs(tmp_path)
    bad = SiteConfig(**{**FULL.__dict__, "delta_route": (("g-main/nope", "g-main/claude-a"),),
                        "variance_path": None, "variance_models": (), "review_root": None})
    with pytest.raises(ValueError, match="unknown run 'g-main/nope'"):
        build_payloads([make_document()], tmp_path, bad)


def test_variance_summary_and_pairs(full):
    (model,) = full["variance.json"]["models"]
    assert model["model"] == "claude-a"
    assert [(r["name"], r["correct"]) for r in model["summary"]["runs"]] == [
        ("rep-1", 300), ("rep-2", 298), ("rep-3", 298)]
    assert model["summary"]["flip"]["count"] == 3
    pairs = {(p["before"], p["after"]): p for p in model["pairs"]}
    assert list(pairs) == [("rep-1", "rep-2"), ("rep-1", "rep-3"), ("rep-2", "rep-3")]
    assert (pairs["rep-1", "rep-2"]["changed"], pairs["rep-1", "rep-2"]["won"], pairs["rep-1", "rep-2"]["lost"]) == (2, 0, 2)
    assert (pairs["rep-2", "rep-3"]["won"], pairs["rep-2", "rep-3"]["lost"], pairs["rep-2", "rep-3"]["changed"]) == (1, 1, 2)


def test_repetitions_two_and_three_are_in_the_token_files(full):
    runs = full["tokens/P001.json"]["runs"]
    assert runs[-2:] == ["variance/rep-2/claude-a", "variance/rep-3/claude-a"]
    assert len(runs) == 8
    tf = full["tokens/P001.json"]
    t20 = next(t for s in tf["sentences"] for t in s if t["i"] == "t20")
    assert [tf["tags"][i] for i in t20["p"]][-2:] == ["ADJ", "ADJ"]


def test_review_sets_in_both_gold_modes(full):
    result = full["review_sets.json"]
    assert result["runs"] == {"r1": "variance/rep-1/claude-a", "r2": "variance/rep-2/claude-a"}
    raw, va = result["gold"]["raw"], result["gold"]["va-excluded"]
    assert (raw["tokens"], va["tokens"]) == (300, 299)
    # rep-1 and rep-2 differ on t1 (the VA* token) and t20
    assert (raw["sets"][0]["flagged"], va["sets"][0]["flagged"]) == (2, 1)
    ref = raw["sets"][0]["references"][0]
    assert (ref["run"], ref["flagged_errors"], ref["reference_errors"]) == ("r1", 0, 0)


def test_review_sets_result_rejects_runs_with_other_gold():
    doc = make_document()
    ok = [(g, g) for g in GOLD]
    bad = [("XXX" if i == 5 else g, g) for i, g in enumerate(GOLD)]
    with pytest.raises(ValueError, match="other gold tags"):
        review_sets_result([doc], {"a": ok, "b": bad}, {"a": ("d", "m"), "b": ("d", "m")},
                           (("s", "k", ("a", "b"), ("a",)),))


def test_the_command_is_registered():
    result = CliRunner().invoke(cli, ["site-data", "--help"])
    assert result.exit_code == 0 and "--runs-dir" in result.output and "--out" in result.output


# ------------------------------------------------------------------ golden test


def _corpus() -> Path | None:
    from mhd_pos_benchmark.doctor import find_corpus_dir

    env = os.environ.get("MHD_CORPUS_DIR")
    if env and Path(env).is_dir():
        return Path(env)
    return find_corpus_dir()


REPO = Path(__file__).resolve().parents[1]

# Correct tokens of 7,531 per run. The v2 numbers are those of
# docs/analysis/v2-2026-12/stats-c200-raw.json, stats-c2000-raw.json and
# local-qwen.json, the paper numbers those of docs/analysis/2026-12-18/stats-raw.json.
GOLDEN_CORRECT = {
    "v2-c200/claude-fable-5-2": 6970, "v2-c200/claude-opus-5-5": 6920,
    "v2-c200/claude-opus-5-5-high": 6879, "v2-c200/gemini-4-carbon-low": 6969,
    "v2-c200/gemini-4-neon-low": 6963, "v2-c200/gemini-4-neon-medium": 6964,
    "v2-c200/gpt-6.2-sol": 6921, "v2-c200/gpt-6.3-astra": 6954,
    "v2-c2000/claude-fable-5-2": 6992, "v2-c2000/claude-opus-5-5": 6950,
    "v2-c2000/gemini-4-carbon-low": 6974, "v2-c2000/gemini-4-neon-medium": 6997,
    "v2-c2000/gpt-6.3-astra": 6966,
    "v2-c20-local/qwen2.5-14b": 4718,
    "paper-c200/claude-fable-5-2": 6865, "paper-c200/claude-opus-5-5-high": 6777,
    "paper-c200/gemini-3.1-pro-preview": 6784, "paper-c200/gemini-4-carbon-low": 6929,
    "paper-c200/gemini-4-hydrogen-low": 6824, "paper-c200/gemini-4-neon-low": 6909,
    "paper-c200/gemini-4-neon-medium": 6935, "paper-c200/gpt-6.2-sol": 6827,
    "paper-c200/gpt-6.3-astra": 6875,
    "paper-c2000/gemini-4-carbon-low-c2000": 6963, "paper-c2000/gemini-4-neon-medium-c2000": 6942,
    "paper-c2000/gpt-6.3-astra-c2000": 6919,
}


@pytest.fixture(scope="module")
def golden(tmp_path_factory):
    corpus = _corpus()
    if corpus is None or not (REPO / "runs" / "v2-2026-12").is_dir():
        pytest.skip("needs the ReM corpus (set MHD_CORPUS_DIR) and the frozen runs")
    out = tmp_path_factory.mktemp("site")
    result = CliRunner().invoke(cli, [
        "site-data", str(corpus), "--out", str(out), "--runs-dir", str(REPO / "runs")])
    assert result.exit_code == 0, result.output
    return out


def test_golden_correct_tokens_of_every_run(golden):
    board = json.loads((golden / "leaderboard.json").read_text(encoding="utf-8"))["groups"]
    got = {r["id"]: r["correct"] for g in board.values() for r in g["runs"]}
    assert got == GOLDEN_CORRECT
    assert all(r["tokens"] == 7531 for g in board.values() for r in g["runs"])


def test_golden_robust_pairs_and_constants(golden):
    board = json.loads((golden / "leaderboard.json").read_text(encoding="utf-8"))["groups"]
    assert (board["v2-c200"]["robust_pairs"], board["v2-c200"]["family_size"]) == (9, 28)
    assert (board["v2-c2000"]["robust_pairs"], board["v2-c2000"]["family_size"]) == (3, 10)
    assert (board["paper-c200"]["robust_pairs"], board["paper-c200"]["family_size"]) == (22, 36)
    assert board["v2-c20-local"]["pairs"] == []
    meta = json.loads((golden / "meta.json").read_text(encoding="utf-8"))
    assert meta["benchmark"] == {
        "documents": 8, "tokens_evaluable": 7531, "tokens_va": 310, "sentences": 756,
        "input_form_version": "2"}
    assert len(meta["tags"]) == 16
    for path in sorted((golden / "runs").glob("*.json")):
        run = json.loads(path.read_text(encoding="utf-8"))
        assert run["truncated_v1"]["tokens"] == 235 and run["rest"]["tokens"] == 7296, path.name
        assert run["va"]["tokens"] == 310, path.name
    assert len(list((golden / "runs").glob("*.json"))) == 26
    assert len(list((golden / "tokens").glob("*.json"))) == 8
