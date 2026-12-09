"""B6 — Excel workbook with live formulas.

Purpose:   write the analyst-facing workbook for one run. The model sheet reproduces the B5 model with
           LIVE Excel formulas, so the analyst can change any yellow input and the sheet recalculates;
           implied growth is stored as the B5 solver value (Goal Seek reproduces it by hand).
Level:     1 Code (formatting and formulas, one right answer; no LLM).
Inputs:    RunResult (models.py) — fundamentals (B2), market inputs (T2–T4), assumptions (B3),
           WACC (B4), solve result (B5), flags.
Outputs:   .xlsx at `path` with sheets
             1 "Reverse DCF"  sections 1 Market · 2 Historicals + averages (incl. yearly ROIC) · 3 WACC ·
                              4 Terminal period (growth, historical ROIC, CAP years, K, NOPAT_{H+1}, McKinsey CV) ·
                              5 Implied growth (the answer: years 1–M) + growth-path settings M and H +
                                years of historical growth priced in ·
                              6 Forecast (row "Revenue growth": years 1–M = implied growth, years M+1..H = live
                                linear-fade formulas to terminal growth) · 7 Check. Flags under the title.
             2 "Sensitivity"  WACC × terminal-growth grid and horizon table (B5 values, not formulas).
             3 "Sources"      one row per DataPoint used + Conflicts table (both sides with filings).
             4 "Run log"      run id, timestamps, tool version, inputs, retrievals, flags.
           Colours: yellow fill = analyst-adjustable input; blue font = sourced number or solver result;
           black = formula. Arial everywhere. Every hard-coded sourced number has a short Source text.
           Workbook defined names point to the key cells (ImpliedGrowth, Difference, WACC, TVShare,
           HistoricalROIC, CAPYears, InvestmentRateK, NOPATTerminal, CAPValue, TerminalValue, ImpliedYears,
           HighGrowthYears, Horizon, …).
Growth:    SPEC B5: g_t = g (t ≤ M), g_t = g − (g − g_T)(t − M)/(H − M) (M < t ≤ H); M = Assumptions.high_growth_years,
           H = Assumptions.horizon, written as labelled blue cells (source "model setting"). H ≤ M → all years = g.
Terminal:  McKinsey continuing value (user decision): NOPAT_{H+1} = NOPAT_H × (1 + g_T); K = g_T / ROIC;
           CV = NOPAT_{H+1}/WACC + K × NOPAT_{H+1} × N × (ROIC − WACC) / (WACC × (1 + WACC)), N = CAP years
           (yellow input), ROIC = historical ROIC from B3 (blue value; "n/a" → K = 0, CV = NOPAT_{H+1}/WACC).
           Section 2 shows the yearly ROIC as formulas: EBIT × (1 − tax used) / average invested capital
           (blue values, IC = equity + debt − cash − ST investments at FY ends, SEC XBRL).
Rules:     - An assumption that is not the plain average of the years shown (analyst override, tax-rate
             clamp, or any other difference) is written as the USED value (blue) with a comment saying
             why; otherwise the "used" cell is an AVERAGE formula. The workbook therefore always uses
             exactly the values the solver used.
           - Formulas use only + − × / ^, SUM, AVERAGE, IF with simple comparisons (tested by a small
             evaluator in tests/xlsx_eval.py).
           - Internal consistency (sourced inputs vs. B4 values) is checked; a mismatch is added to the
             flags shown on the sheet (it does not stop the run).
Failure:   - Missing optional data (5-year-ago revenue, ST investments, no debt) → "n/a" / 0 with a note.
           - Unwritable path → the openpyxl / OS error propagates (nothing to recover).
Spec:      SPEC.md sections "B5 model" and B6.
"""
from __future__ import annotations

import pathlib
from typing import Optional

from openpyxl import Workbook
from openpyxl.comments import Comment
from openpyxl.styles import Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.workbook.defined_name import DefinedName

from rdcf import config
from rdcf.blocks import solver as b5
from rdcf.models import DataPoint, RunResult

COMPONENT_ID = "B6"
MODEL_SHEET = "Reverse DCF"
AUTHOR = "Reverse DCF tool (B6)"

# ---------------------------------------------------------------- styles
F = "Arial"
FONT = Font(name=F, size=10)
BOLD = Font(name=F, size=10, bold=True)
BLUE = Font(name=F, size=10, color="0000FF")
BLUE_BOLD = Font(name=F, size=10, bold=True, color="0000FF")
SUB = Font(name=F, size=9, italic=True, color="666666")
TITLE = Font(name=F, size=14, bold=True)
HDR = Font(name=F, size=10, bold=True, color="FFFFFF")
BIG = Font(name=F, size=16, bold=True, color="0000FF")
WARN = Font(name=F, size=10, bold=True, color="9C0006")

YELLOW = PatternFill("solid", fgColor="FFFF00")
SECTION = PatternFill("solid", fgColor="E8ECF4")
HEADER = PatternFill("solid", fgColor="1F2A44")
RESULT = PatternFill("solid", fgColor="D9E1F2")
BASE = PatternFill("solid", fgColor="FFE699")
_thin = Side(style="thin", color="BFBFBF")
BOX = Border(top=_thin, bottom=_thin, left=_thin, right=_thin)

USD = '#,##0;(#,##0);"-"'               # $mm
USD_SH = '$#,##0.00'                     # per share
SHARES = '#,##0.0'
PCT = '0.0%'
PCT2 = '0.00%'
BETA_FMT = '0.00'
DF_FMT = '0.0000'
TOL = 1e-9


# ---------------------------------------------------------------- helpers
def _col(i: int) -> str:
    return get_column_letter(i)


def _short_source(dp: DataPoint) -> str:
    """Short text for the Source column, e.g. 'SEC 10-K FY2025 us-gaap:Revenues' or 'FRED DGS10 2026-12-07'."""
    s = dp.source
    src = s.source.replace("SEC XBRL", "SEC")
    if s.form:
        txt = f"{src} {s.form}" + (f" FY{dp.fiscal_year}" if dp.fiscal_year else "") + (f" {s.concept}" if s.concept else "")
        if s.period_end and not dp.fiscal_year:
            txt += f" {s.period_end}"
    else:
        txt = f"{src} {s.concept or s.description}".strip() + (f" {s.period_end}" if s.period_end else "")
    if s.note:
        txt += f" ({s.note})"
    return txt


