"""B4 — WACC (CAPM).

Purpose:   compute market cap, net debt inputs, relevered beta, cost of equity, cost of debt and WACC.
Level:     1 Code (deterministic formulas, one right answer; no LLM).
Inputs:    Fundamentals (B2): latest diluted_shares, debt, cash, st_investments (optional);
           annual debt at the latest two fiscal year ends; annual interest (latest FY).
           MarketInputs (T2/T3/T4 or analyst override): price, Rf, ERP, unlevered beta, industry firms.
           tax_rate from B3 (Assumptions.tax_rate.value).
Outputs:   WaccResult (market_cap, debt, cash, levered_beta, Ke, Kd pre/after tax, weights, WACC,
           interest DataPoint, average debt, flags).
Formulas:  E = price × diluted shares; βL = βu × (1 + (1 − t) × D/E); Ke = Rf + βL × ERP;
           Kd = interest(latest FY) / avg(debt FY end latest, prior); Kd_after = Kd × (1 − t);
           WACC = Ke × E/(D+E) + Kd_after × D/(D+E).
Failure:   - MissingDataError if diluted shares, debt or cash (latest) are missing.
           - D > 0 and interest expense missing -> MissingDataError("interest expense", ...).
           - D > 0 and no fiscal-year-end debt available for the average -> MissingDataError.
           - D = 0 -> no cost of debt, wd = 0.
           - Flags: Kd pre-tax < Rf − 1pp or > Rf + 6pp ("check cost of debt");
             industry with < config.MIN_INDUSTRY_FIRMS firms; only one fiscal-year-end debt value used.
Spec:      SPEC.md section "B4 WACC".
"""
from __future__ import annotations

from rdcf import config
from rdcf.models import Fundamentals, MarketInputs, MissingDataError, RdcfError, WaccResult

COMPONENT_ID = "B4"

INTEREST_CONCEPTS = ["InterestExpense", "InterestExpenseNonoperating", "InterestExpenseDebt"]


def relever_beta(unlevered_beta: float, tax_rate: float, debt: float, equity: float) -> float:
    """Hamada: βL = βu × (1 + (1 − t) × D/E)."""
    return unlevered_beta * (1 + (1 - tax_rate) * debt / equity)


def _latest(fund: Fundamentals, item: str, required: bool = True) -> float:
    dp = fund.latest.get(item)
    if dp is None:
        if required:
            raise MissingDataError(item, [], None, detail=f"[{COMPONENT_ID}] latest balance sheet value needed for WACC.")
        return 0.0
    return float(dp.value)


def compute(fund: Fundamentals, market: MarketInputs, tax_rate: float) -> WaccResult:
    flags: list[str] = []
    shares = _latest(fund, "diluted_shares")
    debt = _latest(fund, "debt")
    cash = _latest(fund, "cash") + _latest(fund, "st_investments", required=False)
    price = float(market.price.value)
    market_cap = price * shares
    if market_cap <= 0:
        raise RdcfError(f"[{COMPONENT_ID}] Market capitalisation is not positive (price {price}, diluted shares {shares}).")
    if debt < 0:
        raise RdcfError(f"[{COMPONENT_ID}] Latest debt is negative ({debt}); check B2 extraction.")

    rf = float(market.rf.value)
    erp = float(market.erp.value)
    beta_u = float(market.unlevered_beta.value)
    beta_l = relever_beta(beta_u, tax_rate, debt, market_cap)
    ke = rf + beta_l * erp

    kd_pre = kd_after = None
    interest_dp = None
    avg_debt = None
    if debt > 0:
        years = sorted(fund.fiscal_years)
        latest_fy = years[-1] if years else None
        interest_dp = fund.annual.get("interest", {}).get(latest_fy) if latest_fy is not None else None
        if interest_dp is None:
            raise MissingDataError(
                "interest expense", INTEREST_CONCEPTS, latest_fy,
                detail=f"[{COMPONENT_ID}] Debt is {debt:,.1f} $mm, so cost of debt is required.")
        annual_debt = fund.annual.get("debt", {})
        pts = [annual_debt[fy].value for fy in years[-2:] if fy in annual_debt]
        if not pts:
            raise MissingDataError("debt (fiscal year end)", [], latest_fy,
                                   detail=f"[{COMPONENT_ID}] needed for average debt in cost of debt.")
        if len(pts) == 1:
            flags.append("cost of debt: only one fiscal-year-end debt value available, average uses that single value")
        avg_debt = sum(pts) / len(pts)
        if avg_debt <= 0:
            raise MissingDataError("debt (fiscal year end)", [], latest_fy,
                                   detail=f"[{COMPONENT_ID}] average fiscal-year-end debt is zero while latest debt is "
                                          f"{debt:,.1f} $mm; cost of debt undefined.")
        kd_pre = float(interest_dp.value) / avg_debt
        kd_after = kd_pre * (1 - tax_rate)
        if kd_pre < rf - 0.01 or kd_pre > rf + 0.06:
            flags.append(f"check cost of debt: pre-tax Kd {kd_pre:.2%} outside [Rf − 1pp, Rf + 6pp] "
                         f"= [{rf - 0.01:.2%}, {rf + 0.06:.2%}]")

    total = market_cap + debt
    we = market_cap / total
    wd = debt / total
    wacc = ke * we + (kd_after * wd if kd_after is not None else 0.0)

    if market.industry_firms < config.MIN_INDUSTRY_FIRMS:
        flags.append(f"industry beta based on only {market.industry_firms} firms "
                     f"(< {config.MIN_INDUSTRY_FIRMS}) for '{market.industry}'")

    return WaccResult(
        market_cap=market_cap, debt=debt, cash=cash, levered_beta=beta_l, cost_of_equity=ke,
        kd_pretax=kd_pre, kd_aftertax=kd_after, weight_equity=we, weight_debt=wd, wacc=wacc,
        interest=interest_dp, average_debt=avg_debt, flags=flags,
    )
