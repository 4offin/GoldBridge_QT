"""B3 — Assumptions (averages and checks).

Purpose:   turn extracted fundamentals into the operating assumptions of the DCF model:
           EBIT margin, tax rate, D&A %, capex %, NWC % (each = mean over the last N fiscal
           years), FCFF margin and owner-earnings margin (current margins of the metric modes), the
           analyst's metric pair (growth metric G, profit metric P), target margin, growth-path settings
           (horizon H, high-growth years M, fade), base revenue, base value of G, historical growth of G,
           terminal growth, historical 5-year revenue CAGR, historical ROIC.
Level:     1 Code (deterministic arithmetic, one right answer; no LLM).
Inputs:    Fundamentals (B2) with N+1 fiscal years; averaging window N (I4); terminal growth (I5);
           competitive advantage period cap_years (0–20, analyst slider; McKinsey continuing value in B5);
           optional analyst overrides {ebit_margin, tax_rate, da_pct, capex_pct, nwc_pct, fcf_margin, oe_margin};
           keyword-only metric-mode settings (SPEC "Metric modes, target margin and growth path settings"):
           growth_metric ∈ {revenue, ebit, fcf, oe}, profit_metric ∈ {ebit_margin, fcf_margin, oe_margin},
           target_margin (None = current margin of P), horizon ∈ {5, 10}, high_growth_years M (1 ≤ M ≤ H),
           fade (False → M = H, constant g).
Outputs:   Assumptions — every value a DataPoint with SourceRef ("derived", "analyst override" or
           "analyst assumption"), per-year ratios in yearly_ratios (for the Excel sheet, incl. "roic",
           "fcf_margin", "oe_margin" when computable), historical ROIC, cap_years, flags, horizon, high_growth_years,
           growth_metric, profit_metric, fcf_margin, oe_margin, target_margin, base_metric, hist_growth_metric,
           hist_growth_years.
Margins:   fcf_margin_y = FCFF_y / Rev_y, FCFF_y = EBIT_y × (1 − tax used) + DA_y − Capex_y − (NWC_y − NWC_{y−1})
           (tax used = after clamp / override; needs NWC of the year before the window).
           oe_margin_y = NetIncome_y / Rev_y (owner earnings ≈ net income, maintenance capex assumed = D&A).
           Each = mean over the window; None if not computable and not needed (no flag). Needed (P or G uses it)
           and missing → MissingDataError ("net income" for OE, the missing line for FCF).
Target:    target_margin None → DataPoint = current margin of P, SourceRef("derived", note "default = current");
           else the analyst value, SourceRef("analyst assumption") (+ flag if ≠ current). Analyst targets must
           lie in (−100%, 100%) and, for ebit_margin / oe_margin, be > 0 (RdcfError).
Base of G: revenue_0 (= base revenue), EBIT_0, FCFF_0 (formula above, base FY), NetIncome_0.
           G ≠ revenue and base ≤ 0 → NegativeEconomicsError("base <metric> ≤ 0: growth in % is undefined —
           choose Revenue as the growth metric"). G ≠ revenue also needs G's own margin to stay > 0 along the
           path (current, and the target if G's margin is P) because revenue is derived as X_t / margin_t.
Hist. G:   revenue → hist_cagr_5y, 5 years; ebit / fcf / oe → CAGR from the first to the last FY of the
           averaging window (N − 1 years); None (+ flag) if either end ≤ 0 or N = 1.
ROIC:      historical ROIC (SPEC B5 "Historical ROIC"): for each FY y in the window
           IC_y = equity_y + debt_y − cash_y − st_investments_y (FY end; st_investments missing → 0),
           NOPAT_y = EBIT_y × (1 − tax rate used by the model, after clamp/override),
           ROIC_y = NOPAT_y / ((IC_{y−1} + IC_y) / 2); historical ROIC = mean. Equity / debt / cash missing
           in a needed year or average IC ≤ 0 → None + flag "Historical ROIC n/a (reason): ..." (never a stop).
           cap_years > 0 with P ≠ ebit_margin → forced to 0 + flag (Gordon terminal value in those modes);
           cap_years > 0 with ROIC None or ≤ 0 → cap_years forced to 0 + flag.
Failure:   - MissingDataError if a fiscal year needed for an average lacks a required line.
           - NegativeEconomicsError, checked on the final values used by the model (after overrides):
             P = ebit_margin (unchanged): EBIT margin <= 0, or base-year FCFF at g = 0
             (Rev0*m*(1-t) + Rev0*da - Rev0*capex, delta NWC = 0) <= 0.
             P = fcf_margin / oe_margin (design choice): refused only if BOTH the current margin and the
             target margin are <= 0 (a positive target alone makes the valued flow positive by year M).
             G ≠ revenue: base value <= 0, or G's margin <= 0 along the path (see "Base of G").
           - Tax rate average < 0 or > 0.35 (or undefined because pretax = 0) -> 0.25 used + flag.
           - RdcfError for an unknown override key, an invalid averaging window, cap_years not an
             integer in [0, 20], an unknown growth / profit metric, horizon not in {5, 10}, M outside
             [1, H] (fade on), fade not a bool, or an invalid target margin.
Spec:      SPEC.md sections "B3 assumptions" and "Metric modes, target margin and growth path settings".
"""
from __future__ import annotations

