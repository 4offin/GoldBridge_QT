"""B6 — Excel workbook tests.

Oracle: the live formulas on sheet 'Reverse DCF', evaluated without Excel by tests/b6_helpers.Evaluator,
reproduce the B5 SolveResult: Difference ≈ 0 ($1mm), WACC = WaccResult.wacc, TV share = SolveResult.tv_share,
forecast = SolveResult.forecast. Failure criterion: any of these off, a formula pointing at an empty cell,
a solver result hard-coded where a formula belongs, or a data point missing from the Sources sheet.
Cases: normal (prototype numbers), analyst override (tax), clamped tax, missing data (no 5y-ago revenue,
no ST investments), CAP years 10, historical ROIC n/a.
Growth path (SPEC B5 / Metric modes): H forecast columns; growth row = live IF(t ≤ M, g, g − (g − g_T)(t − M)/(H − M))
with M (yellow input) and H as labelled blue cells ("model setting"); margin row m_t = m0 + (m* − m0)·MIN(t, M)/M.
Metric modes: all 12 combinations of growth metric × profit metric through the real B3/B4/B5 chain: Difference ≈ 0,
ValuePerShare ≈ price, every formula evaluable, forecast = B5 rows; H = 5, fade off, target ≠ current; OE mode
discounts at Ke and compares with market cap.
Data table: the growth × target-margin grid is a live Excel Data Table (<f t="dataTable" dt2D="1" r1=ImpliedGrowth
r2=TargetMargin/>, checked in the saved XML); evaluated by substitution it reproduces B5's growth_margin_grid
within 0.5%; the cached values equal the B5 grid.
Terminal value (McKinsey): CV = NOPAT_{H+1}/WACC + K × NOPAT_{H+1} × N × (ROIC − WACC)/(WACC(1+WACC)), K = g_T/ROIC;
CAP 0 → CV = NOPAT_{H+1}/WACC.
"""
from __future__ import annotations

import pytest
from openpyxl import load_workbook

import re
import shutil
import subprocess
import zipfile
from itertools import product

from rdcf.blocks.excel import MODEL_SHEET, all_datapoints, write_workbook
from rdcf.blocks import solver as b5
from tests.b6_helpers import Evaluator, data_table_values, make_run, refs_of


def _open(run, tmp_path):
    p = write_workbook(run, tmp_path / "out" / "rdcf.xlsx")
    assert p.exists()
    wb = load_workbook(p)  # formulas, not cached values
    names = {}
    for n, dn in wb.defined_names.items():
        sheet, ref = dn.attr_text.split("!")
        assert sheet.strip("'") == MODEL_SHEET
        names[n] = ref.replace("$", "")
    return wb, wb[MODEL_SHEET], names


def _row(ws, prefix: str) -> int:
    """Row of the forecast section whose label (column A) starts with `prefix` (searched below 'Year t')."""
    t_row = next(c.row for c in ws["A"] if c.value == "Year t")
    for c in ws["A"][t_row:]:
        if c.value == prefix:
            return c.row
    for c in ws["A"][t_row:]:
        if isinstance(c.value, str) and c.value.startswith(prefix):
            return c.row
    raise AssertionError(f"no forecast row {prefix!r}")


def _all_formulas_evaluate(ws, ev) -> int:
    count = 0
    for row in ws.iter_rows():
        for c in row:
            if isinstance(c.value, str) and c.value.startswith("="):
                count += 1
                for r in refs_of(c.value):
                    assert ws[r].value is not None, f"{c.coordinate} {c.value} -> empty {r}"
                v = ev.value(c.coordinate)
                assert not hasattr(v, "code"), f"{c.coordinate} {c.value} evaluates to {v}"
    return count


@pytest.fixture
def base(tmp_path):
    run = make_run()
    wb, ws, names = _open(run, tmp_path)
    return run, wb, ws, names, Evaluator(ws)


def test_normal_case_matches_solver(base):
    run, wb, ws, n, ev = base
    assert abs(run.solve.implied_growth - 0.11867) < 5e-4          # prototype, H = 10, M = 3 fade
    assert abs(run.wacc.wacc - 0.0876) < 5e-4
    assert abs(run.wacc.levered_beta - 1.10) < 1e-9
    assert ws[n["ImpliedGrowth"]].value == pytest.approx(run.solve.implied_growth, rel=1e-14)  # xml float round-trip
    assert abs(ev.value(n["Difference"])) < 1.0
    assert ev.value(n["WACC"]) == pytest.approx(run.wacc.wacc, rel=1e-12)
    assert ev.value(n["CostOfEquity"]) == pytest.approx(run.wacc.cost_of_equity, rel=1e-12)
    assert ev.value(n["BetaLevered"]) == pytest.approx(run.wacc.levered_beta, rel=1e-12)
    assert ev.value(n["MarketCap"]) == pytest.approx(run.wacc.market_cap)
    assert ev.value(n["MarketEV"]) == pytest.approx(run.solve.market_ev)
    assert ev.value(n["DCF_EV"]) == pytest.approx(run.solve.dcf_ev, abs=1e-6)
    assert ev.value(n["TVShare"]) == pytest.approx(run.solve.tv_share, rel=1e-9)
    assert ev.value(n["SumPV"]) == pytest.approx(run.solve.sum_pv_fcff, rel=1e-9)
    assert ev.value(n["TerminalValue"]) == pytest.approx(run.solve.terminal_value, rel=1e-9)
    assert ev.value(n["HistCAGR"]) == pytest.approx(run.assumptions.hist_cagr_5y, rel=1e-12)
    for key, nm in [("ebit_margin", "EbitMargin"), ("tax_rate", "TaxRate"), ("da_pct", "DaPct"),
                    ("capex_pct", "CapexPct"), ("nwc_pct", "NwcPct")]:
        assert ev.value(n[nm]) == pytest.approx(getattr(run.assumptions, key).value, rel=1e-12)
    assert wb.calculation.fullCalcOnLoad is True
    assert wb.sheetnames == [MODEL_SHEET, "Sensitivity", "Sources", "Run log"]


