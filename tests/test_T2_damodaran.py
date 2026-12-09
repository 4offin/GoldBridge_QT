"""T2 Damodaran tests (offline; fixtures betas.xls, ERPbymonth.xlsx, indname.xls.gz)."""
import gzip
from datetime import date

import pytest

from rdcf import config
from rdcf.models import SourceError
from rdcf.sources import damodaran
from tests.conftest import fake_fetch


@pytest.fixture
def dam(monkeypatch, fixtures_dir, tmp_cache):
    d = fixtures_dir / "damodaran"
    damodaran.clear_memo()
    calls = fake_fetch(monkeypatch, {
        "indname.xls": gzip.open(d / "indname.xls.gz").read(),
        "betas.xls": (d / "betas.xls").read_bytes(),
        "ERPbymonth.xlsx": (d / "ERPbymonth.xlsx").read_bytes(),
    })
    yield calls
    damodaran.clear_memo()


def test_lookup_msft(dam):
    hits = damodaran.lookup_industry("MSFT")
    assert hits == [{"industry": "Software (System & Application)", "exchange_ticker": "NasdaqGS:MSFT",
                     "sic": "7372", "company_name": "Microsoft Corporation (NasdaqGS:MSFT)"}]


def test_lookup_us_only_and_missing(dam):
    # ASE:MSFT (Jordan) must not be returned; unknown ticker -> None
    assert all(h["exchange_ticker"] != "ASE:MSFT" for h in damodaran.lookup_industry("msft"))
    assert damodaran.lookup_industry("ZZZZQ") is None


def test_lookup_ambiguous_returns_all(dam):
    hits = damodaran.lookup_industry("AXP")
    assert hits is not None and len(hits) >= 2


def test_lookup_class_share_dot_dash(dam):
    assert damodaran.lookup_industry("BRK-A")[0]["exchange_ticker"] == "NYSE:BRK.A"


def test_derived_csv_cached(dam, tmp_cache):
    damodaran.lookup_industry("MSFT")
    assert list(tmp_cache.glob("indname_us_*.csv"))
    damodaran.clear_memo()  # second parse comes from the derived CSV
    assert damodaran.lookup_industry("CAVA")[0]["industry"] == "Restaurant/Dining"


def test_industry_beta_software(dam):
    beta, n, updated = damodaran.industry_beta("Software (System & Application)")
    assert beta == pytest.approx(1.2482, abs=1e-4)
    assert n == 309
    assert updated == date(2026, 1, 5)


def test_small_industry_detectable(dam):
    _, n, _ = damodaran.industry_beta("Reinsurance")
    assert n < config.MIN_INDUSTRY_FIRMS


def test_unknown_industry(dam):
    with pytest.raises(SourceError, match="not found"):
        damodaran.industry_beta("Underwater Basket Weaving")


def test_list_industries(dam):
    names = damodaran.list_industries()
    assert "Software (System & Application)" in names and "Advertising" in names
    assert not any(n.startswith("Total Market") for n in names)
    assert len(names) > 90


def test_erp_for(dam):
    assert damodaran.erp_for(date(2026, 12, 9)) == (pytest.approx(0.0462), date(2026, 12, 1))
    assert damodaran.erp_for(date(2026, 11, 30)) == (pytest.approx(0.0441), date(2026, 11, 1))


def test_erp_before_series_start(dam):
    with pytest.raises(SourceError):
        damodaran.erp_for(date(1990, 1, 1))


def test_source_meta(dam):
    assert damodaran.source_meta("betas").url == config.DAMODARAN_BETAS_URL


def test_format_change_detected(monkeypatch, fixtures_dir, tmp_cache):
    damodaran.clear_memo()
    fake_fetch(monkeypatch, {"ERPbymonth.xlsx": (fixtures_dir / "damodaran" / "betas.xls").read_bytes()})
    with pytest.raises(SourceError):
        damodaran.erp_for(date(2026, 12, 9))


@pytest.mark.live
def test_live_damodaran(tmp_cache):
    damodaran.clear_memo()
    beta, n, _ = damodaran.industry_beta("Software (System & Application)")
    assert 0.3 < beta < 3 and n > 10
    erp, _ = damodaran.erp_for(date.today())
    assert 0.02 < erp < 0.1