def _series_source(dps: list[DataPoint]) -> str:
    """One Source text for a row of yearly values."""
    if not dps:
        return ""
    srcs = sorted({d.source.source.replace("SEC XBRL", "SEC") for d in dps})
    forms = sorted({d.source.form for d in dps if d.source.form})
    concepts = list(dict.fromkeys(d.source.concept for d in dps if d.source.concept))
    fys = [d.fiscal_year for d in dps if d.fiscal_year]
    span = f"FY{min(fys)}–FY{max(fys)}" if fys and min(fys) != max(fys) else (f"FY{fys[0]}" if fys else "")
    txt = " ".join(x for x in [" / ".join(srcs), "/".join(forms), span, " / ".join(concepts)] if x)
    notes = list(dict.fromkeys(f"FY{d.fiscal_year}: {d.source.note}" for d in dps if d.source.note))
    if notes:
        txt += " (" + "; ".join(notes) + ")"
    return txt


def _close(a: Optional[float], b: Optional[float], rel: float = 1e-9) -> bool:
    if a is None or b is None:
        return False
    return abs(a - b) <= rel * max(1.0, abs(a), abs(b))


class _Writer:
    def __init__(self, ws):
        self.ws = ws

    def put(self, ref: str, value, font=FONT, fmt=None, fill=None, border=None, comment: str = ""):
        c = self.ws[ref]
        c.value = value
        c.font = font
        if fmt:
            c.number_format = fmt
        if fill:
            c.fill = fill
        if border:
            c.border = border
        if comment:
            cm = Comment(comment, AUTHOR)
            cm.width, cm.height = 320, 140
            c.comment = cm
        return c


# ---------------------------------------------------------------- public API
def write_workbook(run: RunResult, path: pathlib.Path) -> pathlib.Path:
    """Write the Reverse DCF workbook for `run` to `path` and return the path."""
    path = pathlib.Path(path)
    wb = Workbook()
    names: dict[str, str] = {}
    _model_sheet(wb.active, run, names)
    _sensitivity_sheet(wb.create_sheet("Sensitivity"), run)
    _sources_sheet(wb.create_sheet("Sources"), run)
    _runlog_sheet(wb.create_sheet("Run log"), run)
    for name, ref in names.items():
        col, row = ref.rstrip("0123456789"), ref[len(ref.rstrip("0123456789")):]
        wb.defined_names[name] = DefinedName(name, attr_text=f"'{MODEL_SHEET}'!${col}${row}")
    wb.calculation.fullCalcOnLoad = True
    path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(path)
    return path


def all_flags(run: RunResult) -> list[str]:
    """run.flags + block flags, de-duplicated, order kept."""
    out = list(run.flags) + list(run.assumptions.flags) + list(run.wacc.flags) + list(run.solve.flags)
    return list(dict.fromkeys(out))


def all_datapoints(run: RunResult) -> list[tuple[str, DataPoint]]:
    """Every DataPoint used anywhere in the run, with the group it belongs to."""
    f, m, a = run.fundamentals, run.market, run.assumptions
    out: list[tuple[str, DataPoint]] = []
    for item, series in f.annual.items():
        for fy in sorted(series):
            out.append(("Fundamentals (annual)", series[fy]))
    for item, dp in f.latest.items():
        out.append(("Latest balance sheet", dp))
    for key, dps in f.components.items():
        for dp in dps:
            out.append((f"Component: {key}", dp))
    if f.revenue_5y_ago is not None:
        out.append(("Revenue 5 years ago", f.revenue_5y_ago))
    for dp in (m.price, m.rf, m.erp, m.unlevered_beta):
        out.append(("Market inputs", dp))
    if run.wacc.interest is not None and not any(dp is run.wacc.interest for _, dp in out):
        out.append(("WACC: interest", run.wacc.interest))
    extra = [a.historical_roic] if a.historical_roic is not None else []
    for dp in (a.base_revenue, a.ebit_margin, a.tax_rate, a.da_pct, a.capex_pct, a.nwc_pct, a.terminal_growth, *extra):
        if any(dp is x for _, x in out):
            continue
        out.append(("Assumptions", dp))
    return out


