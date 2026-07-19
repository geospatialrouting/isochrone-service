"""Alpha-shape extraction: known hulls, concavity, holes and disconnection."""

from __future__ import annotations

import math

import pytest

from isochrone_service.geometry.alphashape import alpha_shape, boundary_edges, suggest_alpha
from isochrone_service.geometry.delaunay import delaunay
from isochrone_service.geometry.polygons import point_in_ring, signed_area


def _lattice(width, height, spacing=1.0, skip=None):
    points = []
    for i in range(width):
        for j in range(height):
            if skip and skip(i, j):
                continue
            points.append((i * spacing, j * spacing))
    return points


def test_suggest_alpha_scales_with_spacing():
    assert suggest_alpha(100.0) == pytest.approx(200.0)
    assert suggest_alpha(100.0, 1.5) == pytest.approx(150.0)


@pytest.mark.parametrize("bad", [0.0, -1.0])
def test_suggest_alpha_rejects_non_positive_spacing(bad):
    with pytest.raises(ValueError):
        suggest_alpha(bad)
    with pytest.raises(ValueError):
        suggest_alpha(10.0, bad)


def test_infinite_alpha_reproduces_the_convex_hull():
    points = _lattice(6, 6)
    polygons = alpha_shape(delaunay(points), math.inf)
    assert len(polygons) == 1
    assert signed_area(polygons[0][0]) == pytest.approx(25.0, rel=1e-6)


def test_alpha_shape_of_a_square_lattice_has_the_expected_area():
    points = _lattice(10, 10)
    polygons = alpha_shape(delaunay(points), 1.5)
    assert len(polygons) == 1
    assert signed_area(polygons[0][0]) == pytest.approx(81.0, rel=1e-6)


def test_alpha_shape_recovers_a_concave_l_shape():
    """The convex hull would fill the notch; a tight alpha must not."""
    points = _lattice(10, 10, skip=lambda i, j: i >= 5 and j >= 5)
    polygons = alpha_shape(delaunay(points), 1.5)
    assert len(polygons) == 1
    ring = polygons[0][0]
    # The convex hull would be 81; the missing quadrant is worth about 25.
    assert 55.0 <= signed_area(ring) <= 60.0
    assert point_in_ring((2.0, 2.0), ring)
    assert not point_in_ring((7.5, 7.5), ring)


def test_alpha_shape_detects_an_interior_hole():
    points = _lattice(14, 14, skip=lambda i, j: 5 <= i <= 8 and 5 <= j <= 8)
    polygons = alpha_shape(delaunay(points), 1.5)
    assert len(polygons) == 1
    rings = polygons[0]
    assert len(rings) == 2
    assert signed_area(rings[0]) > 0
    # The hole spans the 4x4 block of missing points; its exact area depends on
    # which boundary triangles survive the alpha filter, so bound it instead.
    assert -25.0 <= signed_area(rings[1]) <= -9.0
    assert point_in_ring((6.5, 6.5), rings[1])


def test_alpha_shape_splits_into_components_when_alpha_is_small():
    left = _lattice(5, 5)
    right = [(x + 40.0, y) for x, y in _lattice(5, 5)]
    polygons = alpha_shape(delaunay(left + right), 1.5)
    assert len(polygons) == 2
    assert all(signed_area(rings[0]) == pytest.approx(16.0, rel=1e-6) for rings in polygons)


def test_members_filter_restricts_the_shape():
    points = _lattice(10, 10)
    triangulation = delaunay(points)
    members = {i for i, (x, y) in enumerate(points) if x <= 4.0 and y <= 4.0}
    polygons = alpha_shape(triangulation, 1.5, members=members)
    assert signed_area(polygons[0][0]) == pytest.approx(16.0, rel=1e-6)


def test_members_subsets_produce_nested_shapes():
    """The containment invariant the pipeline depends on, at the geometry level."""
    points = _lattice(12, 12)
    triangulation = delaunay(points)
    inner = {i for i, (x, y) in enumerate(points) if x <= 5.0 and y <= 5.0}
    outer = {i for i, (x, y) in enumerate(points) if x <= 9.0 and y <= 9.0}
    assert inner <= outer
    small = alpha_shape(triangulation, 1.5, members=inner)
    large = alpha_shape(triangulation, 1.5, members=outer)
    assert signed_area(small[0][0]) < signed_area(large[0][0])


def test_empty_member_set_yields_no_polygons():
    points = _lattice(6, 6)
    assert alpha_shape(delaunay(points), 1.5, members=set()) == []


def test_alpha_must_be_positive():
    with pytest.raises(ValueError, match="alpha must be positive"):
        alpha_shape(delaunay(_lattice(4, 4)), 0.0)


def test_boundary_edges_of_a_single_triangle():
    triangulation = delaunay([(0.0, 0.0), (1.0, 0.0), (0.0, 1.0)])
    edges = boundary_edges(triangulation, triangulation.triangles)
    assert len(edges) == 3
    assert {frozenset(edge) for edge in edges} == {
        frozenset({0, 1}),
        frozenset({1, 2}),
        frozenset({0, 2}),
    }
