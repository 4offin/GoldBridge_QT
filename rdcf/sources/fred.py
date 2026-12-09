"""T3 — FRED DGS10 (10-year US Treasury constant-maturity yield) on/just before a date.

Level: 1 Code (CSV download; one right answer).
Inputs:  `on` (valuation date). Query window: on − 20 days … on (config.FRED_DGS10_URL), TTL daily via T0.
Outputs: treasury_10y(on) -> (value as decimal, e.g. 0.0501; observation date; FetchResult).
         Last non-missing observation with date <= on. FRED marks holidays with "." or an empty cell.
Failure: download failure without cache -> SourceError (T0); unexpected CSV header or no valid
         observation in the window -> SourceError (no gap filling from other sources).
"""
from __future__ import annotations

import csv
import io
from datetime import date, timedelta

from rdcf import config
from rdcf.models import SourceError
from rdcf.sources import cache
from rdcf.sources.cache import FetchResult

WINDOW_DAYS = 20


def treasury_10y(on: date) -> tuple[float, date, FetchResult]:
    url = config.FRED_DGS10_URL.format(start=(on - timedelta(days=WINDOW_DAYS)).isoformat(), end=on.isoformat())
    res = cache.fetch(url, ttl=config.TTL_DAILY)
    rows = list(csv.reader(io.StringIO(res.content.decode("utf-8-sig", errors="replace"))))
    if not rows or len(rows[0]) < 2 or rows[0][1].strip().upper() != "DGS10":
        raise SourceError(f"FRED DGS10 response has an unexpected format (header {rows[0] if rows else '[]'}); url {url}")
    best: tuple[date, float] | None = None
    for row in rows[1:]:
        if len(row) < 2:
            continue
        raw = row[1].strip()
        if raw in ("", "."):
            continue
        try:
            d, v = date.fromisoformat(row[0].strip()), float(raw)
        except ValueError:
            continue
        if d <= on and (best is None or d > best[0]):
            best = (d, v)
    if best is None:
        raise SourceError(f"No FRED DGS10 observation in the {WINDOW_DAYS} days up to {on.isoformat()}.")
    return best[1] / 100.0, best[0], res
