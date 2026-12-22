"""B6 — Excel workbook with live formulas.

Purpose:   write the analyst-facing workbook for one run. The model sheet reproduces the B5 model with
           LIVE Excel formulas in every metric mode (SPEC "Metric modes, target margin and growth path
           settings"): growth metric G ∈ {revenue, EBIT, FCFF, owner earnings} × profit metric
           P ∈ {EBIT margin, FCFF margin, owner-earnings margin}, horizon H ∈ {5, 10}, M high-growth years,
           fade on/off, target margin. The analyst can change any yellow input and the sheet recalculates;
           implied growth is stored as the B5 solver value (Goal Seek reproduces it by hand).
Level:     1 Code (formatting and formulas, one right answer; no LLM).
Inputs:    RunResult (models.py) — fundamentals (B2), market inputs (T2–T4), assumptions (B3),
           WACC (B4), solve result (B5, incl. growth_margin_grid and wacc_g_grid), flags.
Outputs:   .xlsx at `path` with sheets
             1 "Reverse DCF"  1 Market · 2 Historicals + averages (current EBIT / FCFF / owner-earnings margins,
                              historical FCFF, yearly ROIC) · 3 WACC · 4 Model settings (G, P, H, M, fade,
                              current margin, TARGET margin = yellow constant, discount rate = WACC or Ke) ·
                              5 Terminal period (EBIT mode: McKinsey CV with CAP; FCFF / OE modes: Gordon) ·
                              6 Implied growth (the answer) + historical growth of G + years priced in ·
                              7 Forecast (live rows: g_t fade, m_t path, G's value, revenue, flow build, DF, PV) ·
                              8 Check (Difference = DCF value − market EV or market cap; value per share) ·
                              9 growth × target-margin grid as a LIVE Excel Data Table (two-variable What-If
                                table, row input = ImpliedGrowth, column input = TargetMargin; both on this sheet
                                because Excel requires data-table input cells on the table's own sheet).
             2 "Sensitivity"  discount rate (WACC, or Ke in OE mode) × terminal growth grid of implied growth
                              (B5 values, not formulas).
             3 "Sources"      one row per DataPoint used + Conflicts table (both sides with filings).
             4 "Run log"      run id, timestamps, tool version, inputs, metric-mode settings, retrievals, flags.
           Colours: yellow fill = analyst-adjustable input; blue font = sourced number or solver result;
           black = formula. Arial everywhere. Every hard-coded sourced number has a short Source text.
           Workbook defined names point to the key cells (ImpliedGrowth, Difference, WACC, DiscountRate,
           CurrentMargin, TargetMargin, Horizon, HighGrowthYears, ValuePerShare, TVShare, TerminalValue,
           TerminalFlow, HistoricalROIC, CAPYears, ImpliedYears, GrowthMarginTable, …).
Formulas:  per year t (B5 module docstring): g_t = IF(t ≤ M, g, g − (g − g_T)(t − M)/(H − M));
           m_t = m0 + (m* − m0)·MIN(t, M)/M; G = revenue: Rev_t = Rev_{t−1}(1 + g_t); else X_t = X_{t−1}(1 + g_t),
           Rev_t = X_t / mX_t (mX_t = m_t if X is P's line, else X's current margin); flow = FCFF build (EBIT mode)
           or Rev_t·m_t (FCFF / OE modes); DF_t = 1/(1 + r)^t, r = WACC or Ke.
Data table: <f t="dataTable" ref=… dt2D="1" dtr="1" r1=ImpliedGrowth r2=TargetMargin/> on the top-left interior
           cell (openpyxl DataTableFormula); the interior cells hold the B5 grid values as cached values (the
           master cell's cached value is written into the saved XML by `_patch_cached_value`, openpyxl writes an
           empty <v/>). Excel recalculates them on load (fullCalcOnLoad).
Rules:     - An assumption that is not the plain average of the years shown (analyst override, tax-rate
             clamp, or any other difference) is written as the USED value (blue) with a comment saying
             why; otherwise the "used" cell is an AVERAGE formula. The workbook therefore always uses
             exactly the values the solver used.
           - Cell formulas use only + − × / ^, SUM, AVERAGE, MIN, IF with simple comparisons (tested by the small
             evaluator in tests/b6_helpers.py, which also checks the data table by substitution).
           - Internal consistency (sourced inputs vs. B4 values) is checked; a mismatch is added to the
             flags shown on the sheet (it does not stop the run).
Failure:   - Missing optional data (5-year-ago revenue, ST investments, net income, no debt) → "n/a" / 0 with a note.
           - No growth × margin grid (B5 ran without shares) → section 9 omitted.
           - Unwritable path → the openpyxl / OS error propagates (nothing to recover).
Spec:      SPEC.md sections "B5 model", "Metric modes, target margin and growth path settings" and B6.
"""
from __future__ import annotations

import pathlib
import re
import zipfile
from typing import Optional

from openpyxl import Workbook
from openpyxl.comments import Comment
from openpyxl.formatting.rule import FormulaRule
from openpyxl.styles import Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.workbook.defined_name import DefinedName
from openpyxl.worksheet.formula import DataTableFormula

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
NEAR_PRICE = PatternFill("solid", fgColor="C6EFCE", bgColor="C6EFCE")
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

METRIC_LABEL = {"revenue": "Revenue", "ebit": "EBIT", "fcf": "FCFF", "oe": "Owner earnings"}
PROFIT_LABEL = {"ebit_margin": "EBIT margin", "fcf_margin": "FCFF margin", "oe_margin": "Owner-earnings margin"}
MARGIN_OF = b5.MARGIN_OF


