"""T2 — Damodaran datasets: industry by ticker, unlevered beta by industry, ERP by month.

Level: 1 Code (spreadsheet parsing; one right answer).
Inputs:  config.DAMODARAN_INDNAME_URL (indname.xls, sheet "By company name"),
         config.DAMODARAN_BETAS_URL (betas.xls, sheet "Industry Averages"),
         config.DAMODARAN_ERP_URL (ERPbymonth.xlsx, sheet "Historical ERP"); all via T0, TTL monthly.
Outputs:
  - lookup_industry(ticker) -> list[dict] | None
        US rows only (Country == "United States"), matched on the part after ':' in "Exchange:Ticker"
        ('.' and '-' treated as equal). None if no match; otherwise a list of 1+ candidates
        {industry, exchange_ticker, sic, company_name} — the caller (H1) resolves ambiguity.
  - industry_beta(industry) -> (unlevered beta corrected for cash, number of firms, date updated)
  - list_industries() -> list[str]   (industry rows only; "Total Market" aggregate rows excluded)
  - erp_for(valuation_date) -> (ERP "T12m with sustainable payout", month start date)
        latest month on or before the date with a non-empty value.
  - source_meta(dataset) -> FetchResult for "indname" | "betas" | "erp" (url + retrieved_at for SourceRefs).
Header rows / columns are located by name, not by position.
indname.xls (~22 MB) is parsed once per download: memoised in-process and stored as a derived CSV
(US rows only) in the cache dir, keyed by url + retrieved_at.
Failure: download failure without cache -> SourceError (T0); sheet/column not found -> SourceError
         ("format changed"); unknown industry -> SourceError; no ERP on/before date -> SourceError.
"""
from __future__ import annotations

import csv
import hashlib
import io
import warnings
from datetime import date, datetime

import openpyxl
import xlrd

from rdcf import config
from rdcf.models import SourceError
from rdcf.sources import cache
from rdcf.sources.cache import FetchResult

US = "United States"
BETA_COL = "Unlevered beta corrected for cash"
ERP_COL_PREFIX = "ERP (T12m with sustainable payout"

_URLS = {"indname": config.DAMODARAN_INDNAME_URL, "betas": config.DAMODARAN_BETAS_URL,
         "erp": config.DAMODARAN_ERP_URL}
_memo: dict[tuple[str, str, str], object] = {}


def clear_memo() -> None:
    _memo.clear()


def source_meta(dataset: str) -> FetchResult:
    """FetchResult (url, retrieved_at) of the dataset currently used: 'indname', 'betas' or 'erp'."""
    if dataset not in _URLS:
        raise ValueError(f"unknown Damodaran dataset {dataset!r}")
    return cache.fetch(_URLS[dataset], ttl=config.TTL_MONTHLY)


def _norm(s: object) -> str:
    return " ".join(str(s).split()).lower()


def _ticker_key(t: str) -> str:
    return t.strip().upper().replace("-", ".")


# ---------------- indname.xls ----------------
_IND_FIELDS = ["company_name", "exchange_ticker", "industry", "sic", "country"]


def _parse_indname(content: bytes) -> list[dict]:
    try:
        sh = xlrd.open_workbook(file_contents=content, on_demand=True).sheet_by_name("By company name")
    except (xlrd.XLRDError, KeyError) as exc:
        raise SourceError(f"Damodaran indname.xls: sheet 'By company name' not found ({exc}).") from exc
    header = [_norm(v) for v in sh.row_values(0)]
    wanted = {"company_name": "company name", "exchange_ticker": "exchange:ticker",
              "industry": "industry group", "sic": "sic code", "country": "country"}
    try:
        idx = {k: header.index(v) for k, v in wanted.items()}
    except ValueError as exc:
        raise SourceError(f"Damodaran indname.xls format changed: {exc}.") from exc
    rows = []
    for i in range(1, sh.nrows):
        v = sh.row_values(i)
        if str(v[idx["country"]]).strip() != US:
            continue
        sic = v[idx["sic"]]
        sic = str(int(sic)) if isinstance(sic, float) else str(sic).strip()
        rows.append({"company_name": str(v[idx["company_name"]]).strip(),
                     "exchange_ticker": str(v[idx["exchange_ticker"]]).strip(),
                     "industry": str(v[idx["industry"]]).strip(), "sic": sic, "country": US})
    return rows


def _indname_rows() -> list[dict]:
    res = cache.fetch(config.DAMODARAN_INDNAME_URL, ttl=config.TTL_MONTHLY)
    key = ("indname", res.url, res.retrieved_at)
    if key in _memo:
        return _memo[key]  # type: ignore[return-value]
    tag = hashlib.sha256(f"{res.url}|{res.retrieved_at}".encode()).hexdigest()[:16]
    derived = cache.get_cache_dir() / f"indname_us_{tag}.csv"
    if derived.exists():
        with derived.open(newline="", encoding="utf-8") as f:
            rows = list(csv.DictReader(f))
    else:
        rows = _parse_indname(res.content)
        derived.parent.mkdir(parents=True, exist_ok=True)
        buf = io.StringIO()
        w = csv.DictWriter(buf, fieldnames=_IND_FIELDS)
        w.writeheader()
        w.writerows(rows)
        derived.write_text(buf.getvalue(), encoding="utf-8")
    _memo[key] = rows
    return rows


