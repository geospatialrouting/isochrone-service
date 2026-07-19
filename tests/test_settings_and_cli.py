"""Configuration loading, client construction and the command-line interface."""

from __future__ import annotations

import json

import pytest
from click.testing import CliRunner

from isochrone_service.cli import main
from isochrone_service.clients.fake import FakeClient
from isochrone_service.clients.osrm import OSRMClient
from isochrone_service.clients.valhalla import ValhallaClient
from isochrone_service.logging import JsonFormatter, get_request_id, new_request_id, set_request_id
from isochrone_service.settings import Settings, build_client, get_settings

# --------------------------------------------------------------------------- settings


def test_defaults():
    settings = Settings()
    assert settings.engine == "osrm"
    assert settings.router_url == "http://localhost:5000"
    assert settings.max_table_size == 100


def test_environment_overrides(monkeypatch):
    monkeypatch.setenv("ISOCHRONE_ENGINE", "valhalla")
    monkeypatch.setenv("ISOCHRONE_ROUTER_URL", "http://valhalla:8002/")
    monkeypatch.setenv("ISOCHRONE_MAX_SAMPLES", "1234")
    settings = get_settings()
    assert settings.engine == "valhalla"
    assert settings.router_url == "http://valhalla:8002"  # trailing slash stripped
    assert settings.max_samples == 1234


def test_cors_origins_accept_a_comma_separated_string(monkeypatch):
    monkeypatch.setenv("ISOCHRONE_CORS_ORIGINS", "https://a.example, https://b.example")
    assert get_settings().cors_origins == ["https://a.example", "https://b.example"]


def test_cors_origins_accept_a_json_list(monkeypatch):
    monkeypatch.setenv("ISOCHRONE_CORS_ORIGINS", '["https://a.example"]')
    assert get_settings().cors_origins == ["https://a.example"]


def test_router_url_must_be_http():
    with pytest.raises(ValueError, match="http://"):
        Settings(router_url="localhost:5000")


@pytest.mark.parametrize(
    "kwargs",
    [
        {"request_timeout_s": 0},
        {"max_table_size": 0},
        {"cache_size": 0},
        {"cache_ttl_s": 0},
        {"default_resolution": 2},
        {"batch_concurrency": 0},
        {"engine": "graphhopper"},
    ],
)
def test_invalid_settings_are_rejected(kwargs):
    with pytest.raises(ValueError):
        Settings(**kwargs)


def test_build_client_selects_the_engine():
    assert isinstance(build_client(Settings(engine="osrm")), OSRMClient)
    assert isinstance(build_client(Settings(engine="valhalla")), ValhallaClient)
    assert isinstance(build_client(Settings(engine="fake")), FakeClient)


def test_build_client_applies_fake_speeds():
    client = build_client(Settings(engine="fake", fake_speed_kmh=54.0))
    assert isinstance(client, FakeClient)
    assert client.speeds_kmh["car"] == 54.0
    assert client.speeds_kmh["foot"] < client.speeds_kmh["bike"] < client.speeds_kmh["car"]


# --------------------------------------------------------------------------- logging


def test_request_id_context():
    set_request_id("deadbeef")
    assert get_request_id() == "deadbeef"
    assert len(new_request_id()) == 12


def test_json_formatter_emits_one_object_with_extras():
    import logging

    record = logging.LogRecord("test", logging.INFO, __file__, 1, "hello", None, None)
    record.custom = {"a": 1}
    set_request_id("cafebabe")
    payload = json.loads(JsonFormatter().format(record))
    assert payload["message"] == "hello"
    assert payload["level"] == "INFO"
    assert payload["request_id"] == "cafebabe"
    assert payload["custom"] == {"a": 1}


def test_json_formatter_serialises_an_exception():
    import logging

    try:
        raise RuntimeError("boom")
    except RuntimeError:
        import sys

        record = logging.LogRecord(
            "test", logging.ERROR, __file__, 1, "failed", None, sys.exc_info()
        )
    payload = json.loads(JsonFormatter().format(record))
    assert "RuntimeError: boom" in payload["exception"]


# --------------------------------------------------------------------------- CLI


@pytest.fixture
def runner() -> CliRunner:
    return CliRunner()


def test_cli_help_mentions_the_subcommands(runner):
    result = runner.invoke(main, ["--help"])
    assert result.exit_code == 0
    for command in ("generate", "serve", "demo"):
        assert command in result.output


def test_cli_generate_writes_geojson(runner, tmp_path, monkeypatch):
    monkeypatch.setenv("ISOCHRONE_ENGINE", "fake")
    out = tmp_path / "out.geojson"
    result = runner.invoke(
        main,
        [
            "generate",
            "--origin",
            "52.3702,4.8952",
            "--minutes",
            "5",
            "--minutes",
            "10",
            "--mode",
            "bike",
            "--resolution",
            "10",
            "-o",
            str(out),
        ],
    )
    assert result.exit_code == 0, result.output
    payload = json.loads(out.read_text())
    assert payload["type"] == "FeatureCollection"
    assert [f["properties"]["budget_seconds"] for f in payload["features"]] == [600.0, 300.0]


