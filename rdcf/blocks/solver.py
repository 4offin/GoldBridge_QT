"""B5 — DCF model and reverse solve for implied revenue growth.

Purpose:   FCFF DCF (end-of-year discounting, McKinsey continuing value with a competitive advantage period)
           and a bisection solve for the revenue growth g of years 1–M (then a linear fade to terminal growth by
           year H) that makes DCF EV equal to market EV (market cap + debt − cash). Also builds the WACC × terminal-growth grid, the horizon grid and
           the market-implied years of growth at the historical CAGR (Mauboussin).
Level:     1 Code (deterministic math, one right answer; no LLM).
Inputs:    Assumptions (B3, incl. historical_roic and cap_years), WaccResult (B4).
Outputs:   SolveResult (implied g, forecast rows, EV bridge, TV share, NOPAT_{H+1}, CAP term, grids,
           implied years at historical growth + note, iterations, flags).
Model:     Growth path (H = horizon, default 10; M = high_growth_years, default 3): g_t = g for t ≤ M;
           g_t = g − (g − g_T)(t − M)/(H − M) for M < t ≤ H (linear fade, g_H = g_T); H ≤ M → g_t = g (no fade).
           Rev_t = Rev_{t−1}(1+g_t); EBIT = Rev×m; NOPAT = EBIT(1−t); DA = Rev×da; Capex = Rev×capex;
           ΔNWC = (Rev_t − Rev_{t−1})×nwc; FCFF = NOPAT + DA − Capex − ΔNWC; DF_t = 1/(1+WACC)^t;
           Terminal (McKinsey, user decision): NOPAT_{H+1} = NOPAT_H(1+g_T); K = g_T/ROIC;
           CV = NOPAT_{H+1}/WACC + K × NOPAT_{H+1} × N × (ROIC − WACC) / (WACC(1+WACC)),
           N = cap_years, ROIC = historical ROIC; N = 0 or ROIC n/a / ≤ 0 → CV = NOPAT_{H+1}/WACC exactly.
           EV = Σ PV(FCFF) + CV×DF_H. Horizon 0 → EV = CV built on NOPAT_0 = Rev_0 × m × (1 − t), DF = 1.
Solve:     bisection on g ∈ [−0.5, 1.0]; stop when |DCF EV − target| < 0.01 ($mm) or 200 iterations.
Implied years: g = hist CAGR fixed for all n years (no fade); EV(n) for n = 0..60; first n with EV(n) ≥ market EV, linear interpolation
           between n−1 and n. hist n/a → None; EV(0) ≥ market EV → 0; no crossing → None "> 60 years".
Failure:   - SolveError if terminal growth ≥ WACC (main solve).
           - SolveError if DCF EV − target has no sign change on [−0.5, 1.0].
           - Grids: WACC × g_T at the base H and M; horizon grid H ∈ {5, 7, 10, 15}, each with the same M and a
             fade to g_T by year H.
           - Grid cells where g_T ≥ WACC or no bracket -> None (not an error). Grids keep the same N and the
             (fixed) historical ROIC; WACC varies per cell.
           - Flag if TV share > config.TV_SHARE_FLAG.
Spec:      SPEC.md section "B5 model".
"""
from __future__ import annotations

from typing import Optional

from rdcf import config
from rdcf.models import Assumptions, ForecastRow, SolveError, SolveResult, WaccResult

COMPONENT_ID = "B5"

G_LOW, G_HIGH = -0.5, 1.0
TOLERANCE = 0.01          # $mm
MAX_ITER = 200
WACC_STEPS = (-0.02, -0.01, 0.0, 0.01, 0.02)
TERMINAL_GRID = (0.015, 0.020, 0.025, 0.030, 0.035)
HORIZONS = (5, 7, 10, 15)
MAX_YEARS = 60