def _growth_cells(ws, n):
    """The growth forecast row: every cell referencing the implied growth cell (absolute ref)."""
    g = n["ImpliedGrowth"]
    abs_g = f"${g[0]}${g[1:]}"
    return [c for row in ws.iter_rows() for c in row if isinstance(c.value, str) and abs_g in c.value
            and ws[f"A{c.row}"].value and "growth (" in ws[f"A{c.row}"].value]


def test_forecast_rows_match_solver(base):
    run, wb, ws, n, ev = base
    growth = _growth_cells(ws, n)
    assert len(growth) == run.assumptions.horizon == 10
    row = growth[0].row
    assert {c.row for c in growth} == {row}
    assert ws[f"A{row}"].value.startswith("Revenue growth")
    rows = {k: _row(ws, p) for k, p in [("margin", "EBIT margin m_t"), ("rev", "Revenue"), ("ebit", "EBIT ="),
                                         ("nopat", "NOPAT"), ("flow", "FCFF"), ("df", "Discount factor"),
                                         ("pv", "PV of")]}
    prev = run.assumptions.base_revenue.value
    for c, fr in zip(growth, run.solve.forecast):
        col = c.column_letter
        assert ev.value(c.coordinate) == pytest.approx(fr.revenue / prev - 1, rel=1e-9)
        assert ev.value(f"{col}{rows['margin']}") == pytest.approx(fr.margin, rel=1e-12)
        assert ev.value(f"{col}{rows['rev']}") == pytest.approx(fr.revenue, rel=1e-12)
        assert ev.value(f"{col}{rows['ebit']}") == pytest.approx(fr.ebit, rel=1e-12)
        assert ev.value(f"{col}{rows['nopat']}") == pytest.approx(fr.nopat, rel=1e-12)
        assert ev.value(f"{col}{rows['flow']}") == pytest.approx(fr.fcff, rel=1e-9)
        assert ev.value(f"{col}{rows['df']}") == pytest.approx(fr.discount_factor, rel=1e-12)
        assert ev.value(f"{col}{rows['pv']}") == pytest.approx(fr.pv_fcff, rel=1e-9)
        prev = fr.revenue
    # sums / PV over 10 years; terminal section on year-10 NOPAT
    assert ev.value(n["SumPV"]) == pytest.approx(sum(fr.pv_fcff for fr in run.solve.forecast), rel=1e-9)
    last = growth[-1].column_letter
    assert ws[n["NOPATTerminal"]].value.startswith(f"={last}{rows['nopat']}*")
    assert ev.value(n["NOPATTerminal"]) == pytest.approx(run.solve.forecast[9].nopat * 1.025, rel=1e-12)


def test_growth_row_formulas(base):
    """Live growth path: IF(t ≤ M, g, fade to TerminalGrowth via the M and H cells); live margin path."""
    run, wb, ws, n, ev = base
    a = run.assumptions
    ab = lambda ref: f"${ref[0]}${ref[1:]}"
    g, gt, m, h = (ab(n[k]) for k in ("ImpliedGrowth", "TerminalGrowth", "HighGrowthYears", "Horizon"))
    growth = _growth_cells(ws, n)
    t_row = growth[0].row - 1
    assert ws[f"A{t_row}"].value == "Year t"
    for i, c in enumerate(growth, start=1):
        col = c.column_letter
        assert ws[f"{col}{t_row}"].value == i
        assert c.value == f"=IF({col}{t_row}<={m},{g},{g}-({g}-{gt})*({col}{t_row}-{m})/({h}-{m}))"
    vals = [ev.value(c.coordinate) for c in growth]
    gi, gT = run.solve.implied_growth, a.terminal_growth.value
    assert vals[:3] == pytest.approx([gi] * 3, rel=1e-15)
    assert vals[9] == pytest.approx(gT, rel=1e-12)
    assert [vals[t - 1] for t in range(4, 11)] == pytest.approx([gi - (gi - gT) * (t - 3) / 7 for t in range(4, 11)],
                                                                 rel=1e-12)
    # M and H: labelled blue cells, source "model setting"; M is an analyst input (yellow)
    for nm, v, label in (("HighGrowthYears", 3, "(M)"), ("Horizon", 10, "(H)")):
        c = ws[n[nm]]
        assert c.value == v and c.font.color.rgb == "000000FF"
        assert label in ws[f"A{c.row}"].value
        assert "model setting" in _row_text(ws, c.row)
    assert ws[n["HighGrowthYears"]].fill.fgColor.rgb == "00FFFF00"
    assert ev.value(n["Fade"]) == "on"
    lbl = ws[f"A{ws[n['ImpliedGrowth']].row}"].value
    assert lbl.startswith("Implied revenue growth, years 1–3, then linear fade to terminal growth by year 10")
    # live: changing terminal growth moves years 4–10 only, and the fade still ends at the new g_T
    ws[n["TerminalGrowth"]].value = 0.03
    ev2 = Evaluator(ws)
    v2 = [ev2.value(c.coordinate) for c in growth]
    assert v2[:3] == vals[:3] and v2[9] == pytest.approx(0.03, rel=1e-12) and v2[5] != vals[5]
    # live: M = H → constant growth, fade "off"
    ws[n["TerminalGrowth"]].value = gT
    ws[n["HighGrowthYears"]].value = 10
    ev3 = Evaluator(ws)
    assert [ev3.value(c.coordinate) for c in growth] == pytest.approx([gi] * 10, rel=1e-15)
    assert ev3.value(n["Fade"]) == "off"


