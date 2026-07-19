"""Request and response schemas for the HTTP API.

Validation lives here rather than in the route handlers so that FastAPI can
reject malformed input before any work starts — and so that the same rules apply
to the CLI, which builds the same models. Limits that depend on deployment
configuration (how many budgets, how large) are enforced in the route layer
against :class:`~isochrone_service.settings.Settings`; the bounds here are the
absolute ones that are wrong under any configuration.
"""

from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from .pipeline import IsochroneOptions

__all__ = [
    "BatchIsochroneRequest",
    "BatchIsochroneResponse",
    "BatchItem",
    "IsochroneRequest",
    "Origin",
    "VersionResponse",
]

Mode = Literal["car", "bike", "foot"]
Output = Literal["cumulative", "bands"]

Longitude = Annotated[float, Field(ge=-180.0, le=180.0, description="WGS84 longitude in degrees")]
Latitude = Annotated[float, Field(ge=-90.0, le=90.0, description="WGS84 latitude in degrees")]


class IsochroneParams(BaseModel):
    """Shape parameters shared by the single and batch endpoints."""

    model_config = ConfigDict(extra="forbid")

    budgets: list[float] = Field(
        ..., min_length=1, description="Travel-time budgets in seconds, one polygon each."
    )
    mode: Mode = "car"
    output: Output = Field(
        default="cumulative",
        description="'cumulative' nests each band inside the next; 'bands' emits disjoint rings.",
    )
    resolution: int | None = Field(
        default=None, ge=4, le=80, description="Lattice rings from origin to rim; higher is finer."
    )
    alpha_factor: float | None = Field(
        default=None,
        gt=0.0,
        le=20.0,
        description="Concavity: alpha radius as a multiple of sample spacing. Lower hugs tighter.",
    )
    simplify_tolerance_m: float | None = Field(
        default=None,
        ge=0.0,
        le=5000.0,
        description="Douglas-Peucker tolerance in metres; 0 disables simplification.",
    )
    max_speed_kmh: float | None = Field(
        default=None,
        gt=0.0,
        le=400.0,
        description="Override the free-flow speed used to bound the sampling radius.",
    )
    min_area_m2: float = Field(
        default=0.0, ge=0.0, description="Discard polygon rings smaller than this."
    )

    @field_validator("budgets")
    @classmethod
    def _check_budgets(cls, value: list[float]) -> list[float]:
        for budget in value:
            if budget <= 0:
                raise ValueError("every time budget must be greater than zero seconds")
            if budget > 86400:
                raise ValueError("time budgets above 24 hours are not meaningful for isochrones")
        return sorted(set(value))

    def to_options(
        self, *, default_resolution: int, default_alpha_factor: float, max_samples: int
    ) -> IsochroneOptions:
        """Build the pipeline options, filling unset fields from service defaults."""
        return IsochroneOptions(
            budgets=tuple(self.budgets),
            mode=self.mode,
            output=self.output,
            resolution=self.resolution if self.resolution is not None else default_resolution,
            alpha_factor=(
                self.alpha_factor if self.alpha_factor is not None else default_alpha_factor
            ),
            simplify_tolerance_m=self.simplify_tolerance_m,
            max_samples=max_samples,
            max_speed_kmh=self.max_speed_kmh,
            min_area_m2=self.min_area_m2,
        )


class IsochroneRequest(IsochroneParams):
    """A single-origin isochrone request."""

    lon: Longitude
    lat: Latitude

    @model_validator(mode="after")
    def _check_origin(self) -> IsochroneRequest:
        """Catch the single most common client bug: latitude and longitude swapped.

        A latitude above 90 is impossible, so a request with ``lat`` in
        longitude range and ``lon`` clearly out of latitude range is almost
        always transposed. Saying so is far more useful than computing an
        isochrone in the wrong hemisphere.
        """
        if abs(self.lat) <= 90 and abs(self.lon) <= 180:
            return self
        raise ValueError("origin out of range; expected lon in [-180, 180] and lat in [-90, 90]")

    @property
    def origin(self) -> tuple[float, float]:
        """Return the origin as a ``(lon, lat)`` tuple, the order used everywhere else."""
        return (self.lon, self.lat)

    def cache_key(self) -> tuple[Any, ...]:
        """Return a hashable key identifying this request's *result*.

        Coordinates are rounded to six decimals (about 11 cm), well below the
        precision at which a routing engine's snapping produces a different
        answer, so that a map UI dragging a marker by a pixel still hits cache.
        """
        return (
            round(self.lon, 6),
            round(self.lat, 6),
            tuple(self.budgets),
            self.mode,
            self.output,
            self.resolution,
            self.alpha_factor,
            self.simplify_tolerance_m,
            self.max_speed_kmh,
            self.min_area_m2,
        )


class Origin(BaseModel):
    """One origin in a batch request, with an optional caller-supplied identifier."""

    model_config = ConfigDict(extra="forbid")

    lon: Longitude
    lat: Latitude
    id: str | None = Field(default=None, max_length=128, description="Echoed back in the result.")


class BatchIsochroneRequest(IsochroneParams):
    """Many origins sharing one set of shape parameters."""

    origins: list[Origin] = Field(..., min_length=1)
    concurrency: int | None = Field(
        default=None,
        ge=1,
        le=64,
        description="Origins in flight at once; capped by the service configuration.",
    )


class BatchItem(BaseModel):
    """The outcome for one origin in a batch run.

    A batch is deliberately *partially* failable: one unroutable origin must not
    discard the work already done for the other ninety-nine, so failures are
    reported per item and the HTTP status stays 200.
    """

    index: int
    id: str | None = None
    lon: float
    lat: float
    ok: bool
    geojson: dict[str, Any] | None = None
    error: str | None = None


class BatchIsochroneResponse(BaseModel):
    """The full batch result, with a summary the caller can alert on."""

    count: int
    succeeded: int
    failed: int
    elapsed_ms: float
    results: list[BatchItem]


class VersionResponse(BaseModel):
    """Payload of ``GET /version``."""

    name: str
    version: str
    engine: str
    router_url: str
    modes: list[str]
