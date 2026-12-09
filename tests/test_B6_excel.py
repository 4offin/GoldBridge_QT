"""B6 — Excel workbook tests.

Oracle: the live formulas on sheet 'Reverse DCF', evaluated without Excel by tests/b6_helpers.Evaluator,
reproduce the B5 SolveResult: Difference ≈ 0 ($1mm), WACC = WaccResult.wacc, TV share = SolveResult.tv_share,
forecast = SolveResult.forecast. Failure criterion: any of these off, a formula pointing at an empty cell,
a solver result hard-coded where a formula belongs, or a data point missing from the Sources sheet.
Cases: normal (prototype numbers), analyst override (tax), clamped tax, missing data (no 5y-ago revenue,
no ST investments), CAP years 10, historical ROIC n/a.
Growth path (SPEC B5): 10 forecast columns; row "Revenue growth" = implied growth in years 1–3 and the live fade
g − (g − g_T)(t − M)/(H − M) in years 4–10, with M = 3 and H = 10 as labelled blue cells ("model setting").
Terminal value (McKinsey): CV = NOPAT_{H+1}/WACC + K × NOPAT_{H+1} × N × (ROIC − WACC)/(WACC(1+WACC)), K = g_T/ROIC;
CAP 0 → CV = NOPAT_{H+1}/WACC.
"""
from __future__ import annotations

import pytest
from openpyxl import load_workbook

from rdcf.blocks.excel import MODEL_SHEET, all_datapoints, write_workbook
from tests.b6_helpers import Evaluator, make_run, refs_of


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
    """The 'Revenue growth' forecast row: every cell referencing the implied growth cell (absolute ref)."""
    g = n["ImpliedGrowth"]
    abs_g = f"${g[0]}${g[1:]}"
    return [c for row in ws.iter_rows() for c in row if isinstance(c.value, str) and abs_g in c.value]


def test_forecast_rows_match_solver(base):
    run, wb, ws, n, ev = base
    growth = _growth_cells(ws, n)
    assert len(growth) == run.assumptions.horizon == 10
    row = growth[0].row
    assert {c.row for c in growth} == {row}
    assert ws[f"A{row}"].value.startswith("Revenue growth")
    prev = run.assumptions.base_revenue.value
    for c, fr in zip(growth, run.solve.forecast):
        col = c.column_letter
        assert ev.value(c.coordinate) == pytest.approx(fr.revenue / prev - 1, rel=1e-9)
        assert ev.value(f"{col}{row + 1}") == pytest.approx(fr.revenue, rel=1e-12)
        assert ev.value(f"{col}{row + 7}") == pytest.approx(fr.fcff, rel=1e-9)
        assert ev.value(f"{col}{row + 8}") == pytest.approx(fr.discount_factor, rel=1e-12)
        assert ev.value(f"{col}{row + 9}") == pytest.approx(fr.pv_fcff, rel=1e-9)
        prev = fr.revenue
    # sums / PV over 10 years; terminal section on year-10 NOPAT
    assert ev.value(n["SumPV"]) == pytest.approx(sum(fr.pv_fcff for fr in run.solve.forecast), rel=1e-9)
    last = growth[-1].column_letter
    assert ws[n["NOPATTerminal"]].value.startswith(f"={last}{row + 3}*")
    assert ev.value(n["NOPATTerminal"]) == pytest.approx(run.solve.forecast[9].nopat * 1.025, rel=1e-12)


def test_growth_row_formulas(base):
    """Years 1–3 = implied growth cell; years 4–10 = live linear fade to TerminalGrowth via the M and H cells."""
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
        if i <= 3:
            assert c.value == f"={g}"
        else:
            assert c.value == f"={g}-({g}-{gt})*({col}{t_row}-{m})/({h}-{m})"
    vals = [ev.value(c.coordinate) for c in growth]
    gi, gT = run.solve.implied_growth, a.terminal_growth.value
    assert vals[:3] == pytest.approx([gi] * 3, rel=1e-15)
    assert vals[9] == pytest.approx(gT, rel=1e-12)
    assert [vals[t - 1] for t in range(4, 11)] == pytest.approx([gi - (gi - gT) * (t - 3) / 7 for t in range(4, 11)],
                                                                 rel=1e-12)
    # M and H: labelled blue cells, source "model setting"
    for nm, v, label in (("HighGrowthYears", 3, "(M)"), ("Horizon", 10, "(H)")):
        c = ws[n[nm]]
        assert c.value == v and c.font.color.rgb == "000000FF"
        assert label in ws[f"A{c.row}"].value
        assert "model setting" in _row_text(ws, c.row)
    lbl = ws[f"A{ws[n['ImpliedGrowth']].row}"].value
    assert lbl.startswith("Implied revenue growth, years 1–3, then linear fade to terminal growth by year 10")
    # live: changing terminal growth moves years 4–10 only, and the fade still ends at the new g_T
    ws[n["TerminalGrowth"]].value = 0.03
    ev2 = Evaluator(ws)
    v2 = [ev2.value(c.coordinate) for c in growth]
    assert v2[:3] == vals[:3] and v2[9] == pytest.approx(0.03, rel=1e-12) and v2[5] != vals[5]


def test_every_formula_references_existing_nonempty_cells(base):
    run, wb, ws, n, ev = base
    count = 0
    for row in ws.iter_rows():
        for c in row:
            if isinstance(c.value, str) and c.value.startswith("="):
                count += 1
                for r in refs_of(c.value):
                    assert ws[r].value is not None, f"{c.coordinate} {c.value} -> empty {r}"
                ev.value(c.coordinate)  # every formula evaluates within the supported subset
    assert count > 60


def test_no_python_result_hardcoded(base):
    run, wb, ws, n, ev = base
    for nm in ["MarketCap", "Cash", "BetaLevered", "CostOfEquity", "KdPretax", "WACC", "EbitMargin", "TaxRate",
               "DaPct", "CapexPct", "NwcPct", "HistCAGR", "Gap", "SumPV", "TerminalValue", "PVTerminalValue",
               "DCF_EV", "MarketEV", "Difference", "TVShare", "InvestmentRateK", "NOPATTerminal", "CAPValue"]:
        v = ws[n[nm]].value
        assert isinstance(v, str) and v.startswith("="), f"{nm} at {n[nm]} should be a formula, got {v!r}"
    s, w = run.solve, run.wacc
    results = [s.dcf_ev, s.sum_pv_fcff, s.terminal_value, s.pv_terminal_value, s.tv_share, w.wacc,
               w.cost_of_equity, w.levered_beta, w.market_cap, s.market_ev, w.kd_pretax, w.kd_aftertax]
    for fr in s.forecast:
        results += [fr.revenue, fr.ebit, fr.nopat, fr.da, fr.capex, fr.fcff, fr.pv_fcff, fr.discount_factor]
    for row in ws.iter_rows():
        for c in row:
            if isinstance(c.value, (int, float)) and not isinstance(c.value, bool) and c.coordinate != n["ImpliedGrowth"]:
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
    assert any(c.value == pytest.approx(run.solve.implied_growth) for c in base_cells)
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
