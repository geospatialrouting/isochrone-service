"""Spherical geometry: distances, areas and a local map projection.

Isochrone work needs three things from the ellipsoid, and none of them justify a
PROJ dependency at the accuracy an isochrone can honestly claim:

* a distance function for the fake routing client and for sanity checks;
* an equal-ish-area planar frame to do the triangulation in, because Delaunay
  and alpha shapes are planar algorithms and running them on raw longitude and
  latitude stretches shapes badly away from the equator;
* a polygon area function, so a band can report how much ground it covers.

The sphere (mean Earth radius) is used throughout. Against WGS84 the error is
under about 0.3%, which is an order of magnitude smaller than the uncertainty
introduced by sampling density and by the routing engine's own speed model.
"""

from __future__ import annotations

import math

__all__ = [
    "EARTH_RADIUS_M",
    "AzimuthalEquidistant",
    "haversine_m",
    "polygon_area_m2",
    "ring_area_m2",
]

# IUGG mean radius, the conventional choice for spherical approximations.
EARTH_RADIUS_M = 6371008.8

LonLat = tuple[float, float]


def haversine_m(a: LonLat, b: LonLat) -> float:
    """Return the great-circle distance in metres between two ``(lon, lat)`` points."""
    lon1, lat1 = math.radians(a[0]), math.radians(a[1])
    lon2, lat2 = math.radians(b[0]), math.radians(b[1])
    dlon, dlat = lon2 - lon1, lat2 - lat1
    h = math.sin(dlat / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin(dlon / 2) ** 2
    return 2.0 * EARTH_RADIUS_M * math.asin(min(1.0, math.sqrt(h)))


class AzimuthalEquidistant:
    """Azimuthal equidistant projection centred on a chosen origin.

    Chosen over the usual "scale longitude by cos(latitude)" shortcut because it
    preserves distance *and* bearing from the centre exactly. That is precisely
    the structure of an isochrone — everything is measured outward from one
    origin — so sample rings stay circular and the alpha-shape radius keeps a
    consistent meaning in every direction, even at high latitude where the naive
    approximation visibly shears the shape.

    Distortion grows with distance from the centre (about 1% of tangential scale
    at 1000 km), which is far outside any realistic isochrone.
    """

    __slots__ = ("_cos_lat0", "_sin_lat0", "lat0", "lon0")

    def __init__(self, lon0: float, lat0: float) -> None:
        if not -180.0 <= lon0 <= 180.0:
            raise ValueError(f"longitude out of range: {lon0}")
        if not -90.0 <= lat0 <= 90.0:
            raise ValueError(f"latitude out of range: {lat0}")
        self.lon0 = lon0
        self.lat0 = lat0
        self._sin_lat0 = math.sin(math.radians(lat0))
        self._cos_lat0 = math.cos(math.radians(lat0))

    def forward(self, lon: float, lat: float) -> tuple[float, float]:
        """Project ``(lon, lat)`` in degrees to ``(x, y)`` metres east/north of the origin."""
        lam = math.radians(lon - self.lon0)
        phi = math.radians(lat)
        sin_phi, cos_phi = math.sin(phi), math.cos(phi)
        cos_c = self._sin_lat0 * sin_phi + self._cos_lat0 * cos_phi * math.cos(lam)
        cos_c = min(1.0, max(-1.0, cos_c))
        c = math.acos(cos_c)
        if c == 0.0:
            return (0.0, 0.0)
        k = c / math.sin(c)
        x = EARTH_RADIUS_M * k * cos_phi * math.sin(lam)
        y = (
            EARTH_RADIUS_M
            * k
            * (self._cos_lat0 * sin_phi - self._sin_lat0 * cos_phi * math.cos(lam))
        )
        return (x, y)

    def inverse(self, x: float, y: float) -> tuple[float, float]:
        """Unproject ``(x, y)`` metres back to ``(lon, lat)`` in degrees."""
        rho = math.hypot(x, y)
        if rho == 0.0:
            return (self.lon0, self.lat0)
        c = rho / EARTH_RADIUS_M
        sin_c, cos_c = math.sin(c), math.cos(c)
        lat = math.asin(
            min(1.0, max(-1.0, cos_c * self._sin_lat0 + y * sin_c * self._cos_lat0 / rho))
        )
        lon = math.radians(self.lon0) + math.atan2(
            x * sin_c, rho * self._cos_lat0 * cos_c - y * self._sin_lat0 * sin_c
        )
        return (math.degrees(lon), math.degrees(lat))


def ring_area_m2(ring: list[LonLat]) -> float:
    """Return the signed spherical area of a ``(lon, lat)`` ring, in square metres.

    Uses the discrete form of the spherical-excess (Green's theorem) integral::

        A = −R² / 2 · Σ (λ_{i+1} − λ_i) · (2 + sin φ_i + sin φ_{i+1})

    which is exact for polygons whose edges are meridians and parallels and
    accurate to well under a percent for the short great-circle edges an
    isochrone boundary is made of. The leading minus sign aligns the result with
    the planar shoelace convention — counter-clockwise rings are positive — so
    the caller can tell shells from holes without a separate planar test.
    """
    n = len(ring)
    if n < 3:
        return 0.0
    closed = ring if ring[0] == ring[-1] else [*ring, ring[0]]
    total = 0.0
    for i in range(len(closed) - 1):
        lon1, lat1 = closed[i]
        lon2, lat2 = closed[i + 1]
        dlon = math.radians(lon2 - lon1)
        # Keep edges on the short way round so an antimeridian crossing does not
        # wrap the whole sphere into the sum.
        if dlon > math.pi:
            dlon -= 2 * math.pi
        elif dlon < -math.pi:
            dlon += 2 * math.pi
        total += dlon * (2.0 + math.sin(math.radians(lat1)) + math.sin(math.radians(lat2)))
    return -total * EARTH_RADIUS_M * EARTH_RADIUS_M / 2.0


def polygon_area_m2(rings: list[list[LonLat]]) -> float:
    """Return the area of a GeoJSON polygon (shell first, then holes) in square metres.

    Hole areas are subtracted from the shell area. The result is clamped at zero
    because a hole larger than its shell can only come from malformed input, and
    a negative area would silently corrupt downstream statistics.
    """
    if not rings:
        return 0.0
    area = abs(ring_area_m2(rings[0]))
    for hole in rings[1:]:
        area -= abs(ring_area_m2(hole))
    return max(0.0, area)
