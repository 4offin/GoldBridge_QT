"""B1 — Resolve ticker -> CompanyInfo and apply v1 scope checks.

Level: 1 Code (lookups and rule checks; one right answer).
Inputs:  ticker (I1). Data: T1 SEC company_tickers.json and submissions JSON.
Outputs: resolve_company(ticker) -> models.CompanyInfo (ticker in SEC form, e.g. "BRK-B"; cik; name;
         sic; sic_description; fiscal_year_end "MMDD"; exchanges; source = SourceRef to the submissions JSON).
Scope checks (each -> models.ScopeError with an analyst-readable message):
  1. ticker not in SEC company list.
  2. SIC missing (cannot verify non-financial) or SIC in config.FINANCIAL_SIC_RANGE (6000–6799):
     financials are out of scope because an FCFF DCF does not apply.
  3. no 10-K (10-K, 10-K/A, 10-KT…) among the filings listed in submissions["filings"]["recent"]:
     foreign filer (20-F/40-F) or non-10-K filer, out of scope in v1.
Failure: source download failure -> models.SourceError (from T0/T1), unchanged.
"""
from __future__ import annotations

from rdcf import config
from rdcf.models import CompanyInfo, ScopeError, SourceError, SourceRef
from rdcf.sources import sec

FOREIGN_FORMS = ("20-F", "40-F")


def resolve_company(ticker: str) -> CompanyInfo:
    norm = sec.normalize_ticker(ticker)
    if not norm:
        raise ScopeError("Empty ticker")
    cik, title = sec.ticker_to_company(norm)
    sub, res = sec.submissions(cik)

    name = str(sub.get("name") or title)
    sic_raw = str(sub.get("sic") or "").strip()
    sic_desc = str(sub.get("sicDescription") or "")
    # User decision 2026-12-09: no SIC code -> continue; the pipeline adds a flag asking the analyst to confirm
    # the company is not a financial. CompanyInfo.sic is "" in that case.
    if not sic_raw.isdigit():
        sic_raw = ""
    lo, hi = config.FINANCIAL_SIC_RANGE
    if sic_raw and lo <= int(sic_raw) <= hi:
        raise ScopeError(f"{norm} ({name}) is a financial company (SIC {sic_raw} {sic_desc}). Financials are out of "
                         "scope: an FCFF DCF does not apply (debt is operating capital for banks/insurers).")

    try:
        forms = [str(f) for f in sub["filings"]["recent"]["form"]]
    except (KeyError, TypeError) as exc:
        raise SourceError(f"SEC submissions for CIK {cik} have an unexpected format (missing filings.recent.form).") from exc
    if not any(f.startswith("10-K") for f in forms):
        foreign = sorted({f for f in forms if f.split("/")[0] in FOREIGN_FORMS})
        what = f"files {', '.join(foreign)}" if foreign else "has no 10-K"
        raise ScopeError(f"{norm} ({name}) {what}: foreign filer / no 10-K in recent SEC filings, out of scope in v1.")

    exchanges = [str(e) for e in dict.fromkeys(sub.get("exchanges") or []) if e]
    return CompanyInfo(
        ticker=norm, cik=int(cik), name=name, sic=sic_raw, sic_description=sic_desc,
        fiscal_year_end=str(sub.get("fiscalYearEnd") or ""), exchanges=exchanges,
        source=SourceRef(source="SEC EDGAR submissions", description=f"{name} (CIK {int(cik):010d}) company profile",
                         url=res.url, retrieved_at=res.retrieved_at, concept="sic, fiscalYearEnd, exchanges, filings"),
    )
