import json
from pathlib import Path

import pytest
from bench import render_readme

RESULTS = Path(__file__).resolve().parents[2] / "bench" / "results" / "results.json"


def test_every_block_renders_from_results():
    if not RESULTS.exists():
        pytest.skip("no results.json")
    R = json.loads(RESULTS.read_text())
    for name, fn in render_readme.BLOCKS.items():
        out = fn(R)
        assert isinstance(out, str) and out, name


def test_table_shape():
    t = render_readme.table(["a", "b"], [[1, 2]])
    assert t.splitlines()[1] == "|---|---:|"
