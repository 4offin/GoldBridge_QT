"""B3 — Assumptions block tests (synthetic Fundamentals, offline).

Normal case: 3y averages match hand-computed means; base revenue = latest FY.
Missing / failure cases: tax clamp, negative economics, missing line, hist CAGR n/a, overrides.
Also provides make_fund() used by the B4/B5 tests.
"""
from datetime import date

import pytest

from rdcf.blocks import assumptions
from rdcf.models import (
    CompanyInfo, DataPoint, Fundamentals, MarketInputs, MissingDataError, NegativeEconomicsError,
    RdcfError, SourceRef,
)

YEARS = [2022, 2023, 2024, 2025]
BASE = {
    "revenue": {2022: 38000, 2023: 41300, 2024: 45450, 2025: 50000},
    "ebit":    {2022: 9000, 2023: 10330, 2024: 11590, 2025: 12750},
    "pretax":  {2022: 9000, 2023: 10000, 2024: 10000, 2025: 10000},
    "tax":     {2022: 1600, 2023: 1800, 2024: 1700, 2025: 1800},
    "da":      {2022: 1500, 2023: 1650, 2024: 1820, 2025: 2000},
    "capex":   {2022: 2300, 2023: 2480, 2024: 2730, 2025: 3000},
    "nwc":     {2022: 3800, 2023: 4130, 2024: 4550, 2025: 5000},
    "debt":    {2022: 15000, 2023: 15000, 2024: 15000, 2025: 15000},
    "interest": {2022: 600, 2023: 600, 2024: 600, 2025: 600},
}
LATEST = {"debt": 15000, "cash": 15000, "st_investments": 0, "diluted_shares": 1000}


def _dp(name, value, fy=None, unit="$mm"):
    return DataPoint(name=name, value=value, unit=unit, source=SourceRef(source="test", description=name), fiscal_year=fy)


def make_fund(annual=None, latest=None, rev5=30000.0, years=YEARS):
    annual = {k: dict(v) for k, v in (annual or BASE).items()}
    latest = dict(LATEST if latest is None else latest)
    return Fundamentals(
        company=CompanyInfo(ticker="TEST", cik=1, name="Test Co", sic="3570", sic_description="x", fiscal_year_end="1231"),
        fiscal_years=list(years),
        annual={k: {fy: _dp(k, v, fy) for fy, v in s.items()} for k, s in annual.items()},
        latest={k: _dp(k, v) for k, v in latest.items()},
        revenue_5y_ago=None if rev5 is None else _dp("revenue", rev5, 2020),
    )


def make_market(beta_u=1.0, firms=50, rf=0.042, erp=0.045, price=210.0):
    return MarketInputs(
        valuation_date=date(2026, 1, 15), price=_dp("price", price, unit="$"),
        rf=_dp("rf", rf, unit="rate"), erp=_dp("erp", erp, unit="rate"), industry="Test industry",
        unlevered_beta=_dp("beta_u", beta_u, unit="x"), industry_firms=firms,
    )


def _mean(xs):
    return sum(xs) / len(xs)


def test_averages_normal_case():
    a = assumptions.build(make_fund())
    assert a.base_year == 2025 and a.base_revenue.value == 50000
    assert a.ebit_margin.value == pytest.approx(_mean([10330 / 41300, 11590 / 45450, 12750 / 50000]))
    assert a.tax_rate.value == pytest.approx(_mean([.18, .17, .18]))
    assert a.da_pct.value == pytest.approx(_mean([1650 / 41300, 1820 / 45450, 2000 / 50000]))
    assert a.capex_pct.value == pytest.approx(_mean([2480 / 41300, 2730 / 45450, 3000 / 50000]))
    assert a.nwc_pct.value == pytest.approx(_mean([4130 / 41300, 4550 / 45450, 5000 / 50000]))
    assert a.ebit_margin.source.source == "derived"
    assert "FY2023–FY2025" in a.ebit_margin.source.description
    assert set(a.yearly_ratios["ebit_margin"]) == {2023, 2024, 2025}   # extra FY2022 not in averages
    assert a.terminal_growth.value == 0.025 and a.horizon == 5
    assert a.hist_cagr_5y == pytest.approx((50000 / 30000) ** 0.2 - 1)
    assert a.flags == []


@pytest.mark.parametrize("taxes,label", [({2023: 4000, 2024: 4000, 2025: 4000}, "0.40"),
                                         ({2023: -500, 2024: -500, 2025: -500}, "negative")])
def test_tax_clamp(taxes, label):
    annual = {k: dict(v) for k, v in BASE.items()}
    annual["tax"].update(taxes)
    a = assumptions.build(make_fund(annual))
    assert a.tax_rate.value == 0.25
    assert any("tax rate out of range" in f for f in a.flags)


def test_negative_margin_refused():
    annual = {k: dict(v) for k, v in BASE.items()}
    annual["ebit"].update({2023: -100, 2024: -200, 2025: -300})
    with pytest.raises(NegativeEconomicsError):
        assumptions.build(make_fund(annual))


def test_negative_base_fcff_refused():
    annual = {k: dict(v) for k, v in BASE.items()}
    annual["capex"].update({2023: 15000, 2024: 16000, 2025: 18000})   # capex >> NOPAT + DA
    with pytest.raises(NegativeEconomicsError, match="FCFF"):
        assumptions.build(make_fund(annual))


def test_overrides_recorded():
    a = assumptions.build(make_fund(), overrides={"ebit_margin": 0.30, "tax_rate": 0.21})
    assert a.ebit_margin.value == 0.30 and a.ebit_margin.source.source == "analyst override"
    assert a.tax_rate.value == 0.21 and a.tax_rate.source.source == "analyst override"
    assert a.da_pct.source.source == "derived"
    with pytest.raises(RdcfError):
        assumptions.build(make_fund(), overrides={"wacc": 0.1})


def test_hist_cagr_missing():
    a = assumptions.build(make_fund(rev5=None))
    assert a.hist_cagr_5y is None
    assert "5-year historical growth not available" in a.flags


def test_missing_line_stops():
    annual = {k: dict(v) for k, v in BASE.items()}
    del annual["da"][2024]
    with pytest.raises(MissingDataError):
        assumptions.build(make_fund(annual))


def test_terminal_roic_input():
    a = assumptions.build(make_fund())
    assert a.terminal_roic is None                       # None = WACC (applied in B5)
    a = assumptions.build(make_fund(), terminal_roic=0.15)
    dp = a.terminal_roic
    assert dp.name == "terminal_roic" and dp.value == 0.15 and dp.unit == "rate"
    assert dp.source.source == "analyst assumption"
    assert dp.source.description == "Return on new capital in terminal period"
    for bad in (0.0, -0.1, 1.0, 1.5):
        with pytest.raises(RdcfError, match="Terminal ROIC"):
            assumptions.build(make_fund(), terminal_roic=bad)
