# Reverse DCF v1 — build spec (single source of truth for all components)

Read `../AGENTS.md` first. Component IDs below are used everywhere: module docstrings, tests (`test_B2_*.py`), log entries, Excel Sources sheet.

## Question
What revenue growth for the next 3 years, fading linearly to terminal growth by year 10, does today's share price imply?

## Scope (v1)
- US companies filing 10-K, reporting in USD. Non-financial: SIC 6000–6799 → `ScopeError`.
- Out of scope (refuse with message): foreign filers (20-F/40-F only), financials, unknown ticker, companies with negative average EBIT or negative base-year FCFF (`NegativeEconomicsError`), terminal g ≥ WACC.
- Never outputs: target price, over/undervalued verdict, buy/sell, thesis.

## Data rules (decided by the user — do not change)
- **Missing required line → stop** with `MissingDataError(item, tried_concepts, fiscal_year)`. No zero-fill, no manual entry, no other sources (LLM fallback is v2).
  - Exception — **sums of components**: debt = LongTermDebtNoncurrent + LongTermDebtCurrent + CommercialPaper + ShortTermBorrowings (+ fallbacks, see B2). If at least one debt component is reported for that date, missing components = 0 and are listed as "not reported → 0" in Sources. If none is reported → stop. Short-term investments are optional (missing = 0, noted).
- **Conflicting values** (same concept, same period, different values in different filings — restatements): use the value from the most recently *filed* filing; keep all values in `Fundamentals.conflicts` and show both in Excel Sources.
- Every number carries a `SourceRef` (source, concept/series, form, accession, filed, period end, url, retrieved_at).

## Inputs
| ID | Input | Source | Default | Adjustable |
|---|---|---|---|---|
| I1 | Ticker | analyst | — | yes |
| I2 | Valuation date | analyst | today | yes |
| I3 | Share price | T4 Yahoo close on/just before I2 | — | analyst override |
| I4 | Averaging window | analyst | 3 years (3 or 5) | yes |
| I5 | Terminal growth | analyst | 2.5% | yes; check g < WACC, warn if g > Rf |
| I6 | Industry (Damodaran) | T2 lookup | from indname | analyst confirms/changes (H1) |
| I7 | Fundamentals | T1 SEC XBRL | — | no |
| I8 | Rf, ERP, unlevered beta | T3 FRED DGS10, T2 Damodaran | — | analyst override (marked "analyst override") |

## Components
| ID | Module | Level | Purpose |
|---|---|---|---|
| T0 | `rdcf/sources/cache.py` | 1 Code | HTTP GET with on-disk cache (`.cache/`), TTL, force refresh, returns bytes + retrieved_at + url |
| T1 | `rdcf/sources/sec.py` | 1 Code | ticker→CIK map, companyfacts JSON, submissions JSON. User-Agent from config. ≤ 10 req/s |
| T2 | `rdcf/sources/damodaran.py` | 1 Code | industry lookup by ticker, unlevered beta (cash-corrected) by industry, ERP for month |
| T3 | `rdcf/sources/fred.py` | 1 Code | DGS10 value on/just before a date |
| T4 | `rdcf/sources/yahoo.py` | 1 Code | daily close on/just before a date |
| B1 | `rdcf/blocks/validate.py` | 1 Code | resolve ticker → `CompanyInfo`; scope checks |
| B2 | `rdcf/blocks/fundamentals.py` | 1 Code | extract annual series + latest balance sheet from companyfacts → `Fundamentals` |
| B3 | `rdcf/blocks/assumptions.py` | 1 Code | averages and checks → `Assumptions` |
| B4 | `rdcf/blocks/wacc.py` | 1 Code | CAPM WACC → `WaccResult` |
| B5 | `rdcf/blocks/solver.py` | 1 Code | DCF, bisection solve for g, sensitivity grids → `SolveResult` |
| B6 | `rdcf/blocks/excel.py` | 1 Code | Excel workbook with live formulas |
| B7 | `rdcf/blocks/runlog.py` | 1 Code | JSON run log in `runs/` |
| H1 | Streamlit app | Human | analyst reviews company, industry, data, inputs before solving; can change I2–I6, I8 |
| — | `rdcf/pipeline.py`, `app.py` | 1 Code | orchestration, UI |

