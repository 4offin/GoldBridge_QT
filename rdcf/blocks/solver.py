"""B5 — DCF model and reverse solve for the implied growth of the chosen growth metric.

Purpose:   DCF (end-of-year discounting) in one of the analyst's metric modes (SPEC "Metric modes, target margin
           and growth path settings", which supersedes the B5 model where they differ) and a bisection solve
           for the growth g of the growth metric G in years 1..M (then a linear fade to terminal growth by year
           H) that makes the DCF value equal to the market value. Also builds the growth × target-margin grid
           (value per share), the discount-rate × terminal-growth grid (implied g) and the market-implied years
           of growth at the historical growth of G (Mauboussin).
Level:     1 Code (deterministic math, one right answer; no LLM).
Inputs:    Assumptions (B3: ratios, metric pair, target margin, base value of G, H, M, cap_years, historical ROIC,
           historical growth of G), WaccResult (B4: WACC, cost of equity Ke, market cap, debt, cash),
           diluted shares (keyword `shares`, $/share outputs; None → value per share and the growth × margin
           grid are not computed + flag).
Outputs:   SolveResult (implied g, forecast rows incl. growth / margin / metric, value bridge, TV share,
           NOPAT_{H+1}, CAP term, grids, implied years + note, valuation basis, discount rate, value per share,
           iterations, flags). SolveResult.market_ev / dcf_ev hold the compared values: enterprise values
           (basis "EV") or market cap / DCF equity value (basis "equity", OE mode). horizon_grid = [] (replaced
           by the growth × target-margin grid; field kept).

Settings (all passed as keyword arguments to dcf_ev / solve_growth; `model_kwargs(a, w, ...)` builds them
from Assumptions + WaccResult so B6 can reproduce every number):
  base_revenue, ebit_margin, tax_rate, da_pct, capex_pct, nwc_pct, wacc, terminal_growth,
  horizon H (default 10), high_growth_years M (default 3), base_year, cap_years N, historical_roic,
  growth_metric G ∈ {revenue, ebit, fcf, oe}, profit_metric P ∈ {ebit_margin, fcf_margin, oe_margin},
  fcf_margin, oe_margin (current margins; needed when used), target_margin m* (None = current margin of P),
  base_metric X_0 (base value of G; needed when G ≠ revenue), cost_of_equity Ke (needed when P = oe_margin).

Per-year formulas (t = 1..H; Excel B6 mirrors these with live formulas):
  Growth path      g_t = g for t ≤ M; g_t = g − (g − g_T)·(t − M)/(H − M) for M < t ≤ H; H ≤ M → g_t = g.
  Margin path (P)  m_0 = m0 = current margin of P; m_t = m0 + (m* − m0)·min(t, M)/M  (M ≤ 0 → m*).
  Revenue          G = revenue: Rev_0 = base revenue, Rev_t = Rev_{t−1}·(1 + g_t)   (metric_t = Rev_t).
                   G = X ≠ revenue: X_0 = base_metric, X_t = X_{t−1}·(1 + g_t), Rev_t = X_t / mX_t,
                     mX_t = m_t if X's margin is P (ebit↔ebit_margin, fcf↔fcf_margin, oe↔oe_margin), else X's
                     current margin (constant). Rev_0 = X_0 / mX_0 (design choice: revenue implied by the base
                     metric at the year-0 margin; used for ΔNWC_1 and the H = 0 terminal value).
                     mX_t ≤ 0 → SolveError (revenue undefined).
  Flow             P = ebit_margin: EBIT_t = Rev_t·m_t; NOPAT_t = EBIT_t·(1 − tax); DA_t = Rev_t·da;
                     Capex_t = Rev_t·capex; ΔNWC_t = (Rev_t − Rev_{t−1})·nwc; FCFF_t = NOPAT + DA − Capex − ΔNWC.
                   P = fcf_margin: FCFF_t = Rev_t·m_t.     P = oe_margin: OE_t = Rev_t·m_t (equity flow).
                   (FCF / OE modes: ForecastRow.ebit / nopat / da / capex / delta_nwc = None, not modelled.)
  Discounting      r = WACC (P = ebit_margin, fcf_margin) or Ke (P = oe_margin); DF_t = 1/(1 + r)^t.
  Terminal at H    P = ebit_margin: NOPAT_{H+1} = NOPAT_H·(1 + g_T); K = g_T/ROIC;
                     CV = NOPAT_{H+1}/r + K·NOPAT_{H+1}·N·(ROIC − r)/(r·(1 + r)); N = 0 or ROIC n/a / ≤ 0 →
                     CV = NOPAT_{H+1}/r exactly. H = 0: NOPAT_0 = Rev_0·m0·(1 − tax).
                   P = fcf_margin / oe_margin: Gordon CV = Flow_H·(1 + g_T)/(r − g_T) (no CAP; B3 forces N = 0).
                     H = 0: Flow_0 = Rev_0·m0.
                   PV_TV = CV·DF_H (DF_0 = 1).
  Value            V = Σ Flow_t·DF_t + PV_TV  (EV in EBIT / FCF modes, equity value in OE mode).
  Market value     EV basis: market cap + debt − cash; equity basis: market cap.
  Value per share  EV basis: (V − debt + cash)/shares; equity basis: V/shares. Price = market cap / shares.
Solve:     bisection on g ∈ [−0.5, 1.0]; stop when |V − market value| < 0.01 ($mm) or 200 iterations;
           no sign change → SolveError.
Grids:     growth × target margin (value per share): rows g* + {−9, −6, −3, 0, +3, +6, +9} pp; columns
           m* = m0 + k·step, k = −3..3, step = max(0.5 pp, |m0|/8 rounded to the nearest 0.5 pp, halves up); columns with
           m* ≤ 0 dropped when P = ebit_margin / oe_margin; all other settings unchanged; invalid cell → None.
           Discount rate × g_T (implied g): r ∈ {base −2pp … +2pp, step 1pp} (WACC, or Ke in OE mode) ×
           g_T ∈ {1.5 … 3.5%}; g_T ≥ r or no bracket → None. Grids keep N and the fixed historical ROIC.
Implied years: g = historical growth of G (Assumptions.hist_growth_metric), constant for all n years (H = M = n,
           no fade), constant margins (m* = m0), same mode and terminal rule; V(n) for n = 0..60; first n with
           V(n) ≥ market value → n − 1 + (target − V(n−1))/(V(n) − V(n−1)). hist n/a → None
           "historical growth n/a"; V(0) ≥ market → 0 "price covered without growth"; no crossing → "> 60 years".
Failure:   - SolveError if terminal growth ≥ discount rate (main solve), no bracket, or a needed setting missing.
           - Flag if TV share > config.TV_SHARE_FLAG; OE mode flag "owner earnings ≈ net income ...".
Spec:      SPEC.md sections "B5 model" and "Metric modes, target margin and growth path settings".
"""
from __future__ import annotations