def test_every_formula_references_existing_nonempty_cells(base):
    run, wb, ws, n, ev = base
    assert _all_formulas_evaluate(ws, ev) > 60


def test_no_python_result_hardcoded(base):
    run, wb, ws, n, ev = base
    for nm in ["MarketCap", "Cash", "BetaLevered", "CostOfEquity", "KdPretax", "WACC", "EbitMargin", "TaxRate",
               "DaPct", "CapexPct", "NwcPct", "HistCAGR", "Gap", "SumPV", "TerminalValue", "PVTerminalValue",
               "DCF_EV", "MarketEV", "Difference", "TVShare", "InvestmentRateK", "NOPATTerminal", "CAPValue",
               "ValuePerShare", "CurrentMargin", "DiscountRate", "Fade"]:
        v = ws[n[nm]].value
        assert isinstance(v, str) and v.startswith("="), f"{nm} at {n[nm]} should be a formula, got {v!r}"
    s, w = run.solve, run.wacc
    results = [s.dcf_ev, s.sum_pv_fcff, s.terminal_value, s.pv_terminal_value, s.tv_share, w.wacc,
               w.cost_of_equity, w.levered_beta, w.market_cap, s.market_ev, w.kd_pretax, w.kd_aftertax,
               s.value_per_share]
    for fr in s.forecast:
        results += [fr.revenue, fr.ebit, fr.nopat, fr.da, fr.capex, fr.fcff, fr.pv_fcff, fr.discount_factor]
    for row in ws.iter_rows():
        for c in row:
            if isinstance(c.value, (int, float)) and not isinstance(c.value, bool) \
                    and c.coordinate not in (n["ImpliedGrowth"], n["Price"]) and not _in_range(c.coordinate,
                                                                                         n["GrowthMarginTable"]):
                for x in results:
                    assert not (x and abs(c.value - x) <= 1e-9 * max(1, abs(x))), f"{c.coordinate} hard-codes {x}"


def test_styles_sources_and_flags(base):
    run, wb, ws, n, ev = base
    for sh in wb.worksheets:
        for row in sh.iter_rows():
            for c in row:
                if c.value is not None:
                    assert c.font.name == "Arial", f"{sh.title}!{c.coordinate}"
    # every hard-coded number on the model sheet has a Source text in the same row (except t index + header)
    src_col = None
    for row in ws.iter_rows():
        for c in row:
            if c.value == "Source":
                src_col = c.column_letter
                break
        if src_col:
            break
    assert src_col
    for row in ws.iter_rows():
        for c in row:
            if isinstance(c.value, (int, float)) and c.font.color is not None and c.font.color.rgb == "000000FF" \
                    and c.coordinate != n["ImpliedGrowth"]:
                assert ws[f"{src_col}{c.row}"].value, f"no source for {c.coordinate}"
    text = [c.value for row in ws.iter_rows(max_row=15) for c in row if isinstance(c.value, str)]
    assert "synthetic run flag" in text
    assert ws[n["Price"]].number_format == "$#,##0.00"
    assert ws[n["MarketCap"]].number_format.startswith("#,##0")
    assert "%" in ws[n["WACC"]].number_format
    cm = ws[n["ImpliedGrowth"]].comment
    assert cm is not None and "Goal Seek" in cm.text and n["Difference"] in cm.text


def test_sources_sheet_and_conflicts(base):
    run, wb, ws, n, ev = base
    src = wb["Sources"]
    dps = all_datapoints(run)
    data_rows = [r for r in src.iter_rows(min_row=5) if r[1].value and r[0].value and r[0].value not in ("Item",)
                 and isinstance(r[3].value, (int, float))]
    assert len(data_rows) >= len(dps)
    assert len(dps) >= 4 * 8 + 1 + 4 + 3 + 1 + 4
    vals = [c.value for row in src.iter_rows() for c in row]
    assert 41300.0 in vals and 41100.0 in vals          # both sides of the conflict
    assert "0000000001-24-000005 filed 2024-02-01" in " ".join(str(v) for v in vals)
    assert "not reported → 0" in vals
    sens = wb["Sensitivity"]
    svals = [c.value for row in sens.iter_rows() for c in row]
    assert any(isinstance(v, float) and v == pytest.approx(run.solve.wacc_g_grid["values"][2][2], rel=1e-14) for v in svals)
    base_cells = [c for row in sens.iter_rows() for c in row if c.fill.fgColor.rgb == "00FFE699"]
    assert len(base_cells) == 1 and base_cells[0].value == pytest.approx(run.solve.implied_growth)
    assert sens["A7"].value.startswith("WACC")
    # horizon table removed (B5 horizon_grid = []); the growth × margin grid lives on the model sheet
    stext = " ".join(str(v) for v in svals if isinstance(v, str))
    assert "horizon H" not in stext and "Horizon H" not in stext and "Data Table" in stext
    log = [c.value for row in wb["Run log"].iter_rows() for c in row]
    assert run.run_id in log and "https://fred.stlouisfed.org/x" in log


