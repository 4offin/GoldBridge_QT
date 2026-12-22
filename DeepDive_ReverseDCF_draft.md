# CYCLE 2 · DEEP-DIVE PLAN — Reverse DCF Calculator

**One line:** prepares, for one listed company, the growth (or margin) the current share price implies, with the full calculation, sources and sensitivities laid out for the analyst.

⟨Name⟩ · ⟨Name⟩
Goldbridge Investment Club · Quantitative Modelling Team · December 2026

| Field | Value |
|---|---|
| Tool name | Reverse DCF Calculator |
| Team members | ⟨name⟩, ⟨name⟩ |
| Version / date | v0.1 · 2026-12-09 |
| Status | Draft |
| Link to Cycle 1 candidate sheet | ⟨link⟩ — closest Cycle 1 module: 3 "DCF Valuation Tool and Skill with Sensitivities" (this tool runs the same DCF engine in reverse) |

> Draft notes for the team (remove before submission) are marked **[NOTE]**. Values marked **[EST]** are estimates until measured.

---

## 1 Summary

### 1.1 Analyst question
What revenue growth (or FCF growth / operating margin) must the company deliver over the forecast horizon to justify today's share price, given our discount rate and terminal assumptions, and how does that compare with what it has delivered historically?

### 1.2 What the tool does
For a ticker, a valuation date and a share price chosen by the analyst, the tool pulls five to ten years of reported fundamentals from SEC XBRL filings, builds a normalised free-cash-flow base year, and solves the standard FCFF DCF backwards for the single variable the analyst selects (by default, revenue CAGR over the explicit horizon). It returns an Excel workbook with visible formulas: sourced historicals, the analyst's assumptions, the solved implied value, a sensitivity grid across WACC and terminal growth, and a side-by-side comparison with the company's historical 3-, 5- and 10-year growth. It is built for Portfolio Team analysts preparing the valuation section of a pitch.

### 1.3 What it helps with / value to the Portfolio Team
Building a reverse DCF by hand means collecting a decade of line items from 10-Ks, reconciling definitions (capex, D&A, working capital, leases), setting up the model, and running goal-seek once per scenario; the slow and error-prone part is the data collection and the repeated goal-seek, not the judgment. The tool removes both, makes every input traceable to a filing and date, and produces the sensitivity table that a single goal-seek cannot. It gives the team a fast "what is the market pricing in?" check that frames the forward DCF (module 3) and the bull/bear debate rather than replacing either.

### 1.4 CFA report section(s) supported
Valuation (market-implied expectations, sensitivity of the implied value to WACC and terminal growth). Supports Financial analysis (historical growth and margin series used for the comparison) and Investment summary (the analyst may cite the implied-vs-historical gap).

### 1.5 What stays with the analyst
The share price and valuation date to use; WACC and its components (risk-free rate, beta, ERP, cost of debt); terminal growth and forecast horizon; which variable to solve for and which other drivers stay fixed; any normalisation of one-off items in the base year; and, above all, the reading of the result — whether the implied growth is achievable, and whether the stock is cheap or expensive. The tool never states that the stock is over- or undervalued, never proposes a target price and never makes a buy/sell recommendation.

### 1.6 In scope / out of scope

| In scope | Out of scope |
|---|---|
| US-listed companies filing 10-K / 10-Q with SEC XBRL data; foreign filers with 20-F XBRL (IFRS) | Private companies; companies without XBRL filings; non-SEC exchanges as a primary source |
| Non-financial operating companies valued on FCFF | Banks, insurers and other financials (FCFF DCF does not apply); REITs and pre-revenue biotech flagged as unsuitable |
| Share price and date entered by the analyst (or a dated snapshot they paste in) | Live price feeds, intraday data, analyst consensus estimates |
| Single-driver solves shown side by side: revenue CAGR (default), EBIT margin; FCFF CAGR reported as the result of the revenue solve | Averaging several implied drivers into one number; solving several drivers simultaneously; Monte Carlo; scenario trees |
| Standard two-stage FCFF DCF with mid-year convention as an option; explicit horizon 5–10 years | Alternative models (DDM, residual income, APV, multiples) |
| Sensitivity grid of the implied value across WACC × terminal growth | Estimating WACC, beta or ERP for the analyst (they are inputs, not outputs) |
| Implied value set against historical 3/5/10-year actuals, with sources and dates | Verdicts: "over/undervalued", target prices, investment theses, buy/sell recommendations |

---

## 2 Current manual process (baseline)

> **[NOTE]** Times below are **[EST]**. Do the task once by hand on the baseline company with a stopwatch, replace every number, and keep the finished spreadsheet: it becomes the golden output for C1.

| # | Manual step | Who | Time (min) | Pain points / typical errors |
|---|---|---|---|---|
| 1 | Find the company's 10-Ks for the last 5–10 years on EDGAR | Analyst | 10 [EST] | Wrong entity or share class; missing a restated year |
| 2 | Copy revenue, EBIT, taxes, D&A, capex, working-capital items, debt, cash, diluted shares into a sheet | Analyst | 60 [EST] | Typos; mixing restated and original figures; units (thousands vs millions); fiscal-year mismatch |
| 3 | Reconcile definitions (leases, SBC, acquisitions in capex, NWC components) | Analyst | 30 [EST] | Inconsistent treatment across years; silently dropped items |
| 4 | Look up price and share count at the valuation date; compute market cap and EV | Analyst | 10 [EST] | Basic vs diluted shares; stale net debt |
| 5 | Set WACC, terminal growth, horizon | Analyst | 15 [EST] | (Judgment — stays with the analyst) |
| 6 | Build the DCF and goal-seek the growth rate that matches the price | Analyst | 30 [EST] | Formula errors; terminal-value discounting off by one period; goal-seek not converging |
| 7 | Repeat goal-seek for a WACC × g grid | Analyst | 30 [EST] | Tedious; usually skipped or done for 2–3 points only |
| 8 | Compute historical CAGRs and put them next to the implied figure | Analyst | 15 [EST] | Wrong start/end year; CAGR over a period with an acquisition |
| 9 | Document sources and dates | Analyst | 15 [EST] | Usually not done; numbers become untraceable |
| | **Total T_manual** | | **≈ 215 [EST]** (≈ 3.5 h) | |