import math
from typing import Optional

from rdcf import config
from rdcf.models import Assumptions, ForecastRow, SolveError, SolveResult, WaccResult

COMPONENT_ID = "B5"

G_LOW, G_HIGH = -0.5, 1.0
TOLERANCE = 0.01          # $mm
MAX_ITER = 200
WACC_STEPS = (-0.02, -0.01, 0.0, 0.01, 0.02)
TERMINAL_GRID = (0.015, 0.020, 0.025, 0.030, 0.035)
GROWTH_STEPS = (-0.09, -0.06, -0.03, 0.0, 0.03, 0.06, 0.09)
MARGIN_KS = (-3, -2, -1, 0, 1, 2, 3)
MIN_MARGIN_STEP = 0.005
MAX_YEARS = 60

MARGIN_OF = {"ebit": "ebit_margin", "fcf": "fcf_margin", "oe": "oe_margin"}
METRIC_NAMES = {"revenue": "revenue", "ebit": "EBIT", "fcf": "FCFF", "oe": "owner earnings"}
OE_FLAG = ("owner earnings ≈ net income (maintenance capex assumed equal to D&A); "
           "valued as an equity flow at the cost of equity against market cap")

_KEEP = object()


def growth_path(g: float, terminal_growth: float, horizon: int,
                high_growth_years: int = config.HIGH_GROWTH_YEARS) -> list[float]:
    """Growth g_t of the growth metric for t = 1..horizon: g for t ≤ M, then linear fade to terminal_growth at t = H.

    H ≤ M → constant g (no fade).
    """
    h, m = horizon, high_growth_years
    if h <= m:
        return [g] * max(h, 0)
    return [g if t <= m else g - (g - terminal_growth) * (t - m) / (h - m) for t in range(1, h + 1)]


def margin_at(t: int, m0: float, target: float, high_growth_years: int) -> float:
    """Profit-metric margin in year t: m0 + (m* − m0)·min(t, M)/M (t = 0 → m0; M ≤ 0 → m* for t ≥ 1)."""
    if t <= 0:
        return m0
    if high_growth_years <= 0:
        return target
    return m0 + (target - m0) * min(t, high_growth_years) / high_growth_years