def test_tax_override_shows_used_value_with_comment(tmp_path):
    run = make_run(overrides={"tax_rate": 0.25})
    wb, ws, n = _open(run, tmp_path)
    cell = ws[n["TaxRate"]]
    assert cell.value == 0.25
    assert cell.comment is not None and "analyst override" in cell.comment.text
    assert cell.font.color.rgb == "000000FF"
    ev = Evaluator(ws)
    assert abs(ev.value(n["Difference"])) < 1.0
    assert ev.value(n["WACC"]) == pytest.approx(run.wacc.wacc, rel=1e-12)
    assert ev.value(n["TVShare"]) == pytest.approx(run.solve.tv_share, rel=1e-9)
    assert isinstance(ws[n["EbitMargin"]].value, str)      # not overridden -> still a formula


def test_clamped_tax_shows_used_value(tmp_path):
    run = make_run(tax_rates=[0.5, 0.5, 0.5, 0.5])
    assert run.assumptions.tax_rate.value == 0.25
    wb, ws, n = _open(run, tmp_path)
    cell = ws[n["TaxRate"]]
    assert cell.value == 0.25 and cell.comment is not None and "50.0000%" in cell.comment.text
    ev = Evaluator(ws)
    assert abs(ev.value(n["Difference"])) < 1.0
    assert ev.value(n["WACC"]) == pytest.approx(run.wacc.wacc, rel=1e-12)


def test_missing_optional_data_marked_na(tmp_path):
    run = make_run(with_rev5=False, with_sti=False)
    wb, ws, n = _open(run, tmp_path)
    assert ws[n["HistCAGR"]].value == "n/a" and ws[n["Gap"]].value == "n/a"
    ev = Evaluator(ws)
    assert abs(ev.value(n["Difference"])) < 1.0
    text = [c.value for row in ws.iter_rows() for c in row if isinstance(c.value, str)]
    assert "not reported → 0" in text
    assert any("n/a" in t and "historical" in t for t in text)


def _row_text(ws, row):
    return " ".join(str(c.value) for c in ws[row] if isinstance(c.value, str))


def test_terminal_section_cap0(base):
    run, wb, ws, n, ev = base
    a = run.assumptions
    assert a.cap_years == 0 and "TerminalROIC" not in n and "ReinvestmentRate" not in n
    roic = ws[n["HistoricalROIC"]]
    assert roic.value == pytest.approx(a.historical_roic.value) and roic.font.color.rgb == "000000FF"
    assert "derived from SEC XBRL (equity, debt, cash)" in _row_text(ws, roic.row)
    cap = ws[n["CAPYears"]]
    assert cap.value == 0 and cap.fill.fgColor.rgb == "00FFFF00"
    g_t = a.terminal_growth.value
    assert ev.value(n["InvestmentRateK"]) == pytest.approx(g_t / a.historical_roic.value, rel=1e-12)
    nopat_t = run.solve.forecast[-1].nopat * (1 + g_t)
    assert ev.value(n["NOPATTerminal"]) == pytest.approx(nopat_t, rel=1e-12)
    assert ev.value(n["CAPValue"]) == 0
    assert ev.value(n["TerminalValue"]) == pytest.approx(nopat_t / run.wacc.wacc, rel=1e-12)
    # yearly ROIC row: formulas reproduce B3
    yearly = a.yearly_ratios["roic"]
    hits = [c for row in ws.iter_rows() for c in row
            if isinstance(c.value, str) and c.value.startswith("=") and "(1-$" in c.value and "/" in c.value
            and ws[f"A{c.row}"].value.startswith("ROIC")]
    assert len(hits) == 3
    for c, fy in zip(hits, sorted(yearly)):
        assert ev.value(c.coordinate) == pytest.approx(yearly[fy], rel=1e-12)
    assert sum(ev.value(c.coordinate) for c in hits) / 3 == pytest.approx(a.historical_roic.value, rel=1e-12)


def test_implied_years_cell(base):
    run, wb, ws, n, ev = base
    c = ws[n["ImpliedYears"]]
    assert run.solve.implied_years_at_hist is not None
    assert c.value == pytest.approx(run.solve.implied_years_at_hist, rel=1e-14)
    assert c.font.color.rgb == "000000FF"
    assert c.comment is not None and "solved by the tool, B5; Mauboussin market-implied growth duration" in c.comment.text


def test_implied_years_note_when_na(tmp_path):
    run = make_run(with_rev5=False)
    wb, ws, n = _open(run, tmp_path)
    assert ws[n["ImpliedYears"]].value == "historical growth n/a"


