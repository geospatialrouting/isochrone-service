"""Shared fixtures. Nothing here touches the network."""

from __future__ import annotations

import random

import pytest

from isochrone_service.clients.fake import Barrier, FakeClient
from isochrone_service.settings import Settings

AMSTERDAM = (4.8952, 52.3702)


@pytest.fixture
def settings() -> Settings:
    """Service settings wired to the offline engine, with a small cache."""
    return Settings(engine="fake", cache_size=8, cache_ttl_s=60.0, default_resolution=12)


@pytest.fixture
def fake_client() -> FakeClient:
    """A plain synthetic engine: circular reachability, no obstacles."""
    return FakeClient(speeds_kmh={"car": 40.0, "bike": 15.0, "foot": 5.0})


@pytest.fixture
def lake_client() -> FakeClient:
    """A synthetic engine with an interior no-go zone, producing a holed isochrone."""
    lake = Barrier(4.900, 52.3725, 4.9125, 52.3785, impassable=False, penalty_s=0.0)
    return FakeClient(speeds_kmh={"car": 40.0, "bike": 15.0, "foot": 5.0}, barriers=[lake])


@pytest.fixture
def rng() -> random.Random:
    """A seeded RNG, so a failing randomised test fails the same way twice."""
    return random.Random(20260719)
