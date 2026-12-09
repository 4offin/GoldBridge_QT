"""Pipeline — orchestrates the components in two phases around the human checkpoint H1.

Level: 1 Code.
  prepare(ticker, valuation_date, averaging_years)  -> Prepared   (B1, T1, B2, T2, T3, T4: data + defaults)
  [H1: the analyst reviews company, data and defaults in the app and may change price, industry, Rf, ERP, beta,
       terminal growth and ratio overrides]
  run(prepared, choices)                              -> (RunResult, xlsx path, log path)  (B3, B4, B5, B6, B7)
Failure: every RdcfError subclass carries an analyst-readable message; prepare() collects non-fatal source
problems (e.g. Yahoo price unavailable) in Prepared.problems so the analyst can enter the value instead.
"""
from __future__ import annotations

import shutil
import uuid
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Optional

from rdcf import config
from rdcf.blocks import assumptions as B3
from rdcf.blocks import excel as B6
from rdcf.blocks import fundamentals as B2
from rdcf.blocks import runlog as B7
from rdcf.blocks import solver as B5
from rdcf.blocks import validate as B1
from rdcf.blocks import wacc as B4
from rdcf.models import (CompanyInfo, DataPoint, Fundamentals, MarketInputs, RdcfError, RunResult,
                         SourceError, SourceRef)
from rdcf.sources import cache, damodaran, fred, sec, yahoo


@dataclass
class Prepared:
    company: CompanyInfo
    fundamentals: Fundamentals
    valuation_date: date
    averaging_years: int
    price: Optional[DataPoint]
    rf: Optional[DataPoint]
    erp: Optional[DataPoint]
    industry_candidates: list[str]             # Damodaran industries matching the ticker (may be empty)
    industry: Optional[str]                    # default choice
    problems: list[str] = field(default_factory=list)   # non-fatal: analyst must supply the value


@dataclass
class Choices:
    """What the analyst confirmed or changed at H1. None = keep the tool's default."""
    industry: str
    price: Optional[float] = None
    rf: Optional[float] = None
    erp: Optional[float] = None
    unlevered_beta: Optional[float] = None
    terminal_growth: float = config.DEFAULT_TERMINAL_GROWTH
    cap_years: int = 0                         # years the company keeps its historical ROIC (McKinsey CV); 0 = none
    ratio_overrides: dict[str, float] = field(default_factory=dict)
    growth_metric: str = "revenue"             # revenue | ebit | fcf | oe
    profit_metric: str = "ebit_margin"         # ebit_margin | fcf_margin | oe_margin
    target_margin: Optional[float] = None      # None = current margin of the profit metric
    horizon: int = config.DEFAULT_HORIZON      # 5 or 10
    fade: bool = True
    high_growth_years: int = config.HIGH_GROWTH_YEARS


def refresh_cache() -> None:
    """'Refresh data' button: drop all cached downloads so the next run fetches everything again."""
    d = cache.get_cache_dir()
    if d.exists():
        shutil.rmtree(d)
    damodaran.clear_memo()


def _ref(source: str, description: str, fr=None, **kw) -> SourceRef:
    return SourceRef(source=source, description=description, url=getattr(fr, "url", ""),
                     retrieved_at=getattr(fr, "retrieved_at", ""), **kw)


def prepare(ticker: str, valuation_date: date, averaging_years: int = config.DEFAULT_AVERAGING_YEARS) -> Prepared:
    company = B1.resolve_company(ticker)                                   # B1 (raises ScopeError)
    facts, fr = sec.company_facts(company.cik)                             # T1
    fund = B2.extract(facts, company, averaging_years=averaging_years,     # B2 (raises MissingDataError)
                      facts_url=fr.url, retrieved_at=fr.retrieved_at)
    problems: list[str] = []

    price = None
    try:
        p, pdate, ccy, pfr = yahoo.close_price(company.ticker, valuation_date)   # T4
        if ccy.upper() != "USD":
            problems.append(f"Yahoo price is in {ccy}, not USD: enter the USD price manually.")
        else:
            price = DataPoint("price", p, "$/share",
                              _ref("Yahoo Finance", f"Close {company.ticker} on {pdate}", pfr,
                                   period_end=pdate.isoformat()))
    except RdcfError as e:
        problems.append(f"Share price not available from Yahoo ({e}). Enter it manually.")

    rf = None
    try:
        v, odate, ffr = fred.treasury_10y(valuation_date)                 # T3
        rf = DataPoint("rf", v, "rate", _ref("FRED DGS10", f"10-year Treasury yield on {odate}", ffr,
                                             concept="DGS10", period_end=odate.isoformat()))
    except RdcfError as e:
        problems.append(f"Risk-free rate not available from FRED ({e}). Enter it manually.")

    erp = None
    try:
        v, month = damodaran.erp_for(valuation_date)                       # T2
        erp = DataPoint("erp", v, "rate", _ref("Damodaran ERPbymonth.xlsx",
                                               f"Implied ERP (T12m, sustainable payout), month {month:%Y-%m}",
                                               damodaran.source_meta("erp"),
                                               concept="ERP (T12m with sustainable payout)",
                                               period_end=month.isoformat()))
    except RdcfError as e:
        problems.append(f"ERP not available from Damodaran ({e}). Enter it manually.")

    candidates: list[str] = []
    try:
        rows = damodaran.lookup_industry(company.ticker) or []
        candidates = sorted({r["industry"] for r in rows})
    except RdcfError as e:
        problems.append(f"Damodaran industry list not available ({e}).")
    if not candidates:
        problems.append("Ticker not found in Damodaran's company list: choose the industry manually.")
    elif len(candidates) > 1:
        problems.append(f"Several Damodaran industries match this ticker ({', '.join(candidates)}): confirm one.")

    return Prepared(company=company, fundamentals=fund, valuation_date=valuation_date,
                    averaging_years=averaging_years, price=price, rf=rf, erp=erp,
                    industry_candidates=candidates, industry=candidates[0] if candidates else None,
                    problems=problems)


