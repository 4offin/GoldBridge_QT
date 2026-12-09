# Reverse DCF · GB Quant

What revenue growth over the next 5 years does today's share price imply? The tool pulls a US company's 10-K data from SEC XBRL, market inputs from Yahoo, FRED and Damodaran, lets the analyst review and change every input, solves a standard FCFF DCF backwards, and writes an Excel workbook with live formulas and full sources. It never says whether a stock is cheap or expensive.

## Run

```bash
cd reverse_dcf
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt   # first time only
.venv/bin/streamlit run app.py
```

Open http://localhost:8501: enter a ticker → **Load data** → review the figures and inputs (analyst checkpoint) → **Confirm inputs and calculate** → **Download Excel**. Files go to `outputs/`, run logs to `runs/`, downloads are cached in `.cache/` (**Refresh data** clears it).

Tests (offline, real fixtures): `.venv/bin/pytest -q`. Live source checks: `.venv/bin/pytest -q --live`.

## Model (see SPEC.md for the exact rules)

- Base year = latest 10-K. Ratios (EBIT margin, tax, D&A, capex, NWC as % of revenue) = 3-year averages (or 5), each can be overridden.
- Revenue grows at g for 5 years; FCFF = NOPAT + D&A − capex − ΔNWC; terminal value per Damodaran: NOPAT₆ × (1 − g_T/ROIC_T) / (WACC − g_T), ROIC_T = WACC unless the analyst sets it.
- WACC by CAPM: Rf = 10y Treasury (FRED DGS10), β = Damodaran industry unlevered beta (cash-corrected) relevered for the company's D/E, ERP = Damodaran implied ERP (T12m, sustainable payout), Kd = interest / average debt.
- Solve g so that DCF EV = market EV (price × diluted shares + debt − cash & short-term investments).
- Outputs: implied g vs 5-year historical growth, WACC × g_T grid, implied g for 5/7/10/15-year horizons, TV share.

## Scope and data rules (v1)

- US 10-K filers, non-financial (SIC 6000–6799 refused). Negative average EBIT or base-year FCFF → refused.
- A required XBRL line that is missing → the run stops with a message (e.g. AAPL: interest expense not tagged; CAVA: no debt tags). **v2 to-do: LLM fallback that reads the figure from the 10-K text.**
- Debt/cash components not reported → 0 (noted) as long as at least one debt component exists.
- Restated figures: latest filing used, all versions listed in Excel → Sources → Conflicts.

## Components

T0 cache · T1 SEC · T2 Damodaran · T3 FRED · T4 Yahoo · B1 validate · B2 fundamentals · B3 assumptions · B4 WACC · B5 solver · B6 Excel · B7 run log · H1 analyst checkpoint (app) — all level 1 Code, no LLM.
