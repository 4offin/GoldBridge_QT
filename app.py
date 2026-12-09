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

st.set_page_config(page_title="Reverse DCF · GB Quant", layout="wide", initial_sidebar_state="collapsed")

# Responsive layout. Streamlit stacks columns below ~640 px; between 640 and 1100 px we let column rows wrap into
# two per line instead of squeezing 3–4 narrow columns, and on phones we tighten paddings and font sizes.
st.markdown("""
<style>
.block-container {max-width: 1280px; padding-top: 2.5rem; padding-bottom: 3rem;}
@media (max-width: 1100px) {
  div[data-testid="stHorizontalBlock"] {flex-wrap: wrap; row-gap: 0.75rem;}
  div[data-testid="stHorizontalBlock"] > div[data-testid="stColumn"] {flex: 1 1 calc(50% - 1rem) !important;
      min-width: 260px;}
}
@media (max-width: 640px) {
  .block-container {padding-left: 1rem; padding-right: 1rem; padding-top: 1.5rem;}
  h1 {font-size: 1.9rem !important;}
  h2 {font-size: 1.35rem !important;}
  h3 {font-size: 1.15rem !important;}
  div[data-testid="stMetricValue"] {font-size: 1.6rem;}
  div[data-testid="stHorizontalBlock"] > div[data-testid="stColumn"] {min-width: 100%;}
  div[data-testid="stDataFrame"] {font-size: 0.8rem;}
  /* key results: 2 x 2 grid on phones instead of 4 stacked rows */
  .st-key-metrics div[data-testid="stHorizontalBlock"] {flex-direction: row !important; flex-wrap: wrap;}
  .st-key-metrics div[data-testid="stColumn"] {min-width: calc(50% - 0.5rem) !important;
      width: calc(50% - 0.5rem) !important; flex: 1 1 calc(50% - 0.5rem) !important;}
  .st-key-metrics div[data-testid="stMetricLabel"] p {font-size: 0.8rem;}
}
</style>
""", unsafe_allow_html=True)

st.title("Reverse DCF")
st.caption("What revenue growth does today's share price imply? Model: that growth for 3 years, then a linear fade "
           "to terminal growth by year 10. "
           "US 10-K filers, non-financial. The tool prepares numbers; the judgment stays with the analyst.")

ss = st.session_state

# ---------------- Step 1: load (in the main area so it is visible on phones) ----------------
with st.container(border=True):
    st.markdown("**1 · Company**")
    c1, c2, c3 = st.columns([2, 2, 1.4])
    ticker = c1.text_input("Ticker", value=ss.get("ticker", "MSFT")).strip().upper()
    vdate = c2.date_input("Valuation date", value=ss.get("vdate", date.today()), max_value=date.today())
    years = c3.radio("Averaging (years)", [3, 5], index=0, horizontal=True)
    b1, b2 = st.columns([3, 1])
    load = b1.button("Load data", type="primary", use_container_width=True)
    if b2.button("Refresh data", use_container_width=True, help="Clear the download cache"):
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
latest_labels = {"debt": "Debt", "cash": "Cash", "st_investments": "Short-term investments",
                 "diluted_shares": "Diluted shares (mm)"}
