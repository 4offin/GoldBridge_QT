CYCLE 2 · DEEP-DIVE PLAN

# Reverse DCF Builder

**Prepares, for one US-listed company, a sourced baseline reverse-DCF model in Excel: the growth the current share price implies, with every input visible and editable.**

⟨Name⟩ · ⟨Name⟩

Goldbridge Investment Club · Quantitative Modelling Team · December 2026

---

| Field | Value |
|---|---|
| Tool name | Reverse DCF Builder |
| Team members | ⟨name⟩, ⟨name⟩ |
| Version / date | v0.2 · 2026-12-13 |
| Status | Draft |
| Link to Cycle 1 candidate sheet | ⟨link⟩ (closest Cycle 1 module: 3 "DCF Valuation Tool and Skill with Sensitivities"; this tool runs the same DCF engine in reverse) |

> **Context for reviewers.** A throw-away prototype (v0, `reverse_dcf/`, Streamlit + Python, 303 automated tests) was built in Cycle 2 to test the data sources and the model on real companies. All numbers in Sections 2, 7 and 9 that come from it are marked **[PROTO]**. Estimates not yet measured are marked **[EST]**. This plan covers the clean rewrite (v1) in Cycle 3+. The prototype is a reference, not code we keep.

---

## 1 Summary

### 1.1 Analyst question
What growth rate (in revenue, EBIT, free cash flow or owner earnings, chosen by the analyst) does today's share price imply over the next three years, fading to terminal growth by year ten, and how does that compare with what the company has delivered?

### 1.2 What the tool does
For a ticker and a valuation date, the tool pulls the company's last eight quarters and five-plus fiscal years of reported fundamentals from SEC XBRL, the share price (Yahoo Finance), the 10-year Treasury yield (FRED), and the industry beta and equity risk premium (Damodaran). It builds a TTM base year and 8-quarter average ratios, computes a CAPM WACC, and solves a standard FCFF DCF backwards for the growth rate that makes the model's value equal to the market value. The output is an Excel workbook with live formulas, so the analyst can keep working in it. It contains sourced inputs, the forecast, the solved growth, a live growth × target-margin Data Table and a Sources sheet. It is built for Portfolio Team analysts preparing the valuation section of a pitch.

### 1.3 What it helps with / value to the Portfolio Team
The slow part of a reverse DCF is not the judgment. It is collecting line items from 10-Ks and 10-Qs, turning year-to-date cash-flow figures into quarters, reconciling definitions (debt, short-term investments, D&A), looking up beta, ERP and Rf, wiring the model and running goal-seek for every scenario. That takes about four hours by hand [EST] and is where typos and off-by-one-period errors happen. The tool cuts this to a few minutes. Every figure is traced to a filing and date, and the analyst gets a baseline Excel model to calibrate, not a final answer. It gives the team a fast, consistent "what is the market pricing in?" check that frames the forward DCF (module 3) and the bull/bear debate.

### 1.4 CFA report section(s) supported
**Valuation**: market-implied expectations, sensitivity of value per share to growth and margin, and to discount rate and terminal growth. Supports **Financial analysis**: TTM and 8-quarter margins, historical 5-year growth, historical ROIC.

### 1.5 What stays with the analyst

- **Model choices:** which growth metric and profitability metric to use, the target margin, the horizon (5 or 10 years), fade on/off and its timing, the competitive-advantage period (CAP years), and terminal growth.
- **Inputs and corrections:** confirmation of the Damodaran industry (and so the beta), overrides of price, Rf, ERP and ratios, and normalisation of one-off items.
- **The reading of the result:** whether the implied growth is achievable, and whether the stock is cheap or expensive.

The tool never states that a stock is over- or undervalued. It never gives a target price, never makes a buy/sell recommendation and never writes a thesis.

### 1.6 In scope / out of scope

| In scope | Out of scope |
|---|---|
| US companies filing 10-K / 10-Q with SEC XBRL, reporting in USD | Foreign filers (20-F / 40-F), private companies, companies without XBRL |
| Non-financial operating companies valued on FCFF / owner earnings | Banks, insurers and other financials (SIC 6000–6799): refused with a message |
| Companies with positive average EBIT and positive base-year cash flow | Loss-making or negative-FCF companies: refused ("growth in % is undefined") |
| Share price: last completed daily close from Yahoo on or before the valuation date, analyst can override | Intraday or live price feeds, analyst consensus estimates |
| One standard model: FCFF DCF (EBIT / FCF modes) or equity DCF on owner earnings (OE mode); 5 or 10-year path with linear fade; McKinsey CV with a competitive-advantage period | Other models (DDM, APV, residual income, multiples), Monte Carlo, scenario trees, solving several drivers at once |
| Sourced facts, each with source, concept, filing and date; analyst assumptions marked as such | Interpretation, scores, theses, verdicts, target prices, buy/sell recommendations |
| Missing XBRL line → stop with the item named (v1) | Filling gaps from weaker sources or invented values (an LLM-assisted fallback with analyst approval is v2, Section 6) |

---

