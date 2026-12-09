"""End-to-end evals (AGENTS.md §6, cases C1–C6) through pipeline.prepare -> pipeline.run, offline on real
SEC / Damodaran / FRED / Yahoo fixtures downloaded 2026-12-09.

C1 normal      MSFT   price from Yahoo fixture
C2 normal      KO, NVDA, WMT   other industries; price entered by analyst (no Yahoo fixture)
C3 missing     AAPL (interest expense not tagged), CAVA (no debt tags)  -> MissingDataError, no output
C4 conflicting restatements: covered at block level in test_B2_fundamentals.py (synthetic); here we check
               that conflicts, if any, reach the Excel Sources sheet without breaking the run
C5 out of scope JPM (bank), ZZZZQ (unknown ticker), terminal g >= WACC  -> clear error
C6 edge        GOOGL (two share classes, Damodaran ticker match), analyst overrides recorded
Growth path (C1): 10 forecast years, implied g for years 1–3, then linear fade to terminal growth by year 10.
"""
from __future__ import annotations

import gzip
import json
from datetime import date

import openpyxl
import pytest

from rdcf import pipeline
from rdcf.models import MissingDataError, RdcfError, ScopeError, SolveError
from rdcf.sources import damodaran, yahoo
from tests.conftest import fake_fetch, load_gz_json

VDATE = date(2026, 12, 9)
TICKERS = ["MSFT", "AAPL", "NVDA", "KO", "WMT", "JPM", "CAVA", "GOOGL"]


@pytest.fixture
def offline(monkeypatch, fixtures_dir, tmp_path):
    d = fixtures_dir / "sec"
    routes = {"company_tickers.json": gzip.open(d / "company_tickers.json.gz").read()}
    for t in TICKERS:
        sub = load_gz_json(d / f"submissions_{t}.json.gz")
        cik = int(sub["cik"])
        routes[f"submissions/CIK{cik:010d}"] = json.dumps(sub).encode()
        routes[f"companyfacts/CIK{cik:010d}"] = gzip.open(d / f"facts_{t}.json.gz").read()
    dm = fixtures_dir / "damodaran"
    routes["indname.xls"] = gzip.open(dm / "indname.xls.gz").read()
    routes["betas.xls"] = (dm / "betas.xls").read_bytes()
    routes["ERPbymonth.xlsx"] = (dm / "ERPbymonth.xlsx").read_bytes()
    routes["DGS10"] = (fixtures_dir / "market" / "dgs10.csv").read_bytes()
    routes["/chart/MSFT"] = (fixtures_dir / "market" / "yahoo_MSFT.json").read_bytes()
    damodaran.clear_memo()
    monkeypatch.setattr(yahoo, "_today", lambda tz: date(2026, 12, 10))
    fake_fetch(monkeypatch, routes)
    return tmp_path


def _run(tmp_path, ticker, price=None, **kw):
    p = pipeline.prepare(ticker, VDATE)
    ch = pipeline.Choices(industry=p.industry, price=price, **kw)
    return p, *pipeline.run(p, ch, output_dir=tmp_path / "out", runs_dir=tmp_path / "runs")


