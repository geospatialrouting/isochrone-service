"""OSRM ``/table`` client.

OSRM answers one-to-many queries with the table service::

    GET /table/v1/{profile}/{lon,lat};{lon,lat};...?sources=0&annotations=duration

Deployments cap the matrix size with ``--max-table-size`` (100 by default), so
requests are split into chunks and the partial rows are stitched back together.
Because every chunk repeats the origin as coordinate 0, a chunk of size ``n``
sends ``n + 1`` coordinates — the client accounts for this so a configured chunk
size of 100 does not silently become a 101-coordinate request that the server
rejects.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

import httpx

from .base import LonLat, RoutingError, chunked, resolve_mode

#: Canonical mode -> OSRM profile name used in the request path.
OSRM_PROFILES = {"car": "driving", "bike": "cycling", "foot": "walking"}


class OSRMClient:
    """Travel times from an OSRM ``routed`` instance."""

    name = "osrm"

    def __init__(
        self,
        base_url: str,
        *,
        max_table_size: int = 100,
        timeout: float = 30.0,
        client: httpx.AsyncClient | None = None,
        profiles: dict[str, str] | None = None,
    ) -> None:
        """Create a client for the OSRM server at ``base_url``.

        Pass ``client`` to reuse an existing ``httpx.AsyncClient`` (connection
        pooling across requests, or a ``MockTransport`` in tests); the client is
        then owned by the caller and is not closed by :meth:`aclose`.
        """
        self.base_url = base_url.rstrip("/")
        self.max_table_size = max(1, max_table_size - 1)
        self.profiles = profiles or dict(OSRM_PROFILES)
        self._owns_client = client is None
        self._client = client or httpx.AsyncClient(timeout=timeout)

    async def durations(
        self, origin: LonLat, destinations: Sequence[LonLat], mode: str
    ) -> list[float | None]:
        """Return per-destination travel times in seconds, ``None`` where unroutable."""
        profile = resolve_mode(mode, self.profiles, self.name)
        out: list[float | None] = [None] * len(destinations)
        for offset, chunk in chunked(destinations, self.max_table_size):
            row = await self._table(origin, chunk, profile)
            out[offset : offset + len(chunk)] = row
        return out

    async def aclose(self) -> None:
        """Close the transport, unless it was supplied by the caller."""
        if self._owns_client:
            await self._client.aclose()

    async def _table(
        self, origin: LonLat, chunk: Sequence[LonLat], profile: str
    ) -> list[float | None]:
        coords = ";".join(f"{lon:.6f},{lat:.6f}" for lon, lat in (origin, *chunk))
        url = f"{self.base_url}/table/v1/{profile}/{coords}"
        params = {
            "sources": "0",
            "destinations": ";".join(str(i) for i in range(1, len(chunk) + 1)),
            "annotations": "duration",
        }
        try:
            response = await self._client.get(url, params=params)
        except httpx.HTTPError as exc:
            raise RoutingError(self.name, f"request to {self.base_url} failed: {exc}") from exc
        if response.status_code != 200:
            raise RoutingError(
                self.name,
                f"table request returned HTTP {response.status_code}: {response.text[:200]}",
            )
        return _parse_table(response.json(), len(chunk), self.name)


def _parse_table(payload: Any, expected: int, engine: str) -> list[float | None]:
    if not isinstance(payload, dict):
        raise RoutingError(engine, "table response was not a JSON object")
    code = payload.get("code")
    if code not in (None, "Ok"):
        raise RoutingError(engine, f"table response code {code!r}: {payload.get('message', '')}")
    durations = payload.get("durations")
    if not isinstance(durations, list) or not durations:
        raise RoutingError(engine, "table response contained no durations matrix")
    row = durations[0]
    if not isinstance(row, list) or len(row) != expected:
        raise RoutingError(
            engine,
            f"table response row had {len(row) if isinstance(row, list) else '?'} entries, "
            f"expected {expected}",
        )
    return [None if value is None else float(value) for value in row]