from typing import Optional

from rdcf import config
from rdcf.models import (
    Assumptions,
    DataPoint,
    Fundamentals,
    MissingDataError,
    NegativeEconomicsError,
    RdcfError,
    SourceRef,
)

COMPONENT_ID = "B3"
MAX_CAP_YEARS = 20

OVERRIDE_KEYS = ("ebit_margin", "tax_rate", "da_pct", "capex_pct", "nwc_pct")
ALL_OVERRIDE_KEYS = OVERRIDE_KEYS + ("fcf_margin", "oe_margin")   # current-margin overrides of the metric modes

GROWTH_METRICS = ("revenue", "ebit", "fcf", "oe")
PROFIT_METRICS = ("ebit_margin", "fcf_margin", "oe_margin")
HORIZONS = (5, 10)
METRIC_MARGIN = {"ebit": "ebit_margin", "fcf": "fcf_margin", "oe": "oe_margin"}   # growth metric -> its margin
METRIC_NAMES = {"revenue": "revenue", "ebit": "EBIT", "fcf": "FCFF", "oe": "owner earnings (net income)"}
METRIC_LABELS = {"ebit_margin": "EBIT margin", "fcf_margin": "FCFF margin", "oe_margin": "owner-earnings margin"}
NET_INCOME_CONCEPTS = ["NetIncomeLoss", "ProfitLoss"]

# ratio name -> (numerator item, denominator item, human description)
_RATIOS = {
    "ebit_margin": ("ebit", "revenue", "EBIT / Revenue"),
    "tax_rate": ("tax", "pretax", "Income tax expense / Pretax income"),
    "da_pct": ("da", "revenue", "D&A / Revenue"),
    "capex_pct": ("capex", "revenue", "Capex / Revenue"),
    "nwc_pct": ("nwc", "revenue", "NWC / Revenue"),
}


def _value(fund: Fundamentals, item: str, fy: int) -> float:
    series = fund.annual.get(item, {})
    dp = series.get(fy)
    if dp is None:
        raise MissingDataError(item, [], fy, detail=f"[{COMPONENT_ID}] needed for the averaging window.")
    return float(dp.value)


def base_fcff(base_revenue: float, ebit_margin: float, tax_rate: float, da_pct: float, capex_pct: float) -> float:
    """Base-year FCFF at g = 0 (delta NWC = 0)."""
    return base_revenue * ebit_margin * (1 - tax_rate) + base_revenue * da_pct - base_revenue * capex_pct


