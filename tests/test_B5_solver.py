"""B5 — DCF / reverse solve tests (golden case from the Excel prototype, offline).

Golden inputs (prototype): base revenue 50000 $mm (FY2025); 3y averages FY2023–FY2025 of EBIT margin,
D&A %, capex %, NWC % (see GOLDEN); tax 17.67%; WACC 8.76% (Ke 9.15%, Kd 4% pre-tax, E 210000, D 15000);
g_T 2.5%; market EV 210000 $mm; horizon H = 10 with M = 3: g for years 1–3, then
g_t = g − (g − g_T)(t − 3)/7 for t = 4..10 (g_10 = g_T). Golden numbers recomputed for this path (2026-12-09).
Terminal value (McKinsey continuing value, user decision): NOPAT_{H+1} = NOPAT_H (1 + g_T); K = g_T / ROIC;
CV = NOPAT_{H+1}/WACC + K × NOPAT_{H+1} × N × (ROIC − WACC) / (WACC (1 + WACC)), N = CAP years, ROIC = historical.
Golden outputs, CAP 0 (TV = NOPAT_{H+1}/WACC, identical to the former default ROIC = WACC):
  implied g 11.867%, TV share 54.53% (no TV flag), sum PV FCFF 95478 $mm, year-10 revenue 108638 $mm.
  (Former 5-year constant-growth path: 14.587%, TV share 75.45%.)
Historical ROIC of the prototype fundamentals (B3): 14.391%.
CAP 10 (ROIC 14.391%): implied g 10.840%, TV share 56.19%, sum PV 92004 $mm, CAP term 22549 $mm.
CAP 10 with ROIC 30%: implied g 10.056%; CAP 10 with ROIC 5% (< WACC): implied g 14.061%.
Horizon grid (M = 3, fade to g_T by year H): H 5 → 19.328%, H 7 → 15.234%, H 10 → 11.867%, H 15 → 9.073%.
Bracket: g = 1.0 gives DCF EV ≈ 6.57m $mm (31× the market EV); [−0.5, 1.0] kept.
Implied years at the historical CAGR 10.76% (CAP 0; constant growth for n years, no fade): 7.31 years
(EV(7) = 206004, EV(8) = 218894, market 210000).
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
    assert round(g, 4) == 0.1187 and g == pytest.approx(0.11867, abs=5e-5)
    assert r["pv_tv"] / r["ev"] == pytest.approx(0.5453, abs=5e-4)
    assert r["sum_pv"] == pytest.approx(95478, abs=1)
    assert len(r["rows"]) == 10 and r["rows"][-1].revenue == pytest.approx(108638, abs=1)
    assert abs(r["ev"] - MARKET_EV) < 0.01


def test_golden_full_pipeline(run):
    a, w, s = run
    assert w.wacc == pytest.approx(GOLDEN["wacc"], abs=1e-12)
    assert s.market_ev == pytest.approx(MARKET_EV)
    assert a.horizon == 10 and a.high_growth_years == 3
    assert s.implied_growth == pytest.approx(0.11867, abs=5e-5)
    assert s.tv_share == pytest.approx(0.5453, abs=5e-4)
    assert abs(s.difference) < 0.01
    assert [r.fiscal_year for r in s.forecast] == list(range(2026, 2036))
    assert not any("terminal value" in f for f in s.flags)      # 54.5% < 75%


def test_forecast_row_identities():
    r = solver.dcf_ev(0.05, **GOLDEN, base_year=2025)
    prev = GOLDEN["base_revenue"]
    for row, g_t in zip(r["rows"], solver.growth_path(0.05, GOLDEN["terminal_growth"], 10, 3)):
        assert row.revenue == pytest.approx(prev * (1 + g_t), rel=1e-14)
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
    assert gs == pytest.approx([0.19328, 0.15234, 0.11867, 0.09073], abs=5e-5)
    assert hg[2]["implied_growth"] == pytest.approx(s.implied_growth)          # H = 10 = base case
    assert hg[2]["final_revenue"] == pytest.approx(s.forecast[-1].revenue)
    assert hg[2]["tv_share"] == pytest.approx(s.tv_share)


def test_horizon_grid_semantics(run):
    """Each H cell: M = 3 years at its own g, then linear fade to g_T by year H; DCF EV = market EV."""
    _, _, s = run
    for cell in s.horizon_grid:
        h, gh = cell["horizon"], cell["implied_growth"]
        kw = dict(GOLDEN, horizon=h)
        r = solver.dcf_ev(gh, **kw)
        assert len(r["rows"]) == h
        assert r["ev"] == pytest.approx(MARKET_EV, abs=0.01)
        assert cell["final_revenue"] == pytest.approx(r["rows"][-1].revenue)
        assert cell["tv_share"] == pytest.approx(r["pv_tv"] / r["ev"])
        revs = [GOLDEN["base_revenue"]] + [x.revenue for x in r["rows"]]
        growth = [revs[i + 1] / revs[i] - 1 for i in range(h)]
        assert growth[:3] == pytest.approx([gh] * 3, rel=1e-12)
        assert growth[-1] == pytest.approx(GOLDEN["terminal_growth"], rel=1e-9)   # fade ends at g_T in year H


# ---------------------------------------------------------------- growth path (SPEC B5: M = 3, H = 10)
def test_growth_path_exact():
    g, gt = 0.20, 0.025
    path = solver.growth_path(g, gt, 10, 3)
    assert len(path) == 10
    assert path[:3] == [g, g, g]                                        # years 1–3 = g exactly
    assert path[9] == pytest.approx(gt, abs=1e-15)                      # year 10 = g_T
    for t in range(4, 11):                                              # linear in between
        assert path[t - 1] == pytest.approx(g - (g - gt) * (t - 3) / 7, rel=1e-15)
    steps = [path[i] - path[i - 1] for i in range(3, 10)]
    assert steps == pytest.approx([-(g - gt) / 7] * 7, rel=1e-9)        # constant step from year 3 to 10
    assert solver.growth_path(-0.1, gt, 10, 3)[-1] == pytest.approx(gt)  # fades up when g < g_T
    # revenue path used by dcf_ev follows the growth path exactly
    r = solver.dcf_ev(g, **GOLDEN)
    revs = [GOLDEN["base_revenue"]] + [x.revenue for x in r["rows"]]
    assert [revs[i + 1] / revs[i] - 1 for i in range(10)] == pytest.approx(path, rel=1e-12)


def test_growth_path_h_le_m_is_constant():
    assert solver.growth_path(0.2, 0.025, 3, 3) == [0.2] * 3
    assert solver.growth_path(0.2, 0.025, 2, 3) == [0.2] * 2
    assert solver.growth_path(0.2, 0.025, 0, 3) == []
    r = solver.dcf_ev(0.2, **dict(GOLDEN, horizon=3), high_growth_years=3)
    assert [x.revenue for x in r["rows"]] == pytest.approx([50000 * 1.2 ** t for t in (1, 2, 3)], rel=1e-14)
    # dcf_ev defaults: H = config.DEFAULT_HORIZON, M = config.HIGH_GROWTH_YEARS
    assert solver.dcf_ev(0.2, **GOLDEN) == solver.dcf_ev(0.2, **GOLDEN, horizon=10, high_growth_years=3)


def test_bracket_very_high_priced_case():
    """Market EV 20× the prototype (EV / NOPAT0 ≈ 400×) still solves inside [−0.5, 1.0]; beyond EV(g = 1.0) → error."""
    assert (solver.G_LOW, solver.G_HIGH) == (-0.5, 1.0)
    target = 20 * MARKET_EV
    g, _ = solver.solve_growth(target, **GOLDEN)
    assert 0.5 < g < 1.0
    assert solver.dcf_ev(g, **GOLDEN)["ev"] == pytest.approx(target, abs=0.01)
    ev_max = solver.dcf_ev(solver.G_HIGH, **GOLDEN)["ev"]
    assert ev_max > 30 * MARKET_EV
    with pytest.raises(SolveError, match="No implied growth"):
        solver.solve_growth(1.01 * ev_max, **GOLDEN)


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
    assert s.implied_growth == pytest.approx(0.11867, abs=5e-5)          # CAP 0 golden
    assert s.cap_value == 0.0
    assert s.nopat_terminal == pytest.approx(s.forecast[-1].nopat * 1.025, rel=1e-12)
    assert s.terminal_value == pytest.approx(s.nopat_terminal / w.wacc, rel=1e-12)


def test_cap10_with_high_roic_raises_tv_and_lowers_implied_g(run):
    a, w, s = run
    base = solver.dcf_ev(0.05, **GOLDEN)
    hi = solver.dcf_ev(0.05, **GOLDEN, cap_years=10, historical_roic=0.30)
    assert hi["tv"] > base["tv"] and hi["cap_value"] > 0
    g30, _ = solver.solve_growth(MARKET_EV, **GOLDEN, cap_years=10, historical_roic=0.30)
    assert g30 == pytest.approx(0.10056, abs=5e-5) and g30 < s.implied_growth
    # through B3/B5 with the historical ROIC (14.39% > WACC 8.76%)
    a10 = b3.build(make_fund(), cap_years=10)
    s10 = solver.solve(a10, w)
    assert s10.implied_growth == pytest.approx(0.10840, abs=5e-5) and s10.implied_growth < s.implied_growth
    assert s10.tv_share == pytest.approx(0.5619, abs=5e-4)
    assert s10.sum_pv_fcff == pytest.approx(92004, abs=1)
    assert s10.cap_value == pytest.approx(22549, abs=1)
    assert abs(s10.difference) < 0.01
    assert s10.terminal_value == pytest.approx(s10.nopat_terminal / w.wacc + s10.cap_value, rel=1e-12)
    # grids keep CAP 10 and the fixed historical ROIC; base cells = main solve
    assert s10.wacc_g_grid["values"][2][2] == pytest.approx(s10.implied_growth, abs=1e-6)
    assert s10.horizon_grid[2]["implied_growth"] == pytest.approx(s10.implied_growth)


def test_cap_with_roic_below_wacc_lowers_tv():
    base = solver.dcf_ev(0.05, **GOLDEN)
    lo = solver.dcf_ev(0.05, **GOLDEN, cap_years=10, historical_roic=0.05)
    assert lo["tv"] < base["tv"] and lo["cap_value"] < 0
    g, _ = solver.solve_growth(MARKET_EV, **GOLDEN, cap_years=10, historical_roic=0.05)
    assert g == pytest.approx(0.14061, abs=5e-5)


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
    ev_lo = solver.dcf_ev(HIST, **dict(GOLDEN, horizon=lo), high_growth_years=lo)["ev"]
    ev_hi = solver.dcf_ev(HIST, **dict(GOLDEN, horizon=hi), high_growth_years=hi)["ev"]
    assert ev_lo < MARKET_EV <= ev_hi
    ev_interp = ev_lo + (n - lo) * (ev_hi - ev_lo)
    assert ev_interp == pytest.approx(MARKET_EV, rel=0.005)
    assert ev_hi / ev_lo - 1 < 0.07                       # adjacent integer horizons are close: interpolation is fine
    # target exactly EV(4) -> 4 years
    ev4 = solver.dcf_ev(HIST, **dict(GOLDEN, horizon=4), high_growth_years=4)["ev"]
    assert solver.implied_years(ev4, HIST, **GOLDEN)[0] == pytest.approx(4.0, abs=1e-9)
    # n = 0: CV on NOPAT_0 (1 + g_T), no explicit years
    nopat0 = GOLDEN["base_revenue"] * GOLDEN["ebit_margin"] * (1 - GOLDEN["tax_rate"])
    ev0 = solver.dcf_ev(HIST, **dict(GOLDEN, horizon=0))
    assert ev0["ev"] == pytest.approx(nopat0 * 1.025 / GOLDEN["wacc"], rel=1e-12) and ev0["rows"] == []


def test_implied_years_uses_constant_growth_no_fade():
    """Mauboussin years: constant historical growth for all n years (no M = 3 fade), as before the 10-year path."""
    ev8_const = solver.dcf_ev(HIST, **dict(GOLDEN, horizon=8), high_growth_years=8)
    ev8_fade = solver.dcf_ev(HIST, **dict(GOLDEN, horizon=8))
    assert ev8_const["ev"] == pytest.approx(218894, abs=1) and ev8_fade["ev"] < ev8_const["ev"]
    revs = [GOLDEN["base_revenue"]] + [x.revenue for x in ev8_const["rows"]]
    assert [revs[i + 1] / revs[i] - 1 for i in range(8)] == pytest.approx([HIST] * 8, rel=1e-12)
    assert solver.implied_years(ev8_const["ev"], HIST, **GOLDEN)[0] == pytest.approx(8.0, abs=1e-9)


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
