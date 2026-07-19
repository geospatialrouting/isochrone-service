"""Sampling geometry: radius bounds, density, coverage and caps."""

from __future__ import annotations

import math

import pytest

from isochrone_service.geometry.spherical import AzimuthalEquidistant, haversine_m
from isochrone_service.sampling import hex_disc, plan_sampling, sample_destinations


def test_radius_bounds_the_reachable_set():
    """Nothing reachable in 600 s at 90 km/h can lie beyond 15 km; the plan must cover it."""
    plan = plan_sampling(600.0, "car", 20)
    assert plan.radius_m >= 90.0 / 3.6 * 600.0


def test_radius_scales_with_the_largest_budget():
    small = plan_sampling(300.0, "car", 20)
    large = plan_sampling(1200.0, "car", 20)
    assert large.radius_m == pytest.approx(4.0 * small.radius_m)


def test_higher_resolution_means_finer_spacing():
    coarse = plan_sampling(600.0, "car", 10)
    fine = plan_sampling(600.0, "car", 30)
    assert fine.spacing_m < coarse.spacing_m
    assert fine.count > coarse.count


def test_sample_count_is_capped():
    plan = plan_sampling(3600.0, "car", 80, max_samples=500)
    assert plan.count <= 500
    points = hex_disc(plan.radius_m, plan.spacing_m)
    assert len(points) <= 600  # the estimate is within a few percent of reality


def test_estimated_count_matches_the_generated_lattice():
    plan = plan_sampling(600.0, "bike", 20)
    points = hex_disc(plan.radius_m, plan.spacing_m)
    assert len(points) == pytest.approx(plan.count, rel=0.05)


def test_mode_affects_the_radius():
    assert plan_sampling(600.0, "foot", 20).radius_m < plan_sampling(600.0, "bike", 20).radius_m
    assert plan_sampling(600.0, "bike", 20).radius_m < plan_sampling(600.0, "car", 20).radius_m


def test_max_speed_override():
    plan = plan_sampling(600.0, "car", 20, max_speed_kmh=30.0)
    assert plan.radius_m == pytest.approx(30.0 / 3.6 * 600.0 * 1.08)


def test_unknown_mode_without_speed_override_is_rejected():
    with pytest.raises(ValueError, match="no free-flow speed"):
        plan_sampling(600.0, "hovercraft", 20)


@pytest.mark.parametrize(
    ("budget", "resolution", "max_samples", "message"),
    [
        (0.0, 20, 4000, "positive"),
        (600.0, 2, 4000, "resolution"),
        (600.0, 20, 4, "max_samples"),
    ],
)
def test_plan_sampling_rejects_bad_input(budget, resolution, max_samples, message):
    with pytest.raises(ValueError, match=message):
        plan_sampling(budget, "car", resolution, max_samples=max_samples)


def test_hex_disc_includes_the_origin_first():
    points = hex_disc(1000.0, 100.0)
    assert points[0] == (0.0, 0.0)
    assert points.count((0.0, 0.0)) == 1


def test_hex_disc_stays_inside_the_radius():
    radius = 1000.0
    for x, y in hex_disc(radius, 90.0):
        assert math.hypot(x, y) <= radius + 1e-9


def test_hex_disc_covers_the_disc_uniformly():
    """Every point of the disc must be within one spacing of a sample."""
    spacing = 120.0
    points = hex_disc(1000.0, spacing)
    for angle in range(0, 360, 15):
        for r in (100.0, 400.0, 800.0):
            probe = (r * math.cos(math.radians(angle)), r * math.sin(math.radians(angle)))
            nearest = min(math.hypot(px - probe[0], py - probe[1]) for px, py in points)
            assert nearest <= spacing


def test_hex_disc_neighbour_spacing_is_the_requested_one():
    points = hex_disc(600.0, 100.0)
    origin = points[0]
    distances = sorted(math.hypot(x - origin[0], y - origin[1]) for x, y in points[1:])
    assert distances[:6] == pytest.approx([100.0] * 6, rel=1e-9)


@pytest.mark.parametrize(("radius", "spacing"), [(0.0, 10.0), (100.0, 0.0), (-1.0, 10.0)])
def test_hex_disc_rejects_non_positive_arguments(radius, spacing):
    with pytest.raises(ValueError):
        hex_disc(radius, spacing)


def test_sample_destinations_are_index_aligned_and_geographic():
    projection = AzimuthalEquidistant(4.8952, 52.3702)
    plan = plan_sampling(600.0, "foot", 12)
    planar, geographic = sample_destinations(projection, plan)
    assert len(planar) == len(geographic)
    assert geographic[0] == pytest.approx((4.8952, 52.3702))
    for (x, y), lonlat in zip(planar[:50], geographic[:50], strict=True):
        assert haversine_m((4.8952, 52.3702), lonlat) == pytest.approx(math.hypot(x, y), rel=1e-6)
