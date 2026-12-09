"""B2 — Fundamentals extraction from SEC companyfacts (XBRL).

Purpose: turn the SEC companyfacts JSON into annual series (last N+1 fiscal years), the
latest balance sheet and a quarterly layer (8 fiscal quarters + TTM), every number with a SourceRef. Level: 1 Code (deterministic parsing,
one right answer; no LLM). Inputs: companyfacts dict (T1), CompanyInfo (B1). Output:
models.Fundamentals. Failure: models.MissingDataError(item, tried_concepts, fiscal_year)
whenever a required line is missing — no zero-fill, no other sources (SPEC "Data rules").
Tested by tests/test_B2_fundamentals.py and tests/test_B2_quarterly.py. The quarterly layer never stops
the run: if it cannot be built, Fundamentals.basis = "annual" with a note.

Public API
----------
extract(facts, company, averaging_years=3, facts_url="", retrieved_at="") -> Fundamentals

Period rules (SPEC "B2 extraction rules")
----------------------------------------
* Annual flows: us-gaap facts with form in {10-K, 10-K/A}, duration (end - start) 350–380
  days, keyed by period END date.
* Instants at fiscal-year ends: facts without `start`, `end` == FY end, form in {10-K, 10-K/A}.
* Fiscal years: distinct end dates of annual revenue facts (any revenue concept), newest
  first, keeping only ends >= 300 days apart; the N+1 newest are used (N = averaging_years).
  Label = calendar year of the end date, except an end date on Jan 1–7 is labelled with the
  previous year (52/53-week years that spill a few days into January; avoids two FYs with the
  same label). The end date itself is always in the SourceRef.
* Latest balance sheet: the most recently *filed* 10-K or 10-Q (by `filed`, original forms
  only) defines the balance-sheet date D = latest instant end date inside that filing.
  Debt / cash / st_investments are instants at D from forms {10-K, 10-K/A, 10-Q, 10-Q/A}.
* Diluted shares: WeightedAverageNumberOfDilutedSharesOutstanding, duration ending at D:
  if the latest filing is a 10-Q the 3-month value (80–100 days), if a 10-K the annual value.
* revenue_5y_ago: annual revenue whose end is within ±21 days of (latest FY end − 5 years);
  None (with a note) if absent — not a stop.
* Units: USD → $mm (/1e6); shares → mm (/1e6). Only unit "USD" / "shares" is read.

Concept fallback chains (first concept that has the needed period wins, per period)
-----------------------------------------------------------------------------------
revenue : Revenues, RevenueFromContractWithCustomerExcludingAssessedTax, SalesRevenueNet,
          RevenueFromContractWithCustomerIncludingAssessedTax
ebit    : OperatingIncomeLoss
pretax  : IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest,
          IncomeLossFromContinuingOperationsBeforeIncomeTaxesMinorityInterestAndIncomeLossFromEquityMethodInvestments
tax     : IncomeTaxExpenseBenefit
da      : DepreciationDepletionAndAmortization, DepreciationAmortizationAndAccretionNet,
          DepreciationAndAmortization, DepreciationAmortizationAndOther (total D&A concepts).
          If none is reported for the period (user decision 2026-12-09): D&A = Depreciation +
          AmortizationOfIntangibleAssets (both annual duration facts for the same period). The
          sum is a DataPoint with source="derived" (formula in description); both components with
          their SEC SourceRefs are in Fundamentals.components["da_FY{year}"]. Depreciation present
          but AmortizationOfIntangibleAssets absent -> Depreciation alone, amortization component =
          0 and SourceRef.note "amortization not reported -> 0". No Depreciation either -> stop.
          (MSFT tags its cash-flow D&A line with a company-specific concept that is not in
          companyfacts: MSFT FY2026 D&A = 34,300 + 4,700 = 39,000. WMT uses
          DepreciationAmortizationAndAccretionNet.)
capex   : PaymentsToAcquirePropertyPlantAndEquipment, PaymentsToAcquireProductiveAssets (NVDA)
current_assets: AssetsCurrent; current_liabilities: LiabilitiesCurrent
cash    : CashAndCashEquivalentsAtCarryingValue, CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents
st_investments (optional, missing -> 0 noted): ShortTermInvestments, MarketableSecuritiesCurrent,
          AvailableForSaleSecuritiesDebtSecuritiesCurrent, OtherShortTermInvestments (KO's
          "Short-term investments" line; checked: KO cash 10,270 + 3,602 = tagged
          CashCashEquivalentsAndShortTermInvestments 13,872 at 2025-12-31),
          AvailableForSaleSecuritiesDebtMaturitiesWithinOneYearFairValue (last; user decision
          2026-12-09: NVDA stopped tagging MarketableSecuritiesCurrent during FY2026; this is the
          current (<1 year) portion of AFS debt securities: NVDA 41,000 at 2026-07-26 (latest)
          and 20,427 at the FY2026 end 2026-01-25 (NWC); FY2023–25 still MarketableSecuritiesCurrent.
          AvailableForSaleSecuritiesDebtSecurities is NOT used — it includes the 1–5 year portion.)
interest: InterestExpense, InterestExpenseNonoperating, InterestExpenseDebt.
          MSFT and NVDA switched from InterestExpense to InterestExpenseNonoperating after FY2024
          (identical values in the overlap years FY2023/FY2024); WMT reports only
          InterestExpenseDebt (debt interest; finance-lease interest is a separate concept and
          WMT debt below also excludes finance leases, so the pair is consistent).
          Cash-paid concepts (InterestPaid, InterestPaidNet) are never used.
          Interest is required only for the latest FY (all B4 uses; user decision 2026-12-09),
          checked after debt, so a company with no debt at all stops on "debt". Earlier years are
          extracted when reported, otherwise left out of annual["interest"] (note, no stop).
          AAPL has no interest-expense concept after FY2023 -> MissingDataError('interest', FY2026).
diluted shares: WeightedAverageNumberOfDilutedSharesOutstanding
equity (optional, for historical ROIC in B3/B5): StockholdersEquity,
          StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest — instant at each
          FY end, forms {10-K, 10-K/A}, same restatement/conflict rules. Never a stop: a year with no
          equity concept is left out of annual["equity"] (key absent if no year) and a note
          "equity FY{y} not reported (historical ROIC will be n/a)" is added.
net_income (optional, for the owner-earnings mode in B3/B5; SPEC "Metric modes"): NetIncomeLoss,
          then ProfitLoss — annual duration facts (350–380 days, forms {10-K, 10-K/A}), same
          restatement/conflict rules. Never a stop here: a year with neither concept is left out of
          annual["net_income"] (key absent if no year) and a note
          "net income FY{y} not reported (owner-earnings mode will be n/a)" is added. B3 stops with
          MissingDataError("net income", ...) only if the analyst selects an owner-earnings metric.

Annual cash / st_investments: annual["cash"] and annual["st_investments"] (each FY end) are the
very same DataPoints used in the NWC of that year (st_investments missing -> zero point noted
"not reported -> 0"), exposed for the historical ROIC invested capital.

Debt (sum of components, never double counting) — evaluated per date
--------------------------------------------------------------------
Group A  long-term debt, noncurrent: LongTermDebtNoncurrent, LongTermDebtAndCapitalLeaseObligations
         (KO switched to the latter in FY2024; it is the noncurrent line incl. finance leases).
Group A' only if no group-A concept is reported: long-term debt INCLUDING current maturities:
         LongTermDebt, LongTermDebtAndCapitalLeaseObligationsIncludingCurrentMaturities.
         When A' is used, group B is skipped (current portion already inside A').
Group B  current portion: LongTermDebtCurrent, LongTermDebtAndCapitalLeaseObligationsCurrent,
         DebtCurrent. DebtCurrent is last because by US-GAAP definition it is total current
         debt (current LTD + short-term borrowings + CP); if B resolves to DebtCurrent, group C
         is skipped. (NVDA reports both LongTermDebtCurrent and DebtCurrent with equal values;
         LongTermDebtCurrent wins.)
Group C  short-term borrowings: ShortTermBorrowings, NotesAndLoansPayableCurrent; if neither,
         CommercialPaper + OtherShortTermBorrowings (each optional). ShortTermBorrowings is the
         US-GAAP parent of CommercialPaper: KO 2022 ShortTermBorrowings 2,373 = CommercialPaper
         2,146 + OtherShortTermBorrowings 227, so CP is never added on top of ShortTermBorrowings.
         (MSFT tags its "Short-term debt" line as CommercialPaper; AAPL reports CP separately.)
If at least one concept of A/A'/B/C is reported at the date, every group that resolved to
nothing is a DataPoint 0 with note "not reported -> 0"; if none is reported -> MissingDataError.
Cross-check (note only, not a stop): when A+B is used and LongTermDebt is also reported at the
date, a difference > 1% is added to Fundamentals.notes (MSFT/AAPL/NVDA/WMT agree exactly).
Leases: finance/operating lease liabilities are not added (SPEC lists debt components only);
KO's chosen concepts include finance leases because that is how KO tags its debt lines.

NWC (each FY end) = (current_assets − cash − st_investments) − (current_liabilities − current
debt components [group B or DebtCurrent, group C]).

Restatements / conflicts
------------------------
Same concept + same period (same end; same annual duration window or instant) reported with
different values in different eligible filings: the value from the most recently filed filing is
used (ties: larger accession number) and a models.Conflict lists one DataPoint per other distinct
value (its latest filing). Identical values in several filings are not conflicts. Example: AAPL
FY2019 diluted shares 4,648.9 (pre-split) vs 18,595.7 (restated).

Quarterly layer (SPEC "Quarterly basis"; tests/test_B2_quarterly.py)
--------------------------------------------------------------------
Built after the annual layer, which stays complete and unchanged (historical growth, ROIC, fallback).
* Fiscal years = (start, end) of the 10-K annual revenue periods; the fiscal year in progress starts the day
  after the latest FY end. Interior quarter ends of a FY = end dates of 10-Q revenue facts (3-month or YTD)
  inside it; position n (Q1..Q4) = order inside the FY; the facts' `fp` (Q1/Q2/Q3) must agree with n, else
  misalignment -> annual fallback. The last 9 quarter ends are used (8 flow quarters + 1 balance date for the
  first ΔNWC); the last one must be the latest filing's period end D, and consecutive ends must be 80–100 days
  apart (52/53-week quarters included).
* Flows (revenue, ebit, pretax, tax, da, capex required; net_income, interest optional): per quarter and per
  concept of the annual chain (first concept that can build the value wins): reported 3-month fact (80–100
  days, forms 10-Q/10-K and amendments); else YTD(FY start..q) − YTD(FY start..previous quarter end), Q4 =
  10-K FY − 9M YTD. Derived values: source "derived", formula + accessions in the description, both YTD
  facts in Fundamentals.components["<item>_Q<quarter end>"] (e.g. "capex_Q2026-03-31"). When both a 3-month
  fact and the YTD pair exist they must agree (tolerance below) — else "YTD pieces inconsistent" -> fallback.
  D&A: total-D&A chain per quarter, else Depreciation + AmortizationOfIntangibleAssets ("da_Q<end>"); if
  amortization cannot be built for every quarter that needs it, it is 0 (noted) in all of them, so the window
  has one definition (GOOGL: no FY amortization fact in the 10-K, as in the annual layer).
* Instants at the 9 quarter ends (forms 10-K/10-Q + amendments): current assets/liabilities, cash,
  st_investments (missing -> 0 noted), debt (same component rules, "debt_Q<end>"), equity (optional), and
  NWC by the annual formula ("nwc_Q<end>").
* Consistency: for every complete FY inside the 8 quarters the 4 quarters of each flow must sum to the 10-K
  annual value within max(0.5 %, 1 $mm, the company's rounding unit) — MSFT discloses amortization in $0.1bn
  steps, so a one-unit difference is rounding, not inconsistency.
* Fundamentals.ttm[item] = sum of the last 4 quarters (flows), source "derived".
* Any required value not buildable, misaligned or inconsistent -> basis "annual", quarterly/ttm/quarters
  empty, no quarterly notes/conflicts kept, and the note "Quarterly data unavailable (<reason>): N-year
  annual data used". Otherwise basis "quarterly". Fixtures: MSFT, NVDA, KO, WMT, GOOGL all reach "quarterly".

Provenance
----------
Every XBRL DataPoint: SourceRef(source="SEC XBRL", concept="us-gaap:X", form, accession, filed,
period_start/end, url=facts_url, retrieved_at). The human filing-index link
https://www.sec.gov/Archives/edgar/data/{cik}/{accession without dashes}/ is appended to
SourceRef.description (url keeps the machine source = companyfacts URL). Sums (debt, nwc) are
DataPoints with source="derived"; their components are in Fundamentals.components
("debt_latest", "debt_FY2026", "nwc_FY2026", "da_FY2026" when D&A is Depreciation + Amortization).
"""
from __future__ import annotations