def _lc(label: str) -> str:
    """Lower-case a metric label for use mid-sentence, keeping acronyms (EBIT, FCFF)."""
    return " ".join(w if w.split("-")[0].isupper() else w.lower() for w in label.split(" "))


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
    dt = _model_sheet(wb.active, run, names)
    _sensitivity_sheet(wb.create_sheet("Sensitivity"), run)
    _sources_sheet(wb.create_sheet("Sources"), run)
    _runlog_sheet(wb.create_sheet("Run log"), run)
    for name, ref in names.items():
        col, row = ref.rstrip("0123456789"), ref[len(ref.rstrip("0123456789")):]
        if ":" in ref:
            a_, b_ = ref.split(":")
            attr = f"'{MODEL_SHEET}'!{_abs(a_)}:{_abs(b_)}"
        else:
            attr = f"'{MODEL_SHEET}'!${col}${row}"
        wb.defined_names[name] = DefinedName(name, attr_text=attr)
    wb.calculation.fullCalcOnLoad = True
    path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(path)
    if dt is not None and isinstance(dt[1], (int, float)):
        _patch_cached_value(path, 1, dt[0], dt[1])
    return path


def _patch_cached_value(path: pathlib.Path, sheet_no: int, coord: str, value: float) -> bool:
    """Write `value` as the cached <v> of the data-table master cell `coord` in xl/worksheets/sheet{sheet_no}.xml.

    openpyxl serialises a DataTableFormula cell as <f t="dataTable" …/><v/> (no cached value). Returns True if
    patched; the workbook is left unchanged if the element is not found (Excel recalculates it anyway).
    """
    member = f"xl/worksheets/sheet{sheet_no}.xml"
    with zipfile.ZipFile(path) as z:
        items = [(i, z.read(i.filename)) for i in z.infolist()]
    pat = re.compile(rb'(<c r="' + coord.encode() + rb'"[^>]*>\s*<f [^>]*t="dataTable"[^>]*/>\s*)(<v\s*/>|<v></v>)')
    done = False
    out = []
    for info, data in items:
        if info.filename == member:
            data, k = pat.subn(lambda mt: mt.group(1) + b"<v>" + repr(float(value)).encode() + b"</v>", data, count=1)
            done = k == 1
        out.append((info, data))
    if done:
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
            for info, data in out:
                z.writestr(info, data)
    return done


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
    extra = [x for x in (a.historical_roic, a.fcf_margin, a.oe_margin, a.target_margin, a.base_metric)
             if x is not None]
    for dp in (a.base_revenue, a.ebit_margin, a.tax_rate, a.da_pct, a.capex_pct, a.nwc_pct, a.terminal_growth, *extra):
        if any(dp is x for _, x in out):
            continue
        out.append(("Assumptions", dp))
    return out


# ---------------------------------------------------------------- sheet 1: model
def _abs(ref: str) -> str:
    """'C12' → '$C$12'."""
    c = ref.rstrip("0123456789")
    return f"${c}${ref[len(c):]}"


