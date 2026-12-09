"""B5 — DCF model and reverse solve for implied revenue growth.

Purpose:   FCFF DCF (end-of-year discounting, Damodaran value-driver terminal value) and a bisection solve for the
           constant revenue growth g over the horizon that makes DCF EV equal to market EV
           (market cap + debt − cash). Also builds the WACC × terminal-growth grid and the horizon grid.
Level:     1 Code (deterministic math, one right answer; no LLM).
Inputs:    Assumptions (B3), WaccResult (B4).
Outputs:   SolveResult (implied g, forecast rows, EV bridge, TV share, grids, iterations, flags).
Model:     Rev_t = Rev_{t−1}(1+g); EBIT = Rev×m; NOPAT = EBIT(1−t); DA = Rev×da; Capex = Rev×capex;
           ΔNWC = (Rev_t − Rev_{t−1})×nwc; FCFF = NOPAT + DA − Capex − ΔNWC; DF_t = 1/(1+WACC)^t;
           Terminal (Damodaran, user decision 2026-12-09): NOPAT_{H+1} = NOPAT_H(1+g_T);
           reinvestment rate = g_T/ROIC_T, ROIC_T = Assumptions.terminal_roic or WACC if None;
           TV = NOPAT_{H+1}(1 − g_T/ROIC_T)/(WACC−g_T) (= NOPAT_{H+1}/WACC when ROIC_T = WACC);
           EV = Σ PV(FCFF) + TV×DF_H.
Solve:     bisection on g ∈ [−0.5, 1.0]; stop when |DCF EV − target| < 0.01 ($mm) or 200 iterations.
Failure:   - SolveError if terminal growth ≥ WACC (main solve).
           - SolveError if terminal ROIC ≤ terminal growth (reinvestment rate would be ≥ 100%).
           - SolveError if DCF EV − target has no sign change on [−0.5, 1.0].
           - Grid cells where g_T ≥ WACC, ROIC_T ≤ g_T or no bracket -> None (not an error). In the grids
             ROIC_T follows each cell's WACC when no analyst ROIC is set.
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
    base_year: Optional[int] = None,
    terminal_roic: Optional[float] = None,
) -> dict:
    """DCF EV for constant revenue growth g.

    Returns {ev, sum_pv, tv, pv_tv, rows, nopat_terminal, reinvestment_rate, terminal_roic}.
    terminal_roic None -> WACC.
    """
    if terminal_growth >= wacc:
        raise SolveError(f"[{COMPONENT_ID}] Terminal growth {terminal_growth:.2%} must be below WACC {wacc:.2%}.")
    roic = wacc if terminal_roic is None else terminal_roic
    if roic <= terminal_growth:
        raise SolveError(
            f"[{COMPONENT_ID}] Terminal ROIC {roic:.2%} must be above terminal growth {terminal_growth:.2%}: "
            f"the terminal reinvestment rate g/ROIC would be ≥ 100%. Raise the terminal ROIC or lower the "
            f"terminal growth (I5).")
    rows: list[ForecastRow] = []
    prev = base_revenue
    sum_pv = 0.0
    nopat = df = 0.0
    for t in range(1, horizon + 1):
        rev = prev * (1 + g)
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
    reinvestment_rate = terminal_growth / roic
    tv = nopat_terminal * (1 - reinvestment_rate) / (wacc - terminal_growth)
    pv_tv = tv * df
    return {"ev": sum_pv + pv_tv, "sum_pv": sum_pv, "tv": tv, "pv_tv": pv_tv, "rows": rows,
            "nopat_terminal": nopat_terminal, "reinvestment_rate": reinvestment_rate, "terminal_roic": roic}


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
        wacc=wacc, terminal_growth=terminal_growth, horizon=horizon, base_year=a.base_year,
        terminal_roic=None if a.terminal_roic is None else a.terminal_roic.value,
    )


def _try_solve(target: float, kw: dict) -> Optional[float]:
    roic = kw["wacc"] if kw.get("terminal_roic") is None else kw["terminal_roic"]
    if kw["terminal_growth"] >= kw["wacc"] or roic <= kw["terminal_growth"]:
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
            f"[{COMPONENT_ID}] Terminal growth {g_t:.2%} is not below WACC {wacc.wacc:.2%}: the Gordon terminal "
            f"value is undefined. Lower the terminal growth (I5). Out of scope for v1.")
    if a.terminal_roic is not None and a.terminal_roic.value <= g_t:
        raise SolveError(
            f"[{COMPONENT_ID}] Terminal ROIC {a.terminal_roic.value:.2%} is not above terminal growth {g_t:.2%}: "
            f"the terminal reinvestment rate g/ROIC would be ≥ 100%. Raise the terminal ROIC or lower the "
            f"terminal growth (I5).")
    market_ev = wacc.market_cap + wacc.debt - wacc.cash
    kw =_model_kwargs(a, wacc.wacc, g_t, a.horizon)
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

    return SolveResult(
        implied_growth=g, dcf_ev=res["ev"], market_ev=market_ev, difference=res["ev"] - market_ev,
        sum_pv_fcff=res["sum_pv"], terminal_value=res["tv"], pv_terminal_value=res["pv_tv"],
        tv_share=tv_share, forecast=res["rows"],
        wacc_g_grid={"wacc": waccs, "g": list(TERMINAL_GRID), "values": grid_values},
        horizon_grid=horizon_grid, iterations=iters, flags=flags,
    )
