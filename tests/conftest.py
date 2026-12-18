import shutil
from pathlib import Path

import pytest

FIXTURES_DIR = Path(__file__).parent / "fixtures"
GOLD_FIXTURES_DIR = Path(__file__).parent / "fixtures_gold"
SEGMENTS_FIXTURE = Path(__file__).parent / "fixtures_segments" / "segments.xml"


@pytest.fixture
def fixtures_dir():
    return FIXTURES_DIR


@pytest.fixture
def sample_cora_path(fixtures_dir):
    return fixtures_dir / "sample_cora.xml"


@pytest.fixture
def synthetic_corpus(tmp_path):
    """A corpus directory with two synthetic documents, G001 and S001 (no ReM text)."""
    corpus = tmp_path / "synthetic_corpus"
    corpus.mkdir()
    shutil.copy(GOLD_FIXTURES_DIR / "G001.xml", corpus / "G001.xml")
    shutil.copy(SEGMENTS_FIXTURE, corpus / "S001.xml")
    return corpus


@pytest.fixture
def extract_dir(synthetic_corpus, tmp_path):
    """A gold extract of the two synthetic documents."""
    from mhd_pos_benchmark.data.gold_extract import export_gold

    out = tmp_path / "extract"
    export_gold(synthetic_corpus, ["G001", "S001"], out)
    return out