## 2 Current manual process (baseline)

> To do before sign-off: one team member does the task by hand on MSFT with a stopwatch, replaces every [EST], and keeps the spreadsheet. It becomes the golden output for C1.

| # | Manual step | Who | Time (min) | Pain points / typical errors |
|---|---|---|---|---|
| 1 | Find the latest 10-K and the last eight 10-Qs on EDGAR | Analyst | 10 [EST] | Wrong entity or share class; missed amended filing |
| 2 | Copy revenue, EBIT, pretax income, tax, net income, D&A, capex for 8 quarters; convert YTD cash-flow figures to quarters; Q4 = FY − 9M | Analyst | 60 [EST] | YTD vs quarterly mix-ups; units (thousands vs millions); Q4 forgotten |
| 3 | Copy balance-sheet items at 9 quarter ends (current assets and liabilities, cash, ST investments, debt components, equity); build NWC | Analyst | 40 [EST] | Current debt left inside NWC; double-counted debt lines |
| 4 | Collect 5+ fiscal years for historical growth and ROIC | Analyst | 20 [EST] | Restated years mixed with originals |
| 5 | Look up price, diluted shares, Rf (FRED), ERP and industry beta (Damodaran); relever beta; compute Kd and WACC | Analyst | 25 [EST] | Basic vs diluted shares; wrong ERP series; stale net debt |
| 6 | Build the 10-year model with fade, terminal value and EV bridge; goal-seek the growth | Analyst | 45 [EST] | Terminal value discounted one period off; goal-seek fails to converge |
| 7 | Build sensitivity tables (growth × margin, WACC × g) | Analyst | 30 [EST] | Tedious; usually skipped or done for 2–3 points only |
| 8 | Document sources and dates | Analyst | 20 [EST] | Usually not done; numbers become untraceable |
| | **Total T_manual** | | **≈ 250 [EST]** (≈ 4 h) | |

Company / case used for the baseline: Microsoft (MSFT), valuation date 2026-12-09, close $461.51.

---

## 3 Inputs and outputs

### 3.1 Inputs

| ID | Input | Source | Format | Provided by | Static / adjustable | Req.? | If missing or invalid |
|---|---|---|---|---|---|---|---|
| I1 | Ticker | Analyst form | string, e.g. "MSFT" | Analyst | Adjustable | Yes | Unknown → reject with message; financial SIC → refuse as out of scope |
| I2 | Valuation date | Analyst form | date, default today | Analyst | Adjustable | Yes | Future date → reject |
| I3 | Share price | Yahoo chart API (T4) | number, USD | Tool (B4), analyst can override | Adjustable | Yes | Not found → ask the analyst to enter it; ≤ 0 → reject |
| I4 | Growth metric G | Analyst form | enum: revenue, EBIT, FCF, owner earnings | Analyst | Adjustable | No (default revenue) | Base of G ≤ 0 → refuse with message, suggest revenue |
| I5 | Profitability metric P and target margin | Analyst form | enum: EBIT, FCF, OE margin; % (slider) | Analyst | Adjustable | No (default EBIT margin = current) | n/a |
| I6 | Growth path: horizon, fade on/off, high-growth years, CAP years | Analyst form | 5 or 10; bool; int 1–H; int 0–20 | Analyst | Adjustable | No (defaults 10, on, 3, 0) | Out of range → reject |
| I7 | Terminal growth, Rf, ERP, unlevered beta / industry, ratio overrides | Advanced settings | % / industry name | Analyst (defaults by tool) | Adjustable | No | g_T ≥ discount rate → reject ("no finite terminal value"); override recorded as "analyst override" |
| I8 | Fundamentals: revenue, EBIT, pretax, tax, net income, D&A, capex, interest, current assets and liabilities, cash, ST investments, debt components, equity, diluted shares | SEC XBRL `companyfacts` (T1) | JSON facts with concept, period, form, accession, filed date | Tool (B2) | Static | Yes (equity, net income, ST investments optional per mode) | Required line missing → stop naming the item and concepts tried; quarterly data broken → fall back to annual + flag |
| I9 | Company identity: CIK, name, SIC, fiscal-year end | SEC ticker map + submissions (T1) | JSON | Tool (B1) | Static | Yes | Unknown → reject; no SIC → continue + flag |
| I10 | Rf (10-year Treasury) | FRED DGS10 (T3) | CSV | Tool (B4) | Static, override | Yes | Last value before date; unavailable → ask analyst |
| I11 | ERP, industry and unlevered beta | Damodaran ERPbymonth, indname, betas (T2) | XLS/XLSX | Tool (B4), analyst confirms industry (H1) | Static, override | Yes | No industry match → analyst picks from list; < 10 firms → flag |

Sample inputs: SEC companyfacts and submissions JSON for MSFT, AAPL, NVDA, KO, WMT, JPM, CAVA, GOOGL; Damodaran files; FRED and Yahoo snapshots, all saved 2026-12-09 in `reverse_dcf/tests/fixtures/` [PROTO].

### 3.2 Outputs