# ---------------------------------------------------------------- sheet 1: model
def _model_sheet(ws, run: RunResult, names: dict[str, str]) -> None:
    ws.title = MODEL_SHEET
    ws.sheet_view.showGridLines = False
    w = _Writer(ws)
    put = w.put
    f, m, a, wr, sr = run.fundamentals, run.market, run.assumptions, run.wacc, run.solve
    co = run.company

    n = a.averaging_years
    years = sorted(f.fiscal_years)[-n:]
    n = len(years)
    h = a.horizon
    yc = [_col(3 + i) for i in range(n)]            # FY columns
    avg_c = _col(3 + n)                              # average / used column
    src_c = _col(3 + n + 1)                          # Source column
    span_cols = [_col(i) for i in range(1, max(3 + n + 1, 3 + h) + 1)]
    fc = [_col(3 + i) for i in range(h + 1)]         # forecast columns t = 0..H

    flags = all_flags(run)
    consistency: list[str] = []

    def section(row: int, text: str, source_header: bool = True) -> None:
        for c in span_cols:
            ws[f"{c}{row}"].fill = SECTION
        put(f"A{row}", text, BOLD, fill=SECTION)
        if source_header:
            put(f"{src_c}{row}", "Source", BOLD, fill=SECTION)

    def src(row: int, text: str) -> None:
        if text:
            put(f"{src_c}{row}", text, SUB)

    # ---- title + flags
    put("A1", f"Reverse DCF — {co.name} ({co.ticker})", TITLE)
    put("A2", f"Question: what revenue growth over the next {h} years does the share price on "
              f"{m.valuation_date.isoformat()} imply?  Evidence only — no valuation verdict, no recommendation.", SUB)
    put("A3", "Yellow = analyst input (adjustable). Blue = number from a source or the solver. Black = formula. "
              "$mm except per-share and share count (mm).", SUB)
    put("A4", f"Run {run.run_id} · created {run.created_at} · tool v{run.tool_version} · details: sheets Sources, Run log", SUB)

    # consistency checks (B4 values vs the sourced cells this sheet uses)
    latest = f.latest
    debt_v = latest["debt"].value if "debt" in latest else wr.debt
    cash_v = latest["cash"].value if "cash" in latest else wr.cash
    sti_v = latest["st_investments"].value if "st_investments" in latest else 0.0
    shares_v = latest["diluted_shares"].value if "diluted_shares" in latest else wr.market_cap / m.price.value
    if not _close(debt_v, wr.debt, 1e-6):
        consistency.append(f"B6 check: debt on sheet {debt_v:,.1f} ≠ B4 debt {wr.debt:,.1f}")
    if not _close(cash_v + sti_v, wr.cash, 1e-6):
        consistency.append(f"B6 check: cash + ST investments {cash_v + sti_v:,.1f} ≠ B4 cash {wr.cash:,.1f}")
    if not _close(m.price.value * shares_v, wr.market_cap, 1e-6):
        consistency.append(f"B6 check: price × shares ≠ B4 market cap {wr.market_cap:,.1f}")
    flags = flags + consistency

    r = 5
    put(f"A{r}", "Flags", BOLD)
    if not flags:
        put(f"C{r}", "none", FONT)
        r += 1
    for fl in flags:
        put(f"C{r}", fl, WARN)
        r += 1
    r += 1

    # ---- 1 Market
    section(r, "1  Market")
    r += 1
    put(f"A{r}", "Valuation date")
    put(f"C{r}", m.valuation_date.isoformat(), BLUE, fill=YELLOW, border=BOX)
    src(r, "analyst input (I2)")
    r += 1
    put(f"A{r}", "Share price ($)")
    put(f"C{r}", m.price.value, BLUE, USD_SH, YELLOW, BOX)
    src(r, _short_source(m.price))
    price_r = f"C{r}"; names["Price"] = price_r; r += 1
    put(f"A{r}", "Diluted shares (mm)")
    put(f"C{r}", shares_v, BLUE, SHARES, border=BOX)
    src(r, _short_source(latest["diluted_shares"]) if "diluted_shares" in latest else "B4 (derived)")
    shares_r = f"C{r}"; r += 1
    put(f"A{r}", "Market cap (E) = price × shares")
    put(f"C{r}", f"={price_r}*{shares_r}", FONT, USD, border=BOX)
    mcap_r = f"C{r}"; names["MarketCap"] = mcap_r; r += 1
    put(f"A{r}", "+ Total debt (D)")
    put(f"C{r}", debt_v, BLUE, USD, border=BOX)
    src(r, (_short_source(latest["debt"]) if "debt" in latest else "B4") + " — sum of components, see Sources")
    debt_r = f"C{r}"; names["Debt"] = debt_r; r += 1
    put(f"A{r}", "Cash and equivalents")
    put(f"C{r}", cash_v, BLUE, USD, border=BOX)
    src(r, _short_source(latest["cash"]) if "cash" in latest else "B4")
    cash_only_r = f"C{r}"; r += 1
    put(f"A{r}", "Short-term investments")
    put(f"C{r}", sti_v, BLUE, USD, border=BOX)
    src(r, _short_source(latest["st_investments"]) if "st_investments" in latest else "not reported → 0")
    sti_r = f"C{r}"; r += 1
    put(f"A{r}", "− Cash incl. short-term investments")
    put(f"C{r}", f"={cash_only_r}+{sti_r}", FONT, USD, border=BOX)
    cash_r = f"C{r}"; names["Cash"] = cash_r; r += 1
    put(f"A{r}", "Enterprise value (market) = E + D − cash", BOLD)
    put(f"C{r}", f"={mcap_r}+{debt_r}-{cash_r}", BOLD, USD, border=BOX)
    mev_r = f"C{r}"; r += 2

    # ---- 2 Historicals and averages
    section(r, f"2  Last {n} fiscal years (10-K) → average ratios used for all {h} forecast years")
    r += 1
    put(f"A{r}", "$mm", BOLD)
    for c, fy in zip(yc, years):
        put(f"{c}{r}", f"FY{fy}", HDR, fill=HEADER)
    put(f"{avg_c}{r}", f"{n}y average / used", HDR, fill=HEADER)
    r += 1
    rows: dict[str, int] = {}
    data_items = [
        ("revenue", "Revenue"), ("ebit", "EBIT (operating income)"), ("pretax", "Pre-tax income"),
        ("tax", "Income tax expense"), ("da", "D&A"), ("capex", "Capex"),
        ("nwc", "Net working capital (current assets − cash − ST inv. − (current liabilities − current debt))"),
    ]
    for item, label in data_items:
        put(f"A{r}", label)
        series = f.annual.get(item, {})
        dps = []
        for c, fy in zip(yc, years):
            dp = series.get(fy)
            if dp is None:
                put(f"{c}{r}", "n/a", SUB, border=BOX)
            else:
                put(f"{c}{r}", dp.value, BLUE, USD, border=BOX)
                dps.append(dp)
        src(r, _series_source(dps))
        rows[item] = r
        r += 1

    put(f"A{r}", "Ratios", BOLD)
    r += 1
    ratio_defs = [
        ("ebit_margin", "EBIT margin = EBIT / revenue", "ebit", "revenue", a.ebit_margin, "EbitMargin"),
        ("tax_rate", "Effective tax rate = tax / pre-tax income", "tax", "pretax", a.tax_rate, "TaxRate"),
        ("da_pct", "D&A, % of revenue", "da", "revenue", a.da_pct, "DaPct"),
        ("capex_pct", "Capex, % of revenue", "capex", "revenue", a.capex_pct, "CapexPct"),
        ("nwc_pct", "Net working capital, % of revenue", "nwc", "revenue", a.nwc_pct, "NwcPct"),
    ]
    used: dict[str, str] = {}
    for key, label, num, den, dp, nm in ratio_defs:
        put(f"A{r}", label)
        vals = []
        for c, fy in zip(yc, years):
            nv = f.annual.get(num, {}).get(fy)
            dv = f.annual.get(den, {}).get(fy)
            if nv is None or dv is None or dv.value == 0:
                put(f"{c}{r}", "n/a", SUB, border=BOX)
            else:
                put(f"{c}{r}", f"={c}{rows[num]}/{c}{rows[den]}", FONT, PCT, border=BOX)
                vals.append(nv.value / dv.value)
        computed = sum(vals) / len(vals) if vals and len(vals) == n else None
        cell = f"{avg_c}{r}"
        is_override = dp.source.source == "analyst override"
        if computed is not None and not is_override and _close(computed, dp.value):
            put(cell, f"=AVERAGE({yc[0]}{r}:{yc[-1]}{r})", BOLD, PCT, RESULT, BOX)
            src(r, f"average {yc[0]}–{yc[-1]} (formula)")
        else:
            why = [f"Used value {dp.value:.4%} is not the {n}-year average formula."]
            if computed is not None:
                why.append(f"Average of the years shown = {computed:.4%} (=AVERAGE({yc[0]}{r}:{yc[-1]}{r})).")
            why.append(f"Origin: {dp.source.source} — {dp.source.description}.")
            if dp.source.note:
                why.append(f"Note: {dp.source.note}.")
            put(cell, dp.value, BLUE_BOLD, PCT, YELLOW if is_override else RESULT, BOX, comment=" ".join(why))
            src(r, _short_source(dp) if is_override else f"{dp.source.source}: {dp.source.note or dp.source.description}")
        used[key] = cell
        names[nm] = cell
        r += 1

    _roic_rows(ws, put, src, f, a, years, yc, rows, used, r)
    r += 2 if "roic" in a.yearly_ratios else 1

    rev5 = f.revenue_5y_ago
    rev5_r = None
    if rev5 is not None and rev5.value:
        put(f"A{r}", f"Revenue FY{rev5.fiscal_year} (for the 5-year historical growth)")
        put(f"C{r}", rev5.value, BLUE, USD, border=BOX)
        src(r, _short_source(rev5))
        rev5_r = f"C{r}"
    else:
        put(f"A{r}", "Revenue 5 years before the base year")
        put(f"C{r}", "n/a", SUB, border=BOX)
        src(r, "not available in SEC XBRL → historical growth shown as n/a (comparison only)")
    r += 2

    # ---- 3 WACC
    tax = used["tax_rate"]
    section(r, "3  WACC (CAPM)")
    r += 1
    put(f"A{r}", "Risk-free rate: 10-year US Treasury yield")
    put(f"C{r}", m.rf.value, BLUE, PCT2, YELLOW, BOX); src(r, _short_source(m.rf))
    rf_r = f"C{r}"; names["Rf"] = rf_r; r += 1
    put(f"A{r}", "Unlevered beta (corrected for cash), industry")
    put(f"C{r}", m.unlevered_beta.value, BLUE, BETA_FMT, YELLOW, BOX)
    src(r, f"{_short_source(m.unlevered_beta)} — industry '{m.industry}', {m.industry_firms} firms")
    bu_r = f"C{r}"; names["BetaUnlevered"] = bu_r; r += 1
    put(f"A{r}", "Debt / equity (D / E)")
    put(f"C{r}", f"={debt_r}/{mcap_r}", FONT, PCT, border=BOX)
    de_r = f"C{r}"; r += 1
    put(f"A{r}", "Levered beta = βu × (1 + (1 − tax) × D/E)")
    put(f"C{r}", f"={bu_r}*(1+(1-{tax})*{de_r})", FONT, BETA_FMT, border=BOX)
    bl_r = f"C{r}"; names["BetaLevered"] = bl_r; r += 1
    put(f"A{r}", "Equity risk premium")
    put(f"C{r}", m.erp.value, BLUE, PCT2, YELLOW, BOX); src(r, _short_source(m.erp))
    erp_r = f"C{r}"; names["ERP"] = erp_r; r += 1
    put(f"A{r}", "Cost of equity = Rf + β × ERP", BOLD)
    put(f"C{r}", f"={rf_r}+{bl_r}*{erp_r}", BOLD, PCT2, border=BOX)
    ke_r = f"C{r}"; names["CostOfEquity"] = ke_r; r += 1

    if wr.kd_pretax is None:
        put(f"A{r}", "Pre-tax cost of debt")
        put(f"C{r}", 0, BLUE, PCT2, border=BOX)
        src(r, "no debt → cost of debt not needed (weight of debt = 0)")
        kd_r = f"C{r}"; r += 1
    else:
        interest = wr.interest
        put(f"A{r}", f"Interest expense FY{interest.fiscal_year if interest else ''}")
        put(f"C{r}", interest.value if interest else 0, BLUE, USD, border=BOX)
        src(r, _short_source(interest) if interest else "B4")
        int_r = f"C{r}"; r += 1
        debt_series = f.annual.get("debt", {})
        d_years = [fy for fy in sorted(f.fiscal_years)[-2:] if fy in debt_series]
        d_cells = []
        for fy in d_years:
            put(f"A{r}", f"Debt at FY{fy} end")
            put(f"C{r}", debt_series[fy].value, BLUE, USD, border=BOX)
            src(r, _short_source(debt_series[fy]))
            d_cells.append(f"C{r}"); r += 1
        put(f"A{r}", "Average debt")
        if d_cells and _close(sum(debt_series[fy].value for fy in d_years) / len(d_years), wr.average_debt):
            put(f"C{r}", f"=AVERAGE({d_cells[0]}:{d_cells[-1]})", FONT, USD, border=BOX)
        else:
            put(f"C{r}", wr.average_debt, BLUE, USD, border=BOX,
                comment="Average debt as computed by B4 (fiscal-year-end debt values not all available).")
            src(r, "B4 WACC (average debt)")
        avgd_r = f"C{r}"; r += 1
        put(f"A{r}", "Pre-tax cost of debt = interest / average debt")
        put(f"C{r}", f"={int_r}/{avgd_r}", FONT, PCT2, border=BOX)
        kd_r = f"C{r}"; r += 1
    names["KdPretax"] = kd_r
    put(f"A{r}", "After-tax cost of debt = Kd × (1 − tax)")
    put(f"C{r}", f"={kd_r}*(1-{tax})", FONT, PCT2, border=BOX)
    kda_r = f"C{r}"; r += 1
    put(f"A{r}", "Weight of equity E / (D + E)")
    put(f"C{r}", f"={mcap_r}/({mcap_r}+{debt_r})", FONT, PCT, border=BOX)
    we_r = f"C{r}"; r += 1
    put(f"A{r}", "Weight of debt D / (D + E)")
    put(f"C{r}", f"={debt_r}/({mcap_r}+{debt_r})", FONT, PCT, border=BOX)
    wd_r = f"C{r}"; r += 1
    put(f"A{r}", "WACC", BOLD)
    put(f"C{r}", f"={ke_r}*{we_r}+{kda_r}*{wd_r}", BOLD, PCT2, RESULT, BOX)
    wacc_r = f"C{r}"; names["WACC"] = wacc_r; r += 2

    # ---- 4 Terminal period
    section(r, f"4  Terminal period (after year {h})")
    r += 1
    put(f"A{r}", "Terminal growth rate")
    put(f"C{r}", a.terminal_growth.value, BLUE, PCT, YELLOW, BOX)
    src(r, f"{a.terminal_growth.source.source}: {a.terminal_growth.source.description}. Usual range 2–3% for US companies")
    gt_r = f"C{r}"; names["TerminalGrowth"] = gt_r; r += 1
    put(f"A{r}", "Sanity check")
    put(f"C{r}", f'=IF({gt_r}>={wacc_r},"Error: must be below WACC",IF({gt_r}>{rf_r},"Above risk-free rate: too high","OK"))', BOLD)
    src(r, "rule of thumb: terminal growth should not exceed the risk-free rate")
    r += 1
    put(f"A{r}", "Historical ROIC (avg of yearly ROIC, section 2)")
    roic_dp = a.historical_roic
    if roic_dp is not None:
        put(f"C{r}", roic_dp.value, BLUE, PCT, border=BOX,
            comment=f"{roic_dp.source.description}. Computed by B3 with the tax rate used by the model.")
        src(r, "derived from SEC XBRL (equity, debt, cash)"
               + (" — ≤ 0: treated as n/a, no CAP term" if roic_dp.value <= 0 else ""))
    else:
        reason = next((x for x in a.flags if x.startswith("Historical ROIC n/a")), "Historical ROIC n/a")
        put(f"C{r}", "n/a", SUB, border=BOX)
        src(r, reason)
    roic_r = f"C{r}"; names["HistoricalROIC"] = roic_r; r += 1
    put(f"A{r}", "Competitive advantage period (CAP), years")
    put(f"C{r}", a.cap_years, BLUE, "0", YELLOW, BOX)
    forced = next((x for x in a.flags if x.startswith("Competitive advantage period set to 0")), "")
    src(r, "analyst input (0–20 years): years the company keeps earning the historical ROIC on new capital; "
           "0 = returns fall to WACC after year " f"{h}" + (f" — {forced}" if forced else ""))
    cap_r = f"C{r}"; names["CAPYears"] = cap_r; r += 1
    put(f"A{r}", "K = terminal growth / ROIC (investment rate)")
    if roic_dp is not None:
        put(f"C{r}", f"=IF({roic_r}<=0,0,{gt_r}/{roic_r})", FONT, PCT, border=BOX)
        src(r, "McKinsey: share of NOPAT reinvested during the CAP (0 if ROIC ≤ 0)")
    else:
        put(f"C{r}", 0, FONT, PCT, border=BOX)
        src(r, "historical ROIC n/a → 0 (no CAP term)")
    k_r = f"C{r}"; names["InvestmentRateK"] = k_r; r += 1
    nopt_row = r
    put(f"A{r}", f"NOPAT FY{a.base_year + h + 1} = NOPAT FY{a.base_year + h} × (1 + terminal growth)")
    nopt_r = f"C{r}"; names["NOPATTerminal"] = nopt_r; r += 1
    put(f"A{r}", "CAP term = K × NOPAT × N × (ROIC − WACC) / (WACC × (1 + WACC))")
    if roic_dp is not None:
        put(f"C{r}", f"={k_r}*{nopt_r}*{cap_r}*({roic_r}-{wacc_r})/({wacc_r}*(1+{wacc_r}))", FONT, USD, border=BOX)
        src(r, "value of growth during the CAP (negative if ROIC < WACC)")
    else:
        put(f"C{r}", 0, FONT, USD, border=BOX)
        src(r, "historical ROIC n/a → no CAP term")
    capv_r = f"C{r}"; names["CAPValue"] = capv_r; r += 1
    put(f"A{r}", f"Continuing value at end of FY{a.base_year + h} = NOPAT / WACC + CAP term", BOLD)
    put(f"C{r}", f"={nopt_r}/{wacc_r}+{capv_r}", BOLD, USD, border=BOX)
    src(r, "McKinsey (Koller et al., Valuation); CAP = 0 → NOPAT / WACC")
    tv_r = f"C{r}"; names["TerminalValue"] = tv_r; r += 2

    # ---- 5 Answer (cells referenced before they are known → reserve rows)
    section(r, "5  Implied revenue growth (the answer)")
    r += 1
    g_row = r
    base_fy = a.base_year
    mh = a.high_growth_years
    if h > mh:
        g_label = (f"Implied revenue growth, years 1–{mh}, then linear fade to terminal growth by year {h} "
                   f"(FY{base_fy + 1}–FY{base_fy + mh})")
    else:
        g_label = f"Implied revenue growth per year, years 1–{h} (FY{base_fy + 1}–FY{base_fy + h}), no fade"
    put(f"A{r}", g_label, BOLD)
    g_r = f"C{r}"; names["ImpliedGrowth"] = g_r
    r += 1
    put(f"A{r}", "High-growth years at the implied growth (M)")
    put(f"C{r}", mh, BLUE, "0", border=BOX)
    src(r, "model setting (SPEC B5): years 1–M grow at the implied rate")
    m_r = f"C{r}"; names["HighGrowthYears"] = m_r; r += 1
    put(f"A{r}", "Forecast horizon, years (H)")
    put(f"C{r}", h, BLUE, "0", border=BOX)
    src(r, "model setting (SPEC B5): growth fades linearly from year M+1 to terminal growth in year H")
    hz_r = f"C{r}"; names["Horizon"] = hz_r; r += 1
    put(f"A{r}", "Historical revenue growth per year (5-year CAGR)")
    rev_base_hist = f"{yc[-1]}{rows['revenue']}" if years and years[-1] == base_fy else None
    if rev5_r and rev_base_hist:
        k = (base_fy - rev5.fiscal_year) if rev5.fiscal_year else 5
        put(f"C{r}", f"=({rev_base_hist}/{rev5_r})^(1/{k})-1", BOLD, PCT, border=BOX)
    else:
        put(f"C{r}", "n/a", SUB, border=BOX)
    hist_r = f"C{r}"; names["HistCAGR"] = hist_r; r += 1
    put(f"A{r}", "Gap: implied − historical")
    if rev5_r and rev_base_hist:
        put(f"C{r}", f"={g_r}-{hist_r}", BOLD, PCT, border=BOX)
    else:
        put(f"C{r}", "n/a", SUB, border=BOX)
    names["Gap"] = f"C{r}"; r += 1
    put(f"A{r}", "Years of historical growth priced in")
    if sr.implied_years_at_hist is not None:
        put(f"C{r}", sr.implied_years_at_hist, BLUE_BOLD, "0.0", RESULT, BOX,
            comment="solved by the tool, B5; Mauboussin market-implied growth duration: years of revenue growth "
                    "at the historical 5-year CAGR (then the same terminal rule) for DCF EV = market EV; "
                    "integer horizons 0–60, linear interpolation.")
        src(r, f"B5 solver (Mauboussin): {sr.implied_years_note}")
    else:
        put(f"C{r}", sr.implied_years_note or "n/a", SUB, border=BOX)
        src(r, "B5 solver (Mauboussin market-implied growth duration): not computable")
    names["ImpliedYears"] = f"C{r}"; r += 2

    # ---- 6 Forecast
    section(r, "6  Forecast", source_header=False)
    r += 1
    put(f"A{r}", "$mm", BOLD)
    for i, c in enumerate(fc):
        put(f"{c}{r}", f"FY{base_fy + i}" + (" (base)" if i == 0 else ""), HDR, fill=HEADER)
    r += 1
    t_row = r
    put(f"A{r}", "Year t")
    for i, c in enumerate(fc):
        put(f"{c}{r}", i, FONT, "0")
    r += 1
    R = {k: t_row + 1 + i for i, k in enumerate(["growth", "rev", "ebit", "nopat", "da", "capex", "dnwc", "fcff",
                                                  "df", "pv"])}
    labels = {"growth": f"Revenue growth (years 1–{min(mh, h)} implied; then linear fade to terminal growth by year {h})"
                        if h > mh else "Revenue growth (implied, all years)",
              "rev": "Revenue", "ebit": "EBIT = revenue × margin", "nopat": "NOPAT = EBIT × (1 − tax)",
              "da": "+ D&A", "capex": "− Capex", "dnwc": "− Increase in working capital",
              "fcff": "FCFF", "df": "Discount factor = 1 / (1 + WACC)^t", "pv": "PV of FCFF"}
    for k, row in R.items():
        put(f"A{row}", labels[k], BOLD if k in ("rev", "fcff") else FONT)
    base_rev_cell = f"{fc[0]}{R['rev']}"
    if rev_base_hist and _close(f.annual["revenue"][base_fy].value, a.base_revenue.value):
        put(base_rev_cell, f"={rev_base_hist}", FONT, USD)
    else:
        put(base_rev_cell, a.base_revenue.value, BLUE, USD, comment=f"Base revenue used by the solver: "
            f"{a.base_revenue.source.source} — {a.base_revenue.source.description}")
    def ab(ref: str) -> str:
        c = ref.rstrip("0123456789")
        return f"${c}${ref[len(c):]}"

    g_abs = ab(g_r)
    gt_abs, m_abs, h_abs = ab(gt_r), ab(m_r), ab(hz_r)

    for i in range(1, h + 1):
        c, p = fc[i], fc[i - 1]
        if i <= mh or h <= mh:
            put(f"{c}{R['growth']}", f"={g_abs}", FONT, PCT)
        else:
            put(f"{c}{R['growth']}", f"={g_abs}-({g_abs}-{gt_abs})*({c}{t_row}-{m_abs})/({h_abs}-{m_abs})", FONT, PCT)
        put(f"{c}{R['rev']}", f"={p}{R['rev']}*(1+{c}{R['growth']})", BOLD, USD)
        put(f"{c}{R['ebit']}", f"={c}{R['rev']}*{ab(used['ebit_margin'])}", FONT, USD)
        put(f"{c}{R['nopat']}", f"={c}{R['ebit']}*(1-{ab(used['tax_rate'])})", FONT, USD)
        put(f"{c}{R['da']}", f"={c}{R['rev']}*{ab(used['da_pct'])}", FONT, USD)
        put(f"{c}{R['capex']}", f"=-{c}{R['rev']}*{ab(used['capex_pct'])}", FONT, USD)
        put(f"{c}{R['dnwc']}", f"=-({c}{R['rev']}-{p}{R['rev']})*{ab(used['nwc_pct'])}", FONT, USD)
        put(f"{c}{R['fcff']}", f"=SUM({c}{R['nopat']}:{c}{R['dnwc']})", BOLD, USD)
        put(f"{c}{R['df']}", f"=1/(1+{ab(wacc_r)})^{c}{t_row}", FONT, DF_FMT)
        put(f"{c}{R['pv']}", f"={c}{R['fcff']}*{c}{R['df']}", FONT, USD)
    r = R["pv"] + 2

    # ---- 7 Check
    last = fc[h]
    section(r, "7  Check: does the DCF match the market?", source_header=False)
    r += 1
    put(f"A{r}", f"Sum of PV of FCFF, years 1–{h}")
    put(f"C{r}", f"=SUM({fc[1]}{R['pv']}:{last}{R['pv']})", FONT, USD, border=BOX)
    spv_r = f"C{r}"; names["SumPV"] = spv_r; r += 1
    put(nopt_r, f"={last}{R['nopat']}*(1+{gt_r})", FONT, USD, border=BOX)
    src(nopt_row, "formula (forecast section 6)")
    put(f"A{r}", "PV of continuing value (section 4) × discount factor of the last forecast year")
    put(f"C{r}", f"={tv_r}*{last}{R['df']}", FONT, USD, border=BOX)
    pvtv_r = f"C{r}"; names["PVTerminalValue"] = pvtv_r; r += 1
    put(f"A{r}", "DCF enterprise value", BOLD)
    put(f"C{r}", f"={spv_r}+{pvtv_r}", BOLD, USD, border=BOX)
    dcf_r = f"C{r}"; names["DCF_EV"] = dcf_r; r += 1
    put(f"A{r}", "Market enterprise value (section 1)")
    put(f"C{r}", f"={mev_r}", FONT, USD, border=BOX)
    names["MarketEV"] = f"C{r}"; mev2_r = f"C{r}"; r += 1
    put(f"A{r}", "Difference (should be 0)", BOLD)
    put(f"C{r}", f"={dcf_r}-{mev2_r}", BOLD, USD, RESULT, BOX)
    diff_r = f"C{r}"; names["Difference"] = diff_r; r += 1
    put(f"A{r}", "Share of value from terminal value")
    put(f"C{r}", f"={pvtv_r}/{dcf_r}", FONT, PCT, border=BOX)
    names["TVShare"] = f"C{r}"
    put(f"D{r}", f'=IF(C{r}>{config.TV_SHARE_FLAG},"High: most of the value sits after year {h}","")', WARN)

    # implied growth cell (needs the Difference address for the comment)
    put(g_r, sr.implied_growth, BIG, PCT2, RESULT, BOX, comment=(
        f"Solved by the tool (B5, bisection, {sr.iterations} iterations) so that {diff_r} = 0, i.e. DCF EV = "
        f"market EV. To reproduce by hand: Data → What-If Analysis → Goal Seek: set cell {diff_r} to value 0 "
        f"by changing cell {g_r}. If you change any input, the Difference moves away from 0 until you Goal Seek again."))
    put(f"D{g_row}", f"← found so that DCF value = market EV (Difference cell {diff_r} = 0)", SUB)

    ws.column_dimensions["A"].width = 58
    ws.column_dimensions["B"].width = 2
    for i in range(3, max(3 + n + 1, 3 + h) + 1):
        ws.column_dimensions[_col(i)].width = 13
    ws.column_dimensions[src_c].width = max(ws.column_dimensions[src_c].width or 13, 13)


