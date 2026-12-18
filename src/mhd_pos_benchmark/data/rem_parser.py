"""Parser for ReM CORA-XML files."""

from __future__ import annotations

import logging
from pathlib import Path

from lxml import etree

from mhd_pos_benchmark.data.corpus import Document, Token

logger = logging.getLogger(__name__)

# Header fields to extract as metadata
_HEADER_FIELDS = [
    "title", "abbr_ddd", "abbr_mwb", "topic", "text-type", "genre",
    "language-area", "date", "text-author", "annotation_by", "edition",
]


# The <punc> layer, after Klein & Dipper (2016), Handbuch zum Referenzkorpus
# Mittelhochdeutsch, section 6 "Interpunktion" (pp. 10-11). Tags sit on the
# last token of the unit they close ("am letzten Wort im Satz oder Teilsatz").
#
# Sentence ends, by sentence type: declarative, imperative, exclamative,
# interrogative.
SENTENCE_END_TAGS = frozenset({"DE", "IE", "EE", "QE"})
# A handwritten punctuation mark with sentence-final function. It follows the
# word that carries the sentence-type tag and still belongs to that sentence.
SENTENCE_MARK_TAG = "$E"
# Boundaries below the sentence: S* between clauses and around dislocations,
# N* between members of an enumeration or apposition, NE at its end.
CLAUSE_END_TAGS = frozenset({"S*", "N*", "NE"})
KNOWN_PUNC_TAGS = SENTENCE_END_TAGS | CLAUSE_END_TAGS | {SENTENCE_MARK_TAG}


def assign_segments(tokens: list[Token]) -> None:
    """Number sentences and clauses from the <punc> annotation, in place.

    A sentence closes after a token tagged DE, IE, EE or QE. If the next token
    is the handwritten mark ($E), the sentence closes after that mark instead,
    so the mark never forms a sentence of its own. A clause closes wherever a
    sentence closes and additionally after S*, N* and NE.

    Runs over every token, including punctuation that is later excluded from
    evaluation: the boundary tags sit on those tokens as often as on words.
    """
    sentence = 0
    clause = 0
    for i, token in enumerate(tokens):
        token.sentence = sentence
        token.clause = clause
        if token.punc is None:
            continue
        if token.punc not in KNOWN_PUNC_TAGS:
            raise ValueError(
                f"Token {token.id}: unknown <punc> tag {token.punc!r}. "
                f"Known: {', '.join(sorted(KNOWN_PUNC_TAGS))}"
            )
        if token.punc in CLAUSE_END_TAGS:
            clause += 1
        elif token.punc == SENTENCE_MARK_TAG:
            sentence += 1
            clause += 1
        else:  # sentence-type tag on a word
            followed_by_mark = (
                i + 1 < len(tokens) and tokens[i + 1].punc == SENTENCE_MARK_TAG
            )
            if not followed_by_mark:
                sentence += 1
                clause += 1


def parse_document(path: Path) -> Document:
    """Parse a single CORA-XML file into a Document."""
    tree = etree.parse(path)
    root = tree.getroot()

    doc_id = root.get("id", path.stem)
    metadata = _extract_metadata(root)

    tokens: list[Token] = []
    for token_el in root.iter("token"):
        tokens.extend(_parse_token(token_el))
    try:
        assign_segments(tokens)
    except ValueError as e:
        raise ValueError(f"{path.name}: {e}") from e

    return Document(
        id=doc_id,
        title=metadata.get("title"),
        genre=metadata.get("genre"),
        tokens=tokens,
        metadata=metadata,
    )


def parse_corpus(corpus_dir: Path) -> list[Document]:
    """Parse all CORA-XML files in a directory."""
    xml_files = sorted(corpus_dir.glob("*.xml"))
    if not xml_files:
        raise FileNotFoundError(f"No XML files found in {corpus_dir}")
    return [parse_document(f) for f in xml_files]


def _extract_metadata(root: etree._Element) -> dict[str, str]:
    """Extract metadata from the <header> element."""
    metadata: dict[str, str] = {}
    header = root.find("header")
    if header is None:
        return metadata
    for field_name in _HEADER_FIELDS:
        el = header.find(field_name)
        if el is not None and el.text:
            metadata[field_name] = el.text.strip()
    return metadata


# U+2E17 DOUBLE OBLIQUE HYPHEN: the manuscript's hyphen at a line end.
LINE_BREAK_MARK = "\u2e17"


def join_dipl_parts(parts: tuple[str, ...] | list[str]) -> str:
    """Join the <tok_dipl> parts of one <token> into the word.

    Parts are concatenated in document order without a separator. The line
    break mark at the end of a non-final part (the seam) is dropped: it only
    says that the manuscript splits the word there, it is not part of the word,
    and most split words carry none. The same mark anywhere else stays, and so
    do editorial brackets and combining characters.
    """
    pieces = [
        part[:-1] if i < len(parts) - 1 and part.endswith(LINE_BREAK_MARK) else part
        for i, part in enumerate(parts)
    ]
    return "".join(pieces)


def _parse_token(token_el: etree._Element) -> list[Token]:
    """Parse a <token> element into one or more Tokens.

    Multi-mod tokens (clitics) yield multiple Token objects.
    """
    tokens: list[Token] = []
    skipped = 0

    # A word broken across a line has one <tok_dipl> per line: join them all.
    dipl_parts = tuple(d.get("utf", "") for d in token_el.findall("tok_dipl"))
    dipl_utf = join_dipl_parts(dipl_parts)

    # Detect multi-mod (clitic) tokens: >1 tok_anno under one <token>
    anno_elements = token_el.findall("tok_anno")
    is_multimod = len(anno_elements) > 1

    for anno_el in anno_elements:
        anno_id = anno_el.get("id", "")
        punc_el = anno_el.find("punc")
        punc = punc_el.get("tag") if punc_el is not None else None

        pos_el = anno_el.find("pos")
        pos_tag = pos_el.get("tag", "") if pos_el is not None else ""
        if not pos_tag:
            # Dropping this element would silently drop a sentence or clause
            # boundary. ReM v2.1 has no such case (0 of 443,389 punc elements).
            if punc is not None:
                raise ValueError(
                    f"tok_anno {anno_id or '?'} carries <punc tag={punc!r}> but no POS tag"
                )
            skipped += 1
            continue

        mod_utf = anno_el.get("utf", "")

        lemma_el = anno_el.find("lemma")
        lemma = lemma_el.get("tag") if lemma_el is not None else None
        pos_gen_el = anno_el.find("pos_gen")
        pos_gen = pos_gen_el.get("tag") if pos_gen_el is not None else None

        tokens.append(Token(
            id=anno_id,
            form_diplomatic=dipl_utf,
            form_modernized=mod_utf,
            pos_hits=pos_tag,
            lemma=lemma,
            is_multimod=is_multimod,
            pos_gen=pos_gen,
            punc=punc,
            dipl_parts=dipl_parts,
        ))

    if skipped:
        logger.debug(
            "Skipped %d tok_anno without POS in token %s",
            skipped, token_el.get("id", "?"),
        )
    return tokens
