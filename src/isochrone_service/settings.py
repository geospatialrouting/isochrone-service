"""Configuration, sourced from environment variables and an optional ``.env`` file.

Every knob has an ``ISOCHRONE_`` prefixed environment variable, so a deployment
can be described entirely in a container's environment block with no config file
to mount. Limits (``max_samples``, ``max_budget_seconds``, ``max_budgets``) are
here rather than hard-coded because they are the operator's business: they are
what stops one API caller from turning a shared routing engine into their own
batch job.
"""

from __future__ import annotations

import json
from typing import Annotated, Literal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

from .clients.base import RoutingClient
from .clients.fake import Barrier, FakeClient
from .clients.osrm import OSRMClient
from .clients.valhalla import ValhallaClient

__all__ = ["Settings", "build_client", "get_settings"]


class Settings(BaseSettings):
    """Runtime configuration for the service, the CLI and the map UI."""

    model_config = SettingsConfigDict(
        env_prefix="ISOCHRONE_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    engine: Literal["osrm", "valhalla", "fake"] = Field(
        default="osrm", description="Routing backend to query."
    )
    router_url: str = Field(
        default="http://localhost:5000", description="Base URL of the routing engine."
    )
    request_timeout_s: float = Field(default=30.0, gt=0, description="Per-HTTP-request timeout.")
    max_table_size: int = Field(
        default=100, ge=1, description="Destinations per matrix call; must match the engine's cap."
    )

    max_budgets: int = Field(
        default=8, ge=1, le=32, description="Time budgets allowed per request."
    )
    max_budget_seconds: int = Field(
        default=7200, ge=60, description="Largest single time budget accepted."
    )
    max_samples: int = Field(
        default=4000, ge=32, description="Upper bound on probe points per isochrone."
    )
    default_resolution: int = Field(
        default=20, ge=4, le=80, description="Default lattice rings between origin and rim."
    )
    default_alpha_factor: float = Field(
        default=2.0, gt=0, description="Alpha radius as a multiple of sample spacing."
    )
    batch_concurrency: int = Field(
        default=4, ge=1, le=64, description="Origins processed concurrently in a batch request."
    )
    max_batch_origins: int = Field(
        default=100, ge=1, description="Origins accepted in one batch request."
    )

    cache_size: int = Field(default=256, ge=1, description="Cached isochrone responses.")
    cache_ttl_s: float = Field(default=300.0, gt=0, description="Cache entry lifetime in seconds.")

    cors_origins: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: ["*"], description="Allowed CORS origins; '*' allows all."
    )
    log_level: str = Field(default="INFO", description="Root log level.")

    tile_url: str = Field(
        default="https://tile.openstreetmap.org/{z}/{x}/{y}.png",
        description="Slippy tile template used by the map UI.",
    )
    tile_attribution: str = Field(
        default="© OpenStreetMap contributors",
        description="Attribution text shown over the map; required by most tile providers.",
    )

    fake_speed_kmh: float = Field(
        default=40.0, gt=0, description="Car speed for the 'fake' engine, in km/h."
    )
    fake_detour_factor: float = Field(
        default=1.3, gt=0, description="Distance multiplier for the 'fake' engine."
    )

    @field_validator("cors_origins", mode="before")
    @classmethod
    def _split_origins(cls, value: object) -> object:
        """Accept a comma-separated string as well as a JSON list.

        ``NoDecode`` suppresses pydantic-settings' automatic JSON parsing for
        this field so the raw environment string reaches this validator;
        otherwise ``ISOCHRONE_CORS_ORIGINS=https://a.example`` would fail with a
        JSON decode error, which is a well-known source of Dockerfile quoting
        bugs.
        """
        if isinstance(value, str):
            stripped = value.strip()
            if stripped.startswith("["):
                try:
                    return json.loads(stripped)
                except json.JSONDecodeError as exc:
                    raise ValueError(f"cors_origins looks like JSON but is invalid: {exc}") from exc
            return [item.strip() for item in stripped.split(",") if item.strip()]
        return value

    @field_validator("router_url")
    @classmethod
    def _check_url(cls, value: str) -> str:
        if not value.startswith(("http://", "https://")):
            raise ValueError("router_url must start with http:// or https://")
        return value.rstrip("/")


def build_client(settings: Settings, *, barriers: list[Barrier] | None = None) -> RoutingClient:
    """Construct the routing client described by ``settings``.

    ``barriers`` only applies to the ``fake`` engine and exists so the demo and
    the example scripts can produce interestingly shaped output without a
    routing server; real engines ignore it.
    """
    if settings.engine == "osrm":
        return OSRMClient(
            settings.router_url,
            max_table_size=settings.max_table_size,
            timeout=settings.request_timeout_s,
        )
    if settings.engine == "valhalla":
        return ValhallaClient(
            settings.router_url,
            max_table_size=settings.max_table_size,
            timeout=settings.request_timeout_s,
        )
    speeds = {
        "car": settings.fake_speed_kmh,
        "bike": settings.fake_speed_kmh / 2.7,
        "foot": settings.fake_speed_kmh / 8.3,
    }
    return FakeClient(
        speeds_kmh=speeds,
        barriers=barriers or [],
        detour_factor=settings.fake_detour_factor,
    )


def get_settings() -> Settings:
    """Return a freshly loaded :class:`Settings`.

    Deliberately *not* cached: the application creates one instance at startup
    and holds it, while tests and the CLI want to build settings from a modified
    environment without fighting a process-wide cache.
    """
    return Settings()
