"""Isochrone service: multi-band reachability polygons from a routing engine.

The public surface is deliberately small:

* :func:`~isochrone_service.pipeline.compute_isochrone` and
  :class:`~isochrone_service.pipeline.IsochroneOptions` for library use;
* :func:`~isochrone_service.app.create_app` for the HTTP service;
* the clients in :mod:`isochrone_service.clients` for talking to (or faking) a
  routing engine;
* :mod:`isochrone_service.geometry` for the standalone computational geometry,
  which is useful on its own and has no dependencies outside the standard library.
"""

from __future__ import annotations

__version__ = "0.1.0"

__all__ = ["__version__"]