| ID | Output | Content | Format | Destination | Consumer | Mockup |
|---|---|---|---|---|---|---|
| O1 | Reverse DCF workbook | **Reverse DCF** sheet: inputs (sourced / assumption / override colour-coded), TTM base, ratios, WACC build, 10-year forecast with live formulas, solved growth (constant), EV bridge, value per share, live growth × target-margin Data Table. **Sensitivity**: discount rate × terminal growth. **Sources**: every figure with source, concept, form, accession, filed date, period, URL, retrieved-at; conflicts with both values. **Run log** | .xlsx | `outputs/` → shared drive `ReverseDCF/<ticker>/<date>/` | Analyst | `outputs/ReverseDCF_MSFT_20261209_*.xlsx` [PROTO] |
| O2 | On-screen result | Implied growth years 1–M, historical growth of G, years of historical growth priced in, WACC/Ke, share of value from terminal value, flags, forecast table, both grids | Web page (Streamlit) | Local browser | Analyst | Prototype UI [PROTO] |
| O3 | Run log | Inputs, all source URLs with retrieval timestamps, overrides, tool version, solver iterations and residual, flags | .json | `runs/` | Team / reviewer | — |

**Traceability:** every number carries a source reference (source, XBRL concept or series, form, accession number, filed date, period, URL, retrieved-at). In O1 each input cell sits next to its source, and the Sources sheet lists them all. Derived quarterly values (YTD differencing, Q4 = FY − 9M) show their formula and the facts they come from. O3 records every request, so a rerun can be compared on the same filings.

**Separation:** cell colour and an "origin" column separate three kinds of entry:

- sourced facts (blue);
- tool defaults and analyst overrides (black, labelled "tool default" or "analyst override");
- computed results (formulas).

The workbook contains no interpretive text. The only words next to numbers are neutral flags (e.g. "terminal value > 75% of value", "beta based on < 10 firms"). Interpretation goes in an empty "Analyst notes" field that the tool never fills.

---

## 4 Autonomy level

**System level: 1 Code.** A fixed pipeline of deterministic code steps with one human checkpoint before the model is solved and one after.

**Why not one level lower?** There is no lower level. Every step has one right answer: extracting tagged XBRL facts, averaging ratios, CAPM, bisection, writing formulas. The prototype showed that structured data and plain code cover all eight test companies without any LLM.

**Level per component (above Code):** none in v1.

**Planned for v2, only if the C3 recall test shows a need:**

| Component | Level | Why the level below would not work |
|---|---|---|
| B2b XBRL gap filler | 2 Single LLM call | When a required line has no standard us-gaap tag (e.g. AAPL interest expense, CAVA debt), the value is in a company-specific extension tag or in a filing note. A fixed concept chain cannot map those without hand-coding each company. The LLM proposes a value with a verbatim quote and accession, and the analyst must approve it at H1 before it is used. |

**Human checkpoints:**

| Checkpoint | After block | What the analyst sees | What they can do |
|---|---|---|---|
| H1 | B3 / B4 (before B5 solve) | Company identity, Damodaran industry and beta, 8-quarter and annual data tables, conflicts, current ratios, WACC inputs, price, flags | Confirm or change industry; override price, Rf, ERP, beta, ratios, terminal growth; choose G, P, target margin, growth path, CAP years; reload data; reject (stop) |
| H2 | B6 (workbook) | Solved growth, value per share vs price, grids, Excel model with live formulas | Accept as baseline; edit any input in Excel and recalculate; rerun with other settings; write the interpretation |

---

## 5 Architecture diagram

```mermaid
flowchart LR
    I["I1–I7: analyst inputs"] --> B1["B1 Code: validate ticker, scope"]
    B1 --> B2["B2 Code: fundamentals (quarterly + annual)"]
    subgraph TB["Shared tools / data"]
      T0[("T0 HTTP cache")]
      T1[("T1 SEC XBRL")]
      T2[("T2 Damodaran")]
      T3[("T3 FRED DGS10")]
      T4[("T4 Yahoo price")]
    end
    T1 --> B1
    T1 --> B2
    B2 --> B3["B3 Code: base year, ratios, ROIC"]
    B2 --> B4["B4 Code: CAPM WACC"]
    T2 --> B4
    T3 --> B4
    T4 --> B4
    B3 --> H1[/"H1 Analyst review and settings"/]
    B4 --> H1
    H1 --> B5["B5 Code: reverse-DCF solve, grids, implied years"]
    B5 --> B6["B6 Code: Excel workbook"]
    B5 --> B7["B7 Code: run log"]
    B6 --> H2[/"H2 Analyst: Excel baseline"/]
    H2 --> O1(["O1 workbook"])
    B5 --> O2(["O2 on-screen result"])
    B7 --> O3(["O3 run log"])
    H1 -. "change inputs, rerun" .-> B3
    H2 -. "rerun with other settings" .-> H1
```

*Legend: rectangles = code steps (grey in the TikZ version), cylinders = tools / data, parallelograms = human checkpoints, rounded = outputs. All tools go through T0 (cache, retrieval timestamp).*

