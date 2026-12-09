"""Test helpers for B6/B7: a synthetic but complete RunResult and a tiny Excel formula evaluator.

The evaluator supports exactly the subset B6 is allowed to use: numbers, strings, cell refs ($ allowed),
ranges, + − × / ^ (Excel precedence: unary minus binds tighter than ^), comparisons, SUM, AVERAGE,
MIN, MAX, IF. Anything else raises, so a formula outside the subset fails the test.
"""
from __future__ import annotations

import re
from datetime import date

from openpyxl.utils import column_index_from_string, get_column_letter

from rdcf.blocks import assumptions as b3
from rdcf.blocks import solver as b5
from rdcf.blocks import wacc as b4
from rdcf.models import (
    CompanyInfo, Conflict, DataPoint, Fundamentals, MarketInputs, RunResult, SourceRef,
)

# ------------------------------------------------------------------ synthetic run (prototype numbers)
YEARS = [2022, 2023, 2024, 2025]
REV = [38000.0, 41300.0, 45450.0, 50000.0]
EBIT = [9300.0, 10330.0, 11590.0, 12750.0]
PRETAX = [9000.0, 10000.0, 11200.0, 12400.0]
TAXR = [0.18, 0.18, 0.17, 0.18]
DA = [1520.0, 1650.0, 1820.0, 2000.0]
CAPEX = [2280.0, 2480.0, 2730.0, 3000.0]
NWC = [3800.0, 4130.0, 4550.0, 5000.0]
EQUITY = [60000.0, 64000.0, 68000.0, 72000.0]   # for historical ROIC (B3)
CONCEPT = {"revenue": "us-gaap:Revenues", "ebit": "us-gaap:OperatingIncomeLoss",
           "pretax": "us-gaap:IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest",
           "tax": "us-gaap:IncomeTaxExpenseBenefit", "da": "us-gaap:DepreciationDepletionAndAmortization",
           "capex": "us-gaap:PaymentsToAcquirePropertyPlantAndEquipment", "nwc": "derived from AssetsCurrent, LiabilitiesCurrent",
           "debt": "sum of debt components", "interest": "us-gaap:InterestExpense",
           "equity": "us-gaap:StockholdersEquity", "cash": "us-gaap:CashAndCashEquivalentsAtCarryingValue",
           "st_investments": "us-gaap:ShortTermInvestments"}
URL = "https://data.sec.gov/api/xbrl/companyfacts/CIK0000000001.json"
TS = "2026-12-09T10:00:00"
PRICE, SHARES, DEBT, CASH, STI = 210.0, 1000.0, 15000.0, 12000.0, 3000.0
RF, ERP = 0.042, 0.045


def sec(item, fy, value, unit="$mm", note="", acc=None, filed=None):
    return DataPoint(item, value, unit, SourceRef(
        source="SEC XBRL", description=f"{CONCEPT.get(item, item)}, 10-K FY{fy}", url=URL, retrieved_at=TS,
        concept=CONCEPT.get(item, item), form="10-K", accession=acc or f"0000000001-{fy + 1 - 2000:02d}-000010",
        filed=filed or f"{fy + 1}-02-01", period_end=f"{fy}-12-31",
        period_start=f"{fy}-01-01" if item not in ("debt", "nwc", "equity", "cash", "st_investments") else "", note=note), fy)