from datetime import date, timedelta
from typing import Optional

from rdcf import models

COMPONENT_ID = "B2"

ANNUAL_FORMS = {"10-K", "10-K/A"}
LATEST_FORMS = {"10-K", "10-K/A", "10-Q", "10-Q/A"}
LATEST_ORIGINAL_FORMS = {"10-K", "10-Q"}
ANNUAL_DAYS = (350, 380)
QUARTER_DAYS = (80, 100)
MIN_FY_SPACING_DAYS = 300
FIVE_Y_TOLERANCE_DAYS = 21
DEBT_CROSSCHECK_TOL = 0.01

CHAINS: dict[str, list[str]] = {
    "revenue": [
        "Revenues",
        "RevenueFromContractWithCustomerExcludingAssessedTax",
        "SalesRevenueNet",
        "RevenueFromContractWithCustomerIncludingAssessedTax",
    ],
    "ebit": ["OperatingIncomeLoss"],
    "pretax": [
        "IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest",
        "IncomeLossFromContinuingOperationsBeforeIncomeTaxesMinorityInterestAndIncomeLossFromEquityMethodInvestments",
    ],
    "tax": ["IncomeTaxExpenseBenefit"],
    "da": [
        "DepreciationDepletionAndAmortization",
        "DepreciationAmortizationAndAccretionNet",
        "DepreciationAndAmortization",
        "DepreciationAmortizationAndOther",
    ],
    "capex": ["PaymentsToAcquirePropertyPlantAndEquipment", "PaymentsToAcquireProductiveAssets"],
    "interest": ["InterestExpense", "InterestExpenseNonoperating", "InterestExpenseDebt"],
    "current_assets": ["AssetsCurrent"],
    "current_liabilities": ["LiabilitiesCurrent"],
    "cash": [
        "CashAndCashEquivalentsAtCarryingValue",
        "CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents",
    ],
    "st_investments": [
        "ShortTermInvestments",
        "MarketableSecuritiesCurrent",
        "AvailableForSaleSecuritiesDebtSecuritiesCurrent",
        "OtherShortTermInvestments",
        "AvailableForSaleSecuritiesDebtMaturitiesWithinOneYearFairValue",
    ],
    "diluted_shares": ["WeightedAverageNumberOfDilutedSharesOutstanding"],
    "equity": [
        "StockholdersEquity",
        "StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest",
    ],
    "net_income": ["NetIncomeLoss", "ProfitLoss"],
}
FLOW_ITEMS = ["revenue", "ebit", "pretax", "tax", "da", "capex", "interest"]

