"""FastAPI application: endpoints, middleware, caching and error mapping.

The application object is built by :func:`create_app` rather than created at
import time so that tests (and embedders) can inject settings and a routing
client without touching the environment. :func:`build` at the bottom of the
module is the ASGI entry point via ``uvicorn isochrone_service.app:build --factory``.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, JSONResponse

from . import __version__
from .cache import TTLCache
from .clients.base import MODES, RoutingClient, RoutingError
from .logging import configure_logging, new_request_id, set_request_id
from .models import (
    BatchIsochroneRequest,
    BatchIsochroneResponse,
    BatchItem,
    IsochroneRequest,
    VersionResponse,
)
from .pipeline import compute_isochrone
from .settings import Settings, build_client
from .ui import render_map_page

__all__ = ["build", "create_app"]

logger = logging.getLogger("isochrone_service")

REQUEST_ID_HEADER = "X-Request-ID"
CACHE_HEADER = "X-Cache"


def create_app(
    settings: Settings | None = None,
    client: RoutingClient | None = None,
) -> FastAPI:
    """Build the ASGI application.

    Passing ``client`` hands ownership to the caller: the application will not
    close it on shutdown. That is what lets a test share one deterministic
    :class:`~isochrone_service.clients.fake.FakeClient` across many requests and
    still inspect it afterwards.
    """
    settings = settings or Settings()
    configure_logging(settings.log_level)
    owns_client = client is None
    routing_client = client or build_client(settings)
    cache: TTLCache[tuple[Any, ...], dict[str, Any]] = TTLCache(
        maxsize=settings.cache_size, ttl=settings.cache_ttl_s
    )
    started_at = time.monotonic()

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        logger.info(
            "service starting", extra={"engine": routing_client.name, "url": settings.router_url}
        )
        try:
            yield
        finally:
            if owns_client:
                await routing_client.aclose()
            logger.info("service stopped")

    application = FastAPI(
        title="isochrone-service",
        version=__version__,
        summary="Multi-band reachability polygons from OSRM or Valhalla.",
        lifespan=lifespan,
    )
    application.state.settings = settings
    application.state.client = routing_client
    application.state.cache = cache

    if settings.cors_origins:
        application.add_middleware(
            CORSMiddleware,
            allow_origins=settings.cors_origins,
            allow_credentials="*" not in settings.cors_origins,
            allow_methods=["GET", "POST", "OPTIONS"],
            allow_headers=["*"],
            expose_headers=[REQUEST_ID_HEADER, CACHE_HEADER],
        )

    @application.middleware("http")
    async def request_context(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        """Attach a request ID, time the request and emit one structured access log line."""
        request_id = request.headers.get(REQUEST_ID_HEADER) or new_request_id()
        set_request_id(request_id)
        began = time.perf_counter()
        try:
            response = await call_next(request)
        except Exception:
            logger.exception(
                "request failed", extra={"path": request.url.path, "method": request.method}
            )
            raise
        elapsed = (time.perf_counter() - began) * 1000.0
        response.headers[REQUEST_ID_HEADER] = request_id
        logger.info(
            "request completed",
            extra={
                "path": request.url.path,
                "method": request.method,
                "status": response.status_code,
                "duration_ms": round(elapsed, 2),
            },
        )
        return response

    @application.exception_handler(RoutingError)
    async def _routing_error(_: Request, exc: RoutingError) -> JSONResponse:
        """Map a backend failure to 502: the client's request was fine, ours was not."""
        logger.warning("routing engine error", extra={"engine": exc.engine, "detail": exc.message})
        return JSONResponse(
            status_code=502, content={"detail": str(exc), "engine": exc.engine, "type": "routing"}
        )

    @application.exception_handler(ValueError)
    async def _value_error(_: Request, exc: ValueError) -> JSONResponse:
        """Map a domain validation failure to 400 rather than an opaque 500."""
        return JSONResponse(status_code=400, content={"detail": str(exc), "type": "validation"})

    @application.get("/healthz", tags=["ops"])
    async def healthz() -> dict[str, Any]:
        """Liveness probe. Never touches the routing engine, so it stays fast and cheap."""
        return {
            "status": "ok",
            "engine": routing_client.name,
            "uptime_s": round(time.monotonic() - started_at, 1),
            "cache": {"size": len(cache), **cache.stats.as_dict()},
        }

    @application.get("/version", response_model=VersionResponse, tags=["ops"])
    async def version() -> VersionResponse:
        """Report the build and the backend it is wired to."""
        return VersionResponse(
            name="isochrone-service",
            version=__version__,
            engine=routing_client.name,
            router_url=settings.router_url,
            modes=list(MODES),
        )

    @application.post("/isochrone", tags=["isochrone"])
    async def isochrone(payload: IsochroneRequest, response: Response) -> dict[str, Any]:
        """Compute isochrone bands for one origin and return a GeoJSON FeatureCollection."""
        _enforce_limits(payload.budgets, settings)
        key = payload.cache_key()
        cached = cache.get(key)
        if cached is not None:
            response.headers[CACHE_HEADER] = "HIT"
            return cached
        response.headers[CACHE_HEADER] = "MISS"
        result = await _compute(routing_client, payload, settings)
        cache.set(key, result)
        return result

    @application.post(
        "/isochrones/batch", response_model=BatchIsochroneResponse, tags=["isochrone"]
    )
    async def batch(payload: BatchIsochroneRequest) -> BatchIsochroneResponse:
        """Compute isochrones for many origins with bounded concurrency.

        Individual origins may fail without failing the batch; each result
        carries its own ``ok`` flag and error message.
        """
        _enforce_limits(payload.budgets, settings)
        if len(payload.origins) > settings.max_batch_origins:
            raise HTTPException(
                status_code=422,
                detail=(
                    f"batch accepts at most {settings.max_batch_origins} origins, "
                    f"got {len(payload.origins)}"
                ),
            )
        limit = min(payload.concurrency or settings.batch_concurrency, settings.batch_concurrency)
        semaphore = asyncio.Semaphore(limit)
        began = time.perf_counter()

        async def run(index: int, origin: Any) -> BatchItem:
            request = IsochroneRequest(
                lon=origin.lon,
                lat=origin.lat,
                **payload.model_dump(exclude={"origins", "concurrency"}),
            )
            async with semaphore:
                try:
                    key = request.cache_key()
                    cached = cache.get(key)
                    if cached is None:
                        cached = await _compute(routing_client, request, settings)
                        cache.set(key, cached)
                except (RoutingError, ValueError) as exc:
                    logger.warning("batch item failed", extra={"index": index, "detail": str(exc)})
                    return BatchItem(
                        index=index,
                        id=origin.id,
                        lon=origin.lon,
                        lat=origin.lat,
                        ok=False,
                        error=str(exc),
                    )
            return BatchItem(
                index=index, id=origin.id, lon=origin.lon, lat=origin.lat, ok=True, geojson=cached
            )

        items = await asyncio.gather(
            *(run(index, origin) for index, origin in enumerate(payload.origins))
        )
        succeeded = sum(1 for item in items if item.ok)
        return BatchIsochroneResponse(
            count=len(items),
            succeeded=succeeded,
            failed=len(items) - succeeded,
            elapsed_ms=round((time.perf_counter() - began) * 1000.0, 2),
            results=list(items),
        )

    @application.get("/", response_class=HTMLResponse, include_in_schema=False)
    async def index() -> HTMLResponse:
        """Serve the self-contained map UI."""
        return HTMLResponse(render_map_page(settings))

    return application


def _enforce_limits(budgets: list[float], settings: Settings) -> None:
    """Reject requests that exceed operator-configured limits, with an actionable message."""
    if len(budgets) > settings.max_budgets:
        raise HTTPException(
            status_code=422,
            detail=f"at most {settings.max_budgets} time budgets are allowed, got {len(budgets)}",
        )
    largest = max(budgets)
    if largest > settings.max_budget_seconds:
        raise HTTPException(
            status_code=422,
            detail=(
                f"time budget {largest:g}s exceeds the configured maximum of "
                f"{settings.max_budget_seconds}s"
            ),
        )


async def _compute(
    client: RoutingClient, payload: IsochroneRequest, settings: Settings
) -> dict[str, Any]:
    options = payload.to_options(
        default_resolution=settings.default_resolution,
        default_alpha_factor=settings.default_alpha_factor,
        max_samples=settings.max_samples,
    )
    result = await compute_isochrone(client, payload.origin, options)
    return result.to_geojson()


def build() -> FastAPI:
    """Return an application configured purely from the environment.

    This is the ASGI target for ``uvicorn isochrone_service.app:build --factory``
    and for the ``serve`` subcommand of the CLI.
    """
    return create_app()
