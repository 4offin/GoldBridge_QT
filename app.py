"""Reverse DCF — Streamlit UI (H1 human checkpoint lives here).

Run:  .venv/bin/streamlit run app.py
Steps: 1 load a ticker, 2 review the filing data, 3 choose the model (growth metric x profitability metric, growth path, target margin; H1 checkpoint),
4 calculate -> implied growth, sensitivities, Excel model download. Rarely changed inputs live under "Advanced settings".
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

G_LABELS = {"revenue": "Revenue", "ebit": "EBIT", "fcf": "FCF", "oe": "Owner earnings"}
P_LABELS = {"ebit_margin": "EBIT margin", "fcf_margin": "FCF margin", "oe_margin": "Owner-earnings margin"}
P_FIELD = {"ebit_margin": "ebit_margin", "fcf_margin": "fcf_margin", "oe_margin": "oe_margin"}

st.title("Reverse DCF")
st.caption("What does today's share price imply? Pick a growth metric and a profitability metric; the tool solves the "
           "growth the price requires and builds a sourced Excel model to work in. US 10-K filers, non-financial. "
           "The tool prepares numbers; the judgment stays with the analyst.")

ss = st.session_state

# ---------------- 1 · Company ----------------
with st.container(border=True):
    st.markdown("**1 · Company**")
    c1, c2, c3 = st.columns([2, 2, 1.2], vertical_alignment="bottom")
    ticker = c1.text_input("Ticker", value=ss.get("ticker", "MSFT")).strip().upper()
    vdate = c2.date_input("Valuation date", value=ss.get("vdate", date.today()), max_value=date.today())
    load = c3.button("Load data", type="primary", use_container_width=True)

if load:
    ss.pop("result", None)
    ss["ticker"], ss["vdate"] = ticker, vdate
    with st.spinner(f"Loading SEC filings, market data and Damodaran tables for {ticker}…"):
        try:
            ss["prep"] = pipeline.prepare(ticker, vdate, config.DEFAULT_AVERAGING_YEARS)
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
st.caption(f"CIK {c.cik} · SIC {c.sic or 'n/a'} {c.sic_description} · fiscal year end "
           f"{c.fiscal_year_end[:2]}/{c.fiscal_year_end[2:]}")
if not c.sic:
    st.warning("SEC reports no SIC code: confirm this is not a financial company (financials are out of scope).")
for p in prep.problems:
    st.warning(p)

# ---------------- 2 · Data ----------------
st.header("2 · Data from the filings")
f = prep.fundamentals
labels = {"revenue": "Revenue", "ebit": "EBIT", "pretax": "Pre-tax income", "tax": "Income tax",
          "net_income": "Net income", "da": "D&A", "capex": "Capex", "nwc": "Net working capital",
          "debt": "Debt (FY end)", "cash": "Cash (FY end)", "st_investments": "Short-term investments (FY end)",
          "equity": "Equity (FY end)", "interest": "Interest expense"}
table = {labels.get(k, k): {f"FY{fy}": (dp.value if dp else None) for fy, dp in v.items()}
         for k, v in f.annual.items()}
if f.basis == "quarterly":
    q_items = ["revenue", "ebit", "pretax", "tax", "net_income", "da", "capex", "nwc"]
    q_ends = f.quarters[1:]   # the first quarter end is only the opening balance for ΔNWC
    q_table = {labels.get(k, k): {qe: (f.quarterly.get(k, {}).get(qe).value
                                      if f.quarterly.get(k, {}).get(qe) else None) for qe in q_ends}
               for k in q_items if k in f.quarterly}
    st.markdown(f"**Last 8 quarters, $mm (SEC XBRL, 10-Q/10-K)** — model base = TTM to {q_ends[-1]}, "
                "ratios = 8-quarter totals")
    st.dataframe(pd.DataFrame(q_table).T.style.format("{:,.0f}", na_rep="–"), use_container_width=True)
    with st.expander("Annual figures (10-K) — used for historical growth and ROIC"):
        st.dataframe(pd.DataFrame(table).T.style.format("{:,.0f}", na_rep="–"), use_container_width=True)
else:
    st.markdown("**Reported figures, $mm (SEC XBRL, 10-K)** — quarterly data unavailable, 3-year annual basis")
    st.dataframe(pd.DataFrame(table).T.style.format("{:,.0f}", na_rep="–"), use_container_width=True)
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

# ---------------- 3 · Model (analyst checkpoint H1) ----------------
st.header("3 · Model")
with st.container(border=True):
    m1c, m2c = st.columns(2)
    gm = m1c.selectbox("Growth metric", list(G_LABELS), format_func=G_LABELS.get,
                       help="The line that grows at the solved rate. FCF = free cash flow to the firm; owner earnings "
                            "≈ net income (maintenance capex assumed = D&A).")
    pm = m2c.selectbox("Profitability metric", list(P_LABELS), format_func=P_LABELS.get,
                       help="Which margin the model uses. EBIT margin: full build (tax, D&A, capex, working capital), "
                            "valued at WACC vs enterprise value. FCF margin: cash flow as one % of revenue, WACC vs EV. "
                            "Owner-earnings margin: equity cash flow, valued at the cost of equity vs market cap.")
    p1, p2, p3 = st.columns(3)
    horizon = p1.radio("Forecast horizon", [10, 5], horizontal=True, format_func=lambda h: f"{h} years")
    fade = p2.toggle("Fade growth", value=True,
                     help="On: the solved growth lasts the first N years, then falls linearly to terminal growth by "
                          "the last forecast year. Off: constant growth for the whole horizon.")
    m_years = p3.slider("Years before the fade starts", 1, horizon, min(config.HIGH_GROWTH_YEARS, horizon),
                        disabled=not fade)

    try:
        base_preview = B3.build(f, averaging_years=prep.averaging_years, growth_metric=gm, profit_metric=pm,
                                horizon=horizon, high_growth_years=m_years, fade=fade)
    except RdcfError as e:
        st.error(str(e))
        st.stop()
    cur_dp = getattr(base_preview, P_FIELD[pm])
    cur = cur_dp.value if cur_dp is not None else 0.0
    lo, hi = max(-50.0, round(cur * 100 - 20)), min(90.0, round(cur * 100 + 20))
    target = st.slider(f"Target {P_LABELS[pm]} by year {m_years if fade else horizon} (%) — current {cur:.1%}",
                       lo, hi, round(cur * 100, 1), step=0.1, key=f"target_{pm}_{c.ticker}",
                       help="The margin moves linearly from today's level to this target over the high-growth years, "
                            "then stays there. Default = current margin.")
    hroic = base_preview.historical_roic
    if pm == "ebit_margin":
        cap_years = st.slider(
            "Years the company keeps its historical ROIC", 0, 20, 0, disabled=hroic is None,
            help=(f"Historical ROIC ({prep.averaging_years}y avg, SEC): {hroic.value:.1%}. " if hroic is not None else
                  "Historical ROIC n/a: slider disabled. ")
                 + "After the forecast the company keeps earning this ROIC on new investment for N years, then "
                   "returns fall to WACC (McKinsey continuing value). 0 = no advantage period.")
    else:
        cap_years = 0

# ---------------- Advanced ----------------
industries = damodaran.list_industries()
with st.expander("Advanced settings (market inputs, discount rate, current ratios)"):
    a1, a2, a3 = st.columns(3)
    with a1:
        st.markdown("**Market**")
        price = st.number_input("Share price ($)", min_value=0.0,
                                value=float(prep.price.value) if prep.price else 0.0, step=0.01, format="%.2f",
                                help=prep.price.source.description if prep.price else "Enter manually")
        tg = st.number_input("Terminal growth (%)", value=config.DEFAULT_TERMINAL_GROWTH * 100, step=0.1,
                             format="%.2f", help="Usual range 2–3% for US companies; must be below the discount rate.")
    with a2:
        st.markdown("**Discount rate**")
        rf = st.number_input("Risk-free rate, 10y Treasury (%)", value=prep.rf.value * 100 if prep.rf else 0.0,
                             step=0.01, format="%.2f",
                             help=prep.rf.source.description if prep.rf else "Enter manually")
        erp = st.number_input("Equity risk premium (%)", value=prep.erp.value * 100 if prep.erp else 0.0,
                              step=0.01, format="%.2f",
                              help=prep.erp.source.description if prep.erp else "Enter manually")
        idx = industries.index(prep.industry) if prep.industry in industries else 0
        industry = st.selectbox("Damodaran industry", industries, index=idx)
        b, n_firms, _ = damodaran.industry_beta(industry)
        beta = st.number_input(f"Unlevered beta ({n_firms} firms)", value=float(round(b, 4)), step=0.01,
                               format="%.4f")
        if n_firms < config.MIN_INDUSTRY_FIRMS:
            st.warning("Few firms in this industry: beta is unreliable.")
    with a3:
        st.markdown("**Current ratios (" + ("last 8 quarters" if f.basis == "quarterly" else f"{prep.averaging_years}-year averages") + ")**")
        if pm == "ebit_margin":
            ratio_defs = [("ebit_margin", "EBIT margin"), ("tax_rate", "Tax rate"), ("da_pct", "D&A % revenue"),
                          ("capex_pct", "Capex % revenue"), ("nwc_pct", "NWC % revenue")]
        else:
            ratio_defs = [(P_FIELD[pm], f"Current {P_LABELS[pm]}")]
        ratio_inputs = {}
        for key, lab in ratio_defs:
            dp = getattr(base_preview, key)
            if dp is not None:
                ratio_inputs[key] = st.number_input(f"{lab} (%)", value=round(dp.value * 100, 3), step=0.1,
                                                    format="%.3f")
    if st.button("Refresh data (clear download cache)"):
        pipeline.refresh_cache()
        ss.pop("prep", None); ss.pop("result", None)
        st.success("Cache cleared. Load the data again.")

for fl in base_preview.flags:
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
                     if abs(v / 100 - getattr(base_preview, k).value) >= 5e-6},
    growth_metric=gm, profit_metric=pm,
    target_margin=None if abs(target / 100 - cur) < 5e-4 else target / 100,
    horizon=horizon, fade=fade, high_growth_years=m_years,
)

# ---------------- 4 · Result ----------------
st.header("4 · Result")
if st.button("Calculate and build Excel", type="primary"):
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
    gl, ml = G_LABELS[a.growth_metric], P_LABELS[a.profit_metric]
    from datetime import date as _d
    _be = _d.fromisoformat(a.base_period_end) if a.base_period_end else _d(a.base_year, 12, 31)

    def yr(t: int) -> str:
        """Label for forecast year t: the 12 months ending t years after the base date."""
        return f"Y{t} (to {_be.replace(year=_be.year + t):%b %Y})"
    base_txt = (f"base = TTM to {_be:%b %Y}" if a.basis == "quarterly" else f"base = FY to {_be:%b %Y}")
    path_txt = (f"then fading to {a.terminal_growth.value:.1%} by {yr(a.horizon)}"
                if a.high_growth_years < a.horizon else "constant over the horizon")
    rate_name = "Cost of equity" if s.valuation_basis == "equity" else "WACC"
    k1, k2, k5, k3, k4 = st.container(key="metrics").columns(5)
    k1.metric(f"Implied {gl.lower()} growth, years 1–{a.high_growth_years}", f"{s.implied_growth:.1%}",
              help=f"Growth of {gl.lower()} for the first {a.high_growth_years} years ({base_txt}), {path_txt}.")
    k2.metric(f"Historical {gl.lower()} growth" + (f", last {a.hist_growth_years}y" if a.hist_growth_years else ""),
              f"{a.hist_growth_metric:.1%}" if a.hist_growth_metric is not None else "n/a")
    k5.metric("Years of historical growth priced in",
              f"{s.implied_years_at_hist:.1f} yrs" if s.implied_years_at_hist is not None else "n/a",
              help="How many years the company must keep growing at its historical rate for the DCF to equal "
                   "today's price (Mauboussin). " + (s.implied_years_note or ""))
    k3.metric(rate_name, f"{(s.discount_rate or w.wacc):.2%}")
    k4.metric("Value from terminal value", f"{s.tv_share:.0%}",
              help="Share of the DCF value that comes from the years after the forecast.")
    shown = set(prep.problems)
    for fl in dict.fromkeys(r.flags + a.flags + w.flags + s.flags):
        if fl not in shown:
            st.warning(fl)
    if s.valuation_basis == "equity":
        st.caption(f"Market cap ${w.market_cap:,.0f}mm vs DCF equity value ${s.dcf_ev:,.0f}mm at the implied growth "
                   f"(owner earnings discounted at the cost of equity).")
    else:
        st.caption(f"Market EV ${s.market_ev:,.0f}mm = market cap ${w.market_cap:,.0f}mm + debt ${w.debt:,.0f}mm "
                   f"− cash ${w.cash:,.0f}mm. DCF EV at the implied growth: ${s.dcf_ev:,.0f}mm.")

    st.markdown("**Forecast, $mm**")
    st.write("")
    flow_name = "Owner earnings" if a.profit_metric == "oe_margin" else "FCFF"
    rows = {f"{gl} growth": [f"{x.growth:.1%}" if x.growth is not None else "–" for x in s.forecast],
            "Revenue": [f"{x.revenue:,.0f}" for x in s.forecast],
            ml: [f"{x.margin:.1%}" if x.margin is not None else "–" for x in s.forecast]}
    if a.growth_metric != "revenue":
        rows[gl] = [f"{x.metric:,.0f}" if x.metric is not None else "–" for x in s.forecast]
    rows[flow_name] = [f"{x.fcff:,.0f}" for x in s.forecast]
    st.caption(base_txt + (". Ratios: last 8 quarters." if a.basis == "quarterly" else ". Ratios: last 3 fiscal years."))
    st.dataframe(pd.DataFrame(rows, index=[yr(x.t) for x in s.forecast]).T, use_container_width=True)

    st.markdown(f"**Value per share: {gl.lower()} growth × target {ml.lower()}** — price ${r.market.price.value:,.2f}; "
                "cells within ±5% of the price are highlighted")
    gmg = s.growth_margin_grid
    if gmg and gmg.get("values"):
        grid_df = pd.DataFrame(gmg["values"], index=[f"g {x:.1%}" for x in gmg["growth"]],
                               columns=[f"{x:.1%}" for x in gmg["margin"]])
        px = r.market.price.value

        def _hl(v):
            return "background-color: rgba(46, 160, 67, 0.35); font-weight: 600" \
                if v is not None and not pd.isna(v) and abs(v / px - 1) <= 0.05 else ""
        st.dataframe(grid_df.style.format(lambda v: "n/a" if v is None or pd.isna(v) else f"${v:,.0f}")
                     .map(_hl), use_container_width=True)
    st.markdown(f"**Implied growth: {rate_name} × terminal growth**")
    st.write("")
    grid = s.wacc_g_grid
    st.dataframe(pd.DataFrame([[f"{v:.1%}" if v is not None else "n/a" for v in row] for row in grid["values"]],
                              index=[f"{rate_name} {x:.2%}" for x in grid["wacc"]],
                              columns=[f"g {x:.1%}" for x in grid["g"]]), use_container_width=True)
    st.download_button("Download Excel model", data=xlsx.read_bytes(), file_name=xlsx.name,
                       mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", type="primary")
