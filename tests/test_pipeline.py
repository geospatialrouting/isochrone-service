"""End-to-end pipeline behaviour against the offline routing engine."""

from __future__ import annotations

import itertools
import math

import pytest

from isochrone_service.clients.fake import Barrier, FakeClient
from isochrone_service.geometry.polygons import point_in_ring, ring_contains_ring
from isochrone_service.pipeline import IsochroneOptions, compute_isochrone

ORIGIN = (4.8952, 52.3702)


def _shells(feature) -> list[list[tuple[float, float]]]:
    geometry = feature["geometry"]
    if geometry is None:
        return []
    if geometry["type"] == "Polygon":
        return [[(p[0], p[1]) for p in geometry["coordinates"][0]]]
    return [[(p[0], p[1]) for p in polygon[0]] for polygon in geometry["coordinates"]]


async def _run(client, **kwargs):
    options = IsochroneOptions(**kwargs)
    return await compute_isochrone(client, ORIGIN, options)


# --------------------------------------------------------------------------- options


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"budgets": ()}, "at least one"),
        ({"budgets": (0.0,)}, "positive"),
        ({"budgets": (-60.0,)}, "positive"),
        ({"budgets": (60.0,), "output": "rings"}, "cumulative"),
        ({"budgets": (60.0,), "alpha_factor": 0.0}, "alpha_factor"),
        ({"budgets": (60.0,), "simplify_tolerance_m": -1.0}, "simplify_tolerance_m"),
        ({"budgets": (60.0,), "min_area_m2": -1.0}, "min_area_m2"),
    ],
)
def test_options_validation(kwargs, message):
    with pytest.raises(ValueError, match=message):
        IsochroneOptions(**kwargs)


def test_options_sort_and_deduplicate_budgets():
    options = IsochroneOptions(budgets=(900.0, 300.0, 300.0, 600.0))
    assert options.budgets == (300.0, 600.0, 900.0)


# --------------------------------------------------------------------------- structure


async def test_feature_collection_shape(fake_client):
    result = await _run(fake_client, budgets=(300.0, 600.0), mode="bike", resolution=12)
    collection = result.feature_collection
    assert collection["type"] == "FeatureCollection"
    assert len(collection["features"]) == 2
    for feature in collection["features"]:
        assert feature["type"] == "Feature"
        assert feature["geometry"]["type"] in ("Polygon", "MultiPolygon")


async def test_largest_band_is_emitted_first(fake_client):
    result = await _run(fake_client, budgets=(300.0, 600.0, 900.0), mode="bike", resolution=12)
    budgets = [f["properties"]["budget_seconds"] for f in result.feature_collection["features"]]
    assert budgets == [900.0, 600.0, 300.0]


async def test_areas_increase_with_the_time_budget(fake_client):
    result = await _run(fake_client, budgets=(300.0, 600.0, 900.0), mode="bike", resolution=14)
    areas = [f["properties"]["area_m2"] for f in result.feature_collection["features"]]
    assert areas == sorted(areas, reverse=True)


async def test_shorter_bands_nest_inside_longer_ones(fake_client):
    """The containment invariant that makes 'bands' output possible without booleans."""
    result = await _run(fake_client, budgets=(300.0, 600.0, 900.0), mode="bike", resolution=14)
    features = result.feature_collection["features"]  # largest first
    for outer, inner in itertools.pairwise(features):
        outer_shell = _shells(outer)[0]
        for shell in _shells(inner):
            assert ring_contains_ring(outer_shell, shell)


async def test_rings_follow_the_right_hand_rule(fake_client, lake_client):
    from isochrone_service.geometry.spherical import ring_area_m2

    result = await _run(lake_client, budgets=(900.0,), mode="bike", resolution=18)
    geometry = result.feature_collection["features"][0]["geometry"]
    polygons = (
        [geometry["coordinates"]] if geometry["type"] == "Polygon" else geometry["coordinates"]
    )
    for rings in polygons:
        assert ring_area_m2([(p[0], p[1]) for p in rings[0]]) > 0
        for hole in rings[1:]:
            assert ring_area_m2([(p[0], p[1]) for p in hole]) < 0


