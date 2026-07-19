"""Routing clients: chunking, response parsing, error paths and the fake engine.

Every HTTP interaction is served by ``httpx.MockTransport``; no socket is opened.
"""

from __future__ import annotations

import httpx
import pytest

from isochrone_service.clients.base import MODE_MAX_SPEED_KMH, RoutingError, chunked, resolve_mode
from isochrone_service.clients.fake import Barrier, FakeClient
from isochrone_service.clients.osrm import OSRMClient
from isochrone_service.clients.valhalla import ValhallaClient
from isochrone_service.geometry.spherical import haversine_m

ORIGIN = (4.8952, 52.3702)


def _destinations(count: int) -> list[tuple[float, float]]:
    return [(4.90 + 0.001 * i, 52.37 + 0.001 * i) for i in range(count)]


def _mock(handler) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


# --------------------------------------------------------------------------- helpers


def test_chunked_splits_and_reports_offsets():
    items = list(range(10))
    assert [(o, list(c)) for o, c in chunked(items, 4)] == [
        (0, [0, 1, 2, 3]),
        (4, [4, 5, 6, 7]),
        (8, [8, 9]),
    ]


def test_chunked_rejects_a_zero_chunk_size():
    with pytest.raises(ValueError, match="at least 1"):
        list(chunked([(0.0, 0.0)], 0))


def test_resolve_mode_error_lists_supported_modes():
    with pytest.raises(RoutingError, match="supported: a, b"):
        resolve_mode("z", {"a": "1", "b": "2"}, "engine")


def test_free_flow_speeds_are_ordered():
    assert MODE_MAX_SPEED_KMH["foot"] < MODE_MAX_SPEED_KMH["bike"] < MODE_MAX_SPEED_KMH["car"]


# --------------------------------------------------------------------------- OSRM


async def test_osrm_chunks_requests_and_reassembles_the_row():
    seen: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        count = len(request.url.path.rstrip("/").split("/")[-1].split(";")) - 1
        seen.append(count)
        base = len(seen) * 1000
        return httpx.Response(
            200, json={"code": "Ok", "durations": [[float(base + i) for i in range(count)]]}
        )

    client = OSRMClient("http://osrm:5000", max_table_size=6, client=_mock(handler))
    result = await client.durations(ORIGIN, _destinations(13), "car")
    assert seen == [5, 5, 3]  # 6 coordinates per call, one of which is the origin
    assert len(result) == 13
    assert result[0] == 1000.0 and result[5] == 2000.0 and result[10] == 3000.0
    await client.aclose()


async def test_osrm_uses_the_profile_for_the_mode():
    paths: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        paths.append(request.url.path)
        return httpx.Response(200, json={"code": "Ok", "durations": [[1.0]]})

    client = OSRMClient("http://osrm:5000", client=_mock(handler))
    await client.durations(ORIGIN, _destinations(1), "bike")
    assert "/table/v1/cycling/" in paths[0]


async def test_osrm_null_duration_means_unreachable():
    client = OSRMClient(
        "http://osrm:5000",
        client=_mock(
            lambda r: httpx.Response(200, json={"code": "Ok", "durations": [[1.0, None]]})
        ),
    )
    assert await client.durations(ORIGIN, _destinations(2), "car") == [1.0, None]


async def test_osrm_rejects_an_unsupported_mode():
    client = OSRMClient("http://osrm:5000", client=_mock(lambda r: httpx.Response(200)))
    with pytest.raises(RoutingError, match="unsupported mode"):
        await client.durations(ORIGIN, _destinations(1), "tram")


async def test_osrm_http_error_is_wrapped():
    client = OSRMClient(
        "http://osrm:5000", client=_mock(lambda r: httpx.Response(400, text="bad request"))
    )
    with pytest.raises(RoutingError, match="HTTP 400"):
        await client.durations(ORIGIN, _destinations(1), "car")


