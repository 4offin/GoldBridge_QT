"""Tests for B2 (rdcf/blocks/fundamentals.py) — offline, on SEC companyfacts fixtures.

Expected outcomes per company (fixtures in tests/fixtures/sec/facts_*.json.gz):
- MSFT  success. Interest: InterestExpense through FY2024, InterestExpenseNonoperating after.
        D&A = Depreciation + AmortizationOfIntangibleAssets (no total D&A concept; MSFT's cash-flow
        D&A line is a custom tag): FY2026 34,300 + 4,700 = 39,000, source "derived".
- AAPL  MissingDataError('interest', FY2026): Apple stopped tagging interest expense after
        FY2023 (InterestExpense last in the FY2023 10-K; no replacement concept in companyfacts;
        cash-paid concepts are never used). Genuine gap; SPEC: D > 0 and interest missing -> stop.
        All other AAPL items extract (FY2026 revenue 478,834, EBIT 158,063, debt 80,111).
- NVDA  success. Interest via InterestExpenseNonoperating for FY2025/26; capex via
        PaymentsToAcquireProductiveAssets; latest st_investments via
        AvailableForSaleSecuritiesDebtMaturitiesWithinOneYearFairValue = 41,000 at 2026-07-26.
- KO    success. Debt via LongTermDebtAndCapitalLeaseObligations(+Current) from FY2024,
        CommercialPaper + OtherShortTermBorrowings (ShortTermBorrowings in FY2022).
- WMT   success. Interest via InterestExpenseDebt; DA via DepreciationAmortizationAndAccretionNet.
- CAVA  MissingDataError('debt'): no debt component reported (SPEC: none reported -> stop).
- JPM   (out of scope financial, B1 refuses it) only must fail with an RdcfError, not crash.
Failure criterion: any other exception type, wrong latest revenue, or a silent zero-fill of a
required line.
"""
from __future__ import annotations

import copy
import gzip
import json
from pathlib import Path

import pytest

from rdcf import models
from rdcf.blocks import fundamentals as b2

FIX = Path(__file__).parent / "fixtures" / "sec"
URL = "https://data.sec.gov/api/xbrl/companyfacts/CIK0000000001.json"
RET = "2026-12-09T00:00:00Z"


def _facts(ticker: str) -> dict:
    with gzip.open(FIX / f"facts_{ticker}.json.gz", "rt") as fh:
        return json.load(fh)


def _company(ticker: str, cik: int) -> models.CompanyInfo:
    return models.CompanyInfo(ticker=ticker, cik=cik, name=ticker, sic="", sic_description="", fiscal_year_end="")


# latest fiscal year, its revenue ($mm, from the fixture 10-K), EBIT, debt, interest
EXPECTED_OK = {
    "MSFT": dict(fy=2026, revenue=331839.0, ebit=155237.0, debt=40294.0, interest=3051.0,
                 interest_concept="us-gaap:InterestExpenseNonoperating"),
    "NVDA": dict(fy=2026, revenue=215938.0, ebit=130387.0, debt=8468.0, interest=259.0,
                 interest_concept="us-gaap:InterestExpenseNonoperating"),
    "KO": dict(fy=2025, revenue=47941.0, ebit=13762.0, debt=45492.0, interest=1654.0,
               interest_concept="us-gaap:InterestExpense"),
    "WMT": dict(fy=2026, revenue=713163.0, ebit=29825.0, debt=44762.0, interest=2318.0,
                interest_concept="us-gaap:InterestExpenseDebt"),
}