DEBT_NONCURRENT = ["LongTermDebtNoncurrent", "LongTermDebtAndCapitalLeaseObligations"]
DEBT_TOTAL_LT = ["LongTermDebt", "LongTermDebtAndCapitalLeaseObligationsIncludingCurrentMaturities"]
DEBT_CURRENT = ["LongTermDebtCurrent", "LongTermDebtAndCapitalLeaseObligationsCurrent", "DebtCurrent"]
DEBT_ST_TOTAL = ["ShortTermBorrowings", "NotesAndLoansPayableCurrent"]
DEBT_ST_PARTS = ["CommercialPaper", "OtherShortTermBorrowings"]
ALL_DEBT_CONCEPTS = DEBT_NONCURRENT + DEBT_TOTAL_LT + DEBT_CURRENT + DEBT_ST_TOTAL + DEBT_ST_PARTS
NOT_REPORTED = "not reported -> 0"
DA_PARTS = ["Depreciation", "AmortizationOfIntangibleAssets"]
AMORT_NOT_REPORTED = "amortization not reported -> 0"
Q_FORMS = {"10-Q", "10-Q/A", "10-K", "10-K/A"}
Q_BALANCE = 9                 # quarter ends of balance data: 8 flow quarters + 1 for the first ΔNWC
Q_TOL = 0.005                 # 0.5 % consistency tolerance (quarters vs FY, 3-month vs YTD difference)
Q_ABS_TOL = 1.0               # $mm floor of the tolerance (rounding of small lines)
Q_REQUIRED_FLOWS = ["revenue", "ebit", "pretax", "tax", "da", "capex"]
Q_OPTIONAL_FLOWS = ["net_income", "interest"]
QUARTERLY_UNAVAILABLE = "Quarterly data unavailable"


def _d(s: str) -> date:
    return date.fromisoformat(s)


def _duration(f: dict) -> Optional[int]:
    if not f.get("start"):
        return None
    return (_d(f["end"]) - _d(f["start"])).days


def _fy_label(end: str) -> int:
    e = _d(end)
    if e.month == 1 and e.day <= 7:
        return e.year - 1
    return e.year


class _Ctx:
    """Holds the facts index and accumulates conflicts / notes."""

    def __init__(self, facts: dict, company: models.CompanyInfo, facts_url: str, retrieved_at: str):
        self.gaap: dict = (facts.get("facts") or {}).get("us-gaap") or {}
        self.cik = company.cik or facts.get("cik") or 0
        self.facts_url = facts_url
        self.retrieved_at = retrieved_at
        self.conflicts: list[models.Conflict] = []
        self._conflict_keys: set = set()
        self.notes: list[str] = []

    # ---------- raw access ----------
    def facts_of(self, concept: str) -> tuple[list[dict], str]:
        units = (self.gaap.get(concept) or {}).get("units") or {}
        for unit in ("USD", "shares"):
            if unit in units:
                return units[unit], unit
        return [], ""

    # ---------- DataPoint construction ----------
    def filing_index(self, accn: str) -> str:
        return f"https://www.sec.gov/Archives/edgar/data/{int(self.cik)}/{accn.replace('-', '')}/"

    def datapoint(self, name: str, concept: str, unit: str, f: dict, fy: Optional[int], note: str = "") -> models.DataPoint:
        value = f["val"] / 1e6
        unit_out = "mm shares" if unit == "shares" else "$mm"
        period = f"{f['start']}..{f['end']}" if f.get("start") else f"at {f['end']}"
        desc = (f"us-gaap:{concept}, {f.get('form', '')} filed {f.get('filed', '')}, period {period}; "
                f"filing index: {self.filing_index(f.get('accn', ''))}")
        src = models.SourceRef(
            source="SEC XBRL", description=desc, url=self.facts_url, retrieved_at=self.retrieved_at,
            concept=f"us-gaap:{concept}", form=f.get("form", ""), accession=f.get("accn", ""),
            filed=f.get("filed", ""), period_end=f["end"], period_start=f.get("start", "") or "", note=note,
        )
        return models.DataPoint(name=name, value=value, unit=unit_out, source=src, fiscal_year=fy)

    def zero_point(self, name: str, concepts: list[str], end: str, fy: Optional[int],
                   note: str = NOT_REPORTED) -> models.DataPoint:
        src = models.SourceRef(
            source="SEC XBRL", description=f"{' / '.join('us-gaap:' + c for c in concepts)} not reported at {end}",
            url=self.facts_url, retrieved_at=self.retrieved_at,
            concept="|".join("us-gaap:" + c for c in concepts), period_end=end, note=note,
        )
        return models.DataPoint(name=name, value=0.0, unit="$mm", source=src, fiscal_year=fy)

    # ---------- selection with restatement handling ----------
    def select(self, name: str, concept: str, end: str, forms: set, kind: str,
               fy: Optional[int], record: bool = True, start: Optional[str] = None) -> Optional[models.DataPoint]:
        """kind: 'annual' (350-380 d), 'instant', 'quarter' (80-100 d), 'period' (exact `start`..`end`)."""
        L, unit = self.facts_of(concept)
        cands = []
        for f in L:
            if f.get("end") != end or f.get("form") not in forms or "val" not in f:
                continue
            dur = _duration(f)
            if kind == "period":
                if f.get("start") != start:
                    continue
            elif kind == "instant":
                if dur is not None:
                    continue
            else:
                lo, hi = ANNUAL_DAYS if kind == "annual" else QUARTER_DAYS
                if dur is None or not (lo <= dur <= hi):
                    continue
            cands.append(f)
        if not cands:
            return None
        cands.sort(key=lambda f: (f.get("filed", ""), f.get("accn", "")), reverse=True)
        used = cands[0]
        others_by_val: dict = {}
        for f in cands[1:]:
            if f["val"] != used["val"] and f["val"] not in others_by_val:
                others_by_val[f["val"]] = f  # first seen = latest filing with that value
        note = ""
        if others_by_val:
            note = "restated; other values: " + "; ".join(
                f"{v / 1e6:g} ({f.get('form')} filed {f.get('filed')})" for v, f in others_by_val.items())
        dp = self.datapoint(name, concept, unit, used, fy, note)
        if others_by_val and record:
            key = (name, concept, end, kind, start)
            if key not in self._conflict_keys:
                self._conflict_keys.add(key)
                others = [self.datapoint(name, concept, unit, f, fy, "superseded by later filing")
                          for f in others_by_val.values()]
                self.conflicts.append(models.Conflict(name=name, fiscal_year=fy, period_end=end, used=dp, others=others))
        return dp

    def chain(self, name: str, concepts: list[str], end: str, forms: set, kind: str,
              fy: Optional[int], record: bool = True) -> Optional[models.DataPoint]:
        for c in concepts:
            dp = self.select(name, c, end, forms, kind, fy, record)
            if dp is not None:
                return dp
        return None

    def require(self, name: str, concepts: list[str], end: str, forms: set, kind: str,
                fy: Optional[int]) -> models.DataPoint:
        dp = self.chain(name, concepts, end, forms, kind, fy)
        if dp is None:
            raise models.MissingDataError(name, ["us-gaap:" + c for c in concepts], fy,
                                          f"Period end {end} ({COMPONENT_ID}).")
        return dp

    # ---------- discovery ----------
    def annual_ends(self, concepts: list[str]) -> list[str]:
        ends = set()
        for c in concepts:
            L, _ = self.facts_of(c)
            for f in L:
                if f.get("form") in ANNUAL_FORMS:
                    dur = _duration(f)
                    if dur is not None and ANNUAL_DAYS[0] <= dur <= ANNUAL_DAYS[1]:
                        ends.add(f["end"])
        return sorted(ends, reverse=True)

    def latest_filing(self) -> tuple[str, str, str]:
        """(accession, form, balance-sheet date) of the most recently filed 10-K / 10-Q."""
        best = None
        for concept in self.gaap.values():
            for L in (concept.get("units") or {}).values():
                for f in L:
                    if f.get("form") in LATEST_ORIGINAL_FORMS:
                        k = (f.get("filed", ""), f.get("accn", ""))
                        if best is None or k > best[0]:
                            best = (k, f.get("form"))
        if best is None:
            raise models.MissingDataError("latest balance sheet", ["any 10-K / 10-Q filing"], None,
                                          f"No 10-K or 10-Q facts in companyfacts ({COMPONENT_ID}).")
        accn, form = best[0][1], best[1]
        d = ""
        for concept in self.gaap.values():
            for L in (concept.get("units") or {}).values():
                for f in L:
                    if f.get("accn") == accn and not f.get("start") and f.get("end", "") > d:
                        d = f["end"]
        if not d:
            raise models.MissingDataError("latest balance sheet", ["instant facts in " + accn], None,
                                          f"Latest filing has no balance-sheet facts ({COMPONENT_ID}).")
        return accn, form, d


