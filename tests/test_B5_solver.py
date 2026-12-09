"""B5 — DCF / reverse solve tests (golden case from the Excel prototype, offline).

Golden inputs (prototype): base revenue 50000 $mm (FY2025); 3y averages FY2023–FY2025 of EBIT margin,
D&A %, capex %, NWC % (see GOLDEN); tax 17.67%; WACC 8.76% (Ke 9.15%, Kd 4% pre-tax, E 210000, D 15000);
g_T 2.5%; market EV 210000 $mm; horizon 5.
Terminal value (Damodaran, user decision 2026-12-09): TV = NOPAT_{H+1} × (1 − g_T/ROIC_T) / (WACC − g_T),
ROIC_T = WACC by default (TV = NOPAT_{H+1} / WACC).
Golden outputs (default ROIC = WACC): implied g 14.587%, TV share 75.45%, sum PV FCFF 51551 $mm.
  (previous rule TV = FCFF_H(1+g_T)/(WACC−g_T): g 11.068%, TV share 77.35%, sum PV 47576.)
With analyst ROIC_T = 20%: implied g 10.647%, TV share 77.56%, sum PV 47121 $mm.
"""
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
    assert round(g, 4) == 0.1459 and g == pytest.approx(0.14587, abs=5e-5)
    assert r["pv_tv"] / r["ev"] == pytest.approx(0.7545, abs=5e-4)
    assert r["sum_pv"] == pytest.approx(47576 + 3975, abs=1)       # 51551
    assert abs(r["ev"] - MARKET_EV) < 0.01


def test_golden_full_pipeline(run):
    a, w, s = run
    assert w.wacc == pytest.approx(GOLDEN["wacc"], abs=1e-12)
    assert s.market_ev == pytest.approx(MARKET_EV)
    assert s.implied_growth == pytest.approx(0.14587, abs=5e-5)
    assert s.tv_share == pytest.approx(0.7545, abs=5e-4)
    assert abs(s.difference) < 0.01
    assert [r.fiscal_year for r in s.forecast] == [2026, 2027, 2028, 2029, 2030]
    assert any("terminal value" in f for f in s.flags)          # 75.5% > 75%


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


def test_default_roic_tv_is_nopat_over_wacc():
    for g in (-0.05, 0.03, 0.12):
        r = solver.dcf_ev(g, **GOLDEN)
        nopat_t = r["rows"][-1].nopat * (1 + GOLDEN["terminal_growth"])
        assert r["nopat_terminal"] == pytest.approx(nopat_t, rel=1e-14)
        assert r["reinvestment_rate"] == pytest.approx(GOLDEN["terminal_growth"] / GOLDEN["wacc"], rel=1e-14)
        assert r["tv"] == pytest.approx(nopat_t / GOLDEN["wacc"], rel=1e-12)
        assert r == solver.dcf_ev(g, **GOLDEN, terminal_roic=GOLDEN["wacc"])   # None == explicit WACC


def test_analyst_roic_raises_tv_and_lowers_implied_g(run):
    a, w, s = run
    base = solver.dcf_ev(0.05, **GOLDEN)
    hi = solver.dcf_ev(0.05, **GOLDEN, terminal_roic=0.20)
    assert hi["tv"] > base["tv"] and hi["reinvestment_rate"] == pytest.approx(0.125)
    g, _ = solver.solve_growth(MARKET_EV, **GOLDEN, terminal_roic=0.20)
    assert g == pytest.approx(0.10647, abs=5e-5)
    a2 = b3.build(make_fund(), terminal_roic=0.20)
    assert a2.terminal_roic.value == 0.20 and a2.terminal_roic.source.source == "analyst assumption"
    s2 = solver.solve(a2, w)
    assert s2.implied_growth == pytest.approx(g, abs=1e-9)
    assert s2.implied_growth < s.implied_growth
    assert s2.tv_share == pytest.approx(0.7756, abs=5e-4)
    assert abs(s2.difference) < 0.01
    # grids use the analyst ROIC in every cell; base cell = main solve
    assert s2.wacc_g_grid["values"][2][2] == pytest.approx(s2.implied_growth, abs=1e-6)
    assert s2.horizon_grid[0]["implied_growth"] == pytest.approx(s2.implied_growth)


def test_grid_default_roic_follows_cell_wacc(run):
    a, w, s = run
    for i, wv in enumerate(s.wacc_g_grid["wacc"]):
        for j, gt in enumerate(s.wacc_g_grid["g"]):
            v = s.wacc_g_grid["values"][i][j]
            if v is None:
                continue
            kw = dict(GOLDEN, wacc=wv, terminal_growth=gt)
            assert solver.dcf_ev(v, **kw)["ev"] == pytest.approx(MARKET_EV, abs=0.01)   # ROIC_T = this WACC


def test_roic_not_above_terminal_growth_errors(run):
    a, w, _ = run
    for roic in (0.025, 0.02):
        with pytest.raises(SolveError, match="ROIC"):
            solver.dcf_ev(0.05, **GOLDEN, terminal_roic=roic)
        a2 = dataclasses.replace(a, terminal_roic=b3.build(make_fund(), terminal_roic=roic).terminal_roic)
        with pytest.raises(SolveError, match="Terminal ROIC .* not above terminal growth"):
            solver.solve(a2, w)