@pytest.mark.parametrize("ticker", sorted(EXPECTED_OK))
def test_real_company_success(ticker):
    f = _facts(ticker)
    r = b2.extract(f, _company(ticker, f["cik"]), 3, URL, RET)
    exp = EXPECTED_OK[ticker]
    assert len(r.fiscal_years) == 4 and r.fiscal_years == sorted(r.fiscal_years)
    assert r.fiscal_years[-1] == exp["fy"]
    fy = exp["fy"]
    assert r.annual["revenue"][fy].value == pytest.approx(exp["revenue"])
    assert r.annual["ebit"][fy].value == pytest.approx(exp["ebit"])
    assert r.annual["debt"][fy].value == pytest.approx(exp["debt"])
    assert r.annual["interest"][fy].value == pytest.approx(exp["interest"])
    assert r.annual["interest"][fy].source.concept == exp["interest_concept"]
    for item in ["revenue", "ebit", "pretax", "tax", "da", "capex", "nwc", "debt"]:
        assert set(r.annual[item]) == set(r.fiscal_years), item
    assert fy in r.annual["interest"] and set(r.annual["interest"]) <= set(r.fiscal_years)
    for y in r.fiscal_years:
        assert r.annual["ebit"][y].value < r.annual["revenue"][y].value
        assert r.annual["debt"][y].value >= 0
        assert f"nwc_FY{y}" in r.components and f"debt_FY{y}" in r.components
    assert r.latest["diluted_shares"].value > 0
    assert r.latest["diluted_shares"].unit == "mm shares"
    assert r.latest["debt"].value >= 0 and r.latest["cash"].value > 0
    assert "st_investments" in r.latest
    assert r.revenue_5y_ago is not None
    # provenance on every XBRL DataPoint
    for item in ["revenue", "ebit", "pretax", "tax", "da", "capex", "interest"]:
        for y, dp in r.annual[item].items():
            if item == "da" and dp.source.source == "derived":  # Depreciation + Amortization sum
                assert f"da_FY{y}" in r.components
                assert dp.value == pytest.approx(sum(c.value for c in r.components[f"da_FY{y}"]))
                continue
            s = dp.source
            assert s.source == "SEC XBRL" and s.concept.startswith("us-gaap:")
            assert s.form in ("10-K", "10-K/A") and s.accession and s.filed and s.period_end and s.period_start
            assert s.url == URL and s.retrieved_at == RET
            assert "https://www.sec.gov/Archives/edgar/data/" in s.description
    for c in InterestPaidConcepts:
        assert all(dp.source.concept != c for dp in r.annual["interest"].values())


InterestPaidConcepts = ("us-gaap:InterestPaid", "us-gaap:InterestPaidNet")


def test_msft_debt_components_and_latest_quarter_shares():
    f = _facts("MSFT")
    r = b2.extract(f, _company("MSFT", f["cik"]))
    comps = {c.source.concept: c.value for c in r.components["debt_FY2024"]}
    # FY2024 short-term debt is tagged CommercialPaper; no double count with LongTermDebt total
    assert comps["us-gaap:LongTermDebtNoncurrent"] == pytest.approx(42688.0)
    assert comps["us-gaap:CommercialPaper"] == pytest.approx(6693.0)
    sh = r.latest["diluted_shares"].source
    assert sh.form == "10-Q"
    assert (b2._d(sh.period_end) - b2._d(sh.period_start)).days < 100  # quarterly value


def test_msft_da_is_depreciation_plus_amortization():
    f = _facts("MSFT")
    r = b2.extract(f, _company("MSFT", f["cik"]), 3, URL, RET)
    da = r.annual["da"][2026]
    assert da.value == pytest.approx(34300.0 + 4700.0)
    assert da.source.source == "derived"
    assert "Depreciation" in da.source.description and "AmortizationOfIntangibleAssets" in da.source.description
    comps = {c.source.concept: c for c in r.components["da_FY2026"]}
    assert set(comps) == {"us-gaap:Depreciation", "us-gaap:AmortizationOfIntangibleAssets"}
    assert comps["us-gaap:Depreciation"].value == pytest.approx(34300.0)
    assert comps["us-gaap:AmortizationOfIntangibleAssets"].value == pytest.approx(4700.0)
    for c in comps.values():
        s = c.source
        assert s.source == "SEC XBRL" and s.form in ("10-K", "10-K/A") and s.accession
        assert s.period_start == "2025-07-01" and s.period_end == "2026-06-30"
    assert r.annual["da"][2025].value == pytest.approx(22000.0 + 6000.0)


