"""Structured JSON logging with per-request correlation IDs.

A service that fans one HTTP request out into twenty matrix queries is
impossible to debug from unstructured lines. Every record emitted here is a
single JSON object on one line, which is what log shippers, ``jq`` and every
hosted log product expect, and every record carries the ``request_id`` of the
request that produced it.

The ID lives in a :class:`~contextvars.ContextVar`, so it propagates through
``await`` boundaries and concurrent tasks without being threaded through every
function signature — which is exactly the property a thread-local would not give
us under asyncio.
"""

from __future__ import annotations

import json
import logging
import sys
import uuid
from contextvars import ContextVar
from typing import Any

__all__ = [
    "JsonFormatter",
    "configure_logging",
    "get_request_id",
    "new_request_id",
    "set_request_id",
]

_request_id: ContextVar[str | None] = ContextVar("request_id", default=None)

# Attributes LogRecord always carries; anything else was added by the caller via
# `extra=` and is worth forwarding into the JSON payload.
_STANDARD_ATTRS = frozenset(
    [
        "args",
        "asctime",
        "created",
        "exc_info",
        "exc_text",
        "filename",
        "funcName",
        "levelname",
        "levelno",
        "lineno",
        "module",
        "msecs",
        "message",
        "msg",
        "name",
        "pathname",
        "process",
        "processName",
        "relativeCreated",
        "stack_info",
        "thread",
        "threadName",
        "taskName",
    ]
)


def new_request_id() -> str:
    """Return a fresh short request ID (the first 12 hex digits of a UUID4)."""
    return uuid.uuid4().hex[:12]


def set_request_id(request_id: str) -> None:
    """Bind ``request_id`` to the current async context."""
    _request_id.set(request_id)


def get_request_id() -> str | None:
    """Return the request ID bound to the current context, if any."""
    return _request_id.get()


class JsonFormatter(logging.Formatter):
    """Render log records as single-line JSON objects."""

    def format(self, record: logging.LogRecord) -> str:
        """Return the record as compact JSON, including any ``extra=`` fields."""
        payload: dict[str, Any] = {
            "ts": self.formatTime(record, "%Y-%m-%dT%H:%M:%S%z"),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        request_id = get_request_id()
        if request_id:
            payload["request_id"] = request_id
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        for key, value in record.__dict__.items():
            if key not in _STANDARD_ATTRS and not key.startswith("_"):
                payload[key] = _safe(value)
        return json.dumps(payload, separators=(",", ":"), default=str)


def _safe(value: Any) -> Any:
    if isinstance(value, str | int | float | bool | type(None) | list | dict):
        return value
    return repr(value)


def configure_logging(level: str = "INFO", *, stream: Any = None) -> None:
    """Install the JSON formatter on the root logger.

    Replaces existing handlers rather than adding to them, so that running under
    uvicorn — which installs its own handlers — produces one JSON line per event
    instead of one JSON line plus one plain-text duplicate.
    """
    handler = logging.StreamHandler(stream or sys.stdout)
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger()
    root.handlers = [handler]
    root.setLevel(level.upper())
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        logger = logging.getLogger(name)
        logger.handlers = []
        logger.propagate = True
