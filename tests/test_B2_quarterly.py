"""Tests for the B2 quarterly layer (SPEC "Quarterly basis") — offline, on SEC companyfacts fixtures.

Expected outcomes (fixtures tests/fixtures/sec/facts_*.json.gz):
- MSFT, NVDA, KO, WMT, GOOGL reach basis "quarterly": 9 consecutive quarter ends (8 flow quarters + 1 balance
  date), the last = latest filing period end; TTM = sum of the last 4 quarters; TTM revenue ≥ latest FY revenue
  (all five grow); every quarterly DataPoint has a SourceRef; derived ones keep their YTD pieces in components.
- Hand checks:  KO Q4 FY2025 revenue = FY2025 10-K 47,941 − 9M YTD 36,119 = 11,822 (Q4 = FY − 9M);
                WMT capex Q2 FY2026 (2025-07-31) = 6M YTD 11,409 − Q1 4,986 = 6,423 (YTD differencing);
                MSFT capex Q4 FY2026 (2026-06-30) = 115,948 − 80,146 = 35,802.
- Synthetic failures (fixture copies with facts removed / altered) -> basis "annual", note
  "Quarterly data unavailable (<reason>)", annual layer identical to the untouched run:
  missing 9M YTD capex piece; 3-month value vs YTD difference inconsistent; 4 quarters ≠ 10-K FY (> 0.5 %).
Failure criterion: a quarterly basis built from gaps / inconsistent pieces, a missing SourceRef, or any change
of the annual layer.
"""
from __future__ import annotations

import copy
import gzip
import json
from datetime import date
from pathlib import Path

import pytest

from rdcf import models
from rdcf.blocks import fundamentals as b2

FIX = Path(__file__).parent / "fixtures" / "sec"
QUARTERLY_OK = ["MSFT", "NVDA", "KO", "WMT", "GOOGL"]
FLOWS = ["revenue", "ebit", "pretax", "tax", "da", "capex"]


def _facts(ticker: str) -> dict:
    with gzip.open(FIX / f"facts_{ticker}.json.gz", "rt") as fh:
        return json.load(fh)


_CACHE: dict = {}


def _extract(ticker: str, facts: dict | None = None) -> models.Fundamentals:
    if facts is None and ticker in _CACHE:
        return _CACHE[ticker]
    f = facts if facts is not None else _facts(ticker)
    c = models.CompanyInfo(ticker=ticker, cik=f.get("cik", 1), name=ticker, sic="", sic_description="",
                           fiscal_year_end="")
    r = b2.extract(f, c, facts_url="https://data.sec.gov/api/xbrl/companyfacts/x.json", retrieved_at="2026-12-09")
    if facts is None:
        _CACHE[ticker] = r
    return r


@pytest.mark.parametrize("t", QUARTERLY_OK)
def test_quarterly_basis_reached(t):
    r = _extract(t)
    assert r.basis == "quarterly", r.notes
    assert len(r.quarters) == 9 and r.quarters == sorted(r.quarters)
    for a, b in zip(r.quarters, r.quarters[1:]):
        assert 80 <= (date.fromisoformat(b) - date.fromisoformat(a)).days <= 100
    assert r.quarters[-1] == r.latest["cash"].source.period_end        # TTM ends at the latest filing
    for item in FLOWS:
        assert list(r.quarterly[item]) == r.quarters[1:], item          # 8 flow quarters
    for item in ("nwc", "cash", "debt", "current_assets", "current_liabilities", "st_investments"):
        assert list(r.quarterly[item]) == r.quarters, item              # 9 balance dates


@pytest.mark.parametrize("t", QUARTERLY_OK)
def test_ttm_is_sum_of_last_four_and_sane(t):
    r = _extract(t)
    last4 = r.quarters[-4:]
    for item, dp in r.ttm.items():
        assert dp.value == pytest.approx(sum(r.quarterly[item][q].value for q in last4)), item
        assert dp.source.source == "derived" and dp.source.period_end == r.quarters[-1]
    latest_fy = max(r.fiscal_years)
    assert r.ttm["revenue"].value >= r.annual["revenue"][latest_fy].value     # all five companies grow
    # the TTM ends after the latest FY and overlaps it by at most 3 quarters
    assert r.quarters[-1] > r.annual["revenue"][latest_fy].source.period_end or r.quarters[-1] == \
        r.annual["revenue"][latest_fy].source.period_end