def test_total_da_concept_has_no_components():
    f = _facts("WMT")
    r = b2.extract(f, _company("WMT", f["cik"]))
    assert r.annual["da"][2026].source.concept == "us-gaap:DepreciationAmortizationAndAccretionNet"
    assert not any(k.startswith("da_FY") for k in r.components)   # annual layer; quarterly YTD keys are "da_Q..."


def test_nvda_st_investments_current_afs_maturities():
    f = _facts("NVDA")
    r = b2.extract(f, _company("NVDA", f["cik"]))
    sti = r.latest["st_investments"]
    assert sti.source.concept == "us-gaap:AvailableForSaleSecuritiesDebtMaturitiesWithinOneYearFairValue"
    assert sti.source.period_end == "2026-07-26"
    assert sti.value == pytest.approx(41000.0)
    # earlier concepts win where present: FY2025 NWC uses MarketableSecuritiesCurrent
    fy25 = {c.source.concept: c.value for c in r.components["nwc_FY2025"]}
    assert fy25["us-gaap:MarketableSecuritiesCurrent"] == pytest.approx(34621.0)
    assert "AvailableForSaleSecuritiesDebtSecurities" not in b2.CHAINS["st_investments"]


def test_ko_short_term_borrowings_not_double_counted():
    f = _facts("KO")
    r = b2.extract(f, _company("KO", f["cik"]))
    fy2022 = {c.source.concept: c.value for c in r.components["debt_FY2022"]}
    # ShortTermBorrowings (2,373) already contains CommercialPaper (2,146): CP must not be added
    assert "us-gaap:CommercialPaper" not in fy2022
    assert r.annual["debt"][2022].value == pytest.approx(36377 + 399 + 2373)
    fy2025 = {c.source.concept: c.value for c in r.components["debt_FY2025"]}
    assert fy2025["us-gaap:LongTermDebtAndCapitalLeaseObligations"] == pytest.approx(42119.0)
    assert r.latest["st_investments"].source.concept == "us-gaap:OtherShortTermInvestments"


def test_aapl_interest_missing_stops():
    f = _facts("AAPL")
    with pytest.raises(models.MissingDataError) as ei:
        b2.extract(f, _company("AAPL", f["cik"]))
    assert ei.value.item == "interest" and ei.value.fiscal_year == 2026
    assert "us-gaap:InterestPaidNet" not in ei.value.tried_concepts


def test_cava_no_debt_stops():
    f = _facts("CAVA")
    with pytest.raises(models.MissingDataError) as ei:
        b2.extract(f, _company("CAVA", f["cik"]))
    assert ei.value.item == "debt"


def test_jpm_does_not_crash():
    f = _facts("JPM")
    try:
        b2.extract(f, _company("JPM", f["cik"]))
    except models.RdcfError:
        pass


def test_averaging_window_5():
    f = _facts("WMT")
    r = b2.extract(f, _company("WMT", f["cik"]), averaging_years=5)
    assert len(r.fiscal_years) == 6 and r.fiscal_years[-1] == 2026


# ---------------------------------------------------------------- synthetic
def _fact(val, end, start=None, form="10-K", filed="2025-02-01", accn="0000000001-25-000001"):
    f = {"end": end, "val": val, "accn": accn, "fy": 2024, "fp": "FY", "form": form, "filed": filed}
    if start:
        f["start"] = start
    return f


YEARS = [("2021-01-01", "2021-12-31"), ("2022-01-01", "2022-12-31"),
         ("2023-01-01", "2023-12-31"), ("2024-01-01", "2024-12-31")]


