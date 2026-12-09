"""Reverse DCF — Streamlit UI (H1 human checkpoint lives here).

Run:  .venv/bin/streamlit run app.py
Step 1: load data for a ticker. Step 2 (H1): review data and inputs, change what you disagree with.
Step 3: calculate -> implied revenue growth, sensitivities, Excel download.
The tool never states whether the stock is cheap or expensive: that reading stays with the analyst.
"""
from __future__ import annotations

from datetime import date

import pandas as pd
import streamlit as st

from rdcf import config, pipeline
from rdcf.blocks import assumptions as B3
from rdcf.models import RdcfError
from rdcf.sources import damodaran

st.set_page_config(page_title="Reverse DCF · GB Quant", layout="wide")
st.title("Reverse DCF")
st.caption("What revenue growth over the next 5 years does today's share price imply? "
           "US 10-K filers, non-financial. The tool prepares numbers; the judgment stays with the analyst.")

ss = st.session_state

# ---------------- Step 1: load ----------------
with st.sidebar:
    st.header("1 · Company")
    ticker = st.text_input("Ticker", value=ss.get("ticker", "MSFT")).strip().upper()
    vdate = st.date_input("Valuation date", value=ss.get("vdate", date.today()), max_value=date.today())
    years = st.radio("Averaging window (years)", [3, 5], index=0, horizontal=True)
    load = st.button("Load data", type="primary", use_container_width=True)
    st.divider()
    if st.button("Refresh data (clear cache)", use_container_width=True):
        pipeline.refresh_cache()
        ss.pop("prep", None); ss.pop("result", None)
        st.success("Cache cleared. Load the data again.")

if load:
    ss.pop("result", None)
    ss["ticker"], ss["vdate"] = ticker, vdate
    with st.spinner(f"Loading SEC filings, market data and Damodaran tables for {ticker}…"):
        try:
            ss["prep"] = pipeline.prepare(ticker, vdate, years)
            ss.pop("error", None)
        except RdcfError as e:
            ss.pop("prep", None)
            ss["error"] = str(e)
        except Exception as e:  # unexpected: show, do not hide
            ss.pop("prep", None)
            ss["error"] = f"Unexpected error: {type(e).__name__}: {e}"

if ss.get("error"):
    st.error(ss["error"])

prep: pipeline.Prepared | None = ss.get("prep")
if prep is None:
    st.info("Enter a ticker and press **Load data**.")
    st.stop()

c = prep.company
st.subheader(f"{c.name} ({c.ticker})")
st.write(f"CIK {c.cik} · SIC {c.sic or 'n/a'} {c.sic_description} · fiscal year end {c.fiscal_year_end[:2]}/{c.fiscal_year_end[2:]}")
if not c.sic:
    st.warning("SEC reports no SIC code: confirm this is not a financial company (financials are out of scope).")
for p in prep.problems:
    st.warning(p)

# ---------------- Step 2: H1 review ----------------
st.header("2 · Review data and inputs (analyst checkpoint)")

f = prep.fundamentals
labels = {"revenue": "Revenue", "ebit": "EBIT", "pretax": "Pre-tax income", "tax": "Income tax",
          "da": "D&A", "capex": "Capex", "nwc": "Net working capital", "debt": "Debt (FY end)",
          "interest": "Interest expense"}
table = {labels.get(k, k): {f"FY{fy}": (dp.value if dp else None) for fy, dp in v.items()}
         for k, v in f.annual.items()}
st.markdown("**Reported figures, $mm (SEC XBRL, 10-K)**")
st.dataframe(pd.DataFrame(table).T, use_container_width=True)
latest = {k: f"{dp.value:,.1f} {dp.unit} ({dp.source.form} {dp.source.period_end})" for k, dp in f.latest.items()}
st.markdown("**Latest balance sheet / shares:** " + " · ".join(f"{k}: {v}" for k, v in latest.items()))
if f.conflicts:
    with st.expander(f"{len(f.conflicts)} restated / conflicting value(s) — latest filing used"):
        for cf in f.conflicts:
            st.write(f"{cf.name} FY{cf.fiscal_year}: used {cf.used.value:,.1f} ({cf.used.source.form} filed "
                     f"{cf.used.source.filed}); other: " +
                     ", ".join(f"{o.value:,.1f} ({o.source.form} filed {o.source.filed})" for o in cf.others))