def make_run(*, overrides=None, tax_rates=None, with_rev5=True, with_sti=True, terminal_growth=0.025,
             cap_years=0, with_equity=True) -> RunResult:
    tax_rates = tax_rates or TAXR
    co = CompanyInfo("EXMP", 1, "Example Corp", "3571", "Electronic Computers", "1231", ["NASDAQ"],
                     SourceRef("SEC submissions", "company info", "https://data.sec.gov/submissions/CIK0000000001.json", TS))
    annual = {k: {} for k in ["revenue", "ebit", "pretax", "tax", "da", "capex", "nwc", "debt", "interest",
                              "cash", "st_investments"] + (["equity"] if with_equity else [])}
    for i, fy in enumerate(YEARS):
        annual["revenue"][fy] = sec("revenue", fy, REV[i])
        annual["ebit"][fy] = sec("ebit", fy, EBIT[i])
        annual["pretax"][fy] = sec("pretax", fy, PRETAX[i])
        annual["tax"][fy] = sec("tax", fy, PRETAX[i] * tax_rates[i])
        annual["da"][fy] = sec("da", fy, DA[i])
        annual["capex"][fy] = sec("capex", fy, CAPEX[i])
        annual["nwc"][fy] = sec("nwc", fy, NWC[i])
        annual["debt"][fy] = sec("debt", fy, DEBT)
        annual["cash"][fy] = sec("cash", fy, CASH)
        annual["st_investments"][fy] = sec("st_investments", fy, STI if with_sti else 0.0,
                                           note="" if with_sti else "not reported → 0")
        if with_equity:
            annual["equity"][fy] = sec("equity", fy, EQUITY[i])
    annual["interest"][2025] = sec("interest", 2025, 600.0)
    latest = {
        "debt": sec("debt", 2025, DEBT), "cash": sec("cash", 2025, CASH),
        "diluted_shares": sec("diluted_shares", 2025, SHARES, unit="mm shares"),
    }
    if with_sti:
        latest["st_investments"] = sec("st_investments", 2025, STI)
    components = {"debt_latest": [
        sec("LongTermDebtNoncurrent", 2025, 13000.0), sec("LongTermDebtCurrent", 2025, 2000.0),
        sec("CommercialPaper", 2025, 0.0, note="not reported → 0")]}
    conflict = Conflict("revenue", 2023, "2023-12-31", used=annual["revenue"][2023],
                        others=[sec("revenue", 2023, 41100.0, acc="0000000001-24-000005", filed="2024-02-01")])
    fund = Fundamentals(co, YEARS, annual, latest, components,
                        sec("revenue", 2020, 32000.0) if with_rev5 else None, [conflict], ["synthetic test data"])
    tax_avg = sum(tax_rates[-3:]) / 3
    beta_u = 1.10 / (1 + (1 - tax_avg) * DEBT / (PRICE * SHARES))
    market = MarketInputs(
        valuation_date=date(2026, 12, 7),
        price=DataPoint("price", PRICE, "$ per share", SourceRef("Yahoo Finance", "close", "https://query1.finance.yahoo.com/x", TS, "close", period_end="2026-12-07")),
        rf=DataPoint("rf", RF, "rate", SourceRef("FRED", "10y Treasury", "https://fred.stlouisfed.org/x", TS, "DGS10", period_end="2026-12-07")),
        erp=DataPoint("erp", ERP, "rate", SourceRef("Damodaran ERPbymonth.xlsx", "implied ERP Dec 2026", "https://pages.stern.nyu.edu/x", TS, "ERP (T12m)")),
        industry="Computers/Peripherals",
        unlevered_beta=DataPoint("unlevered_beta", beta_u, "x", SourceRef("Damodaran betas.xls", "cash-corrected unlevered beta", "https://pages.stern.nyu.edu/y", TS, "Unlevered beta corrected for cash")),
        industry_firms=42,
    )
    a = b3.build(fund, 3, terminal_growth, overrides, cap_years=cap_years)
    w = b4.compute(fund, market, a.tax_rate.value)
    s = b5.solve(a, w)
    return RunResult("20261209-100000-EXMP", TS, "0.1.0", co, fund, market, a, w, s, ["synthetic run flag"])


# ------------------------------------------------------------------ formula evaluator
_TOKEN = re.compile(r"""\s*(?:
    (?P<num>\d+(?:\.\d*)?(?:[eE][+-]?\d+)?)|
    (?P<str>"[^"]*")|
    (?P<range>\$?[A-Z]{1,3}\$?\d+:\$?[A-Z]{1,3}\$?\d+)|
    (?P<cell>\$?[A-Z]{1,3}\$?\d+)|
    (?P<func>[A-Z]+)\(|
    (?P<op><>|>=|<=|[-+*/^(),<>=]))""", re.X)
FUNCS = {"SUM", "AVERAGE", "MIN", "MAX", "IF"}


def tokenize(f: str):
    pos, out = 0, []
    f = f.rstrip()
    while pos < len(f):
        m = _TOKEN.match(f, pos)
        if not m or m.end() == pos:
            raise ValueError(f"cannot tokenize {f!r} at {pos}")
        kind = m.lastgroup
        out.append((kind, m.group(kind)))
        pos = m.end()
    return out