def _debt_at(ctx: _Ctx, end: str, forms: set, fy: Optional[int], label: str) -> tuple[models.DataPoint, list[models.DataPoint], list[models.DataPoint]]:
    """Returns (debt total, all components incl. zero placeholders, current-debt components)."""
    comps: list[models.DataPoint] = []
    current: list[models.DataPoint] = []
    reported = False
    st_included_in_current = False
    b = None

    a = ctx.chain("debt_noncurrent", DEBT_NONCURRENT, end, forms, "instant", fy)
    if a is not None:
        comps.append(a)
        reported = True
        b = ctx.chain("debt_current", DEBT_CURRENT, end, forms, "instant", fy)
        if b is not None:
            reported = True
            comps.append(b)
            current.append(b)
            st_included_in_current = b.source.concept == "us-gaap:DebtCurrent"
        else:
            z = ctx.zero_point("debt_current", DEBT_CURRENT, end, fy)
            comps.append(z)
            current.append(z)
    else:
        at = ctx.chain("debt_longterm_incl_current", DEBT_TOTAL_LT, end, forms, "instant", fy)
        if at is not None:
            reported = True
            comps.append(at)
        else:
            # No long-term line at all: try current portion alone (e.g. only DebtCurrent reported).
            b = ctx.chain("debt_current", DEBT_CURRENT, end, forms, "instant", fy)
            if b is not None:
                reported = True
                comps.append(b)
                current.append(b)
                st_included_in_current = b.source.concept == "us-gaap:DebtCurrent"
            else:
                comps.append(ctx.zero_point("debt_longterm", DEBT_NONCURRENT + DEBT_TOTAL_LT, end, fy))
                z = ctx.zero_point("debt_current", DEBT_CURRENT, end, fy)
                comps.append(z)
                current.append(z)

    if not st_included_in_current:
        c = ctx.chain("debt_short_term_borrowings", DEBT_ST_TOTAL, end, forms, "instant", fy)
        if c is not None:
            reported = True
            comps.append(c)
            current.append(c)
        else:
            parts = []
            for concept in DEBT_ST_PARTS:
                p = ctx.select("debt_" + _snake(concept), concept, end, forms, "instant", fy)
                if p is not None:
                    reported = True
                    parts.append(p)
            if parts:
                comps.extend(parts)
                current.extend(parts)
                missing = [c for c in DEBT_ST_PARTS if f"us-gaap:{c}" not in {p.source.concept for p in parts}]
                for m in missing:
                    z = ctx.zero_point("debt_" + _snake(m), [m], end, fy)
                    comps.append(z)
                    current.append(z)
            else:
                z = ctx.zero_point("debt_short_term_borrowings", DEBT_ST_TOTAL + DEBT_ST_PARTS, end, fy)
                comps.append(z)
                current.append(z)

    if not reported:
        raise models.MissingDataError("debt", ["us-gaap:" + c for c in ALL_DEBT_CONCEPTS], fy,
                                      f"No debt component reported at {end} ({COMPONENT_ID}).")

    total = sum(c.value for c in comps)
    zeros = [c.source.concept for c in comps if c.source.note == NOT_REPORTED]
    if zeros:
        ctx.notes.append(f"{label}: {', '.join(zeros)} {NOT_REPORTED}")

    # cross-check against a reported LongTermDebt total (note only)
    if a is not None and (b is None or not st_included_in_current):
        lt_total = ctx.chain("debt_crosscheck", DEBT_TOTAL_LT, end, forms, "instant", fy, record=False)
        lt_sum = a.value + (b.value if b is not None else 0.0)
        if lt_total is not None and lt_total.value > 0 and abs(lt_sum - lt_total.value) / lt_total.value > DEBT_CROSSCHECK_TOL:
            ctx.notes.append(f"{label}: check debt — noncurrent + current = {lt_sum:,.0f} vs "
                             f"{lt_total.source.concept} {lt_total.value:,.0f} ($mm)")

    desc = "debt = " + " + ".join(f"{c.source.concept} ({c.value:,.0f})" for c in comps)
    src = models.SourceRef(source="derived", description=f"{desc}; components in Fundamentals.components",
                           url=ctx.facts_url, retrieved_at=ctx.retrieved_at, concept="sum of debt components",
                           period_end=end, note=("; ".join(z + " " + NOT_REPORTED for z in zeros)))
    return models.DataPoint(name="debt", value=total, unit="$mm", source=src, fiscal_year=fy), comps, current