def _synthetic(debt_concepts=("LongTermDebtNoncurrent", "LongTermDebtCurrent", "CommercialPaper")) -> dict:
    g: dict = {}

    def add(concept, fact, unit="USD"):
        g.setdefault(concept, {"units": {}})["units"].setdefault(unit, []).append(fact)

    for i, (s, e) in enumerate(YEARS):
        k = 1 + i * 0.1
        acc = f"0000000001-{25 + i}-000001"
        filed = f"{2022 + i}-02-15"
        for c, v in [("Revenues", 1000e6), ("OperatingIncomeLoss", 200e6),
                     ("IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest", 190e6),
                     ("IncomeTaxExpenseBenefit", 40e6), ("DepreciationDepletionAndAmortization", 50e6),
                     ("PaymentsToAcquirePropertyPlantAndEquipment", 60e6), ("InterestExpense", 10e6)]:
            add(c, _fact(v * k, e, s, filed=filed, accn=acc))
        for c, v in [("AssetsCurrent", 500e6), ("LiabilitiesCurrent", 300e6),
                     ("CashAndCashEquivalentsAtCarryingValue", 100e6), ("ShortTermInvestments", 50e6)]:
            add(c, _fact(v * k, e, filed=filed, accn=acc))
        for c, v in zip(debt_concepts, [400e6, 30e6, 20e6]):
            add(c, _fact(v, e, filed=filed, accn=acc))
        add("WeightedAverageNumberOfDilutedSharesOutstanding", _fact(100e6, e, s, filed=filed, accn=acc), unit="shares")
    # a quarterly fact (must be ignored for annual flows) and a 10-Q latest balance sheet
    q_acc, q_filed = "0000000001-29-000002", "2025-05-01"
    add("Revenues", _fact(9999e6, "2025-03-31", "2025-01-01", form="10-Q", filed=q_filed, accn=q_acc))
    add("Revenues", _fact(7777e6, "2024-12-31", "2024-10-01", form="10-K", filed="2025-02-15", accn="0000000001-28-000001"))
    add("CashAndCashEquivalentsAtCarryingValue", _fact(120e6, "2025-03-31", form="10-Q", filed=q_filed, accn=q_acc))
    for c, v in zip(debt_concepts, [410e6, 30e6, 25e6]):
        add(c, _fact(v, "2025-03-31", form="10-Q", filed=q_filed, accn=q_acc))
    add("WeightedAverageNumberOfDilutedSharesOutstanding",
        _fact(98e6, "2025-03-31", "2025-01-01", form="10-Q", filed=q_filed, accn=q_acc), unit="shares")
    return {"cik": 1, "entityName": "Synthetic", "facts": {"us-gaap": g}}


def _co():
    return _company("SYN", 1)


def test_synthetic_basic_units_and_duration_filter():
    r = b2.extract(_synthetic(), _co(), 3, URL, RET)
    assert r.fiscal_years == [2021, 2022, 2023, 2024]
    # USD -> $mm; quarterly (and 3-month 10-K) revenue facts are ignored
    assert r.annual["revenue"][2024].value == pytest.approx(1300.0)
    assert r.annual["revenue"][2021].unit == "$mm"
    assert r.annual["debt"][2024].value == pytest.approx(450.0)
    # NWC = (CA - cash - STI) - (CL - current debt [LTD current + CP])
    assert r.annual["nwc"][2024].value == pytest.approx((650 - 130 - 65) - (390 - 50))
    assert r.latest["debt"].value == pytest.approx(465.0)
    assert r.latest["diluted_shares"].value == pytest.approx(98.0)
    assert r.latest["st_investments"].value == 0 and r.latest["st_investments"].source.note == b2.NOT_REPORTED
    assert r.revenue_5y_ago is None and any("5 years" in n for n in r.notes)
    assert r.conflicts == []


def test_synthetic_restatement_conflict():
    f = _synthetic()
    # FY2023 revenue reported again (comparative) in the FY2024 10-K with a different value
    f["facts"]["us-gaap"]["Revenues"]["units"]["USD"].append(
        _fact(1234e6, "2023-12-31", "2023-01-01", filed="2025-02-15", accn="0000000001-28-000001"))
    r = b2.extract(f, _co())
    assert r.annual["revenue"][2023].value == pytest.approx(1234.0)
    assert r.annual["revenue"][2023].source.filed == "2025-02-15"
    assert len(r.conflicts) == 1
    c = r.conflicts[0]
    assert c.name == "revenue" and c.fiscal_year == 2023 and c.period_end == "2023-12-31"
    assert [o.value for o in c.others] == [pytest.approx(1200.0)]
    assert c.others[0].source.filed == "2024-02-15"
    assert "restated" in r.annual["revenue"][2023].source.note