Company / case used for the baseline: ⟨e.g. Microsoft (MSFT), price as of 2026-12-01⟩

---

## 3 Inputs and outputs

### 3.1 Inputs

| ID | Input | Source | Format | Provided by | Static / adjustable | Req.? | If missing or invalid |
|---|---|---|---|---|---|---|---|
| I1 | Ticker | Analyst form | string, e.g. "MSFT" | Analyst | Adjustable | Yes | Reject with message; if ambiguous (several CIKs / share classes), stop and ask (H0) |
| I2 | Valuation date and share price | Analyst form (price from analyst's own terminal / snapshot) | date `YYYY-MM-DD`; number + currency | Analyst | Adjustable | Yes | Reject; price ≤ 0 or currency mismatch with filings → reject with message |
| I3 | Discount rate: WACC, or its components (r_f, β, ERP, k_d, tax, target D/V) | Analyst form | % (decimal) | Analyst | Adjustable | Yes | Reject; WACC outside 3–20 % → warning, continue |
| I4 | Terminal growth g and explicit horizon N | Analyst form | g in %; N integer 5–10 | Analyst | Adjustable | Yes (defaults: g = 2.5 %, N = 5; implied values for N = 5/7/10/15 always shown in O1 Sensitivity) | g ≥ WACC → reject ("no finite terminal value") |
| I5 | Variable to solve and fixed drivers (EBIT margin, tax rate, reinvestment rate or capex/D&A/NWC as % of revenue) | Analyst form; defaults = 3-year historical averages from I6 | enum + % | Analyst (defaults by tool, B3) | Adjustable | No | Use defaults, mark each default as "tool default" in the Assumptions sheet |
| I6 | Historical fundamentals: revenue, EBIT, income tax, D&A, capex, NWC items, total debt, lease liabilities, cash, diluted shares | SEC XBRL `companyfacts` API (fallback: module 1 CSV) | JSON (XBRL facts with accession no., period, form, filed date) | Tool (B2, T2) | Static | Yes | Flag each missing line-year as a gap, never fill it; if base-year FCF cannot be built → stop with gap report |
| I7 | Company identity: CIK, name, fiscal-year end, reporting currency, SIC code | SEC `company_tickers.json` + submissions API | JSON | Tool (B1, T1) | Static | Yes | Unknown ticker → reject; SIC in financials range (6000–6799) → refuse as out of scope |

Sample inputs (link or attach): ⟨SEC companyfacts JSON for MSFT and ASML; filled analyst form⟩

> **[NOTE]** Open question for the PM: is the price input (I2) allowed to come from a live feed later, or must it stay analyst-entered? The Risk Evidence Finder example puts live price feeds out of scope; keeping I2 manual keeps us consistent.

### 3.2 Outputs

| ID | Output | Content | Format | Destination | Consumer | Mock-up |
|---|---|---|---|---|---|---|
| O1 | Reverse DCF workbook | Sheets: **Summary** (implied value, historical comparison, flags); **Sources** (every historical figure with XBRL tag, form, period, accession no., filed date, link); **Assumptions** (I2–I5, each marked "analyst" or "tool default"); **Calc** (live Excel formulas for FCFF, discounting, terminal value, solved variable); **Sensitivity** (Grid 1: implied value for WACC ± 2 pp × g ± 1 pp; Grid 2: value per share for revenue growth × EBIT margin, cells within ±5 % of price highlighted; Grid 3: implied value for horizons of 5, 7, 10 and 15 years); **Historicals** (FY-10 to FY0, linked to Sources); **Gaps** (missing / conflicting data) | .xlsx | Shared drive `ReverseDCF/<ticker>/<date>/` | Analyst | ⟨link⟩ |
| O2 | Summary block | 5–8 lines: implied value stated with what was solved, over which horizon and with which drivers held fixed; each single-driver answer as a separate line (never averaged); historical 3/5/10-y values; terminal value share of EV; flags | .md (also pasted into chat) | Chat / notebook | Analyst | ⟨link⟩ |
| O3 | Run log | Inputs, XBRL request URLs and retrieval timestamps, tool version, solver iterations and residual, warnings | .json | `runs/` folder | Team / reviewer | — |

**Traceability:** every historical number in O1 sits on the Sources sheet with its XBRL concept, fiscal period, form type, accession number, filing date and an EDGAR link; Calc cells reference Sources cells, never typed values. O3 records the retrieval timestamp of every API call, so a rerun can be compared against the same filings.

**Separation:** sourced facts live only on Sources (blue font), analyst assumptions and tool defaults only on Assumptions (black font, with an "origin" column), and computed results on Calc / Sensitivity. The Summary sheet shows the implied-vs-historical numbers side by side with no interpretive wording; any interpretation is written by the analyst in a separate, empty "Analyst notes" field.