def dcf_ev(
    g: float,
    *,
    base_revenue: float,
    ebit_margin: float,
    tax_rate: float,
    da_pct: float,
    capex_pct: float,
    nwc_pct: float,
    wacc: float,
    terminal_growth: float,
    horizon: int = config.DEFAULT_HORIZON,
    high_growth_years: int = config.HIGH_GROWTH_YEARS,
    base_year: Optional[int] = None,
    cap_years: int = 0,
    historical_roic: Optional[float] = None,
) -> dict:
    """DCF EV for revenue growth g in years 1..high_growth_years, then a linear fade to terminal_growth by `horizon`.

    Returns {ev, sum_pv, tv, pv_tv, rows, nopat_terminal, cap_value, investment_rate}.
    The CAP term is 0 when cap_years = 0 or historical_roic is None / ≤ 0 (then tv = nopat_terminal / wacc).
    """
    if terminal_growth >= wacc:
        raise SolveError(f"[{COMPONENT_ID}] Terminal growth {terminal_growth:.2%} must be below WACC {wacc:.2%}.")
    rows: list[ForecastRow] = []
    prev = base_revenue
    sum_pv = 0.0
    nopat = base_revenue * ebit_margin * (1 - tax_rate)
    df = 1.0
    for t, g_t in enumerate(growth_path(g, terminal_growth, horizon, high_growth_years), start=1):
        rev = prev * (1 + g_t)
        ebit = rev * ebit_margin
        nopat = ebit * (1 - tax_rate)
        da = rev * da_pct
        capex = rev * capex_pct
        d_nwc = (rev - prev) * nwc_pct
        fcff = nopat + da - capex - d_nwc
        df = 1 / (1 + wacc) ** t
        pv = fcff * df
        sum_pv += pv
        rows.append(ForecastRow(
            t=t, fiscal_year=(base_year + t) if base_year is not None else t,
            revenue=rev, ebit=ebit, nopat=nopat, da=da, capex=capex, delta_nwc=d_nwc,
            fcff=fcff, discount_factor=df, pv_fcff=pv,
        ))
        prev = rev
    nopat_terminal = nopat * (1 + terminal_growth)
    tv, cap_value, k = continuing_value(nopat_terminal, wacc, terminal_growth, cap_years, historical_roic)
    pv_tv = tv * df
    return {"ev": sum_pv + pv_tv, "sum_pv": sum_pv, "tv": tv, "pv_tv": pv_tv, "rows": rows,
            "nopat_terminal": nopat_terminal, "cap_value": cap_value, "investment_rate": k}


def growth_path(g: float, terminal_growth: float, horizon: int,
                high_growth_years: int = config.HIGH_GROWTH_YEARS) -> list[float]:
    """Revenue growth g_t for t = 1..horizon (SPEC B5): g for t ≤ M, then linear fade to terminal_growth at t = H.

    H ≤ M → constant g (no fade).
    """
    h, m = horizon, high_growth_years
    if h <= m:
        return [g] * max(h, 0)
    return [g if t <= m else g - (g - terminal_growth) * (t - m) / (h - m) for t in range(1, h + 1)]


def continuing_value(nopat_terminal: float, wacc: float, terminal_growth: float, cap_years: int,
                     roic: Optional[float]) -> tuple[float, float, float]:
    """McKinsey CV. Returns (CV, CAP term, K). CAP term = K × NOPAT × N × (ROIC − WACC) / (WACC(1+WACC))."""
    base = nopat_terminal / wacc
    if not cap_years or roic is None or roic <= 0:
        return base, 0.0, 0.0
    k = terminal_growth / roic
    cap = k * nopat_terminal * cap_years * (roic - wacc) / (wacc * (1 + wacc))
    return base + cap, cap, k


def solve_growth(target_ev: float, **model_kwargs) -> tuple[float, int]:
    """Bisection for g with dcf_ev(g) = target_ev. Returns (g, iterations). Raises SolveError if no bracket."""
    def f(g: float) -> float:
        return dcf_ev(g, **model_kwargs)["ev"] - target_ev

    lo, hi = G_LOW, G_HIGH
    f_lo, f_hi = f(lo), f(hi)
    if abs(f_lo) < TOLERANCE:
        return lo, 0
    if abs(f_hi) < TOLERANCE:
        return hi, 0
    if (f_lo > 0) == (f_hi > 0):
        raise SolveError(
            f"[{COMPONENT_ID}] No implied growth in [{G_LOW:.0%}, {G_HIGH:.0%}]: DCF EV ranges "
            f"{f_lo + target_ev:,.0f} to {f_hi + target_ev:,.0f} $mm, market EV is {target_ev:,.0f} $mm.")
    mid = (lo + hi) / 2
    for i in range(1, MAX_ITER + 1):
        mid = (lo + hi) / 2
        f_mid = f(mid)
        if abs(f_mid) < TOLERANCE:
            return mid, i
        if (f_mid > 0) == (f_lo > 0):
            lo, f_lo = mid, f_mid
        else:
            hi = mid
    return mid, MAX_ITER