def build(
    fund: Fundamentals,
    averaging_years: int = config.DEFAULT_AVERAGING_YEARS,
    terminal_growth: float = config.DEFAULT_TERMINAL_GROWTH,
    overrides: Optional[dict[str, float]] = None,
    cap_years: int = 0,
    *,
    growth_metric: str = "revenue",
    profit_metric: str = "ebit_margin",
    target_margin: Optional[float] = None,
    horizon: int = config.DEFAULT_HORIZON,
    high_growth_years: int = config.HIGH_GROWTH_YEARS,
    fade: bool = True,
) -> Assumptions:
    overrides = dict(overrides or {})
    if isinstance(cap_years, bool) or not isinstance(cap_years, int) or not (0 <= cap_years <= MAX_CAP_YEARS):
        raise RdcfError(f"[{COMPONENT_ID}] Competitive advantage period must be a whole number of years between 0 "
                        f"and {MAX_CAP_YEARS} (got {cap_years!r}).")
    if growth_metric not in GROWTH_METRICS:
        raise RdcfError(f"[{COMPONENT_ID}] Unknown growth metric {growth_metric!r}. "
                        f"Allowed: {', '.join(GROWTH_METRICS)}.")
    if profit_metric not in PROFIT_METRICS:
        raise RdcfError(f"[{COMPONENT_ID}] Unknown profit metric {profit_metric!r}. "
                        f"Allowed: {', '.join(PROFIT_METRICS)}.")
    if isinstance(horizon, bool) or horizon not in HORIZONS:
        raise RdcfError(f"[{COMPONENT_ID}] Forecast horizon must be one of {', '.join(map(str, HORIZONS))} years "
                        f"(got {horizon!r}).")
    if not isinstance(fade, bool):
        raise RdcfError(f"[{COMPONENT_ID}] Fade must be on or off (True/False), got {fade!r}.")
    if fade:
        if isinstance(high_growth_years, bool) or not isinstance(high_growth_years, int) \
                or not (1 <= high_growth_years <= horizon):
            raise RdcfError(f"[{COMPONENT_ID}] High-growth years M must be a whole number between 1 and the horizon "
                            f"{horizon} (got {high_growth_years!r}).")
        m_years = high_growth_years
    else:
        m_years = horizon                       # fade off: constant g over the whole horizon
    if target_margin is not None:
        try:
            target_margin = float(target_margin)
        except (TypeError, ValueError):
            raise RdcfError(f"[{COMPONENT_ID}] Target margin must be a number (got {target_margin!r}).") from None
        if not (-1.0 < target_margin < 1.0):
            raise RdcfError(f"[{COMPONENT_ID}] Target margin {target_margin:.2%} must lie between -100% and 100%.")
        if profit_metric in ("ebit_margin", "oe_margin") and target_margin <= 0:
            raise RdcfError(f"[{COMPONENT_ID}] Target {METRIC_LABELS[profit_metric]} {target_margin:.2%} must be "
                            f"above 0 (a non-positive {METRIC_LABELS[profit_metric]} is out of scope).")
    unknown = set(overrides) - set(ALL_OVERRIDE_KEYS)
    if unknown:
        raise RdcfError(f"[{COMPONENT_ID}] Unknown override(s): {', '.join(sorted(unknown))}. "
                        f"Allowed: {', '.join(ALL_OVERRIDE_KEYS)}.")
    if averaging_years < 1:
        raise RdcfError(f"[{COMPONENT_ID}] Averaging window must be >= 1 year (got {averaging_years}).")
    years = sorted(fund.fiscal_years)
    if len(years) < averaging_years:
        raise MissingDataError(
            "fiscal years", [], None,
            detail=f"[{COMPONENT_ID}] Need {averaging_years} fiscal years with complete data, have {len(years)}.",
        )
    window = years[-averaging_years:]
    base_year = window[-1]
    span = f"FY{window[0]}–FY{window[-1]}" if len(window) > 1 else f"FY{window[0]}"
    flags: list[str] = []
    needs_oe = profit_metric == "oe_margin" or growth_metric == "oe"
    needs_fcf = profit_metric == "fcf_margin" or growth_metric == "fcf"

    yearly: dict[str, dict[int, float]] = {}
    averages: dict[str, Optional[float]] = {}
    for name, (num, den, desc) in _RATIOS.items():
        per_year: dict[int, float] = {}
        undefined = False
        for fy in window:
            n, d = _value(fund, num, fy), _value(fund, den, fy)
            if d == 0:
                if name == "tax_rate":
                    undefined = True
                    continue
                raise MissingDataError(den, [], fy, detail=f"[{COMPONENT_ID}] {den} is zero; {desc} undefined.")
            per_year[fy] = n / d
        yearly[name] = per_year
        averages[name] = None if undefined else sum(per_year.values()) / len(per_year)

    def _derived(name: str, value: float, note: str = "", desc: Optional[str] = None) -> DataPoint:
        desc = desc or _RATIOS[name][2]
        return DataPoint(
            name=name, value=value, unit="rate",
            source=SourceRef(source="derived",
                             description=f"{averaging_years}y average {span} of {desc}",
                             note=note),
            fiscal_year=base_year,
        )

    def _override(name: str, dp: Optional[DataPoint]) -> Optional[DataPoint]:
        if name not in overrides:
            return dp
        computed = None if dp is None else dp.value
        note = ("computed value n/a" if computed is None
                else f"computed value {computed:.6f} ({averaging_years}y average {span}) replaced")
        new = DataPoint(
            name=name, value=float(overrides[name]), unit="rate",
            source=SourceRef(source="analyst override", description=f"{name} set by analyst", note=note),
            fiscal_year=base_year,
        )
        shown = "n/a" if computed is None else f"{computed:.4f}"
        flags.append(f"{name} overridden by analyst: {new.value:.4f} (computed {shown})")
        return new

    values: dict[str, DataPoint] = {}
    for name in OVERRIDE_KEYS:
        avg = averages[name]
        if name == "tax_rate":
            lo, hi = config.TAX_RATE_BOUNDS
            if avg is None or avg < lo or avg > hi:
                shown = "undefined (pretax income = 0)" if avg is None else f"{avg:.4f}"
                flags.append(f"tax rate out of range ({shown}), {config.TAX_RATE_FALLBACK:.0%} used")
                dp = _derived(name, config.TAX_RATE_FALLBACK,
                              note=f"computed average {shown} outside [{lo}, {hi}] -> fallback {config.TAX_RATE_FALLBACK}")
            else:
                dp = _derived(name, avg)
        else:
            dp = _derived(name, avg)
        values[name] = _override(name, dp)

    base_rev = fund.annual["revenue"][base_year]
    tax_used = values["tax_rate"].value

    # ---- FCFF margin (needs NWC of the year before the window) ----
    fcff_y: dict[int, float] = {}
    fcf_dp: Optional[DataPoint] = None
    try:
        for fy in window:
            fcff_y[fy] = fcff_actual(fund, fy, tax_used)
        yearly["fcf_margin"] = {fy: fcff_y[fy] / _value(fund, "revenue", fy) for fy in window}
        fcf_dp = _derived("fcf_margin", sum(yearly["fcf_margin"].values()) / len(window),
                          desc="FCFF / Revenue, FCFF = EBIT × (1 − tax used) + D&A − Capex − ΔNWC")
    except MissingDataError:
        if needs_fcf:
            raise
        fcff_y = {}
    fcf_dp = _override("fcf_margin", fcf_dp)

    # ---- owner-earnings margin (≈ net income; maintenance capex assumed = D&A) ----
    ni_series = fund.annual.get("net_income", {})
    missing_ni = [fy for fy in window if ni_series.get(fy) is None]
    oe_dp: Optional[DataPoint] = None
    if missing_ni:
        if needs_oe:
            raise MissingDataError(
                "net income", ["us-gaap:" + c for c in NET_INCOME_CONCEPTS], max(missing_ni),
                detail=f"[{COMPONENT_ID}] Owner-earnings mode needs net income for every year of the averaging "
                       f"window ({span}).")
    else:
        yearly["oe_margin"] = {fy: float(ni_series[fy].value) / _value(fund, "revenue", fy) for fy in window}
        oe_dp = _derived("oe_margin", sum(yearly["oe_margin"].values()) / len(window),
                         desc="Net income / Revenue (owner earnings ≈ net income; maintenance capex assumed = D&A)")
    oe_dp = _override("oe_margin", oe_dp)

    current = {"ebit_margin": values["ebit_margin"], "fcf_margin": fcf_dp, "oe_margin": oe_dp}
    m0_dp = current[profit_metric]
    m0 = m0_dp.value
    if target_margin is None:
        target_dp = DataPoint(
            name="target_margin", value=m0, unit="rate",
            source=SourceRef(source="derived",
                             description=f"target {METRIC_LABELS[profit_metric]} = current {m0:.4%} "
                                         f"(default = current: constant margin)",
                             note="default = current"),
            fiscal_year=base_year)
    else:
        target_dp = DataPoint(
            name="target_margin", value=target_margin, unit="rate",
            source=SourceRef(source="analyst assumption",
                             description=f"target {METRIC_LABELS[profit_metric]}, reached linearly by year "
                                         f"{m_years} (current {m0:.4%})"),
            fiscal_year=base_year)
        if abs(target_margin - m0) > 1e-12:
            flags.append(f"target {METRIC_LABELS[profit_metric]} set by analyst: {target_margin:.2%} by year "
                         f"{m_years} (current {m0:.2%})")
    m_star = target_dp.value

    # ---- negative-economics checks (on the final values used by the model) ----
    if profit_metric == "ebit_margin":
        m = values["ebit_margin"].value
        if m <= 0:
            raise NegativeEconomicsError(
                f"[{COMPONENT_ID}] Average EBIT margin {m:.2%} ({span}) is not positive: a reverse DCF on revenue "
                f"growth has no meaningful solution. Out of scope for v1.")
        fcff0 = base_fcff(base_rev.value, m, tax_used, values["da_pct"].value, values["capex_pct"].value)
        if fcff0 <= 0:
            raise NegativeEconomicsError(
                f"[{COMPONENT_ID}] Base-year FCFF at zero growth is not positive ({fcff0:,.1f} $mm = "
                f"Rev0 × margin × (1 − tax) + Rev0 × D&A% − Rev0 × capex%): a reverse DCF on revenue growth "
                f"has no meaningful solution. Out of scope for v1.")
    elif m0 <= 0 and m_star <= 0:
        raise NegativeEconomicsError(
            f"[{COMPONENT_ID}] Current {METRIC_LABELS[profit_metric]} {m0:.2%} ({span}) and target {m_star:.2%} "
            f"are both not positive: the valued flow is never positive, a reverse DCF has no meaningful solution.")

    # ---- base value of the growth metric ----
    base_metric = _base_metric(fund, growth_metric, base_year, base_rev, fcff_y, span)
    if growth_metric != "revenue":
        label = METRIC_NAMES[growth_metric]
        if base_metric.value <= 0:
            raise NegativeEconomicsError(
                f"[{COMPONENT_ID}] base {label} ≤ 0 ({base_metric.value:,.1f} $mm, FY{base_year}): growth in % is "
                f"undefined — choose Revenue as the growth metric.")
        # revenue is derived as X_t / margin_X_t: that margin must stay positive along the path
        own = METRIC_MARGIN[growth_metric]
        m_x0 = current[own].value
        path_end = m_star if own == profit_metric else m_x0
        if m_x0 <= 0 or path_end <= 0:
            raise NegativeEconomicsError(
                f"[{COMPONENT_ID}] {METRIC_LABELS[own]} must stay positive to derive revenue from {label} "
                f"(current {m_x0:.2%}, end of path {path_end:.2%}) — choose Revenue as the growth metric.")

    # ---- historical growth ----
    hist: Optional[float] = None
    old = fund.revenue_5y_ago
    if old is None or old.value is None or old.value <= 0 or base_rev.value <= 0:
        flags.append("5-year historical growth not available")
    else:
        hist = (base_rev.value / old.value) ** (1 / 5) - 1
    if growth_metric == "revenue":
        hist_g, hist_years = hist, (5 if hist is not None else None)
    else:
        hist_g, hist_years, why = _window_cagr(fund, growth_metric, window, fcff_y)
        if hist_g is None:
            flags.append(f"historical {METRIC_NAMES[growth_metric]} growth n/a ({why})")

    tg_source = SourceRef(
        source="analyst assumption",
        description="terminal growth (I5)" + (" — tool default" if terminal_growth == config.DEFAULT_TERMINAL_GROWTH else " — set by analyst"),
    )

    roic, roic_yearly, reason = historical_roic(fund, window, tax_used)
    roic_dp: Optional[DataPoint] = None
    if roic is None:
        flags.append(f"Historical ROIC n/a ({reason}): competitive-advantage period not available")
    else:
        yearly["roic"] = roic_yearly
        roic_dp = DataPoint(
            name="historical_roic", value=roic, unit="rate",
            source=SourceRef(source="derived",
                             description=f"{len(window)}y average of NOPAT / avg invested capital "
                                         f"(equity + debt − cash − ST investments), {span}"),
            fiscal_year=base_year,
        )
    if cap_years > 0 and profit_metric != "ebit_margin":
        flags.append(f"Competitive advantage period set to 0 years (requested {cap_years}): it applies only to "
                     f"the EBIT-margin mode (terminal value here is a Gordon growth value)")
        cap_years = 0
    if cap_years > 0 and (roic_dp is None or roic_dp.value <= 0):
        why = "historical ROIC n/a" if roic_dp is None else f"historical ROIC {roic_dp.value:.2%} ≤ 0"
        flags.append(f"Competitive advantage period set to 0 years (requested {cap_years}): {why}")
        cap_years = 0

    return Assumptions(
        averaging_years=averaging_years,
        horizon=horizon,
        high_growth_years=m_years,
        base_year=base_year,
        base_revenue=base_rev,
        ebit_margin=values["ebit_margin"],
        tax_rate=values["tax_rate"],
        da_pct=values["da_pct"],
        capex_pct=values["capex_pct"],
        nwc_pct=values["nwc_pct"],
        terminal_growth=DataPoint(name="terminal_growth", value=float(terminal_growth), unit="rate", source=tg_source),
        hist_cagr_5y=hist,
        yearly_ratios=yearly,
        flags=flags,
        historical_roic=roic_dp,
        cap_years=cap_years,
        growth_metric=growth_metric,
        profit_metric=profit_metric,
        fcf_margin=fcf_dp,
        oe_margin=oe_dp,
        target_margin=target_dp,
        base_metric=base_metric,
        hist_growth_metric=hist_g,
        hist_growth_years=hist_years,
    )


