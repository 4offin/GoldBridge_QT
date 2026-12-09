"""B3 — Assumptions (averages and checks).

Purpose:   turn extracted fundamentals into the operating assumptions of the DCF model:
           EBIT margin, tax rate, D&A %, capex %, NWC % (each = mean over the last N fiscal
           years), base revenue, terminal growth, historical 5-year revenue CAGR.
Level:     1 Code (deterministic arithmetic, one right answer; no LLM).
Inputs:    Fundamentals (B2) with N+1 fiscal years; averaging window N (I4); terminal growth (I5);
           competitive advantage period cap_years (0–20, analyst slider; McKinsey continuing value in B5);
           optional analyst overrides {ebit_margin, tax_rate, da_pct, capex_pct, nwc_pct}.
Outputs:   Assumptions — every value a DataPoint with SourceRef ("derived" or "analyst override"),
           per-year ratios in yearly_ratios (for the Excel sheet, incl. "roic"), historical ROIC, cap_years, flags,
           horizon = config.DEFAULT_HORIZON (10), high_growth_years = config.HIGH_GROWTH_YEARS (3) (B5 growth path).
ROIC:      historical ROIC (SPEC B5 "Historical ROIC"): for each FY y in the window
           IC_y = equity_y + debt_y − cash_y − st_investments_y (FY end; st_investments missing → 0),
           NOPAT_y = EBIT_y × (1 − tax rate used by the model, after clamp/override),
           ROIC_y = NOPAT_y / ((IC_{y−1} + IC_y) / 2); historical ROIC = mean. Equity / debt / cash missing
           in a needed year or average IC ≤ 0 → None + flag "Historical ROIC n/a (reason): ..." (never a stop).
           cap_years > 0 with ROIC None or ≤ 0 → cap_years forced to 0 + flag.
Failure:   - MissingDataError if a fiscal year needed for an average lacks a required line.
           - NegativeEconomicsError if the EBIT margin <= 0 or the base-year FCFF at g = 0
             (Rev0*m*(1-t) + Rev0*da - Rev0*capex, delta NWC = 0) <= 0. Checked on the final
             values used by the model (i.e. after overrides).
           - Tax rate average < 0 or > 0.35 (or undefined because pretax = 0) -> 0.25 used + flag.
           - RdcfError for an unknown override key, an invalid averaging window, or cap_years not an
             integer in [0, 20].
Spec:      SPEC.md section "B3 assumptions".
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
) -> Assumptions:
    overrides = dict(overrides or {})
    if isinstance(cap_years, bool) or not isinstance(cap_years, int) or not (0 <= cap_years <= MAX_CAP_YEARS):
        raise RdcfError(f"[{COMPONENT_ID}] Competitive advantage period must be a whole number of years between 0 "
                        f"and {MAX_CAP_YEARS} (got {cap_years!r}).")
    unknown = set(overrides) - set(OVERRIDE_KEYS)
    if unknown:
        raise RdcfError(f"[{COMPONENT_ID}] Unknown override(s): {', '.join(sorted(unknown))}. "
                        f"Allowed: {', '.join(OVERRIDE_KEYS)}.")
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

    def _derived(name: str, value: float, note: str = "") -> DataPoint:
        desc = _RATIOS[name][2]
        return DataPoint(
            name=name, value=value, unit="rate",
            source=SourceRef(source="derived",
                             description=f"{averaging_years}y average {span} of {desc}",
                             note=note),
            fiscal_year=base_year,
        )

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
        if name in overrides:
            computed = dp.value
            dp = DataPoint(
                name=name, value=float(overrides[name]), unit="rate",
                source=SourceRef(source="analyst override",
                                 description=f"{name} set by analyst",
                                 note=f"computed value {computed:.6f} ({averaging_years}y average {span}) replaced"),
                fiscal_year=base_year,
            )
            flags.append(f"{name} overridden by analyst: {dp.value:.4f} (computed {computed:.4f})")
        values[name] = dp

    base_rev = fund.annual["revenue"][base_year]

    m = values["ebit_margin"].value
    if m <= 0:
        raise NegativeEconomicsError(
            f"[{COMPONENT_ID}] Average EBIT margin {m:.2%} ({span}) is not positive: a reverse DCF on revenue "
            f"growth has no meaningful solution. Out of scope for v1.")
    fcff0 = base_fcff(base_rev.value, m, values["tax_rate"].value, values["da_pct"].value, values["capex_pct"].value)
    if fcff0 <= 0:
        raise NegativeEconomicsError(
            f"[{COMPONENT_ID}] Base-year FCFF at zero growth is not positive ({fcff0:,.1f} $mm = "
            f"Rev0 × margin × (1 − tax) + Rev0 × D&A% − Rev0 × capex%): a reverse DCF on revenue growth "
            f"has no meaningful solution. Out of scope for v1.")

    hist: Optional[float] = None
    old = fund.revenue_5y_ago
    if old is None or old.value is None or old.value <= 0 or base_rev.value <= 0:
        flags.append("5-year historical growth not available")
    else:
        hist = (base_rev.value / old.value) ** (1 / 5) - 1

    tg_source = SourceRef(
        source="analyst assumption",
        description="terminal growth (I5)" + (" — tool default" if terminal_growth == config.DEFAULT_TERMINAL_GROWTH else " — set by analyst"),
    )

    roic, roic_yearly, reason = historical_roic(fund, window, values["tax_rate"].value)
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
    if cap_years > 0 and (roic_dp is None or roic_dp.value <= 0):
        why = "historical ROIC n/a" if roic_dp is None else f"historical ROIC {roic_dp.value:.2%} ≤ 0"
        flags.append(f"Competitive advantage period set to 0 years (requested {cap_years}): {why}")
        cap_years = 0

    return Assumptions(
        averaging_years=averaging_years,
        horizon=config.DEFAULT_HORIZON,
        high_growth_years=config.HIGH_GROWTH_YEARS,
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
    )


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
