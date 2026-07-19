"""Command-line interface.

Everything the HTTP API can do is available without running a server, because
the most common real use of an isochrone tool is a one-off: produce a GeoJSON
file, drop it into QGIS or a web map, move on. The CLI shares the settings model
and the pipeline with the service, so a flag and its environment variable always
mean the same thing.

Run it as ``python -m isochrone_service.cli`` or via the ``isochrone-service``
console script installed by ``pip install -e .``.
"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path
from typing import Any

import click

from . import __version__
from .clients.base import RoutingError
from .clients.fake import Barrier
from .logging import configure_logging
from .pipeline import IsochroneOptions, compute_isochrone
from .settings import Settings, build_client

__all__ = ["main"]

_EPILOG = (
    "Background on isochrone generation and 15-minute-city analysis: "
    "https://www.geospatialrouting.com/python-routing-engines-isochrone-mapping/"
    "generating-isochrones-with-pysal-and-geopandas/"
)


def _parse_origin(value: str) -> tuple[float, float]:
    """Parse a ``lat,lon`` string into a ``(lon, lat)`` tuple.

    Accepts the ``lat,lon`` order because that is what people copy out of a map
    application, and returns ``(lon, lat)`` because that is the order GeoJSON and
    every routing engine use. Getting this wrong silently is a classic bug, so
    the conversion happens in exactly one place.
    """
    parts = [part.strip() for part in value.replace(";", ",").split(",")]
    if len(parts) != 2:
        raise click.BadParameter("expected 'lat,lon', for example '52.3702,4.8952'")
    try:
        lat, lon = float(parts[0]), float(parts[1])
    except ValueError as exc:
        raise click.BadParameter(f"could not parse coordinates from {value!r}") from exc
    if not -90.0 <= lat <= 90.0:
        raise click.BadParameter(f"latitude {lat} is outside [-90, 90] (is the order swapped?)")
    if not -180.0 <= lon <= 180.0:
        raise click.BadParameter(f"longitude {lon} is outside [-180, 180]")
    return (lon, lat)


@click.group(epilog=_EPILOG)
@click.version_option(__version__, prog_name="isochrone-service")
def main() -> None:
    """Generate isochrones from an OSRM or Valhalla server, or serve them over HTTP."""


@main.command()
@click.option("--origin", required=True, help="Origin as 'lat,lon', e.g. '52.3702,4.8952'.")
@click.option(
    "--minutes",
    "minutes",
    multiple=True,
    type=float,
    help="Time budget in minutes; repeat for multiple bands. Default: 5, 10, 15.",
)
@click.option("--seconds", "seconds", multiple=True, type=float, help="Time budget in seconds.")
@click.option(
    "--mode", type=click.Choice(["car", "bike", "foot"]), default="car", show_default=True
)
@click.option(
    "--output",
    type=click.Choice(["cumulative", "bands"]),
    default="cumulative",
    show_default=True,
    help="'cumulative' nests each band in the next; 'bands' emits disjoint rings.",
)
@click.option("--resolution", type=click.IntRange(4, 80), help="Lattice rings from origin to rim.")
@click.option(
    "--alpha", type=click.FloatRange(0.1, 20), help="Alpha radius as a multiple of sample spacing."
)
@click.option(
    "--simplify", type=click.FloatRange(0, 5000), help="Douglas-Peucker tolerance in metres."
)
@click.option("--max-speed-kmh", type=click.FloatRange(0.1, 400), help="Override free-flow speed.")
@click.option("--engine", type=click.Choice(["osrm", "valhalla", "fake"]), help="Routing backend.")
@click.option("--router-url", help="Base URL of the routing engine.")
@click.option(
    "--barrier",
    multiple=True,
    help="Only for --engine fake: 'min_lon,min_lat,max_lon,max_lat' impassable box.",
)
@click.option(
    "-o", "--out", type=click.Path(dir_okay=False, path_type=Path), help="Write GeoJSON here."
)
@click.option("--pretty/--compact", default=True, show_default=True, help="Indent the JSON output.")
@click.option("--quiet", is_flag=True, help="Suppress the summary written to stderr.")
def generate(
    origin: str,
    minutes: tuple[float, ...],
    seconds: tuple[float, ...],
    mode: str,
    output: str,
    resolution: int | None,
    alpha: float | None,
    simplify: float | None,
    max_speed_kmh: float | None,
    engine: str | None,
    router_url: str | None,
    barrier: tuple[str, ...],
    out: Path | None,
    pretty: bool,
    quiet: bool,
) -> None:
    """Compute isochrones for one origin and write a GeoJSON FeatureCollection.

    Without ``--out`` the GeoJSON goes to stdout, so it pipes straight into
    ``jq``, ``ogr2ogr`` or a file. The human-readable summary always goes to
    stderr and never contaminates the data stream.
    """
    configure_logging("WARNING")
    settings = _settings(engine, router_url)
    budgets = tuple(m * 60.0 for m in minutes) + tuple(seconds)
    if not budgets:
        budgets = (300.0, 600.0, 900.0)

    try:
        options = IsochroneOptions(
            budgets=budgets,
            mode=mode,
            output=output,
            resolution=resolution if resolution is not None else settings.default_resolution,
            alpha_factor=alpha if alpha is not None else settings.default_alpha_factor,
            simplify_tolerance_m=simplify,
            max_samples=settings.max_samples,
            max_speed_kmh=max_speed_kmh,
        )
    except ValueError as exc:
        raise click.ClickException(str(exc)) from exc

    client = build_client(settings, barriers=[_parse_barrier(spec) for spec in barrier])
    try:
        result = asyncio.run(_run(client, _parse_origin(origin), options))
    except RoutingError as exc:
        raise click.ClickException(str(exc)) from exc

    payload = result.to_geojson()
    text = json.dumps(payload, indent=2 if pretty else None)
    if out:
        out.write_text(text + "\n", encoding="utf-8")
    else:
        click.echo(text)
    if not quiet:
        _summarise(payload, out)


@main.command()
@click.option("--host", default="127.0.0.1", show_default=True)
@click.option("--port", default=8000, show_default=True, type=int)
@click.option("--reload", is_flag=True, help="Reload on source changes (development only).")
def serve(host: str, port: int, reload: bool) -> None:
    """Run the HTTP service and the map UI.

    Equivalent to ``uvicorn isochrone_service.app:build --factory``, but reads
    the log level from the same settings the application uses.
    """
    import uvicorn

    settings = Settings()
    uvicorn.run(
        "isochrone_service.app:build",
        factory=True,
        host=host,
        port=port,
        reload=reload,
        log_level=settings.log_level.lower(),
    )


@main.command()
@click.option(
    "-o",
    "--out",
    type=click.Path(dir_okay=False, path_type=Path),
    default=Path("isochrone-demo.geojson"),
    show_default=True,
)
def demo(out: Path) -> None:
    """Write a sample isochrone produced by the offline engine.

    Uses the synthetic backend with a barrier, so it works with no routing
    server installed and still produces a concave, holed shape worth looking at.
    """
    configure_logging("WARNING")
    settings = Settings(engine="fake")
    barriers = [
        # A "lake": enterable nowhere, crossable everywhere, so it becomes an
        # interior ring rather than a shadow.
        Barrier(4.900, 52.3725, 4.9125, 52.3785, impassable=False, penalty_s=0.0),
        # A slow crossing to the north-east, which carves a concave notch.
        Barrier(4.925, 52.380, 4.945, 52.395, impassable=False, penalty_s=240.0),
    ]
    client = build_client(settings, barriers=barriers)
    options = IsochroneOptions(budgets=(300.0, 600.0, 900.0), mode="bike", resolution=26)
    result = asyncio.run(_run(client, (4.8952, 52.3702), options))
    payload = result.to_geojson()
    out.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    _summarise(payload, out)


def _settings(engine: str | None, router_url: str | None) -> Settings:
    overrides: dict[str, Any] = {}
    if engine:
        overrides["engine"] = engine
    if router_url:
        overrides["router_url"] = router_url
    try:
        return Settings(**overrides)
    except ValueError as exc:
        raise click.ClickException(f"invalid configuration: {exc}") from exc


def _parse_barrier(spec: str) -> Barrier:
    parts = [part.strip() for part in spec.split(",")]
    if len(parts) != 4:
        raise click.BadParameter("barrier must be 'min_lon,min_lat,max_lon,max_lat'")
    try:
        values = [float(part) for part in parts]
    except ValueError as exc:
        raise click.BadParameter(f"barrier {spec!r} contains a non-numeric bound") from exc
    try:
        return Barrier(*values)
    except ValueError as exc:
        raise click.BadParameter(str(exc)) from exc


async def _run(client: Any, origin: tuple[float, float], options: IsochroneOptions) -> Any:
    try:
        return await compute_isochrone(client, origin, options)
    finally:
        await client.aclose()


def _summarise(payload: dict[str, Any], out: Path | None) -> None:
    meta = payload.get("metadata", {})
    lines = [
        f"engine={meta.get('engine')} mode={meta.get('mode')} output={meta.get('output')}",
        f"samples: {meta.get('samples_routed')}/{meta.get('samples_requested')} routed"
        f" (spacing {meta.get('sampling', {}).get('spacing_m')} m,"
        f" alpha {meta.get('sampling', {}).get('alpha_m')} m)",
    ]
    for feature in payload.get("features", []):
        props = feature["properties"]
        lines.append(
            f"  {props['budget_minutes']:>6} min -> {props['area_km2']:>9.3f} km²"
            f"  components={props['components']} holes={props['holes']}"
            f" compactness={props['compactness']}"
        )
    if out:
        lines.append(f"written to {out}")
    click.echo("\n".join(lines), err=True)


if __name__ == "__main__":  # pragma: no cover - module entry point
    sys.exit(main())