def test_cap10_balances(tmp_path):
    run = make_run(cap_years=10)
    assert run.assumptions.cap_years == 10 and run.solve.cap_value > 0
    wb, ws, n = _open(run, tmp_path)
    ev = Evaluator(ws)
    assert ws[n["CAPYears"]].value == 10
    assert abs(ev.value(n["Difference"])) < 1.0
    assert ev.value(n["CAPValue"]) == pytest.approx(run.solve.cap_value, rel=1e-9)
    assert ev.value(n["TerminalValue"]) == pytest.approx(run.solve.terminal_value, rel=1e-9)
    assert ev.value(n["TVShare"]) == pytest.approx(run.solve.tv_share, rel=1e-9)
    assert ev.value(n["NOPATTerminal"]) == pytest.approx(run.solve.nopat_terminal, rel=1e-12)
    assert ws[n["ImpliedGrowth"]].value == pytest.approx(run.solve.implied_growth)
    for row in ws.iter_rows():                      # all formulas still inside the evaluator subset
        for c in row:
            if isinstance(c.value, str) and c.value.startswith("="):
                ev.value(c.coordinate)
    assert any(dp is run.assumptions.historical_roic for _, dp in all_datapoints(run))


def test_historical_roic_na(tmp_path):
    run = make_run(with_equity=False, cap_years=5)
    assert run.assumptions.historical_roic is None and run.assumptions.cap_years == 0
    wb, ws, n = _open(run, tmp_path)
    assert ws[n["HistoricalROIC"]].value == "n/a"
    assert "Historical ROIC n/a (equity FY2022 not reported)" in _row_text(ws, ws[n["HistoricalROIC"]].row)
    assert ws[n["InvestmentRateK"]].value == 0 and ws[n["CAPYears"]].value == 0
    ev = Evaluator(ws)
    assert abs(ev.value(n["Difference"])) < 1.0
    text = [c.value for row in ws.iter_rows() for c in row if isinstance(c.value, str)]
    assert any("Competitive advantage period set to 0 years (requested 5)" in t for t in text)


def _in_range(coord: str, rng: str) -> bool:
    from openpyxl.utils.cell import range_boundaries, coordinate_from_string, column_index_from_string
    c0, r0, c1, r1 = range_boundaries(rng)
    col, row = coordinate_from_string(coord)
    return c0 <= column_index_from_string(col) <= c1 and r0 <= row <= r1


# ------------------------------------------------------------------ metric modes
GROWTH = ("revenue", "ebit", "fcf", "oe")
PROFIT = ("ebit_margin", "fcf_margin", "oe_margin")
FLOW_LABEL = {"ebit_margin": "FCFF", "fcf_margin": "FCFF =", "oe_margin": "Owner earnings ="}


def _check_mode(run, ws, n, ev):
    """Shared oracle for any metric mode: live sheet = B5."""
    a, s = run.assumptions, run.solve
    _all_formulas_evaluate(ws, ev)
    assert abs(ev.value(n["Difference"])) < 1.0
    assert ev.value(n["ValuePerShare"]) == pytest.approx(run.market.price.value, rel=1e-5)
    assert ev.value(n["ValuePerShare"]) == pytest.approx(s.value_per_share, rel=1e-9)
    assert ev.value(n["DCF_EV"]) == pytest.approx(s.dcf_ev, rel=1e-9)
    assert ev.value(n["MarketEV"]) == pytest.approx(s.market_ev, rel=1e-12)
    assert ev.value(n["DiscountRate"]) == pytest.approx(s.discount_rate, rel=1e-12)
    assert ev.value(n["TerminalValue"]) == pytest.approx(s.terminal_value, rel=1e-9)
    assert ev.value(n["TVShare"]) == pytest.approx(s.tv_share, rel=1e-9)
    assert ev.value(n["CurrentMargin"]) == pytest.approx(b5.current_margin(a), rel=1e-12)
    assert ws[n["TargetMargin"]].value == pytest.approx(a.target_margin.value, rel=1e-15)
    assert ws[n["Horizon"]].value == a.horizon and ws[n["HighGrowthYears"]].value == a.high_growth_years
    rows = {"growth": _row(ws, f"{GNAME[a.growth_metric]} growth ("), "margin": _row(ws, PNAME[a.profit_metric]),
            "rev": _row(ws, "Revenue"), "flow": _row(ws, FLOW_LABEL[a.profit_metric]), "df": _row(ws, "Discount"),
            "pv": _row(ws, "PV of")}
    if a.growth_metric != "revenue":
        rows["metric"] = _row(ws, f"{GNAME[a.growth_metric]} (grows")
    t_row = rows["growth"] - 1
    cols = [c.column_letter for c in ws[t_row] if isinstance(c.value, int) and not isinstance(c.value, bool)
            and c.column > 2]
    assert len(cols) == a.horizon + 1 and len(s.forecast) == a.horizon
    for col, fr in zip(cols[1:], s.forecast):
        assert ev.value(f"{col}{rows['growth']}") == pytest.approx(fr.growth, rel=1e-12, abs=1e-15)
        assert ev.value(f"{col}{rows['margin']}") == pytest.approx(fr.margin, rel=1e-12)
        assert ev.value(f"{col}{rows['rev']}") == pytest.approx(fr.revenue, rel=1e-12)
        assert ev.value(f"{col}{rows['flow']}") == pytest.approx(fr.fcff, rel=1e-9)
        assert ev.value(f"{col}{rows['df']}") == pytest.approx(fr.discount_factor, rel=1e-12)
        assert ev.value(f"{col}{rows['pv']}") == pytest.approx(fr.pv_fcff, rel=1e-9)
        if "metric" in rows:
            assert ev.value(f"{col}{rows['metric']}") == pytest.approx(fr.metric, rel=1e-12)
    if a.growth_metric != "revenue":
        assert ev.value(f"{cols[0]}{rows['metric']}") == pytest.approx(a.base_metric.value, rel=1e-12)
    # EBIT build rows only in the EBIT-margin mode
    labels = [c.value for c in ws["A"] if isinstance(c.value, str)]
    assert any(x.startswith("NOPAT =") for x in labels) == (a.profit_metric == "ebit_margin")
    return rows


