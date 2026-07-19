"""The isochrone pipeline: samples in, GeoJSON out.

Stages
------
1. **Project.** Build an azimuthal-equidistant frame centred on the origin so
   every later step can work in metres.
2. **Sample.** Lay a hexagonal lattice over the disc the largest budget could
   possibly reach (:mod:`isochrone_service.sampling`).
3. **Query.** Ask the routing client for the travel time to every sample. This
   is the only I/O in the pipeline and the only part that can fail slowly.
4. **Triangulate once.** One Delaunay triangulation of *all* samples serves
   every budget.
5. **Classify and hull.** For each budget, take the samples within it and
   extract the alpha shape restricted to those samples.
6. **Simplify, unproject, measure.** Douglas–Peucker in metres, convert rings
   back to lon/lat, compute geodesic area and shape statistics.

Why one triangulation for all bands
-----------------------------------
Because the reachable sample sets are *nested* — a sample reachable in 10
minutes is reachable in 20 — and the alpha filter is a fixed circumradius
threshold, the set of triangles kept for a short budget is a strict subset of
the set kept for a longer one. Sharing the triangulation therefore does more
than save work: it makes "each band is geometrically contained in the next"
a property of the construction rather than something to hope for and check.
The only thing that can perturb it is simplification, which is why the default
tolerance is a small fraction of the sample spacing.
"""

from __future__ import annotations

import math
import time
from collections.abc import Sequence
from dataclasses import dataclass, field
from statistics import median
from typing import Any

from .clients.base import LonLat, RoutingClient
from .geometry.alphashape import alpha_shape, suggest_alpha
from .geometry.delaunay import delaunay
from .geometry.polygons import Ring, close_ring, orient_ring, ring_contains_ring
from .geometry.simplify import simplify_ring
from .geometry.spherical import AzimuthalEquidistant, haversine_m, polygon_area_m2
from .sampling import plan_sampling, sample_destinations

__all__ = ["IsochroneOptions", "IsochroneResult", "compute_isochrone"]

#: A polygon is a shell ring followed by zero or more hole rings.
Polygon = list[Ring]


@dataclass(frozen=True)
class IsochroneOptions:
    """Everything that shapes one isochrone request, validated on construction."""

    budgets: tuple[float, ...]
    mode: str = "car"
    output: str = "cumulative"
    resolution: int = 20
    alpha_factor: float = 2.0
    simplify_tolerance_m: float | None = None
    max_samples: int = 4000
    max_speed_kmh: float | None = None
    min_area_m2: float = 0.0

    def __post_init__(self) -> None:
        if not self.budgets:
            raise ValueError("at least one time budget is required")
        if any(b <= 0 for b in self.budgets):
            raise ValueError("time budgets must be positive")
        if self.output not in ("cumulative", "bands"):
            raise ValueError("output must be 'cumulative' or 'bands'")
        if self.alpha_factor <= 0:
            raise ValueError("alpha_factor must be positive")
        if self.simplify_tolerance_m is not None and self.simplify_tolerance_m < 0:
            raise ValueError("simplify_tolerance_m must not be negative")
        if self.min_area_m2 < 0:
            raise ValueError("min_area_m2 must not be negative")
        object.__setattr__(self, "budgets", tuple(sorted(set(self.budgets))))


@dataclass
class IsochroneResult:
    """A GeoJSON ``FeatureCollection`` plus the numbers behind it."""

    feature_collection: dict[str, Any]
    stats: dict[str, Any] = field(default_factory=dict)

    def to_geojson(self) -> dict[str, Any]:
        """Return the feature collection, with run statistics attached as metadata.

        The stats live under a non-standard ``metadata`` member, which RFC 7946
        explicitly permits for foreign members and which every GeoJSON reader
        ignores safely.
        """
        return {**self.feature_collection, "metadata": self.stats}


async def compute_isochrone(
    client: RoutingClient,
    origin: LonLat,
    options: IsochroneOptions,
) -> IsochroneResult:
    """Compute isochrone bands for one origin.

    Raises :class:`~isochrone_service.clients.base.RoutingError` if the engine
    fails; every other failure mode (no reachable samples, a band too small to
    form a polygon) produces a valid but empty feature rather than an error,
    because "nothing is reachable in 60 seconds on foot" is a legitimate answer
    that callers should be able to render.
    """
    started = time.perf_counter()
    lon, lat = origin
    _validate_origin(lon, lat)

    projection = AzimuthalEquidistant(lon, lat)
    plan = plan_sampling(
        max(options.budgets),
        options.mode,
        options.resolution,
        max_samples=options.max_samples,
        max_speed_kmh=options.max_speed_kmh,
    )
    planar, geographic = sample_destinations(projection, plan)

    durations = await client.durations(origin, geographic, options.mode)
    if len(durations) != len(geographic):
        raise ValueError(
            f"routing client returned {len(durations)} durations for {len(geographic)} destinations"
        )

    triangulation = delaunay(planar)
    alpha = suggest_alpha(plan.spacing_m, options.alpha_factor)
    tolerance = (
        options.simplify_tolerance_m
        if options.simplify_tolerance_m is not None
        else plan.spacing_m / 4.0
    )

    ascending = list(options.budgets)
    planar_bands: list[list[Polygon]] = []
    reachable_counts: list[int] = []
    for budget in ascending:
        members = {i for i, d in enumerate(durations) if d is not None and d <= budget}
        reachable_counts.append(len(members))
        polygons = (
            alpha_shape(triangulation, alpha, members=members, min_area=options.min_area_m2)
            if len(members) >= 3
            else []
        )
        planar_bands.append(polygons)

    emitted = _to_rings(planar_bands) if options.output == "bands" else planar_bands

    features: list[dict[str, Any]] = []
    for index in reversed(range(len(ascending))):  # largest band first
        rings = _finalise(emitted[index], projection, tolerance)
        features.append(
            _feature(
                rings,
                budget=ascending[index],
                mode=options.mode,
                band_index=index,
                reachable=reachable_counts[index],
                total=len(geographic),
                output=options.output,
            )
        )

    finite = [d for d in durations if d is not None]
    stats: dict[str, Any] = {
        "origin": [lon, lat],
        "mode": options.mode,
        "engine": getattr(client, "name", "unknown"),
        "output": options.output,
        "budgets_seconds": list(ascending),
        "samples_requested": len(geographic),
        "samples_routed": len(finite),
        "sampling": {
            "radius_m": round(plan.radius_m, 1),
            "spacing_m": round(plan.spacing_m, 1),
            "rings": plan.rings,
            "alpha_m": round(alpha, 1),
            "simplify_tolerance_m": round(tolerance, 2),
        },
        "durations_seconds": {
            "min": round(min(finite), 1) if finite else None,
            "median": round(median(finite), 1) if finite else None,
            "max": round(max(finite), 1) if finite else None,
        },
        "elapsed_ms": round((time.perf_counter() - started) * 1000.0, 2),
    }
    return IsochroneResult({"type": "FeatureCollection", "features": features}, stats)