st.markdown("**Latest balance sheet / shares**")
st.dataframe(pd.DataFrame([{"Item": latest_labels.get(k, k), "Value": f"{dp.value:,.1f}",
                            "As of": dp.source.period_end, "Form": dp.source.form or "derived"}
                           for k, dp in f.latest.items()]).set_index("Item"), use_container_width=True)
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
    hroic = preview.historical_roic
    cap_years = st.slider(
        "Years the company keeps its historical ROIC", min_value=0, max_value=20, value=0, step=1,
        disabled=hroic is None,
        help=(f"Historical ROIC ({prep.averaging_years}y avg, SEC): {hroic.value:.1%}. " if hroic is not None else
              "Historical ROIC n/a (equity not reported or invested capital ≤ 0): slider disabled. ")
             + "After year 10 the company keeps earning this ROIC on new investment for N years, then returns fall "
               "to WACC (McKinsey continuing value with a competitive advantage period). 0 = current model.")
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
    cap_years=int(cap_years),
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
    m1, m2, m5, m3, m4 = st.container(key="metrics").columns(5)
    m1.metric(f"Implied revenue growth, FY{a.base_year + 1}–FY{a.base_year + a.high_growth_years}", f"{s.implied_growth:.1%}",
              help=f"Growth for the first {a.high_growth_years} years; then it fades linearly to "
                   f"{a.terminal_growth.value:.1%} by FY{a.base_year + a.horizon}.")
    m2.metric("Historical growth, last 5 years", f"{a.hist_cagr_5y:.1%}" if a.hist_cagr_5y is not None else "n/a",
              delta=f"{(s.implied_growth - a.hist_cagr_5y) * 100:+.1f} pp gap" if a.hist_cagr_5y is not None else None,
              delta_color="off")
    m3.metric("WACC", f"{w.wacc:.2%}", help=f"Ke {w.cost_of_equity:.2%} (β {w.levered_beta:.2f}), "
              f"Kd after tax {w.kd_aftertax:.2%}" if w.kd_aftertax is not None else f"Ke {w.cost_of_equity:.2%}")
    m4.metric("Value from terminal value", f"{s.tv_share:.0%}",
              help="Share of the DCF value that comes from the years after the 10-year forecast.")
    m5.metric("Years of historical growth priced in",
              f"{s.implied_years_at_hist:.1f} yrs" if s.implied_years_at_hist is not None else "n/a",
              help="How many years the company must keep growing at its last-5-year rate for the DCF to equal "
                   "today's price (Mauboussin). " + (s.implied_years_note or ""))
    for fl in r.flags + a.flags + w.flags + s.flags:
        st.warning(fl)
    st.caption(f"Market EV ${s.market_ev:,.0f}mm = market cap ${w.market_cap:,.0f}mm + debt ${w.debt:,.0f}mm "
               f"− cash ${w.cash:,.0f}mm. DCF EV at the implied growth: ${s.dcf_ev:,.0f}mm.")

    st.markdown("**Forecast, $mm**")
    st.write("")
    fc_labels = {"revenue": "Revenue", "ebit": "EBIT", "nopat": "NOPAT", "da": "+ D&A", "capex": "− Capex",
                 "delta_nwc": "− Δ working capital", "fcff": "FCFF", "discount_factor": "Discount factor",
                 "pv_fcff": "PV of FCFF"}
    fc = pd.DataFrame([vars(row) for row in s.forecast]).set_index("fiscal_year").drop(columns="t").T
    fc.columns = [f"FY{y}" for y in fc.columns]
    fc = fc.rename(index=fc_labels)
    fc_fmt = fc.apply(lambda row: row.map(lambda v: f"{v:.3f}" if row.name == "Discount factor" else f"{v:,.0f}"),
                      axis=1)
    revs = [a.base_revenue.value] + [row.revenue for row in s.forecast]
    growth_row = pd.DataFrame([[f"{revs[i + 1] / revs[i] - 1:.1%}" for i in range(len(s.forecast))]],
                              index=["Revenue growth"], columns=fc_fmt.columns)
    st.dataframe(pd.concat([growth_row, fc_fmt]), use_container_width=True)
    g1, g2 = st.columns(2)
    with g1:
        st.markdown("**Implied growth by WACC × terminal g**")
        st.write("")
        grid = s.wacc_g_grid
        st.dataframe(pd.DataFrame([[f"{v:.1%}" if v is not None else "n/a" for v in row] for row in grid["values"]],
                                  index=[f"WACC {x:.2%}" for x in grid["wacc"]],
                                  columns=[f"g {x:.1%}" for x in grid["g"]]), use_container_width=True)
    with g2:
        st.markdown("**Implied growth by horizon (3 years, then fade)**")
        st.write("")
        st.dataframe(pd.DataFrame([{"Years": h["horizon"],
                                    "Implied growth": f"{h['implied_growth']:.1%}" if h["implied_growth"] is not None else "n/a",
                                    "TV share": f"{h['tv_share']:.0%}" if h["tv_share"] is not None else "n/a",
                                    "Final-year revenue $mm": f"{h['final_revenue']:,.0f}" if h["final_revenue"] else "n/a"}
                                   for h in s.horizon_grid]).set_index("Years"), use_container_width=True)
    st.download_button("Download Excel", data=xlsx.read_bytes(), file_name=xlsx.name,
                       mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", type="primary")
    st.caption(f"Saved: {xlsx} · run log: {log}")
