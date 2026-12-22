# Feasibility spike — data sources for Reverse DCF

Date: 2026-12-09 · Time spent: ~1 h · Status: SEC part blocked (see 1)

## Summary

| Source | What we need from it | Result |
|---|---|---|
| SEC EDGAR (XBRL API) | Financials, shares, SIC code | **Blocked**: HTTP 403 without a contact email in the User-Agent header. Needs a team contact address, then re-test |
| Damodaran `indname.xls` | Company → industry | **Works.** 48,157 companies worldwide, 5,982 US; updated 2026-01-08 |
| Damodaran `betas.xls` | Unlevered industry beta | **Works.** 96 US industries; updated 2026-01-05; every industry in the mapping has a beta |
| Damodaran `ERPbymonth.xlsx` | Equity risk premium | **Works**, monthly up to 2026-12-01, but the file holds two different ERP series (see 3) |
| FRED `DGS10` | 10-year Treasury yield | **Works** without an API key via the `fredgraph.csv` endpoint; latest 2026-12-07: 5.01% |
| Yahoo Finance chart API | Share price on valuation date | **Works** (MSFT close 2026-12-09: $461.51), with close and adjusted close. Unofficial API: may break or require cookies; keep analyst override |

## 1 SEC EDGAR

`https://www.sec.gov/files/company_tickers.json` returned 403 ("Request Rate Threshold Exceeded") with a generic User-Agent. SEC's fair-access policy requires `User-Agent: <name> <contact email>`. **Action:** agree a team/club contact email, then re-test: ticker→CIK lookup, `companyfacts` coverage of revenue, EBIT, tax, D&A, capex, NWC items, debt, cash, interest, diluted shares for MSFT, AAPL, KO, NVDA, CAVA (recent IPO); rate limit 10 req/s.

## 2 Damodaran industry beta

Lookup works by ticker (the part after `Exchange:` in `indname.xls`, filtered to Country = United States):

| Ticker | Damodaran industry | Firms | Unlevered beta (cash-corrected) |
|---|---|---|---|
| MSFT | Software (System & Application) | 309 | 1.25 |
| AAPL | Computers/Peripherals | 36 | 1.32 |
| NVDA | Semiconductor | 66 | 1.50 |
| AMZN | Retail (General) | 23 | 0.78 |
| GOOGL | Software (Entertainment) | 77 | 1.02 |
| KO | Beverage (Soft) | 27 | 0.58 |
| TSLA | Auto & Truck | 33 | 1.31 |
| CAVA | Restaurant/Dining | 64 | 0.78 |
| RDDT | Software (Entertainment) | 77 | 1.02 |
| JPM | Bank (Money Center) | 15 | 0.44 → out of scope (financial) |
| ASML, ARM | not in US list | — | foreign filers |

Findings:

- **Analyst confirmation of the industry is needed.** AMZN maps to "Retail (General)" (beta 0.78) although AWS drives much of its value; GOOGL maps to "Software (Entertainment)". A single-industry beta is wrong for multi-segment companies → keep the H# checkpoint; segment-weighted beta in v2.
- **10 US tickers are ambiguous** (same symbol on two exchanges) → match on `Exchange:Ticker`, ask if still ambiguous.
- **9 industries have < 10 firms** (e.g. Reinsurance 1, Rubber & Tires 3, Oil/Gas Integrated 4, Railroads 4, Cable TV 9) → flag "beta based on few firms".
- **Foreign filers** (ASML, ARM) are not in the US beta file. Damodaran publishes Europe / Global beta files; decide in scope whether v1 covers 20-F filers at all.
- `betas.xls` has a "marginal vs effective tax rate" switch (set to marginal, 25%) that affects the unlevered beta column; record which one we use.

## 3 Equity risk premium

`ERPbymonth.xlsx`, row 2026-12-01:

- Sheet "Historical ERP", column "ERP (T12m with sustainable payout)": **4.62%**
- Sheet "Last 12 months", column "ERP": **3.97%**

The two series differ by ~0.65 pp, which changes WACC by ~0.7 pp at β ≈ 1.1. **Open question for the team:** which series is the standard (Damodaran's headline monthly number is usually the trailing-12-month cash yield with sustainable payout — confirm on his site before choosing).

## 4 Risk-free rate (FRED)

`https://fred.stlouisfed.org/graph/fredgraph.csv?id=DGS10&cosd=<date>` → CSV `date,value`, no key needed. Last values: 2026-12-01 5.06%, 12-04 5.01%, 12-07 5.01%. Missing days (holidays) → use last available value before the valuation date. Note: Damodaran's file shows a T-bond rate of 4.96% on 2026-12-01 (different source/time of day); use FRED for consistency.

## 5 Share price (Yahoo)

`https://query1.finance.yahoo.com/v8/finance/chart/<TICKER>?range=1mo&interval=1d` works with a browser-like User-Agent; returns daily close and adjusted close, currency in `meta`. Plan: tool pre-fills the close on the valuation date (unadjusted close, matched with diluted shares from the latest filing), analyst can override, source and date written to the run log. Risk: unofficial, no SLA, terms of use restrict commercial use → acceptable for an internal club tool, keep the override.

## Decisions / next steps

1. Get a contact email for the SEC User-Agent and finish the SEC test (blocks Cycle 3 data work).
2. Choose the ERP series (3).
3. Scope: US 10-K filers only in v1? (2, foreign filers)
4. Keep analyst confirmation of the industry as a human checkpoint (2).