GNAME = {"revenue": "Revenue", "ebit": "EBIT", "fcf": "FCFF", "oe": "Owner earnings"}
PNAME = {"ebit_margin": "EBIT margin m_t", "fcf_margin": "FCFF margin m_t", "oe_margin": "Owner-earnings margin m_t"}


def _check_data_table(run, ws, n, cells="all"):
    gm = run.solve.growth_margin_grid
    dt = data_table_values(ws, n["GrowthMarginTable"].split(":")[0])
    f = dt["formula"]
    assert f.t == "dataTable" and f.dt2D and f.r1.replace("$", "") == n["ImpliedGrowth"] \
        and f.r2.replace("$", "") == n["TargetMargin"]
    assert ws[dt["corner"]].value == f"={n['ValuePerShare']}"
    assert dt["cols"] == pytest.approx(gm["growth"], rel=1e-15)
    assert dt["rows"] == pytest.approx(gm["margin"], rel=1e-15)
    checked = 0
    pairs = [(i, j) for i in range(len(gm["growth"])) for j in range(len(gm["margin"]))]
    if cells != "all":
        pairs = cells
    for i, j in pairs:                      # i: growth (column), j: target margin (row)
        v = gm["values"][i][j]
        if v is None:
            continue
        got = dt["values"][j][i]
        assert got == pytest.approx(v, rel=0.005), (i, j)
        assert got == pytest.approx(v, rel=1e-9), (i, j)     # same model → identical up to float noise
        checked += 1
    assert checked >= min(5, len(pairs))
    # cached (stored) values: the B5 grid, laid out rows = margins, columns = growths
    top = n["GrowthMarginTable"].split(":")[0]
    from openpyxl.utils.cell import coordinate_from_string, column_index_from_string
    col0, row0 = coordinate_from_string(top)
    ci0 = column_index_from_string(col0)
    for i in range(len(gm["growth"])):
        for j in range(len(gm["margin"])):
            if (i, j) == (0, 0):
                continue                     # master cell holds the DataTableFormula
            v = gm["values"][i][j]
            stored = ws.cell(row=row0 + j, column=ci0 + i).value
            assert stored == ("n/a" if v is None else pytest.approx(v, rel=1e-15))
    return checked


@pytest.mark.parametrize("growth_metric,profit_metric", list(product(GROWTH, PROFIT)))
def test_all_metric_modes(tmp_path, growth_metric, profit_metric):
    run = make_run(growth_metric=growth_metric, profit_metric=profit_metric)
    a = run.assumptions
    assert (a.growth_metric, a.profit_metric) == (growth_metric, profit_metric)
    wb, ws, n = _open(run, tmp_path)
    ev = Evaluator(ws)
    _check_mode(run, ws, n, ev)
    assert ws[n["GrowthMetric"]].value == GNAME[growth_metric]
    _check_data_table(run, ws, n, cells=[(0, 0), (3, 3), (6, 6), (1, 5), (5, 1), (3, 0), (0, 3)])


@pytest.mark.parametrize("horizon,fade,m", [(5, True, 3), (5, False, 3), (10, False, 3), (10, True, 1), (5, True, 5)])
def test_horizon_and_fade(tmp_path, horizon, fade, m):
    run = make_run(horizon=horizon, fade=fade, high_growth_years=m, growth_metric="ebit", profit_metric="ebit_margin",
                   target_margin=0.27)
    a = run.assumptions
    wb, ws, n = _open(run, tmp_path)
    ev = Evaluator(ws)
    rows = _check_mode(run, ws, n, ev)
    exp_m = m if fade else horizon
    assert a.horizon == horizon and a.high_growth_years == exp_m
    assert ev.value(n["Fade"]) == ("on" if exp_m < horizon else "off")
    growth = [ev.value(c.coordinate) for c in ws[rows["growth"]][3:3 + horizon]]
    if exp_m >= horizon:
        assert growth == pytest.approx([run.solve.implied_growth] * horizon, rel=1e-15)
    else:
        assert growth[-1] == pytest.approx(a.terminal_growth.value, rel=1e-12)
    margins = [ev.value(c.coordinate) for c in ws[rows["margin"]][3:3 + horizon]]
    assert margins[exp_m - 1:] == pytest.approx([0.27] * (horizon - exp_m + 1), rel=1e-12)
    _check_data_table(run, ws, n, cells=[(0, 0), (3, 3), (6, 6), (2, 4)])