**Data flow in words:**

- **B1 → B2:** passes the CIK and fiscal-year end. B2 pulls companyfacts once and builds both the quarterly and the annual layer. If the quarterly layer cannot be built, it falls back to annual and sets a flag.
- **B2 → B3:** passes `Fundamentals` (each value a DataPoint with its source reference).
- **B2 → B4:** passes the latest debt, cash, ST investments, diluted shares and interest.
- **H1 → B5:** passes the analyst's settings (G, P, target margin, path, CAP, overrides). B5 never runs before H1 has seen the data.
- **B5 → B6:** passes the solved growth as a constant. Excel recomputes every other figure from formulas, and the difference cell shows ≈ 0.

---

## 6 Component specifications

### 6.1 Blocks

**B1 — Validate**

| Field | Value |
|---|---|
| Type / level | Code step, 1 Code |
| Purpose | Resolve ticker → company identity and enforce scope |
| Inputs | I1, I2; T1 ticker map and submissions |
| Outputs | `CompanyInfo {ticker, cik, name, sic, sic_description, fiscal_year_end, flags}` |
| Tools / skills used | T0, T1 |
| Expected behaviour (contract) | Unknown ticker, SIC 6000–6799, or no 10-K → `ScopeError` with a readable message; no SIC → continue with a flag; share classes resolved to one CIK |
| Failure behaviour | Stop with message; SEC unreachable → `SourceError` "SEC not reachable, retry" |
| Tested by | T-B1-1, T-B1-2; C5, C6 |

**B2 — Fundamentals**

| Field | Value |
|---|---|
| Type / level | Code step, 1 Code |
| Purpose | Extract quarterly (8Q + TTM) and annual series and the latest balance sheet from companyfacts |
| Inputs | CompanyInfo; companyfacts JSON (I8) |
| Outputs | `Fundamentals {basis, quarters, quarterly[item][period_end], ttm[item], annual[item][fy], latest[item], components, conflicts, notes}`; every value a DataPoint with a SourceRef |
| Tools / skills used | T0, T1 |
| Expected behaviour (contract) | Concept fallback chains documented per item; duration rules for annual (350–380 days) and quarterly (80–100 days) periods; YTD differencing and Q4 = FY − 9M marked "derived" with formula; debt = sum of components with no double counting; restatements → latest filed value used, all values kept in `conflicts`; $mm units |
| Failure behaviour | Required line missing → `MissingDataError(item, tried_concepts, period)`, no output. Quarterly layer incomplete → annual basis + flag "Quarterly data unavailable (reason)". Optional items (equity, ST investments) missing → noted, not a stop |
| Tested by | T-B2-1 … T-B2-4; C1–C4, C6 |

**B3 — Assumptions**

| Field | Value |
|---|---|
| Type / level | Code step, 1 Code |
| Purpose | Base year, current ratios and comparison metrics for the model |
| Inputs | Fundamentals; analyst settings G, P, target margin, path, terminal growth, overrides |
| Outputs | `Assumptions {basis, base_period_end, base_revenue, base_metric, ebit_margin, tax_rate, da_pct, capex_pct, nwc_pct, fcf_margin, oe_margin, target_margin, horizon, high_growth_years, cap_years, terminal_growth, hist_cagr_5y, hist_growth_metric, historical_roic, flags}` |
| Tools / skills used | — |
| Expected behaviour (contract) | Quarterly: base = TTM, ratios = ratios of 8-quarter sums, FCF base normalised (8Q FCF margin × TTM revenue). Tax rate outside 0–35% → 25% + flag. Each value labelled "computed", "tool default" or "analyst override" |
| Failure behaviour | EBIT margin ≤ 0 or base of G ≤ 0 → `NegativeEconomicsError` with message; ROIC or historical growth not computable → n/a + flag (never a stop) |
| Tested by | T-B3-1, T-B3-2; C1–C3 |

**B4 — WACC**

| Field | Value |
|---|---|
| Type / level | Code step, 1 Code |
| Purpose | Market values and CAPM discount rate |
| Inputs | Fundamentals.latest, tax rate (B3), price (T4 or override), Rf (T3), ERP and βu (T2), confirmed industry (H1) |
| Outputs | `WaccResult {market_cap, debt, cash, levered_beta, cost_of_equity, kd_pretax, kd_aftertax, weights, wacc, flags}` + `MarketInputs` with sources |
| Tools / skills used | T2, T3, T4 |
| Expected behaviour (contract) | β = βu(1 + (1 − t)D/E); Ke = Rf + β·ERP; Kd = interest / average debt; market-value weights. Flags: Kd outside [Rf − 1pp, Rf + 6pp]; industry with < 10 firms |
| Failure behaviour | Debt > 0 and interest missing → stop (`MissingDataError`); price not found → ask analyst |
| Tested by | T-B4-1; C1, C2, C6 |

**B5 — Solver**