@pytest.mark.parametrize("t", QUARTERLY_OK)
def test_every_quarterly_value_is_traceable(t):
    r = _extract(t)
    for item, series in r.quarterly.items():
        for q, dp in series.items():
            s = dp.source
            assert s.source in ("SEC XBRL", "derived") and s.period_end == q and s.description, (item, q)
            if s.source == "SEC XBRL" and s.note != b2.NOT_REPORTED:
                assert s.accession and s.form in b2.Q_FORMS
            if s.source == "derived" and item in FLOWS + ["net_income", "interest"] and "YTD" in s.concept:
                pieces = r.components[f"{item}_Q{q}"]
                assert len(pieces) == 2 and dp.value == pytest.approx(pieces[0].value - pieces[1].value)
                assert all(p.source.source == "SEC XBRL" and p.source.accession for p in pieces)


@pytest.mark.parametrize("t", QUARTERLY_OK)
def test_complete_fiscal_years_sum_to_10k(t):
    r = _extract(t)
    for fy, dp in r.annual["revenue"].items():
        start, end = dp.source.period_start, dp.source.period_end
        qs = [q for q in r.quarters[1:] if start < q <= end]
        if len(qs) == 4:
            for item in ("revenue", "ebit", "capex"):
                tot = sum(r.quarterly[item][q].value for q in qs)
                assert tot == pytest.approx(r.annual[item][fy].value, rel=0.005), (item, fy)


def test_ko_q4_is_fy_minus_9m_by_hand():
    r = _extract("KO")
    q4 = r.quarterly["revenue"]["2025-12-31"]
    assert q4.source.source == "derived" and "Q4 = FY (10-K) − 9M YTD" in q4.source.description
    assert q4.value == pytest.approx(47941.0 - 36119.0)                       # = 11,822
    fy, ytd9 = r.components["revenue_Q2025-12-31"]
    assert (fy.source.form, fy.source.period_start, fy.source.period_end, fy.value) == \
        ("10-K", "2025-01-01", "2025-12-31", 47941.0)
    assert (ytd9.source.form, ytd9.source.period_start, ytd9.source.period_end, ytd9.value) == \
        ("10-Q", "2025-01-01", "2025-09-26", 36119.0)
    assert r.quarterly["revenue"]["2025-09-26"].source.source == "SEC XBRL"   # 3-month value reported


def test_wmt_capex_ytd_differencing_by_hand():
    r = _extract("WMT")
    q2 = r.quarterly["capex"]["2025-07-31"]
    assert q2.source.source == "derived" and q2.value == pytest.approx(11409.0 - 4986.0)   # = 6,423
    ytd6, ytd3 = r.components["capex_Q2025-07-31"]
    assert (ytd6.source.period_start, ytd6.source.period_end, ytd6.value) == ("2025-02-01", "2025-07-31", 11409.0)
    assert (ytd3.source.period_start, ytd3.source.period_end, ytd3.value) == ("2025-02-01", "2025-04-30", 4986.0)
    assert q2.source.period_start == "2025-05-01"


def test_msft_capex_q4_and_da_by_hand():
    r = _extract("MSFT")
    assert r.quarterly["capex"]["2026-06-30"].value == pytest.approx(115948.0 - 80146.0)    # = 35,802
    # D&A = Depreciation + AmortizationOfIntangibleAssets (no total D&A concept, as in the annual layer)
    assert r.quarterly["da"]["2026-09-30"].value == pytest.approx(11100.0 + 1000.0)
    assert [c.name for c in r.components["da_Q2026-09-30"]] == ["da_depreciation", "da_amortization"]
    assert r.ttm["revenue"].value == pytest.approx(82886.0 + 90007.0 + 92279.0 + 81273.0)


def test_googl_da_one_definition_without_amortization():
    r = _extract("GOOGL")
    assert r.basis == "quarterly"
    assert any("AmortizationOfIntangibleAssets not buildable" in n for n in r.notes)
    for q in r.quarters[1:]:
        dep, amort = r.components[f"da_Q{q}"]
        assert amort.value == 0.0 and amort.source.note == b2.AMORT_NOT_REPORTED