def _da_at(ctx: _Ctx, end: str, fy: int) -> tuple[models.DataPoint, Optional[list[models.DataPoint]]]:
    """D&A for the FY ending `end`: a total-D&A concept, else Depreciation + AmortizationOfIntangibleAssets.

    Returns (da DataPoint, components or None when a total concept was used)."""
    total = ctx.chain("da", CHAINS["da"], end, ANNUAL_FORMS, "annual", fy)
    if total is not None:
        return total, None
    dep = ctx.select("da_depreciation", "Depreciation", end, ANNUAL_FORMS, "annual", fy)
    if dep is None:
        raise models.MissingDataError("da", ["us-gaap:" + c for c in CHAINS["da"] + DA_PARTS], fy,
                                      f"Period end {end}: no total D&A concept and no Depreciation ({COMPONENT_ID}).")
    amort = ctx.select("da_amortization", "AmortizationOfIntangibleAssets", end, ANNUAL_FORMS, "annual", fy)
    note = ""
    if amort is None:
        amort = ctx.zero_point("da_amortization", ["AmortizationOfIntangibleAssets"], end, fy, AMORT_NOT_REPORTED)
        note = AMORT_NOT_REPORTED
        ctx.notes.append(f"da FY{fy}: {AMORT_NOT_REPORTED} (D&A = Depreciation only)")
    desc = (f"D&A = us-gaap:Depreciation ({dep.value:,.0f}) + us-gaap:AmortizationOfIntangibleAssets "
            f"({amort.value:,.0f}); no total D&A concept ({', '.join(CHAINS['da'])}) reported for this period; "
            f"components in Fundamentals.components")
    src = models.SourceRef(source="derived", description=desc, url=ctx.facts_url, retrieved_at=ctx.retrieved_at,
                           concept="Depreciation + AmortizationOfIntangibleAssets", period_end=end,
                           period_start=dep.source.period_start, note=note)
    return models.DataPoint(name="da", value=dep.value + amort.value, unit="$mm", source=src, fiscal_year=fy), [dep, amort]


def _snake(concept: str) -> str:
    out = ""
    for ch in concept:
        out += ("_" + ch.lower()) if ch.isupper() and out else ch.lower()
    return out


# ======================================================================================
# Quarterly layer (SPEC "Quarterly basis")
# ======================================================================================
def _rounding_unit(*values: float) -> float:
    """Largest of 1, 10, 100, 1000 $mm that divides every value: the precision the company reports at
    (MSFT discloses amortization in $0.1bn steps, so YTD differences can be off by one unit)."""
    unit = 1.0
    for u in (10.0, 100.0, 1000.0):
        if all(abs(v / u - round(v / u)) < 1e-9 for v in values):
            unit = u
    return unit


def _tol(ref: float, *values: float) -> float:
    return max(Q_TOL * abs(ref), Q_ABS_TOL, _rounding_unit(*values))


class _QuarterlyUnavailable(Exception):
    """Raised inside the quarterly builder; the message is the analyst-facing reason."""


def _fiscal_years(ctx: _Ctx) -> list[tuple[str, str]]:
    """(start, end) of the 10-K annual revenue periods, newest first, ends >= 300 days apart."""
    pairs: dict[str, str] = {}
    for c in CHAINS["revenue"]:
        L, _ = ctx.facts_of(c)
        for f in L:
            if f.get("form") in ANNUAL_FORMS and f.get("start"):
                dur = _duration(f)
                if ANNUAL_DAYS[0] <= dur <= ANNUAL_DAYS[1]:
                    pairs.setdefault(f["end"], f["start"])
    out: list[tuple[str, str]] = []
    for e in sorted(pairs, reverse=True):
        if not out or (_d(out[-1][1]) - _d(e)).days >= MIN_FY_SPACING_DAYS:
            out.append((pairs[e], e))
    return out


def _quarter_calendar(ctx: _Ctx, d: str) -> list[dict]:
    """All fiscal quarters (ascending) of the recent fiscal years, each
    {end, start_fy (FY start S), fy_end (E or None for the FY in progress), n (1..4), prev (previous quarter end
    in the same FY or None), fy (label)}. Interior quarter ends come from 10-Q revenue facts (3-month or YTD)
    inside the FY; the fiscal-quarter position n is cross-checked against the facts' `fp` field."""
    fys = _fiscal_years(ctx)
    if not fys:
        raise _QuarterlyUnavailable("no 10-K annual revenue periods")
    periods = [(s, e) for s, e in fys[:4]]
    latest_end = fys[0][1]
    if d > latest_end:                                   # fiscal year in progress
        periods.insert(0, ((_d(latest_end) + timedelta(days=1)).isoformat(), None))
    rev_facts = []
    for c in CHAINS["revenue"]:
        L, _ = ctx.facts_of(c)
        rev_facts += [f for f in L if f.get("form") in Q_FORMS and f.get("start")]
    quarters: list[dict] = []
    for s, e in sorted(periods, key=lambda p: p[0]):
        fp_at: dict[str, set] = {}
        for f in rev_facts:
            if f["start"] >= s and f["end"] > s and (e is None or f["end"] < e):
                dur = _duration(f)
                if QUARTER_DAYS[0] <= dur <= 300:
                    fp_at.setdefault(f["end"], set()).add(f.get("fp"))
        interior = sorted(fp_at)
        if e is None:
            interior = [q for q in interior if q <= d]
        fy = _fy_label(e) if e else _fy_label((_d(s) + timedelta(days=364)).isoformat())
        ends = interior + ([e] if e else [])
        prev = None
        for i, q in enumerate(ends):
            n = i + 1
            fps = {x for x in fp_at.get(q, set()) if x in ("Q1", "Q2", "Q3")}
            if fps and fps != {f"Q{n}"}:
                raise _QuarterlyUnavailable(f"fiscal-quarter misalignment at {q}: position Q{n} in FY{fy}, "
                                            f"10-Q facts say {', '.join(sorted(fps))}")
            quarters.append(dict(end=q, start_fy=s, fy_end=e, n=n, prev=prev, fy=fy))
            prev = q
    return quarters