| Field | Value |
|---|---|
| Type / level | Code step, 1 Code |
| Purpose | Solve the growth that equates model value to market value; grids; implied years at historical growth |
| Inputs | Assumptions, WaccResult, diluted shares |
| Outputs | `SolveResult {implied_growth, forecast[t], dcf_ev, market_ev, difference, terminal_value, tv_share, value_per_share, growth_margin_grid, wacc_g_grid, implied_years_at_hist, flags}` |
| Tools / skills used | — |
| Expected behaviour (contract) | Bisection on g ∈ [−50%, 100%], abs(difference) < $0.01mm. Growth path: g for t ≤ M, linear fade to g_T at t = H. Terminal value: McKinsey CV with CAP years (EBIT mode) or Gordon (FCF / OE modes). Value per share at g* = price. Flag TV share > 75% |
| Failure behaviour | No sign change → `SolveError` with message; g_T ≥ discount rate → `SolveError` |
| Tested by | T-B5-1 … T-B5-3; C1, C2, C5 |

**B6 — Excel workbook**

| Field | Value |
|---|---|
| Type / level | Code step, 1 Code |
| Purpose | Write O1 with live formulas that reproduce B5 |
| Inputs | RunResult (all of the above) |
| Outputs | .xlsx: Reverse DCF, Sensitivity, Sources, Run log; defined names (ImpliedGrowth, TargetMargin, WACC, …); live 2D Data Table |
| Tools / skills used | openpyxl |
| Expected behaviour (contract) | Every model input is a visible cell with its source. Recalculated values equal B5 within 0.01%. Difference cell ≈ 0. Workbook contains no verdict words (buy, sell, undervalued, overvalued, target price) |
| Failure behaviour | Write error → stop with message, no partial file |
| Tested by | T-B6-1, T-B6-2; C1 |

**B7 — Run log**

| Field | Value |
|---|---|
| Type / level | Code step, 1 Code |
| Purpose | Write O3 for audit and replay |
| Inputs | RunResult, request log from T0 |
| Outputs | `runs/<ticker>_<date>_<id>.json` |
| Expected behaviour (contract) | Contains all inputs with origin, all URLs with retrieved-at, tool version, solver iterations and residual, flags |
| Failure behaviour | Write error → warning on screen; the workbook is still delivered |
| Tested by | T-B7-1 |

**B2b — XBRL gap filler (v2, not in v1)**

| Field | Value |
|---|---|
| Type / level | LLM step, 2 Single LLM call |
| Purpose | Propose a value for a required line that B2 could not find, with a verbatim quote from the filing |
| Why not the level below | See Section 4 |
| Inputs | Item name, period, tried concepts, company extension tags and the relevant filing note text |
| Outputs | `{item, value, unit, period, quote (≤ 60 words), accession, url}` or `{not_found}` |
| Model and settings | ⟨Claude model⟩, temperature 0, max 1 call per missing item |
| Expected behaviour (contract) | Quote matches the filing verbatim; value within 0.5% of the quoted figure; shown at H1 as "LLM-proposed, needs approval" and never used without approval |
| Failure behaviour | No quote or mismatch → keep the stop rule |
| Tested by | C3 (AAPL interest, CAVA debt) |

### 6.2 Tools

| ID | Tool | Signature (inputs → output) | Implementation / API | Used by | Expected behaviour | Failure behaviour | Exists already? |
|---|---|---|---|---|---|---|---|
| T0 | http_cache | url, ttl, headers, force → {content, url, retrieved_at, from_cache} | requests + on-disk cache | T1–T4 | Respects TTL and min interval; returns retrieval time | Network error → SourceError | New (rewrite of [PROTO]) |
| T1 | sec_xbrl | ticker → CIK; cik → companyfacts, submissions | SEC EDGAR APIs, User-Agent with club contact email, ≤ 10 req/s | B1, B2 | Same JSON as SEC; cached 1 day | 403/429 → retry once, then SourceError | New |
| T2 | damodaran | ticker → industry; industry → (βu, n firms, date); month → ERP | indname.xls, betas.xls, ERPbymonth.xlsx | B4, H1 | Industry list for H1 dropdown; file date recorded | Layout change → SourceError naming the file | New, could be shared with module 3 DCF |
| T3 | fred_rf | date → (DGS10 value, observation date) | FRED `fredgraph.csv`, no key | B4 | Last value on or before date | SourceError → analyst enters Rf | New, shareable |
| T4 | price | ticker, date → (close, trade date, currency) | Yahoo chart API (unofficial) | B4 | Last completed close on or before date; today's bar skipped | Not found → analyst enters price | New, shareable |

### 6.3 Skills

| ID | Skill | What it teaches the LLM | Contents (SKILL.md + resources / scripts) | Used by | Owner | Shared with other tools? |
|---|---|---|---|---|---|---|
| — | None in v1 | — | — | — | — | — |
| S1 (v2) | xbrl-gap-filling | Where to look for a missing line (extension tags, debt and interest notes), how to quote verbatim, when to answer "not found" | SKILL.md + list of common extension patterns + quote-checking script | B2b | ⟨name⟩ | Yes: module 1 (financial data) and module 3 (DCF) |

---

