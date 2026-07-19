"""Allow ``python -m isochrone_service`` as a shorthand for the CLI."""

from __future__ import annotations

import sys

from .cli import main

if __name__ == "__main__":  # pragma: no cover - module entry point
    sys.exit(main())