def _invested_capital(f, fy: int) -> Optional[float]:
    """IC at FY end = equity + debt − cash − ST investments (missing ST investments → 0), as in B3."""
    vals = []
    for item in ("equity", "debt", "cash"):
        dp = f.annual.get(item, {}).get(fy)
        if dp is None:
            return None
        vals.append(dp.value)
    sti = f.annual.get("st_investments", {}).get(fy)
    return vals[0] + vals[1] - vals[2] - (sti.value if sti is not None else 0.0)


def _roic_rows(ws, put, src, f, a, years, yc, rows, used, r) -> None:
    """Section 2: average invested capital (values) and yearly ROIC (formulas) — or one 'n/a' row."""
    yearly = a.yearly_ratios.get("roic")
    if not yearly:
        put(f"A{r}", "ROIC = NOPAT / average invested capital")
        for c in yc:
            put(f"{c}{r}", "n/a", SUB, border=BOX)
        src(r, next((x for x in a.flags if x.startswith("Historical ROIC n/a")), "Historical ROIC n/a"))
        return
    put(f"A{r}", "Average invested capital (IC prior FY + IC FY) / 2; IC = equity + debt − cash − ST inv.")
    for c, fy in zip(yc, years):
        ic0, ic1 = _invested_capital(f, fy - 1), _invested_capital(f, fy)
        if ic0 is None or ic1 is None:
            put(f"{c}{r}", "n/a", SUB, border=BOX)
        else:
            put(f"{c}{r}", (ic0 + ic1) / 2, BLUE, USD, border=BOX)
    src(r, "derived from SEC XBRL (equity, debt, cash, ST investments at FY ends; see Sources)")
    ic_r = r
    r += 1
    tax = "$" + used["tax_rate"].rstrip("0123456789") + "$" + used["tax_rate"][len(used["tax_rate"].rstrip("0123456789")):]
    put(f"A{r}", "ROIC = EBIT × (1 − tax used) / average invested capital")
    for c, fy in zip(yc, years):
        if fy in yearly and isinstance(ws[f"{c}{ic_r}"].value, (int, float)):
            put(f"{c}{r}", f"={c}{rows['ebit']}*(1-{tax})/{c}{ic_r}", FONT, PCT, border=BOX)
        else:
            put(f"{c}{r}", "n/a", SUB, border=BOX)
    src(r, "formula; average = historical ROIC used in section 4")