async def test_rings_are_closed(fake_client):
    result = await _run(fake_client, budgets=(600.0,), mode="bike", resolution=12)
    for rings in [result.feature_collection["features"][0]["geometry"]["coordinates"]]:
        for ring in rings:
            assert ring[0] == ring[-1]
            assert len(ring) >= 4


# --------------------------------------------------------------------------- geometry quality


async def test_circular_reachability_is_roughly_a_disc(fake_client):
    """With no obstacles the area should approach pi r^2 for the effective speed."""
    result = await _run(fake_client, budgets=(600.0,), mode="foot", resolution=20)
    props = result.feature_collection["features"][0]["properties"]
    expected_radius = 5.0 / 3.6 * 600.0
    assert props["equivalent_radius_m"] == pytest.approx(expected_radius, rel=0.1)
    # Not 1.0: the alpha-shape boundary is a lattice staircase, which inflates
    # the perimeter by a few percent even after simplification.
    assert props["compactness"] > 0.8


async def test_a_lake_becomes_a_hole(lake_client):
    result = await _run(lake_client, budgets=(900.0,), mode="bike", resolution=20)
    props = result.feature_collection["features"][0]["properties"]
    assert props["holes"] >= 1


async def test_an_impassable_barrier_removes_area():
    barrier = Barrier(4.90, 52.38, 4.95, 52.42, impassable=True)
    plain = FakeClient(speeds_kmh={"bike": 15.0})
    blocked = FakeClient(speeds_kmh={"bike": 15.0}, barriers=[barrier])
    open_result = await _run(plain, budgets=(900.0,), mode="bike", resolution=16)
    blocked_result = await _run(blocked, budgets=(900.0,), mode="bike", resolution=16)
    open_area = open_result.feature_collection["features"][0]["properties"]["area_m2"]
    blocked_area = blocked_result.feature_collection["features"][0]["properties"]["area_m2"]
    assert blocked_area < open_area * 0.95


async def test_bands_output_punches_the_previous_band_out(fake_client):
    cumulative = await _run(
        fake_client, budgets=(300.0, 600.0), mode="bike", resolution=16, output="cumulative"
    )
    bands = await _run(
        fake_client, budgets=(300.0, 600.0), mode="bike", resolution=16, output="bands"
    )
    cum_areas = {
        f["properties"]["budget_seconds"]: f["properties"]["area_m2"]
        for f in cumulative.feature_collection["features"]
    }
    band_areas = {
        f["properties"]["budget_seconds"]: f["properties"]["area_m2"]
        for f in bands.feature_collection["features"]
    }
    assert band_areas[300.0] == pytest.approx(cum_areas[300.0])
    assert band_areas[600.0] == pytest.approx(cum_areas[600.0] - cum_areas[300.0], rel=1e-6)


async def test_bands_output_marks_the_inner_boundary_as_a_hole(fake_client):
    result = await _run(
        fake_client, budgets=(300.0, 600.0), mode="bike", resolution=16, output="bands"
    )
    outer = result.feature_collection["features"][0]
    assert outer["properties"]["holes"] == 1
    ring = outer["geometry"]["coordinates"][1]
    assert point_in_ring(ORIGIN, [(p[0], p[1]) for p in ring])


async def test_a_smaller_alpha_factor_produces_a_tighter_shape(fake_client):
    loose = await _run(fake_client, budgets=(600.0,), mode="bike", resolution=16, alpha_factor=4.0)
    tight = await _run(fake_client, budgets=(600.0,), mode="bike", resolution=16, alpha_factor=1.2)
    assert (
        tight.feature_collection["features"][0]["properties"]["area_m2"]
        <= loose.feature_collection["features"][0]["properties"]["area_m2"]
    )