def _q_flow(ctx: _Ctx, item: str, concepts: list[str], q: dict, components: dict) -> Optional[models.DataPoint]:
    """3-month value of `item` for quarter `q`: reported 3-month fact, else YTD(S..q) − YTD(S..prev)
    (Q4: 10-K FY − 9M YTD). The first concept that can build the value wins. Both paths available and
    disagreeing by > tolerance -> _QuarterlyUnavailable (YTD pieces inconsistent)."""
    end, s, fy = q["end"], q["start_fy"], q["fy"]
    for c in concepts:
        direct = ctx.select(item, c, end, Q_FORMS, "quarter", fy)
        if q["n"] == 1:
            if direct is not None:
                return direct
            continue
        ytd_q = ctx.select(f"{item}_ytd", c, end, Q_FORMS, "period", fy, start=s)
        ytd_p = ctx.select(f"{item}_ytd", c, q["prev"], Q_FORMS, "period", fy, start=s)
        if ytd_q is None or ytd_p is None:
            if direct is not None:
                return direct
            continue
        diff = ytd_q.value - ytd_p.value
        if direct is not None:
            if abs(direct.value - diff) > _tol(direct.value, direct.value, ytd_q.value, ytd_p.value):
                raise _QuarterlyUnavailable(
                    f"{item} {end}: YTD pieces inconsistent (3-month {direct.value:,.1f} vs YTD difference "
                    f"{diff:,.1f}, us-gaap:{c})")
            return direct
        label = f"Q{q['n']} FY{fy}"
        kind = "Q4 = FY (10-K) − 9M YTD" if q["fy_end"] == end else f"{label} = YTD − prior YTD"
        desc = (f"{item} {label} ({ytd_p.source.period_end}..{end}): {kind}: us-gaap:{c} "
                f"{s}..{end} ({ytd_q.value:,.1f}, {ytd_q.source.form} {ytd_q.source.accession}) − "
                f"{s}..{q['prev']} ({ytd_p.value:,.1f}, {ytd_p.source.form} {ytd_p.source.accession}); "
                f"components in Fundamentals.components['{item}_Q{end}']")
        src = models.SourceRef(source="derived", description=desc, url=ctx.facts_url, retrieved_at=ctx.retrieved_at,
                               concept=f"us-gaap:{c} (YTD difference)", period_end=end,
                               period_start=(_d(q["prev"]) + timedelta(days=1)).isoformat())
        components[f"{item}_Q{end}"] = [ytd_q, ytd_p]
        return models.DataPoint(name=item, value=diff, unit="$mm", source=src, fiscal_year=fy)
    return None


def _q_da_series(ctx: _Ctx, flows_q: list[dict], components: dict, notes: list[str]
                 ) -> Optional[dict[str, models.DataPoint]]:
    """Quarterly D&A: a total-D&A concept (chain) per quarter, else Depreciation + AmortizationOfIntangibleAssets.
    One amortization definition for the whole 8-quarter window: if AmortizationOfIntangibleAssets cannot be
    built for every quarter that needs the parts, it is 0 (noted) in all of them, i.e. D&A = Depreciation only —
    the same definition the annual layer uses when the 10-K has no amortization fact (GOOGL). Returns None if
    a quarter has neither a total concept nor Depreciation."""
    out: dict[str, models.DataPoint] = {}
    parts: dict[str, tuple] = {}
    for q in flows_q:
        total = _q_flow(ctx, "da", CHAINS["da"], q, components)
        if total is not None:
            out[q["end"]] = total
            continue
        dep = _q_flow(ctx, "da_depreciation", ["Depreciation"], q, components)
        if dep is None:
            return None
        parts[q["end"]] = (q, dep, _q_flow(ctx, "da_amortization", ["AmortizationOfIntangibleAssets"], q, components))
    use_amort = all(a is not None for _, _, a in parts.values())
    if parts and not use_amort:
        missing = [e for e, (_, _, a) in parts.items() if a is None]
        notes.append(f"quarterly da: AmortizationOfIntangibleAssets not buildable for {', '.join(missing)} -> "
                     f"{AMORT_NOT_REPORTED} in all {len(parts)} quarters (D&A = Depreciation only, one definition)")
    for e, (q, dep, amort) in parts.items():
        note = ""
        if not use_amort:
            amort = ctx.zero_point("da_amortization", ["AmortizationOfIntangibleAssets"], e, q["fy"], AMORT_NOT_REPORTED)
            note = AMORT_NOT_REPORTED
        desc = (f"D&A Q{q['n']} FY{q['fy']} = Depreciation ({dep.value:,.1f}) + AmortizationOfIntangibleAssets "
                f"({amort.value:,.1f}); components in Fundamentals.components['da_Q{e}']")
        src = models.SourceRef(source="derived", description=desc, url=ctx.facts_url, retrieved_at=ctx.retrieved_at,
                               concept="Depreciation + AmortizationOfIntangibleAssets", period_end=e,
                               period_start=dep.source.period_start, note=note)
        components[f"da_Q{e}"] = [dep, amort]
        out[e] = models.DataPoint("da", dep.value + amort.value, "$mm", src, q["fy"])
    return out


def _annual_ref(ctx: _Ctx, item: str, end: str, fy: int) -> Optional[float]:
    """10-K annual value of a flow item for the FY consistency check (None if not reported)."""
    if item == "da":
        tot = ctx.chain("da", CHAINS["da"], end, ANNUAL_FORMS, "annual", fy, record=False)
        if tot is not None:
            return tot.value
        parts = [ctx.select("x", c, end, ANNUAL_FORMS, "annual", fy, record=False) for c in DA_PARTS]
        return None if parts[0] is None else parts[0].value + (parts[1].value if parts[1] else 0.0)
    dp = ctx.chain(item, CHAINS[item], end, ANNUAL_FORMS, "annual", fy, record=False)
    return None if dp is None else dp.value


