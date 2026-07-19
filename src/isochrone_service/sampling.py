"""Destination sampling: where to ask the routing engine about.

An isochrone is reconstructed from travel times to a cloud of probe points, so
the sampling pattern decides both the cost of the query and the fidelity of the
answer. Two properties matter:

**Uniform density.** The alpha-shape radius is a single number, so the sample
spacing must be the same everywhere or the shape will develop artificial holes
in sparse regions and lose detail in dense ones. A hexagonal lattice packs
points at uniform spacing more evenly than a square grid (each point has six
equidistant neighbours instead of four plus four further ones), which is why the
grid here is hexagonal. Sampling happens in the local azimuthal-equidistant
frame, so "equal spacing" means equal ground distance, not equal degrees — the
distinction is worth several percent of area by the time you reach Scandinavia.

**A radius that is large enough but not much larger.** The reachable set can
never extend past ``free-flow speed x largest budget``, so that product bounds
the disc. Sampling further wastes matrix cells; sampling less clips the
isochrone silently, which is the worse failure, so a small safety margin is
applied.

The number of samples grows with the square of the resolution, and the matrix
cost grows with the number of samples, so ``resolution`` is the main
cost/quality dial the API exposes.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from .clients.base import MODE_MAX_SPEED_KMH, LonLat
from .geometry.spherical import AzimuthalEquidistant

__all__ = ["SamplePlan", "hex_disc", "plan_sampling", "sample_destinations"]

# Points per unit area of a hexagonal lattice with spacing s is 2/(sqrt(3) s^2);
# over a disc of radius r that is (2 pi / sqrt(3)) (r/s)^2 ~= 3.63 (r/s)^2.
_HEX_DENSITY = 2.0 * math.pi / math.sqrt(3.0)

# Never sample finer than this: below it the routing engine's own snapping
# tolerance dominates and the extra points buy nothing but matrix cells.
_MIN_SPACING_M = 25.0

# Safety margin on the radius bound, covering downhill cycling, motorway speed
# limits above the assumed free-flow value, and similar surprises.
_RADIUS_MARGIN = 1.08


@dataclass(frozen=True)
class SamplePlan:
    """The sampling geometry chosen for one isochrone request."""

    radius_m: float
    spacing_m: float
    count: int

    @property
    def rings(self) -> int:
        """Approximate number of lattice rings between the origin and the rim."""
        return max(1, round(self.radius_m / self.spacing_m))


def plan_sampling(
    max_budget_s: float,
    mode: str,
    resolution: int,
    *,
    max_samples: int = 4000,
    max_speed_kmh: float | None = None,
) -> SamplePlan:
    """Choose a sampling radius and spacing for the largest time budget.

    ``resolution`` is the number of lattice rings requested between the origin
    and the rim; the sample count is roughly ``3.63 * resolution**2``. If that
    would exceed ``max_samples`` the spacing is coarsened until it fits, so a
    caller can never turn a single request into an unbounded matrix job — the
    request degrades in quality instead of being rejected.

    ``max_speed_kmh`` overrides the free-flow speed assumption, which is worth
    doing for e-bikes, mopeds, or a driving profile tuned to congested speeds.
    """
    if max_budget_s <= 0:
        raise ValueError("time budget must be positive")
    if resolution < 4:
        raise ValueError("resolution must be at least 4")
    if max_samples < 32:
        raise ValueError("max_samples must be at least 32")

    speed_kmh = max_speed_kmh if max_speed_kmh is not None else MODE_MAX_SPEED_KMH.get(mode)
    if speed_kmh is None:
        raise ValueError(f"no free-flow speed known for mode {mode!r}; pass max_speed_kmh")
    if speed_kmh <= 0:
        raise ValueError("max_speed_kmh must be positive")

    radius = (speed_kmh / 3.6) * max_budget_s * _RADIUS_MARGIN
    spacing = max(radius / resolution, _MIN_SPACING_M)

    estimated = _HEX_DENSITY * (radius / spacing) ** 2
    if estimated > max_samples:
        spacing = radius * math.sqrt(_HEX_DENSITY / max_samples)
        estimated = _HEX_DENSITY * (radius / spacing) ** 2
    return SamplePlan(radius_m=radius, spacing_m=spacing, count=int(estimated))


def hex_disc(radius_m: float, spacing_m: float) -> list[tuple[float, float]]:
    """Return hexagonal-lattice points filling a disc, in planar metres.

    The origin ``(0, 0)`` is always the first point: it is trivially reachable
    and anchors the smallest band, which would otherwise be empty for budgets
    below one sample spacing of travel.
    """
    if radius_m <= 0:
        raise ValueError("radius must be positive")
    if spacing_m <= 0:
        raise ValueError("spacing must be positive")

    row_height = spacing_m * math.sqrt(3.0) / 2.0
    rows = math.ceil(radius_m / row_height)
    points: list[tuple[float, float]] = [(0.0, 0.0)]
    r2 = radius_m * radius_m
    for j in range(-rows, rows + 1):
        y = j * row_height
        offset = (spacing_m / 2.0) if j % 2 else 0.0
        half = math.ceil((radius_m + spacing_m) / spacing_m)
        for i in range(-half, half + 1):
            x = i * spacing_m + offset
            if x == 0.0 and y == 0.0:
                continue
            if x * x + y * y <= r2:
                points.append((x, y))
    return points


def sample_destinations(
    projection: AzimuthalEquidistant, plan: SamplePlan
) -> tuple[list[tuple[float, float]], list[LonLat]]:
    """Return the planar sample points and their geographic counterparts.

    Both lists share an index, which is the contract the rest of the pipeline
    relies on: the triangulation works on the planar points while the routing
    engine works on the geographic ones, and travel times come back positionally.
    """
    planar = hex_disc(plan.radius_m, plan.spacing_m)
    geographic = [projection.inverse(x, y) for x, y in planar]
    return planar, geographic
