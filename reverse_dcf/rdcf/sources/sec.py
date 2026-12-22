"""T1 — SEC EDGAR data access (ticker map, XBRL companyfacts, submissions).

Level: 1 Code (structured JSON download; one right answer).
Inputs:  ticker or CIK. All requests send {"User-Agent": config.SEC_USER_AGENT} and are spaced
         >= 0.11 s apart when they go to the network (SEC limit 10 req/s). TTL: daily (via T0).
Outputs (design choice: data + provenance are returned together as a tuple):
  - ticker_to_company(ticker) -> (cik, title)                  provenance: ticker_map()[1]
  - ticker_map()              -> (dict[TICKER -> (cik, title)], FetchResult)
  - company_facts(cik)        -> (companyfacts dict, FetchResult)
  - submissions(cik)          -> (submissions dict, FetchResult)
  FetchResult (T0) carries url + retrieved_at for building SourceRefs.
Failure: unknown ticker -> models.ScopeError("Ticker X not found in SEC company list");
         download failure with no cache -> models.SourceError (from T0);
         body that is not the expected JSON -> models.SourceError.
"""
from __future__ import annotations

import json

from rdcf import config
from rdcf.models import ScopeError, SourceError
from rdcf.sources import cache
from rdcf.sources.cache import FetchResult

MIN_INTERVAL_S = 0.11


def normalize_ticker(ticker: str) -> str:
    """Strip, upper-case, and use SEC's class separator: 'brk.b' -> 'BRK-B'."""
    return ticker.strip().upper().replace(".", "-").replace("/", "-")


def _get_json(url: str) -> tuple[dict, FetchResult]:
    res = cache.fetch(url, ttl=config.TTL_DAILY, headers={"User-Agent": config.SEC_USER_AGENT},
                      min_interval=MIN_INTERVAL_S)
    try:
        data = json.loads(res.content)
    except ValueError as exc:
        raise SourceError(f"SEC response from {url} is not valid JSON ({exc}).") from exc
    if not isinstance(data, dict):
        raise SourceError(f"SEC response from {url} has an unexpected format.")
    return data, res


def ticker_map() -> tuple[dict[str, tuple[int, str]], FetchResult]:
    data, res = _get_json(config.SEC_TICKERS_URL)
    out: dict[str, tuple[int, str]] = {}
    try:
        for row in data.values():
            out.setdefault(str(row["ticker"]).upper(), (int(row["cik_str"]), str(row["title"])))
    except (KeyError, TypeError, ValueError, AttributeError) as exc:
        raise SourceError(f"SEC company_tickers.json format changed ({exc}).") from exc
    return out, res


def ticker_to_company(ticker: str) -> tuple[int, str]:
    norm = normalize_ticker(ticker)
    mapping, _ = ticker_map()
    if norm not in mapping:
        raise ScopeError(f"Ticker {ticker.strip().upper()} not found in SEC company list")
    return mapping[norm]


def company_facts(cik: int) -> tuple[dict, FetchResult]:
    return _get_json(config.SEC_FACTS_URL.format(cik=int(cik)))


def submissions(cik: int) -> tuple[dict, FetchResult]:
    return _get_json(config.SEC_SUBMISSIONS_URL.format(cik=int(cik)))