def test_target_margin_differs_from_current(tmp_path):
    run = make_run(target_margin=0.30)
    a = run.assumptions
    m0 = a.ebit_margin.value
    assert abs(m0 - 0.30) > 0.01
    wb, ws, n = _open(run, tmp_path)
    ev = Evaluator(ws)
    rows = _check_mode(run, ws, n, ev)
    tm = ws[n["TargetMargin"]]
    assert tm.value == 0.30 and tm.fill.fgColor.rgb == "00FFFF00" and "analyst assumption" in _row_text(ws, tm.row)
    margins = [ev.value(c.coordinate) for c in ws[rows["margin"]][2:13]]
    assert margins[0] == pytest.approx(m0) and margins[1] == pytest.approx(m0 + (0.30 - m0) / 3)
    assert margins[3:] == pytest.approx([0.30] * 8)
    # live: changing the target moves the value per share and the difference
    tm.value = 0.32
    ev2 = Evaluator(ws)
    assert ev2.value(n["ValuePerShare"]) > ev.value(n["ValuePerShare"]) and ev2.value(n["Difference"]) > 1
    tm.value = 0.30
    assert _check_data_table(run, ws, n) >= 40
    text = [c.value for row in ws.iter_rows(max_row=20) for c in row if isinstance(c.value, str)]
    assert any("target EBIT margin set by analyst" in t for t in text)


def test_default_target_equals_current(base):
    run, wb, ws, n, ev = base
    tm = ws[n["TargetMargin"]]
    assert tm.value == pytest.approx(ev.value(n["CurrentMargin"]), rel=1e-12)
    assert tm.fill.fgColor.rgb == "00FFFF00" and "default = current" in _row_text(ws, tm.row)


def test_oe_mode_uses_ke_and_market_cap(tmp_path):
    run = make_run(growth_metric="revenue", profit_metric="oe_margin", target_margin=0.22, cap_years=5)
    s, w = run.solve, run.wacc
    assert s.valuation_basis == "equity" and s.discount_rate == pytest.approx(w.cost_of_equity)
    wb, ws, n = _open(run, tmp_path)
    ev = Evaluator(ws)
    _check_mode(run, ws, n, ev)
    assert ws[n["DiscountRate"]].value == f"={n['CostOfEquity']}"
    assert ws[n["MarketEV"]].value == f"={n['MarketCap']}"
    assert ev.value(n["MarketEV"]) == pytest.approx(w.market_cap)
    assert ws[n["ValuePerShare"]].value == f"={n['DCF_EV']}/{n['Shares']}"
    assert ws[n["TerminalValue"]].value == f"={n['TerminalFlow']}/({n['DiscountRate']}-{n['TerminalGrowth']})"
    assert "CAPValue" not in n and ws[n["CAPYears"]].value == 0
    assert "not used: Gordon" in _row_text(ws, ws[n["CAPYears"]].row)
    assert "Ke" in wb["Sensitivity"]["A7"].value
    base_cells = [c for row in wb["Sensitivity"].iter_rows() for c in row if c.fill.fgColor.rgb == "00FFE699"]
    assert len(base_cells) == 1 and base_cells[0].value == pytest.approx(s.implied_growth)
    _check_data_table(run, ws, n, cells=[(0, 0), (3, 3), (6, 6)])


def test_fcf_mode_gordon_and_wacc(tmp_path):
    run = make_run(growth_metric="fcf", profit_metric="fcf_margin")
    wb, ws, n = _open(run, tmp_path)
    assert ws[n["DiscountRate"]].value == f"={n['WACC']}"
    assert ws[n["TerminalValue"]].value.endswith(f"/({n['DiscountRate']}-{n['TerminalGrowth']})")
    ev = Evaluator(ws)
    assert ev.value(n["TerminalFlow"]) == pytest.approx(run.solve.forecast[-1].fcff * 1.025, rel=1e-12)
    # historical FCFF rows reproduce B3's yearly FCFF margins; base FCFF = growth metric at t = 0
    yearly = run.assumptions.yearly_ratios["fcf_margin"]
    fm = ws[n["FcfMargin"]]
    assert isinstance(fm.value, str) and fm.value.startswith("=AVERAGE(")
    assert ev.value(n["FcfMargin"]) == pytest.approx(sum(yearly.values()) / 3, rel=1e-12)
    assert ev.value(n["HistCAGR"]) == pytest.approx(run.assumptions.hist_growth_metric, rel=1e-12)


def test_no_shares_omits_data_table(tmp_path):
    run = make_run(with_shares_in_b5=False)
    wb, ws, n = _open(run, tmp_path)
    assert "GrowthMarginTable" not in n
    ev = Evaluator(ws)
    assert abs(ev.value(n["Difference"])) < 1.0