async def test_osrm_transport_failure_is_wrapped():
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused")

    client = OSRMClient("http://osrm:5000", client=_mock(handler))
    with pytest.raises(RoutingError, match="failed"):
        await client.durations(ORIGIN, _destinations(1), "car")


@pytest.mark.parametrize(
    ("payload", "message"),
    [
        ({"code": "NoSegment", "message": "nope"}, "NoSegment"),
        ({"code": "Ok"}, "no durations"),
        ({"code": "Ok", "durations": [[1.0]]}, "expected 2"),
        ([], "not a JSON object"),
    ],
)
async def test_osrm_malformed_responses_are_rejected(payload, message):
    client = OSRMClient(
        "http://osrm:5000", client=_mock(lambda r: httpx.Response(200, json=payload))
    )
    with pytest.raises(RoutingError, match=message):
        await client.durations(ORIGIN, _destinations(2), "car")


# --------------------------------------------------------------------------- Valhalla


async def test_valhalla_chunks_and_sends_costing():
    bodies: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        import json

        body = json.loads(request.content)
        bodies.append(body)
        return httpx.Response(
            200,
            json={"sources_to_targets": [[{"time": 10.0} for _ in body["targets"]]]},
        )

    client = ValhallaClient("http://valhalla:8002", max_table_size=4, client=_mock(handler))
    result = await client.durations(ORIGIN, _destinations(9), "foot")
    assert [len(b["targets"]) for b in bodies] == [4, 4, 1]
    assert all(b["costing"] == "pedestrian" for b in bodies)
    assert result == [10.0] * 9
    await client.aclose()


async def test_valhalla_passes_costing_options():
    bodies: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        import json

        bodies.append(json.loads(request.content))
        return httpx.Response(200, json={"sources_to_targets": [[{"time": 1.0}]]})

    client = ValhallaClient(
        "http://valhalla:8002",
        client=_mock(handler),
        costing_options={"pedestrian": {"walking_speed": 4.5}},
    )
    await client.durations(ORIGIN, _destinations(1), "foot")
    assert bodies[0]["costing_options"] == {"pedestrian": {"walking_speed": 4.5}}


async def test_valhalla_null_time_is_unreachable():
    client = ValhallaClient(
        "http://valhalla:8002",
        client=_mock(
            lambda r: httpx.Response(
                200, json={"sources_to_targets": [[{"time": None}, {"time": 5.0}]]}
            )
        ),
    )
    assert await client.durations(ORIGIN, _destinations(2), "car") == [None, 5.0]


@pytest.mark.parametrize(
    ("payload", "message"),
    [
        ({"error": "no route"}, "no route"),
        ({}, "no sources_to_targets"),
        ({"sources_to_targets": [[{"time": 1.0}]]}, "expected 2"),
        ({"sources_to_targets": [[1, 2]]}, "not a JSON object"),
    ],
)
async def test_valhalla_malformed_responses_are_rejected(payload, message):
    client = ValhallaClient(
        "http://valhalla:8002", client=_mock(lambda r: httpx.Response(200, json=payload))
    )
    with pytest.raises(RoutingError, match=message):
        await client.durations(ORIGIN, _destinations(2), "car")


async def test_valhalla_http_error_is_wrapped():
    client = ValhallaClient(
        "http://valhalla:8002", client=_mock(lambda r: httpx.Response(500, text="boom"))
    )
    with pytest.raises(RoutingError, match="HTTP 500"):
        await client.durations(ORIGIN, _destinations(1), "car")


# --------------------------------------------------------------------------- fake engine


async def test_fake_duration_is_distance_over_speed():
    client = FakeClient(speeds_kmh={"car": 36.0})
    destination = (4.95, 52.3702)
    [duration] = await client.durations(ORIGIN, [destination], "car")
    assert duration == pytest.approx(haversine_m(ORIGIN, destination) / 10.0)


