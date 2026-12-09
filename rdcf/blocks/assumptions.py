"""B3 — Assumptions (averages and checks).

Purpose:   turn extracted fundamentals into the operating assumptions of the DCF model:
           EBIT margin, tax rate, D&A %, capex %, NWC % (each = mean over the last N fiscal
           years), base revenue, terminal growth, historical 5-year revenue CAGR.
Level:     1 Code (deterministic arithmetic, one right answer; no LLM).
Inputs:    Fundamentals (B2) with N+1 fiscal years; averaging window N (I4); terminal growth (I5);
           optional terminal ROIC (return on new capital after year H; None = WACC, set in B5);
           optional analyst overrides {ebit_margin, tax_rate, da_pct, capex_pct, nwc_pct}.
Outputs:   Assumptions — every value a DataPoint with SourceRef ("derived" or "analyst override"),
           per-year ratios in yearly_ratios (for the Excel sheet), flags.
Failure:   - MissingDataError if a fiscal year needed for an average lacks a required line.
           - NegativeEconomicsError if the EBIT margin <= 0 or the base-year FCFF at g = 0
             (Rev0*m*(1-t) + Rev0*da - Rev0*capex, delta NWC = 0) <= 0. Checked on the final
             values used by the model (i.e. after overrides).
           - Tax rate average < 0 or > 0.35 (or undefined because pretax = 0) -> 0.25 used + flag.
           - RdcfError for an unknown override key, an invalid averaging window, or a terminal ROIC
             outside (0, 1).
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
    terminal_roic: Optional[float] = None,
) -> Assumptions:
    overrides = dict(overrides or {})
    if terminal_roic is not None and not (0 < terminal_roic < 1):
        raise RdcfError(f"[{COMPONENT_ID}] Terminal ROIC must be between 0% and 100% (got {terminal_roic:.2%}). "
                        f"Leave it empty to use WACC.")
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

    roic_dp: Optional[DataPoint] = None
    if terminal_roic is not None:
        roic_dp = DataPoint(name="terminal_roic", value=float(terminal_roic), unit="rate",
                            source=SourceRef(source="analyst assumption",
                                             description="Return on new capital in terminal period"))

    return Assumptions(
        averaging_years=averaging_years,
        horizon=config.DEFAULT_HORIZON,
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
        terminal_roic=roic_dp,
    )
