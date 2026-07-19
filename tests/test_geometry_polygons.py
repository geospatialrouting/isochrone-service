"""Ring assembly, orientation, containment and GeoJSON polygon construction."""

from __future__ import annotations

import pytest

from isochrone_service.geometry.polygons import (
    assemble_rings,
    build_polygons,
    close_ring,
    orient_ring,
    point_in_ring,
    ring_contains_ring,
    signed_area,
)

SQUARE = [(0.0, 0.0), (4.0, 0.0), (4.0, 4.0), (0.0, 4.0)]
INNER = [(1.0, 1.0), (2.0, 1.0), (2.0, 2.0), (1.0, 2.0)]


def test_signed_area_sign_follows_winding():
    assert signed_area(SQUARE) == pytest.approx(16.0)
    assert signed_area(list(reversed(SQUARE))) == pytest.approx(-16.0)


def test_signed_area_ignores_a_repeated_closing_vertex():
    assert signed_area(close_ring(SQUARE)) == pytest.approx(signed_area(SQUARE))


def test_signed_area_of_degenerate_ring_is_zero():
    assert signed_area([(0.0, 0.0), (1.0, 1.0)]) == 0.0
    assert signed_area([(0.0, 0.0), (1.0, 1.0), (2.0, 2.0)]) == pytest.approx(0.0)


def test_orient_ring_forces_the_requested_winding():
    assert signed_area(orient_ring(SQUARE, counter_clockwise=False)) < 0
    assert signed_area(orient_ring(list(reversed(SQUARE)), counter_clockwise=True)) > 0


def test_close_ring_is_idempotent():
    once = close_ring(SQUARE)
    assert once[0] == once[-1]
    assert close_ring(once) == once


def test_point_in_ring():
    assert point_in_ring((2.0, 2.0), SQUARE)
    assert not point_in_ring((5.0, 2.0), SQUARE)
    assert not point_in_ring((2.0, 2.0), [(0.0, 0.0), (1.0, 0.0)])


def test_point_in_concave_ring_respects_the_notch():
    c_shape = [(0, 0), (4, 0), (4, 1), (1, 1), (1, 3), (4, 3), (4, 4), (0, 4)]
    ring = [(float(x), float(y)) for x, y in c_shape]
    assert point_in_ring((0.5, 2.0), ring)
    assert not point_in_ring((3.0, 2.0), ring)  # inside the bounding box, outside the shape


def test_ring_contains_ring():
    assert ring_contains_ring(SQUARE, INNER)
    assert not ring_contains_ring(INNER, SQUARE)
    assert not ring_contains_ring(SQUARE, [(9.0, 9.0), (10.0, 9.0), (10.0, 10.0)])


def test_assemble_rings_chains_directed_edges():
    coords = SQUARE
    edges = [(0, 1), (1, 2), (2, 3), (3, 0)]
    rings = assemble_rings(edges, coords)
    assert len(rings) == 1
    assert signed_area(rings[0]) == pytest.approx(16.0)


def test_assemble_rings_separates_disjoint_components():
    coords = [*SQUARE, (10.0, 10.0), (12.0, 10.0), (12.0, 12.0)]
    edges = [(0, 1), (1, 2), (2, 3), (3, 0), (4, 5), (5, 6), (6, 4)]
    rings = assemble_rings(edges, coords)
    assert len(rings) == 2
    assert sorted(len(ring) for ring in rings) == [3, 4]


def test_assemble_rings_drops_a_dangling_chain():
    coords = [(0.0, 0.0), (1.0, 0.0), (2.0, 0.0)]
    assert assemble_rings([(0, 1), (1, 2)], coords) == []


def test_build_polygons_assigns_a_hole_to_its_shell():
    shell = SQUARE
    hole = list(reversed(INNER))  # clockwise -> negative area -> a hole
    polygons = build_polygons([shell, hole])
    assert len(polygons) == 1
    rings = polygons[0]
    assert len(rings) == 2
    assert signed_area(rings[0]) > 0  # exterior counter-clockwise, per RFC 7946
    assert signed_area(rings[1]) < 0  # interior clockwise
    assert rings[0][0] == rings[0][-1] and rings[1][0] == rings[1][-1]


def test_build_polygons_attaches_a_hole_to_the_smallest_containing_shell():
    big = [(0.0, 0.0), (20.0, 0.0), (20.0, 20.0), (0.0, 20.0)]
    small = [(1.0, 1.0), (9.0, 1.0), (9.0, 9.0), (1.0, 9.0)]
    hole = list(reversed([(2.0, 2.0), (4.0, 2.0), (4.0, 4.0), (2.0, 4.0)]))
    polygons = build_polygons([big, small, hole])
    assert [len(rings) for rings in polygons] == [1, 2]  # sorted large shell first


def test_build_polygons_discards_an_orphan_hole():
    hole = list(reversed(INNER))
    assert build_polygons([hole]) == []


def test_build_polygons_min_area_filter():
    sliver = [(0.0, 0.0), (0.1, 0.0), (0.1, 0.1), (0.0, 0.1)]
    assert build_polygons([SQUARE, sliver], min_area=1.0) == [
        [close_ring(SQUARE)],
    ]
