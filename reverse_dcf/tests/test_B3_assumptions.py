"""B3 — Assumptions block tests (synthetic Fundamentals, offline).

Normal case: 3y averages match hand-computed means; base revenue = latest FY; horizon H = 10 with
M = 3 high-growth years (config.DEFAULT_HORIZON, config.HIGH_GROWTH_YEARS; B5 growth path).
Missing / failure cases: tax clamp, negative economics, missing line, hist CAGR n/a, overrides.
Historical ROIC (hand-computed): IC = equity + debt − cash − ST inv.; equity FY2022..FY2025 = 60000, 64000,
68000, 72000; debt 15000 = cash 15000, no ST investments → IC = equity. ROIC_y = EBIT_y (1 − t) / avg IC.
Missing equity → None + flag; cap_years > 0 with ROIC n/a → forced to 0 + flag; cap_years outside 0–20 → error.
Metric modes (SPEC "Metric modes, target margin and growth path settings"): net income = EBIT × 0.75, so the
owner-earnings margin = 0.75 × EBIT margin; FCFF margin hand-computed from EBIT (1 − t) + D&A − capex − ΔNWC;
base metric per growth metric; historical growth of G over the window; target margin default / analyst; choice
validation; H ∈ {5, 10}, M, fade; CAP forced 0 outside the EBIT mode; negative-economics and missing-net-income stops.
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
    "net_income": {2022: 6750, 2023: 7747.5, 2024: 8692.5, 2025: 9562.5},   # = EBIT × 0.75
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


# ---------------------------------------------------------------- metric modes (SPEC "Metric modes ...")
W = [2023, 2024, 2025]
REV = BASE["revenue"]


def _fcff(fy, t=T):
    b = BASE
    return b["ebit"][fy] * (1 - t) + b["da"][fy] - b["capex"][fy] - (b["nwc"][fy] - b["nwc"][fy - 1])


FCF_M = _mean([_fcff(y) / REV[y] for y in W])                       # ≈ 17.983%
EBIT_M = _mean([BASE["ebit"][y] / REV[y] for y in W])


def test_current_margins_hand_computed():
    a = assumptions.build(make_fund())
    assert _fcff(2025) == pytest.approx(12750 * (1 - T) + 2000 - 3000 - 450)
    assert a.fcf_margin.value == pytest.approx(FCF_M, rel=1e-12) and a.fcf_margin.value == pytest.approx(0.17983, abs=5e-6)
    assert a.oe_margin.value == pytest.approx(0.75 * EBIT_M, rel=1e-12)
    assert a.fcf_margin.source.source == "derived" and "FCFF / Revenue" in a.fcf_margin.source.description
    assert "net income" in a.oe_margin.source.description.lower()
    assert "maintenance capex assumed = D&A" in a.oe_margin.source.description
    assert set(a.yearly_ratios["fcf_margin"]) == set(W) and set(a.yearly_ratios["oe_margin"]) == set(W)
    # defaults: revenue × EBIT margin, target = current, H 10, M 3
    assert (a.growth_metric, a.profit_metric, a.horizon, a.high_growth_years) == ("revenue", "ebit_margin", 10, 3)
    assert a.target_margin.value == a.ebit_margin.value
    assert a.target_margin.source.source == "derived" and a.target_margin.source.note == "default = current"
    assert a.base_metric is a.base_revenue
    assert a.hist_growth_metric == a.hist_cagr_5y and a.hist_growth_years == 5
    assert a.flags == []


def test_fcf_margin_uses_tax_used():
    a = assumptions.build(make_fund(), overrides={"tax_rate": 0.21})
    assert a.fcf_margin.value == pytest.approx(_mean([_fcff(y, 0.21) / REV[y] for y in W]), rel=1e-12)


@pytest.mark.parametrize("g,base,hist", [
    ("ebit", 12750, (12750 / 10330) ** 0.5 - 1),
    ("fcf", None, None),
    ("oe", 9562.5, (9562.5 / 7747.5) ** 0.5 - 1),
])
def test_base_metric_and_window_growth(g, base, hist):
    a = assumptions.build(make_fund(), growth_metric=g)
    if g == "fcf":
        base, hist = _fcff(2025), (_fcff(2025) / _fcff(2023)) ** 0.5 - 1
        assert a.base_metric.source.source == "derived" and "FCFF FY2025" in a.base_metric.source.description
    assert a.base_metric.value == pytest.approx(base, rel=1e-12)
    assert a.hist_growth_metric == pytest.approx(hist, rel=1e-12) and a.hist_growth_years == 2
    assert a.hist_cagr_5y == pytest.approx((50000 / 30000) ** 0.2 - 1)      # still shown


def test_window_growth_none_when_end_not_positive():
    annual = {k: dict(v) for k, v in BASE.items()}
    annual["net_income"][2023] = -10                                       # first window year ≤ 0
    a = assumptions.build(make_fund(annual), growth_metric="oe")
    assert a.hist_growth_metric is None and a.hist_growth_years is None
    assert any(f.startswith("historical owner earnings (net income) growth n/a") for f in a.flags)


def test_target_margin_analyst():
    a = assumptions.build(make_fund(), target_margin=0.30)
    assert a.target_margin.value == 0.30 and a.target_margin.source.source == "analyst assumption"
    assert any("target EBIT margin set by analyst: 30.00%" in f for f in a.flags)
    b = assumptions.build(make_fund(), profit_metric="fcf_margin", target_margin=0.15)
    assert b.target_margin.value == 0.15 and b.profit_metric == "fcf_margin"
    c = assumptions.build(make_fund(), profit_metric="oe_margin")
    assert c.target_margin.value == c.oe_margin.value


def test_margin_overrides():
    a = assumptions.build(make_fund(), profit_metric="fcf_margin", overrides={"fcf_margin": 0.20, "oe_margin": 0.1})
    assert a.fcf_margin.value == 0.20 and a.fcf_margin.source.source == "analyst override"
    assert a.oe_margin.value == 0.1 and a.target_margin.value == 0.20     # default target = current after override


@pytest.mark.parametrize("kw,msg", [
    (dict(growth_metric="sales"), "Unknown growth metric"),
    (dict(profit_metric="gross_margin"), "Unknown profit metric"),
    (dict(horizon=7), "horizon"),
    (dict(horizon=True), "horizon"),
    (dict(high_growth_years=0), "High-growth years"),
    (dict(high_growth_years=11), "High-growth years"),
    (dict(horizon=5, high_growth_years=6), "High-growth years"),
    (dict(high_growth_years=2.5), "High-growth years"),
    (dict(fade="no"), "Fade"),
    (dict(target_margin=0.0), "must be above 0"),
    (dict(target_margin=-0.05, profit_metric="oe_margin"), "must be above 0"),
    (dict(target_margin=1.5, profit_metric="fcf_margin"), "between -100% and 100%"),
    (dict(target_margin="x"), "must be a number"),
])
def test_invalid_choices(kw, msg):
    with pytest.raises(RdcfError, match=msg):
        assumptions.build(make_fund(), **kw)


def test_growth_path_settings():
    a = assumptions.build(make_fund(), horizon=5)
    assert (a.horizon, a.high_growth_years) == (5, 3)
    a = assumptions.build(make_fund(), fade=False)
    assert (a.horizon, a.high_growth_years) == (10, 10)                    # fade off -> M = H
    a = assumptions.build(make_fund(), horizon=5, fade=False, high_growth_years=99)   # M ignored when fade off
    assert (a.horizon, a.high_growth_years) == (5, 5)
    a = assumptions.build(make_fund(), high_growth_years=10)
    assert a.high_growth_years == 10


def test_cap_forced_zero_outside_ebit_mode():
    for p in ("fcf_margin", "oe_margin"):
        a = assumptions.build(make_fund(), profit_metric=p, cap_years=10)
        assert a.cap_years == 0
        assert any(f.startswith("Competitive advantage period set to 0 years (requested 10): it applies only to "
                                "the EBIT-margin mode") for f in a.flags)
    assert assumptions.build(make_fund(), growth_metric="fcf", cap_years=10).cap_years == 10   # P = EBIT margin


@pytest.mark.parametrize("kw", [dict(profit_metric="oe_margin"), dict(growth_metric="oe"),
                                dict(growth_metric="oe", profit_metric="fcf_margin")])
def test_missing_net_income_stops_in_oe_mode(kw):
    annual = {k: dict(v) for k, v in BASE.items()}
    del annual["net_income"][2024]
    with pytest.raises(MissingDataError, match="net income") as ei:
        assumptions.build(make_fund(annual), **kw)
    assert ei.value.item == "net income" and ei.value.fiscal_year == 2024
    assert "us-gaap:NetIncomeLoss" in ei.value.tried_concepts


def test_missing_net_income_not_needed_is_not_a_stop():
    annual = {k: dict(v) for k, v in BASE.items() if k != "net_income"}
    a = assumptions.build(make_fund(annual), profit_metric="fcf_margin", growth_metric="ebit")
    assert a.oe_margin is None and "oe_margin" not in a.yearly_ratios
    assert not any("net income" in f for f in a.flags)


@pytest.mark.parametrize("item,fy,value,g", [("net_income", 2025, -100, "oe"), ("ebit", 2025, -50, "ebit")])
def test_base_metric_not_positive_refused(item, fy, value, g):
    annual = {k: dict(v) for k, v in BASE.items()}
    annual[item][fy] = value
    if item == "ebit":
        annual["ebit"].update({2023: 30000, 2024: 30000})          # keep the mean EBIT margin positive
    with pytest.raises(NegativeEconomicsError, match="growth in % is undefined — choose Revenue as the growth metric"):
        assumptions.build(make_fund(annual), growth_metric=g, profit_metric="fcf_margin")


def test_base_fcff_not_positive_refused_for_fcf_growth():
    annual = {k: dict(v) for k, v in BASE.items()}
    annual["nwc"][2025] = 20000                                        # ΔNWC 15450 -> FCFF FY2025 < 0
    with pytest.raises(NegativeEconomicsError, match="base FCFF ≤ 0"):
        assumptions.build(make_fund(annual), growth_metric="fcf")


def test_fcf_and_oe_mode_negative_checks():
    annual = {k: dict(v) for k, v in BASE.items()}
    annual["capex"].update({2023: 15000, 2024: 16000, 2025: 18000})   # FCFF margin < 0
    with pytest.raises(NegativeEconomicsError, match="both not positive"):
        assumptions.build(make_fund(annual), profit_metric="fcf_margin")
    a = assumptions.build(make_fund(annual), profit_metric="fcf_margin", target_margin=0.10)   # positive target ok
    assert a.fcf_margin.value < 0 and a.target_margin.value == 0.10
    # growth of FCFF needs a positive FCFF margin along the path (revenue = FCFF / margin)
    with pytest.raises(NegativeEconomicsError):
        assumptions.build(make_fund(annual), profit_metric="fcf_margin", target_margin=0.10, growth_metric="fcf")
    # EBIT mode keeps the previous checks and ignores the FCFF margin
    annual2 = {k: dict(v) for k, v in BASE.items()}
    annual2["net_income"].update({2023: -9000, 2024: -9000, 2025: -9000})
    with pytest.raises(NegativeEconomicsError, match="both not positive"):
        assumptions.build(make_fund(annual2), profit_metric="oe_margin")
    assert assumptions.build(make_fund(annual2)).oe_margin.value < 0     # computed, not used: no stop


# ---------------- quarterly basis (SPEC "Quarterly basis"), KO / MSFT / WMT fixtures ----------------
# KO 8 flow quarters 2024-12-31..2026-10-02 (hand-copied from the 10-Q/10-K facts; Q4s = FY − 9M YTD):
KO_Q = {
    "revenue": [11544, 11129, 12535, 12455, 11822, 12472, 13380, 13380],
    "ebit":    [2709, 3659, 4280, 3982, 1841, 4359, 4672, 4465],
    "pretax":  [2806, 4057, 4796, 4183, 2962, 4611, 5475, 4833],
    "tax":     [593, 722, 993, 500, 646, 645, 1037, 777],
    "da":      [276, 267, 279, 268, 236, 264, 266, 253],
    "capex":   [803, 309, 442, 479, 882, 266, 418, 379],
    "net_income": [2195, 3330, 3810, 3696, 2271, 3924, 4425, 4009],
}
KO_NWC = [-11774, -9953, -4418, -3452, -5214, -736, 1672, 641, 355]      # 9 quarter ends from 2024-09-27


def _q_fund(t):
    from tests.test_B2_quarterly import _extract
    return _extract(t)


def test_quarterly_ratios_are_ratios_of_8q_sums_ko():
    fund = _q_fund("KO")
    assert fund.basis == "quarterly"
    a = assumptions.build(fund)
    S = {k: sum(v) for k, v in KO_Q.items()}
    assert a.basis == "quarterly" and a.base_period_end == "2026-10-02" and a.base_year == 2026
    assert a.base_revenue.value == pytest.approx(12472 + 13380 + 13380 + 11822)            # TTM = 51,054
    assert a.ebit_margin.value == pytest.approx(S["ebit"] / S["revenue"])
    t = S["tax"] / S["pretax"]
    assert a.tax_rate.value == pytest.approx(t)
    assert a.da_pct.value == pytest.approx(S["da"] / S["revenue"])
    assert a.capex_pct.value == pytest.approx(S["capex"] / S["revenue"])
    assert a.nwc_pct.value == pytest.approx(_mean(KO_NWC[1:]) / (S["revenue"] / 2))
    fcff = [KO_Q["ebit"][i] * (1 - t) + KO_Q["da"][i] - KO_Q["capex"][i] - (KO_NWC[i + 1] - KO_NWC[i])
            for i in range(8)]
    assert a.fcf_margin.value == pytest.approx(sum(fcff) / S["revenue"])
    assert a.oe_margin.value == pytest.approx(S["net_income"] / S["revenue"])
    assert "8-quarter sum ratio (8 quarters 2024-12-31..2026-10-02)" in a.ebit_margin.source.description
    # TTM actual FCFF reported for reference in the FCF-margin SourceRef note
    assert f"{sum(fcff[-4:]):,.1f}" in a.fcf_margin.source.note
    # per-quarter display ratios next to the annual ones
    assert a.yearly_ratios["q_ebit_margin"]["2026-10-02"] == pytest.approx(4465 / 13380)
    assert a.yearly_ratios["q_nwc_pct"]["2026-10-02"] == pytest.approx(355 / (4 * 13380))
    assert set(a.yearly_ratios["ebit_margin"]) == {2023, 2024, 2025}                       # annual kept
    assert any(f.startswith("Quarterly basis: base = TTM to 2026-10-02") for f in a.flags)
    # historical 5y CAGR stays on the annual 10-K revenue (FY2025 47,941), not on the TTM
    assert a.hist_cagr_5y == pytest.approx((47941.0 / fund.revenue_5y_ago.value) ** 0.2 - 1)


def test_quarterly_base_metrics_ko():
    fund = _q_fund("KO")
    ttm_rev = 51054.0
    assert assumptions.build(fund, growth_metric="ebit").base_metric.value == pytest.approx(4359 + 4672 + 4465 + 1841)
    assert assumptions.build(fund, growth_metric="oe").base_metric.value == pytest.approx(3924 + 4425 + 4009 + 2271)
    a = assumptions.build(fund, growth_metric="fcf")
    assert a.base_metric.value == pytest.approx(a.fcf_margin.value * ttm_rev)               # normalized
    assert "TTM actual FCFF" in a.base_metric.source.note
    assert any(f.startswith("Base FCFF normalized") and "TTM actual FCFF" in f for f in a.flags)
    # an analyst override of the FCF margin does not change the normalized base (computed 8Q margin)
    b = assumptions.build(fund, growth_metric="fcf", overrides={"fcf_margin": 0.20})
    assert b.fcf_margin.value == 0.20 and b.base_metric.value == pytest.approx(a.base_metric.value)


@pytest.mark.parametrize("t", ["MSFT", "KO", "WMT"])
def test_quarterly_normalized_vs_ttm_actual_fcff(t):
    """Normalized FCFF base (8Q margin × TTM revenue) and TTM actual FCFF are both computed and reported."""
    a = assumptions.build(_q_fund(t), growth_metric="fcf")
    fund = _q_fund(t)
    tax = a.tax_rate.value
    qs = fund.quarters
    actual = sum(assumptions.fcff_quarter(fund, q, p, tax) for p, q in zip(qs[-5:-1], qs[-4:]))
    assert a.base_metric.value == pytest.approx(a.fcf_margin.value * fund.ttm["revenue"].value)
    assert f"{actual:,.1f}" in a.base_metric.source.note
    assert a.base_metric.value > 0 and actual > 0


def test_annual_fallback_flag_is_propagated():
    fund = make_fund()
    fund.notes.append("Quarterly data unavailable (capex for the quarter ending X ...): 3-year annual data used")
    a = assumptions.build(fund)
    assert a.basis == "annual" and a.base_year == 2025
    assert any(f.startswith("Quarterly data unavailable") for f in a.flags)


def test_annual_basis_fields_default():
    a = assumptions.build(make_fund())
    assert a.basis == "annual" and a.base_period_end == ""          # synthetic SourceRef has no period end
    assert not any(k.startswith("q_") for k in a.yearly_ratios)