# ---------------------------------------------------------------- sheet 2: sensitivity
def _sensitivity_sheet(ws, run: RunResult) -> None:
    ws.sheet_view.showGridLines = False
    w = _Writer(ws)
    put = w.put
    sr, a = run.solve, run.assumptions
    put("A1", "Sensitivity of the implied revenue growth", TITLE)
    put("A2", "Values computed by the tool (B5) with the same model as sheet 'Reverse DCF' (bisection solve for each cell); "
              "they are values, not live formulas. 'n/a' = terminal growth ≥ WACC or no solution in "
              f"[{b5.G_LOW:.0%}, {b5.G_HIGH:.0%}]. Growth path in every cell: implied growth for years 1–"
              f"{a.high_growth_years}, then linear fade to terminal growth by the last forecast year.", SUB)
    roic_txt = (f"Continuing value: CAP {a.cap_years} years"
                + (f", historical ROIC {a.historical_roic.value:.2%} fixed in every cell (WACC varies by row)."
                   if a.historical_roic is not None and a.cap_years else " (CV = NOPAT / WACC of each row)."))
    put("A3", "Shaded cell = base case (the inputs on the model sheet). " + roic_txt, SUB)

    grid = sr.wacc_g_grid or {}
    waccs, gs, vals = grid.get("wacc", []), grid.get("g", []), grid.get("values", [])
    put("A5", "Implied growth: WACC (rows) × terminal growth (columns)", BOLD)
    put("A6", "WACC \\ terminal g", HDR, fill=HEADER)
    for j, g in enumerate(gs):
        put(f"{_col(2 + j)}6", g, HDR, PCT, HEADER)
    for i, wv in enumerate(waccs):
        row = 7 + i
        put(f"A{row}", wv, BOLD, PCT2, border=BOX)
        for j, g in enumerate(gs):
            v = vals[i][j] if i < len(vals) and j < len(vals[i]) else None
            base = abs(wv - run.wacc.wacc) < 1e-9 and abs(g - a.terminal_growth.value) < 1e-9
            put(f"{_col(2 + j)}{row}", "n/a" if v is None else v, BLUE if v is not None else SUB, PCT,
                BASE if base else None, BOX)
    r = 7 + len(waccs) + 2

    put(f"A{r}", f"Implied growth by forecast horizon H (base WACC and terminal growth; {a.high_growth_years} years "
                 f"at the implied growth, then linear fade to terminal growth by year H)", BOLD)
    r += 1
    for j, hdr in enumerate(["Horizon H (years)", f"Implied growth, years 1–{a.high_growth_years}",
                             "Final-year revenue ($mm)", "TV share of DCF EV"]):
        put(f"{_col(1 + j)}{r}", hdr, HDR, fill=HEADER)
    r += 1
    for row in sr.horizon_grid:
        base = row.get("horizon") == a.horizon
        fill = BASE if base else None
        put(f"A{r}", row.get("horizon"), BOLD, "0", fill, BOX)
        for j, (k, fmt) in enumerate([("implied_growth", PCT2), ("final_revenue", USD), ("tv_share", PCT)]):
            v = row.get(k)
            put(f"{_col(2 + j)}{r}", "n/a" if v is None else v, BLUE if v is not None else SUB, fmt, fill, BOX)
        r += 1
    ws.column_dimensions["A"].width = 22
    for i in range(2, 8):
        ws.column_dimensions[_col(i)].width = 16


