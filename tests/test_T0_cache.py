"""T0 cache tests: miss -> download, hit, TTL expiry, force, stale fallback, error without cache."""
import json
from datetime import datetime, timedelta, timezone

import pytest
import requests

from rdcf.models import SourceError
from rdcf.sources import cache

URL = "https://example.test/data.csv"


class _Resp:
    def __init__(self, body: bytes, status: int = 200):
        self.content, self.status_code = body, status

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(f"{self.status_code}")


@pytest.fixture
def net(monkeypatch):
    """Fake requests.get; set net.body / net.fail; net.calls counts live requests."""
    class Net:
        body, fail, calls, headers = b"v1", False, 0, None
    n = Net()

    def get(url, headers=None, timeout=None):
        n.calls += 1
        n.headers = headers
        assert timeout == 30
        if n.fail:
            raise requests.ConnectionError("offline")
        return _Resp(n.body)
    monkeypatch.setattr(cache.requests, "get", get)
    return n


def _age_cache(url, seconds):
    _, meta = cache._paths(url)
    info = json.loads(meta.read_text())
    info["retrieved_at"] = (datetime.now(timezone.utc) - timedelta(seconds=seconds)).isoformat()
    meta.write_text(json.dumps(info))


def test_miss_then_hit(tmp_cache, net):
    r1 = cache.fetch(URL, ttl=3600, headers={"User-Agent": "x"})
    assert (r1.content, r1.from_cache, r1.url) == (b"v1", False, URL)
    assert net.headers == {"User-Agent": "x"}
    datetime.fromisoformat(r1.retrieved_at)
    net.body = b"v2"
    r2 = cache.fetch(URL, ttl=3600)
    assert (r2.content, r2.from_cache, r2.stale, net.calls) == (b"v1", True, False, 1)
    assert r2.retrieved_at == r1.retrieved_at


def test_ttl_expiry_and_force(tmp_cache, net):
    cache.fetch(URL, ttl=3600)
    _age_cache(URL, 7200)
    net.body = b"v2"
    r = cache.fetch(URL, ttl=3600)
    assert (r.content, r.from_cache, net.calls) == (b"v2", False, 2)
    net.body = b"v3"
    assert cache.fetch(URL, ttl=3600, force=True).content == b"v3"
    assert net.calls == 3


def test_stale_fallback_on_network_error(tmp_cache, net):
    cache.fetch(URL, ttl=3600)
    _age_cache(URL, 7200)
    net.fail = True
    r = cache.fetch(URL, ttl=3600)
    assert (r.content, r.from_cache, r.stale) == (b"v1", True, True)


def test_http_error_falls_back_to_stale(tmp_cache, monkeypatch, net):
    cache.fetch(URL, ttl=3600)
    monkeypatch.setattr(cache.requests, "get", lambda *a, **k: _Resp(b"", 503))
    r = cache.fetch(URL, ttl=3600, force=True)
    assert r.stale and r.content == b"v1"


def test_network_error_without_cache_raises(tmp_cache, net):
    net.fail = True
    with pytest.raises(SourceError, match="no cached copy"):
        cache.fetch(URL, ttl=3600)