## 7 Expected outputs

**Reference case:** Microsoft (MSFT), valuation date 2026-12-09, all defaults (G = revenue, P = EBIT margin, target = current, H = 10, fade on, M = 3, CAP = 0, g_T = 2.5%), data snapshot of 2026-12-09. Values below are from the prototype [PROTO] and must be confirmed by hand against the filings before they become the golden output.

| Block | Expected output for the reference case | How we would check it |
|---|---|---|
| B1 | CIK 789019, Microsoft Corp, SIC 7372, in scope | Code: compare with SEC submissions |
| B2 | Quarterly basis, last quarter end 2026-09-30; TTM revenue $346,445mm; latest debt $35,481mm; cash + ST investments $64,509mm; FY2026 interest $3,051mm (`InterestExpenseNonoperating`, 10-K filed 2026-07-29) | Code: each figure within 0.5% of the 10-Q/10-K; accession numbers resolve on EDGAR |
| B3 | 8Q ratios: EBIT margin 46.7%, tax 18.9%, D&A 11.4%, capex 32.0%, NWC −10.3% of revenue, FCF margin 14.9%; historical 5-year revenue CAGR 14.6%; historical ROIC 40.3% | Code: recompute from the B2 table in a separate spreadsheet (golden C1) |
| B4 | Rf 5.01% (FRED 2026-12-07), ERP 4.62% (Damodaran Dec 2026), βu 1.248 → β 1.259; Ke 10.82%; Kd 7.31% pre-tax; WACC 10.77%; market cap $3.44tn at $461.51 | Code: formula check; Human: industry choice confirmed |
| B5 | Implied revenue growth 28.2% in years 1–3, fading to 2.5% by year 10; DCF EV = market EV = $3,407,375mm (abs(diff) < $0.01mm); 66.5% of value from terminal value; value per share $461.51; 15.3 years of 14.6% growth priced in | Code: independent recomputation; Excel goal-seek in the golden spreadsheet gives the same g within 0.01 pp |
| B6 | Workbook with 4 sheets; after recalculation in Excel, difference cell ≈ 0 and the Data Table cell at (g*, current margin) ≈ $461.51 | Code: formula evaluator; Human: open in Excel once per release |
| **Whole system (O1)** | One workbook reproducing all numbers above, every input with a source and date, no verdict wording | Code: E2E test C1; Human: analyst review at H2 |

---

## 8 Test plan

### 8.1 Test cases (the evaluation set)

| Case ID | Type | Input | Why it is included | Golden output owner / due |
|---|---|---|---|---|
| C1 | Normal | MSFT, 2026-12-09, defaults; price from Yahoo | Typical use; large-cap with quarterly data, June fiscal year | ⟨name⟩, ⟨date⟩ |
| C2 | Normal | KO, NVDA, WMT with analyst-entered price; MSFT in FCF and OE modes; 5-year horizon without fade | Other industries, fiscal-year ends (Jan, Dec) and metric modes | ⟨name⟩, ⟨date⟩ |
| C3 | Missing data | AAPL (interest expense not tagged), CAVA (no debt tags) | Must stop and name the missing item and concepts tried; never fill | ⟨name⟩, ⟨date⟩ |
| C4 | Conflicting data | MSFT restated figures (same concept and period, different filings); synthetic restatement fixture | Latest filed value used; both values with their filings on the Sources sheet | ⟨name⟩, ⟨date⟩ |
| C5 | Invalid / out of scope | JPM (bank), ZZZZQ (unknown ticker), terminal growth ≥ WACC, loss-making company | Must refuse cleanly with a readable message | ⟨name⟩, ⟨date⟩ |
| C6 | Edge case | GOOGL (two share classes, Damodaran ticker match); a company whose quarterly layer cannot be built (annual fallback); analyst overrides | Must not mix share classes; fallback and overrides visibly labelled | ⟨name⟩, ⟨date⟩ |

### 8.2 Block and integration tests

| Test ID | Block | What is tested | How (method) | Grader | Cases | Pass criterion |
|---|---|---|---|---|---|---|
| T-T0…T4 | T0–T4 | Parsing, date rules, caching, errors | Saved fixtures, mocked HTTP | Code | — | All pass offline |
| T-B1-1 | B1 | Identity and scope | Fixtures for 8 tickers | Code | C1–C6 | Correct CIK/SIC; JPM and ZZZZQ refused |
| T-B2-1 | B2 | Annual extraction | Compare with hand-checked values | Code | C1, C2 | Each figure within 0.5% of filing |
| T-B2-2 | B2 | Quarterly layer: 3-month facts, YTD differencing, Q4 | Hand-built quarter table for MSFT and KO | Code | C1, C2 | Exact match to golden table |
| T-B2-3 | B2 | Missing data stop | AAPL, CAVA | Code | C3 | `MissingDataError` naming item; no output file |
| T-B2-4 | B2 | Conflicts | Synthetic restatement | Code | C4 | Latest filed used; both values kept |
| T-B3-1 | B3 | Ratios, base, normalised FCF | Recompute from B2 output | Code | C1, C2 | Equal to 1e-9 |
| T-B4-1 | B4 | CAPM, relevering, Kd, flags | Hand calculation | Code | C1, C2 | Equal to 1e-9; flags as specified |
| T-B5-1 | B5 | Solver convergence in all 12 G × P modes | 5 companies × 12 modes | Code | C1, C2 | abs(diff) < $0.01mm; value per share = price (60/60) |
| T-B5-2 | B5 | Growth path, McKinsey CV, implied years | Closed-form checks | Code | C1 | Matches formulas in SPEC |
| T-B6-1 | B6 | Formulas reproduce B5 | Formula evaluator on the workbook | Code | C1, C2 | Within 0.01% |
| T-B6-2 | B6 | Excel opens and recalculates, Data Table live | Open in Microsoft Excel | Human | C1 | Difference ≈ 0, Data Table updates |
| T-INT-1 | B2→B3→B5 | Hand-offs | Dataclass schema validation | Code | all | 100% valid |

