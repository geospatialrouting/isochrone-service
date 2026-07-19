"""Delaunay triangulation by incremental insertion (Bowyer–Watson).

Why a hand-rolled triangulation? The alpha shape that becomes an isochrone
polygon is derived directly from a Delaunay triangulation of the reachable
sample points, and the only mainstream Python implementations live inside
``scipy``/``shapely``/``pysal`` — large binary dependencies whose wheels lag new
Python releases. A few hundred lines of pure Python keeps the service
installable everywhere and keeps the interesting part of the pipeline readable.

Algorithm
---------
Bowyer–Watson inserts points one at a time into an existing triangulation:

1. Start from a "super triangle" large enough to contain every input point.
2. For each point ``p``, find every triangle whose *circumcircle* contains
   ``p``. Those triangles violate the Delaunay condition and are deleted; their
   union is the "cavity", which is star-shaped with respect to ``p``.
3. The cavity boundary is the set of edges belonging to exactly one deleted
   triangle. Join ``p`` to each boundary edge to re-triangulate the cavity.
4. Finally drop every triangle still touching a super-triangle vertex.

Complexity
----------
Each insertion costs *O(k)* where ``k`` is the number of triangles destroyed,
which is *O(1)* on average for points in general position. The expensive part
of a naive implementation is step 2: scanning all *O(n)* triangles per
insertion gives *O(n²)* overall, which is painful in Python once a grid passes
a few hundred samples.

We therefore keep a uniform **bucket grid** over the circumcircle bounding
boxes. A triangle is registered in every cell its circumcircle bounding box
touches, so any triangle whose circumcircle contains ``p`` is guaranteed to be
registered in ``p``'s own cell — the lookup is exact, not approximate.
Triangles with pathologically large circumcircles (slivers) would pollute too
many cells, so they go into a small "oversized" list that is always scanned.
With randomised insertion order this gives the expected *O(n log n)* behaviour
of the classic algorithm; the worst case remains *O(n²)*.

Robustness
----------
Orientation and in-circle tests go through the adaptive exact predicates in
:mod:`isochrone_service.geometry.predicates`. In addition, coordinates are
perturbed by a deterministic sub-nanometre jitter before insertion (see
``jitter`` below). Exactly cocircular and exactly collinear inputs — a regular
sampling lattice produces both by the thousand — are the classic way to break
Bowyer–Watson, and the jitter removes the ties without measurably moving any
point. The jitter is seeded, so triangulating the same input twice gives the
same output.
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass, field

from .predicates import Point, circumcircle, in_circle, orient2d

__all__ = ["Triangulation", "delaunay"]

# Jitter magnitude, relative to the bounding-box diagonal of the input. At a
# 50 km diagonal this is 50 nm: far below the precision of any routing engine,
# and far above the point where float comparisons become ambiguous.
_JITTER_SCALE = 1e-9

# A triangle whose circumcircle bounding box would occupy more cells than this
# is put in the always-scanned "oversized" bucket instead of being registered
# cell by cell.
_MAX_CELLS_PER_TRIANGLE = 64


@dataclass(frozen=True)
class Triangulation:
    """A planar triangulation over ``points``.

    ``triangles`` holds index triples into ``points``, each in counter-clockwise
    order. Indices refer to the *original* point list, so callers can carry
    per-point payloads (travel times, in our case) alongside the coordinates.
    """

    points: list[Point]
    triangles: list[tuple[int, int, int]] = field(default_factory=list)

    def edges(self) -> set[tuple[int, int]]:
        """Return the undirected edge set, each edge as a sorted index pair."""
        out: set[tuple[int, int]] = set()
        for a, b, c in self.triangles:
            for u, v in ((a, b), (b, c), (c, a)):
                out.add((u, v) if u < v else (v, u))
        return out


def delaunay(points: list[Point], *, jitter: bool = True, seed: int = 0) -> Triangulation:
    """Triangulate ``points`` and return the Delaunay :class:`Triangulation`.

    Duplicate coordinates are collapsed to their first occurrence (a routing
    matrix can legitimately return the same snapped location twice). Fewer than
    three distinct points, or points that are all collinear, yield an empty
    triangle list rather than an error — an empty triangulation is a perfectly
    meaningful "this band has no area" answer downstream.

    Set ``jitter=False`` only when you need the triangulation of the exact input
    coordinates and you know they are in general position; degenerate inputs may
    then produce zero-area triangles.
    """
    unique: dict[Point, int] = {}
    for i, p in enumerate(points):
        if len(p) != 2:
            raise ValueError(f"point {i} is not a 2-tuple: {p!r}")
        x, y = float(p[0]), float(p[1])
        if not (math.isfinite(x) and math.isfinite(y)):
            raise ValueError(f"point {i} has non-finite coordinates: {p!r}")
        unique.setdefault((x, y), i)

    if len(unique) < 3:
        return Triangulation(points, [])

    coord: dict[int, Point] = {index: pt for pt, index in unique.items()}
    ids = sorted(coord)

    xs = [coord[i][0] for i in ids]
    ys = [coord[i][1] for i in ids]
    minx, maxx, miny, maxy = min(xs), max(xs), min(ys), max(ys)
    diag = math.hypot(maxx - minx, maxy - miny) or 1.0

    rng = random.Random(seed)
    if jitter:
        amp = _JITTER_SCALE * diag
        for i in ids:
            x, y = coord[i]
            coord[i] = (x + rng.uniform(-amp, amp), y + rng.uniform(-amp, amp))

    # Super triangle: an equilateral-ish triangle comfortably containing the
    # input. Negative indices keep it out of the caller's index space.
    cx, cy = (minx + maxx) / 2.0, (miny + maxy) / 2.0
    r = diag * 10.0
    coord[-1] = (cx - 2.0 * r, cy - r)
    coord[-2] = (cx + 2.0 * r, cy - r)
    coord[-3] = (cx, cy + 2.0 * r)

    state = _State(coord, cell_size=max(diag / max(math.sqrt(len(ids) / 2.0), 1.0), 1e-12))
    state.add(-1, -2, -3)

    order = ids[:]
    rng.shuffle(order)
    for pid in order:
        state.insert(pid)

    triangles = [
        tri for tri in state.triangles.values() if tri[0] >= 0 and tri[1] >= 0 and tri[2] >= 0
    ]
    triangles = _repair_hull(coord, triangles)
    triangles.sort()
    return Triangulation(points, triangles)


def _repair_hull(
    coord: dict[int, Point], triangles: list[tuple[int, int, int]]
) -> list[tuple[int, int, int]]:
    """Fill in hull triangles suppressed by the super triangle.

    The super-triangle trick has a well-known blind spot: a triangle of three
    nearly collinear points has a circumradius far larger than the point set
    itself, and if the super-triangle vertices fall inside that circumcircle the
    triangle is never created. Removing the super triangle then leaves a
    *concave* boundary, which is impossible for a real triangulation.

    The damage is always the same shape — one or more missing "ears" along the
    hull — so it is repaired directly: walk the boundary and, while a reflex
    vertex remains, add the ear triangle at that vertex and drop it from the
    ring. Those ears are precisely the suppressed triangles, so the repaired
    result is the true Delaunay triangulation, and the loop terminates because
    each ear removes one boundary vertex.
    """
    if len(triangles) < 2:
        return triangles

    directed = {
        (a, b)
        for tri in triangles
        for a, b in ((tri[0], tri[1]), (tri[1], tri[2]), (tri[2], tri[0]))
    }
    successor = {u: v for (u, v) in directed if (v, u) not in directed}
    if len(successor) < 3:
        return triangles

    start = next(iter(successor))
    ring = [start]
    node = successor[start]
    while node != start:
        ring.append(node)
        node = successor.get(node)
        if node is None or len(ring) > len(successor):
            return triangles  # boundary is not a single simple ring; leave it alone
    if len(ring) != len(successor):
        return triangles

    repaired = list(triangles)
    changed = True
    while changed and len(ring) > 3:
        changed = False
        for i in range(len(ring)):
            a, b, c = ring[i - 1], ring[i], ring[(i + 1) % len(ring)]
            if orient2d(coord[a], coord[b], coord[c]) < 0:
                repaired.append((a, c, b))
                del ring[i]
                changed = True
                break
    return repaired


class _State:
    """Mutable triangulation state: triangle table plus the bucket-grid index."""

    def __init__(self, coord: dict[int, Point], cell_size: float) -> None:
        self.coord = coord
        self.cell_size = cell_size
        self.triangles: dict[int, tuple[int, int, int]] = {}
        self.cells: dict[tuple[int, int], set[int]] = {}
        self.oversized: set[int] = set()
        self._membership: dict[int, list[tuple[int, int]]] = {}
        self._next_id = 0

    def add(self, a: int, b: int, c: int) -> None:
        """Insert triangle ``a, b, c``, normalising it to counter-clockwise order."""
        pa, pb, pc = self.coord[a], self.coord[b], self.coord[c]
        turn = orient2d(pa, pb, pc)
        if turn == 0:
            return  # zero-area sliver: carries no region, and has no circumcircle
        if turn < 0:
            b, c = c, b
            pb, pc = pc, pb
        tid = self._next_id
        self._next_id += 1
        self.triangles[tid] = (a, b, c)
        self._index(tid, pa, pb, pc)

    def _index(self, tid: int, pa: Point, pb: Point, pc: Point) -> None:
        circle = circumcircle(pa, pb, pc)
        if circle is None:
            self.oversized.add(tid)
            return
        ccx, ccy, rad = circle
        rad *= 1.0 + 1e-9  # guard against the circumcircle rounding inwards
        s = self.cell_size
        i0, i1 = math.floor((ccx - rad) / s), math.floor((ccx + rad) / s)
        j0, j1 = math.floor((ccy - rad) / s), math.floor((ccy + rad) / s)
        if (i1 - i0 + 1) * (j1 - j0 + 1) > _MAX_CELLS_PER_TRIANGLE:
            self.oversized.add(tid)
            return
        keys: list[tuple[int, int]] = []
        for i in range(i0, i1 + 1):
            for j in range(j0, j1 + 1):
                self.cells.setdefault((i, j), set()).add(tid)
                keys.append((i, j))
        self._membership[tid] = keys

    def remove(self, tid: int) -> None:
        del self.triangles[tid]
        self.oversized.discard(tid)
        for key in self._membership.pop(tid, ()):
            bucket = self.cells.get(key)
            if bucket is not None:
                bucket.discard(tid)
                if not bucket:
                    del self.cells[key]

    def candidates(self, p: Point) -> set[int]:
        key = (math.floor(p[0] / self.cell_size), math.floor(p[1] / self.cell_size))
        return self.cells.get(key, set()) | self.oversized

    def insert(self, pid: int) -> None:
        """Insert one point, deleting the triangles it invalidates and re-filling the cavity."""
        p = self.coord[pid]
        bad: list[int] = []
        for tid in self.candidates(p):
            a, b, c = self.triangles[tid]
            if in_circle(self.coord[a], self.coord[b], self.coord[c], p) > 0:
                bad.append(tid)
        if not bad:
            # Only reachable if the point coincides with an existing vertex.
            return

        # Directed edges of the deleted triangles: an edge interior to the
        # cavity appears once in each direction and cancels out, leaving the
        # cavity boundary walked counter-clockwise.
        directed: set[tuple[int, int]] = set()
        for tid in bad:
            a, b, c = self.triangles[tid]
            for edge in ((a, b), (b, c), (c, a)):
                directed.add(edge)
        boundary = [(u, v) for (u, v) in directed if (v, u) not in directed]

        for tid in bad:
            self.remove(tid)
        for u, v in boundary:
            self.add(u, v, pid)
