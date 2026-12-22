"""T0 — HTTP GET with on-disk cache.

Level: 1 Code (plain download + file cache; one right answer).
Purpose: every source module (T1–T4) downloads through `fetch`, so every byte used by the tool
         has a URL and a retrieval timestamp (AGENTS.md: every claim traceable).
Inputs:  url, ttl (seconds), optional headers, force (skip cache), optional min_interval
         (polite per-host spacing between *live* requests, used by T1 for SEC's 10 req/s limit).
Outputs: FetchResult(content, url, retrieved_at, from_cache, stale).
Storage: <cache dir>/<sha256(url)[:32]>.bin  (body) and .json (url, retrieved_at, status).
         Cache dir = config.CACHE_DIR, overridable with `set_cache_dir()` (tests).
Failure: network error / HTTP error / timeout (30 s)
         - cached copy exists  -> return it with from_cache=True, stale=True (caller may flag it)
         - no cached copy      -> raise models.SourceError with url and reason.
"""
from __future__ import annotations

import hashlib
import json
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional
from urllib.parse import urlparse

import requests

from rdcf import config
from rdcf.models import SourceError

TIMEOUT_S = 30

_cache_dir: Path = Path(config.CACHE_DIR)
_last_request: dict[str, float] = {}     # host -> monotonic time of last live request
_lock = threading.Lock()


@dataclass
class FetchResult:
    content: bytes
    url: str
    retrieved_at: str          # ISO 8601 UTC timestamp of the download that produced `content`
    from_cache: bool
    stale: bool = False        # True if served from cache because the live request failed


def set_cache_dir(path: Path | str) -> None:
    """Override the cache directory (used by tests)."""
    global _cache_dir
    _cache_dir = Path(path)


def get_cache_dir() -> Path:
    return _cache_dir


def _paths(url: str) -> tuple[Path, Path]:
    key = hashlib.sha256(url.encode("utf-8")).hexdigest()[:32]
    return _cache_dir / f"{key}.bin", _cache_dir / f"{key}.json"


def _read_cached(url: str) -> Optional[FetchResult]:
    body, meta = _paths(url)
    if not (body.exists() and meta.exists()):
        return None
    try:
        info = json.loads(meta.read_text())
        return FetchResult(body.read_bytes(), url, info["retrieved_at"], from_cache=True)
    except (OSError, ValueError, KeyError):
        return None


def _age_seconds(retrieved_at: str) -> float:
    ts = datetime.fromisoformat(retrieved_at)
    return (datetime.now(timezone.utc) - ts).total_seconds()


def _throttle(url: str, min_interval: float) -> None:
    if min_interval <= 0:
        return
    host = urlparse(url).netloc
    with _lock:
        wait = _last_request.get(host, 0.0) + min_interval - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        _last_request[host] = time.monotonic()


def fetch(url: str, *, ttl: int, headers: dict | None = None, force: bool = False,
          min_interval: float = 0.0) -> FetchResult:
    """GET `url`, serving from the disk cache if younger than `ttl` seconds (unless force)."""
    cached = _read_cached(url)
    if cached is not None and not force and _age_seconds(cached.retrieved_at) < ttl:
        return cached

    try:
        _throttle(url, min_interval)
        resp = requests.get(url, headers=headers or {}, timeout=TIMEOUT_S)
        resp.raise_for_status()
        content = resp.content
    except requests.RequestException as exc:
        if cached is not None:
            cached.stale = True
            return cached
        raise SourceError(f"Could not download {url} ({type(exc).__name__}: {exc}) and no cached copy exists.") from exc

    retrieved_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    body, meta = _paths(url)
    _cache_dir.mkdir(parents=True, exist_ok=True)
    body.write_bytes(content)
    meta.write_text(json.dumps({"url": url, "retrieved_at": retrieved_at, "status": resp.status_code}))
    return FetchResult(content, url, retrieved_at, from_cache=False)