System level: **1 Code**. No LLM in v1 (deterministic math and structured data; every step has one right answer).

## B2 extraction rules (companyfacts)
- Annual flow items: facts with `form` in {10-K, 10-K/A}, duration 350–380 days (`end − start`), keyed by **period end date** (not the `fy` field, which is the filing's fiscal year). Fiscal year label = year of period end (fiscal years ending in Jan–Mar can be labelled by the end year; keep the end date in the SourceRef).
- Balance-sheet (instant) items at each fiscal year end: facts with no `start`, `end` == FY end date.
- Latest balance sheet (for debt, cash, ST investments at valuation): instant facts from the most recently filed 10-K or 10-Q.
- Shares: `WeightedAverageNumberOfDilutedSharesOutstanding`, duration fact from the most recently filed 10-K or 10-Q (quarterly value if latest is 10-Q). Missing → stop.
- Concept fallback chains (try in order, first concept that has the needed period wins; record which):
  - revenue: Revenues, RevenueFromContractWithCustomerExcludingAssessedTax, SalesRevenueNet, RevenueFromContractWithCustomerIncludingAssessedTax
  - ebit: OperatingIncomeLoss
  - pretax: IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest, IncomeLossFromContinuingOperationsBeforeIncomeTaxesMinorityInterestAndIncomeLossFromEquityMethodInvestments
  - tax: IncomeTaxExpenseBenefit
  - da: DepreciationDepletionAndAmortization, DepreciationAmortizationAndAccretionNet, DepreciationAndAmortization, DepreciationAmortizationAndOther, Depreciation (+ research more if a test company fails)
  - capex: PaymentsToAcquirePropertyPlantAndEquipment, PaymentsToAcquireProductiveAssets
  - current_assets: AssetsCurrent; current_liabilities: LiabilitiesCurrent
  - cash: CashAndCashEquivalentsAtCarryingValue, CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents
  - st_investments (optional): ShortTermInvestments, MarketableSecuritiesCurrent, AvailableForSaleSecuritiesDebtSecuritiesCurrent
  - debt components: LongTermDebtNoncurrent (or LongTermDebt as total if Noncurrent absent — then do not add LongTermDebtCurrent), LongTermDebtCurrent, DebtCurrent, CommercialPaper, ShortTermBorrowings, LongTermDebtAndCapitalLeaseObligations… (B2 owner: research tags on the 5 test companies and document the final chain in the module docstring; never double count)
  - interest: InterestExpense, InterestExpenseNonoperating, InterestExpenseDebt (NOT InterestPaidNet — that is cash paid; if only that exists → stop)
- NWC (each FY end) = (current_assets − cash − st_investments) − (current_liabilities − current debt components [LongTermDebtCurrent/DebtCurrent, CommercialPaper, ShortTermBorrowings]).
- Need N+1 fiscal years of revenue (N = averaging window) plus revenue 5 years before base year (for historical CAGR; if missing → historical CAGR shown as "n/a", not a stop — it is comparison only).

## B3 assumptions (averages over the last N fiscal years, N = 3 default)
- ebit_margin = mean(EBIT_y / Revenue_y)
- tax_rate = mean(tax_y / pretax_y); if result < 0 or > 0.35 → use 0.25, flag "tax rate out of range, 25% used".
- da_pct = mean(DA_y / Rev_y); capex_pct = mean(Capex_y / Rev_y); nwc_pct = mean(NWC_y / Rev_y)
- base revenue = Revenue of the latest fiscal year.
- Refuse (`NegativeEconomicsError`) if ebit_margin ≤ 0 or base-year FCFF (formula below at g = 0) ≤ 0.
- hist_cagr_5y = (Rev_base / Rev_base−5)^(1/5) − 1, or None.
- Any analyst override replaces the computed value and is recorded with origin "analyst override".

## B4 WACC
- Market cap E = price × diluted shares. Debt D = latest balance-sheet debt (sum rule above). Cash = cash + st_investments (latest).
- Levered beta = βu × (1 + (1 − tax_rate) × D/E), βu = Damodaran "Unlevered beta corrected for cash" for the confirmed industry.
- Ke = Rf + β × ERP. Kd pre-tax = interest (latest FY) / average(debt at latest FY end, debt at prior FY end). Kd after-tax = Kd × (1 − tax_rate).
  - If D = 0 → Kd not needed, wd = 0. If D > 0 and interest missing → stop (MissingDataError, user decision).
  - Flag if Kd pre-tax < Rf − 1pp or > Rf + 6pp ("check cost of debt").
- WACC = Ke × E/(D+E) + Kd_after × D/(D+E).
- Flag if beta industry has < 10 firms.

## B5 model (Excel B6 must reproduce exactly with live formulas)
For t = 1..H (H = 10; user decision: 10 years with fade):
- Growth path: g_t = g for t ≤ M (M = 3 high-growth years, config.HIGH_GROWTH_YEARS);
  for M < t ≤ H: g_t = g − (g − g_T) × (t − M) / (H − M)  (linear fade, reaches g_T in year H).
  The solver solves for g (the year 1–3 rate). If H ≤ M there is no fade (constant g).
- Rev_t = Rev_{t−1} × (1 + g_t), Rev_0 = base revenue
- EBIT_t = Rev_t × ebit_margin; NOPAT_t = EBIT_t × (1 − tax_rate)
- DA_t = Rev_t × da_pct; Capex_t = Rev_t × capex_pct; ΔNWC_t = (Rev_t − Rev_{t−1}) × nwc_pct
- FCFF_t = NOPAT_t + DA_t − Capex_t − ΔNWC_t
- DF_t = 1 / (1 + WACC)^t (end-of-year)
- Terminal value (user decision, replaces the analyst terminal-ROIC field): McKinsey continuing value with a
  competitive advantage period (Koller et al., *Valuation*):
  NOPAT_{H+1} = NOPAT_H × (1 + g_T)
  CV = NOPAT_{H+1} / WACC + K × NOPAT_{H+1} × N × (ROIC − WACC) / (WACC × (1 + WACC)),  K = g_T / ROIC
  N = Assumptions.cap_years (0–20, analyst slider, default 0), ROIC = Assumptions.historical_roic.
  N = 0 or ROIC n/a → CV = NOPAT_{H+1} / WACC (identical to the previous default). ROIC ≤ 0 → treat as n/a.
  PV_TV = CV × DF_H. Keep the check g_T < WACC.
- Historical ROIC (B3; needs annual equity, debt, cash, st_investments from B2): for each FY y in the averaging window
  IC_y = equity_y + debt_y − cash_y − st_investments_y (FY end); NOPAT_y = EBIT_y × (1 − tax_rate used by the model);
  ROIC_y = NOPAT_y / ((IC_{y−1} + IC_y) / 2); historical ROIC = mean. Equity missing in any needed year or average
  IC ≤ 0 → None + flag "Historical ROIC n/a (reason)" — never a stop.
- Implied years at historical growth (B5, Mauboussin): with g = hist_cagr_5y fixed and the same terminal rule after the
  growth period, find the horizon n (continuous) with DCF EV(n) = market EV: evaluate integer n = 0..60
  (n = 0: EV = CV from NOPAT_0 × (1 + g_T), no explicit years), take the first crossing and interpolate linearly
  between n−1 and n. Notes: hist n/a → None "historical growth n/a"; EV(0) ≥ market EV → 0 "price covered without
  growth"; no crossing by 60 → None "> 60 years".
- DCF EV = Σ FCFF_t × DF_t + PV_TV
- Market EV = E + D − Cash
- Solve g such that DCF EV = Market EV: bisection on [−0.5, 1.0], tolerance |diff| < 0.01 ($mm) or 200 iterations; if no sign change → `SolveError` with message.
- Outputs: implied g, forecast table, TV share = PV_TV / DCF EV (flag if > 75%), hist CAGR, gap.
- Grids: implied g for WACC ∈ {base −2pp … +2pp, step 1pp} × g_T ∈ {1.5, 2.0, 2.5, 3.0, 3.5%} (cells where g_T ≥ WACC → None); implied g for H ∈ {5, 7, 10, 15} (same rule: M = 3 years at g, then linear fade to g_T by year H) with TV share and final-year revenue.

## Units
$mm for money (convert XBRL USD by /1e6), shares in mm, rates as decimals.

## Metric modes, target margin and growth path settings (user decisions 2026-12-09, supersede the B5 model where they differ)

Analyst choices (all optional; defaults reproduce the previous model exactly):
- **Growth metric G** ∈ {revenue (default), ebit, fcf, oe}: the line that grows at the solved g along the growth path.
- **Profit metric P** ∈ {ebit_margin (default), fcf_margin, oe_margin}: which margin is modelled; it also fixes the flow valued.
- **Target margin m\*** for P: P's margin moves linearly from the current margin m0 to m\* over years 1..M and stays at m\*
  afterwards: m_t = m0 + (m\* − m0) × min(t, M)/M. Default m\* = m0 (constant margin).
- **Growth path**: horizon H ∈ {5, 10} (default 10); fade on/off (default on); M = high-growth years (default 3, 1 ≤ M ≤ H).
  Fade off → M = H (constant g). Path rule unchanged: g_t = g for t ≤ M, then linear to g_T at t = H.

Current margins (B3, mean over the averaging window, each year y):
- ebit_margin_y = EBIT_y / Rev_y (existing)
- fcf_margin_y = FCFF_y / Rev_y, FCFF_y = EBIT_y × (1 − tax used) + DA_y − Capex_y − (NWC_y − NWC_{y−1})
- oe_margin_y = NetIncome_y / Rev_y. Owner earnings ≈ net income (maintenance capex assumed = D&A, stated in output).
  Net income from SEC (`NetIncomeLoss`, then `ProfitLoss`); B2 extracts it optionally; missing when P = oe_margin or
  G = oe → MissingDataError (stop rule).

Base value of G (latest FY): revenue_0, EBIT_0, FCFF_0 (formula above), NetIncome_0. If G ≠ revenue and base ≤ 0 →
NegativeEconomicsError("base <metric> ≤ 0: growth in % is undefined — choose Revenue as the growth metric").

Revenue path:
- G = revenue: Rev_t = Rev_{t−1} × (1 + g_t).
- G = X ≠ revenue: X_t = X_{t−1} × (1 + g_t), X_0 = base; Rev_t = X_t / mX_t, where mX_t = the P path if X is P's metric
  (ebit↔ebit_margin, fcf↔fcf_margin, oe↔oe_margin), else X's current margin held constant.

Flow valued, discounting, comparison and terminal value by P:
| P | Flow_t | Rate | Compared with | Terminal at H |
|---|---|---|---|---|
| ebit_margin | FCFF_t = Rev_t·m_t·(1−tax) + Rev_t·da − Rev_t·capex − (Rev_t − Rev_{t−1})·nwc | WACC | market EV | McKinsey CV on NOPAT_{H+1} = Rev_H·m_H·(1−tax)·(1+g_T) (CAP slider active) |
| fcf_margin | FCFF_t = Rev_t·f_t | WACC | market EV | Gordon: Flow_H·(1+g_T)/(WACC − g_T); CAP forced 0 + flag if set |
| oe_margin | OE_t = Rev_t·o_t (equity flow) | Ke | market cap | Gordon: OE_H·(1+g_T)/(Ke − g_T); CAP forced 0 + flag if set |
Solve g so that value = market value (EV or market cap). Value per share = (EV − debt + cash)/shares or equity/shares.

Historical growth of G: revenue → 5y CAGR (existing); ebit / fcf / oe → CAGR over the averaging window
(first to last FY; None if either end ≤ 0). Implied years at historical growth: same mode, constant margins, constant
historical growth of G for n years (existing rule).

Grids:
- Growth × target margin (replaces the horizon grid): rows g = g\* + {−9, −6, −3, 0, +3, +6, +9} pp; columns
  m\* = m0 + k·step, k = −3..3, step = max(0.5 pp, |m0|/8 rounded to 0.5 pp), drop columns with m\* ≤ 0 for ebit/oe;
  cell = DCF value per share at (g, m\*) with all other settings unchanged; None if invalid.
- Discount-rate × g_T grid: as before, on WACC (EBIT/FCF modes) or Ke (OE mode).
Excel: the growth × target-margin grid is a live Excel Data Table whose row/column input cells are the ImpliedGrowth
and TargetMargin input cells (both constants); the discount-rate grid stays as values.

## Quarterly basis (user decision 2026-12-09: base = TTM, all ratios over the last 8 quarters)

B2 builds a quarterly layer from 10-Q/10-K XBRL facts (all quarters must be consecutive fiscal quarters):
- Flow items (revenue, ebit, pretax, tax, net_income, da, capex, interest): 3-month values where reported (10-Q, duration
  80–100 days); otherwise derived from year-to-date facts by differencing (6M − 3M, 9M − 6M) and Q4 = FY (10-K) − 9M YTD.
  Cash-flow items (da, capex) are usually YTD-only in 10-Qs → differencing is the normal path.
- Instant items (current assets/liabilities, cash, st investments, debt components, equity) at each quarter end.
- NWC per quarter end as in the annual rule.
- Fundamentals.quarterly[item][period_end] = DataPoint (derived ones: source "derived", formula in description, the
  YTD components in Fundamentals.components). Fundamentals.ttm[item] = sum of the last 4 quarters (flows).
- Need the last 9 quarter ends of balance data (8 quarters + 1 for ΔNWC) and 8 quarters of flows.
- If any required quarterly value cannot be built (missing tag in a 10-Q, YTD pieces inconsistent, gaps) → Fundamentals.basis
  = "annual" (existing 3-year annual logic, unchanged) and a note/flag "Quarterly data unavailable (<reason>): 3-year annual
  data used". Otherwise basis = "quarterly".

B3 on quarterly basis:
- Base = TTM (last 4 quarters): base revenue = TTM revenue, base EBIT / net income / FCFF = TTM values; base date = last quarter end.
- Ratios = ratios of 8-quarter SUMS (robust to seasonality and sign changes), not means of quarterly ratios:
  ebit_margin = ΣEBIT/ΣRev; tax = ΣTax/ΣPretax (same clamp rule); da = ΣDA/ΣRev; capex = ΣCapex/ΣRev;
  nwc_pct = mean(NWC at the 8 quarter ends) / (ΣRev/2); fcf_margin = ΣFCFF/ΣRev with quarterly FCFF_q =
  EBIT_q(1−t) + DA_q − Capex_q − (NWC_q − NWC_{q−1}); oe_margin = ΣNI/ΣRev.
- Base value of growth metric G ≠ revenue: revenue: TTM; ebit/oe: TTM actual; **fcf: normalized = fcf_margin(8Q) × TTM revenue**
  (TTM actual FCFF shown alongside for reference).
- Historical revenue growth (5y CAGR) and historical ROIC stay on annual 10-K data (comparison metrics, need long history).
  Historical growth of EBIT/FCF/OE: annual window as before.
- Assumptions.basis ("quarterly"|"annual") and Assumptions.base_period_end (YYYY-MM-DD); forecast year t is labelled by
  base_period_end + t years (UI/Excel show "Year t (to MMM YYYY)").
Balance-sheet inputs for EV (debt, cash, shares) are unchanged (latest 10-Q/10-K).
