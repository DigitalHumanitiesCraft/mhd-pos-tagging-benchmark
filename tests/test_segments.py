"""Sentence and clause segmentation from the ReM <punc> annotation."""

from __future__ import annotations

from pathlib import Path

import pytest

from mhd_pos_benchmark.data.corpus import Token
from mhd_pos_benchmark.data.rem_parser import assign_segments, parse_document

SEGMENTS_XML = Path(__file__).parent / "fixtures_segments" / "segments.xml"


def _ids(tokens, attr):
    """Group token numbers by segment index, e.g. {0: [1, 2, 3, 4], 1: [5, ...]}."""
    groups: dict[int, list[int]] = {}
    for t in tokens:
        groups.setdefault(getattr(t, attr), []).append(int(t.id.split("_")[0][1:]))
    return groups


def test_punc_and_pos_gen_are_read():
    doc = parse_document(SEGMENTS_XML)
    by_id = {t.id: t for t in doc.tokens}
    assert by_id["t3_m1"].punc == "DE"
    assert by_id["t4_m1"].punc == "$E"
    assert by_id["t1_m1"].punc is None
    # pos is the use in context, pos_gen the lexeme
    assert by_id["t13_m1"].pos_hits == "DDS"
    assert by_id["t13_m1"].pos_gen == "DD"


def test_sentences_close_on_sentence_type_tags_only():
    doc = parse_document(SEGMENTS_XML)
    assert _ids(doc.tokens, "sentence") == {
        0: [1, 2, 3, 4],
        1: [5, 6, 7, 8, 9, 10],
        2: [11, 12, 13, 14],
        3: [15, 16, 17, 18],
    }


def test_handwritten_mark_stays_in_the_sentence_it_closes():
    """DE on the word plus $E on the mark is one boundary, not two."""
    doc = parse_document(SEGMENTS_XML)
    by_id = {t.id: t for t in doc.tokens}
    assert by_id["t3_m1"].sentence == by_id["t4_m1"].sentence == 0
    assert by_id["t5_m1"].sentence == 1


def test_clauses_also_close_on_s_n_and_ne():
    doc = parse_document(SEGMENTS_XML)
    assert _ids(doc.tokens, "clause") == {
        0: [1, 2, 3, 4],
        1: [5, 6, 7],
        2: [8, 9, 10],
        3: [11, 12, 13, 14],
        4: [15, 16],
        5: [17],
        6: [18],
    }


def test_segment_numbers_survive_the_mappable_filter():
    """Excluded punctuation carries boundaries, so numbering precedes filtering."""
    from mhd_pos_benchmark.mapping.tagset_mapper import TagsetMapper

    doc = parse_document(SEGMENTS_XML)
    TagsetMapper().map_document(doc)
    mappable = doc.mappable_tokens
    assert len(mappable) == 15  # 18 tokens minus 3 punctuation marks
    assert sorted({t.sentence for t in mappable}) == [0, 1, 2, 3]


def _tok(i: int, punc: str | None) -> Token:
    return Token(id=f"t{i}_m1", form_diplomatic="x", form_modernized="x", pos_hits="NA", punc=punc)


def test_unknown_punc_tag_is_a_hard_error():
    with pytest.raises(ValueError, match="unknown <punc> tag 'XE'"):
        assign_segments([_tok(1, None), _tok(2, "XE")])


def test_document_without_boundaries_is_one_segment():
    tokens = [_tok(1, None), _tok(2, None)]
    assign_segments(tokens)
    assert {t.sentence for t in tokens} == {0}
    assert {t.clause for t in tokens} == {0}


def test_punc_on_token_without_pos_is_a_hard_error(tmp_path):
    xml = tmp_path / "broken.xml"
    xml.write_text(
        "<text id='B001'><header/>"
        "<token id='t1' trans='x' type='token'><tok_dipl id='t1_d1' trans='x' utf='x'/>"
        "<tok_anno id='t1_m1' ascii='x' trans='x' utf='x'><punc tag='DE'/></tok_anno></token>"
        "</text>",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="carries <punc tag='DE'> but no POS tag"):
        parse_document(xml)