def margin_path(m0: float, target: float, horizon: int, high_growth_years: int) -> list[float]:
    """m_t for t = 1..horizon."""
    return [margin_at(t, m0, target, high_growth_years) for t in range(1, horizon + 1)]


def continuing_value(nopat_terminal: float, wacc: float, terminal_growth: float, cap_years: int,
                     roic: Optional[float]) -> tuple[float, float, float]:
    """McKinsey CV. Returns (CV, CAP term, K). CAP term = K × NOPAT × N × (ROIC − WACC) / (WACC(1+WACC))."""
    base = nopat_terminal / wacc
    if not cap_years or roic is None or roic <= 0:
        return base, 0.0, 0.0
    k = terminal_growth / roic
    cap = k * nopat_terminal * cap_years * (roic - wacc) / (wacc * (1 + wacc))
    return base + cap, cap, k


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
    growth_metric: str = "revenue",
    profit_metric: str = "ebit_margin",
    fcf_margin: Optional[float] = None,
    oe_margin: Optional[float] = None,
    target_margin: Optional[float] = None,
    base_metric: Optional[float] = None,
    cost_of_equity: Optional[float] = None,
) -> dict:
    """DCF value for growth g of the growth metric (see the module docstring for every formula).

    Returns {ev, sum_pv, tv, pv_tv, rows, nopat_terminal, flow_terminal, cap_value, investment_rate,
    discount_rate, basis}. `ev` is the enterprise value (basis "EV") or the equity value (basis "equity", OE mode).
    nopat_terminal is None outside the EBIT-margin mode.
    """
    margins = {"ebit_margin": ebit_margin, "fcf_margin": fcf_margin, "oe_margin": oe_margin}
    if profit_metric not in margins:
        raise SolveError(f"[{COMPONENT_ID}] Unknown profit metric {profit_metric!r}.")
    if growth_metric != "revenue" and growth_metric not in MARGIN_OF:
        raise SolveError(f"[{COMPONENT_ID}] Unknown growth metric {growth_metric!r}.")
    m0 = margins[profit_metric]
    if m0 is None:
        raise SolveError(f"[{COMPONENT_ID}] Current {profit_metric} is required in this mode.")
    m_star = m0 if target_margin is None else target_margin
    equity = profit_metric == "oe_margin"
    rate = cost_of_equity if equity else wacc
    rate_name = "cost of equity" if equity else "WACC"
    if rate is None:
        raise SolveError(f"[{COMPONENT_ID}] Cost of equity is required in the owner-earnings mode.")
    if terminal_growth >= rate:
        raise SolveError(f"[{COMPONENT_ID}] Terminal growth {terminal_growth:.2%} must be below {rate_name} {rate:.2%}.")
    M = high_growth_years

    if growth_metric == "revenue":
        rev0 = base_revenue
        mx = None
    else:
        own = MARGIN_OF[growth_metric]
        if base_metric is None or margins[own] is None:
            raise SolveError(f"[{COMPONENT_ID}] Base value and current margin of {growth_metric} are required.")

        def mx(t: int) -> float:
            return margin_at(t, m0, m_star, M) if own == profit_metric else margins[own]
        if mx(0) <= 0:
            raise SolveError(f"[{COMPONENT_ID}] {own} {mx(0):.2%} ≤ 0: revenue cannot be derived from {growth_metric}.")
        rev0 = base_metric / mx(0)

    rows: list[ForecastRow] = []
    prev = rev0
    x = base_metric if mx is not None else rev0
    sum_pv = 0.0
    nopat = rev0 * m0 * (1 - tax_rate)        # H = 0 terminal base (EBIT mode)
    flow = rev0 * m0                          # H = 0 terminal base (FCF / OE modes)
    df = 1.0
    for t, g_t in enumerate(growth_path(g, terminal_growth, horizon, M), start=1):
        if mx is None:
            rev = prev * (1 + g_t)
            x = rev
        else:
            x = x * (1 + g_t)
            m_x = mx(t)
            if m_x <= 0:
                raise SolveError(f"[{COMPONENT_ID}] margin of {growth_metric} {m_x:.2%} ≤ 0 in year {t}: "
                                 f"revenue undefined.")
            rev = x / m_x
        m_t = margin_at(t, m0, m_star, M)
        if profit_metric == "ebit_margin":
            ebit = rev * m_t
            nopat = ebit * (1 - tax_rate)
            da = rev * da_pct
            capex = rev * capex_pct
            d_nwc = (rev - prev) * nwc_pct
            flow = nopat + da - capex - d_nwc
        else:
            ebit = nopat = da = capex = d_nwc = None
            flow = rev * m_t
        df = 1 / (1 + rate) ** t
        pv = flow * df
        sum_pv += pv
        rows.append(ForecastRow(
            t=t, fiscal_year=(base_year + t) if base_year is not None else t,
            revenue=rev, ebit=ebit, nopat=nopat, da=da, capex=capex, delta_nwc=d_nwc,
            fcff=flow, discount_factor=df, pv_fcff=pv, growth=g_t, margin=m_t, metric=x,
        ))
        prev = rev
    if profit_metric == "ebit_margin":
        nopat_terminal = nopat * (1 + terminal_growth)
        tv, cap_value, k = continuing_value(nopat_terminal, rate, terminal_growth, cap_years, historical_roic)
        flow_terminal = nopat_terminal
    else:
        nopat_terminal = None
        flow_terminal = flow * (1 + terminal_growth)
        tv, cap_value, k = flow_terminal / (rate - terminal_growth), 0.0, 0.0
    pv_tv = tv * df
    return {"ev": sum_pv + pv_tv, "sum_pv": sum_pv, "tv": tv, "pv_tv": pv_tv, "rows": rows,
            "nopat_terminal": nopat_terminal, "flow_terminal": flow_terminal, "cap_value": cap_value,
            "investment_rate": k, "discount_rate": rate, "basis": "equity" if equity else "EV"}