def test_synthetic_identical_duplicate_is_not_conflict():
    f = _synthetic()
    f["facts"]["us-gaap"]["Revenues"]["units"]["USD"].append(
        _fact(1200e6, "2023-12-31", "2023-01-01", filed="2025-02-15", accn="0000000001-28-000001"))
    r = b2.extract(f, _co())
    assert r.conflicts == []
    assert r.annual["revenue"][2023].value == pytest.approx(1200.0)


def test_synthetic_debt_one_component_others_zero():
    f = _synthetic(debt_concepts=("LongTermDebtNoncurrent",))
    r = b2.extract(f, _co())
    assert r.annual["debt"][2024].value == pytest.approx(400.0)
    zeros = [c for c in r.components["debt_FY2024"] if c.source.note == b2.NOT_REPORTED]
    assert zeros and all(c.value == 0 for c in zeros)
    assert any(b2.NOT_REPORTED in n for n in r.notes)


def test_synthetic_debt_total_lt_not_added_to_current():
    # LongTermDebt (incl. current maturities) used only when no noncurrent concept: current not added
    f = _synthetic(debt_concepts=("LongTermDebt", "LongTermDebtCurrent"))
    r = b2.extract(f, _co())
    concepts = [c.source.concept for c in r.components["debt_FY2024"]]
    assert "us-gaap:LongTermDebtCurrent" not in concepts
    assert r.annual["debt"][2024].value == pytest.approx(400.0)


def test_synthetic_no_debt_component_stops():
    f = _synthetic(debt_concepts=())
    with pytest.raises(models.MissingDataError) as ei:
        b2.extract(f, _co())
    assert ei.value.item == "debt" and ei.value.fiscal_year == 2024


def test_synthetic_missing_required_item_stops():
    f = _synthetic()
    del f["facts"]["us-gaap"]["OperatingIncomeLoss"]
    with pytest.raises(models.MissingDataError) as ei:
        b2.extract(f, _co())
    assert ei.value.item == "ebit" and ei.value.tried_concepts == ["us-gaap:OperatingIncomeLoss"]


def test_synthetic_da_fallback_depreciation_without_amortization():
    f = _synthetic()
    g = f["facts"]["us-gaap"]
    g["Depreciation"] = g.pop("DepreciationDepletionAndAmortization")
    r = b2.extract(f, _co())
    da = r.annual["da"][2024]
    assert da.value == pytest.approx(65.0) and da.source.source == "derived"
    assert da.source.note == b2.AMORT_NOT_REPORTED
    comps = r.components["da_FY2024"]
    assert [c.source.concept for c in comps] == ["us-gaap:Depreciation", "us-gaap:AmortizationOfIntangibleAssets"]
    assert comps[1].value == 0 and comps[1].source.note == b2.AMORT_NOT_REPORTED


def test_synthetic_da_fallback_with_amortization():
    f = _synthetic()
    g = f["facts"]["us-gaap"]
    g["Depreciation"] = g.pop("DepreciationDepletionAndAmortization")
    g["AmortizationOfIntangibleAssets"] = {"units": {"USD": [
        _fact(7e6, e, s, filed=f"{2022 + i}-02-15", accn=f"0000000001-{25 + i}-000001")
        for i, (s, e) in enumerate(YEARS)]}}
    r = b2.extract(f, _co())
    assert r.annual["da"][2024].value == pytest.approx(65.0 + 7.0)
    assert r.annual["da"][2024].source.note == ""


def test_synthetic_no_da_at_all_stops():
    f = _synthetic()
    del f["facts"]["us-gaap"]["DepreciationDepletionAndAmortization"]
    with pytest.raises(models.MissingDataError) as ei:
        b2.extract(f, _co())
    assert ei.value.item == "da" and "us-gaap:Depreciation" in ei.value.tried_concepts


