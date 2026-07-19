"""Delaunay triangulation: the empty-circumcircle property, and degenerate inputs."""

from __future__ import annotations

import math

import pytest

from isochrone_service.geometry.delaunay import delaunay
from isochrone_service.geometry.polygons import signed_area
from isochrone_service.geometry.predicates import circumcircle, orient2d


def _violations(points, triangles, tolerance=1e-6):
    """Count triangles whose circumcircle strictly contains another input point."""
    bad = 0
    for a, b, c in triangles:
        circle = circumcircle(points[a], points[b], points[c])
        if circle is None:
            continue
        cx, cy, radius = circle
        for i, (px, py) in enumerate(points):
            if i in (a, b, c):
                continue
            if math.hypot(px - cx, py - cy) < radius * (1.0 - tolerance):
                bad += 1
                break
    return bad


def test_single_triangle():
    points = [(0.0, 0.0), (1.0, 0.0), (0.0, 1.0)]
    result = delaunay(points)
    assert len(result.triangles) == 1
    assert sorted(result.triangles[0]) == [0, 1, 2]


def test_all_triangles_are_counter_clockwise(rng):
    points = [(rng.uniform(0, 500), rng.uniform(0, 500)) for _ in range(120)]
    result = delaunay(points)
    assert result.triangles
    for a, b, c in result.triangles:
        assert orient2d(points[a], points[b], points[c]) > 0


def test_empty_circumcircle_property_on_random_points(rng):
    points = [(rng.uniform(0, 1000), rng.uniform(0, 1000)) for _ in range(300)]
    result = delaunay(points)
    assert _violations(points, result.triangles) == 0


def test_triangulation_tiles_the_convex_hull(rng):
    """The triangles must partition the convex hull exactly: same total area, no overlap."""
    points = [(rng.uniform(0, 1000), rng.uniform(0, 1000)) for _ in range(200)]
    result = delaunay(points)
    covered = sum(signed_area([points[a], points[b], points[c]]) for a, b, c in result.triangles)
    # Exact to rounding: the hull-repair pass restores the sliver triangles the
    # super-triangle construction would otherwise suppress.
    assert covered == pytest.approx(signed_area(_convex_hull(points)), rel=1e-12)


def test_triangle_count_is_close_to_the_euler_bound(rng):
    """Euler's formula gives 2n - 2 - h triangles for points in general position."""
    points = [(rng.uniform(0, 1000), rng.uniform(0, 1000)) for _ in range(200)]
    result = delaunay(points)
    expected = 2 * len(points) - 2 - len(_convex_hull(points))
    # Points that sit within the insertion jitter of a hull edge can join or
    # leave the hull, so allow a couple of triangles of slack.
    assert abs(len(result.triangles) - expected) <= 2


def test_square_lattice_is_fully_triangulated():
    """A regular lattice is the classic degeneracy: every square is exactly cocircular."""
    points = [(float(i), float(j)) for i in range(12) for j in range(12)]
    result = delaunay(points)
    total = sum(abs(signed_area([points[a], points[b], points[c]])) for a, b, c in result.triangles)
    assert total == pytest.approx(11.0 * 11.0, rel=1e-9)


def test_collinear_points_produce_no_triangles():
    points = [(float(i), 2.0 * float(i)) for i in range(25)]
    assert delaunay(points).triangles == []


def test_fewer_than_three_distinct_points_is_empty():
    assert delaunay([]).triangles == []
    assert delaunay([(0.0, 0.0)]).triangles == []
    assert delaunay([(0.0, 0.0), (1.0, 1.0)]).triangles == []
    assert delaunay([(1.0, 1.0), (1.0, 1.0), (1.0, 1.0)]).triangles == []


def test_duplicate_points_are_collapsed():
    points = [(0.0, 0.0), (1.0, 0.0), (0.0, 1.0), (1.0, 0.0), (0.0, 0.0)]
    result = delaunay(points)
    assert len(result.triangles) == 1
    assert set(result.triangles[0]) <= {0, 1, 2}


def test_result_is_deterministic(rng):
    points = [(rng.uniform(0, 100), rng.uniform(0, 100)) for _ in range(80)]
    assert delaunay(points).triangles == delaunay(points).triangles


def test_edges_are_shared_by_at_most_two_triangles(rng):
    points = [(rng.uniform(0, 200), rng.uniform(0, 200)) for _ in range(150)]
    result = delaunay(points)
    counts: dict[tuple[int, int], int] = {}
    for a, b, c in result.triangles:
        for u, v in ((a, b), (b, c), (c, a)):
            key = (u, v) if u < v else (v, u)
            counts[key] = counts.get(key, 0) + 1
    assert max(counts.values()) == 2


def test_non_finite_coordinates_are_rejected():
    with pytest.raises(ValueError, match="non-finite"):
        delaunay([(0.0, 0.0), (1.0, float("nan")), (0.0, 1.0)])


def test_wrong_arity_point_is_rejected():
    with pytest.raises(ValueError, match="2-tuple"):
        delaunay([(0.0, 0.0), (1.0, 0.0, 3.0), (0.0, 1.0)])  # type: ignore[list-item]


def test_edges_helper_returns_sorted_pairs():
    points = [(0.0, 0.0), (1.0, 0.0), (0.0, 1.0)]
    edges = delaunay(points).edges()
    assert edges == {(0, 1), (0, 2), (1, 2)}


def _convex_hull(points):
    """Andrew's monotone chain, used only as an independent check inside the tests."""
    pts = sorted(set(points))
    if len(pts) < 3:
        return pts

    def half(seq):
        out: list[tuple[float, float]] = []
        for p in seq:
            while len(out) >= 2 and orient2d(out[-2], out[-1], p) <= 0:
                out.pop()
            out.append(p)
        return out[:-1]

    return half(pts) + half(reversed(pts))