def _override(dp: Optional[DataPoint], value: Optional[float], name: str, unit: str, what: str) -> DataPoint:
    if value is None:
        if dp is None:
            raise RdcfError(f"{what} is required: the source had no value, enter it manually.")
        return dp
    note = f"tool value was {dp.value:.6g}" if dp is not None else "no tool value available"
    return DataPoint(name, value, unit, SourceRef(source="analyst override", description=what, note=note))


def run(prep: Prepared, choices: Choices, output_dir: Path = config.OUTPUT_DIR,
        runs_dir: Path = config.RUNS_DIR) -> tuple[RunResult, Path, Path]:
    fund = prep.fundamentals
    price = _override(prep.price, choices.price, "price", "$/share", "Share price")
    rf = _override(prep.rf, choices.rf, "rf", "rate", "Risk-free rate (10y Treasury)")
    erp = _override(prep.erp, choices.erp, "erp", "rate", "Equity risk premium")

    b, n_firms, updated = damodaran.industry_beta(choices.industry)        # T2
    beta_dp = DataPoint("unlevered_beta", b, "x",
                        _ref("Damodaran betas.xls", f"Unlevered beta corrected for cash, {choices.industry} "
                             f"({n_firms} firms, updated {updated})", damodaran.source_meta("betas"),
                             concept="Unlevered beta corrected for cash", period_end=updated.isoformat()))
    if choices.unlevered_beta is not None:
        beta_dp = _override(beta_dp, choices.unlevered_beta, "unlevered_beta", "x", "Unlevered beta")

    market = MarketInputs(valuation_date=prep.valuation_date, price=price, rf=rf, erp=erp,
                          industry=choices.industry, unlevered_beta=beta_dp, industry_firms=n_firms)

    a = B3.build(fund, averaging_years=prep.averaging_years, terminal_growth=choices.terminal_growth,
                 overrides=choices.ratio_overrides or None,
                 cap_years=choices.cap_years, growth_metric=choices.growth_metric,
                 profit_metric=choices.profit_metric, target_margin=choices.target_margin,
                 horizon=choices.horizon, high_growth_years=choices.high_growth_years,
                 fade=choices.fade)                                         # B3
    w = B4.compute(fund, market, a.tax_rate.value)                         # B4
    s = B5.solve(a, w, shares=fund.latest["diluted_shares"].value)        # B5

    flags: list[str] = []
    if choices.terminal_growth > rf.value:
        flags.append(f"Terminal growth {choices.terminal_growth:.1%} is above the risk-free rate {rf.value:.2%}: "
                     "usually too high.")
    if prep.industry and choices.industry != prep.industry:
        flags.append(f"Industry changed by analyst: {prep.industry} -> {choices.industry}.")
    if price.source.source == "analyst override":
        flags.append("Share price entered by analyst.")
    if not prep.company.sic:
        flags.append("SEC reports no SIC code: confirm the company is not a financial (financials are out of scope).")
    flags += prep.problems   # kept for the Excel/run log; the UI shows them once at load time

    now = datetime.now(timezone.utc)
    run_id = f"{now:%Y%m%dT%H%M%SZ}_{prep.company.ticker}_{uuid.uuid4().hex[:6]}"
    result = RunResult(run_id=run_id, created_at=now.isoformat(timespec="seconds"),
                       tool_version=config.TOOL_VERSION, company=prep.company, fundamentals=fund,
                       market=market, assumptions=a, wacc=w, solve=s, flags=flags)
    output_dir.mkdir(parents=True, exist_ok=True)
    xlsx = B6.write_workbook(result, output_dir / f"ReverseDCF_{prep.company.ticker}_{prep.valuation_date:%Y%m%d}_{run_id[-6:]}.xlsx")
    log = B7.write_run_log(result, runs_dir)
    return result, xlsx, log
