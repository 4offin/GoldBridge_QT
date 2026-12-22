"""T4 Yahoo close tests (offline; fixture market/yahoo_MSFT.json)."""
import json
from datetime import date

import pytest

from rdcf.models import SourceError
from rdcf.sources import yahoo
from tests.conftest import fake_fetch


@pytest.fixture(autouse=True)
def pin_today(monkeypatch):
    """Fixture data ends 2026-12-09; pretend today is the day after so that bar counts as completed."""
    monkeypatch.setattr(yahoo, "_today", lambda tz: date(2026, 12, 10))


@pytest.fixture
def msft(monkeypatch, fixtures_dir):
    return fake_fetch(monkeypatch, {"/chart/MSFT": (fixtures_dir / "market" / "yahoo_MSFT.json").read_bytes()})


def test_today_bar_is_skipped(monkeypatch, msft):
    """User decision: never use today's (possibly intraday) bar; take the previous completed close."""
    monkeypatch.setattr(yahoo, "_today", lambda tz: date(2026, 12, 9))
    price, d, _, _ = yahoo.close_price("MSFT", date(2026, 12, 9))
    assert d == date(2026, 12, 8) and price == pytest.approx(476.88, abs=0.01)


def test_close_on_date(msft):
    price, d, cur, res = yahoo.close_price("MSFT", date(2026, 12, 9))
    assert (price, d, cur) == (461.51, date(2026, 12, 9), "USD")
    assert "period1=" in res.url and "interval=1d" in res.url


def test_close_before_date_weekend(msft):
    # 2026-12-06 is a Sunday -> Friday 2026-12-04
    _, d, _, _ = yahoo.close_price("msft", date(2026, 12, 6))
    assert d == date(2026, 12, 4)


def test_uses_close_not_adjclose(monkeypatch, fixtures_dir):
    data = json.loads((fixtures_dir / "market" / "yahoo_MSFT.json").read_text())
    data["chart"]["result"][0]["indicators"]["adjclose"][0]["adjclose"][-1] = 1.0
    data["chart"]["result"][0]["indicators"]["quote"][0]["close"][-1] = None  # null bar skipped
    fake_fetch(monkeypatch, {"/chart/MSFT": json.dumps(data).encode()})
    price, d, _, _ = yahoo.close_price("MSFT", date(2026, 12, 9))
    assert d == date(2026, 12, 8) and price == pytest.approx(476.88)


def test_missing_data(monkeypatch):
    fake_fetch(monkeypatch, {"/chart/": b'{"chart":{"result":null,"error":{"code":"Not Found","description":"No data found"}}}'})
    with pytest.raises(SourceError, match="Yahoo"):
        yahoo.close_price("ZZZZQ", date(2026, 12, 9))


def test_api_changed(monkeypatch):
    fake_fetch(monkeypatch, {"/chart/": b'{"chart":{"result":[{"meta":{}}],"error":null}}'})
    with pytest.raises(SourceError, match="no price data"):
        yahoo.close_price("MSFT", date(2026, 12, 9))


def test_no_bar_before_date(msft):
    with pytest.raises(SourceError, match="no daily close"):
        yahoo.close_price("MSFT", date(2026, 1, 1))


@pytest.mark.live
def test_live_yahoo(tmp_cache):
    price, d, cur, _ = yahoo.close_price("MSFT", date.today())
    assert price > 0 and cur == "USD"