def test_cli_generate_writes_to_stdout_by_default(runner, monkeypatch):
    monkeypatch.setenv("ISOCHRONE_ENGINE", "fake")
    result = runner.invoke(
        main,
        ["generate", "--origin", "52.37,4.89", "--minutes", "5", "--resolution", "8", "--quiet"],
    )
    assert result.exit_code == 0
    assert json.loads(result.output)["type"] == "FeatureCollection"


def test_cli_generate_accepts_seconds(runner, monkeypatch, tmp_path):
    monkeypatch.setenv("ISOCHRONE_ENGINE", "fake")
    out = tmp_path / "out.geojson"
    result = runner.invoke(
        main,
        [
            "generate",
            "--origin",
            "52.37,4.89",
            "--seconds",
            "450",
            "--resolution",
            "8",
            "-o",
            str(out),
        ],
    )
    assert result.exit_code == 0
    assert json.loads(out.read_text())["features"][0]["properties"]["budget_seconds"] == 450.0


def test_cli_generate_defaults_to_three_bands(runner, monkeypatch, tmp_path):
    monkeypatch.setenv("ISOCHRONE_ENGINE", "fake")
    out = tmp_path / "out.geojson"
    result = runner.invoke(
        main, ["generate", "--origin", "52.37,4.89", "--resolution", "8", "-o", str(out)]
    )
    assert result.exit_code == 0
    assert len(json.loads(out.read_text())["features"]) == 3


def test_cli_generate_supports_a_fake_barrier(runner, monkeypatch, tmp_path):
    monkeypatch.setenv("ISOCHRONE_ENGINE", "fake")
    out = tmp_path / "out.geojson"
    result = runner.invoke(
        main,
        [
            "generate",
            "--origin",
            "52.3702,4.8952",
            "--minutes",
            "15",
            "--mode",
            "bike",
            "--resolution",
            "16",
            "--barrier",
            "4.900,52.3725,4.9125,52.3785",
            "-o",
            str(out),
        ],
    )
    assert result.exit_code == 0, result.output
    blocked = json.loads(out.read_text())["features"][0]["properties"]["area_m2"]

    plain_out = tmp_path / "plain.geojson"
    runner.invoke(
        main,
        [
            "generate",
            "--origin",
            "52.3702,4.8952",
            "--minutes",
            "15",
            "--mode",
            "bike",
            "--resolution",
            "16",
            "-o",
            str(plain_out),
        ],
    )
    unblocked = json.loads(plain_out.read_text())["features"][0]["properties"]["area_m2"]
    assert blocked < unblocked


@pytest.mark.parametrize("origin", ["52.3702", "not,a,coord", "abc,def", "95.0,4.0", "52.0,200.0"])
def test_cli_rejects_bad_origins(runner, monkeypatch, origin):
    monkeypatch.setenv("ISOCHRONE_ENGINE", "fake")
    result = runner.invoke(main, ["generate", "--origin", origin, "--minutes", "5"])
    assert result.exit_code != 0


def test_cli_rejects_a_malformed_barrier(runner, monkeypatch):
    monkeypatch.setenv("ISOCHRONE_ENGINE", "fake")
    result = runner.invoke(
        main, ["generate", "--origin", "52.37,4.89", "--minutes", "5", "--barrier", "1,2,3"]
    )
    assert result.exit_code != 0
    assert "min_lon" in result.output


def test_cli_reports_a_routing_failure_cleanly(runner, monkeypatch):
    monkeypatch.setenv("ISOCHRONE_ENGINE", "osrm")
    monkeypatch.setenv("ISOCHRONE_ROUTER_URL", "http://127.0.0.1:1")
    result = runner.invoke(
        main,
        ["generate", "--origin", "52.37,4.89", "--minutes", "1", "--resolution", "4", "--quiet"],
    )
    assert result.exit_code != 0
    assert "osrm" in result.output


def test_cli_summary_goes_to_stderr(runner, monkeypatch, tmp_path):
    monkeypatch.setenv("ISOCHRONE_ENGINE", "fake")
    out = tmp_path / "out.geojson"
    result = CliRunner().invoke(
        main,
        [
            "generate",
            "--origin",
            "52.37,4.89",
            "--minutes",
            "5",
            "--resolution",
            "8",
            "-o",
            str(out),
        ],
    )
    assert result.exit_code == 0
    assert "engine=fake" in result.output


def test_cli_demo_produces_a_holed_isochrone(runner, tmp_path):
    out = tmp_path / "demo.geojson"
    result = runner.invoke(main, ["demo", "-o", str(out)])
    assert result.exit_code == 0, result.output
    payload = json.loads(out.read_text())
    assert payload["metadata"]["engine"] == "fake"
    assert max(f["properties"]["holes"] for f in payload["features"]) >= 1
