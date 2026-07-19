"""Pure-Python computational geometry backing the isochrone pipeline.

Nothing in this package imports a third-party library. The modules are layered:

``predicates``
    Adaptive exact orientation and in-circle tests.
``delaunay``
    Bowyer–Watson incremental triangulation built on those predicates.
``alphashape``
    Concave-hull extraction from a triangulation.
``polygons``
    Ring assembly, orientation, containment, GeoJSON polygon construction.
``simplify``
    Ramer–Douglas–Peucker vertex reduction.
``spherical``
    Distances, a local azimuthal-equidistant projection and geodesic areas.

Everything above ``spherical`` works in a planar metric frame; converting to and
from geographic coordinates is the projection's job and happens exactly once at
each end of the pipeline.
"""

from .alphashape import alpha_shape, suggest_alpha
from .delaunay import Triangulation, delaunay
from .polygons import build_polygons, point_in_ring, ring_contains_ring, signed_area
from .simplify import simplify, simplify_ring
from .spherical import (
    EARTH_RADIUS_M,
    AzimuthalEquidistant,
    haversine_m,
    polygon_area_m2,
    ring_area_m2,
)

__all__ = [
    "EARTH_RADIUS_M",
    "AzimuthalEquidistant",
    "Triangulation",
    "alpha_shape",
    "build_polygons",
    "delaunay",
    "haversine_m",
    "point_in_ring",
    "polygon_area_m2",
    "ring_area_m2",
    "ring_contains_ring",
    "signed_area",
    "simplify",
    "simplify_ring",
    "suggest_alpha",
]