def test_synthetic_interest_only_latest_required():
    f = _synthetic()
    L = f["facts"]["us-gaap"]["InterestExpense"]["units"]["USD"]
    L[:] = [x for x in L if x["end"] == "2024-12-31"]  # earlier years lack interest
    r = b2.extract(f, _co())
    assert set(r.annual["interest"]) == {2024}
    assert r.annual["interest"][2024].value == pytest.approx(13.0)
    assert any("interest FY2021" in n for n in r.notes)


def test_synthetic_interest_missing_latest_stops():
    f = _synthetic()
    L = f["facts"]["us-gaap"]["InterestExpense"]["units"]["USD"]
    L[:] = [x for x in L if x["end"] != "2024-12-31"]
    with pytest.raises(models.MissingDataError) as ei:
        b2.extract(f, _co())
    assert ei.value.item == "interest" and ei.value.fiscal_year == 2024


def test_synthetic_interest_paid_never_used():
    f = _synthetic()
    g = f["facts"]["us-gaap"]
    g["InterestPaidNet"] = copy.deepcopy(g.pop("InterestExpense"))
    with pytest.raises(models.MissingDataError) as ei:
        b2.extract(f, _co())
    assert ei.value.item == "interest"


def test_synthetic_not_enough_years():
    with pytest.raises(models.MissingDataError) as ei:
        b2.extract(_synthetic(), _co(), averaging_years=5)
    assert ei.value.item == "revenue"


def test_synthetic_missing_shares_stops():
    f = _synthetic()
    del f["facts"]["us-gaap"]["WeightedAverageNumberOfDilutedSharesOutstanding"]
    with pytest.raises(models.MissingDataError) as ei:
        b2.extract(f, _co())
    assert ei.value.item == "diluted_shares"


# ---------------------------------------------------------------- annual cash / st_investments / equity
def _raw_instant(f: dict, concept: str, end: str) -> float:
    """Latest-filed 10-K/10-K/A instant value of `concept` at `end` from the raw fixture ($mm)."""
    L = [x for x in f["facts"]["us-gaap"][concept]["units"]["USD"]
         if x.get("end") == end and not x.get("start") and x.get("form") in ("10-K", "10-K/A")]
    assert L, (concept, end)
    L.sort(key=lambda x: (x.get("filed", ""), x.get("accn", "")), reverse=True)
    return L[0]["val"] / 1e6


@pytest.mark.parametrize("ticker", sorted(EXPECTED_OK))
def test_real_company_annual_equity_cash_sti(ticker):
    f = _facts(ticker)
    r = b2.extract(f, _company(ticker, f["cik"]), 3, URL, RET)
    fy = r.fiscal_years[-1]
    assert set(r.annual["equity"]) == set(r.fiscal_years)
    for y, dp in r.annual["equity"].items():
        assert dp.value > 0
        s = dp.source
        assert s.source == "SEC XBRL" and s.form in ("10-K", "10-K/A") and s.accession and not s.period_start
    eq = r.annual["equity"][fy]
    assert eq.source.concept == "us-gaap:StockholdersEquity"
    assert eq.value == pytest.approx(_raw_instant(f, "StockholdersEquity", eq.source.period_end))
    for item in ("cash", "st_investments"):
        assert set(r.annual[item]) == set(r.fiscal_years), item
    # same DataPoints as used in NWC
    for y in r.fiscal_years:
        nwc = r.components[f"nwc_FY{y}"]
        assert r.annual["cash"][y] is nwc[1] and r.annual["st_investments"][y] is nwc[2]
    assert r.annual["cash"][fy].value == pytest.approx(r.components[f"nwc_FY{fy}"][1].value)
    assert not any("equity FY" in n for n in r.notes)


def test_synthetic_annual_cash_sti_and_no_equity_note():
    r = b2.extract(_synthetic(), _co(), 3, URL, RET)  # synthetic has no equity concept
    assert "equity" not in r.annual
    for y in r.fiscal_years:
        assert f"equity FY{y} not reported (historical ROIC will be n/a)" in r.notes
    assert r.annual["cash"][2024].value == pytest.approx(130.0)
    assert r.annual["st_investments"][2024].value == pytest.approx(65.0)


