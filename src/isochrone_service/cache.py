"""An in-process TTL + LRU cache for computed isochrones.

Isochrones are expensive (one matrix query plus a triangulation) and highly
repetitive: a map UI re-requests the same origin every time a user toggles a
band, and dashboards poll the same handful of locations. Caching the *result*
keyed by the request parameters removes almost all of that load.

Two eviction rules are combined, because either alone is wrong here:

* **TTL**, because the underlying road network and the engine's traffic profile
  change; an isochrone is only true for a while.
* **LRU capacity**, because the key space is unbounded — any coordinate is a
  valid key — and an unbounded cache in a long-lived service is a memory leak
  with extra steps.

The implementation is intentionally synchronous and lock-free. It is only ever
touched from the event-loop thread, where no ``await`` occurs between the read
and the write, so there is no interleaving to protect against; adding a lock
would cost more than it buys. Deployments running multiple workers get one
cache per worker, which is fine for a cache and avoids requiring Redis.
"""

from __future__ import annotations

import time
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Generic, TypeVar

__all__ = ["CacheStats", "TTLCache"]

K = TypeVar("K")
V = TypeVar("V")


@dataclass
class CacheStats:
    """Counters exposed on ``/healthz`` so cache behaviour is observable in production."""

    hits: int = 0
    misses: int = 0
    evictions: int = 0
    expirations: int = 0

    @property
    def hit_rate(self) -> float:
        """Return hits / (hits + misses), or 0.0 before the first lookup."""
        total = self.hits + self.misses
        return round(self.hits / total, 4) if total else 0.0

    def as_dict(self) -> dict[str, Any]:
        """Return a JSON-serialisable snapshot of the counters."""
        return {
            "hits": self.hits,
            "misses": self.misses,
            "evictions": self.evictions,
            "expirations": self.expirations,
            "hit_rate": self.hit_rate,
        }


class TTLCache(Generic[K, V]):
    """A bounded mapping whose entries expire after ``ttl`` seconds."""

    def __init__(
        self,
        maxsize: int = 256,
        ttl: float = 300.0,
        *,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        """Create a cache holding at most ``maxsize`` entries for ``ttl`` seconds each.

        ``clock`` is injectable so tests can advance time without sleeping; it
        defaults to :func:`time.monotonic`, which — unlike wall-clock time —
        cannot jump backwards when NTP corrects the system clock and silently
        resurrect expired entries.
        """
        if maxsize < 1:
            raise ValueError("maxsize must be at least 1")
        if ttl <= 0:
            raise ValueError("ttl must be positive")
        self.maxsize = maxsize
        self.ttl = ttl
        self._clock = clock
        self._entries: OrderedDict[K, tuple[float, V]] = OrderedDict()
        self.stats = CacheStats()

    def __len__(self) -> int:
        return len(self._entries)

    def __contains__(self, key: object) -> bool:
        return self.get(key) is not None  # type: ignore[arg-type]

    def get(self, key: K) -> V | None:
        """Return the cached value, or ``None`` if absent or expired.

        Expired entries are removed on read rather than by a background sweep:
        the cost is paid by whoever would have been misled by the stale value,
        and there is no timer to leak when the service shuts down.
        """
        entry = self._entries.get(key)
        if entry is None:
            self.stats.misses += 1
            return None
        expires_at, value = entry
        if self._clock() >= expires_at:
            del self._entries[key]
            self.stats.expirations += 1
            self.stats.misses += 1
            return None
        self._entries.move_to_end(key)
        self.stats.hits += 1
        return value

    def set(self, key: K, value: V) -> None:
        """Store ``value``, evicting the least recently used entry if full."""
        if key in self._entries:
            del self._entries[key]
        self._entries[key] = (self._clock() + self.ttl, value)
        while len(self._entries) > self.maxsize:
            self._entries.popitem(last=False)
            self.stats.evictions += 1

    def clear(self) -> None:
        """Drop every entry, leaving the statistics counters intact."""
        self._entries.clear()

    def purge_expired(self) -> int:
        """Remove every expired entry and return how many were dropped.

        Useful for a periodic maintenance task in a service that caches many
        keys briefly and would otherwise hold their memory until each one is
        looked up again.
        """
        now = self._clock()
        stale = [key for key, (expires_at, _) in self._entries.items() if now >= expires_at]
        for key in stale:
            del self._entries[key]
        self.stats.expirations += len(stale)
        return len(stale)
