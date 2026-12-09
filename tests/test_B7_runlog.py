"""B7 — JSON run log tests.

Oracle: write_run_log writes runs/{run_id}.json; load_run_log returns a dict equal to
dataclasses.asdict(run) after JSON normalisation (dates → ISO strings, int dict keys → strings, tuples → lists),
plus "component": "B7". Failure: missing file, lost DataPoint/SourceRef fields, invalid run id accepted.
"""
from __future__ import annotations

import dataclasses
import json

import pytest

from rdcf.blocks.runlog import load_run_log, write_run_log
from rdcf.models import RdcfError
from tests.b6_helpers import make_run


def test_round_trip(tmp_path):
    run = make_run()
    p = write_run_log(run, tmp_path / "runs")
    assert p == tmp_path / "runs" / f"{run.run_id}.json"
    d = load_run_log(p)
    assert d.pop("component") == "B7"
    expected = json.loads(json.dumps(dataclasses.asdict(run), default=str))
    assert d == expected
    assert d["market"]["valuation_date"] == "2026-12-07"
    assert d["solve"]["implied_growth"] == run.solve.implied_growth
    rev = d["fundamentals"]["annual"]["revenue"]["2025"]
    assert rev["value"] == 50000.0 and rev["source"]["accession"] and rev["source"]["url"]
    assert d["fundamentals"]["conflicts"][0]["others"][0]["value"] == 41100.0
    assert not list((tmp_path / "runs").glob("*.tmp"))


def test_missing_optional_data_serialises_as_null(tmp_path):
    run = make_run(with_rev5=False, with_sti=False)
    d = load_run_log(write_run_log(run, tmp_path))
    assert d["fundamentals"]["revenue_5y_ago"] is None
    assert d["assumptions"]["hist_cagr_5y"] is None
    assert "st_investments" not in d["fundamentals"]["latest"]


@pytest.mark.parametrize("bad", ["", "../x", "a/b"])
def test_invalid_run_id_rejected(tmp_path, bad):
    run = make_run()
    run.run_id = bad
    with pytest.raises(RdcfError):
        write_run_log(run, tmp_path)
    assert not list(tmp_path.iterdir())
