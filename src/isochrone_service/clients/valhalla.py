"""Valhalla ``/sources_to_targets`` client.

Valhalla exposes one-to-many matrices as a POST with a JSON body::

    {"sources": [{"lat": .., "lon": ..}],
     "targets": [...],
     "costing": "auto"}

and answers with ``sources_to_targets[0]``, one entry per target carrying
``time`` in seconds (``null`` when no route exists). Valhalla instances are
usually configured with a hard cap on matrix size in
``service_limits.<costing>.max_matrix_distance`` and a separate action limit, so
the same chunking discipline as the OSRM client applies.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

import httpx

from .base import LonLat, RoutingError, chunked, resolve_mode

#: Canonical mode -> Valhalla costing model.
VALHALLA_COSTING = {"car": "auto", "bike": "bicycle", "foot": "pedestrian"}


class ValhallaClient:
    """Travel times from a Valhalla routing service."""

    name = "valhalla"

    def __init__(
        self,
        base_url: str,
        *,
        max_table_size: int = 100,
        timeout: float = 30.0,
        client: httpx.AsyncClient | None = None,
        costing: dict[str, str] | None = None,
        costing_options: dict[str, Any] | None = None,
    ) -> None:
        """Create a client for the Valhalla service at ``base_url``.

        ``costing_options`` is passed through untouched, which is how callers
        reach Valhalla-specific tuning (``{"pedestrian": {"walking_speed": 4.5}}``)
        without this module needing to know the schema.
        """
        self.base_url = base_url.rstrip("/")
        self.max_table_size = max(1, max_table_size)
        self.costing = costing or dict(VALHALLA_COSTING)
        self.costing_options = costing_options or {}
        self._owns_client = client is None
        self._client = client or httpx.AsyncClient(timeout=timeout)

    async def durations(
        self, origin: LonLat, destinations: Sequence[LonLat], mode: str
    ) -> list[float | None]:
        """Return per-destination travel times in seconds, ``None`` where unroutable."""
        costing = resolve_mode(mode, self.costing, self.name)
        out: list[float | None] = [None] * len(destinations)
        for offset, chunk in chunked(destinations, self.max_table_size):
            row = await self._matrix(origin, chunk, costing)
            out[offset : offset + len(chunk)] = row
        return out

    async def aclose(self) -> None:
        """Close the transport, unless it was supplied by the caller."""
        if self._owns_client:
            await self._client.aclose()

    async def _matrix(
        self, origin: LonLat, chunk: Sequence[LonLat], costing: str
    ) -> list[float | None]:
        body: dict[str, Any] = {
            "sources": [{"lon": origin[0], "lat": origin[1]}],
            "targets": [{"lon": lon, "lat": lat} for lon, lat in chunk],
            "costing": costing,
        }
        if self.costing_options:
            body["costing_options"] = self.costing_options
        try:
            response = await self._client.post(f"{self.base_url}/sources_to_targets", json=body)
        except httpx.HTTPError as exc:
            raise RoutingError(self.name, f"request to {self.base_url} failed: {exc}") from exc
        if response.status_code != 200:
            raise RoutingError(
                self.name,
                f"matrix request returned HTTP {response.status_code}: {response.text[:200]}",
            )
        return _parse_matrix(response.json(), len(chunk), self.name)


def _parse_matrix(payload: Any, expected: int, engine: str) -> list[float | None]:
    if not isinstance(payload, dict):
        raise RoutingError(engine, "matrix response was not a JSON object")
    if "error" in payload:
        raise RoutingError(engine, str(payload["error"]))
    rows = payload.get("sources_to_targets")
    if not isinstance(rows, list) or not rows:
        raise RoutingError(engine, "matrix response contained no sources_to_targets")
    row = rows[0]
    if not isinstance(row, list) or len(row) != expected:
        raise RoutingError(
            engine,
            f"matrix row had {len(row) if isinstance(row, list) else '?'} entries, "
            f"expected {expected}",
        )
    out: list[float | None] = []
    for entry in row:
        if not isinstance(entry, dict):
            raise RoutingError(engine, "matrix entry was not a JSON object")
        time = entry.get("time")
        out.append(None if time is None else float(time))
    return out