def test_C1_msft(offline):
    p, r, xlsx, log = _run(offline, "MSFT")
    assert r.market.price.value == pytest.approx(461.51) and r.market.price.source.source == "Yahoo Finance"
    assert r.market.industry == "Software (System & Application)"
    assert abs(r.solve.difference) < 0.01
    assert -0.5 < r.solve.implied_growth < 1.0
    # growth path (SPEC B5): 10 forecast years, g in years 1–3, linear fade to terminal growth by year 10
    a, s = r.assumptions, r.solve
    assert (a.horizon, a.high_growth_years) == (10, 3) and len(s.forecast) == 10
    revs = [a.base_revenue.value] + [x.revenue for x in s.forecast]
    growth = [revs[i + 1] / revs[i] - 1 for i in range(10)]
    assert growth[:3] == pytest.approx([s.implied_growth] * 3, rel=1e-9)
    assert growth[9] == pytest.approx(a.terminal_growth.value, rel=1e-9)
    # horizon grid replaced by the growth x target-margin grid (user decision)
    gm = s.growth_margin_grid
    assert gm["values"] and s.value_per_share == pytest.approx(r.market.price.value, rel=1e-3)
    i, j = gm["growth"].index(min(gm["growth"], key=lambda x: abs(x - s.implied_growth))), \
        gm["margin"].index(min(gm["margin"], key=lambda x: abs(x - gm["current_margin"])))
    assert gm["values"][i][j] == pytest.approx(r.market.price.value, rel=0.005)
    assert xlsx.exists() and log.exists()
    wb = openpyxl.load_workbook(xlsx)
    assert {"Reverse DCF", "Sensitivity", "Sources", "Run log"} <= set(wb.sheetnames)
    # every input of the model is visible: Rf, ERP, beta, price present in the Sources sheet
    src = " ".join(str(c.value) for row in wb["Sources"].iter_rows() for c in row if c.value)
    for needle in ("FRED DGS10", "Damodaran", "Yahoo Finance", "SEC XBRL"):
        assert needle in src
    # never a verdict
    text = " ".join(str(c.value) for ws in wb for row in ws.iter_rows() for c in row if isinstance(c.value, str)).lower()
    for banned in ("undervalued", "overvalued", "buy", "sell", "target price"):
        assert banned not in text


@pytest.mark.parametrize("ticker,price", [("KO", 70.0), ("NVDA", 180.0), ("WMT", 100.0)])
def test_C2_other_companies(offline, ticker, price):
    p, r, xlsx, log = _run(offline, ticker, price=price)
    assert any("Share price" in pr for pr in p.problems)          # no Yahoo fixture -> analyst must enter it
    assert r.market.price.source.source == "analyst override"
    assert abs(r.solve.difference) < 0.01


@pytest.mark.parametrize("ticker,item", [("AAPL", "interest"), ("CAVA", "debt")])
def test_C3_missing_data_stops(offline, ticker, item):
    with pytest.raises(MissingDataError) as e:
        pipeline.prepare(ticker, VDATE)
    assert item in str(e.value)


def test_C4_conflicts_do_not_break_output(offline):
    p, r, xlsx, _ = _run(offline, "MSFT")
    wb = openpyxl.load_workbook(xlsx)
    assert "Conflicts" in " ".join(str(c.value) for row in wb["Sources"].iter_rows() for c in row if c.value)


@pytest.mark.parametrize("ticker", ["JPM", "ZZZZQ"])
def test_C5_out_of_scope(offline, ticker):
    with pytest.raises(ScopeError):
        pipeline.prepare(ticker, VDATE)


def test_C5_terminal_growth_above_wacc(offline):
    p = pipeline.prepare("MSFT", VDATE)
    with pytest.raises(SolveError):
        pipeline.run(p, pipeline.Choices(industry=p.industry, terminal_growth=0.20))


def test_C6_googl_and_overrides(offline):
    p, r, xlsx, _ = _run(offline, "GOOGL", price=300.0, terminal_growth=0.03, erp=0.05,
                         ratio_overrides={"capex_pct": 0.12})
    assert r.market.erp.source.source == "analyst override"
    assert r.assumptions.capex_pct.source.source == "analyst override"
    assert any("above the risk-free" in f for f in r.flags) is False   # 3% < Rf 5.01%
    assert abs(r.solve.difference) < 0.01


def test_reproducible(offline):
    """Same saved inputs -> same result (AGENTS.md test layer 4, offline replay)."""
    g = [_run(offline, "MSFT")[1].solve.implied_growth for _ in range(3)]
    assert max(g) - min(g) < 1e-12


def test_cap_years_and_implied_years_msft(offline):
    """Historical ROIC from SEC equity; CAP slider lowers the implied growth when ROIC > WACC; implied years shown."""
    p, r0, _, _ = _run(offline, "MSFT")
    a = r0.assumptions
    assert a.historical_roic is not None and a.historical_roic.value > r0.wacc.wacc
    assert a.cap_years == 0
    assert r0.solve.implied_years_at_hist is not None and r0.solve.implied_years_at_hist > 0
    _, r10, _, _ = _run(offline, "MSFT", cap_years=10)
    assert r10.assumptions.cap_years == 10
    assert r10.solve.implied_growth < r0.solve.implied_growth
    assert abs(r10.solve.difference) < 0.01