def test_synthetic_equity_partial_years_and_fallback_concept():
    f = _synthetic()
    g = f["facts"]["us-gaap"]
    g["StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest"] = {"units": {"USD": [
        _fact(800e6, "2024-12-31", filed="2025-02-15", accn="0000000001-28-000001"),
        _fact(700e6, "2023-12-31", filed="2024-02-15", accn="0000000001-27-000001")]}}
    g["StockholdersEquity"] = {"units": {"USD": [
        _fact(750e6, "2024-12-31", filed="2025-02-15", accn="0000000001-28-000001")]}}
    r = b2.extract(f, _co())
    assert set(r.annual["equity"]) == {2023, 2024}
    assert r.annual["equity"][2024].value == pytest.approx(750.0)  # StockholdersEquity first
    assert r.annual["equity"][2023].source.concept == \
        "us-gaap:StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest"
    assert any("equity FY2022 not reported" in n for n in r.notes)
    assert not any("equity FY2024" in n for n in r.notes)


def test_synthetic_sti_missing_annual_zero_point():
    f = _synthetic()
    del f["facts"]["us-gaap"]["ShortTermInvestments"]
    r = b2.extract(f, _co())
    sti = r.annual["st_investments"][2024]
    assert sti.value == 0 and sti.source.note == b2.NOT_REPORTED


# ---------------------------------------------------------------- net income (optional; owner-earnings mode)
@pytest.mark.parametrize("ticker", sorted(EXPECTED_OK))
def test_real_company_net_income(ticker):
    f = _facts(ticker)
    r = b2.extract(f, _company(ticker, f["cik"]), 3, URL, RET)
    assert set(r.annual["net_income"]) == set(r.fiscal_years)
    for y, dp in r.annual["net_income"].items():
        s = dp.source
        assert s.concept == "us-gaap:NetIncomeLoss" and s.form in ("10-K", "10-K/A") and s.period_start
        assert dp.unit == "$mm" and dp.fiscal_year == y
    assert not any("net income FY" in n for n in r.notes)
    if ticker == "KO":
        assert r.annual["net_income"][2025].value == pytest.approx(13107.0)


def test_synthetic_net_income_missing_is_a_note_not_a_stop():
    r = b2.extract(_synthetic(), _co(), 3, URL, RET)          # synthetic has no net income concept
    assert "net_income" not in r.annual
    for y in r.fiscal_years:
        assert f"net income FY{y} not reported (owner-earnings mode will be n/a)" in r.notes


def test_synthetic_net_income_chain_and_annual_duration_only():
    f = _synthetic()
    g = f["facts"]["us-gaap"]
    g["NetIncomeLoss"] = {"units": {"USD": [
        _fact(150e6, "2024-12-31", "2024-01-01", filed="2025-02-15", accn="0000000001-28-000001"),
        _fact(40e6, "2024-12-31", "2024-10-01", filed="2025-02-15", accn="0000000001-28-000001"),  # quarter: ignored
        _fact(140e6, "2023-12-31", "2023-01-01", filed="2024-02-15", accn="0000000001-27-000001")]}}
    g["ProfitLoss"] = {"units": {"USD": [
        _fact(155e6, "2024-12-31", "2024-01-01", filed="2025-02-15", accn="0000000001-28-000001"),
        _fact(120e6, "2022-12-31", "2022-01-01", filed="2023-02-15", accn="0000000001-26-000001")]}}
    r = b2.extract(f, _co())
    ni = r.annual["net_income"]
    assert set(ni) == {2022, 2023, 2024}
    assert ni[2024].value == pytest.approx(150.0) and ni[2024].source.concept == "us-gaap:NetIncomeLoss"
    assert ni[2022].value == pytest.approx(120.0) and ni[2022].source.concept == "us-gaap:ProfitLoss"
    assert any("net income FY2021 not reported" in n for n in r.notes)
    assert not any("net income FY2024" in n for n in r.notes)