def fcff_actual(fund: Fundamentals, fy: int, tax_rate: float) -> float:
    """Historical FCFF of FY `fy`: EBIT × (1 − tax) + D&A − Capex − (NWC_fy − NWC_{fy−1}). Raises MissingDataError."""
    return (_value(fund, "ebit", fy) * (1 - tax_rate) + _value(fund, "da", fy) - _value(fund, "capex", fy)
            - (_value(fund, "nwc", fy) - _value(fund, "nwc", fy - 1)))


def _metric_value(fund: Fundamentals, metric: str, fy: int, fcff_y: dict[int, float]) -> float:
    if metric == "revenue":
        return _value(fund, "revenue", fy)
    if metric == "ebit":
        return _value(fund, "ebit", fy)
    if metric == "fcf":
        return fcff_y[fy]
    return float(fund.annual["net_income"][fy].value)          # "oe": presence checked by the caller


def _base_metric(fund: Fundamentals, metric: str, base_year: int, base_rev: DataPoint,
                 fcff_y: dict[int, float], span: str) -> DataPoint:
    if metric == "revenue":
        return base_rev
    if metric == "ebit":
        return fund.annual["ebit"][base_year]
    if metric == "oe":
        return fund.annual["net_income"][base_year]
    return DataPoint(
        name="fcff", value=fcff_y[base_year], unit="$mm",
        source=SourceRef(source="derived",
                         description=f"FCFF FY{base_year} = EBIT × (1 − tax used) + D&A − Capex − (NWC FY{base_year} "
                                     f"− NWC FY{base_year - 1})"),
        fiscal_year=base_year)


