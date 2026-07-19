"""Ring algebra: assembly, orientation, containment and GeoJSON polygon building.

An alpha shape hands us an unordered soup of directed boundary edges. Turning
that into a GeoJSON ``Polygon``/``MultiPolygon`` requires three separate steps
that are easy to conflate and easy to get subtly wrong:

* **assembly** — chain the edges into closed rings;
* **orientation** — decide which rings are shells and which are holes, and emit
  them with the winding RFC 7946 mandates (exterior counter-clockwise, interior
  clockwise);
* **containment** — attach each hole to the shell that actually encloses it,
  which matters as soon as a result has more than one disconnected component.

All coordinates in this module are plain ``(x, y)`` pairs in a *planar* frame.
Geographic work (area, output) happens after the rings are projected back.
"""

from __future__ import annotations

import math

from .predicates import Point

__all__ = [
    "Ring",
    "assemble_rings",
    "build_polygons",
    "point_in_ring",
    "ring_contains_ring",
    "signed_area",
]

Ring = list[Point]


def signed_area(ring: Ring) -> float:
    """Return the shoelace signed area of ``ring``: positive when counter-clockwise.

    The ring may be given open or closed; a repeated final vertex contributes
    nothing to the sum, so both forms give the same answer.
    """
    total = 0.0
    n = len(ring)
    if n < 3:
        return 0.0
    for i in range(n):
        x1, y1 = ring[i]
        x2, y2 = ring[(i + 1) % n]
        total += x1 * y2 - x2 * y1
    return total / 2.0


def orient_ring(ring: Ring, *, counter_clockwise: bool) -> Ring:
    """Return ``ring`` wound in the requested direction, reversing it if needed."""
    if (signed_area(ring) >= 0.0) != counter_clockwise:
        return list(reversed(ring))
    return list(ring)


def close_ring(ring: Ring) -> Ring:
    """Return ``ring`` with its first vertex repeated at the end, as GeoJSON requires."""
    if not ring:
        return []
    return list(ring) if ring[0] == ring[-1] else [*ring, ring[0]]


def point_in_ring(point: Point, ring: Ring) -> bool:
    """Return whether ``point`` is inside ``ring`` by crossing number (ray casting).

    Points exactly on the boundary are reported inconsistently — that is
    inherent to the test — so callers that care sample several points and take a
    majority rather than relying on a single boundary-adjacent probe.
    """
    x, y = point
    inside = False
    n = len(ring)
    if n < 3:
        return False
    j = n - 1
    for i in range(n):
        xi, yi = ring[i]
        xj, yj = ring[j]
        if (yi > y) != (yj > y):
            t = (y - yi) / (yj - yi)
            if x < xi + t * (xj - xi):
                inside = not inside
        j = i
    return inside


def ring_contains_ring(outer: Ring, inner: Ring) -> bool:
    """Return whether ``inner`` lies inside ``outer``.

    Probes up to five vertices of ``inner`` and takes the majority verdict, so a
    single vertex that happens to touch ``outer`` cannot flip the answer.
    """
    if len(inner) < 3 or len(outer) < 3:
        return False
    probes = inner[:: max(1, len(inner) // 5)][:5] or inner[:1]
    hits = sum(1 for p in probes if point_in_ring(p, outer))
    return hits * 2 > len(probes)


def assemble_rings(edges: list[tuple[int, int]], coords: list[Point]) -> list[Ring]:
    """Chain directed boundary ``edges`` (index pairs) into closed rings.

    Boundary edges arrive already oriented so that the enclosed region lies to
    their left. Following that orientation traces shells counter-clockwise and
    holes clockwise "for free", which is exactly the information
    :func:`build_polygons` needs.

    At a pinch vertex — one shared by two otherwise separate lobes of the shape
    — several outgoing edges are available. We take the sharpest right turn
    relative to the incoming edge, which keeps the walk hugging the region
    boundary instead of cutting across it and splitting one lobe in two.
    """
    outgoing: dict[int, list[int]] = {}
    for u, v in edges:
        outgoing.setdefault(u, []).append(v)

    remaining = sum(len(v) for v in outgoing.values())
    rings: list[Ring] = []

    while remaining:
        start = next(u for u, vs in outgoing.items() if vs)
        chain = [start]
        prev: int | None = None
        current = start
        closed = False
        while True:
            options = outgoing.get(current)
            if not options:
                break  # dangling chain: the edge set was not a closed boundary
            nxt = _pick_next(coords, prev, current, options)
            options.remove(nxt)
            remaining -= 1
            if nxt == start:
                closed = True
                break
            chain.append(nxt)
            prev, current = current, nxt
            if len(chain) > len(coords) + 1:
                break  # safety valve against a malformed edge set
        if closed and len(chain) >= 3:
            rings.append([coords[i] for i in chain])
    return rings


def _pick_next(coords: list[Point], prev: int | None, current: int, options: list[int]) -> int:
    if len(options) == 1 or prev is None:
        return options[0]
    px, py = coords[prev]
    cx, cy = coords[current]
    incoming = math.atan2(cy - py, cx - px)
    best, best_turn = options[0], -math.inf
    for candidate in options:
        qx, qy = coords[candidate]
        turn = (incoming - math.atan2(qy - cy, qx - cx)) % (2.0 * math.pi)
        if turn > best_turn:
            best, best_turn = candidate, turn
    return best


def build_polygons(rings: list[Ring], *, min_area: float = 0.0) -> list[list[Ring]]:
    """Group ``rings`` into GeoJSON polygons: ``[[shell, *holes], ...]``.

    Rings with positive signed area become shells, negative ones become holes,
    and each hole is attached to the *smallest* shell that contains it so that
    nested components (an island inside a lake inside a landmass) resolve to the
    right parent. Rings smaller than ``min_area`` in absolute value are dropped;
    alpha shapes routinely emit slivers a few square metres across that are pure
    noise in an isochrone.

    Output rings are closed and follow the RFC 7946 right-hand rule: shells
    counter-clockwise, holes clockwise.
    """
    shells: list[tuple[float, Ring]] = []
    holes: list[Ring] = []
    for ring in rings:
        area = signed_area(ring)
        if abs(area) <= min_area:
            continue
        if area > 0:
            shells.append((area, ring))
        else:
            holes.append(ring)

    shells.sort(key=lambda item: item[0], reverse=True)
    polygons: list[list[Ring]] = [[close_ring(ring)] for _, ring in shells]

    for hole in holes:
        parent = _smallest_containing(shells, hole)
        if parent is None:
            continue
        polygons[parent].append(close_ring(orient_ring(hole, counter_clockwise=False)))
    return polygons


def _smallest_containing(shells: list[tuple[float, Ring]], hole: Ring) -> int | None:
    best: int | None = None
    best_area = math.inf
    for i, (area, shell) in enumerate(shells):
        if area < best_area and ring_contains_ring(shell, hole):
            best, best_area = i, area
    return best