# ---------------------------------------------------------------- sheet 3: sources
SOURCE_COLS = ["Group", "Item", "Fiscal year", "Value", "Unit", "Source", "Description", "Concept / series",
               "Form", "Accession", "Filed", "Period start", "Period end", "URL", "Retrieved at", "Note"]


def _fmt_for_unit(unit: str) -> str:
    return {"$mm": USD, "mm shares": SHARES, "rate": PCT2, "$": USD_SH, "$ per share": USD_SH, "x": BETA_FMT}.get(unit, "General")


def _filing(dp: DataPoint) -> str:
    s = dp.source
    return " ".join(x for x in [s.form, s.accession, f"filed {s.filed}" if s.filed else ""] if x)


def _sources_sheet(ws, run: RunResult) -> None:
    w = _Writer(ws)
    put = w.put
    put("A1", "Sources — every number used in this run", TITLE)
    put("A2", "One row per data point. SEC values are in $mm (USD / 1e6) or mm shares; rates as decimals.", SUB)
    for j, hdr in enumerate(SOURCE_COLS):
        put(f"{_col(1 + j)}4", hdr, HDR, fill=HEADER)
    r = 5
    for group, dp in all_datapoints(run):
        s = dp.source
        vals = [group, dp.name, dp.fiscal_year, dp.value, dp.unit, s.source, s.description, s.concept, s.form,
                s.accession, s.filed, s.period_start, s.period_end, s.url, s.retrieved_at, s.note]
        for j, v in enumerate(vals):
            put(f"{_col(1 + j)}{r}", v, BLUE if j == 3 else FONT, _fmt_for_unit(dp.unit) if j == 3 else None)
        r += 1
    r += 1
    put(f"A{r}", "Conflicts (same concept and period, different values in different filings — the most recently "
                 "filed value is used)", BOLD)
    r += 1
    conflicts = run.fundamentals.conflicts
    hdrs = ["Item", "Fiscal year", "Period end", "Used value", "Used: filing", "Other value", "Other: filing"]
    for j, hdr in enumerate(hdrs):
        put(f"{_col(1 + j)}{r}", hdr, HDR, fill=HEADER)
    r += 1
    if not conflicts:
        put(f"A{r}", "none", SUB)
    for cf in conflicts:
        others = cf.others or []
        for k, o in enumerate(others or [None]):
            put(f"A{r}", cf.name)
            put(f"B{r}", cf.fiscal_year)
            put(f"C{r}", cf.period_end)
            put(f"D{r}", cf.used.value, BLUE, _fmt_for_unit(cf.used.unit))
            put(f"E{r}", _filing(cf.used))
            if o is not None:
                put(f"F{r}", o.value, BLUE, _fmt_for_unit(o.unit))
                put(f"G{r}", _filing(o))
            r += 1
    widths = [24, 22, 10, 14, 10, 18, 40, 34, 8, 22, 12, 12, 12, 50, 22, 40]
    for j, wd in enumerate(widths):
        ws.column_dimensions[_col(1 + j)].width = wd