def solve_growth(target_ev: float, **model_kwargs) -> tuple[float, int]:
    """Bisection for g with dcf_ev(g)["ev"] = target_ev. Returns (g, iterations). Raises SolveError if no bracket."""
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
            f"[{COMPONENT_ID}] No implied growth in [{G_LOW:.0%}, {G_HIGH:.0%}]: DCF value ranges "
            f"{f_lo + target_ev:,.0f} to {f_hi + target_ev:,.0f} $mm, market value is {target_ev:,.0f} $mm.")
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


def model_kwargs(a: Assumptions, w: WaccResult, *, rate: Optional[float] = None,
                 terminal_growth: Optional[float] = None, horizon: Optional[int] = None,
                 high_growth_years: Optional[int] = None, target_margin=_KEEP) -> dict:
    """dcf_ev keyword arguments for Assumptions + WaccResult. `rate` replaces the discount rate in use
    (WACC, or Ke in the OE mode); target_margin=None means constant current margin."""
    kw = dict(
        base_revenue=a.base_revenue.value, ebit_margin=a.ebit_margin.value, tax_rate=a.tax_rate.value,
        da_pct=a.da_pct.value, capex_pct=a.capex_pct.value, nwc_pct=a.nwc_pct.value,
        wacc=w.wacc, terminal_growth=a.terminal_growth.value if terminal_growth is None else terminal_growth,
        horizon=a.horizon if horizon is None else horizon,
        high_growth_years=a.high_growth_years if high_growth_years is None else high_growth_years,
        base_year=a.base_year,
        cap_years=a.cap_years,
        historical_roic=None if a.historical_roic is None else a.historical_roic.value,
        growth_metric=a.growth_metric, profit_metric=a.profit_metric,
        fcf_margin=None if a.fcf_margin is None else a.fcf_margin.value,
        oe_margin=None if a.oe_margin is None else a.oe_margin.value,
        target_margin=(None if a.target_margin is None else a.target_margin.value)
        if target_margin is _KEEP else target_margin,
        base_metric=None if a.base_metric is None else a.base_metric.value,
        cost_of_equity=w.cost_of_equity,
    )
    if rate is not None:
        kw["cost_of_equity" if a.profit_metric == "oe_margin" else "wacc"] = rate
    return kw


def _try_solve(target: float, kw: dict) -> Optional[float]:
    try:
        return solve_growth(target, **kw)[0]
    except SolveError:
        return None


def margin_step(m0: float) -> float:
    """Column step of the growth × target-margin grid: max(0.5 pp, |m0|/8 rounded to the nearest 0.5 pp).

    Halves round away from zero (as Excel ROUND / MROUND), not to even: step = 0.005 × floor(|m0|/8/0.005 + 0.5).
    """
    return max(MIN_MARGIN_STEP, math.floor(abs(m0) / 8 / MIN_MARGIN_STEP + 0.5) * MIN_MARGIN_STEP)


def current_margin(a: Assumptions) -> float:
    return {"ebit_margin": a.ebit_margin, "fcf_margin": a.fcf_margin, "oe_margin": a.oe_margin}[a.profit_metric].value


