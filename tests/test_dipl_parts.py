"""Words broken across a line: all <tok_dipl> parts reach the tagger."""

from __future__ import annotations

import json
from pathlib import Path

from mhd_pos_benchmark.adapters.cache import ResultCache
from mhd_pos_benchmark.adapters.prompt_template import SYSTEM_PROMPT, USER_PROMPT_TEMPLATE
from mhd_pos_benchmark.data.corpus import INPUT_FORM_VERSION
from mhd_pos_benchmark.data.rem_parser import join_dipl_parts, parse_document

PARTS_XML = Path(__file__).parent / "fixtures_parts" / "parts.xml"
MARK = "\u2e17"


def _by_id():
    return {t.id: t for t in parse_document(PARTS_XML).tokens}


def test_two_parts_without_mark_are_joined():
    t = _by_id()["t1_m1"]
    assert t.form_for_tagging == "burgaer"
    assert t.dipl_parts == ("bur", "gaer")


def test_mark_at_the_seam_is_dropped():
    t = _by_id()["t2_m1"]
    assert t.form_for_tagging == "gesagt"
    # the raw parts keep it
    assert t.dipl_parts == (f"ge{MARK}", "sagt")


def test_three_parts_are_joined_in_order():
    t = _by_id()["t3_m1"]
    assert t.form_for_tagging == "underwegen"
    assert len(t.dipl_parts) == 3


def test_multimod_token_still_sends_the_modernized_form():
    toks = _by_id()
    assert toks["t4_m1"].form_for_tagging == "in"
    assert toks["t4_m2"].form_for_tagging == "der"
    assert toks["t4_m1"].form_diplomatic == "inder"
    assert toks["t4_m1"].dipl_parts == (f"in{MARK}", "der")


def test_mark_inside_a_part_stays():
    assert _by_id()["t5_m1"].form_for_tagging == f"a{MARK}b"


def test_mark_on_the_last_part_stays():
    assert _by_id()["t6_m1"].form_for_tagging == f"abcd{MARK}"


def test_single_part_is_unchanged():
    t = _by_id()["t7_m1"]
    assert t.form_for_tagging == "sin"
    assert t.dipl_parts == ("sin",)


def test_join_handles_no_parts():
    assert join_dipl_parts(()) == ""


def _hash(**override):
    args = {
        "input_form_version": INPUT_FORM_VERSION,
        "user_prompt_template": USER_PROMPT_TEMPLATE,
    }
    args.update(override)
    return ResultCache.make_config_hash(200, SYSTEM_PROMPT, **args)


def test_config_hash_depends_on_input_form_version_and_user_prompt():
    base = _hash()
    assert _hash(input_form_version="1") != base
    assert _hash(user_prompt_template=USER_PROMPT_TEMPLATE + "x") != base
    assert _hash() == base


def test_cache_does_not_replay_entries_of_another_input_form(tmp_path):
    old_hash = _hash(input_form_version="1")
    new_hash = _hash()
    path = tmp_path / "m" / "predictions.jsonl"
    path.parent.mkdir()
    path.write_text(
        json.dumps({"document_id": "D1", "predictions": ["NOM"], "config_hash": old_hash})
        + "\n",
        encoding="utf-8",
    )
    cache = ResultCache("m", tmp_path, config_hash=new_hash)
    assert cache.get("D1") is None
    assert not cache.has("D1")

    # A new run on the same document must not erase the old one, whether it
    # appends (new document), rewrites (same document twice) or both.
    cache.put("D1", ["VRB"])
    cache.put("D2", ["ADJ"])
    cache.put("D1", ["DET"])
    entries = [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines()]
    assert {"document_id": "D1", "predictions": ["NOM"], "config_hash": old_hash} in entries
    new = {e["document_id"]: e["predictions"] for e in entries if e["config_hash"] == new_hash}
    assert new == {"D1": ["DET"], "D2": ["ADJ"]}

    # and the old run still reads back under its own hash
    assert ResultCache("m", tmp_path, config_hash=old_hash).get("D1") == ["NOM"]
