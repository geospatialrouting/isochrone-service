"""Exactness of the orientation and in-circle predicates."""

from __future__ import annotations

import math

import pytest

from isochrone_service.geometry.predicates import circumcircle, in_circle, orient2d


def test_orient2d_signs():
    assert orient2d((0, 0), (1, 0), (0, 1)) == 1
    assert orient2d((0, 0), (0, 1), (1, 0)) == -1
    assert orient2d((0, 0), (1, 1), (2, 2)) == 0


def test_orient2d_detects_collinearity_below_float_resolution():
    """The float determinant of this triple underflows to a wrong sign without the exact path."""
    a = (0.5, 0.5)
    b = (12.0, 12.0)
    c = (24.0, 24.0)
    assert orient2d(a, b, c) == 0


def test_orient2d_is_antisymmetric(rng):
    for _ in range(200):
        pts = [(rng.uniform(-1e3, 1e3), rng.uniform(-1e3, 1e3)) for _ in range(3)]
        assert orient2d(*pts) == -orient2d(pts[0], pts[2], pts[1])


def test_in_circle_inside_outside_and_on():
    a, b, c = (0.0, 0.0), (1.0, 0.0), (0.0, 1.0)
    assert in_circle(a, b, c, (0.4, 0.4)) == 1
    assert in_circle(a, b, c, (5.0, 5.0)) == -1
    assert in_circle(a, b, c, (1.0, 1.0)) == 0  # exactly cocircular


def test_in_circle_unit_circle_is_exact():
    """Four points exactly on the unit circle must report cocircular, not 'inside'."""
    assert in_circle((1.0, 0.0), (0.0, 1.0), (-1.0, 0.0), (0.0, -1.0)) == 0


def test_in_circle_agrees_with_explicit_circumcircle(rng):
    for _ in range(200):
        a = (rng.uniform(0, 100), rng.uniform(0, 100))
        b = (rng.uniform(0, 100), rng.uniform(0, 100))
        c = (rng.uniform(0, 100), rng.uniform(0, 100))
        if orient2d(a, b, c) <= 0:
            b, c = c, b
        circle = circumcircle(a, b, c)
        if circle is None:
            continue
        cx, cy, radius = circle
        d = (rng.uniform(0, 100), rng.uniform(0, 100))
        distance = math.hypot(d[0] - cx, d[1] - cy)
        if abs(distance - radius) < 1e-6:
            continue  # too close to the boundary for the float comparison to arbitrate
        assert in_circle(a, b, c, d) == (1 if distance < radius else -1)


def test_circumcircle_of_right_triangle():
    cx, cy, radius = circumcircle((0.0, 0.0), (2.0, 0.0), (0.0, 2.0))
    assert (cx, cy) == pytest.approx((1.0, 1.0))
    assert radius == pytest.approx(math.sqrt(2.0))


def test_circumcircle_of_degenerate_triangle_is_none():
    assert circumcircle((0.0, 0.0), (1.0, 1.0), (2.0, 2.0)) is None
    assert circumcircle((3.0, 3.0), (3.0, 3.0), (5.0, 1.0)) is None
