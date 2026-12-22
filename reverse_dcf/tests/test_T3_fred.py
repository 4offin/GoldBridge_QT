"""T3 FRED DGS10 tests (offline; fixture market/dgs10.csv)."""
from datetime import date

import pytest

from rdcf.models import SourceError
from rdcf.sources import fred
from tests.conftest import fake_fetch


@pytest.fixture
def csv_fixture(monkeypatch, fixtures_dir):
    return fake_fetch(monkeypatch, {"fredgraph.csv": (fixtures_dir / "market" / "dgs10.csv").read_bytes()})


def test_normal(csv_fixture):
    v, d, res = fred.treasury_10y(date(2026, 12, 9))
    assert v == pytest.approx(0.0501) and d == date(2026, 12, 7)
    assert "cosd=2026-11-19" in res.url and "coed=2026-12-09" in res.url


def test_holiday_uses_previous_observation(csv_fixture):
    # 2026-11-26 (Thanksgiving) is empty in the CSV -> 2026-11-25
    assert fred.treasury_10y(date(2026, 11, 26))[:2] == (pytest.approx(0.0485), date(2026, 11, 25))
    # 2026-11-11 empty -> 2026-11-10
    assert fred.treasury_10y(date(2026, 11, 11))[:2] == (pytest.approx(0.0498), date(2026, 11, 10))


def test_dot_marker_and_no_data(monkeypatch):
    fake_fetch(monkeypatch, {"fredgraph": b"observation_date,DGS10\n2026-12-08,.\n2026-12-09,.\n"})
    with pytest.raises(SourceError, match="No FRED DGS10 observation"):
        fred.treasury_10y(date(2026, 12, 9))


def test_unexpected_format(monkeypatch):
    fake_fetch(monkeypatch, {"fredgraph": b"<html>error</html>"})
    with pytest.raises(SourceError, match="unexpected format"):
        fred.treasury_10y(date(2026, 12, 9))


@pytest.mark.live
def test_live_fred(tmp_cache):
    v, d, _ = fred.treasury_10y(date.today())
    assert 0 < v < 0.2 and d <= date.today()
