"""Shared, generic test helpers (offline by default).

- `fixtures_dir` fixture: path to tests/fixtures.
- `load_gz_json(path)`: load a gzipped JSON fixture.
- `tmp_cache` fixture: points the T0 cache at a temp dir for the test.
- `fake_fetch(monkeypatch, routes)`: replaces T0 `cache.fetch` so that a URL containing a route key
  is served the route's bytes (bytes or callable(url) -> bytes); unknown URLs raise SourceError.
- marker `live`: tests that hit the network; skipped unless `pytest --live`.
"""
from __future__ import annotations

import gzip
import json
from pathlib import Path
from typing import Callable, Union

import pytest

FIXTURES = Path(__file__).parent / "fixtures"


def pytest_addoption(parser):
    parser.addoption("--live", action="store_true", default=False, help="run tests marked live (network)")


def pytest_configure(config):
    config.addinivalue_line("markers", "live: hits the real network; skipped unless --live")


def pytest_collection_modifyitems(config, items):
    if config.getoption("--live"):
        return
    skip = pytest.mark.skip(reason="live test; run with --live")
    for item in items:
        if "live" in item.keywords:
            item.add_marker(skip)


@pytest.fixture
def fixtures_dir() -> Path:
    return FIXTURES


def load_gz_json(path: Union[str, Path]) -> dict:
    with gzip.open(path, "rt", encoding="utf-8") as f:
        return json.load(f)


@pytest.fixture
def tmp_cache(tmp_path):
    from rdcf.sources import cache
    old = cache.get_cache_dir()
    cache.set_cache_dir(tmp_path / "cache")
    yield tmp_path / "cache"
    cache.set_cache_dir(old)


def fake_fetch(monkeypatch, routes: dict[str, Union[bytes, Callable[[str], bytes]]],
               retrieved_at: str = "2026-12-09T12:00:00+00:00") -> list[str]:
    """Patch T0 fetch; returns the list of requested URLs (for assertions)."""
    from rdcf.models import SourceError
    from rdcf.sources import cache

    calls: list[str] = []

    def _fetch(url, *, ttl, headers=None, force=False, min_interval=0.0):
        calls.append(url)
        for key, body in routes.items():
            if key in url:
                content = body(url) if callable(body) else body
                return cache.FetchResult(content, url, retrieved_at, from_cache=True)
        raise SourceError(f"offline test: no fixture for {url}")

    monkeypatch.setattr(cache, "fetch", _fetch)
    return calls