def _build_quarterly(ctx: _Ctx, d: str) -> tuple[list[str], dict, dict, dict, list[str]]:
    """Returns (quarter ends, quarterly, ttm, components, notes) or raises _QuarterlyUnavailable."""
    cal = _quarter_calendar(ctx, d)
    if not cal or cal[-1]["end"] != d:
        raise _QuarterlyUnavailable(f"latest filing period {d} is not the last fiscal quarter found "
                                    f"({cal[-1]['end'] if cal else 'none'})")
    if len(cal) < Q_BALANCE:
        raise _QuarterlyUnavailable(f"need {Q_BALANCE} consecutive quarter ends, found {len(cal)}")
    cal = cal[-Q_BALANCE:]
    for a, b in zip(cal, cal[1:]):
        gap = (_d(b["end"]) - _d(a["end"])).days
        if not (QUARTER_DAYS[0] <= gap <= QUARTER_DAYS[1]):
            raise _QuarterlyUnavailable(f"quarters not consecutive: {a['end']} -> {b['end']} ({gap} days)")
    flows_q = cal[1:]
    quarterly: dict[str, dict[str, models.DataPoint]] = {}
    components: dict[str, list[models.DataPoint]] = {}
    notes: list[str] = []

    for item in Q_REQUIRED_FLOWS + Q_OPTIONAL_FLOWS:
        series: dict[str, models.DataPoint] = {}
        if item == "da":
            da = _q_da_series(ctx, flows_q, components, notes)
            if da is None:
                raise _QuarterlyUnavailable("da: a quarter has neither a total D&A concept nor Depreciation "
                                            "(3-month or YTD)")
            quarterly["da"] = da
            continue
        for q in flows_q:
            dp = _q_flow(ctx, item, CHAINS[item], q, components)
            if dp is None:
                if item in Q_REQUIRED_FLOWS:
                    raise _QuarterlyUnavailable(f"{item} for the quarter ending {q['end']} (Q{q['n']} FY{q['fy']}) "
                                                f"not reported as a 3-month value and not derivable from YTD facts")
                notes.append(f"quarterly {item} {q['end']} not reported -> quarterly {item} omitted (optional)")
                series = {}
                break
            series[q["end"]] = dp
        if series:
            quarterly[item] = series

    # instants at each of the 9 quarter ends
    for k in ("nwc", "cash", "st_investments", "debt", "current_assets", "current_liabilities"):
        quarterly[k] = {}
    equity: dict[str, models.DataPoint] = {}
    for q in cal:
        e, fy = q["end"], q["fy"]
        try:
            debt, debt_comps, current_debt = _debt_at(ctx, e, LATEST_FORMS, fy, f"debt Q{e}")
            ca = ctx.require("current_assets", CHAINS["current_assets"], e, LATEST_FORMS, "instant", fy)
            cl = ctx.require("current_liabilities", CHAINS["current_liabilities"], e, LATEST_FORMS, "instant", fy)
            cash = ctx.require("cash", CHAINS["cash"], e, LATEST_FORMS, "instant", fy)
        except models.MissingDataError as err:
            raise _QuarterlyUnavailable(f"balance sheet at {e}: {err.item} not reported") from None
        sti = ctx.chain("st_investments", CHAINS["st_investments"], e, LATEST_FORMS, "instant", fy)
        if sti is None:
            sti = ctx.zero_point("st_investments", CHAINS["st_investments"], e, fy)
            notes.append(f"nwc Q{e}: st_investments {NOT_REPORTED}")
        cur_debt = sum(c.value for c in current_debt)
        nwc_val = (ca.value - cash.value - sti.value) - (cl.value - cur_debt)
        nwc_src = models.SourceRef(
            source="derived",
            description=(f"NWC at {e} = (AssetsCurrent {ca.value:,.0f} - cash {cash.value:,.0f} - ST investments "
                         f"{sti.value:,.0f}) - (LiabilitiesCurrent {cl.value:,.0f} - current debt {cur_debt:,.0f}); "
                         f"components in Fundamentals.components['nwc_Q{e}']"),
            url=ctx.facts_url, retrieved_at=ctx.retrieved_at, concept="NWC", period_end=e)
        quarterly["nwc"][e] = models.DataPoint("nwc", nwc_val, "$mm", nwc_src, fy)
        quarterly["cash"][e], quarterly["st_investments"][e], quarterly["debt"][e] = cash, sti, debt
        quarterly["current_assets"][e], quarterly["current_liabilities"][e] = ca, cl
        components[f"nwc_Q{e}"] = [ca, cash, sti, cl] + current_debt
        components[f"debt_Q{e}"] = debt_comps
        eq = ctx.chain("equity", CHAINS["equity"], e, LATEST_FORMS, "instant", fy)
        if eq is not None:
            equity[e] = eq
    if len(equity) == len(cal):
        quarterly["equity"] = equity

    # consistency: the 4 quarters of every complete FY in the window sum to the 10-K value
    by_fy: dict[str, list[dict]] = {}
    for q in flows_q:
        if q["fy_end"]:
            by_fy.setdefault(q["fy_end"], []).append(q)
    for e, qs in by_fy.items():
        if len(qs) != 4:
            continue
        fy = qs[0]["fy"]
        for item in Q_REQUIRED_FLOWS + [i for i in Q_OPTIONAL_FLOWS if i in quarterly]:
            ref = _annual_ref(ctx, item, e, fy)
            if ref is None:
                continue
            vals = [quarterly[item][q["end"]].value for q in qs]
            tot = sum(vals)
            if abs(tot - ref) > _tol(ref, ref, *vals):
                raise _QuarterlyUnavailable(f"{item} FY{fy}: 4 quarters sum to {tot:,.1f} but the 10-K reports "
                                            f"{ref:,.1f} (> {Q_TOL:.1%})")

    ttm: dict[str, models.DataPoint] = {}
    last4 = [q["end"] for q in flows_q[-4:]]
    for item in Q_REQUIRED_FLOWS + Q_OPTIONAL_FLOWS:
        if item not in quarterly:
            continue
        vals = [quarterly[item][e] for e in last4]
        src = models.SourceRef(
            source="derived",
            description=f"TTM {item} to {last4[-1]} = " + " + ".join(f"{e} ({v.value:,.1f})" for e, v in zip(last4, vals)),
            url=ctx.facts_url, retrieved_at=ctx.retrieved_at, concept=f"TTM {item}", period_end=last4[-1],
            period_start=vals[0].source.period_start)
        ttm[item] = models.DataPoint(item, sum(v.value for v in vals), "$mm", src, int(last4[-1][:4]))
    return [q["end"] for q in cal], quarterly, ttm, components, notes