def _validate_origin(lon: float, lat: float) -> None:
    if not math.isfinite(lon) or not math.isfinite(lat):
        raise ValueError("origin coordinates must be finite numbers")
    if not -180.0 <= lon <= 180.0:
        raise ValueError(f"origin longitude {lon} is outside [-180, 180]")
    if not -90.0 <= lat <= 90.0:
        raise ValueError(f"origin latitude {lat} is outside [-90, 90]")


def _to_rings(bands: list[list[Polygon]]) -> list[list[Polygon]]:
    """Convert nested cumulative polygons into non-overlapping ring bands.

    Because band *i-1* is geometrically contained in band *i*, the ring between
    them is simply band *i* with band *i-1*'s shells punched into it as holes —
    no general polygon boolean operation is needed, which is the whole reason
    the pipeline shares one triangulation across budgets.
    """
    out: list[list[Polygon]] = [bands[0]]
    for index in range(1, len(bands)):
        inner_shells = [polygon[0] for polygon in bands[index - 1]]
        band: list[Polygon] = []
        for polygon in bands[index]:
            shell, holes = polygon[0], list(polygon[1:])
            for inner in inner_shells:
                if ring_contains_ring(shell, inner):
                    holes.append(orient_ring(inner, counter_clockwise=False))
            band.append([shell, *holes])
        out.append(band)
    return out


def _finalise(
    polygons: list[Polygon],
    projection: AzimuthalEquidistant,
    tolerance: float,
) -> list[list[list[LonLat]]]:
    """Simplify planar rings, unproject them and enforce the GeoJSON winding rule."""
    result: list[list[list[LonLat]]] = []
    for polygon in polygons:
        rings: list[list[LonLat]] = []
        for position, ring in enumerate(polygon):
            reduced = simplify_ring(close_ring(ring), tolerance)
            if len(reduced) < 4:
                continue
            oriented = orient_ring(reduced[:-1], counter_clockwise=(position == 0))
            geo = [projection.inverse(x, y) for x, y in oriented]
            rings.append(close_ring(geo))
        if rings:
            result.append(rings)
    return result


def _feature(
    polygons: list[list[list[LonLat]]],
    *,
    budget: float,
    mode: str,
    band_index: int,
    reachable: int,
    total: int,
    output: str,
) -> dict[str, Any]:
    area = sum(polygon_area_m2(rings) for rings in polygons)
    perimeter = sum(_ring_perimeter_m(rings[0]) for rings in polygons)
    geometry: dict[str, Any] | None
    if not polygons:
        geometry = None
    elif len(polygons) == 1:
        geometry = {"type": "Polygon", "coordinates": [[list(p) for p in r] for r in polygons[0]]}
    else:
        geometry = {
            "type": "MultiPolygon",
            "coordinates": [[[list(p) for p in r] for r in rings] for rings in polygons],
        }
    return {
        "type": "Feature",
        "geometry": geometry,
        "properties": {
            "band_index": band_index,
            "budget_seconds": budget,
            "budget_minutes": round(budget / 60.0, 2),
            "mode": mode,
            "output": output,
            "area_m2": round(area, 1),
            "area_km2": round(area / 1e6, 4),
            "perimeter_m": round(perimeter, 1),
            "equivalent_radius_m": round(math.sqrt(area / math.pi), 1) if area > 0 else 0.0,
            "compactness": _compactness(area, perimeter),
            "components": len(polygons),
            "holes": sum(len(rings) - 1 for rings in polygons),
            "reachable_samples": reachable,
            "sample_share": round(reachable / total, 4) if total else 0.0,
        },
    }


def _ring_perimeter_m(ring: Sequence[LonLat]) -> float:
    return sum(haversine_m(ring[i], ring[i + 1]) for i in range(len(ring) - 1))


def _compactness(area: float, perimeter: float) -> float:
    """Polsby–Popper compactness: 1.0 for a circle, towards 0 for a ragged shape.

    A useful one-number sanity check on an isochrone: a value near 1 usually
    means the sampling never hit an obstacle, while a very low value suggests
    either genuine fragmentation or an alpha radius set too small.
    """
    if area <= 0 or perimeter <= 0:
        return 0.0
    return round(min(1.0, 4.0 * math.pi * area / (perimeter * perimeter)), 4)
