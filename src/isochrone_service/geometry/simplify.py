"""Polyline and ring simplification (Ramer–Douglas–Peucker).

An isochrone built from a few thousand sample points has a boundary with
thousands of vertices, most of which say nothing: a straight-ish stretch of
alpha-shape boundary is a staircase of grid-spaced segments. Simplifying before
serialisation typically removes 70–90% of the coordinates with no visible change
to the polygon, which matters a great deal when the payload is being drawn in a
browser or stored per request in a cache.

Algorithm
---------
Douglas–Peucker keeps the first and last vertex, finds the vertex furthest from
the chord joining them, and recurses on both halves if that distance exceeds the
tolerance — otherwise the whole span collapses to the chord. Implemented
iteratively with an explicit stack so that a pathological ring cannot blow the
Python recursion limit.

Complexity is *O(n log n)* on typical data and *O(n²)* in the worst case. The
result is *idempotent*: simplifying an already-simplified line with the same
tolerance is a no-op, because every surviving vertex was, by construction,
further than the tolerance from its chord.
"""

from __future__ import annotations

from .predicates import Point

__all__ = ["perpendicular_distance", "simplify", "simplify_ring"]


def perpendicular_distance(point: Point, start: Point, end: Point) -> float:
    """Return the distance from ``point`` to the segment ``start -> end``.

    Degenerate segments (``start == end``) fall back to point-to-point distance,
    which keeps the recursion well defined for rings that double back on
    themselves.
    """
    px, py = point
    x1, y1 = start
    x2, y2 = end
    dx, dy = x2 - x1, y2 - y1
    if dx == 0.0 and dy == 0.0:
        return ((px - x1) ** 2 + (py - y1) ** 2) ** 0.5
    t = ((px - x1) * dx + (py - y1) * dy) / (dx * dx + dy * dy)
    t = min(1.0, max(0.0, t))
    cx, cy = x1 + t * dx, y1 + t * dy
    return ((px - cx) ** 2 + (py - cy) ** 2) ** 0.5


def simplify(points: list[Point], tolerance: float) -> list[Point]:
    """Simplify an open polyline, preserving its first and last vertex.

    A non-positive ``tolerance`` returns the input unchanged, so callers can
    disable simplification by configuration without a special case.
    """
    if tolerance <= 0 or len(points) < 3:
        return list(points)

    keep = [False] * len(points)
    keep[0] = keep[-1] = True
    stack = [(0, len(points) - 1)]
    while stack:
        first, last = stack.pop()
        if last <= first + 1:
            continue
        furthest, best = -1, tolerance
        for i in range(first + 1, last):
            d = perpendicular_distance(points[i], points[first], points[last])
            if d > best:
                furthest, best = i, d
        if furthest != -1:
            keep[furthest] = True
            stack.append((first, furthest))
            stack.append((furthest, last))
    return [p for p, k in zip(points, keep, strict=True) if k]


def simplify_ring(ring: list[Point], tolerance: float) -> list[Point]:
    """Simplify a closed ring, returning a closed ring.

    Running plain Douglas–Peucker on a ring would pin whichever vertex happens
    to be first, distorting the shape near that arbitrary point. Instead the
    ring is cut at two anchors — vertex 0 and the vertex furthest from it — and
    each half is simplified independently, so no single vertex is privileged.

    Rings that would collapse below three distinct vertices are returned
    unchanged rather than degenerating into an invalid polygon.
    """
    if len(ring) < 4:
        return list(ring)
    opened = ring[:-1] if ring[0] == ring[-1] else list(ring)
    if len(opened) < 4:
        return [*opened, opened[0]]

    anchor = opened[0]
    far = max(
        range(1, len(opened)),
        key=lambda i: (opened[i][0] - anchor[0]) ** 2 + (opened[i][1] - anchor[1]) ** 2,
    )
    first = simplify(opened[: far + 1], tolerance)
    second = simplify([*opened[far:], anchor], tolerance)
    merged = first[:-1] + second[:-1]
    if len(merged) < 3:
        return [*opened, opened[0]]
    return [*merged, merged[0]]
