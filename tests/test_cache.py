"""TTL + LRU cache behaviour, driven by an injected clock rather than sleeps."""

from __future__ import annotations

import pytest

from isochrone_service.cache import TTLCache


class Clock:
    """A manually advanced monotonic clock."""

    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


def test_hit_and_miss():
    cache: TTLCache[str, int] = TTLCache(maxsize=4, ttl=10.0, clock=Clock())
    assert cache.get("a") is None
    cache.set("a", 1)
    assert cache.get("a") == 1
    assert cache.stats.hits == 1
    assert cache.stats.misses == 1


def test_entries_expire():
    clock = Clock()
    cache: TTLCache[str, int] = TTLCache(maxsize=4, ttl=10.0, clock=clock)
    cache.set("a", 1)
    clock.advance(9.9)
    assert cache.get("a") == 1
    clock.advance(0.2)
    assert cache.get("a") is None
    assert cache.stats.expirations == 1
    assert len(cache) == 0


def test_lru_eviction_order():
    cache: TTLCache[str, int] = TTLCache(maxsize=2, ttl=100.0, clock=Clock())
    cache.set("a", 1)
    cache.set("b", 2)
    cache.get("a")  # 'a' is now the most recently used
    cache.set("c", 3)
    assert cache.get("b") is None
    assert cache.get("a") == 1
    assert cache.get("c") == 3
    assert cache.stats.evictions == 1


def test_overwriting_refreshes_the_ttl_and_the_position():
    clock = Clock()
    cache: TTLCache[str, int] = TTLCache(maxsize=2, ttl=10.0, clock=clock)
    cache.set("a", 1)
    clock.advance(8.0)
    cache.set("a", 2)
    clock.advance(5.0)
    assert cache.get("a") == 2


def test_contains_respects_expiry():
    clock = Clock()
    cache: TTLCache[str, int] = TTLCache(maxsize=2, ttl=5.0, clock=clock)
    cache.set("a", 1)
    assert "a" in cache
    clock.advance(6.0)
    assert "a" not in cache


def test_clear_keeps_statistics():
    cache: TTLCache[str, int] = TTLCache(maxsize=2, ttl=10.0, clock=Clock())
    cache.set("a", 1)
    cache.get("a")
    cache.clear()
    assert len(cache) == 0
    assert cache.stats.hits == 1


def test_purge_expired_reports_a_count():
    clock = Clock()
    cache: TTLCache[str, int] = TTLCache(maxsize=8, ttl=10.0, clock=clock)
    cache.set("a", 1)
    cache.set("b", 2)
    clock.advance(11.0)
    cache.set("c", 3)
    assert cache.purge_expired() == 2
    assert len(cache) == 1


def test_hit_rate():
    cache: TTLCache[str, int] = TTLCache(maxsize=4, ttl=10.0, clock=Clock())
    assert cache.stats.hit_rate == 0.0
    cache.set("a", 1)
    cache.get("a")
    cache.get("b")
    assert cache.stats.hit_rate == 0.5
    assert cache.stats.as_dict()["hit_rate"] == 0.5


@pytest.mark.parametrize(("maxsize", "ttl"), [(0, 10.0), (4, 0.0), (4, -1.0)])
def test_invalid_configuration_is_rejected(maxsize, ttl):
    with pytest.raises(ValueError):
        TTLCache(maxsize=maxsize, ttl=ttl)
