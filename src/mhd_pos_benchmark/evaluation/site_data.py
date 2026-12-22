"""Every number of the benchmark web page, built from the frozen runs.

`build_payloads` turns parsed documents plus the run folders under `runs/` into
a dict `{relative path: JSON-able object}`. `write_site_data` writes it. The
page computes nothing except "gold tag equals predicted tag".

No model is called. The output is deterministic: no timestamps, no absolute
paths, lists in the order defined here, dicts in insertion order, floats as
Python writes them.

Reading the run folders (predictions, run_metadata.json, the README table of
the paper runs) is the only I/O besides `write_site_data`. Everything that
computes a number reuses the functions the other commands use: `build_frame`,
`tag_pairs`, `analyse`, `compute_metrics`, `delta_report`, `summarize_repeats`,
`review_set`, `score_review_set`.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from mhd_pos_benchmark.adapters.cache import ResultCache
from mhd_pos_benchmark.adapters.cached import CachedAdapter
from mhd_pos_benchmark.adapters.prompt_template import SYSTEM_PROMPT, USER_PROMPT_TEMPLATE
from mhd_pos_benchmark.data.corpus import INPUT_FORM_VERSION, Document
from mhd_pos_benchmark.evaluation.comparator import align_corpus
from mhd_pos_benchmark.evaluation.delta import delta_report, truncated_flags
from mhd_pos_benchmark.evaluation.metrics import compute_metrics
from mhd_pos_benchmark.evaluation.repeats import summarize_repeats
from mhd_pos_benchmark.evaluation.review_sets import any_wrong, review_set, score_review_set
from mhd_pos_benchmark.evaluation.significance import wilson_ci
from mhd_pos_benchmark.evaluation.stats_report import analyse, build_frame, tag_pairs
from mhd_pos_benchmark.mapping.tagset_mapper import TagsetMapper

PINNED_DOCUMENTS = "M033,M174,M040,M255,M226,M021,M114,M121S"

CITATION_REM = (
    "Roussel, Adam; Klein, Thomas; Dipper, Stefanie; Wegera, Klaus-Peter; "
    "Wich-Reif, Claudia (2024). Referenzkorpus Mittelhochdeutsch (1050\u20131350), "
    "Version 2.1. ISLRN 937-948-254-174-0."
)
LICENSES = {"code": "CC BY-NC-SA 4.0", "rem": "CC BY-SA 4.0"}
FAMILIES = ["claude", "gemini", "gpt", "local"]
REASONING_SUFFIXES = ("low", "medium", "high")

# ------------------------------------------------------------ configuration


@dataclass(frozen=True)
class GroupSpec:
    """A set of runs that may be compared in one table."""

    key: str
    title: str
    input_form_version: str
    chunk_size: int
    archived: bool
    path: str                                   # folder below the runs directory
    logged: bool                                # run_metadata.json per run, else README table
    only: tuple[str, ...] | None = None         # the only folder names allowed here
    include: Callable[[str], bool] = lambda name: True   # which folders of `path` belong


@dataclass(frozen=True)
class SiteConfig:
    document_ids: tuple[str, ...]
    groups: tuple[GroupSpec, ...]
    # Directories directly under runs/ whose sub-folders must all be known.
    strict_roots: tuple[str, ...]
    variance_path: str | None
    variance_models: tuple[str, ...]
    variance_reps: int
    # (before id, after id[, chunk size]) per delta list
    delta_parser: tuple[tuple[str, str, int], ...]
    delta_chunk: tuple[tuple[str, str], ...]
    delta_route: tuple[tuple[str, str], ...]
    review_root: str | None
    review_runs: dict[str, tuple[str, str]] = field(default_factory=dict)
    review_sets: tuple[tuple[str, str, tuple[str, ...], tuple[str, ...]], ...] = ()


# label: (directory below the review root, model)
REVIEW_RUNS = {
    "carbon-1": ("variance/rep-1", "gemini-4-carbon-low"),
    "carbon-2": ("variance/rep-2", "gemini-4-carbon-low"),
    "carbon-3": ("variance/rep-3", "gemini-4-carbon-low"),
    "fable-1": ("variance/rep-1", "claude-fable-5-2"),
    "fable-2": ("variance/rep-2", "claude-fable-5-2"),
    "fable-3": ("variance/rep-3", "claude-fable-5-2"),
    "astra": ("c2000", "gpt-6.3-astra"),
    "neon": ("c2000", "gemini-4-neon-medium"),
}

# name, kind, runs that build the set, reference runs it is scored against
REVIEW_SETS = (
    ("carbon-low run 1 vs gpt-6.3-astra", "two families", ("carbon-1", "astra"), ("carbon-1", "astra")),
    ("carbon-low run 1 vs run 2", "one model, 2 runs", ("carbon-1", "carbon-2"), ("carbon-1",)),
    ("carbon-low runs 1 to 3", "one model, 3 runs", ("carbon-1", "carbon-2", "carbon-3"), ("carbon-1",)),
    ("neon-medium vs fable run 1", "two families", ("neon", "fable-1"), ("fable-1", "neon")),
    ("fable run 1 vs run 2", "one model, 2 runs", ("fable-1", "fable-2"), ("fable-1",)),
    ("fable runs 1 to 3", "one model, 3 runs", ("fable-1", "fable-2", "fable-3"), ("fable-1",)),
)

_V2 = "v2-2026-12"
_PAPER = "paper-2026-12"

GROUPS = (
    GroupSpec("v2-c200", "Chunk size 200", "2", 200, False, f"{_V2}/c200", True),
    GroupSpec("v2-c2000", "Full text in one call", "2", 2000, False, f"{_V2}/c2000", True),
    GroupSpec("v2-c20-local", "Local model, chunk size 20", "2", 20, False, f"{_V2}/c20", True,
              only=("qwen2.5-14b",)),
    GroupSpec("paper-c200", "December runs, chunk size 200 (archived)", "1", 200, True, _PAPER, False,
              include=lambda name: not name.endswith("-c2000")),
    GroupSpec("paper-c2000", "December runs, full text (archived)", "1", 2000, True, _PAPER, False,
              include=lambda name: name.endswith("-c2000")),
)

_PARSER_C200 = (
    "claude-fable-5-2", "claude-opus-5-5-high", "gemini-4-carbon-low", "gemini-4-neon-medium",
    "gemini-4-neon-low", "gpt-6.3-astra", "gpt-6.2-sol",
)
_PARSER_C2000 = ("gemini-4-carbon-low", "gemini-4-neon-medium", "gpt-6.3-astra")
_CHUNK_MODELS = (
    "claude-fable-5-2", "claude-opus-5-5", "gemini-4-carbon-low", "gemini-4-neon-medium",
    "gpt-6.3-astra",
)

DEFAULT_CONFIG = SiteConfig(
    document_ids=tuple(PINNED_DOCUMENTS.split(",")),
    groups=GROUPS,
    strict_roots=(_V2,),
    variance_path=f"{_V2}/variance",
    variance_models=("claude-fable-5-2", "gemini-4-carbon-low"),
    variance_reps=3,
    delta_parser=(
        *((f"paper-c200/{m}", f"v2-c200/{m}", 200) for m in _PARSER_C200),
        *((f"paper-c2000/{m}-c2000", f"v2-c2000/{m}", 2000) for m in _PARSER_C2000),
    ),
    delta_chunk=tuple((f"v2-c200/{m}", f"v2-c2000/{m}") for m in _CHUNK_MODELS),
    delta_route=(("v2-c200/claude-opus-5-5-high", "v2-c200/claude-opus-5-5"),),
    review_root=_V2,
    review_runs=REVIEW_RUNS,
    review_sets=REVIEW_SETS,
)

# ------------------------------------------------------------------ sources


@dataclass(frozen=True)
class RunSource:
    id: str
    group: GroupSpec
    folder: str
    directory: Path                         # the folder that holds `folder`
    entries: tuple[dict, ...] | None        # run_metadata.json "runs", None for archived runs
    readme: dict | None                     # the paper README row, None for logged runs


def _dir_name(model: str) -> str:
    return ResultCache.directory_name(model)


def parse_paper_readme(text: str) -> dict[str, dict]:
    """Rows of the run table in runs/paper-2026-12/README.md.

    | `name` | chunk | `hash` | date | route cell |
    """
    row = re.compile(
        r"^\|\s*`([^`]+)`\s*\|\s*(\d+)\s*\|\s*`([0-9a-f]+)`\s*\|\s*(\d{4}-\d{2}-\d{2})\s*\|\s*(.+?)\s*\|\s*$"
    )
    rows: dict[str, dict] = {}
    for line in text.splitlines():
        m = row.match(line)
        if not m:
            continue
        name, chunk, config_hash, date, route_cell = m.groups()
        if name in rows:
            raise ValueError(f"README lists run {name!r} twice")
        if route_cell.lower().startswith("not recorded"):
            route = None
        else:
            r = re.match(r"`([^`]+)`", route_cell)
            if not r:
                raise ValueError(f"README route cell of {name!r} not understood: {route_cell!r}")
            route = r.group(1)
        rows[name] = {"chunk_size": int(chunk), "config_hash": config_hash, "date": date, "route": route}
    if not rows:
        raise ValueError("no run table found in the README")
    return rows


def discover_runs(runs_dir: Path, config: SiteConfig) -> list[RunSource]:
    """Find the runs of every group. Anything unexpected is an error.

    A folder of a scanned group without predictions.jsonl, an unknown
    sub-folder of a strict root, a run without metadata or README row: all
    errors. Unknown folders directly under runs/ are ignored.
    """
    for root in config.strict_roots:
        root_dir = runs_dir / root
        if not root_dir.is_dir():
            raise ValueError(f"{root_dir.name}: not a folder under {runs_dir.name}")
        known = {Path(g.path).parts[1] for g in config.groups if Path(g.path).parts[0] == root}
        if config.variance_path and Path(config.variance_path).parts[0] == root:
            known.add(Path(config.variance_path).parts[1])
        for child in sorted(root_dir.iterdir()):
            if child.is_dir() and child.name not in known:
                raise ValueError(f"unknown sub-folder {root}/{child.name}")

    readmes: dict[str, dict[str, dict]] = {}
    sources: list[RunSource] = []
    for group in config.groups:
        gdir = runs_dir / group.path
        if not gdir.is_dir():
            raise ValueError(f"group {group.key}: folder {group.path} is missing")
        if not group.logged and group.path not in readmes:
            readme = gdir / "README.md"
            if not readme.is_file():
                raise ValueError(f"group {group.key}: {group.path}/README.md is missing")
            readmes[group.path] = parse_paper_readme(readme.read_text(encoding="utf-8"))
        folders = sorted(d.name for d in gdir.iterdir() if d.is_dir())
        if group.only is not None:
            unknown = [f for f in folders if f not in group.only]
            if unknown:
                raise ValueError(f"group {group.key}: unexpected folder(s) {unknown}")
            absent = [f for f in group.only if f not in folders]
            if absent:
                raise ValueError(f"group {group.key}: missing folder(s) {absent}")
        members = [f for f in folders if group.include(f)]
        if not members:
            raise ValueError(f"group {group.key} has no runs in {group.path}")
        for folder in members:
            run_dir = gdir / folder
            if not (run_dir / "predictions.jsonl").is_file():
                raise ValueError(f"{group.path}/{folder} has no predictions.jsonl")
            entries = None
            readme_row = None
            if group.logged:
                meta_file = run_dir / "run_metadata.json"
                if not meta_file.is_file():
                    raise ValueError(f"{group.path}/{folder} has no run_metadata.json")
                entries = tuple(json.loads(meta_file.read_text(encoding="utf-8"))["runs"])
            else:
                readme_row = readmes[group.path].get(folder)
                if readme_row is None:
                    raise ValueError(f"{group.path}/README.md has no row for {folder}")
            sources.append(RunSource(f"{group.key}/{folder}", group, folder, gdir, entries, readme_row))
    return sources


# ------------------------------------------------------------------ loading


class _Loader:
    """Cached predictions per (folder, model), aligned to the frame."""

    def __init__(self, documents: list[Document]) -> None:
        self.documents = documents
        self.frame = build_frame(documents, "raw")
        self._alignments: dict[tuple[Path, str], list] = {}
        self._pairs: dict[tuple[Path, str], list[tuple[str, str]]] = {}

    def alignments(self, directory: Path, model: str) -> list:
        key = (directory, model)
        if key not in self._alignments:
            try:
                adapter = CachedAdapter(model, directory)
                self._alignments[key] = align_corpus(self.documents, adapter)
            except (FileNotFoundError, ValueError) as e:
                raise ValueError(f"run '{model}' in {directory.name}: {e}") from e
        return self._alignments[key]

    def pairs(self, directory: Path, model: str) -> list[tuple[str, str]]:
        key = (directory, model)
        if key not in self._pairs:
            self._pairs[key] = tag_pairs(self.frame, self.alignments(directory, model))
        return self._pairs[key]


def load_tag_pairs(documents: list[Document], directory: Path, model: str) -> list[tuple[str, str]]:
    """(gold, predicted) per evaluable token of one cached run (raw gold)."""
    return _Loader(documents).pairs(directory, model)


def _config_hash(directory: Path, folder: str, document_ids: Sequence[str]) -> str:
    """The one config hash of the entries the cache reads (last line per document)."""
    last: dict[str, str | None] = {}
    path = directory / _dir_name(folder) / "predictions.jsonl"
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            entry = json.loads(line)
            last[entry["document_id"]] = entry.get("config_hash")
    hashes = {last.get(d) for d in document_ids}
    if len(hashes) != 1 or None in hashes:
        raise ValueError(f"{path.parent.name}: entries carry config hashes {sorted(map(str, hashes))}")
    return next(iter(hashes))


def _family(model: str) -> str:
    for prefix in ("claude", "gemini", "gpt"):
        if model.startswith(prefix + "-"):
            return prefix
    return "local"


def _route_name(route: str | None) -> str | None:
    # A URL is an endpoint, not a route name, and may name a local host.
    if route and route.startswith(("http://", "https://")):
        return "api"
    return route


def _reasoning(route: str | None, folder: str, decoding: dict | None) -> tuple[str | None, str]:
    effort = (decoding or {}).get("reasoning_effort")
    if effort:
        return str(effort), "flag"
    if route == "antigravity":
        suffix = re.sub(r"-c\d+$", "", folder).rsplit("-", 1)[-1]
        if suffix in REASONING_SUFFIXES:
            return suffix, "model id"
    if (decoding or {}).get("reasoning_effort_source") == "cli default":
        return None, "model default"
    return None, "not recorded"


def _isolated(route: str | None) -> bool | None:
    if route == "claude":
        return True
    if route in ("codex", "antigravity"):
        return False
    return None


def _logged_facts(source: RunSource) -> dict:
    """Facts of the completed entry. With several, the one that made the calls."""
    entries = list(source.entries or ())
    completed = [(i, e) for i, e in enumerate(entries) if e.get("status") == "completed"]
    if not completed:
        raise ValueError(f"{source.id}: no completed entry in run_metadata.json")
    _, entry = max(completed, key=lambda t: ((t[1].get("counters") or {}).get("calls_total", 0), t[0]))
    return {
        "model": entry.get("model") or source.folder,
        "route": _route_name(entry.get("route")),
        "route_source": "logged",
        "decoding": entry.get("decoding"),
        "chunk_size": entry.get("chunk_size"),
        "config_hash": entry.get("config_hash"),
        "wall_seconds": entry.get("wall_seconds"),
        "calls": (entry.get("counters") or {}).get("calls_total"),
        "documents_from_cache": list(entry.get("documents_from_cache") or []),
        "failed_attempts": len(entries) - len(completed),
        "usage": entry.get("usage"),
        "date": str(entry["started_at"])[:10] if entry.get("started_at") else None,
    }


def _archived_facts(source: RunSource) -> dict:
    row = source.readme or {}
    return {
        "model": source.folder,
        "route": row.get("route"),
        "route_source": "paper draft, not logged",
        "decoding": None,
        "chunk_size": row.get("chunk_size"),
        "config_hash": row.get("config_hash"),
        "wall_seconds": None,
        "calls": None,
        "documents_from_cache": None,
        "failed_attempts": None,
        "usage": None,
        "date": row.get("date"),
    }


# ------------------------------------------------------------------ builders


def _wilson(correct: int, n: int) -> list[float]:
    low, high = wilson_ci(correct, n)
    return [low, high]


def _va_mask(documents: list[Document]) -> list[bool]:
    """Per evaluable token in frame order: is it a VA* token (HiTS auxiliary)?"""
    return [t.pos_hits.startswith("VA") for d in documents for t in d.mappable_tokens]


@dataclass
class _Run:
    source: RunSource
    facts: dict
    alignments: list
    pairs: list[tuple[str, str]]
    config_hash: str

    @property
    def id(self) -> str:
        return self.source.id

    @property
    def flags(self) -> list[bool]:
        return [g == p for g, p in self.pairs]


def _load_run(loader: _Loader, source: RunSource, document_ids: Sequence[str]) -> _Run:
    facts = _logged_facts(source) if source.entries is not None else _archived_facts(source)
    config_hash = _config_hash(source.directory, source.folder, document_ids)
    if facts["config_hash"] not in (None, config_hash):
        raise ValueError(
            f"{source.id}: predictions carry config hash {config_hash}, the record says {facts['config_hash']}"
        )
    if facts["chunk_size"] != source.group.chunk_size:
        raise ValueError(
            f"{source.id}: chunk size {facts['chunk_size']} in the record, {source.group.chunk_size} in the group"
        )
    return _Run(
        source, facts,
        loader.alignments(source.directory, source.folder),
        loader.pairs(source.directory, source.folder),
        config_hash,
    )


def _row(run: _Run, va: list[bool], indistinguishable: bool) -> dict:
    facts = run.facts
    n = len(run.pairs)
    flags = run.flags  # the property builds a new list on every read
    correct = sum(flags)
    keep = [i for i, v in enumerate(va) if not v]
    va_correct = sum(flags[i] for i in keep)
    reasoning, reasoning_source = _reasoning(facts["route"], run.source.folder, facts["decoding"])
    metrics = compute_metrics(run.alignments, run.id)
    return {
        "id": run.id,
        "model": facts["model"],
        "family": _family(facts["model"]),
        "route": facts["route"],
        "route_source": facts["route_source"],
        "isolated": _isolated(facts["route"]),
        "reasoning": reasoning,
        "reasoning_source": reasoning_source,
        "chunk_size": run.source.group.chunk_size,
        "config_hash": run.config_hash,
        "tokens": n,
        "correct": correct,
        "accuracy": correct / n,
        "wilson": _wilson(correct, n),
        "va_excluded": {
            "tokens": len(keep),
            "correct": va_correct,
            "accuracy": va_correct / len(keep),
            "wilson": _wilson(va_correct, len(keep)),
        },
        "macro_f1": float(metrics.macro_f1),
        "wall_seconds": facts["wall_seconds"],
        "calls": facts["calls"],
        "documents_from_cache": facts["documents_from_cache"],
        "failed_attempts": facts["failed_attempts"],
        "usage": facts["usage"],
        "date": facts["date"],
        "indistinguishable_from_best": indistinguishable,
    }


def _leaderboard_group(runs: list[_Run], va: list[bool], frame) -> dict:
    """Rows and pairs of one group. All pairs are one Holm family per level."""
    flags = {r.id: r.flags for r in runs}
    pairs: list[dict] = []
    if len(runs) >= 2:
        # One label for every run: `analyse` puts all pairs of one label into one
        # Holm family, which is also what scripts/holm_all_pairs.py does. The
        # claude preset's other config hash must not split the group.
        result = analyse(flags, frame, {r.id: "group" for r in runs})
        for family in result["families"]:
            for p in family["pairs"]:
                pairs.append({
                    "a": p["a"], "b": p["b"],
                    "diff_pp": 100 * p["diff"],
                    "n_a_only": p["n10"], "n_b_only": p["n01"],
                    "p_mcnemar": p["p_mcnemar"], "p_holm": p["holm_token"],
                    "robust": p["robust"],
                    "sentence": {"p": p["p_sentence"], "p_holm": p["holm_sentence"]},
                })
    order = sorted(runs, key=lambda r: (-sum(r.flags) / len(r.pairs), r.id))
    best = order[0].id
    robust_with_best = {
        (p["b"] if p["a"] == best else p["a"])
        for p in pairs if best in (p["a"], p["b"]) and p["robust"]
    }
    rows = [_row(r, va, r.id not in robust_with_best) for r in order]
    return {
        "best": best,
        "runs": rows,
        "pairs": pairs,
        "family_size": len(pairs),
        "robust_pairs": sum(p["robust"] for p in pairs),
    }


def _run_detail(run: _Run, documents: list[Document], va: list[bool], truncated: list[bool]) -> dict:
    metrics = compute_metrics(run.alignments, run.id)
    per_tag = [
        {"tag": t.tag, "precision": float(t.precision), "recall": float(t.recall),
         "f1": float(t.f1), "support": int(t.support)}
        for t in metrics.per_tag
    ]
    labels = metrics.confusion_labels
    confusions = [
        {"gold": labels[i], "predicted": labels[j], "count": int(count)}
        for i, row in enumerate(metrics.confusion)
        for j, count in enumerate(row)
        if i != j and count
    ]
    confusions.sort(key=lambda c: (-c["count"], c["gold"], c["predicted"]))
    per_document = []
    for doc in documents:
        alignment = next(a for a in run.alignments if a.document_id == doc.id)
        correct = sum(p.gold == p.predicted for p in alignment.pairs)
        per_document.append({
            "id": doc.id, "tokens": len(alignment.pairs), "correct": correct,
            "accuracy": correct / len(alignment.pairs) if alignment.pairs else None,
        })
    flags = run.flags
    errors = sum(not f for f in flags)
    va_predicted = [p for (_, p), v in zip(run.pairs, va, strict=True) if v]
    va_errors = sum(not f for f, v in zip(flags, va, strict=True) if v)
    t_correct = sum(f for f, t in zip(flags, truncated, strict=True) if t)
    r_correct = sum(f for f, t in zip(flags, truncated, strict=True) if not t)
    n_trunc = sum(truncated)
    return {
        "id": run.id,
        "per_tag": per_tag,
        "confusions": confusions,
        "per_document": per_document,
        "va": {
            "tokens": len(va_predicted),
            "predicted_vrb": sum(p == "VRB" for p in va_predicted),
            "predicted_vex": sum(p == "VEX" for p in va_predicted),
            "predicted_other": sum(p not in ("VRB", "VEX") for p in va_predicted),
            "share_of_errors": va_errors / errors if errors else None,
        },
        "truncated_v1": {"tokens": n_trunc, "correct": t_correct},
        "rest": {"tokens": len(flags) - n_trunc, "correct": r_correct},
    }


def _tokens_file(doc: Document, run_ids: list[str], predictions: dict[str, dict[str, str]]) -> dict:
    tags = sorted({tag for run_id in run_ids for tag in predictions[run_id][doc.id].values()})
    index = {t: i for i, t in enumerate(tags)}
    sentences: list[list[dict]] = []
    previous: int | None = None
    for token in doc.tokens:
        if previous is None or token.sentence != previous:
            sentences.append([])
            previous = token.sentence
        item: dict = {"i": token.id, "f": token.form_for_tagging}
        if token.truncated_under_form_v1:
            item["f1"] = token.dipl_parts[0]
        item["g"] = token.pos_mhdbdb
        item["h"] = token.pos_hits
        item["l"] = token.lemma
        if token.pos_hits.startswith("VA"):
            item["va"] = True
        if token.is_mappable:
            item["p"] = [index[predictions[run_id][doc.id][token.id]] for run_id in run_ids]
        sentences[-1].append(item)
    return {"id": doc.id, "title": doc.title, "genre": doc.genre, "runs": run_ids,
            "tags": tags, "sentences": sentences}


def _delta_fields(stats: dict) -> dict:
    return {key: stats[key] for key in (
        "tokens", "before_correct", "after_correct", "diff_pp", "changed", "won", "lost",
        "wrong_to_other_wrong", "p_mcnemar",
    )}


def _deltas(
    frame, truncated: list[bool], tags: dict[str, list[tuple[str, str]]], config: SiteConfig
) -> dict:
    def run(pairs: Sequence[tuple[str, str]]) -> list[dict]:
        if not pairs:
            return []
        for ids in pairs:
            for run_id in ids:
                if run_id not in tags:
                    raise ValueError(f"delta names unknown run {run_id!r}")
        report = delta_report(frame, truncated, list(pairs),
                              [tags[b] for b, _ in pairs], [tags[a] for _, a in pairs])
        return report["pairs"]

    parser = []
    for row, (_, _, chunk) in zip(run([(b, a) for b, a, _ in config.delta_parser]),
                                  config.delta_parser, strict=True):
        parser.append({
            "before": row["before"], "after": row["after"], "chunk_size": chunk,
            **_delta_fields(row["all"]),
            "truncated": _delta_fields(row["truncated"]),
            "rest": _delta_fields(row["rest"]),
        })
    out = {"parser": parser}
    for name, pairs in (("chunk", config.delta_chunk), ("route", config.delta_route)):
        out[name] = [
            {"before": row["before"], "after": row["after"], **_delta_fields(row["all"])}
            for row in run(pairs)
        ]
    return out


def _variance(loader: _Loader, runs_dir: Path, config: SiteConfig, truncated: list[bool]) -> dict:
    models = []
    for model in config.variance_models:
        names = [f"rep-{k}" for k in range(1, config.variance_reps + 1)]
        base = runs_dir / (config.variance_path or "")
        alignments = [loader.alignments(base / name, model) for name in names]
        tags = [loader.pairs(base / name, model) for name in names]
        summary = summarize_repeats(names, alignments)
        pair_names = [(names[i], names[j]) for i in range(len(names)) for j in range(i + 1, len(names))]
        report = delta_report(
            loader.frame, truncated, pair_names,
            [tags[names.index(b)] for b, _ in pair_names],
            [tags[names.index(a)] for _, a in pair_names],
        )
        models.append({
            "model": model,
            "summary": summary,
            "pairs": [
                {"before": row["before"], "after": row["after"], **_delta_fields(row["all"])}
                for row in report["pairs"]
            ],
        })
    return {"models": models}


def review_sets_result(
    documents: list[Document],
    pairs_by_label: dict[str, list[tuple[str, str]]],
    runs: dict[str, tuple[str, str]],
    sets: Sequence[tuple[str, str, Sequence[str], Sequence[str]]],
) -> dict:
    """What `scripts/review_sets.py` writes, from raw-frame (gold, predicted) pairs per run label."""
    va = _va_mask(documents)
    result: dict = {
        "document_ids": [d.id for d in documents],
        "runs": {label: f"{d}/{m}" for label, (d, m) in runs.items()},
        "gold": {},
    }
    for gold_mode in ("raw", "va-excluded"):
        keep = [True] * len(va) if gold_mode == "raw" else [not v for v in va]
        gold: list[str] | None = None
        tags: dict[str, list[str]] = {}
        for label, pairs in pairs_by_label.items():
            kept = [p for p, k in zip(pairs, keep, strict=True) if k]
            run_gold = [g for g, _ in kept]
            if gold is None:
                gold = run_gold
            elif gold != run_gold:
                raise ValueError(f"{label} carries other gold tags")
            tags[label] = [p for _, p in kept]
        assert gold is not None
        rows = []
        for name, kind, members, references in sets:
            flagged = review_set([tags[m] for m in members])
            wrong_somewhere = any_wrong(flagged, gold, [tags[m] for m in members])
            row = {"name": name, "kind": kind, "runs": list(members), "flagged": sum(flagged),
                   "flagged_any_run_wrong": wrong_somewhere, "references": []}
            for ref in references:
                row["references"].append({"run": ref, **score_review_set(flagged, gold, tags[ref])})
            rows.append(row)
        result["gold"][gold_mode] = {"tokens": len(gold), "sets": rows}
    return result


def _meta(documents: list[Document], groups_out: dict[str, dict], config: SiteConfig) -> dict:
    frame = build_frame(documents, "raw")
    va = _va_mask(documents)
    doc_rows = []
    for doc in documents:
        evaluable = doc.mappable_tokens
        doc_rows.append({
            "id": doc.id, "title": doc.title, "genre": doc.genre,
            "tokens_total": len(doc.tokens), "tokens_evaluable": len(evaluable),
            "sentences": len({t.sentence for t in evaluable}),
        })
    return {
        "benchmark": {
            "documents": len(documents),
            "tokens_evaluable": len(frame),
            "tokens_va": sum(va),
            "sentences": len(set(frame.sentence_ids)),
            "input_form_version": INPUT_FORM_VERSION,
        },
        "documents": doc_rows,
        "tags": sorted(TagsetMapper().mhdbdb_tags),
        "groups": [
            {
                "key": g.key, "title": g.title, "input_form_version": g.input_form_version,
                "chunk_size": g.chunk_size, "archived": g.archived,
                "runs": [r["id"] for r in groups_out[g.key]["runs"]],
            }
            for g in config.groups
        ],
        "families": FAMILIES,
        "prompt": {"system": SYSTEM_PROMPT, "user_template": USER_PROMPT_TEMPLATE},
        "citation_rem": CITATION_REM,
        "licenses": LICENSES,
    }


def build_payloads(documents: list[Document], runs_dir: Path, config: SiteConfig = DEFAULT_CONFIG) -> dict:
    """Everything the page needs: `{relative path: JSON-able object}`."""
    if [d.id for d in documents] != list(config.document_ids):
        raise ValueError(
            f"documents {[d.id for d in documents]} are not the pinned {list(config.document_ids)}"
        )
    loader = _Loader(documents)
    sources = discover_runs(runs_dir, config)
    runs = [_load_run(loader, s, config.document_ids) for s in sources]
    va = _va_mask(documents)
    truncated = truncated_flags(documents)

    groups_out: dict[str, dict] = {}
    for group in config.groups:
        members = [r for r in runs if r.source.group.key == group.key]
        groups_out[group.key] = _leaderboard_group(members, va, loader.frame)

    payloads: dict[str, object] = {
        "meta.json": _meta(documents, groups_out, config),
        "leaderboard.json": {"groups": groups_out},
    }
    for run in runs:
        payloads[f"runs/{run.source.group.key}__{run.source.folder}.json"] = _run_detail(
            run, documents, va, truncated)

    # Tag files: all runs of the groups, then the repetitions 2 and 3.
    predictions: dict[str, dict[str, dict[str, str]]] = {}
    run_ids: list[str] = []
    for group in config.groups:
        for run in sorted((r for r in runs if r.source.group.key == group.key), key=lambda r: r.id):
            predictions[run.id] = _predictions_by_doc(run.alignments)
            run_ids.append(run.id)
    extra: list[str] = []
    if config.variance_path:
        base = runs_dir / config.variance_path
        for k in range(2, config.variance_reps + 1):
            for model in config.variance_models:
                run_id = f"variance/rep-{k}/{model}"
                predictions[run_id] = _predictions_by_doc(loader.alignments(base / f"rep-{k}", model))
                extra.append(run_id)
    run_ids += sorted(extra)
    for doc in documents:
        payloads[f"tokens/{doc.id}.json"] = _tokens_file(doc, run_ids, predictions)

    tags_by_id = {r.id: r.pairs for r in runs}
    payloads["deltas.json"] = _deltas(loader.frame, truncated, tags_by_id, config)
    payloads["variance.json"] = (
        _variance(loader, runs_dir, config, truncated) if config.variance_path else {"models": []}
    )
    if config.review_root:
        root = runs_dir / config.review_root
        pairs_by_label = {
            label: loader.pairs(root / sub, model) for label, (sub, model) in config.review_runs.items()
        }
        payloads["review_sets.json"] = review_sets_result(
            documents, pairs_by_label, config.review_runs, config.review_sets)
    else:
        payloads["review_sets.json"] = {"document_ids": [d.id for d in documents], "runs": {}, "gold": {}}
    return payloads


def _predictions_by_doc(alignments: list) -> dict[str, dict[str, str]]:
    return {a.document_id: {p.token_id: p.predicted for p in a.pairs} for a in alignments}


# --------------------------------------------------------------------- write


def dumps(data: object) -> str:
    return json.dumps(data, ensure_ascii=False, indent=1) + "\n"


def write_site_data(out_dir: Path, payloads: dict[str, object]) -> list[Path]:
    """Write every payload below `out_dir`, replacing the JSON files of an earlier build."""
    for sub in ("", "runs", "tokens"):
        folder = out_dir / sub
        if folder.is_dir():
            for stale in folder.glob("*.json"):
                stale.unlink()
    written = []
    for rel, data in sorted(payloads.items()):
        path = out_dir / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(dumps(data), encoding="utf-8", newline="\n")
        written.append(path)
    return written
