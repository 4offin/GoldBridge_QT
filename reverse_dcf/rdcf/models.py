"""Shared data contracts for all Reverse DCF components (see SPEC.md).

Every component imports from here; do not redefine these types elsewhere.
"""
from __future__ import annotations

from dataclasses import dataclass, field, asdict
from datetime import date
from typing import Optional


# ---------- errors (each carries a message suitable for the analyst) ----------
class RdcfError(Exception):
    """Base error; str(e) is shown to the analyst."""


class ScopeError(RdcfError):
    """Request is outside the tool's scope (financials, foreign filer, unknown ticker, ...)."""


class MissingDataError(RdcfError):
    def __init__(self, item: str, tried_concepts: list[str], fiscal_year: Optional[int] = None, detail: str = ""):
        self.item, self.tried_concepts, self.fiscal_year = item, tried_concepts, fiscal_year
        fy = f" for FY{fiscal_year}" if fiscal_year else ""
        super().__init__(
            f"Required data missing: '{item}'{fy}. Tried XBRL concepts: {', '.join(tried_concepts) or '-'}. "
            f"v1 stops instead of filling the gap. {detail}".strip()
        )


class NegativeEconomicsError(RdcfError):
    """Average EBIT margin or base-year FCFF is not positive: reverse DCF on revenue growth has no meaningful solution."""


class SolveError(RdcfError):
    """Solver could not bracket a solution."""


class SourceError(RdcfError):
    """A data source could not be reached or returned unusable data."""


# ---------- provenance ----------
@dataclass
class SourceRef:
    source: str                      # "SEC XBRL", "Damodaran betas.xls", "FRED DGS10", "Yahoo Finance", "analyst override", "derived"
    description: str                 # human-readable, e.g. "us-gaap:Revenues, 10-K FY2025"
    url: str = ""
    retrieved_at: str = ""           # ISO timestamp of download (or cache file time)
    concept: str = ""                # XBRL concept / series / column name
    form: str = ""                   # 10-K, 10-Q, ...
    accession: str = ""
    filed: str = ""                  # YYYY-MM-DD
    period_end: str = ""             # YYYY-MM-DD
    period_start: str = ""           # YYYY-MM-DD for duration facts
    note: str = ""                   # e.g. "not reported -> 0", "restated; earlier value 123"


@dataclass
class DataPoint:
    name: str                        # internal item name, e.g. "revenue"
    value: float                     # $mm, mm shares, or decimal rate
    unit: str                        # "$mm", "mm shares", "rate", "x"
    source: SourceRef
    fiscal_year: Optional[int] = None


@dataclass
class Conflict:
    name: str
    fiscal_year: Optional[int]
    period_end: str
    used: DataPoint
    others: list[DataPoint]


@dataclass
class CompanyInfo:
    ticker: str
    cik: int
    name: str
    sic: str
    sic_description: str
    fiscal_year_end: str             # "MMDD" from submissions
    exchanges: list[str] = field(default_factory=list)
    source: Optional[SourceRef] = None


@dataclass
class Fundamentals:
    company: CompanyInfo
    fiscal_years: list[int]                              # ascending, the years with complete data
    annual: dict[str, dict[int, DataPoint]]              # item -> fiscal year -> value. items: revenue, ebit, pretax, tax, da, capex, nwc, debt, interest
    latest: dict[str, DataPoint]                         # latest balance sheet: debt, cash, st_investments, diluted_shares
    components: dict[str, list[DataPoint]] = field(default_factory=dict)  # breakdown of sums, e.g. "debt_latest", "nwc_FY2025"
    revenue_5y_ago: Optional[DataPoint] = None
    basis: str = "annual"                                 # "quarterly" (TTM base, 8-quarter ratios) | "annual" (fallback)
    quarters: list[str] = field(default_factory=list)     # quarter-end dates, ascending (last 9 incl. the extra one)
    quarterly: dict[str, dict[str, DataPoint]] = field(default_factory=dict)  # item -> quarter end -> value
    ttm: dict[str, DataPoint] = field(default_factory=dict)  # item -> sum of the last 4 quarters (flows)
    conflicts: list[Conflict] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


@dataclass
class MarketInputs:
    valuation_date: date
    price: DataPoint                 # $ per share
    rf: DataPoint                    # decimal
    erp: DataPoint                   # decimal
    industry: str
    unlevered_beta: DataPoint        # Damodaran cash-corrected unlevered beta
    industry_firms: int