def _model_sheet(ws, run: RunResult, names: dict[str, str]) -> Optional[tuple[str, object]]:
    """Write the model sheet. Returns (master cell, cached value) of the growth × target-margin Data Table, or None."""
    ws.title = MODEL_SHEET
    ws.sheet_view.showGridLines = False
    w = _Writer(ws)
    put = w.put
    f, m, a, wr, sr = run.fundamentals, run.market, run.assumptions, run.wacc, run.solve
    co = run.company
    G, P = a.growth_metric, a.profit_metric
    equity = P == "oe_margin"
    ebit_mode = P == "ebit_margin"
    g_name, p_name = METRIC_LABEL[G], PROFIT_LABEL[P]
    rate_name = "cost of equity (Ke)" if equity else "WACC"
    value_name = "equity value" if equity else "enterprise value"
    flow_name = {"ebit_margin": "FCFF", "fcf_margin": "FCFF", "oe_margin": "owner earnings"}[P]

    n = a.averaging_years
    years = sorted(f.fiscal_years)[-n:]
    n = len(years)
    h = a.horizon
    mh = a.high_growth_years
    gm = sr.growth_margin_grid or {}
    n_dt = len(gm.get("growth", [])) if gm.get("values") else 0
    yc = [_col(3 + i) for i in range(n)]            # FY columns
    avg_c = _col(3 + n)                              # average / used column
    src_c = _col(3 + n + 1)                          # Source column
    last_col = max(3 + n + 1, 3 + h, 3 + n_dt)
    span_cols = [_col(i) for i in range(1, last_col + 1)]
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
    put("A2", f"Question: what growth of {_lc(g_name)} over the next {h} years does the share price on "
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
    shares_r = f"C{r}"; names["Shares"] = shares_r; r += 1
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
    section(r, f"2  Last {n} fiscal years (10-K) → average ratios (current margins) used by the model")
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
        ("net_income", "Net income (owner earnings ≈ net income)"),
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
        if dps:
            src(r, _series_source(dps))
        else:
            src(r, "not reported in SEC XBRL" + (" (NetIncomeLoss / ProfitLoss) → owner-earnings margin n/a"
                                                 if item == "net_income" else ""))
        rows[item] = r
        r += 1

    put(f"A{r}", "Ratios", BOLD)
    r += 1
    used: dict[str, str] = {}

    def ratio_row(key: str, label: str, cells: list[Optional[tuple[str, float]]], dp: Optional[DataPoint],
                  nm: str, na_reason: str = "") -> None:
        """One ratio row: yearly formulas (or n/a) and the used value (AVERAGE formula, or the B3 value + comment)."""
        nonlocal r
        put(f"A{r}", label)
        vals = []
        for c, cell in zip(yc, cells):
            if cell is None:
                put(f"{c}{r}", "n/a", SUB, border=BOX)
            else:
                put(f"{c}{r}", cell[0], FONT, PCT, border=BOX)
                vals.append(cell[1])
        cell = f"{avg_c}{r}"
        if dp is None:
            put(cell, "n/a", SUB, border=BOX)
            src(r, na_reason or "not computable")
            r += 1
            return
        computed = sum(vals) / len(vals) if vals and len(vals) == n else None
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

    def simple_cells(num: str, den: str) -> list[Optional[tuple[str, float]]]:
        out = []
        for c, fy in zip(yc, years):
            nv = f.annual.get(num, {}).get(fy)
            dv = f.annual.get(den, {}).get(fy)
            out.append(None if nv is None or dv is None or dv.value == 0
                       else (f"={c}{rows[num]}/{c}{rows[den]}", nv.value / dv.value))
        return out

    for key, label, num, den, dp, nm in [
        ("ebit_margin", "EBIT margin = EBIT / revenue", "ebit", "revenue", a.ebit_margin, "EbitMargin"),
        ("tax_rate", "Effective tax rate = tax / pre-tax income", "tax", "pretax", a.tax_rate, "TaxRate"),
        ("da_pct", "D&A, % of revenue", "da", "revenue", a.da_pct, "DaPct"),
        ("capex_pct", "Capex, % of revenue", "capex", "revenue", a.capex_pct, "CapexPct"),
        ("nwc_pct", "Net working capital, % of revenue", "nwc", "revenue", a.nwc_pct, "NwcPct"),
    ]:
        ratio_row(key, label, simple_cells(num, den), dp, nm)
    tax_abs = _abs(used["tax_rate"])

    # historical FCFF (needs NWC of the year before the window) → FCFF margin
    nwc_series = f.annual.get("nwc", {})
    fcff_ok = years and all(f.annual.get(k, {}).get(fy) is not None
                            for k in ("ebit", "da", "capex", "nwc") for fy in years) \
        and nwc_series.get(years[0] - 1) is not None
    fcf_cells: list[Optional[tuple[str, float]]] = [None] * n
    if fcff_ok:
        prior = nwc_series[years[0] - 1]
        put(f"A{r}", "Net working capital at the prior FY end")
        for j, c in enumerate(yc):
            if j == 0:
                put(f"{c}{r}", prior.value, BLUE, USD, border=BOX)
            else:
                put(f"{c}{r}", f"={yc[j - 1]}{rows['nwc']}", FONT, USD, border=BOX)
        src(r, f"{_short_source(prior)}; later years = NWC row of the previous column")
        rows["nwc_prior"] = r
        r += 1
        put(f"A{r}", "FCFF = EBIT × (1 − tax used) + D&A − Capex − (NWC − NWC prior)")
        for c in yc:
            put(f"{c}{r}", f"={c}{rows['ebit']}*(1-{tax_abs})+{c}{rows['da']}-{c}{rows['capex']}"
                           f"-({c}{rows['nwc']}-{c}{rows['nwc_prior']})", FONT, USD, border=BOX)
        src(r, "formula (SPEC Metric modes: historical FCFF with the tax rate used by the model)")
        rows["fcff"] = r
        r += 1
        yearly = a.yearly_ratios.get("fcf_margin", {})
        fcf_cells = [(f"={c}{rows['fcff']}/{c}{rows['revenue']}", yearly.get(fy, float("nan")))
                     for c, fy in zip(yc, years)]
    ratio_row("fcf_margin", "FCFF margin = FCFF / revenue", fcf_cells, a.fcf_margin, "FcfMargin",
              "FCFF not computable (a line or the prior-year NWC is missing)")
    ratio_row("oe_margin", "Owner-earnings margin = net income / revenue", simple_cells("net_income", "revenue"),
              a.oe_margin, "OeMargin", "net income not reported → owner-earnings mode not available")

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

    # ---- 4 Model settings (analyst choices)
    section(r, "4  Model settings (analyst choices)")
    r += 1
    put(f"A{r}", "Growth metric G (grows at the implied growth)")
    put(f"C{r}", g_name, BLUE_BOLD, border=BOX)
    src(r, "analyst choice (run setting: the forecast rows depend on it — re-run the tool to change)")
    names["GrowthMetric"] = f"C{r}"; r += 1
    put(f"A{r}", "Profit metric P (modelled margin; fixes the flow valued)")
    put(f"C{r}", p_name, BLUE_BOLD, border=BOX)
    src(r, f"analyst choice (run setting): flow valued = {flow_name}, discounted at {rate_name}, compared with "
           f"{'market cap' if equity else 'market EV'}")
    names["ProfitMetric"] = f"C{r}"; r += 1
    put(f"A{r}", "Forecast horizon, years (H)")
    put(f"C{r}", h, BLUE, "0", border=BOX)
    src(r, "model setting (5 or 10; sets the number of forecast columns — re-run the tool to change)")
    hz_r = f"C{r}"; names["Horizon"] = hz_r; r += 1
    put(f"A{r}", "High-growth years at the implied growth (M)")
    put(f"C{r}", mh, BLUE, "0", YELLOW, BOX)
    src(r, "model setting: years 1–M grow at the implied growth and the margin reaches its target in year M "
           "(1 ≤ M ≤ H; M = H → no fade)")
    m_r = f"C{r}"; names["HighGrowthYears"] = m_r; r += 1
    put(f"A{r}", "Fade to terminal growth after year M")
    put(f"C{r}", f'=IF({m_r}<{hz_r},"on","off")', BOLD, border=BOX)
    src(r, "model setting: on = linear fade from year M+1 to terminal growth in year H; off ⇔ M = H (constant growth)")
    names["Fade"] = f"C{r}"; r += 1
    cur_dp = {"ebit_margin": a.ebit_margin, "fcf_margin": a.fcf_margin, "oe_margin": a.oe_margin}[P]
    put(f"A{r}", f"Current {_lc(p_name)} (m0)")
    put(f"C{r}", f"={used[P]}", BOLD, PCT2, border=BOX)
    src(r, f"section 2, {n}-year average ({cur_dp.source.source}"
           + (", analyst override" if cur_dp.source.source == "analyst override" else "") + ")")
    cm_r = f"C{r}"; names["CurrentMargin"] = cm_r; r += 1
    tdp = a.target_margin
    put(f"A{r}", f"Target {_lc(p_name)} (m*), reached linearly by year M", BOLD)
    put(f"C{r}", tdp.value if tdp is not None else cur_dp.value, BLUE_BOLD, PCT2, YELLOW, BOX)
    src(r, ("analyst assumption" if tdp is not None and tdp.source.source == "analyst assumption"
            else "default = current margin (constant margin)")
        + " — m_t = m0 + (m* − m0) × MIN(t, M) / M")
    tm_r = f"C{r}"; names["TargetMargin"] = tm_r; r += 1
    put(f"A{r}", f"Discount rate = {rate_name}", BOLD)
    put(f"C{r}", f"={ke_r if equity else wacc_r}", BOLD, PCT2, border=BOX)
    src(r, "section 3" + (" (owner earnings are an equity flow)" if equity else ""))
    rate_r = f"C{r}"; names["DiscountRate"] = rate_r; r += 1
    own = MARGIN_OF.get(G)
    gmm_r = None
    if G != "revenue":
        put(f"A{r}", f"Margin of {g_name} used to derive revenue (revenue = {g_name} / margin)")
        if own == P:
            put(f"C{r}", "m_t (path above)", SUB, border=BOX)
            src(r, f"{g_name} is the profit metric's line: revenue_t = {g_name}_t / m_t")
        else:
            put(f"C{r}", f"={used[own]}", FONT, PCT2, border=BOX)
            src(r, f"section 2, current {_lc(PROFIT_LABEL[own])} held constant (SPEC Metric modes)")
            gmm_r = f"C{r}"
        r += 1
    r += 1

    # ---- 5 Terminal period
    section(r, f"5  Terminal period (after year {h})")
    r += 1
    put(f"A{r}", "Terminal growth rate")
    put(f"C{r}", a.terminal_growth.value, BLUE, PCT, YELLOW, BOX)
    src(r, f"{a.terminal_growth.source.source}: {a.terminal_growth.source.description}. Usual range 2–3% for US companies")
    gt_r = f"C{r}"; names["TerminalGrowth"] = gt_r; r += 1
    put(f"A{r}", "Sanity check")
    put(f"C{r}", f'=IF({gt_r}>={rate_r},"Error: must be below the discount rate",'
                 f'IF({gt_r}>{rf_r},"Above risk-free rate: too high","OK"))', BOLD)
    src(r, "rule of thumb: terminal growth should not exceed the risk-free rate")
    r += 1
    put(f"A{r}", "Historical ROIC (avg of yearly ROIC, section 2)")
    roic_dp = a.historical_roic
    if roic_dp is not None:
        put(f"C{r}", roic_dp.value, BLUE, PCT, border=BOX,
            comment=f"{roic_dp.source.description}. Computed by B3 with the tax rate used by the model.")
        src(r, "derived from SEC XBRL (equity, debt, cash)"
               + (" — ≤ 0: treated as n/a, no CAP term" if roic_dp.value <= 0 else "")
               + ("" if ebit_mode else " — information only in this mode"))
    else:
        reason = next((x for x in a.flags if x.startswith("Historical ROIC n/a")), "Historical ROIC n/a")
        put(f"C{r}", "n/a", SUB, border=BOX)
        src(r, reason)
    roic_r = f"C{r}"; names["HistoricalROIC"] = roic_r; r += 1
    forced = next((x for x in a.flags if x.startswith("Competitive advantage period set to 0")), "")
    put(f"A{r}", "Competitive advantage period (CAP), years")
    if ebit_mode:
        put(f"C{r}", a.cap_years, BLUE, "0", YELLOW, BOX)
        src(r, "analyst input (0–20 years): years the company keeps earning the historical ROIC on new capital; "
               "0 = returns fall to WACC after year " f"{h}" + (f" — {forced}" if forced else ""))
    else:
        put(f"C{r}", a.cap_years, BLUE, "0", border=BOX)
        src(r, "not used: Gordon terminal value in this mode (CAP applies to the EBIT-margin mode only)"
               + (f" — {forced}" if forced else ""))
    cap_r = f"C{r}"; names["CAPYears"] = cap_r; r += 1
    if ebit_mode:
        put(f"A{r}", "K = terminal growth / ROIC (investment rate)")
        if roic_dp is not None:
            put(f"C{r}", f"=IF({roic_r}<=0,0,{gt_r}/{roic_r})", FONT, PCT, border=BOX)
            src(r, "McKinsey: share of NOPAT reinvested during the CAP (0 if ROIC ≤ 0)")
        else:
            put(f"C{r}", 0, FONT, PCT, border=BOX)
            src(r, "historical ROIC n/a → 0 (no CAP term)")
        k_r = f"C{r}"; names["InvestmentRateK"] = k_r; r += 1
        tf_row = r
        put(f"A{r}", f"NOPAT FY{a.base_year + h + 1} = NOPAT FY{a.base_year + h} × (1 + terminal growth)")
        tf_r = f"C{r}"; names["NOPATTerminal"] = tf_r; names["TerminalFlow"] = tf_r; r += 1
        put(f"A{r}", "CAP term = K × NOPAT × N × (ROIC − WACC) / (WACC × (1 + WACC))")
        if roic_dp is not None:
            put(f"C{r}", f"={k_r}*{tf_r}*{cap_r}*({roic_r}-{rate_r})/({rate_r}*(1+{rate_r}))", FONT, USD, border=BOX)
            src(r, "value of growth during the CAP (negative if ROIC < WACC)")
        else:
            put(f"C{r}", 0, FONT, USD, border=BOX)
            src(r, "historical ROIC n/a → no CAP term")
        capv_r = f"C{r}"; names["CAPValue"] = capv_r; r += 1
        put(f"A{r}", f"Continuing value at end of FY{a.base_year + h} = NOPAT / WACC + CAP term", BOLD)
        put(f"C{r}", f"={tf_r}/{rate_r}+{capv_r}", BOLD, USD, border=BOX)
        src(r, "McKinsey (Koller et al., Valuation); CAP = 0 → NOPAT / WACC")
    else:
        tf_row = r
        put(f"A{r}", f"{flow_name[0].upper() + flow_name[1:]} FY{a.base_year + h + 1} = "
                     f"{flow_name} FY{a.base_year + h} × (1 + terminal growth)")
        tf_r = f"C{r}"; names["TerminalFlow"] = tf_r; r += 1
        put(f"A{r}", f"Continuing value at end of FY{a.base_year + h} = {flow_name} FY{a.base_year + h + 1} / "
                     f"({'Ke' if equity else 'WACC'} − terminal growth)", BOLD)
        put(f"C{r}", f"={tf_r}/({rate_r}-{gt_r})", BOLD, USD, border=BOX)
        src(r, "Gordon growth (SPEC Metric modes: FCFF / owner-earnings modes)")
    tv_r = f"C{r}"; names["TerminalValue"] = tv_r; r += 2

    # ---- 6 Answer (cells referenced before they are known → reserve rows)
    section(r, f"6  Implied growth of {_lc(g_name)} (the answer)")
    r += 1
    g_row = r
    base_fy = a.base_year
    if h > mh:
        g_label = (f"Implied {_lc(g_name)} growth, years 1–{mh}, then linear fade to terminal growth by year {h} "
                   f"(FY{base_fy + 1}–FY{base_fy + mh})")
    else:
        g_label = f"Implied {_lc(g_name)} growth per year, years 1–{h} (FY{base_fy + 1}–FY{base_fy + h}), no fade"
    put(f"A{r}", g_label, BOLD)
    g_r = f"C{r}"; names["ImpliedGrowth"] = g_r
    r += 1
    rev_base_hist = f"{yc[-1]}{rows['revenue']}" if years and years[-1] == base_fy else None
    hist_formula = None
    if G == "revenue":
        put(f"A{r}", "Historical revenue growth per year (5-year CAGR)")
        if rev5_r and rev_base_hist:
            k = (base_fy - rev5.fiscal_year) if rev5.fiscal_year else 5
            hist_formula = f"=({rev_base_hist}/{rev5_r})^(1/{k})-1"
    else:
        hist_row = {"ebit": rows.get("ebit"), "fcf": rows.get("fcff"), "oe": rows.get("net_income")}[G]
        k = years[-1] - years[0] if years else 0
        put(f"A{r}", f"Historical {_lc(g_name)} growth per year (CAGR FY{years[0]}–FY{years[-1]})")
        if a.hist_growth_metric is not None and hist_row is not None and k > 0:
            hist_formula = f"=({yc[-1]}{hist_row}/{yc[0]}{hist_row})^(1/{k})-1"
    if hist_formula:
        put(f"C{r}", hist_formula, BOLD, PCT, border=BOX)
    else:
        put(f"C{r}", "n/a", SUB, border=BOX)
        src(r, next((x for x in a.flags if x.startswith("historical") or x.startswith("5-year historical")),
                    "historical growth n/a"))
    hist_r = f"C{r}"; names["HistCAGR"] = hist_r; r += 1
    put(f"A{r}", "Gap: implied − historical")
    if hist_formula:
        put(f"C{r}", f"={g_r}-{hist_r}", BOLD, PCT, border=BOX)
    else:
        put(f"C{r}", "n/a", SUB, border=BOX)
    names["Gap"] = f"C{r}"; r += 1
    put(f"A{r}", "Years of historical growth priced in")
    if sr.implied_years_at_hist is not None:
        put(f"C{r}", sr.implied_years_at_hist, BLUE_BOLD, "0.0", RESULT, BOX,
            comment=f"solved by the tool, B5; Mauboussin market-implied growth duration: years of {_lc(g_name)} "
                    f"growth at its historical rate (constant margins, then the same terminal rule) for DCF value = "
                    f"market value; integer horizons 0–60, linear interpolation.")
        src(r, f"B5 solver (Mauboussin): {sr.implied_years_note}")
    else:
        put(f"C{r}", sr.implied_years_note or "n/a", SUB, border=BOX)
        src(r, "B5 solver (Mauboussin market-implied growth duration): not computable")
    names["ImpliedYears"] = f"C{r}"; r += 2

    # ---- 7 Forecast
    section(r, "7  Forecast", source_header=False)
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
    keys = ["growth", "margin"] + (["metric"] if G != "revenue" else []) + ["rev"]
    keys += ["ebit", "nopat", "da", "capex", "dnwc", "flow"] if ebit_mode else ["flow"]
    keys += ["df", "pv"]
    R = {k: t_row + 1 + i for i, k in enumerate(keys)}
    growth_lbl = (f"{g_name} growth (years 1–M implied; then linear fade to terminal growth by year H)"
                  if h > mh else f"{g_name} growth (implied, all years)")
    rev_lbl = "Revenue" if G == "revenue" else (
        f"Revenue = {g_name} / {'m_t' if own == P else _lc(PROFIT_LABEL[own])}")
    labels = {"growth": growth_lbl, "margin": f"{p_name} m_t = m0 + (m* − m0) × MIN(t, M) / M",
              "metric": f"{g_name} (grows at the growth row)", "rev": rev_lbl,
              "ebit": "EBIT = revenue × EBIT margin m_t", "nopat": "NOPAT = EBIT × (1 − tax)",
              "da": "+ D&A", "capex": "− Capex", "dnwc": "− Increase in working capital",
              "flow": "FCFF" if ebit_mode else (f"FCFF = revenue × FCFF margin m_t" if P == "fcf_margin"
                                                else "Owner earnings = revenue × owner-earnings margin m_t"),
              "df": f"Discount factor = 1 / (1 + {'Ke' if equity else 'WACC'})^t",
              "pv": f"PV of {flow_name}"}
    for k, row in R.items():
        put(f"A{row}", labels[k], BOLD if k in ("rev", "flow", "metric") else FONT)

    g_abs, gt_abs, m_abs, h_abs = _abs(g_r), _abs(gt_r), _abs(m_r), _abs(hz_r)
    cm_abs, tm_abs, rate_abs = _abs(cm_r), _abs(tm_r), _abs(rate_r)
    c0 = fc[0]
    # t = 0
    put(f"{c0}{R['margin']}", f"={cm_abs}", FONT, PCT)
    if G == "revenue":
        if rev_base_hist and _close(f.annual["revenue"][base_fy].value, a.base_revenue.value):
            put(f"{c0}{R['rev']}", f"={rev_base_hist}", FONT, USD)
        else:
            put(f"{c0}{R['rev']}", a.base_revenue.value, BLUE, USD, comment=f"Base revenue used by the solver: "
                f"{a.base_revenue.source.source} — {a.base_revenue.source.description}")
    else:
        hist_row = {"ebit": rows.get("ebit"), "fcf": rows.get("fcff"), "oe": rows.get("net_income")}[G]
        bm = a.base_metric
        base_hist = f"{yc[-1]}{hist_row}" if hist_row is not None and years and years[-1] == base_fy else None
        hist_v = None
        if base_hist is not None:
            hist_v = (f.annual[{"ebit": "ebit", "oe": "net_income"}[G]][base_fy].value if G != "fcf"
                      else a.yearly_ratios.get("fcf_margin", {}).get(base_fy, float("nan"))
                      * f.annual["revenue"][base_fy].value)
        if base_hist is not None and _close(hist_v, bm.value, 1e-9):
            put(f"{c0}{R['metric']}", f"={base_hist}", BOLD, USD)
        else:
            put(f"{c0}{R['metric']}", bm.value, BLUE, USD, comment=f"Base {g_name} used by the solver: "
                f"{bm.source.source} — {bm.source.description}")
    mx = (lambda c: f"{c}{R['margin']}") if own == P else (lambda c: _abs(gmm_r))
    if G != "revenue":
        put(f"{c0}{R['rev']}", f"={c0}{R['metric']}/{mx(c0)}", FONT, USD,
            comment="Year-0 revenue implied by the base metric at the year-0 margin (B5 design choice); "
                    "used for the year-1 working-capital change.")
    names["BaseRevenue"] = f"{c0}{R['rev']}"

    for i in range(1, h + 1):
        c, p = fc[i], fc[i - 1]
        put(f"{c}{R['growth']}", f"=IF({c}{t_row}<={m_abs},{g_abs},"
                                 f"{g_abs}-({g_abs}-{gt_abs})*({c}{t_row}-{m_abs})/({h_abs}-{m_abs}))", FONT, PCT)
        put(f"{c}{R['margin']}", f"={cm_abs}+({tm_abs}-{cm_abs})*MIN({c}{t_row},{m_abs})/{m_abs}", FONT, PCT)
        if G == "revenue":
            put(f"{c}{R['rev']}", f"={p}{R['rev']}*(1+{c}{R['growth']})", BOLD, USD)
        else:
            put(f"{c}{R['metric']}", f"={p}{R['metric']}*(1+{c}{R['growth']})", BOLD, USD)
            put(f"{c}{R['rev']}", f"={c}{R['metric']}/{mx(c)}", BOLD, USD)
        if ebit_mode:
            put(f"{c}{R['ebit']}", f"={c}{R['rev']}*{c}{R['margin']}", FONT, USD)
            put(f"{c}{R['nopat']}", f"={c}{R['ebit']}*(1-{_abs(used['tax_rate'])})", FONT, USD)
            put(f"{c}{R['da']}", f"={c}{R['rev']}*{_abs(used['da_pct'])}", FONT, USD)
            put(f"{c}{R['capex']}", f"=-{c}{R['rev']}*{_abs(used['capex_pct'])}", FONT, USD)
            put(f"{c}{R['dnwc']}", f"=-({c}{R['rev']}-{p}{R['rev']})*{_abs(used['nwc_pct'])}", FONT, USD)
            put(f"{c}{R['flow']}", f"=SUM({c}{R['nopat']}:{c}{R['dnwc']})", BOLD, USD)
        else:
            put(f"{c}{R['flow']}", f"={c}{R['rev']}*{c}{R['margin']}", BOLD, USD)
        put(f"{c}{R['df']}", f"=1/(1+{rate_abs})^{c}{t_row}", FONT, DF_FMT)
        put(f"{c}{R['pv']}", f"={c}{R['flow']}*{c}{R['df']}", FONT, USD)
    r = R["pv"] + 2

    # ---- 8 Check
    last = fc[h]
    section(r, "8  Check: does the DCF match the market?", source_header=False)
    r += 1
    put(f"A{r}", f"Sum of PV of {flow_name}, years 1–{h}")
    put(f"C{r}", f"=SUM({fc[1]}{R['pv']}:{last}{R['pv']})", FONT, USD, border=BOX)
    spv_r = f"C{r}"; names["SumPV"] = spv_r; r += 1
    tf_src = "NOPAT" if ebit_mode else flow_name
    put(tf_r, f"={last}{R['nopat' if ebit_mode else 'flow']}*(1+{gt_r})", FONT, USD, border=BOX)
    src(tf_row, f"formula ({tf_src} of year {h}, forecast section 7)")
    put(f"A{r}", "PV of continuing value (section 5) × discount factor of the last forecast year")
    put(f"C{r}", f"={tv_r}*{last}{R['df']}", FONT, USD, border=BOX)
    pvtv_r = f"C{r}"; names["PVTerminalValue"] = pvtv_r; r += 1
    put(f"A{r}", f"DCF {value_name}", BOLD)
    put(f"C{r}", f"={spv_r}+{pvtv_r}", BOLD, USD, border=BOX)
    dcf_r = f"C{r}"; names["DCF_EV"] = dcf_r; names["DCFValue"] = dcf_r; r += 1
    if equity:
        put(f"A{r}", "Market cap (section 1) — owner earnings are an equity flow")
        put(f"C{r}", f"={mcap_r}", FONT, USD, border=BOX)
    else:
        put(f"A{r}", "Market enterprise value (section 1)")
        put(f"C{r}", f"={mev_r}", FONT, USD, border=BOX)
    names["MarketEV"] = f"C{r}"; names["MarketValue"] = f"C{r}"; mev2_r = f"C{r}"; r += 1
    put(f"A{r}", "Difference (should be 0)", BOLD)
    put(f"C{r}", f"={dcf_r}-{mev2_r}", BOLD, USD, RESULT, BOX)
    diff_r = f"C{r}"; names["Difference"] = diff_r; r += 1
    put(f"A{r}", "Share of value from terminal value")
    put(f"C{r}", f"={pvtv_r}/{dcf_r}", FONT, PCT, border=BOX)
    names["TVShare"] = f"C{r}"
    put(f"D{r}", f'=IF(C{r}>{config.TV_SHARE_FLAG},"High: most of the value sits after year {h}","")', WARN)
    r += 1
    if equity:
        put(f"A{r}", "DCF value per share = DCF equity value / diluted shares", BOLD)
        put(f"C{r}", f"={dcf_r}/{shares_r}", BOLD, USD_SH, RESULT, BOX)
    else:
        put(f"A{r}", "DCF value per share = (DCF EV − debt + cash) / diluted shares", BOLD)
        put(f"C{r}", f"=({dcf_r}-{debt_r}+{cash_r})/{shares_r}", BOLD, USD_SH, RESULT, BOX)
    vps_r = f"C{r}"; names["ValuePerShare"] = vps_r; r += 1
    put(f"A{r}", "Share price (section 1)")
    put(f"C{r}", f"={price_r}", FONT, USD_SH, border=BOX)
    r += 1
    put(f"A{r}", "Value per share − share price (should be ≈ 0)")
    put(f"C{r}", f"={vps_r}-{price_r}", FONT, USD_SH, border=BOX)
    r += 2

    # implied growth cell (needs the Difference address for the comment)
    put(g_r, sr.implied_growth, BIG, PCT2, RESULT, BOX, comment=(
        f"Solved by the tool (B5, bisection, {sr.iterations} iterations) so that {diff_r} = 0, i.e. DCF {value_name} "
        f"= {'market cap' if equity else 'market EV'}. To reproduce by hand: Data → What-If Analysis → Goal Seek: "
        f"set cell {diff_r} to value 0 by changing cell {g_r}. If you change any input, the Difference moves away "
        f"from 0 until you Goal Seek again."))
    put(f"D{g_row}", f"← found so that DCF value = {'market cap' if equity else 'market EV'} "
                     f"(Difference cell {diff_r} = 0)", SUB)

    # ---- 9 growth × target-margin Data Table (live; input cells must be on this sheet)
    dt = None
    if n_dt:
        dt = _data_table(ws, put, section, r, gm, g_r, tm_r, vps_r, price_r, g_name, p_name, mh)
        names["GrowthMarginTable"] = dt[2]
        dt = dt[:2]

    ws.column_dimensions["A"].width = 58
    ws.column_dimensions["B"].width = 2
    for i in range(3, last_col + 1):
        ws.column_dimensions[_col(i)].width = 13
    ws.column_dimensions[src_c].width = max(ws.column_dimensions[src_c].width or 13, 13)
    return dt


def _data_table(ws, put, section, r: int, gm: dict, g_r: str, tm_r: str, vps_r: str, price_r: str,
                g_name: str, p_name: str, mh: int) -> tuple[str, object, str]:
    """Section 9: two-variable Excel Data Table {=TABLE(ImpliedGrowth, TargetMargin)} on the value per share.

    Layout: corner = '=ValuePerShare'; header row = growth values (row input cell ImpliedGrowth); header column
    = target margins (column input cell TargetMargin); interior = <f t="dataTable" ref=.. dt2D="1" dtr="1"
    r1=ImpliedGrowth r2=TargetMargin/> on the top-left interior cell. Stored (cached) interior values are the
    B5 values (growth_margin_grid), so the table reads correctly before Excel recalculates.
    Returns (master cell, cached value of the master cell, interior range).
    """
    growths, margins, vals = gm["growth"], gm["margin"], gm["values"]
    price = gm.get("price")
    section(r, f"9  Value per share ($): implied {_lc(g_name)} growth (columns) × target {_lc(p_name)} "
               f"(rows) — live Excel Data Table", source_header=False)
    r += 1
    put(f"A{r}", f"Excel What-If Data Table {{=TABLE({g_r},{tm_r})}}: each cell = DCF value per share ({vps_r}) "
                 f"with the column's growth in place of the implied growth ({g_r}) and the row's target margin in "
                 f"place of the target margin ({tm_r}); every other input as above. Live: recalculates when any "
                 f"input changes (if Excel is set to 'Automatic except for data tables', press F9).", SUB)
    r += 1
    put(f"A{r}", f"Stored values = computed by the tool (B5, same model); Excel replaces them on recalculation. "
                 f"Green = within ±5% of the share price ({price_r}). Growth columns: implied growth "
                 f"{', '.join(f'{x * 100:+.0f}' for x in b5.GROWTH_STEPS)} pp; target-margin rows: current ± "
                 f"k × {gm.get('margin_step', 0):.1%}" + (" (rows with a margin ≤ 0 dropped)"
                                                         if len(margins) < len(b5.MARGIN_KS) else "")
                 + f"; margin reached by year {mh}.", SUB)
    r += 1
    r0 = r
    put(f"A{r0}", f"Target {_lc(p_name)} ↓   ·   {g_name} growth, years 1–M →", BOLD)
    put(f"C{r0}", f"={vps_r}", BOLD, USD_SH, border=BOX)
    cols = [_col(4 + j) for j in range(len(growths))]
    for c, g in zip(cols, growths):
        put(f"{c}{r0}", g, HDR, PCT2, HEADER, BOX)
    cur = gm.get("current_margin")
    for i, mg in enumerate(margins):
        row = r0 + 1 + i
        put(f"C{row}", mg, BOLD, PCT2, BASE if cur is not None and abs(mg - cur) < 1e-12 else None, BOX)
        if cur is not None and abs(mg - cur) < 1e-12:
            put(f"A{row}", "current margin (m0)", SUB)
        for j, c in enumerate(cols):
            v = vals[j][i] if j < len(vals) and i < len(vals[j]) else None
            put(f"{c}{row}", "n/a" if v is None else v, FONT, USD_SH, border=BOX)
    master = f"{cols[0]}{r0 + 1}"
    ref = f"{master}:{cols[-1]}{r0 + len(margins)}"
    cached = ws[master].value
    ws[master].value = DataTableFormula(ref=ref, dt2D=True, dtr=True, r1=g_r, r2=tm_r)
    if price:
        ws.conditional_formatting.add(ref, FormulaRule(
            formula=[f"ABS({master}/{_abs(price_r)}-1)<=0.05"], fill=NEAR_PRICE, stopIfTrue=False))
    return master, cached, ref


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
    equity = a.profit_metric == "oe_margin"
    rate_lbl = "Ke" if equity else "WACC"
    rate_long = "cost of equity Ke" if equity else "WACC"
    base_rate = sr.discount_rate if sr.discount_rate is not None else (run.wacc.cost_of_equity if equity
                                                                       else run.wacc.wacc)
    g_name = _lc(METRIC_LABEL[a.growth_metric])
    put("A1", f"Sensitivity of the implied {g_name} growth", TITLE)
    put("A2", "Values computed by the tool (B5) with the same model as sheet 'Reverse DCF' (bisection solve for each cell); "
              f"they are values, not live formulas. 'n/a' = terminal growth ≥ {rate_lbl} or no solution in "
              f"[{b5.G_LOW:.0%}, {b5.G_HIGH:.0%}]. Growth path in every cell: implied growth for years 1–"
              f"{a.high_growth_years}, then linear fade to terminal growth by year {a.horizon}; target margin as on "
              f"the model sheet.", SUB)
    if a.profit_metric == "ebit_margin":
        roic_txt = (f"Continuing value: CAP {a.cap_years} years"
                    + (f", historical ROIC {a.historical_roic.value:.2%} fixed in every cell (WACC varies by row)."
                       if a.historical_roic is not None and a.cap_years else " (CV = NOPAT / WACC of each row)."))
    else:
        roic_txt = f"Continuing value: Gordon growth on the year-{a.horizon} flow at the {rate_long} of each row."
    put("A3", "Shaded cell = base case (the inputs on the model sheet). " + roic_txt, SUB)
    put("A4", f"The growth × target-margin grid (value per share) is a live Excel Data Table on sheet "
              f"'{MODEL_SHEET}', section 9 (its input cells must be on the same sheet).", SUB)

    grid = sr.wacc_g_grid or {}
    rates, gs, vals = grid.get("wacc", []), grid.get("g", []), grid.get("values", [])
    put("A6", f"Implied growth: {rate_long} (rows) × terminal growth (columns)", BOLD)
    put("A7", f"{rate_lbl} \\ terminal g", HDR, fill=HEADER)
    for j, g in enumerate(gs):
        put(f"{_col(2 + j)}7", g, HDR, PCT, HEADER)
    for i, rv in enumerate(rates):
        row = 8 + i
        put(f"A{row}", rv, BOLD, PCT2, border=BOX)
        for j, g in enumerate(gs):
            v = vals[i][j] if i < len(vals) and j < len(vals[i]) else None
            base = abs(rv - base_rate) < 1e-9 and abs(g - a.terminal_growth.value) < 1e-9
            put(f"{_col(2 + j)}{row}", "n/a" if v is None else v, BLUE if v is not None else SUB, PCT,
                BASE if base else None, BOX)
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
        (f"Implied {_lc(METRIC_LABEL[a.growth_metric])} growth, years 1–{a.high_growth_years} (B5)", run.solve.implied_growth, PCT2), ("Solver iterations", run.solve.iterations, "0"),
        ("Years of historical growth priced in (B5)",
         run.solve.implied_years_note if run.solve.implied_years_at_hist is None else run.solve.implied_years_at_hist,
         None if run.solve.implied_years_at_hist is None else "0.0"),
        ("WACC (B4)", run.wacc.wacc, PCT2),
        ("Growth metric G", METRIC_LABEL[a.growth_metric], None),
        ("Profit metric P", PROFIT_LABEL[a.profit_metric], None),
        ("Target margin (m*)", None if a.target_margin is None else a.target_margin.value, PCT2),
        ("Fade to terminal growth", "on" if a.high_growth_years < a.horizon else "off", None),
        ("Discount rate used (B5)", run.solve.discount_rate, PCT2),
        ("Valuation basis (B5)", run.solve.valuation_basis, None),
        ("DCF value per share (B5)", run.solve.value_per_share, USD_SH),
    ]
    overrides = [(n, dp) for n, dp in [("ebit_margin", a.ebit_margin), ("tax_rate", a.tax_rate), ("da_pct", a.da_pct),
                                       ("capex_pct", a.capex_pct), ("nwc_pct", a.nwc_pct),
                                       ("fcf_margin", a.fcf_margin), ("oe_margin", a.oe_margin), ("price", m.price),
                                       ("rf", m.rf), ("erp", m.erp), ("unlevered_beta", m.unlevered_beta)]
                 if dp is not None and dp.source.source == "analyst override"]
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