async def test_fake_detour_factor_slows_everything_down():
    plain = FakeClient(speeds_kmh={"car": 36.0})
    detoured = FakeClient(speeds_kmh={"car": 36.0}, detour_factor=1.5)
    destination = (4.95, 52.3702)
    [a] = await plain.durations(ORIGIN, [destination], "car")
    [b] = await detoured.durations(ORIGIN, [destination], "car")
    assert b == pytest.approx(a * 1.5)


async def test_fake_max_range_makes_far_destinations_unreachable():
    client = FakeClient(speeds_kmh={"car": 36.0}, max_range_m=1000.0)
    result = await client.durations(ORIGIN, [(4.90, 52.3702), (5.40, 52.3702)], "car")
    assert result[0] is not None
    assert result[1] is None


async def test_fake_records_chunk_sizes():
    client = FakeClient()
    await client.durations(ORIGIN, _destinations(3), "car")
    await client.durations(ORIGIN, _destinations(5), "car")
    assert client.calls == [3, 5]


async def test_fake_rejects_an_unknown_mode():
    client = FakeClient()
    with pytest.raises(RoutingError, match="unsupported mode"):
        await client.durations(ORIGIN, _destinations(1), "boat")


def test_fake_rejects_bad_configuration():
    with pytest.raises(ValueError, match="detour_factor"):
        FakeClient(detour_factor=0.0)
    with pytest.raises(ValueError, match="speeds must be positive"):
        FakeClient(speeds_kmh={"car": -1.0})


async def test_fake_aclose_is_a_no_op():
    client = FakeClient()
    await client.aclose()
    await client.aclose()


# --------------------------------------------------------------------------- barriers


def test_barrier_validates_its_bounds():
    with pytest.raises(ValueError, match="min < max"):
        Barrier(2.0, 0.0, 1.0, 1.0)
    with pytest.raises(ValueError, match="penalty"):
        Barrier(0.0, 0.0, 1.0, 1.0, penalty_s=-5.0)


def test_barrier_contains():
    barrier = Barrier(0.0, 0.0, 1.0, 1.0)
    assert barrier.contains((0.5, 0.5))
    assert not barrier.contains((1.5, 0.5))


@pytest.mark.parametrize(
    ("a", "b", "expected"),
    [
        ((-1.0, 0.5), (2.0, 0.5), True),  # straight through
        ((-1.0, 2.0), (2.0, 2.0), False),  # passes above
        ((0.5, 0.5), (0.6, 0.6), True),  # entirely inside
        ((-1.0, -1.0), (-0.5, -0.5), False),  # entirely outside
        ((-1.0, -1.0), (0.5, 0.5), True),  # ends inside
    ],
)
def test_barrier_crosses(a, b, expected):
    assert Barrier(0.0, 0.0, 1.0, 1.0).crosses(a, b) is expected


async def test_impassable_barrier_blocks_destinations_behind_it():
    barrier = Barrier(4.92, 52.36, 4.94, 52.38, impassable=True)
    client = FakeClient(speeds_kmh={"car": 36.0}, barriers=[barrier])
    behind = (4.96, 52.3702)
    beside = (4.91, 52.3000)
    result = await client.durations(ORIGIN, [behind, beside], "car")
    assert result[0] is None
    assert result[1] is not None


async def test_permeable_barrier_adds_a_penalty_but_hollows_its_interior():
    barrier = Barrier(4.92, 52.36, 4.94, 52.38, impassable=False, penalty_s=120.0)
    client = FakeClient(speeds_kmh={"car": 36.0}, barriers=[barrier])
    inside = (4.93, 52.37)
    behind = (4.96, 52.3702)
    plain = FakeClient(speeds_kmh={"car": 36.0})
    result = await client.durations(ORIGIN, [inside, behind], "car")
    [baseline] = await plain.durations(ORIGIN, [behind], "car")
    assert result[0] is None
    assert result[1] == pytest.approx(baseline + 120.0)