def solve(assumptions: Assumptions, wacc: WaccResult, *, shares: Optional[float] = None) -> SolveResult:
    """Reverse solve in the Assumptions' metric mode. `shares` (diluted, mm) enables value per share and the
    growth × target-margin grid."""
    a, w = assumptions, wacc
    equity = a.profit_metric == "oe_margin"
    rate = w.cost_of_equity if equity else w.wacc
    rate_name = "cost of equity" if equity else "WACC"
    g_t = a.terminal_growth.value
    if g_t >= rate:
        raise SolveError(
            f"[{COMPONENT_ID}] Terminal growth {g_t:.2%} is not below {rate_name} {rate:.2%}: the continuing value "
            f"formula does not apply. Lower the terminal growth (I5). Out of scope for v1.")
    market = w.market_cap if equity else w.market_cap + w.debt - w.cash
    kw = model_kwargs(a, w)
    g, iters = solve_growth(market, **kw)
    res = dcf_ev(g, **kw)
    tv_share = res["pv_tv"] / res["ev"]

    flags: list[str] = []
    if tv_share > config.TV_SHARE_FLAG:
        flags.append(f"terminal value is {tv_share:.1%} of DCF {'equity value' if equity else 'EV'} "
                     f"(> {config.TV_SHARE_FLAG:.0%})")
    if equity or a.growth_metric == "oe":
        flags.append(OE_FLAG if equity else "owner earnings ≈ net income (maintenance capex assumed equal to D&A)")

    def per_share(value: float) -> float:
        return (value if equity else value - w.debt + w.cash) / shares

    vps = per_share(res["ev"]) if shares else None

    rates = [rate + s for s in WACC_STEPS]
    grid_values = [[_try_solve(market, model_kwargs(a, w, rate=r, terminal_growth=gt))
                    if gt < r else None for gt in TERMINAL_GRID] for r in rates]

    m0 = current_margin(a)
    gm_grid: dict = {}
    if shares:
        step = margin_step(m0)
        margins = [m0 + k * step for k in MARGIN_KS]
        if a.profit_metric in ("ebit_margin", "oe_margin"):
            margins = [m for m in margins if m > 0]
        growths = [g + s for s in GROWTH_STEPS]
        values = []
        for gr in growths:
            row = []
            for mc in margins:
                try:
                    row.append(per_share(dcf_ev(gr, **model_kwargs(a, w, target_margin=mc))["ev"]))
                except SolveError:
                    row.append(None)
            values.append(row)
        gm_grid = {"growth": growths, "margin": margins, "values": values, "price": w.market_cap / shares,
                   "current_margin": m0, "margin_step": step, "profit_metric": a.profit_metric,
                   "growth_metric": a.growth_metric}
    else:
        flags.append("value per share n/a: diluted shares not passed to B5")

    years, years_note = implied_years(market, a.hist_growth_metric, metric_name=METRIC_NAMES[a.growth_metric],
                                      **model_kwargs(a, w, horizon=0, target_margin=None))

    return SolveResult(
        implied_growth=g, dcf_ev=res["ev"], market_ev=market, difference=res["ev"] - market,
        sum_pv_fcff=res["sum_pv"], terminal_value=res["tv"], pv_terminal_value=res["pv_tv"],
        tv_share=tv_share, forecast=res["rows"],
        wacc_g_grid={"wacc": rates, "g": list(TERMINAL_GRID), "values": grid_values},
        horizon_grid=[], iterations=iters, flags=flags,
        implied_years_at_hist=years, implied_years_note=years_note,
        growth_margin_grid=gm_grid, valuation_basis=res["basis"], discount_rate=rate, value_per_share=vps,
        nopat_terminal=res["nopat_terminal"], cap_value=res["cap_value"],
    )


def implied_years(target_ev: float, hist_growth: Optional[float], max_years: int = MAX_YEARS,
                  metric_name: str = "revenue", **model_kwargs) -> tuple[Optional[float], str]:
    """Market-implied years of growth at the historical growth of G (Mauboussin). Returns (years or None, note).

    V(n) = dcf_ev(hist_growth, horizon=n, high_growth_years=n) — constant growth for all n years (no fade),
    margins as passed (solve() passes target_margin=None → constant current margin) — for n = 0..max_years
    (same terminal rule after year n); first n with V(n) ≥ target → n − 1 + (target − V(n−1)) / (V(n) − V(n−1)).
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
            return years, (f"{years:.1f} years of {metric_name} growth at the historical {hist_growth:.1%} per year "
                           f"are priced in")
        prev = ev
    return None, f"> {max_years} years"


_model_kwargs = model_kwargs   # backward-compatible alias