@dataclass
class Assumptions:
    averaging_years: int
    horizon: int                      # 10 (explicit forecast years)
    base_year: int
    base_revenue: DataPoint
    ebit_margin: DataPoint
    tax_rate: DataPoint
    da_pct: DataPoint
    capex_pct: DataPoint
    nwc_pct: DataPoint
    terminal_growth: DataPoint
    hist_cagr_5y: Optional[float]
    yearly_ratios: dict[str, dict[int, float]] = field(default_factory=dict)  # ratio name -> fy -> value (for Excel)
    flags: list[str] = field(default_factory=list)
    # Historical ROIC = mean over the averaging window of NOPAT_y / average invested capital
    # (equity + debt − cash − ST investments). None = not computable (e.g. equity not reported, IC ≤ 0): no stop.
    historical_roic: Optional[DataPoint] = None
    # Competitive advantage period after year H (McKinsey continuing value): years the company keeps earning
    # historical_roic on new investment. 0 = returns fall to WACC right after year H (TV = NOPAT_{H+1} / WACC).
    cap_years: int = 0
    high_growth_years: int = 3        # years at the solved growth g, then linear fade to g_T by `horizon`
    # ---- analyst-selected metric pair (SPEC "Metric modes") ----
    growth_metric: str = "revenue"    # "revenue" | "ebit" | "fcf" | "oe"   (what grows at the solved g)
    profit_metric: str = "ebit_margin"  # "ebit_margin" | "fcf_margin" | "oe_margin"  (which margin; defines the flow valued)
    fcf_margin: Optional[DataPoint] = None   # current FCFF / revenue (averaging-window mean)
    oe_margin: Optional[DataPoint] = None    # current owner earnings (≈ net income) / revenue (window mean)
    target_margin: Optional[DataPoint] = None  # target of the profit metric, reached linearly by year M; default = current
    base_metric: Optional[DataPoint] = None  # base-year value of the growth metric (revenue, EBIT, FCFF or net income)
    hist_growth_metric: Optional[float] = None  # historical CAGR of the growth metric (revenue: 5y; others: window)
    hist_growth_years: Optional[int] = None     # years that CAGR spans
    basis: str = "annual"                       # "quarterly" | "annual"
    base_period_end: str = ""                   # YYYY-MM-DD of the base (TTM end or FY end)


@dataclass
class WaccResult:
    market_cap: float                 # $mm
    debt: float                       # $mm
    cash: float                       # $mm (cash + ST investments)
    levered_beta: float
    cost_of_equity: float
    kd_pretax: Optional[float]
    kd_aftertax: Optional[float]
    weight_equity: float
    weight_debt: float
    wacc: float
    interest: Optional[DataPoint] = None
    average_debt: Optional[float] = None
    flags: list[str] = field(default_factory=list)


@dataclass
class ForecastRow:
    t: int
    fiscal_year: int
    revenue: float
    ebit: float
    nopat: float
    da: float
    capex: float
    delta_nwc: float
    fcff: float                       # the flow being valued: FCFF (EBIT / FCF modes) or owner earnings (OE mode)
    discount_factor: float
    pv_fcff: float
    growth: Optional[float] = None    # growth of the growth metric in year t
    margin: Optional[float] = None    # profit-metric margin in year t
    metric: Optional[float] = None    # value of the growth metric in year t


@dataclass
class SolveResult:
    implied_growth: float
    dcf_ev: float
    market_ev: float
    difference: float
    sum_pv_fcff: float
    terminal_value: float
    pv_terminal_value: float
    tv_share: float
    forecast: list[ForecastRow]
    wacc_g_grid: dict                 # {"wacc": [..], "g": [..], "values": [[implied or None]]}
    horizon_grid: list[dict]          # [{"horizon": 5, "implied_growth": .., "tv_share": .., "final_revenue": ..}]
    iterations: int
    flags: list[str] = field(default_factory=list)
    # Market-implied years of growth at the historical 5y revenue CAGR (Mauboussin). None = not computable;
    # implied_years_note says why (e.g. "historical growth n/a", "> 60 years", "price covered without growth").
    implied_years_at_hist: Optional[float] = None
    implied_years_note: str = ""
    growth_margin_grid: dict = field(default_factory=dict)  # {"growth":[..],"margin":[..],"values":[[$/share|None]],"price":p}
    valuation_basis: str = "EV"                  # "EV" (compare with enterprise value, discount at WACC) | "equity" (OE mode, Ke)
    discount_rate: Optional[float] = None        # WACC or Ke actually used
    value_per_share: Optional[float] = None      # DCF value per share at the implied growth (= price after solve)
    nopat_terminal: Optional[float] = None       # NOPAT_{H+1}
    cap_value: Optional[float] = None            # McKinsey CAP term of the continuing value (undiscounted, at H)


@dataclass
class RunResult:
    run_id: str
    created_at: str
    tool_version: str
    company: CompanyInfo
    fundamentals: Fundamentals
    market: MarketInputs
    assumptions: Assumptions
    wacc: WaccResult
    solve: SolveResult
    flags: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)