@pytest.mark.parametrize("t", ["MSFT", "KO"])
def test_annual_layer_unchanged_by_quarterly(t):
    """The annual layer equals a run where the quarterly layer is forced to fail."""
    f = _facts(t)
    r = _extract(t)
    orig = b2._build_quarterly
    try:
        def boom(ctx, d):
            raise b2._QuarterlyUnavailable("forced in test")
        b2._build_quarterly = boom
        a = _extract(t, f)
    finally:
        b2._build_quarterly = orig
    assert a.basis == "annual" and a.quarterly == {} and a.ttm == {} and a.quarters == []
    assert {k: {y: d.value for y, d in s.items()} for k, s in a.annual.items()} == \
        {k: {y: d.value for y, d in s.items()} for k, s in r.annual.items()}
    assert {k: d.value for k, d in a.latest.items()} == {k: d.value for k, d in r.latest.items()}


# ---------------- synthetic failure cases (fallback to annual) ----------------
def _drop(facts: dict, concept: str, pred) -> int:
    L = facts["facts"]["us-gaap"][concept]["units"]["USD"]
    keep = [x for x in L if not pred(x)]
    n = len(L) - len(keep)
    facts["facts"]["us-gaap"][concept]["units"]["USD"] = keep
    return n


def _assert_fallback(r: models.Fundamentals, base: models.Fundamentals, words: str):
    assert r.basis == "annual" and r.quarters == [] and r.quarterly == {} and r.ttm == {}
    notes = [n for n in r.notes if n.startswith(b2.QUARTERLY_UNAVAILABLE)]
    assert len(notes) == 1 and words in notes[0] and notes[0].endswith("3-year annual data used"), notes
    assert not any(n.startswith("quarterly") for n in r.notes)
    assert not any(k.startswith(("nwc_Q", "debt_Q", "capex_Q")) for k in r.components)
    assert {k: {y: d.value for y, d in s.items()} for k, s in r.annual.items()} == \
        {k: {y: d.value for y, d in s.items()} for k, s in base.annual.items()}


def test_missing_ytd_piece_falls_back_to_annual():
    f = copy.deepcopy(_facts("KO"))
    # KO Q3 2026 capex: remove the 9M YTD fact and any 3-month fact ending 2026-10-02
    n = _drop(f, "PaymentsToAcquirePropertyPlantAndEquipment", lambda x: x["end"] == "2026-10-02")
    assert n > 0
    r = _extract("KO", f)
    _assert_fallback(r, _extract("KO"), "capex for the quarter ending 2026-10-02")


def test_inconsistent_3m_vs_ytd_falls_back():
    f = copy.deepcopy(_facts("KO"))
    L = f["facts"]["us-gaap"]["Revenues"]["units"]["USD"]
    hit = 0
    for x in L:   # inflate the reported 3-month Q2 2025 revenue by 5 %; the 6M YTD stays
        if x["end"] == "2025-06-27" and x["start"] == "2025-03-29":
            x["val"] = x["val"] * 1.05
            hit += 1
    assert hit > 0
    r = _extract("KO", f)
    _assert_fallback(r, _extract("KO"), "YTD pieces inconsistent")


def test_quarters_not_summing_to_fy_falls_back():
    f = copy.deepcopy(_facts("KO"))
    # remove the 6M YTD revenue (so Q2/Q3 come from their 3-month facts only) and inflate Q2 by 5 %:
    # Q1 + Q2 + Q3 + (FY − 9M) no longer equals the FY2025 10-K revenue
    assert _drop(f, "Revenues", lambda x: x["end"] == "2025-06-27" and x["start"] == "2025-01-01") > 0
    for x in f["facts"]["us-gaap"]["Revenues"]["units"]["USD"]:
        if x["end"] == "2025-06-27" and x["start"] == "2025-03-29":
            x["val"] = x["val"] * 1.05
    r = _extract("KO", f)
    _assert_fallback(r, _extract("KO"), "4 quarters sum to")


def test_gap_in_quarters_falls_back():
    f = copy.deepcopy(_facts("WMT"))
    # remove every revenue fact ending at the Q3 FY2026 quarter end: the quarter cannot be located
    for c in b2.CHAINS["revenue"]:
        if c in f["facts"]["us-gaap"]:
            _drop(f, c, lambda x: x["end"] == "2025-10-31")
    r = _extract("WMT", f)
    _assert_fallback(r, _extract("WMT"), "not consecutive")