# ---------------------------------------------------------------- sheet 4: run log
def _retrievals(run: RunResult) -> list[tuple[str, str, str, int]]:
    seen: dict[tuple[str, str, str], int] = {}
    refs = [dp.source for _, dp in all_datapoints(run)]
    if run.company.source is not None:
        refs.append(run.company.source)
    for s in refs:
        if not (s.url or s.retrieved_at):
            continue
        key = (s.source, s.url, s.retrieved_at)
        seen[key] = seen.get(key, 0) + 1
    return [(k[0], k[1], k[2], v) for k, v in seen.items()]


def _runlog_sheet(ws, run: RunResult) -> None:
    w = _Writer(ws)
    put = w.put
    co, m, a = run.company, run.market, run.assumptions
    put("A1", "Run log", TITLE)
    rows: list[tuple[str, object, Optional[str]]] = [
        ("Run id", run.run_id, None), ("Created at", run.created_at, None), ("Tool version", run.tool_version, None),
        ("Component", f"{COMPONENT_ID} Excel writer (JSON log: B7, runs/{run.run_id}.json)", None),
        ("Ticker (I1)", co.ticker, None), ("Company", co.name, None), ("CIK", co.cik, None),
        ("SIC", f"{co.sic} {co.sic_description}", None), ("Fiscal year end (MMDD)", co.fiscal_year_end, None),
        ("Valuation date (I2)", m.valuation_date.isoformat(), None),
        ("Share price (I3)", m.price.value, USD_SH), ("Averaging window, years (I4)", a.averaging_years, "0"),
        ("Horizon, years (H)", a.horizon, "0"), ("High-growth years (M), then linear fade to terminal growth",
                                                 a.high_growth_years, "0"),
        ("Terminal growth (I5)", a.terminal_growth.value, PCT2),
        ("Historical ROIC (B3)", "n/a" if a.historical_roic is None else a.historical_roic.value,
         None if a.historical_roic is None else PCT2),
        ("Competitive advantage period, years", a.cap_years, "0"),
        ("Industry (I6)", f"{m.industry} ({m.industry_firms} firms)", None),
        ("Risk-free rate (I8)", m.rf.value, PCT2), ("Equity risk premium (I8)", m.erp.value, PCT2),
        ("Unlevered beta (I8)", m.unlevered_beta.value, BETA_FMT),
        (f"Implied growth, years 1–{a.high_growth_years} (B5)", run.solve.implied_growth, PCT2), ("Solver iterations", run.solve.iterations, "0"),
        ("Years of historical growth priced in (B5)",
         run.solve.implied_years_note if run.solve.implied_years_at_hist is None else run.solve.implied_years_at_hist,
         None if run.solve.implied_years_at_hist is None else "0.0"),
        ("WACC (B4)", run.wacc.wacc, PCT2),
    ]
    overrides = [(n, dp) for n, dp in [("ebit_margin", a.ebit_margin), ("tax_rate", a.tax_rate), ("da_pct", a.da_pct),
                                       ("capex_pct", a.capex_pct), ("nwc_pct", a.nwc_pct), ("price", m.price),
                                       ("rf", m.rf), ("erp", m.erp), ("unlevered_beta", m.unlevered_beta)]
                 if dp.source.source == "analyst override"]
    rows.append(("Analyst overrides", ", ".join(f"{n}={dp.value:g}" for n, dp in overrides) or "none", None))
    r = 3
    for label, v, fmt in rows:
        put(f"A{r}", label, BOLD)
        put(f"B{r}", v, FONT, fmt)
        r += 1
    r += 1
    put(f"A{r}", "Retrievals", BOLD); r += 1
    for j, hdr in enumerate(["Source", "URL", "Retrieved at", "Data points"]):
        put(f"{_col(1 + j)}{r}", hdr, HDR, fill=HEADER)
    r += 1
    for s, url, ts, cnt in _retrievals(run):
        put(f"A{r}", s); put(f"B{r}", url); put(f"C{r}", ts); put(f"D{r}", cnt, FONT, "0")
        r += 1
    r += 1
    put(f"A{r}", "Flags", BOLD); r += 1
    flags = all_flags(run) + [f"note: {x}" for x in run.fundamentals.notes]
    if not flags:
        put(f"A{r}", "none", SUB)
    for fl in flags:
        put(f"A{r}", fl, WARN)
        r += 1
    ws.column_dimensions["A"].width = 32
    ws.column_dimensions["B"].width = 70
    ws.column_dimensions["C"].width = 26
    ws.column_dimensions["D"].width = 12