def expand(rng: str) -> list[str]:
    a, b = rng.replace("$", "").split(":")
    ca, ra = re.match(r"([A-Z]+)(\d+)", a).groups()
    cb, rb = re.match(r"([A-Z]+)(\d+)", b).groups()
    return [f"{get_column_letter(c)}{r}" for r in range(int(ra), int(rb) + 1)
            for c in range(column_index_from_string(ca), column_index_from_string(cb) + 1)]


def refs_of(formula: str) -> list[str]:
    out = []
    for kind, v in tokenize(formula.lstrip("=")):
        if kind == "cell":
            out.append(v.replace("$", ""))
        elif kind == "range":
            out.extend(expand(v))
    return out


class Evaluator:
    def __init__(self, ws):
        self.ws, self.cache = ws, {}

    def value(self, ref: str):
        ref = ref.replace("$", "")
        if ref not in self.cache:
            v = self.ws[ref].value
            if v is None:
                raise ValueError(f"reference to empty cell {ref}")
            if isinstance(v, str) and v.startswith("="):
                self.cache[ref] = None  # cycle guard
                v = _Parser(tokenize(v[1:]), self).parse()
            self.cache[ref] = v
        if self.cache[ref] is None:
            raise ValueError(f"circular reference at {ref}")
        return self.cache[ref]


class _Parser:
    def __init__(self, toks, ev):
        self.t, self.i, self.ev = toks, 0, ev

    def peek(self):
        return self.t[self.i] if self.i < len(self.t) else (None, None)

    def take(self, val=None):
        tok = self.peek()
        if val is not None and tok[1] != val:
            raise ValueError(f"expected {val}, got {tok}")
        self.i += 1
        return tok

    def parse(self):
        v = self.comparison()
        if self.i != len(self.t):
            raise ValueError(f"trailing tokens {self.t[self.i:]}")
        return v

    def comparison(self):
        a = self.additive()
        while self.peek()[1] in ("<", ">", "<=", ">=", "=", "<>"):
            op = self.take()[1]
            b = self.additive()
            a = {"<": a < b, ">": a > b, "<=": a <= b, ">=": a >= b, "=": a == b, "<>": a != b}[op]
        return a

    def additive(self):
        a = self.mult()
        while self.peek()[1] in ("+", "-"):
            op = self.take()[1]
            b = self.mult()
            a = a + b if op == "+" else a - b
        return a

    def mult(self):
        a = self.power()
        while self.peek()[1] in ("*", "/"):
            op = self.take()[1]
            b = self.power()
            a = a * b if op == "*" else a / b
        return a

    def power(self):
        a = self.signed()
        while self.peek()[1] == "^":
            self.take()
            a = a ** self.signed()
        return a

    def signed(self):
        if self.peek()[1] == "-":
            self.take()
            return -self.signed()
        if self.peek()[1] == "+":
            self.take()
            return self.signed()
        return self.primary()

    def primary(self):
        kind, v = self.take()
        if kind == "num":
            return float(v)
        if kind == "str":
            return v[1:-1]
        if kind == "cell":
            return self.ev.value(v)
        if kind == "op" and v == "(":
            x = self.comparison()
            self.take(")")
            return x
        if kind == "func":
            if v not in FUNCS:
                raise ValueError(f"function {v} outside the supported subset")
            args = []
            while True:
                if self.peek()[0] == "range":
                    args.append([self.ev.value(r) for r in expand(self.take()[1])])
                else:
                    args.append(self.comparison())
                if self.peek()[1] == ",":
                    self.take()
                    continue
                self.take(")")
                break
            if v == "IF":
                return args[1] if args[0] else (args[2] if len(args) > 2 else False)
            nums = []
            for a in args:
                nums.extend([x for x in a if isinstance(x, (int, float))] if isinstance(a, list) else [a])
            return {"SUM": sum, "MIN": min, "MAX": max, "AVERAGE": lambda xs: sum(xs) / len(xs)}[v](nums)
        raise ValueError(f"unexpected token {kind} {v}")