async def test_simplification_reduces_vertex_count(fake_client):
    detailed = await _run(
        fake_client, budgets=(600.0,), mode="bike", resolution=20, simplify_tolerance_m=0.0
    )
    coarse = await _run(
        fake_client, budgets=(600.0,), mode="bike", resolution=20, simplify_tolerance_m=200.0
    )
    assert len(coarse.feature_collection["features"][0]["geometry"]["coordinates"][0]) < len(
        detailed.feature_collection["features"][0]["geometry"]["coordinates"][0]
    )


# --------------------------------------------------------------------------- edge cases


async def test_unreachable_budget_yields_a_null_geometry():
    client = FakeClient(speeds_kmh={"foot": 5.0}, max_range_m=1.0)
    result = await _run(client, budgets=(60.0,), mode="foot", resolution=10)
    feature = result.feature_collection["features"][0]
    assert feature["geometry"] is None
    assert feature["properties"]["area_m2"] == 0.0
    assert feature["properties"]["compactness"] == 0.0


async def test_partially_unreachable_network_still_produces_a_polygon():
    client = FakeClient(speeds_kmh={"bike": 15.0}, max_range_m=1200.0)
    result = await _run(client, budgets=(900.0,), mode="bike", resolution=16)
    feature = result.feature_collection["features"][0]
    assert feature["geometry"] is not None
    assert result.stats["samples_routed"] < result.stats["samples_requested"]


@pytest.mark.parametrize("origin", [(200.0, 0.0), (0.0, 91.0), (float("nan"), 0.0)])
async def test_invalid_origin_is_rejected(fake_client, origin):
    with pytest.raises(ValueError):
        await compute_isochrone(fake_client, origin, IsochroneOptions(budgets=(300.0,)))


async def test_client_returning_the_wrong_row_length_is_detected():
    class Broken:
        name = "broken"

        async def durations(self, origin, destinations, mode):
            return [1.0]

        async def aclose(self):
            return None

    with pytest.raises(ValueError, match="durations for"):
        await compute_isochrone(Broken(), ORIGIN, IsochroneOptions(budgets=(300.0,)))


async def test_stats_are_reported(fake_client):
    result = await _run(fake_client, budgets=(300.0, 600.0), mode="car", resolution=12)
    stats = result.stats
    assert stats["engine"] == "fake"
    assert stats["mode"] == "car"
    assert stats["budgets_seconds"] == [300.0, 600.0]
    assert stats["samples_requested"] > 0
    assert stats["sampling"]["alpha_m"] > stats["sampling"]["spacing_m"]
    assert stats["durations_seconds"]["min"] == 0.0
    assert stats["elapsed_ms"] >= 0.0


async def test_to_geojson_attaches_metadata(fake_client):
    result = await _run(fake_client, budgets=(300.0,), mode="car", resolution=10)
    payload = result.to_geojson()
    assert payload["type"] == "FeatureCollection"
    assert payload["metadata"]["engine"] == "fake"


async def test_high_latitude_origin_keeps_its_area():
    """The projection, not a cos(lat) fudge, is what keeps polar isochrones honest."""
    client = FakeClient(speeds_kmh={"foot": 5.0})
    options = IsochroneOptions(budgets=(600.0,), mode="foot", resolution=18)
    equator = await compute_isochrone(client, (0.0, 0.0), options)
    svalbard = await compute_isochrone(client, (15.0, 78.0), options)
    a = equator.feature_collection["features"][0]["properties"]["area_m2"]
    b = svalbard.feature_collection["features"][0]["properties"]["area_m2"]
    assert b == pytest.approx(a, rel=0.02)


async def test_matrix_is_requested_once_per_run(fake_client):
    await _run(fake_client, budgets=(300.0, 600.0, 900.0), mode="bike", resolution=12)
    assert len(fake_client.calls) == 1, "all budgets must share one matrix query"


async def test_sample_count_respects_max_samples(fake_client):
    result = await _run(fake_client, budgets=(3600.0,), mode="car", resolution=60, max_samples=400)
    assert result.stats["samples_requested"] <= 480
    assert math.isfinite(result.stats["sampling"]["spacing_m"])