def _model_kwargs(a: Assumptions, wacc: float, terminal_growth: float, horizon: int) -> dict:
    return dict(
        base_revenue=a.base_revenue.value, ebit_margin=a.ebit_margin.value, tax_rate=a.tax_rate.value,
        da_pct=a.da_pct.value, capex_pct=a.capex_pct.value, nwc_pct=a.nwc_pct.value,
        wacc=wacc, terminal_growth=terminal_growth, horizon=horizon, high_growth_years=a.high_growth_years,
        base_year=a.base_year,
        cap_years=a.cap_years,
        historical_roic=None if a.historical_roic is None else a.historical_roic.value,
    )


def _try_solve(target: float, kw: dict) -> Optional[float]:
    if kw["terminal_growth"] >= kw["wacc"]:
        return None
    try:
        return solve_growth(target, **kw)[0]
    except SolveError:
        return None


def solve(assumptions: Assumptions, wacc: WaccResult) -> SolveResult:
    a = assumptions
    g_t = a.terminal_growth.value
    if g_t >= wacc.wacc:
        raise SolveError(
            f"[{COMPONENT_ID}] Terminal growth {g_t:.2%} is not below WACC {wacc.wacc:.2%}: the continuing value "
            f"formula does not apply. Lower the terminal growth (I5). Out of scope for v1.")
    market_ev = wacc.market_cap + wacc.debt - wacc.cash
    kw = _model_kwargs(a, wacc.wacc, g_t, a.horizon)
    g, iters = solve_growth(market_ev, **kw)
    res = dcf_ev(g, **kw)
    tv_share = res["pv_tv"] / res["ev"]

    flags: list[str] = []
    if tv_share > config.TV_SHARE_FLAG:
        flags.append(f"terminal value is {tv_share:.1%} of DCF EV (> {config.TV_SHARE_FLAG:.0%})")

    waccs = [wacc.wacc + s for s in WACC_STEPS]
    grid_values = [
        [_try_solve(market_ev, _model_kwargs(a, w, gt, a.horizon)) for gt in TERMINAL_GRID]
        for w in waccs
    ]

    horizon_grid = []
    for h in HORIZONS:
        hk = _model_kwargs(a, wacc.wacc, g_t, h)
        gh = _try_solve(market_ev, hk)
        if gh is None:
            horizon_grid.append({"horizon": h, "implied_growth": None, "tv_share": None, "final_revenue": None})
        else:
            r = dcf_ev(gh, **hk)
            horizon_grid.append({"horizon": h, "implied_growth": gh, "tv_share": r["pv_tv"] / r["ev"],
                                 "final_revenue": r["rows"][-1].revenue})

    years, years_note = implied_years(market_ev, a.hist_cagr_5y, **_model_kwargs(a, wacc.wacc, g_t, 0))

    return SolveResult(
        implied_growth=g, dcf_ev=res["ev"], market_ev=market_ev, difference=res["ev"] - market_ev,
        sum_pv_fcff=res["sum_pv"], terminal_value=res["tv"], pv_terminal_value=res["pv_tv"],
        tv_share=tv_share, forecast=res["rows"],
        wacc_g_grid={"wacc": waccs, "g": list(TERMINAL_GRID), "values": grid_values},
        horizon_grid=horizon_grid, iterations=iters, flags=flags,
        implied_years_at_hist=years, implied_years_note=years_note,
        nopat_terminal=res["nopat_terminal"], cap_value=res["cap_value"],
    )


def implied_years(target_ev: float, hist_growth: Optional[float], max_years: int = MAX_YEARS,
                  **model_kwargs) -> tuple[Optional[float], str]:
    """Market-implied years of growth at the historical CAGR (Mauboussin). Returns (years or None, note).

    EV(n) = dcf_ev(hist_growth, horizon=n) with constant growth for all n years (no fade) for n = 0..max_years
    (same terminal rule after year n);
    first n with EV(n) ≥ target → n − 1 + (target − EV(n−1)) / (EV(n) − EV(n−1)).
    """
    if hist_growth is None:
        return None, "historical growth n/a"
    kw = {k: v for k, v in model_kwargs.items() if k not in ("horizon", "high_growth_years")}
    prev = dcf_ev(hist_growth, horizon=0, high_growth_years=0, **kw)["ev"]
    if prev >= target_ev:
        return 0.0, "price covered without growth"
    for n in range(1, max_years + 1):
        ev = dcf_ev(hist_growth, horizon=n, high_growth_years=n, **kw)["ev"]   # H ≤ M: no fade
        if ev >= target_ev:
            years = n - 1 + (target_ev - prev) / (ev - prev)
            return years, (f"{years:.1f} years of revenue growth at the historical {hist_growth:.1%} per year "
                           f"are priced in")
        prev = ev
    return None, f"> {max_years} years"