def extract(facts: dict, company: models.CompanyInfo, averaging_years: int = 3,
            facts_url: str = "", retrieved_at: str = "") -> models.Fundamentals:
    """Extract N+1 fiscal years of fundamentals and the latest balance sheet (SPEC B2)."""
    if not isinstance(averaging_years, int) or averaging_years < 1:
        raise ValueError(f"averaging_years must be a positive integer, got {averaging_years!r}")
    ctx = _Ctx(facts, company, facts_url, retrieved_at)
    n_years = averaging_years + 1

    # ---------- fiscal years ----------
    ends_all = ctx.annual_ends(CHAINS["revenue"])
    ends: list[str] = []
    for e in ends_all:
        if not ends or (_d(ends[-1]) - _d(e)).days >= MIN_FY_SPACING_DAYS:
            ends.append(e)
    if len(ends) < n_years:
        missing_fy = _fy_label(ends[-1]) - 1 if ends else None
        raise models.MissingDataError(
            "revenue", ["us-gaap:" + c for c in CHAINS["revenue"]], missing_fy,
            f"Need {n_years} fiscal years of annual revenue (10-K), found {len(ends)} ({COMPONENT_ID}).")
    ends = ends[:n_years]
    fy_of = {e: _fy_label(e) for e in ends}

    annual: dict[str, dict[int, models.DataPoint]] = {k: {} for k in FLOW_ITEMS + ["nwc", "debt", "cash", "st_investments"]}
    equity: dict[int, models.DataPoint] = {}
    net_income: dict[int, models.DataPoint] = {}
    components: dict[str, list[models.DataPoint]] = {}

    for e in ends:  # newest first, so an error names the latest missing year
        fy = fy_of[e]
        for item in FLOW_ITEMS:
            if item == "da":
                da, da_comps = _da_at(ctx, e, fy)
                annual["da"][fy] = da
                if da_comps is not None:
                    components[f"da_FY{fy}"] = da_comps
            elif item != "interest":
                annual[item][fy] = ctx.require(item, CHAINS[item], e, ANNUAL_FORMS, "annual", fy)

        # debt before interest: with no debt at all the root cause reported is "debt"
        debt, debt_comps, current_debt = _debt_at(ctx, e, ANNUAL_FORMS, fy, f"debt FY{fy}")
        annual["debt"][fy] = debt
        components[f"debt_FY{fy}"] = debt_comps
        if e == ends[0]:  # interest is required only for the latest FY (all B4 uses)
            annual["interest"][fy] = ctx.require("interest", CHAINS["interest"], e, ANNUAL_FORMS, "annual", fy)
        else:
            it = ctx.chain("interest", CHAINS["interest"], e, ANNUAL_FORMS, "annual", fy)
            if it is not None:
                annual["interest"][fy] = it
            else:
                ctx.notes.append(f"interest FY{fy}: not reported -> omitted (only the latest FY is required)")

        ca = ctx.require("current_assets", CHAINS["current_assets"], e, ANNUAL_FORMS, "instant", fy)
        cl = ctx.require("current_liabilities", CHAINS["current_liabilities"], e, ANNUAL_FORMS, "instant", fy)
        cash = ctx.require("cash", CHAINS["cash"], e, ANNUAL_FORMS, "instant", fy)
        sti = ctx.chain("st_investments", CHAINS["st_investments"], e, ANNUAL_FORMS, "instant", fy)
        if sti is None:
            sti = ctx.zero_point("st_investments", CHAINS["st_investments"], e, fy)
            ctx.notes.append(f"nwc FY{fy}: st_investments {NOT_REPORTED}")
        cur_debt = sum(c.value for c in current_debt)
        nwc_val = (ca.value - cash.value - sti.value) - (cl.value - cur_debt)
        nwc_src = models.SourceRef(
            source="derived",
            description=(f"NWC = (AssetsCurrent {ca.value:,.0f} - cash {cash.value:,.0f} - ST investments "
                         f"{sti.value:,.0f}) - (LiabilitiesCurrent {cl.value:,.0f} - current debt {cur_debt:,.0f})"),
            url=facts_url, retrieved_at=retrieved_at, concept="NWC", period_end=e)
        annual["nwc"][fy] = models.DataPoint("nwc", nwc_val, "$mm", nwc_src, fy)
        components[f"nwc_FY{fy}"] = [ca, cash, sti, cl] + current_debt
        annual["cash"][fy] = cash
        annual["st_investments"][fy] = sti

        eq = ctx.chain("equity", CHAINS["equity"], e, ANNUAL_FORMS, "instant", fy)
        if eq is not None:
            equity[fy] = eq
        else:
            ctx.notes.append(f"equity FY{fy} not reported (historical ROIC will be n/a)")

        ni = ctx.chain("net_income", CHAINS["net_income"], e, ANNUAL_FORMS, "annual", fy)
        if ni is not None:
            net_income[fy] = ni
        else:
            ctx.notes.append(f"net income FY{fy} not reported (owner-earnings mode will be n/a)")

    if equity:
        annual["equity"] = equity
    if net_income:
        annual["net_income"] = net_income
    fiscal_years = sorted(fy_of.values())

    # ---------- revenue 5 years before the latest FY ----------
    latest_end = _d(ends[0])
    target = latest_end.replace(year=latest_end.year - 5) if not (latest_end.month == 2 and latest_end.day == 29) \
        else latest_end - timedelta(days=5 * 365 + 1)
    near = [e for e in ends_all if abs((_d(e) - target).days) <= FIVE_Y_TOLERANCE_DAYS]
    revenue_5y_ago = None
    if near:
        e5 = min(near, key=lambda e: abs((_d(e) - target).days))
        revenue_5y_ago = ctx.chain("revenue", CHAINS["revenue"], e5, ANNUAL_FORMS, "annual", _fy_label(e5))
    if revenue_5y_ago is None:
        ctx.notes.append(f"revenue 5 years before FY{fy_of[ends[0]]} not available -> historical CAGR n/a")

    # ---------- latest balance sheet ----------
    accn, form, d = ctx.latest_filing()
    latest: dict[str, models.DataPoint] = {}
    debt_l, debt_l_comps, _ = _debt_at(ctx, d, LATEST_FORMS, None, f"debt latest ({d})")
    latest["debt"] = debt_l
    components["debt_latest"] = debt_l_comps
    latest["cash"] = ctx.require("cash", CHAINS["cash"], d, LATEST_FORMS, "instant", None)
    sti_l = ctx.chain("st_investments", CHAINS["st_investments"], d, LATEST_FORMS, "instant", None)
    if sti_l is None:
        sti_l = ctx.zero_point("st_investments", CHAINS["st_investments"], d, None)
        ctx.notes.append(f"latest ({d}): st_investments {NOT_REPORTED}")
    latest["st_investments"] = sti_l
    kind = "quarter" if form == "10-Q" else "annual"
    sh = ctx.chain("diluted_shares", CHAINS["diluted_shares"], d, LATEST_FORMS, kind, None)
    if sh is None:
        raise models.MissingDataError(
            "diluted_shares", ["us-gaap:" + c for c in CHAINS["diluted_shares"]], None,
            f"No {'3-month' if kind == 'quarter' else 'annual'} value ending {d} (latest filing {form} {accn}) ({COMPONENT_ID}).")
    latest["diluted_shares"] = sh
    ctx.notes.append(f"latest balance sheet: {form} {accn}, period end {d}")

    # ---------- quarterly layer (SPEC "Quarterly basis"); annual layer above is untouched ----------
    basis, quarters, quarterly, ttm = "annual", [], {}, {}
    n_notes, n_conflicts = len(ctx.notes), len(ctx.conflicts)
    try:
        quarters, quarterly, ttm, q_comps, q_notes = _build_quarterly(ctx, d)
    except _QuarterlyUnavailable as why:
        del ctx.notes[n_notes:]
        del ctx.conflicts[n_conflicts:]
        ctx.notes.append(f"{QUARTERLY_UNAVAILABLE} ({why}): {averaging_years}-year annual data used")
        quarters, quarterly, ttm = [], {}, {}
    else:
        basis = "quarterly"
        components.update(q_comps)
        ctx.notes.extend(q_notes)
        ctx.notes.append(f"quarterly basis: 8 fiscal quarters {quarters[1]}..{quarters[-1]} "
                         f"(+ balance sheet at {quarters[0]}), TTM to {quarters[-1]}")

    return models.Fundamentals(
        company=company, fiscal_years=fiscal_years, annual=annual, latest=latest,
        components=components, revenue_5y_ago=revenue_5y_ago, conflicts=ctx.conflicts, notes=ctx.notes,
        basis=basis, quarters=quarters, quarterly=quarterly, ttm=ttm,
    )
