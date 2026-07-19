"""Alpha shapes (concave hulls) extracted from a Delaunay triangulation.

A convex hull is the wrong shape for an isochrone: real reachable areas have
fjords along motorways, notches where a river has no bridge, and genuine holes
where a park or a restricted zone cannot be entered. The alpha shape is the
standard fix and is almost free once a Delaunay triangulation exists.

Definition used here
--------------------
Given a Delaunay triangulation and a radius ``alpha``, keep every triangle whose
circumradius is at most ``alpha`` and discard the rest. The kept triangles form
a region; its boundary consists of exactly those edges shared by one kept
triangle rather than two. As ``alpha`` grows the shape inflates towards the
convex hull (``alpha = inf`` *is* the convex hull); as it shrinks the shape
erodes and eventually falls apart into disconnected fragments.

Choosing ``alpha`` is the whole game. For a grid sampled at spacing ``s``, the
largest circumradius of a "legitimate" triangle is about ``s / sqrt(2)``, so a
useful alpha is a small multiple of the sample spacing — see
:func:`suggest_alpha`. Too small and the isochrone develops holes that are
sampling artefacts rather than real obstacles; too large and genuine concavity
is smoothed away.

Complexity
----------
*O(t)* in the number of triangles for the filter and boundary extraction, plus
the ring assembly in :mod:`isochrone_service.geometry.polygons`, which is
*O(e log e)*-ish in the number of boundary edges. The triangulation dominates.
"""

from __future__ import annotations

import math
from collections.abc import Iterable

from .delaunay import Triangulation
from .polygons import Ring, assemble_rings, build_polygons
from .predicates import circumcircle

__all__ = ["alpha_shape", "boundary_edges", "suggest_alpha"]


def suggest_alpha(spacing: float, factor: float = 2.0) -> float:
    """Return a default alpha radius for points sampled at ``spacing`` metres apart.

    ``factor`` trades detail for robustness. Values near 1.2 hug the samples
    tightly and are prone to spurious holes; values above 3 approach the convex
    hull. The default of 2.0 keeps real concavities (a coastline, a motorway
    corridor) while tolerating the mild irregularity that snapping sample points
    to the road network introduces.
    """
    if spacing <= 0:
        raise ValueError("spacing must be positive")
    if factor <= 0:
        raise ValueError("factor must be positive")
    return spacing * factor


def boundary_edges(
    triangulation: Triangulation,
    keep: Iterable[tuple[int, int, int]],
) -> list[tuple[int, int]]:
    """Return the directed boundary edges of the region covered by ``keep``.

    Each kept triangle contributes its three edges in counter-clockwise order.
    Edges interior to the region appear once in each direction and cancel; what
    survives is the boundary, oriented so the region lies to its left.
    """
    directed: set[tuple[int, int]] = set()
    for a, b, c in keep:
        directed.update(((a, b), (b, c), (c, a)))
    return [(u, v) for (u, v) in directed if (v, u) not in directed]


def alpha_shape(
    triangulation: Triangulation,
    alpha: float,
    *,
    members: set[int] | None = None,
    min_area: float = 0.0,
) -> list[list[Ring]]:
    """Return the alpha shape as a list of GeoJSON-style polygons (shell + holes).

    ``members`` restricts the shape to triangles all of whose vertices belong to
    the given point-index set — this is how one triangulation of *all* sample
    points serves every time budget at once, which both saves work and
    guarantees that the bands share edges instead of crossing each other.

    ``alpha`` is a circumradius threshold in the same units as the point
    coordinates (metres, in this service). Pass ``math.inf`` for the convex hull.
    Rings whose absolute planar area is at most ``min_area`` are discarded.

    Returns an empty list when nothing survives the filter, which is the correct
    answer for a time budget too small to reach any sample.
    """
    if alpha <= 0:
        raise ValueError("alpha must be positive")

    pts = triangulation.points
    kept: list[tuple[int, int, int]] = []
    for tri in triangulation.triangles:
        a, b, c = tri
        if members is not None and not (a in members and b in members and c in members):
            continue
        if math.isinf(alpha):
            kept.append(tri)
            continue
        circle = circumcircle(pts[a], pts[b], pts[c])
        if circle is not None and circle[2] <= alpha:
            kept.append(tri)

    if not kept:
        return []
    rings = assemble_rings(boundary_edges(triangulation, kept), pts)
    return build_polygons(rings, min_area=min_area)
