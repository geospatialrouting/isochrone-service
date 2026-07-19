"""A deterministic, offline routing engine.

The test suite must never touch the network, and demos must work before anyone
has an OSRM extract on disk. :class:`FakeClient` fills both roles: travel time
is great-circle distance divided by a fixed speed, adjusted by a list of
:class:`Barrier` rectangles.

Barriers exist because a straight-line engine only ever produces circles, and a
circle exercises none of the interesting geometry. With barriers the same code
path produces:

* **concave** shapes — a barrier that adds a detour penalty pushes the reachable
  boundary inward wherever the direct line crosses it, carving a notch;
* **holed** shapes — an impassable barrier fully inside the reachable radius
  becomes an interior ring, exactly like a lake or a restricted zone;
* **unreachable** destinations — ``None`` entries, so partial-failure and
  "no samples in this band" paths get exercised too.

Everything is a pure function of the inputs, so results are reproducible and
tests can assert on exact numbers.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass

from ..geometry.spherical import haversine_m
from .base import LonLat, RoutingError, resolve_mode

#: Canonical mode -> default speed in km/h for the synthetic engine.
FAKE_SPEEDS_KMH = {"car": 40.0, "bike": 15.0, "foot": 4.8}


@dataclass(frozen=True)
class Barrier:
    """An axis-aligned lon/lat rectangle that obstructs travel.

    ``impassable`` barriers make any destination *inside* them unreachable and,
    by default, also block routes that would cross them. A barrier with
    ``impassable=False`` and a positive ``penalty_s`` instead models a slow
    crossing — a bridge queue, a ferry — which is what produces realistic
    concave lobes rather than hard cut-offs.
    """

    min_lon: float
    min_lat: float
    max_lon: float
    max_lat: float
    impassable: bool = True
    penalty_s: float = 0.0

    def __post_init__(self) -> None:
        if self.min_lon >= self.max_lon or self.min_lat >= self.max_lat:
            raise ValueError("barrier bounds must satisfy min < max on both axes")
        if self.penalty_s < 0:
            raise ValueError("barrier penalty must not be negative")

    def contains(self, point: LonLat) -> bool:
        """Return whether ``point`` lies within the barrier rectangle."""
        lon, lat = point
        return self.min_lon <= lon <= self.max_lon and self.min_lat <= lat <= self.max_lat

    def crosses(self, a: LonLat, b: LonLat) -> bool:
        """Return whether the segment ``a -> b`` intersects the rectangle.

        Uses the Liang–Barsky parametric clip: walk the four half-planes of the
        rectangle, narrowing the admissible parameter interval; a non-empty
        interval means the segment enters the box.
        """
        x0, y0 = a
        dx, dy = b[0] - x0, b[1] - y0
        t0, t1 = 0.0, 1.0
        for p, q in (
            (-dx, x0 - self.min_lon),
            (dx, self.max_lon - x0),
            (-dy, y0 - self.min_lat),
            (dy, self.max_lat - y0),
        ):
            if p == 0.0:
                if q < 0.0:
                    return False  # parallel to this edge and outside the slab
                continue
            t = q / p
            if p < 0.0:
                if t > t1:
                    return False
                t0 = max(t0, t)
            else:
                if t < t0:
                    return False
                t1 = min(t1, t)
        return t0 <= t1


class FakeClient:
    """Offline routing engine: haversine distance at a fixed speed, plus barriers."""

    name = "fake"

    def __init__(
        self,
        *,
        speeds_kmh: dict[str, float] | None = None,
        barriers: Sequence[Barrier] = (),
        max_range_m: float | None = None,
        detour_factor: float = 1.0,
    ) -> None:
        """Configure the synthetic engine.

        ``detour_factor`` scales every distance to stand in for the fact that
        road networks are not straight lines; 1.3 is a realistic urban value.
        ``max_range_m`` makes everything beyond a radius unreachable, which is a
        blunt way to test the "no samples in this band" path.
        """
        if detour_factor <= 0:
            raise ValueError("detour_factor must be positive")
        self.speeds_kmh = dict(speeds_kmh or FAKE_SPEEDS_KMH)
        if any(speed <= 0 for speed in self.speeds_kmh.values()):
            raise ValueError("speeds must be positive")
        self.barriers = list(barriers)
        self.max_range_m = max_range_m
        self.detour_factor = detour_factor
        self.calls: list[int] = []  # chunk sizes seen, for chunking assertions

    async def durations(
        self, origin: LonLat, destinations: Sequence[LonLat], mode: str
    ) -> list[float | None]:
        """Return synthetic travel times, ``None`` for destinations behind a barrier."""
        speed_kmh = resolve_mode(mode, self.speeds_kmh, self.name)
        if not math.isfinite(speed_kmh) or speed_kmh <= 0:
            raise RoutingError(self.name, f"invalid speed for mode {mode!r}")
        self.calls.append(len(destinations))
        speed_ms = speed_kmh / 3.6
        out: list[float | None] = []
        for destination in destinations:
            out.append(self._duration(origin, destination, speed_ms))
        return out

    async def aclose(self) -> None:
        """No transport to release; present so the client satisfies the protocol."""

    def _duration(self, origin: LonLat, destination: LonLat, speed_ms: float) -> float | None:
        distance = haversine_m(origin, destination) * self.detour_factor
        if self.max_range_m is not None and distance > self.max_range_m:
            return None
        penalty = 0.0
        for barrier in self.barriers:
            if barrier.contains(destination):
                return None
            if barrier.crosses(origin, destination):
                if barrier.impassable:
                    return None
                penalty += barrier.penalty_s
        return distance / speed_ms + penalty