### 8.3 End-to-end tests

| Test ID | Dimension | What is tested | How | Grader | Pass criterion |
|---|---|---|---|---|---|
| T-E2E-1 | Accuracy & traceability | Every sourced item in O1 against the filing / source | Compare with golden outputs C1–C2 (15–20 items each) | Code + Human sample | Accuracy ≥ 98%; 100% items with source and date |
| T-E2E-2 | Robustness | Missing and conflicting data flagged | C3, C4, C6 | Code | Every gap named; both sides of conflicts shown; no invented values |
| T-E2E-3 | Reproducibility | Same saved inputs → same result | Replay fixtures 3 times; live rerun next day | Code | Replay identical (diff < 1e-12); live rerun differs only through price, Rf and new filings, each shown in the log |
| T-E2E-4 | Usefulness | Analyst time and feedback | Timed session: analyst builds the C1 baseline with the tool vs by hand | Human | Net time saved ≥ 120 min; analyst would use it again |

Accuracy = items confirmed against the source ÷ items checked (proposal eq. 1).

### 8.4 Acceptance criteria (Definition of Done)

- [ ] Accuracy ≥ 98% on C1–C2 (figures within 0.5% of the filing).
- [ ] 100% of model inputs in O1 have a source and date, or are labelled "tool default" or "analyst override".
- [ ] C3 stops naming every missing item; no invented or zero-filled values.
- [ ] C5 cases refused with a readable message; no workbook produced.
- [ ] Replay of saved inputs gives identical results 3 times out of 3.
- [ ] Excel recalculation matches the tool within 0.01% for C1 and C2.
- [ ] Net time saved ≥ 120 min per run in the live test.
- [ ] Documentation lets another member run and test the tool (proposal DoD).
- [ ] Used by Portfolio Team members on a real research task (proposal DoD).

---

## 9 Estimated time saved

| Term | Estimate (min per run) | Basis |
|---|---|---|
| T_manual | 250 [EST] | Section 2 (to be measured) |
| T_tool (running time + setup) | 3 | Data load and solve under a minute in the prototype [PROTO, not timed]; setup and settings ≈ 2–3 min [EST] |
| T_review | 20 [EST] | H1 data check and industry choice; H2 skim of the workbook |
| T_correction | 10 [EST] | Overrides of one-off items, re-run |
| **Net time saved** | **≈ 217 [EST]** | 250 − (3 + 20 + 10) |
| Frequency | ⟨4⟩ runs per month [EST]; 1–3 per pitch | To confirm with the Portfolio Team |
| **Total saved per month / semester** | ≈ 14 h per month; ≈ 87 h per semester [EST] | 217 min × 4 runs; × 6 months |

**Other benefits:**

- **Consistency:** every pitch uses the same model, data definitions and ERP source, so implied growth figures are comparable across companies and members.
- **Onboarding:** new members get a working, sourced model to study instead of building one from scratch.
- **Error removal:** the most error-prone steps (YTD → quarters, debt aggregation, terminal-value discounting) are done by tested code.

---

## 10 Development effort estimate

Hours for the clean v1 rewrite. The prototype reduces risk on B2 and B6 because the data rules and Excel techniques are already known. Compare with actuals at each sprint review.

