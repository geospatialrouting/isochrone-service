# Contributing

Bug reports and pull requests are welcome.

## Setup

```bash
git clone https://github.com/geospatialrouting/isochrone-service.git
cd isochrone-service
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
```

## Before opening a pull request

```bash
ruff check .
ruff format .
pytest -q
```

CI runs the same three commands on Python 3.11, 3.12 and 3.13.

## Ground rules

- **The test suite must never touch the network.** Routing engines are reached
  through the client protocol in `isochrone_service/clients/base.py`; tests use
  `FakeClient` or an `httpx.MockTransport`. A test that needs a live OSRM or
  Valhalla server will not be merged.
- **No new heavyweight dependencies.** The geometry is hand-rolled on purpose so
  that installation works everywhere and CI stays fast. If you think a
  dependency is genuinely warranted, open an issue first and say why.
- **Geometry changes need geometry tests.** Assert on invariants — the empty
  circumcircle property, ring winding, band containment, area conservation —
  rather than on coordinate dumps, which break on every refactor.
- Public functions and classes get a docstring explaining *why* the code does
  what it does. Type hints throughout.
- Keep commits focused, and describe user-visible changes in the pull request.

## Reporting a bug

A reproduction using `--engine fake` (with `--barrier` if the shape matters) is
worth ten paragraphs of description, because it runs anywhere.
