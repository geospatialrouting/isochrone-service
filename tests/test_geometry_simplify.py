"""Douglas-Peucker fidelity, idempotence and ring handling."""

from __future__ import annotations

import math

import pytest

from isochrone_service.geometry.simplify import perpendicular_distance, simplify, simplify_ring


def test_perpendicular_distance_to_a_segment():
    assert perpendicular_distance((0.0, 3.0), (-1.0, 0.0), (1.0, 0.0)) == pytest.approx(3.0)
    # Beyond the segment end the distance is measured to the endpoint, not the line.
    assert perpendicular_distance((5.0, 0.0), (-1.0, 0.0), (1.0, 0.0)) == pytest.approx(4.0)


def test_perpendicular_distance_to_a_degenerate_segment():
    assert perpendicular_distance((3.0, 4.0), (0.0, 0.0), (0.0, 0.0)) == pytest.approx(5.0)


def test_collinear_interior_vertices_are_removed():
    line = [(float(i), 0.0) for i in range(20)]
    assert simplify(line, 0.5) == [(0.0, 0.0), (19.0, 0.0)]


def test_endpoints_are_always_preserved():
    line = [(0.0, 0.0), (1.0, 5.0), (2.0, 0.0), (3.0, 4.0), (4.0, 0.0)]
    reduced = simplify(line, 100.0)
    assert reduced == [line[0], line[-1]]


def test_a_vertex_beyond_the_tolerance_survives():
    line = [(0.0, 0.0), (1.0, 2.0), (2.0, 0.0)]
    assert simplify(line, 1.0) == line
    assert simplify(line, 3.0) == [(0.0, 0.0), (2.0, 0.0)]


def test_simplify_is_idempotent():
    circle = [(math.cos(t / 60 * math.tau), math.sin(t / 60 * math.tau)) for t in range(60)]
    once = simplify(circle, 0.05)
    assert simplify(once, 0.05) == once


def test_non_positive_tolerance_is_a_no_op():
    line = [(0.0, 0.0), (1.0, 0.1), (2.0, 0.0)]
    assert simplify(line, 0.0) == line
    assert simplify(line, -1.0) == line


def test_short_input_is_returned_unchanged():
    assert simplify([(0.0, 0.0), (1.0, 1.0)], 10.0) == [(0.0, 0.0), (1.0, 1.0)]


def test_simplify_preserves_shape_within_tolerance():
    """Every removed vertex must stay within the tolerance of the retained outline."""
    circle = [
        (10.0 * math.cos(t / 200 * math.tau), 10.0 * math.sin(t / 200 * math.tau))
        for t in range(200)
    ]
    tolerance = 0.2
    reduced = simplify(circle, tolerance)
    assert len(reduced) < len(circle) / 2
    for point in circle:
        best = min(
            perpendicular_distance(point, reduced[i], reduced[i + 1])
            for i in range(len(reduced) - 1)
        )
        assert best <= tolerance * 1.0001


def test_simplify_ring_stays_closed():
    ring = [(math.cos(t / 40 * math.tau), math.sin(t / 40 * math.tau)) for t in range(40)]
    ring.append(ring[0])
    reduced = simplify_ring(ring, 0.05)
    assert reduced[0] == reduced[-1]
    assert len(reduced) >= 4


def test_simplify_ring_is_idempotent():
    ring = [(math.cos(t / 50 * math.tau), math.sin(t / 50 * math.tau)) for t in range(50)]
    ring.append(ring[0])
    once = simplify_ring(ring, 0.08)
    assert simplify_ring(once, 0.08) == once


def test_simplify_ring_never_collapses_below_a_triangle():
    ring = [(0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0), (0.0, 0.0)]
    reduced = simplify_ring(ring, 1000.0)
    assert len(reduced) >= 4
    assert reduced[0] == reduced[-1]


def test_simplify_ring_accepts_an_open_ring():
    ring = [(0.0, 0.0), (2.0, 0.0), (2.0, 2.0), (0.0, 2.0)]
    reduced = simplify_ring(ring, 0.1)
    assert reduced[0] == reduced[-1]
    assert len(reduced) == 5