def test_data_table_xml(tmp_path):
    """The saved sheet XML holds <f t="dataTable" ref=.. dt2D="1" dtr="1" r1=ImpliedGrowth r2=TargetMargin/> with the
    B5 value as cached <v>, interior cells hold the B5 values, and the ±5% conditional format is on the range."""
    run = make_run(target_margin=0.28)
    p = write_workbook(run, tmp_path / "dt.xlsx")
    wb, ws, n = _open(run, tmp_path)
    master, last = n["GrowthMarginTable"].split(":")
    with zipfile.ZipFile(p) as z:
        xml = z.read("xl/worksheets/sheet1.xml").decode()
    from xml.etree import ElementTree as ET
    ns = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
    root = ET.fromstring(xml)
    cells = root.findall(".//m:c", ns)
    dts = [c for c in cells if c.find("m:f", ns) is not None and c.find("m:f", ns).get("t") == "dataTable"]
    assert len(dts) == 1
    c = dts[0]
    f = c.find("m:f", ns)
    assert c.get("r") == master
    assert f.attrib == {"t": "dataTable", "ref": f"{master}:{last}", "dt2D": "1", "dtr": "1",
                        "r1": n["ImpliedGrowth"], "r2": n["TargetMargin"]}
    assert (f.text or "") == ""
    gm = run.solve.growth_margin_grid
    assert float(c.find("m:v", ns).text) == pytest.approx(gm["values"][0][0], rel=1e-15)
    # the data-table input cells are constants on the same sheet as the table
    assert isinstance(ws[n["ImpliedGrowth"]].value, float) and isinstance(ws[n["TargetMargin"]].value, float)
    # conditional formatting: cells within ±5 % of the share price
    rules = [(str(rng.sqref), r) for rng in ws.conditional_formatting for r in rng.rules]
    assert any(sq == f"{master}:{last}" and r.formula == [f"ABS({master}/${n['Price'][0]}${n['Price'][1:]}-1)<=0.05"]
               for sq, r in rules)
    # the workbook re-opens and re-saves cleanly (openpyxl round trip keeps the data table)
    wb.save(tmp_path / "dt2.xlsx")
    with zipfile.ZipFile(tmp_path / "dt2.xlsx") as z:
        assert 't="dataTable"' in z.read("xl/worksheets/sheet1.xml").decode()


@pytest.mark.skipif(shutil.which("soffice") is None, reason="LibreOffice not installed")
def test_data_table_recalculated_by_libreoffice(tmp_path):
    """Independent spreadsheet engine: LibreOffice imports the data table (MULTIPLE.OPERATIONS) and recalculates
    it. Stored interior values are blanked first, so any match comes from LibreOffice's own calculation."""
    import csv
    from openpyxl import load_workbook as lw
    from openpyxl.worksheet.formula import DataTableFormula
    run = make_run(growth_metric="ebit", profit_metric="ebit_margin", target_margin=0.27)
    p = write_workbook(run, tmp_path / "lo.xlsx")
    wb = lw(p)
    ws = wb[MODEL_SHEET]
    names = {k: v.attr_text.split("!")[1].replace("$", "") for k, v in wb.defined_names.items()}
    master, last = names["GrowthMarginTable"].split(":")
    for row in ws[master:last]:
        for c in row:
            if not isinstance(c.value, DataTableFormula):
                c.value = 0
    blank = tmp_path / "blank.xlsx"
    wb.save(blank)
    out = tmp_path / "csv"
    res = subprocess.run(["soffice", "--headless", "--calc", "--convert-to",
                          'csv:Text - txt - csv (StarCalc):44,34,76,1,,1033,false,true,false,false,false,1',
                          "--outdir", str(out), str(blank)], capture_output=True, timeout=120)
    files = list(out.glob("*.csv"))
    if res.returncode != 0 or not files:
        pytest.skip(f"LibreOffice conversion failed: {res.stderr[-300:]!r}")
    grid = list(csv.reader(files[0].open(encoding="utf-8")))
    from openpyxl.utils.cell import coordinate_from_string, column_index_from_string
    col0, row0 = coordinate_from_string(master)
    ci0 = column_index_from_string(col0)
    gm = run.solve.growth_margin_grid

    def num(x):
        return float(re.sub(r"[^0-9.\-]", "", x.replace("(", "-")))
    interior = [num(grid[row0 - 1 + j][ci0 - 1 + i]) for i in range(len(gm["growth"]))
                for j in range(len(gm["margin"])) if gm["values"][i][j] is not None]
    if all(x == 0 for x in interior[1:]):
        pytest.skip("LibreOffice did not recalculate on load (stored zeros returned)")
    checked = 0
    for i in range(len(gm["growth"])):
        for j in range(len(gm["margin"])):
            v = gm["values"][i][j]
            if v is None:
                continue
            got = num(grid[row0 - 1 + j][ci0 - 1 + i])
            assert got == pytest.approx(v, rel=0.005, abs=0.01), (i, j, got, v)
            checked += 1
    assert checked >= 40


def test_missing_net_income_marked_na(tmp_path):
    """Missing-data case: no net income in SEC → owner-earnings rows 'n/a' with a reason; default mode still balances."""
    run = make_run(with_net_income=False)
    assert run.assumptions.oe_margin is None
    wb, ws, n = _open(run, tmp_path)
    assert "OeMargin" not in n
    rows = [c.row for c in ws["A"] if isinstance(c.value, str) and c.value.startswith(("Net income", "Owner-earnings margin"))]
    assert len(rows) == 2
    for r in rows:
        assert "n/a" in [c.value for c in ws[r]]
        assert "not reported" in _row_text(ws, r)
    ev = Evaluator(ws)
    _check_mode(run, ws, n, ev)