with st.expander("Sources of every figure"):
    rows = []
    for item, by_fy in f.annual.items():
        for fy, dp in by_fy.items():
            if dp:
                rows.append({"item": item, "FY": fy, "value": dp.value, "concept": dp.source.concept,
                             "form": dp.source.form, "filed": dp.source.filed, "accession": dp.source.accession,
                             "note": dp.source.note})
    st.dataframe(pd.DataFrame(rows), use_container_width=True)

try:
    preview = B3.build(f, averaging_years=prep.averaging_years)
except RdcfError as e:
    st.error(str(e))
    st.stop()

industries = damodaran.list_industries()
col1, col2, col3 = st.columns(3)
with col1:
    st.markdown("**Market**")
    price = st.number_input("Share price ($)", min_value=0.0,
                            value=float(prep.price.value) if prep.price else 0.0, step=0.01, format="%.2f",
                            help=prep.price.source.description if prep.price else "Enter manually")
    tg = st.number_input("Terminal growth (%)", value=config.DEFAULT_TERMINAL_GROWTH * 100, step=0.1,
                         format="%.2f", help="Usual range 2–3% for US companies; must be below WACC.")
    use_roic = st.checkbox("Set terminal ROIC (default: = WACC)",
                           help="Return on new capital after year 5. Terminal reinvestment = g / ROIC (Damodaran). "
                                "Default ROIC = WACC: growth after year 5 adds no value.")
    roic = st.number_input("Terminal ROIC (%)", value=15.0, step=0.5, format="%.2f", disabled=not use_roic)
with col2:
    st.markdown("**Discount rate inputs**")
    rf = st.number_input("Risk-free rate, 10y Treasury (%)", value=prep.rf.value * 100 if prep.rf else 0.0,
                         step=0.01, format="%.2f", help=prep.rf.source.description if prep.rf else "Enter manually")
    erp = st.number_input("Equity risk premium (%)", value=prep.erp.value * 100 if prep.erp else 0.0,
                          step=0.01, format="%.2f", help=prep.erp.source.description if prep.erp else "Enter manually")
    idx = industries.index(prep.industry) if prep.industry in industries else 0
    industry = st.selectbox("Damodaran industry (confirm)", industries, index=idx)
    b, n_firms, _ = damodaran.industry_beta(industry)
    beta = st.number_input(f"Unlevered beta ({n_firms} firms)", value=float(round(b, 4)), step=0.01, format="%.4f")
    if n_firms < config.MIN_INDUSTRY_FIRMS:
        st.warning("Few firms in this industry: beta is unreliable.")
with col3:
    st.markdown(f"**Ratios ({prep.averaging_years}-year averages)**")
    ratio_defs = [("ebit_margin", "EBIT margin"), ("tax_rate", "Tax rate"), ("da_pct", "D&A % revenue"),
                  ("capex_pct", "Capex % revenue"), ("nwc_pct", "NWC % revenue")]
    ratio_inputs = {}
    for key, lab in ratio_defs:
        ratio_inputs[key] = st.number_input(f"{lab} (%)", value=round(getattr(preview, key).value * 100, 3),
                                            step=0.1, format="%.3f")
for fl in preview.flags:
    st.warning(fl)


def _changed(new_pct: float, old: float | None) -> float | None:
    """Return the new value as a decimal if the analyst changed it, else None (keep tool value)."""
    if old is None:
        return new_pct / 100
    return None if abs(new_pct / 100 - old) < 5e-7 else new_pct / 100


