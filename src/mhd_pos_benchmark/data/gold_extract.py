"""Gold extract: a frozen copy of selected ReM documents, shipped with the repo.

`export_gold` writes the extract from a ReM checkout. `load_gold` reads it back
into the same `Document` objects the ReM parser plus the tagset mapper produce,
so a clone without the 106 MB corpus can still recompute the frozen runs.

Files in the extract directory (all UTF-8, LF, deterministic):

    gold.jsonl    one line per document, all tokens with every gold layer
    tokens.tsv    the same token fields, flat (without dipl_parts)
    input.tsv     evaluable tokens only, no gold: the template to fill in
                  (column `form` is what the models are sent today)
    VERSION.json  version, input form version, token counts, mapping hash,
                  citation and license
    SHA256SUMS    checksums of the four files above
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from lxml import etree

from mhd_pos_benchmark.data.corpus import INPUT_FORM_VERSION, Document, Token
from mhd_pos_benchmark.data.rem_parser import (
    assign_segments,
    join_dipl_parts,
    parse_document,
)
from mhd_pos_benchmark.mapping.tagset_mapper import _YAML_PATH, TagsetMapper

BENCHMARK_VERSION = "v1"
REM_VERSION = "2.1"

GOLD_FILES = ("gold.jsonl", "tokens.tsv", "input.tsv", "VERSION.json")
SUMS_FILE = "SHA256SUMS"

# Token fields in the fixed order of tokens.tsv. gold.jsonl carries the same
# fields plus `dipl_parts` (the raw <tok_dipl> values of the parent <token>, a
# list), from which the loader rebuilds form_diplomatic and dipl_parts exactly.
#   form     what is sent to a tagger today (Token.form_for_tagging, input form
#            version INPUT_FORM_VERSION)
#   form_v1  what input form version 1 sent (first <tok_dipl> only; the
#            modernized form for a multi-mod token)
TOKEN_FIELDS = (
    "id", "token", "form", "form_v1", "form_anno", "lemma",
    "pos_hits", "pos_gen", "pos_mhdbdb", "punc", "is_multimod",
)
JSONL_FIELDS = (*TOKEN_FIELDS, "dipl_parts")
INPUT_COLUMNS = ("document_id", "n", "token_id", "form")

CITATION = (
    "Roussel, Adam; Klein, Thomas; Dipper, Stefanie; Wegera, Klaus-Peter; "
    "Wich-Reif, Claudia (2024). Referenzkorpus Mittelhochdeutsch (1050\u20131350), "
    "Version 2.1, https://www.linguistics.ruhr-uni-bochum.de/rem/. "
    "ISLRN 937-948-254-174-0."
)
LICENSE_TEXT = "CC BY-SA 4.0"
LICENSE_URL = "https://creativecommons.org/licenses/by-sa/4.0/"
MODIFICATION_NOTICE = (
    "Selected documents of the corpus, converted from CORA-XML. Added: pos_mhdbdb "
    "(the HiTS tag mapped to the MHDBDB tagset) and form (the parts of a word broken "
    "across lines joined, break mark removed). Left out: morphology, normalised forms, "
    "further lemma fields and part of the document header. What was kept is unchanged."
)


class GoldExtractError(ValueError):
    """The extract is missing, altered, or inconsistent with the current mapping."""


def mapping_sha256() -> str:
    """SHA-256 of the mapping YAML with line endings normalised to LF.

    The YAML is not marked -text in .gitattributes, so a Windows checkout may
    hold CRLF. Normalising keeps the hash the same on every machine.
    """
    data = _YAML_PATH.read_bytes().replace(b"\r\n", b"\n")
    return hashlib.sha256(data).hexdigest()


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


# --------------------------------------------------------------------------- export


def form_under_v1(token: Token) -> str:
    """The form input form version 1 sent for this token.

    Version 1 sent the first <tok_dipl> only, and the modernized form for a
    multi-mod token (as every version does).
    """
    if token.is_multimod:
        return token.form_modernized
    return token.dipl_parts[0] if token.dipl_parts else token.form_diplomatic


def _raw_forms(path: Path) -> tuple[dict[str, str], str | None]:
    """Map each tok_anno ID to the ID of its parent <token>.

    Also returns the header <time> field, which the parser does not read.
    """
    root = etree.parse(path).getroot()
    forms: dict[str, str] = {}
    for token_el in root.iter("token"):
        for anno in token_el.findall("tok_anno"):
            anno_id = anno.get("id", "")
            if anno_id in forms:
                raise ValueError(f"{path.name}: duplicate tok_anno id {anno_id!r}")
            forms[anno_id] = token_el.get("id", "")
    header_time = None
    header = root.find("header")
    if header is not None:
        el = header.find("time")
        if el is not None and el.text and el.text.strip():
            header_time = el.text.strip()
    return forms, header_time


def _token_record(token: Token, raw: dict[str, str], where: str) -> dict:
    if token.id not in raw:
        raise ValueError(f"{where}: token {token.id!r} not found in a raw pass over the XML")
    return {
        "id": token.id,
        "token": raw[token.id],
        "form": token.form_for_tagging,
        "form_v1": form_under_v1(token),
        "form_anno": token.form_modernized,
        "lemma": token.lemma,
        "pos_hits": token.pos_hits,
        "pos_gen": token.pos_gen,
        "pos_mhdbdb": token.pos_mhdbdb,
        "punc": token.punc,
        "is_multimod": token.is_multimod,
        "dipl_parts": list(token.dipl_parts),
    }


def build_records(corpus_dir: Path, document_ids: list[str]) -> list[dict]:
    """Parse and map the named documents into the records stored in gold.jsonl."""
    mapper = TagsetMapper()
    records = []
    for doc_id in document_ids:
        path = corpus_dir / f"{doc_id}.xml"
        if not path.is_file():
            raise FileNotFoundError(f"Document {doc_id}: {path} does not exist")
        doc = parse_document(path)
        if doc.id != doc_id:
            raise ValueError(f"{path.name}: root id is {doc.id!r}, expected {doc_id!r}")
        mapper.map_document(doc)
        raw, header_time = _raw_forms(path)
        metadata = dict(doc.metadata)
        if header_time is not None:
            metadata["time"] = header_time
        records.append({
            "id": doc.id,
            "title": doc.title,
            "genre": doc.genre,
            "metadata": metadata,
            "tokens": [_token_record(t, raw, path.name) for t in doc.tokens],
        })
    return records


def _tsv_cell(value: object, where: str) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    text = str(value)
    if any(c in text for c in "\t\n\r"):
        raise ValueError(f"{where}: field contains a tab or line break: {text!r}")
    return text


def _write_text(path: Path, text: str) -> None:
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)


def export_gold(corpus_dir: Path, document_ids: list[str], out_dir: Path) -> dict:
    """Write the extract into out_dir and return the VERSION.json content."""
    if not document_ids:
        raise ValueError("No documents to export")
    if len(set(document_ids)) != len(document_ids):
        raise ValueError("Duplicate document IDs in the export list")
    records = build_records(corpus_dir, document_ids)

    out_dir.mkdir(parents=True, exist_ok=True)

    jsonl = "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in records)
    _write_text(out_dir / "gold.jsonl", jsonl)

    tsv_lines = ["\t".join(("document_id", *TOKEN_FIELDS))]
    input_lines = ["\t".join(INPUT_COLUMNS)]
    counts: dict[str, dict[str, int]] = {}
    for rec in records:
        n = 0
        for tok in rec["tokens"]:
            where = f"{rec['id']}/{tok['id']}"
            cells = [rec["id"]] + [_tsv_cell(tok[f], where) for f in TOKEN_FIELDS]
            tsv_lines.append("\t".join(cells))
            if tok["pos_mhdbdb"] is not None:
                n += 1
                input_lines.append("\t".join(
                    (rec["id"], str(n), tok["id"], _tsv_cell(tok["form"], where))
                ))
        counts[rec["id"]] = {"total": len(rec["tokens"]), "evaluable": n}
    _write_text(out_dir / "tokens.tsv", "\n".join(tsv_lines) + "\n")
    _write_text(out_dir / "input.tsv", "\n".join(input_lines) + "\n")

    version = {
        "benchmark_version": BENCHMARK_VERSION,
        "input_form_version": INPUT_FORM_VERSION,
        "rem_version": REM_VERSION,
        "document_ids": list(document_ids),
        "tokens": {
            "total": sum(c["total"] for c in counts.values()),
            "evaluable": sum(c["evaluable"] for c in counts.values()),
            "per_document": counts,
        },
        "mapping_sha256": mapping_sha256(),
        "citation": CITATION,
        "license": LICENSE_TEXT,
        "license_url": LICENSE_URL,
        "modification_notice": MODIFICATION_NOTICE,
    }
    _write_text(out_dir / "VERSION.json", json.dumps(version, indent=2, ensure_ascii=False) + "\n")

    sums = "".join(f"{_sha256_file(out_dir / name)}  {name}\n" for name in GOLD_FILES)
    _write_text(out_dir / SUMS_FILE, sums)
    return version


# --------------------------------------------------------------------------- load


def _verify_checksums(gold_dir: Path) -> None:
    sums_path = gold_dir / SUMS_FILE
    if not sums_path.is_file():
        raise GoldExtractError(f"{sums_path} is missing")
    listed: dict[str, str] = {}
    for lineno, line in enumerate(sums_path.read_text(encoding="utf-8").split("\n"), 1):
        if not line:
            continue
        digest, sep, name = line.partition("  ")
        if not sep or len(digest) != 64 or not name:
            raise GoldExtractError(f"{sums_path}:{lineno}: malformed line {line!r}")
        listed[name] = digest
    for name in GOLD_FILES:
        if name not in listed:
            raise GoldExtractError(f"{SUMS_FILE} does not list {name}")
    for name, digest in listed.items():
        path = gold_dir / name
        if not path.is_file():
            raise GoldExtractError(f"{path} is missing (listed in {SUMS_FILE})")
        actual = _sha256_file(path)
        if actual != digest:
            raise GoldExtractError(
                f"{path}: checksum mismatch (SHA256SUMS {digest[:12]}..., file {actual[:12]}...)"
            )


def is_gold_extract(path: Path) -> bool:
    """Whether path is a directory holding a gold extract."""
    return path.is_dir() and (path / "gold.jsonl").is_file()


def load_gold(gold_dir: Path) -> list[Document]:
    """Load the extract into Documents equal to ReM parser + mapper output.

    Raises GoldExtractError for a missing or altered file, an unknown
    benchmark_version, a count that disagrees with VERSION.json, or a
    pos_mhdbdb that differs from what the current mapping gives pos_hits.
    """
    gold_dir = Path(gold_dir)
    if not gold_dir.is_dir():
        raise GoldExtractError(f"Gold extract directory not found: {gold_dir}")
    _verify_checksums(gold_dir)

    version = json.loads((gold_dir / "VERSION.json").read_text(encoding="utf-8"))
    if version.get("benchmark_version") != BENCHMARK_VERSION:
        raise GoldExtractError(
            f"Unknown benchmark_version {version.get('benchmark_version')!r} "
            f"(this code reads {BENCHMARK_VERSION!r})"
        )
    if version.get("input_form_version") != INPUT_FORM_VERSION:
        raise GoldExtractError(
            f"The extract was made with input form version "
            f"{version.get('input_form_version')!r}, this code sends version "
            f"{INPUT_FORM_VERSION!r}: export the extract again"
        )

    mapper = TagsetMapper()
    documents: list[Document] = []
    lines = (gold_dir / "gold.jsonl").read_text(encoding="utf-8").split("\n")
    for lineno, line in enumerate(lines, 1):
        if not line:
            continue
        try:
            rec = json.loads(line)
            doc = _document_from_record(rec, mapper)
        except (KeyError, TypeError, json.JSONDecodeError) as e:
            raise GoldExtractError(f"gold.jsonl line {lineno}: {type(e).__name__}: {e}") from e
        documents.append(doc)

    ids = [d.id for d in documents]
    if ids != version.get("document_ids"):
        raise GoldExtractError(
            f"gold.jsonl documents {ids} differ from VERSION.json {version.get('document_ids')}"
        )
    for doc in documents:
        expected = version["tokens"]["per_document"][doc.id]
        got = {"total": len(doc.tokens), "evaluable": len(doc.mappable_tokens)}
        if got != expected:
            raise GoldExtractError(
                f"{doc.id}: token counts {got} differ from VERSION.json {expected}"
            )
    return documents


def _document_from_record(rec: dict, mapper: TagsetMapper) -> Document:
    doc_id = rec["id"]
    tokens: list[Token] = []
    for t in rec["tokens"]:
        if tuple(t) != JSONL_FIELDS:
            raise GoldExtractError(f"{doc_id}: token fields {tuple(t)} differ from {JSONL_FIELDS}")
        expected = mapper.map_tag(t["pos_hits"])
        if t["pos_mhdbdb"] != expected:
            raise GoldExtractError(
                f"{doc_id}: token {t['id']}: pos_mhdbdb {t['pos_mhdbdb']!r} in the extract, "
                f"but the current mapping gives {expected!r} for pos_hits {t['pos_hits']!r}"
            )
        multimod = t["is_multimod"]
        parts = tuple(t["dipl_parts"])
        token = Token(
            id=t["id"],
            form_diplomatic=join_dipl_parts(parts),
            form_modernized=t["form_anno"],
            pos_hits=t["pos_hits"],
            pos_mhdbdb=t["pos_mhdbdb"],
            lemma=t["lemma"],
            is_multimod=multimod,
            pos_gen=t["pos_gen"],
            punc=t["punc"],
            dipl_parts=parts,
        )
        if token.form_for_tagging != t["form"]:
            raise GoldExtractError(
                f"{doc_id}: token {t['id']}: form {t['form']!r} is not the form this "
                f"code tags the token with ({token.form_for_tagging!r})"
            )
        if form_under_v1(token) != t["form_v1"]:
            raise GoldExtractError(
                f"{doc_id}: token {t['id']}: form_v1 {t['form_v1']!r} does not match the "
                f"stored <tok_dipl> parts ({form_under_v1(token)!r})"
            )
        tokens.append(token)
    try:
        assign_segments(tokens)
    except ValueError as e:
        raise GoldExtractError(f"{doc_id}: {e}") from e
    return Document(
        id=doc_id, title=rec["title"], genre=rec["genre"],
        tokens=tokens, metadata=dict(rec["metadata"]),
    )
