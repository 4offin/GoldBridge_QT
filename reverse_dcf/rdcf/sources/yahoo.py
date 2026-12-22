"""T4 — Yahoo Finance daily close on/just before a date (chart API).

Level: 1 Code (JSON download; one right answer).
Inputs:  ticker ("BRK.B" style is sent as "BRK-B"), `on` (valuation date).
         Window: 00:00 UTC of on − 10 days … 00:00 UTC of on + 2 days; interval 1d;
         header User-Agent = config.YAHOO_USER_AGENT; TTL daily via T0.
Outputs: close_price(ticker, on) -> (price, price_date, currency, FetchResult).
         Uses the unadjusted "close" series (not "adjclose"). Bar dates are taken in the exchange's
         time zone (meta.exchangeTimezoneName, fallback meta.gmtoffset). Last non-null bar with date <= on.
Failure: download failure without cache -> SourceError (T0); chart.error set, missing result /
         timestamp / close series (API changed), or no bar on/before the date -> SourceError.
"""
from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from rdcf import config
from rdcf.models import SourceError
from rdcf.sources import cache
from rdcf.sources.cache import FetchResult

DAYS_BEFORE = 10


def _today(tz) -> date:
    """Current date at the exchange (separate function so tests can pin it)."""
    return datetime.now(tz).date()


def _unix(d: date) -> int:
    return int(datetime(d.year, d.month, d.day, tzinfo=timezone.utc).timestamp())


def close_price(ticker: str, on: date) -> tuple[float, date, str, FetchResult]:
    sym = ticker.strip().upper().replace(".", "-")
    url = config.YAHOO_CHART_URL.format(ticker=sym, p1=_unix(on - timedelta(days=DAYS_BEFORE)),
                                        p2=_unix(on + timedelta(days=2)))
    res = cache.fetch(url, ttl=config.TTL_DAILY, headers={"User-Agent": config.YAHOO_USER_AGENT})
    try:
        chart = json.loads(res.content)["chart"]
    except (ValueError, KeyError, TypeError) as exc:
        raise SourceError(f"Yahoo chart response for {sym} has an unexpected format ({exc}).") from exc
    if chart.get("error"):
        raise SourceError(f"Yahoo chart API error for {sym}: {chart['error']}")
    try:
        result = chart["result"][0]
        meta = result["meta"]
        stamps = result["timestamp"]
        closes = result["indicators"]["quote"][0]["close"]
    except (KeyError, IndexError, TypeError) as exc:
        raise SourceError(f"Yahoo returned no price data for {sym} around {on.isoformat()} (missing {exc}).") from exc
    try:
        tz = ZoneInfo(meta["exchangeTimezoneName"])
    except Exception:
        tz = timezone(timedelta(seconds=int(meta.get("gmtoffset", 0))))
    # User decision 2026-12-09: always use the last COMPLETED trading day. Today's bar (exchange time) may be an
    # intraday price, so it is never used; for a valuation date of today the previous close is taken.
    today_exchange = _today(tz)
    best: tuple[date, float] | None = None
    for ts, px in zip(stamps, closes):
        if px is None:
            continue
        d = datetime.fromtimestamp(ts, tz).date()
        if d >= today_exchange:
            continue
        if d <= on and (best is None or d >= best[0]):
            best = (d, float(px))
    if best is None:
        raise SourceError(f"Yahoo has no daily close for {sym} on or before {on.isoformat()} "
                          f"(searched {DAYS_BEFORE} days back).")
    currency = str(meta.get("currency") or "")
    if not currency:
        raise SourceError(f"Yahoo response for {sym} has no currency field.")
    return round(best[1], 4), best[0], currency, res