def lookup_industry(ticker: str) -> list[dict] | None:
    want = _ticker_key(ticker)
    hits = [{"industry": r["industry"], "exchange_ticker": r["exchange_ticker"], "sic": r["sic"],
             "company_name": r["company_name"]}
            for r in _indname_rows() if _ticker_key(r["exchange_ticker"].split(":")[-1]) == want]
    return hits or None


# ---------------- betas.xls ----------------
def _parse_betas(content: bytes) -> tuple[dict[str, tuple[float, int]], date]:
    try:
        wb = xlrd.open_workbook(file_contents=content)
        sh = wb.sheet_by_name("Industry Averages")
    except (xlrd.XLRDError, KeyError) as exc:
        raise SourceError(f"Damodaran betas.xls: sheet 'Industry Averages' not found ({exc}).") from exc
    updated = None
    hdr_row = None
    for i in range(min(sh.nrows, 40)):
        row = sh.row_values(i)
        if _norm(row[0]).startswith("date updated") and isinstance(row[1], float):
            updated = xlrd.xldate_as_datetime(row[1], wb.datemode).date()
        if _norm(row[0]) == "industry name":
            hdr_row = i
            break
    if hdr_row is None or updated is None:
        raise SourceError("Damodaran betas.xls format changed: 'Industry Name' header or 'Date updated' cell not found.")
    header = [_norm(v) for v in sh.row_values(hdr_row)]
    try:
        c_beta, c_n = header.index(_norm(BETA_COL)), header.index("number of firms")
    except ValueError as exc:
        raise SourceError(f"Damodaran betas.xls format changed: {exc}.") from exc
    out: dict[str, tuple[float, int]] = {}
    for i in range(hdr_row + 1, sh.nrows):
        v = sh.row_values(i)
        name = str(v[0]).strip()
        if name and isinstance(v[c_beta], float) and isinstance(v[c_n], float):
            out[name] = (float(v[c_beta]), int(v[c_n]))
    if not out:
        raise SourceError("Damodaran betas.xls: no industry rows found.")
    return out, updated


def _betas() -> tuple[dict[str, tuple[float, int]], date]:
    res = cache.fetch(config.DAMODARAN_BETAS_URL, ttl=config.TTL_MONTHLY)
    key = ("betas", res.url, res.retrieved_at)
    if key not in _memo:
        _memo[key] = _parse_betas(res.content)
    return _memo[key]  # type: ignore[return-value]


def list_industries() -> list[str]:
    table, _ = _betas()
    return sorted(k for k in table if not k.lower().startswith("total market"))


def industry_beta(industry: str) -> tuple[float, int, date]:
    table, updated = _betas()
    if industry not in table:
        matches = [k for k in table if _norm(k) == _norm(industry)]
        if not matches:
            raise SourceError(f"Industry '{industry}' not found in Damodaran betas.xls (sheet 'Industry Averages').")
        industry = matches[0]
    beta, n = table[industry]
    return beta, n, updated


# ---------------- ERPbymonth.xlsx ----------------
def _parse_erp(content: bytes) -> list[tuple[date, float]]:
    try:
        wb = openpyxl.load_workbook(io.BytesIO(content), read_only=True, data_only=True)
        ws = wb["Historical ERP"]
    except KeyError as exc:
        raise SourceError("Damodaran ERPbymonth.xlsx: sheet 'Historical ERP' not found.") from exc
    except Exception as exc:  # corrupt / not an xlsx
        raise SourceError(f"Damodaran ERPbymonth.xlsx could not be read ({exc}).") from exc
    prefix = ERP_COL_PREFIX.replace(" ", "").lower()
    col = None
    out: list[tuple[date, float]] = []
    for row in ws.iter_rows(values_only=True):
        if col is None:
            for j, h in enumerate(row):
                if h is not None and str(h).replace(" ", "").lower().startswith(prefix):
                    col = j
                    break
            continue
        d, v = row[0], row[col] if col < len(row) else None
        if isinstance(d, datetime) and isinstance(v, (int, float)):
            out.append((d.date(), float(v)))
    wb.close()
    if col is None:
        raise SourceError(f"Damodaran ERPbymonth.xlsx format changed: column '{ERP_COL_PREFIX}…' not found.")
    return sorted(out)


def erp_for(valuation_date: date) -> tuple[float, date]:
    res = cache.fetch(config.DAMODARAN_ERP_URL, ttl=config.TTL_MONTHLY)
    key = ("erp", res.url, res.retrieved_at)
    if key not in _memo:
        with warnings.catch_warnings():  # openpyxl: "Unknown extension is not supported" (harmless)
            warnings.simplefilter("ignore", UserWarning)
            _memo[key] = _parse_erp(res.content)
    series: list[tuple[date, float]] = _memo[key]  # type: ignore[assignment]
    eligible = [(d, v) for d, v in series if d <= valuation_date]
    if not eligible:
        raise SourceError(f"No Damodaran ERP observation on or before {valuation_date.isoformat()}.")
    d, v = eligible[-1]
    return v, d