| Component | Build (h) | Test (h) | Docs (h) | Total likely (h) | Range (low–high) | Owner | Depends on |
|---|---|---|---|---|---|---|---|
| T0 http_cache | 2 | 2 | 0.5 | 4.5 | 3–6 | ⟨name⟩ | — |
| T1 sec_xbrl | 3 | 2 | 0.5 | 5.5 | 4–8 | ⟨name⟩ | T0 |
| T2 damodaran | 4 | 2 | 0.5 | 6.5 | 4–9 | ⟨name⟩ | T0 |
| T3 fred_rf | 1 | 1 | 0.5 | 2.5 | 2–4 | ⟨name⟩ | T0 |
| T4 price | 1.5 | 1 | 0.5 | 3 | 2–5 | ⟨name⟩ | T0 |
| B1 Validate | 2 | 1.5 | 0.5 | 4 | 3–6 | ⟨name⟩ | T1 |
| B2 Fundamentals (annual + quarterly) | 16 | 8 | 2 | 26 | 18–40 | ⟨name⟩ | T1, B1 |
| B3 Assumptions | 6 | 4 | 1 | 11 | 8–16 | ⟨name⟩ | B2 |
| B4 WACC | 3 | 2 | 1 | 6 | 4–9 | ⟨name⟩ | B2, T2–T4 |
| B5 Solver and grids | 8 | 5 | 2 | 15 | 10–22 | ⟨name⟩ | B3, B4 |
| B6 Excel workbook | 12 | 6 | 1.5 | 19.5 | 14–30 | ⟨name⟩ | B5 |
| B7 Run log | 1.5 | 1 | 0.5 | 3 | 2–4 | ⟨name⟩ | B5 |
| H1/H2 UI and pipeline | 11 | 5 | 1.5 | 17.5 | 12–26 | ⟨name⟩ | all blocks |
| Golden test cases (C1–C6) | — | 14 | — | 14 | 10–20 | ⟨name⟩ | Section 2 baseline |
| Integration + end-to-end runs | — | 8 | — | 8 | 6–12 | ⟨name⟩ | all |
| Contingency (25%) | | | | 36.5 | | | |
| **Total** | **71** | **62.5** | **12.5** | **≈ 182** | **≈ 130–260** | | |

S1 / B2b (v2) is not included. Rough estimate: 20–30 h if C3 shows a need.

**Research / learning hours per member:** ⟨name⟩: 6–10 h (DCF mechanics, McKinsey CV, Damodaran data); ⟨name⟩: 6–10 h (SEC XBRL concepts, openpyxl Data Tables).

**Target for first demo (proposal week 4–6):** B1–B5 plus a minimal B6 on MSFT (C1): implied growth with sources, matching the golden spreadsheet.

**Sprint plan for Cycle 3+:**

1. **Sprint 1:** T0–T4, B1, B2 annual layer; golden C1 built by hand.
2. **Sprint 2:** B2 quarterly layer, B3, B4; C3, C5 tests.
3. **Sprint 3:** B5 (all metric modes, grids), B7; first demo on MSFT.
4. **Sprint 4:** B6 Excel with live formulas and Data Table; H1/H2 UI.
5. **Sprint 5:** end-to-end evals C1–C6, reproducibility, live timed test with the Portfolio Team, documentation.
6. **v2 (optional):** B2b + S1 gap filler, only if C3-type stops are frequent in real use.

---

## 11 Dependencies, risks and open questions

| Type | Item | Impact | Mitigation / owner |
|---|---|---|---|
| Dependency | SEC EDGAR APIs need a contact email in the User-Agent | Blocks all data | Club address configured; ⟨name⟩ |
| Dependency | Damodaran files (format changes each January) | Beta and ERP unavailable | Parser tests on saved files; file date in Sources; analyst override |
| Dependency | Yahoo chart API is unofficial | No auto price | Analyst override always available |
| Risk | Non-standard XBRL tags (AAPL interest, CAVA debt) | Tool stops for some companies | Stop rule with clear message (v1); B2b LLM fallback with approval (v2) |
| Risk | Quarterly layer breaks on fiscal-year changes or missing 10-Q tags | Wrong TTM base | Consecutive-quarter check; annual fallback with flag; C6 test |
| Risk | Excel Data Table does not recalculate in LibreOffice / Google Sheets | Grid shows cached values only | Cached values written; note in workbook; Excel is the supported target |
| Risk | Readers take high implied growth as a verdict | Misuse | Neutral wording; TV-share and implied-years shown; no verdict words (tested) |
| Risk | Single-industry beta for multi-segment companies (AMZN, GOOGL) | Wrong discount rate | Industry confirmed at H1; segment-weighted beta as a later option |
| Open question | Stock-based compensation: deduct as a cost in FCFF or not? | Large for tech (MSFT, GOOGL) | Decide with Portfolio Team before Sprint 3 |
| Open question | Owner earnings ≈ net income (maintenance capex = D&A) overstates cash flow for capex-heavy companies | OE mode may be misleading | Keep the label visible; decide whether to add a maintenance-capex input |
| Open question | Operating leases excluded from debt | EV slightly understated for lease-heavy retailers | Decide default; possible toggle |
| Open question | Foreign filers (20-F, IFRS) in a later version? | Scope | Portfolio Team decision |
| Open question | Real run frequency and who owns golden outputs | Time-saved estimate | Portfolio Team |

**Overall uncertainty: Medium.** The prototype proved the data sources, the math (60/60 metric-mode runs balance) and the live Excel model on real companies. The remaining uncertainty is XBRL coverage beyond the eight test companies, the open modelling questions above, and the time savings, which are not yet measured.

---

## 12 Review and sign-off

| Reviewer | Role | Date | Decision / comments |
|---|---|---|---|
| ⟨name⟩ | Another team | | |
| ⟨name⟩ | Project lead | | Approved / Changes needed |
