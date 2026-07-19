"""HTTP contract tests via ``TestClient``. No routing server is involved."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from isochrone_service.app import create_app
from isochrone_service.clients.base import RoutingError
from isochrone_service.clients.fake import FakeClient
from isochrone_service.settings import Settings

BODY = {"lon": 4.8952, "lat": 52.3702, "budgets": [300, 600], "mode": "bike", "resolution": 10}


@pytest.fixture
def client(settings, fake_client) -> TestClient:
    with TestClient(create_app(settings, fake_client)) as test_client:
        yield test_client


# --------------------------------------------------------------------------- ops routes


def test_healthz(client):
    payload = client.get("/healthz").json()
    assert payload["status"] == "ok"
    assert payload["engine"] == "fake"
    assert payload["cache"]["size"] == 0


def test_version(client):
    payload = client.get("/version").json()
    assert payload["name"] == "isochrone-service"
    assert payload["modes"] == ["car", "bike", "foot"]


def test_openapi_schema_is_served(client):
    schema = client.get("/openapi.json").json()
    assert "/isochrone" in schema["paths"]
    assert "/isochrones/batch" in schema["paths"]


def test_request_id_is_echoed(client):
    response = client.get("/healthz", headers={"X-Request-ID": "abc123"})
    assert response.headers["X-Request-ID"] == "abc123"


def test_request_id_is_generated_when_absent(client):
    assert len(client.get("/healthz").headers["X-Request-ID"]) == 12


# --------------------------------------------------------------------------- UI


def test_index_returns_html(client):
    response = client.get("/")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    assert "<title>Isochrone service</title>" in response.text
    assert "geospatialrouting.com" in response.text


def test_index_embeds_the_configured_tile_url():
    settings = Settings(engine="fake", tile_url="https://tiles.internal/{z}/{x}/{y}.png")
    with TestClient(create_app(settings, FakeClient())) as test_client:
        assert "https://tiles.internal/{z}/{x}/{y}.png" in test_client.get("/").text


# --------------------------------------------------------------------------- single isochrone


def test_isochrone_returns_a_feature_collection(client):
    response = client.post("/isochrone", json=BODY)
    assert response.status_code == 200
    payload = response.json()
    assert payload["type"] == "FeatureCollection"
    assert len(payload["features"]) == 2
    assert payload["metadata"]["engine"] == "fake"


def test_isochrone_cache_miss_then_hit(client):
    first = client.post("/isochrone", json=BODY)
    second = client.post("/isochrone", json=BODY)
    assert first.headers["X-Cache"] == "MISS"
    assert second.headers["X-Cache"] == "HIT"
    assert first.json() == second.json()
    assert client.get("/healthz").json()["cache"]["hits"] == 1


def test_cache_key_distinguishes_parameters(client):
    client.post("/isochrone", json=BODY)
    other = client.post("/isochrone", json={**BODY, "mode": "foot"})
    assert other.headers["X-Cache"] == "MISS"


def test_cache_expiry_forces_a_recompute(fake_client):
    settings = Settings(engine="fake", cache_ttl_s=0.001, default_resolution=8)
    with TestClient(create_app(settings, fake_client)) as test_client:
        test_client.post("/isochrone", json=BODY)
        import time

        time.sleep(0.01)
        assert test_client.post("/isochrone", json=BODY).headers["X-Cache"] == "MISS"


def test_cache_eviction_under_pressure(fake_client):
    settings = Settings(engine="fake", cache_size=1, default_resolution=8)
    with TestClient(create_app(settings, fake_client)) as test_client:
        test_client.post("/isochrone", json=BODY)
        test_client.post("/isochrone", json={**BODY, "lat": 52.0})
        assert test_client.post("/isochrone", json=BODY).headers["X-Cache"] == "MISS"
        assert test_client.get("/healthz").json()["cache"]["evictions"] >= 1


@pytest.mark.parametrize(
    "body",
    [
        {**BODY, "lat": 91.0},
        {**BODY, "lat": -91.0},
        {**BODY, "lon": 181.0},
        {**BODY, "budgets": []},
        {**BODY, "budgets": [0]},
        {**BODY, "budgets": [-300]},
        {**BODY, "budgets": [90000]},
        {**BODY, "mode": "helicopter"},
        {**BODY, "output": "spiral"},
        {**BODY, "resolution": 1},
        {**BODY, "resolution": 500},
        {**BODY, "alpha_factor": 0},
        {**BODY, "unexpected": True},
        {"budgets": [300]},
    ],
)
def test_invalid_requests_are_rejected(client, body):
    assert client.post("/isochrone", json=body).status_code == 422


def test_too_many_budgets_is_rejected(client):
    body = {**BODY, "budgets": [60 * i for i in range(1, 12)]}
    response = client.post("/isochrone", json=body)
    assert response.status_code == 422
    assert "time budgets" in response.json()["detail"]


def test_budget_above_the_configured_maximum_is_rejected(fake_client):
    settings = Settings(engine="fake", max_budget_seconds=600)
    with TestClient(create_app(settings, fake_client)) as test_client:
        response = test_client.post("/isochrone", json={**BODY, "budgets": [1200]})
        assert response.status_code == 422
        assert "exceeds the configured maximum" in response.json()["detail"]


def test_routing_failure_maps_to_502(settings):
    class Broken:
        name = "broken"

        async def durations(self, origin, destinations, mode):
            raise RoutingError("broken", "connection refused")

        async def aclose(self):
            return None

    with TestClient(create_app(settings, Broken()), raise_server_exceptions=False) as test_client:
        response = test_client.post("/isochrone", json=BODY)
        assert response.status_code == 502
        assert response.json()["engine"] == "broken"


# --------------------------------------------------------------------------- batch


def test_batch_returns_one_result_per_origin(client):
    response = client.post(
        "/isochrones/batch",
        json={
            "origins": [
                {"lon": 4.8952, "lat": 52.3702, "id": "dam"},
                {"lon": 4.9000, "lat": 52.3800},
            ],
            "budgets": [300],
            "mode": "foot",
            "resolution": 8,
        },
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["count"] == 2
    assert payload["succeeded"] == 2
    assert payload["failed"] == 0
    assert payload["results"][0]["id"] == "dam"
    assert payload["results"][0]["geojson"]["type"] == "FeatureCollection"
    assert [item["index"] for item in payload["results"]] == [0, 1]


def test_batch_reports_partial_failure(settings):
    class Flaky:
        name = "flaky"

        def __init__(self) -> None:
            self.seen = 0

        async def durations(self, origin, destinations, mode):
            self.seen += 1
            if origin[1] > 52.5:
                raise RoutingError("flaky", "no segment found near origin")
            return [0.0] * len(destinations)

        async def aclose(self):
            return None

    with TestClient(create_app(settings, Flaky())) as test_client:
        response = test_client.post(
            "/isochrones/batch",
            json={
                "origins": [
                    {"lon": 4.89, "lat": 52.37, "id": "ok"},
                    {"lon": 4.89, "lat": 52.90, "id": "bad"},
                ],
                "budgets": [300],
                "resolution": 8,
            },
        )
    payload = response.json()
    assert response.status_code == 200
    assert payload["succeeded"] == 1
    assert payload["failed"] == 1
    failed = next(item for item in payload["results"] if not item["ok"])
    assert failed["id"] == "bad"
    assert "no segment found" in failed["error"]
    assert failed["geojson"] is None


def test_batch_rejects_an_empty_origin_list(client):
    response = client.post("/isochrones/batch", json={"origins": [], "budgets": [300]})
    assert response.status_code == 422


def test_batch_rejects_too_many_origins(fake_client):
    settings = Settings(engine="fake", max_batch_origins=2, default_resolution=8)
    with TestClient(create_app(settings, fake_client)) as test_client:
        response = test_client.post(
            "/isochrones/batch",
            json={
                "origins": [{"lon": 4.89 + i / 100, "lat": 52.37} for i in range(3)],
                "budgets": [300],
            },
        )
        assert response.status_code == 422
        assert "at most 2 origins" in response.json()["detail"]


def test_batch_reuses_the_cache_for_repeated_origins(client):
    body = {
        "origins": [{"lon": 4.8952, "lat": 52.3702}] * 3,
        "budgets": [300],
        "mode": "foot",
        "resolution": 8,
    }
    response = client.post("/isochrones/batch", json=body)
    assert response.json()["succeeded"] == 3
    assert client.get("/healthz").json()["cache"]["size"] == 1


def test_batch_concurrency_is_capped_by_configuration(fake_client):
    settings = Settings(engine="fake", batch_concurrency=2, default_resolution=8)
    with TestClient(create_app(settings, fake_client)) as test_client:
        response = test_client.post(
            "/isochrones/batch",
            json={
                "origins": [{"lon": 4.89 + i / 50, "lat": 52.37} for i in range(4)],
                "budgets": [300],
                "concurrency": 32,
            },
        )
        assert response.json()["succeeded"] == 4


# --------------------------------------------------------------------------- CORS


def test_cors_headers_are_emitted():
    settings = Settings(engine="fake", cors_origins=["https://maps.example"])
    with TestClient(create_app(settings, FakeClient())) as test_client:
        response = test_client.get("/healthz", headers={"Origin": "https://maps.example"})
        assert response.headers["access-control-allow-origin"] == "https://maps.example"