choices = pipeline.Choices(
    industry=industry,
    price=None if prep.price and abs(price - prep.price.value) < 5e-5 else price,
    rf=_changed(rf, prep.rf.value if prep.rf else None),
    erp=_changed(erp, prep.erp.value if prep.erp else None),
    unlevered_beta=None if abs(beta - b) < 5e-5 else beta,
    terminal_growth=tg / 100,
    terminal_roic=roic / 100 if use_roic else None,
    ratio_overrides={k: v / 100 for k, v in ratio_inputs.items()
                     if abs(v / 100 - getattr(preview, k).value) >= 5e-6},
)

# ---------------- Step 3: calculate ----------------
st.header("3 · Calculate")
if st.button("Confirm inputs and calculate", type="primary"):
    with st.spinner("Solving…"):
        try:
            ss["result"] = pipeline.run(prep, choices)
            ss.pop("run_error", None)
        except RdcfError as e:
            ss.pop("result", None); ss["run_error"] = str(e)
if ss.get("run_error"):
    st.error(ss["run_error"])

res = ss.get("result")
if res:
    r, xlsx, log = res
    s, w, a = r.solve, r.wacc, r.assumptions
    m1, m2, m3, m4 = st.columns(4)
    m1.metric(f"Implied revenue growth, FY{a.base_year + 1}–FY{a.base_year + a.horizon}", f"{s.implied_growth:.1%}")
    m2.metric("Historical growth, last 5 years", f"{a.hist_cagr_5y:.1%}" if a.hist_cagr_5y is not None else "n/a",
              delta=f"{s.implied_growth - a.hist_cagr_5y:+.1%} implied vs historical" if a.hist_cagr_5y is not None else None,
              delta_color="off")
    m3.metric("WACC", f"{w.wacc:.2%}", help=f"Ke {w.cost_of_equity:.2%} (β {w.levered_beta:.2f}), "
              f"Kd after tax {w.kd_aftertax:.2%}" if w.kd_aftertax is not None else f"Ke {w.cost_of_equity:.2%}")
    m4.metric("Value from terminal value", f"{s.tv_share:.0%}")
    for fl in r.flags + a.flags + w.flags + s.flags:
        st.warning(fl)
    st.caption(f"Market EV ${s.market_ev:,.0f}mm = market cap ${w.market_cap:,.0f}mm + debt ${w.debt:,.0f}mm "
               f"− cash ${w.cash:,.0f}mm. DCF EV at the implied growth: ${s.dcf_ev:,.0f}mm.")

    st.markdown("**Forecast, $mm**")
    st.dataframe(pd.DataFrame([vars(row) for row in s.forecast]).set_index("fiscal_year").drop(columns="t").T,
                 use_container_width=True)
    g1, g2 = st.columns(2)
    with g1:
        st.markdown("**Implied growth: WACC × terminal growth**")
        grid = s.wacc_g_grid
        st.dataframe(pd.DataFrame([[f"{v:.1%}" if v is not None else "n/a" for v in row] for row in grid["values"]],
                                  index=[f"WACC {x:.2%}" for x in grid["wacc"]],
                                  columns=[f"g {x:.1%}" for x in grid["g"]]), use_container_width=True)
    with g2:
        st.markdown("**Implied growth by horizon**")
        st.dataframe(pd.DataFrame([{"Years": h["horizon"],
                                    "Implied growth": f"{h['implied_growth']:.1%}" if h["implied_growth"] is not None else "n/a",
                                    "TV share": f"{h['tv_share']:.0%}" if h["tv_share"] is not None else "n/a",
                                    "Final-year revenue $mm": f"{h['final_revenue']:,.0f}" if h["final_revenue"] else "n/a"}
                                   for h in s.horizon_grid]).set_index("Years"), use_container_width=True)
    st.download_button("Download Excel", data=xlsx.read_bytes(), file_name=xlsx.name,
                       mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", type="primary")
    st.caption(f"Saved: {xlsx} · run log: {log}")
