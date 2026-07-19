"""Distances, the local projection and geodesic areas against known values."""

from __future__ import annotations

import math

import pytest

from isochrone_service.geometry.spherical import (
    EARTH_RADIUS_M,
    AzimuthalEquidistant,
    haversine_m,
    polygon_area_m2,
    ring_area_m2,
)


def test_haversine_zero_distance():
    assert haversine_m((4.9, 52.37), (4.9, 52.37)) == pytest.approx(0.0)


def test_haversine_one_degree_of_latitude():
    """One degree of latitude is R * pi / 180 on a sphere."""
    expected = EARTH_RADIUS_M * math.pi / 180.0
    assert haversine_m((0.0, 0.0), (0.0, 1.0)) == pytest.approx(expected, rel=1e-9)


def test_haversine_amsterdam_to_paris():
    """Published great-circle distance is about 430 km."""
    distance = haversine_m((4.8952, 52.3702), (2.3522, 48.8566))
    assert distance == pytest.approx(430_000, rel=0.01)


def test_haversine_antipodes():
    assert haversine_m((0.0, 0.0), (180.0, 0.0)) == pytest.approx(
        math.pi * EARTH_RADIUS_M, rel=1e-9
    )


def test_projection_origin_maps_to_zero():
    projection = AzimuthalEquidistant(4.9, 52.37)
    assert projection.forward(4.9, 52.37) == pytest.approx((0.0, 0.0))


def test_projection_preserves_distance_from_the_centre():
    projection = AzimuthalEquidistant(4.9, 52.37)
    for lon, lat in [(5.2, 52.37), (4.9, 52.7), (4.5, 52.1)]:
        x, y = projection.forward(lon, lat)
        assert math.hypot(x, y) == pytest.approx(haversine_m((4.9, 52.37), (lon, lat)), rel=1e-9)


def test_projection_round_trip():
    projection = AzimuthalEquidistant(4.9, 52.37)
    for lon, lat in [(4.9, 52.37), (5.4, 52.9), (4.2, 51.8), (4.9, 53.5)]:
        x, y = projection.forward(lon, lat)
        back = projection.inverse(x, y)
        assert back[0] == pytest.approx(lon, abs=1e-9)
        assert back[1] == pytest.approx(lat, abs=1e-9)


def test_projection_round_trip_near_the_pole():
    projection = AzimuthalEquidistant(15.0, 78.0)  # Svalbard
    x, y = projection.forward(16.5, 78.6)
    lon, lat = projection.inverse(x, y)
    assert (lon, lat) == pytest.approx((16.5, 78.6), abs=1e-9)


def test_projection_rejects_out_of_range_centres():
    with pytest.raises(ValueError, match="longitude"):
        AzimuthalEquidistant(200.0, 0.0)
    with pytest.raises(ValueError, match="latitude"):
        AzimuthalEquidistant(0.0, 95.0)


def test_ring_area_of_a_graticule_cell_is_exact():
    """A cell bounded by meridians and parallels has area R^2 * dlon * (sin b - sin a)."""
    ring = [(0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0), (0.0, 0.0)]
    expected = EARTH_RADIUS_M**2 * math.radians(1.0) * (math.sin(math.radians(1.0)) - 0.0)
    assert abs(ring_area_m2(ring)) == pytest.approx(expected, rel=1e-12)


def test_ring_area_of_a_hemisphere():
    ring = [(lon, 0.0) for lon in range(0, 361, 10)]
    assert abs(ring_area_m2(ring)) == pytest.approx(2 * math.pi * EARTH_RADIUS_M**2, rel=1e-9)


def test_ring_area_sign_follows_winding():
    ring = [(0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0), (0.0, 0.0)]
    assert ring_area_m2(ring) == pytest.approx(-ring_area_m2(list(reversed(ring))))


def test_ring_area_of_a_degenerate_ring_is_zero():
    assert ring_area_m2([(0.0, 0.0), (1.0, 0.0)]) == 0.0


def test_ring_area_handles_an_antimeridian_crossing():
    """The short way round must be used, or the sum wraps the entire globe."""
    ring = [(179.5, 0.0), (-179.5, 0.0), (-179.5, 1.0), (179.5, 1.0), (179.5, 0.0)]
    expected = EARTH_RADIUS_M**2 * math.radians(1.0) * math.sin(math.radians(1.0))
    assert abs(ring_area_m2(ring)) == pytest.approx(expected, rel=1e-12)


def test_polygon_area_subtracts_holes():
    shell = [(0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0), (0.0, 0.0)]
    hole = [(0.25, 0.25), (0.25, 0.75), (0.75, 0.75), (0.75, 0.25), (0.25, 0.25)]
    with_hole = polygon_area_m2([shell, hole])
    assert with_hole < polygon_area_m2([shell])
    assert with_hole == pytest.approx(polygon_area_m2([shell]) - abs(ring_area_m2(hole)), rel=1e-12)


def test_polygon_area_of_nothing_is_zero():
    assert polygon_area_m2([]) == 0.0


def test_polygon_area_is_clamped_at_zero():
    """A hole larger than its shell is malformed input; the area must not go negative."""
    shell = [(0.0, 0.0), (0.1, 0.0), (0.1, 0.1), (0.0, 0.1), (0.0, 0.0)]
    hole = [(0.0, 0.0), (2.0, 0.0), (2.0, 2.0), (0.0, 2.0), (0.0, 0.0)]
    assert polygon_area_m2([shell, hole]) == 0.0


def test_projected_square_area_matches_geodesic_area():
    """A 2 km square built in the projection should measure 4 km^2 on the sphere."""
    projection = AzimuthalEquidistant(4.9, 52.37)
    corners = [(-1000.0, -1000.0), (1000.0, -1000.0), (1000.0, 1000.0), (-1000.0, 1000.0)]
    ring = [projection.inverse(x, y) for x, y in corners]
    ring.append(ring[0])
    assert abs(ring_area_m2(ring)) == pytest.approx(4_000_000.0, rel=1e-3)
