"""T1 SEC tests (offline; T0 fetch patched to serve fixtures)."""
import gzip

import pytest

from rdcf import config
from rdcf.models import ScopeError
from rdcf.sources import cache, sec
from tests.conftest import fake_fetch


@pytest.fixture
def sec_offline(monkeypatch, fixtures_dir):
    d = fixtures_dir / "sec"
    gz = lambda name: gzip.open(d / name).read()
    routes = {"company_tickers.json": gz("company_tickers.json.gz"),
              "submissions/CIK0000789019": gz("submissions_MSFT.json.gz"),
              "companyfacts/CIK0000789019": gz("facts_MSFT.json.gz")}
    return fake_fetch(monkeypatch, routes)


def test_ticker_to_company_msft(sec_offline):
    assert sec.ticker_to_company(" msft ") == (789019, "MICROSOFT CORP")


def test_ticker_class_share_normalised(sec_offline):
    assert sec.ticker_to_company("BRK.B")[0] == 1067983


def test_unknown_ticker(sec_offline):
    with pytest.raises(ScopeError, match="ZZZZQ not found in SEC company list"):
        sec.ticker_to_company("ZZZZQ")


def test_submissions_and_facts(sec_offline):
    sub, res = sec.submissions(789019)
    assert sub["sic"] == "7372" and res.url == config.SEC_SUBMISSIONS_URL.format(cik=789019)
    assert res.retrieved_at
    facts, res2 = sec.company_facts(789019)
    assert "us-gaap" in facts["facts"] and res2.url.endswith("CIK0000789019.json")


def test_user_agent_and_rate_limit(monkeypatch):
    seen = {}

    def fetch(url, *, ttl, headers=None, force=False, min_interval=0.0):
        seen.update(headers=headers, ttl=ttl, min_interval=min_interval)
        return cache.FetchResult(b'{"0": {"cik_str": 1, "ticker": "A", "title": "T"}}', url, "now", False)
    monkeypatch.setattr(cache, "fetch", fetch)
    assert sec.ticker_to_company("a") == (1, "T")
    assert seen == {"headers": {"User-Agent": config.SEC_USER_AGENT}, "ttl": config.TTL_DAILY, "min_interval": 0.11}


def test_throttle_spaces_live_requests(monkeypatch):
    sleeps = []
    monkeypatch.setattr(cache.time, "sleep", lambda s: sleeps.append(s))
    cache._last_request.clear()
    cache._throttle("https://data.sec.gov/a", 0.11)
    cache._throttle("https://data.sec.gov/b", 0.11)
    assert len(sleeps) == 1 and 0 < sleeps[0] <= 0.11


@pytest.mark.live
def test_live_sec(tmp_cache):
    cik, _ = sec.ticker_to_company("MSFT")
    assert cik == 789019
    sub, res = sec.submissions(cik)
    assert sub["sic"] == "7372" and not res.stale
