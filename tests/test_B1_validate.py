"""B1 resolve_company tests (offline; SEC fixtures)."""
import copy
import gzip
import json

import pytest

from rdcf import config
from rdcf.blocks.validate import resolve_company
from rdcf.models import CompanyInfo, ScopeError
from tests.conftest import fake_fetch, load_gz_json

TICKERS = ["MSFT", "AAPL", "NVDA", "KO", "WMT", "JPM", "CAVA", "GOOGL"]


@pytest.fixture
def sec_routes(fixtures_dir):
    d = fixtures_dir / "sec"
    routes = {"company_tickers.json": gzip.open(d / "company_tickers.json.gz").read()}
    for t in TICKERS:
        sub = load_gz_json(d / f"submissions_{t}.json.gz")
        routes[f"submissions/CIK{int(sub['cik']):010d}"] = json.dumps(sub).encode()
    return routes


@pytest.fixture
def offline(monkeypatch, sec_routes):
    return fake_fetch(monkeypatch, sec_routes)


def test_msft_ok(offline):
    c = resolve_company(" msft ")
    assert isinstance(c, CompanyInfo)
    assert (c.ticker, c.cik, c.name, c.sic, c.fiscal_year_end) == ("MSFT", 789019, "MICROSOFT CORP", "7372", "0630")
    assert c.sic_description == "Services-Prepackaged Software" and c.exchanges == ["Nasdaq"]
    assert c.source.url == config.SEC_SUBMISSIONS_URL.format(cik=789019) and c.source.retrieved_at


@pytest.mark.parametrize("t", ["AAPL", "NVDA", "KO", "WMT", "CAVA", "GOOGL"])
def test_other_test_companies_in_scope(offline, t):
    assert resolve_company(t).ticker == t


def test_jpm_financial(offline):
    with pytest.raises(ScopeError, match="financial.*SIC 6021"):
        resolve_company("JPM")


def test_unknown_ticker(offline):
    with pytest.raises(ScopeError, match="Ticker ZZZZQ not found in SEC company list"):
        resolve_company("ZZZZQ")


def test_foreign_filer_20f_only(monkeypatch, sec_routes, fixtures_dir):
    sub = copy.deepcopy(load_gz_json(fixtures_dir / "sec" / "submissions_MSFT.json.gz"))
    sub["filings"]["recent"]["form"] = ["20-F" if f.startswith("10-K") else ("6-K" if f in ("10-Q", "8-K") else f)
                                        for f in sub["filings"]["recent"]["form"]]
    sec_routes["submissions/CIK0000789019"] = json.dumps(sub).encode()
    fake_fetch(monkeypatch, sec_routes)
    with pytest.raises(ScopeError, match="20-F.*foreign filer / no 10-K"):
        resolve_company("MSFT")


def test_missing_sic(monkeypatch, sec_routes, fixtures_dir):
    sub = load_gz_json(fixtures_dir / "sec" / "submissions_MSFT.json.gz")
    sub["sic"] = ""
    sec_routes["submissions/CIK0000789019"] = json.dumps(sub).encode()
    fake_fetch(monkeypatch, sec_routes)
    # user decision 2026-12-09: continue without SIC; the pipeline flags it
    assert resolve_company("MSFT").sic == ""


@pytest.mark.live
def test_live_resolve(tmp_cache):
    assert resolve_company("MSFT").cik == 789019
