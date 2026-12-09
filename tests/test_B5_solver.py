"""B5 — DCF / reverse solve tests (golden case from the Excel prototype, offline).

Golden inputs (prototype): base revenue 50000 $mm (FY2025); 3y averages FY2023–FY2025 of EBIT margin,
D&A %, capex %, NWC % (see GOLDEN); tax 17.67%; WACC 8.76% (Ke 9.15%, Kd 4% pre-tax, E 210000, D 15000);
g_T 2.5%; market EV 210000 $mm; horizon 5.
Terminal value (McKinsey continuing value, user decision): NOPAT_{H+1} = NOPAT_H (1 + g_T); K = g_T / ROIC;
CV = NOPAT_{H+1}/WACC + K × NOPAT_{H+1} × N × (ROIC − WACC) / (WACC (1 + WACC)), N = CAP years, ROIC = historical.
Golden outputs, CAP 0 (TV = NOPAT_{H+1}/WACC, identical to the former default ROIC = WACC):
  implied g 14.587%, TV share 75.45%, sum PV FCFF 51551 $mm.
Historical ROIC of the prototype fundamentals (B3): 14.391%.
CAP 10 (ROIC 14.391%): implied g 12.904%, TV share 76.38%, sum PV 49612 $mm, CAP term 20142 $mm.
CAP 10 with ROIC 30%: implied g 11.648%; CAP 10 with ROIC 5% (< WACC): implied g 18.325%.
Implied years at the historical CAGR 10.76% (CAP 0): 7.31 years (EV(7) = 206004, EV(8) = 218894, market 210000).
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


def test_cap0_tv_is_nopat_over_wacc_exactly():
    for g in (-0.05, 0.03, 0.12):
        r = solver.dcf_ev(g, **GOLDEN)
        nopat_t = r["rows"][-1].nopat * (1 + GOLDEN["terminal_growth"])
        assert r["nopat_terminal"] == pytest.approx(nopat_t, rel=1e-14)
        assert r["tv"] == nopat_t / GOLDEN["wacc"] and r["cap_value"] == 0.0
        assert r == solver.dcf_ev(g, **GOLDEN, cap_years=0, historical_roic=0.30)   # N = 0 -> ROIC irrelevant
        assert r == solver.dcf_ev(g, **GOLDEN, cap_years=10, historical_roic=None)  # ROIC n/a -> no CAP term
        assert r == solver.dcf_ev(g, **GOLDEN, cap_years=10, historical_roic=-0.05) # ROIC <= 0 -> n/a


def test_mckinsey_cv_formula():
    r = solver.dcf_ev(0.05, **GOLDEN, cap_years=10, historical_roic=0.30)
    w, gt, nt = GOLDEN["wacc"], GOLDEN["terminal_growth"], r["nopat_terminal"]
    k = gt / 0.30
    cap = k * nt * 10 * (0.30 - w) / (w * (1 + w))
    assert r["investment_rate"] == pytest.approx(k)
    assert r["cap_value"] == pytest.approx(cap, rel=1e-12)
    assert r["tv"] == pytest.approx(nt / w + cap, rel=1e-12)
    assert r["pv_tv"] == pytest.approx(r["tv"] * r["rows"][-1].discount_factor, rel=1e-12)


def test_golden_cap0_equals_previous_default(run):
    a, w, s = run
    assert a.cap_years == 0 and a.historical_roic.value == pytest.approx(0.14391, abs=5e-5)
    assert s.implied_growth == pytest.approx(0.14587, abs=5e-5)          # previous ROIC = WACC golden
    assert s.cap_value == 0.0
    assert s.nopat_terminal == pytest.approx(s.forecast[-1].nopat * 1.025, rel=1e-12)
    assert s.terminal_value == pytest.approx(s.nopat_terminal / w.wacc, rel=1e-12)


def test_cap10_with_high_roic_raises_tv_and_lowers_implied_g(run):
    a, w, s = run
    base = solver.dcf_ev(0.05, **GOLDEN)
    hi = solver.dcf_ev(0.05, **GOLDEN, cap_years=10, historical_roic=0.30)
    assert hi["tv"] > base["tv"] and hi["cap_value"] > 0
    g30, _ = solver.solve_growth(MARKET_EV, **GOLDEN, cap_years=10, historical_roic=0.30)
    assert g30 == pytest.approx(0.11648, abs=5e-5) and g30 < s.implied_growth
    # through B3/B5 with the historical ROIC (14.39% > WACC 8.76%)
    a10 = b3.build(make_fund(), cap_years=10)
    s10 = solver.solve(a10, w)
    assert s10.implied_growth == pytest.approx(0.12904, abs=5e-5) and s10.implied_growth < s.implied_growth
    assert s10.tv_share == pytest.approx(0.7638, abs=5e-4)
    assert s10.cap_value == pytest.approx(20142, abs=1)
    assert abs(s10.difference) < 0.01
    assert s10.terminal_value == pytest.approx(s10.nopat_terminal / w.wacc + s10.cap_value, rel=1e-12)
    # grids keep CAP 10 and the fixed historical ROIC; base cells = main solve
    assert s10.wacc_g_grid["values"][2][2] == pytest.approx(s10.implied_growth, abs=1e-6)
    assert s10.horizon_grid[0]["implied_growth"] == pytest.approx(s10.implied_growth)


def test_cap_with_roic_below_wacc_lowers_tv():
    base = solver.dcf_ev(0.05, **GOLDEN)
    lo = solver.dcf_ev(0.05, **GOLDEN, cap_years=10, historical_roic=0.05)
    assert lo["tv"] < base["tv"] and lo["cap_value"] < 0
    g, _ = solver.solve_growth(MARKET_EV, **GOLDEN, cap_years=10, historical_roic=0.05)
    assert g == pytest.approx(0.18325, abs=5e-5)


def test_roic_none_cap5_forced_to_zero(run):
    _, w, s = run
    fund = make_fund()
    del fund.annual["equity"]
    a = b3.build(fund, cap_years=5)
    assert a.cap_years == 0 and a.historical_roic is None
    assert any("Competitive advantage period set to 0 years" in f for f in a.flags)
    s2 = solver.solve(a, w)
    assert s2.implied_growth == pytest.approx(s.implied_growth, abs=1e-9) and s2.cap_value == 0.0


def test_grid_cap_uses_fixed_roic_and_cell_wacc():
    fund = make_fund()
    a = b3.build(fund, cap_years=10)
    w = b4.compute(fund, make_market(beta_u=BETA_U), a.tax_rate.value)
    s = solver.solve(a, w)
    roic = a.historical_roic.value
    for i, wv in enumerate(s.wacc_g_grid["wacc"]):
        for j, gt in enumerate(s.wacc_g_grid["g"]):
            v = s.wacc_g_grid["values"][i][j]
            if v is None:
                continue
            kw = dict(GOLDEN, wacc=wv, terminal_growth=gt, cap_years=10, historical_roic=roic)
            assert solver.dcf_ev(v, **kw)["ev"] == pytest.approx(MARKET_EV, abs=0.01)


# ---------------------------------------------------------------- implied years at historical growth
HIST = (50000 / 30000) ** 0.2 - 1


def test_implied_years_computable(run):
    _, _, s = run
    n = s.implied_years_at_hist
    assert n == pytest.approx(7.31, abs=0.01)
    assert "7.3 years" in s.implied_years_note and "10.8%" in s.implied_years_note
    lo, hi = int(n), int(n) + 1
    ev_lo = solver.dcf_ev(HIST, **dict(GOLDEN, horizon=lo))["ev"]
    ev_hi = solver.dcf_ev(HIST, **dict(GOLDEN, horizon=hi))["ev"]
    assert ev_lo < MARKET_EV <= ev_hi
    ev_interp = ev_lo + (n - lo) * (ev_hi - ev_lo)
    assert ev_interp == pytest.approx(MARKET_EV, rel=0.005)
    assert ev_hi / ev_lo - 1 < 0.07                       # adjacent integer horizons are close: interpolation is fine
    # target exactly EV(4) -> 4 years
    ev4 = solver.dcf_ev(HIST, **dict(GOLDEN, horizon=4))["ev"]
    assert solver.implied_years(ev4, HIST, **GOLDEN)[0] == pytest.approx(4.0, abs=1e-9)
    # n = 0: CV on NOPAT_0 (1 + g_T), no explicit years
    nopat0 = GOLDEN["base_revenue"] * GOLDEN["ebit_margin"] * (1 - GOLDEN["tax_rate"])
    ev0 = solver.dcf_ev(HIST, **dict(GOLDEN, horizon=0))
    assert ev0["ev"] == pytest.approx(nopat0 * 1.025 / GOLDEN["wacc"], rel=1e-12) and ev0["rows"] == []


def test_implied_years_cap_lowers_years():
    a10 = b3.build(make_fund(), cap_years=10)
    fund = make_fund()
    w = b4.compute(fund, make_market(beta_u=BETA_U), a10.tax_rate.value)
    s10 = solver.solve(a10, w)
    assert s10.implied_years_at_hist == pytest.approx(6.34, abs=0.01)


def test_implied_years_price_covered_without_growth():
    assert solver.implied_years(100000, HIST, **GOLDEN) == (0.0, "price covered without growth")


def test_implied_years_beyond_60():
    assert solver.implied_years(1e8, 0.01, **GOLDEN) == (None, "> 60 years")
    assert solver.implied_years(MARKET_EV, -0.05, **GOLDEN) == (None, "> 60 years")   # shrinking: never reached


def test_implied_years_hist_na():
    fund = make_fund(rev5=None)
    a = b3.build(fund)
    w = b4.compute(fund, make_market(beta_u=BETA_U), a.tax_rate.value)
    s = solver.solve(a, w)
    assert s.implied_years_at_hist is None and s.implied_years_note == "historical growth n/a"
