"""B3 — Assumptions block tests (synthetic Fundamentals, offline).

Normal case: 3y averages match hand-computed means; base revenue = latest FY; horizon H = 10 with
M = 3 high-growth years (config.DEFAULT_HORIZON, config.HIGH_GROWTH_YEARS; B5 growth path).
Missing / failure cases: tax clamp, negative economics, missing line, hist CAGR n/a, overrides.
Historical ROIC (hand-computed): IC = equity + debt − cash − ST inv.; equity FY2022..FY2025 = 60000, 64000,
68000, 72000; debt 15000 = cash 15000, no ST investments → IC = equity. ROIC_y = EBIT_y (1 − t) / avg IC.
Missing equity → None + flag; cap_years > 0 with ROIC n/a → forced to 0 + flag; cap_years outside 0–20 → error.
Also provides make_fund() used by the B4/B5 tests.
"""
from datetime import date

import pytest

from rdcf import config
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
    "equity":  {2022: 60000, 2023: 64000, 2024: 68000, 2025: 72000},
    "cash":    {2022: 15000, 2023: 15000, 2024: 15000, 2025: 15000},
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
    assert a.terminal_growth.value == 0.025 and a.horizon == 10 and a.high_growth_years == 3
    assert (a.horizon, a.high_growth_years) == (config.DEFAULT_HORIZON, config.HIGH_GROWTH_YEARS)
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


T = (0.18 + 0.17 + 0.18) / 3
HIST_ROIC = ((10330 * (1 - T) / 62000) + (11590 * (1 - T) / 66000) + (12750 * (1 - T) / 70000)) / 3   # ≈ 14.391%


def test_historical_roic_hand_computed():
    a = assumptions.build(make_fund())
    assert a.historical_roic is not None
    assert a.historical_roic.value == pytest.approx(HIST_ROIC, rel=1e-12)
    assert a.historical_roic.value == pytest.approx(0.14391, abs=5e-5)
    assert a.historical_roic.name == "historical_roic" and a.historical_roic.unit == "rate"
    assert a.historical_roic.source.source == "derived"
    assert "FY2023–FY2025" in a.historical_roic.source.description
    assert "equity + debt − cash − ST investments" in a.historical_roic.source.description
    assert a.yearly_ratios["roic"] == pytest.approx({2023: 10330 * (1 - T) / 62000, 2024: 11590 * (1 - T) / 66000,
                                                     2025: 12750 * (1 - T) / 70000}, rel=1e-12)
    assert a.cap_years == 0 and a.flags == []


def test_historical_roic_st_investments_and_tax_override():
    annual = {k: dict(v) for k, v in BASE.items()}
    annual["st_investments"] = {2024: 2000}            # other years not reported -> 0
    a = assumptions.build(make_fund(annual), overrides={"tax_rate": 0.21})
    # IC: 2022 60000, 2023 64000, 2024 68000 - 2000 = 66000, 2025 72000; NOPAT uses the overridden 21%
    exp = [10330 * 0.79 / 62000, 11590 * 0.79 / 65000, 12750 * 0.79 / 69000]
    assert a.historical_roic.value == pytest.approx(_mean(exp), rel=1e-12)


def test_historical_roic_uses_clamped_tax():
    annual = {k: dict(v) for k, v in BASE.items()}
    annual["tax"].update({2023: 4000, 2024: 4000, 2025: 4000})
    a = assumptions.build(make_fund(annual))
    exp = [10330 * 0.75 / 62000, 11590 * 0.75 / 66000, 12750 * 0.75 / 70000]
    assert a.historical_roic.value == pytest.approx(_mean(exp), rel=1e-12)


@pytest.mark.parametrize("drop,reason", [(("equity", 2022), "equity FY2022 not reported"),
                                          (("equity", 2024), "equity FY2024 not reported"),
                                          (("cash", 2023), "cash FY2023 not reported")])
def test_historical_roic_missing_input_is_na_not_stop(drop, reason):
    annual = {k: dict(v) for k, v in BASE.items()}
    del annual[drop[0]][drop[1]]
    a = assumptions.build(make_fund(annual))
    assert a.historical_roic is None and "roic" not in a.yearly_ratios
    assert f"Historical ROIC n/a ({reason}): competitive-advantage period not available" in a.flags


def test_historical_roic_negative_ic_is_na():
    annual = {k: dict(v) for k, v in BASE.items()}
    annual["equity"] = {2022: -30000, 2023: -30000, 2024: -30000, 2025: -30000}   # buyback-heavy: IC < 0
    a = assumptions.build(make_fund(annual), cap_years=5)
    assert a.historical_roic is None and a.cap_years == 0
    assert any(f.startswith("Historical ROIC n/a (average invested capital FY2023") for f in a.flags)


def test_cap_years_stored_and_validated():
    assert assumptions.build(make_fund(), cap_years=10).cap_years == 10
    assert assumptions.build(make_fund(), cap_years=20).cap_years == 20
    for bad in (-1, 21, 2.5, True, "5"):
        with pytest.raises(RdcfError, match="Competitive advantage period"):
            assumptions.build(make_fund(), cap_years=bad)


def test_cap_forced_to_zero_when_roic_na():
    annual = {k: dict(v) for k, v in BASE.items()}
    del annual["equity"]
    a = assumptions.build(make_fund(annual), cap_years=5)
    assert a.historical_roic is None and a.cap_years == 0
    assert "Competitive advantage period set to 0 years (requested 5): historical ROIC n/a" in a.flags


def test_cap_forced_to_zero_when_roic_not_positive():
    annual = {k: dict(v) for k, v in BASE.items()}
    annual["ebit"].update({2023: 20000, 2024: -9000, 2025: -9000})    # mean margin still > 0 (10.6%)
    annual["equity"] = {2022: 100000, 2023: 100000, 2024: 1000, 2025: 1000}
    a = assumptions.build(make_fund(annual), cap_years=5)
    assert a.historical_roic is not None and a.historical_roic.value < 0      # shown, but not used
    assert a.cap_years == 0
    assert any(f.startswith("Competitive advantage period set to 0 years (requested 5): historical ROIC -") for f in a.flags)