def _window_cagr(fund: Fundamentals, metric: str, window: list[int], fcff_y: dict[int, float]
                 ) -> tuple[Optional[float], Optional[int], str]:
    """CAGR of `metric` from the first to the last FY of the averaging window; None if either end ≤ 0."""
    n = window[-1] - window[0]
    if n <= 0:
        return None, None, "averaging window of one year"
    first, last = (_metric_value(fund, metric, fy, fcff_y) for fy in (window[0], window[-1]))
    if first <= 0 or last <= 0:
        return None, None, f"FY{window[0]} {first:,.0f} / FY{window[-1]} {last:,.0f} $mm: an end is ≤ 0"
    return (last / first) ** (1 / n) - 1, n, ""


def historical_roic(fund: Fundamentals, window: list[int], tax_rate: float
                    ) -> tuple[Optional[float], dict[int, float], str]:
    """(mean ROIC, {fy: ROIC_y}, reason if n/a). Needs IC for every FY in `window` and the FY before it."""
    def ic(fy: int) -> tuple[Optional[float], str]:
        parts = {}
        for item in ("equity", "debt", "cash"):
            dp = fund.annual.get(item, {}).get(fy)
            if dp is None or dp.value is None:
                return None, f"{item} FY{fy} not reported"
            parts[item] = float(dp.value)
        sti = fund.annual.get("st_investments", {}).get(fy)
        sti_v = 0.0 if sti is None or sti.value is None else float(sti.value)
        return parts["equity"] + parts["debt"] - parts["cash"] - sti_v, ""

    if not window:
        return None, {}, "no fiscal years"
    ics: dict[int, float] = {}
    for fy in [window[0] - 1] + list(window):
        v, why = ic(fy)
        if v is None:
            return None, {}, why
        ics[fy] = v
    yearly: dict[int, float] = {}
    for fy in window:
        avg_ic = (ics[fy - 1] + ics[fy]) / 2
        if avg_ic <= 0:
            return None, {}, f"average invested capital FY{fy} = {avg_ic:,.0f} $mm ≤ 0"
        yearly[fy] = _value(fund, "ebit", fy) * (1 - tax_rate) / avg_ic
    return sum(yearly.values()) / len(yearly), yearly, ""
