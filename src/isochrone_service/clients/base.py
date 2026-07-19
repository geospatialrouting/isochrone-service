"""The routing-engine seam.

Everything the pipeline needs from a routing engine is one operation: *given one
origin and N destinations, how long does it take to reach each one?* Keeping
that behind a narrow protocol is what lets the entire test suite run with zero
network access, and what lets OSRM, Valhalla and a synthetic engine be swapped
by configuration rather than by code change.

Implementations are responsible for chunking their own matrix requests, because
the sensible chunk size is engine- and deployment-specific — OSRM's
``max-table-size`` defaults to 100, while a Valhalla instance is usually limited
by a configured matrix action budget.
"""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from typing import Protocol, TypeVar, runtime_checkable

LonLat = tuple[float, float]
T = TypeVar("T")

#: Canonical travel modes. Engine-specific names (OSRM profiles, Valhalla
#: costing models) are mapped from these by each client.
MODES = ("car", "bike", "foot")

#: Free-flow speed per mode, used only to bound the sampling radius before any
#: routing happens. Deliberately optimistic: underestimating here would clip the
#: isochrone, while overestimating only costs a few wasted samples.
MODE_MAX_SPEED_KMH: dict[str, float] = {"car": 90.0, "bike": 22.0, "foot": 6.0}


class RoutingError(RuntimeError):
    """Raised when a routing engine is unreachable or returns an unusable response.

    Carries the engine name so that batch runs can report *which* backend failed
    without the caller having to parse the message.
    """

    def __init__(self, engine: str, message: str) -> None:
        super().__init__(f"{engine}: {message}")
        self.engine = engine
        self.message = message


@runtime_checkable
class RoutingClient(Protocol):
    """One-to-many travel-time source."""

    name: str

    async def durations(
        self, origin: LonLat, destinations: Sequence[LonLat], mode: str
    ) -> list[float | None]:
        """Return travel time in seconds from ``origin`` to each destination.

        The returned list must be the same length as ``destinations`` and in the
        same order. ``None`` marks a destination the engine could not route to —
        an island, a point behind a closed barrier, or a location that failed to
        snap to the network — and is treated as "unreachable", never as zero.
        """
        ...

    async def aclose(self) -> None:
        """Release any transport resources. Safe to call more than once."""
        ...


def chunked(items: Sequence[LonLat], size: int) -> Iterator[tuple[int, Sequence[LonLat]]]:
    """Yield ``(offset, slice)`` pairs of at most ``size`` destinations.

    The offset is returned alongside each slice so callers can scatter partial
    results back into a single full-length list without tracking an index
    themselves — a common source of silently misaligned matrices.
    """
    if size < 1:
        raise ValueError("chunk size must be at least 1")
    for start in range(0, len(items), size):
        yield start, items[start : start + size]


def resolve_mode(mode: str, mapping: dict[str, T], engine: str) -> T:
    """Look up ``mode`` in an engine's mode table, or raise a helpful error.

    Used both for name mappings (canonical mode -> OSRM profile) and for value
    tables (canonical mode -> speed), hence the generic value type.
    """
    try:
        return mapping[mode]
    except KeyError:
        supported = ", ".join(sorted(mapping))
        raise RoutingError(engine, f"unsupported mode {mode!r}; supported: {supported}") from None
