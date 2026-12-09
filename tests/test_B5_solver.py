"""B5 — DCF / reverse solve tests (golden case from the Excel prototype, offline)."""
import dataclasses

import pytest

from rdcf.blocks import assumptions as b3, solver, wacc as b4
from rdcf.models import SolveError
from tests.test_B3_assumptions import make_fund, make_market
from tests.test_B4_wacc import BETA_U, TAX


def _mean(xs):
    return sum(xs) / len(xs)


GOLDEN = dict(
    base_revenue=50000,
    ebit_margin=_mean([10330 / 41300, 11590 / 45450, 12750 / 50000]),
    tax_rate=TAX,
    da_pct=_mean([1650 / 41300, 1820 / 45450, 2000 / 50000]),
    capex_pct=_mean([2480 / 41300, 2730 / 45450, 3000 / 50000]),
    nwc_pct=_mean([4130 / 41300, 4550 / 45450, 5000 / 50000]),
    wacc=0.09150 * (210000 / 225000) + 0.04 * (1 - TAX) * (15000 / 225000),
    terminal_growth=0.025,
)
MARKET_EV = 210000 + 15000 - 15000


@pytest.fixture
def run():
    fund = make_fund()
    a = b3.build(fund)
    w = b4.compute(fund, make_market(beta_u=BETA_U), a.tax_rate.value)
    return a, w, solver.solve(a, w)


def test_golden_solve_growth():
    g, it = solver.solve_growth(MARKET_EV, **GOLDEN)
    r = solver.dcf_ev(g, **GOLDEN)
    assert round(g, 4) == 0.1107 and g == pytest.approx(0.11068, abs=5e-5)
    assert r["pv_tv"] / r["ev"] == pytest.approx(0.7735, abs=5e-4)
    assert r["sum_pv"] == pytest.approx(47576, abs=1)
    assert abs(r["ev"] - MARKET_EV) < 0.01


def test_golden_full_pipeline(run):
    a, w, s = run
    assert w.wacc == pytest.approx(GOLDEN["wacc"], abs=1e-12)
    assert s.market_ev == pytest.approx(MARKET_EV)
    assert s.implied_growth == pytest.approx(0.11068, abs=5e-5)
    assert s.tv_share == pytest.approx(0.7735, abs=5e-4)
    assert abs(s.difference) < 0.01
    assert [r.fiscal_year for r in s.forecast] == [2026, 2027, 2028, 2029, 2030]
    assert any("terminal value" in f for f in s.flags)          # 77% > 75%


def test_forecast_row_identities():
    r = solver.dcf_ev(0.05, **GOLDEN, base_year=2025)
    prev = GOLDEN["base_revenue"]
    for row in r["rows"]:
        assert row.revenue == pytest.approx(prev * 1.05)
        assert row.fcff == pytest.approx(row.nopat + row.da - row.capex - row.delta_nwc)
        assert row.delta_nwc == pytest.approx((row.revenue - prev) * GOLDEN["nwc_pct"])
        prev = row.revenue
    assert r["ev"] == pytest.approx(r["sum_pv"] + r["pv_tv"])


def test_round_trip():
    for target in (150000, 210000, 400000):
        g, _ = solver.solve_growth(target, **GOLDEN)
        assert abs(solver.dcf_ev(g, **GOLDEN)["ev"] - target) < 0.01


def test_wacc_grid_monotonic(run):
    _, w, s = run
    grid = s.wacc_g_grid
    assert len(grid["wacc"]) == 5 and grid["g"] == [0.015, 0.020, 0.025, 0.030, 0.035]
    assert grid["values"][2][2] == pytest.approx(s.implied_growth, abs=1e-6)
    for j in range(5):
        col = [row[j] for row in grid["values"] if row[j] is not None]
        assert col == sorted(col)                    # higher WACC -> higher implied g
    for row in grid["values"]:
        vals = [v for v in row if v is not None]
        assert vals == sorted(vals, reverse=True)    # higher g_T -> lower implied g


def test_grid_none_when_terminal_ge_wacc():
    fund = make_fund()
    a = b3.build(fund)
    w = b4.compute(fund, make_market(beta_u=BETA_U), a.tax_rate.value)
    w = dataclasses.replace(w, wacc=0.04)          # base-2pp = 2.0% -> g_T >= WACC in some cells
    a = dataclasses.replace(a, terminal_growth=dataclasses.replace(a.terminal_growth, value=0.015))
    try:
        s = solver.solve(a, w)
    except SolveError:
        pytest.skip("target unreachable at this WACC")
    row0 = s.wacc_g_grid["values"][0]                # WACC 2.0%
    assert row0[1] is None and row0[2] is None       # g_T 2.0%, 2.5% >= 2.0%


def test_horizon_grid_decreasing(run):
    _, _, s = run
    hg = s.horizon_grid
    assert [h["horizon"] for h in hg] == [5, 7, 10, 15]
    gs = [h["implied_growth"] for h in hg]
    assert all(x is not None for x in gs)
    assert gs == sorted(gs, reverse=True)
    assert hg[0]["implied_growth"] == pytest.approx(s.implied_growth)
    assert hg[0]["final_revenue"] == pytest.approx(s.forecast[-1].revenue)


def test_solve_error_terminal_ge_wacc(run):
    a, w, _ = run
    a2 = dataclasses.replace(a, terminal_growth=dataclasses.replace(a.terminal_growth, value=w.wacc + 0.001))
    with pytest.raises(SolveError, match="below WACC"):
        solver.solve(a2, w)
    with pytest.raises(SolveError):
        solver.dcf_ev(0.05, **dict(GOLDEN, terminal_growth=0.2))


def test_solve_error_unreachable():
    with pytest.raises(SolveError, match="No implied growth"):
        solver.solve_growth(1e12, **GOLDEN)
