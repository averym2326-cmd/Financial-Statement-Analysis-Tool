"""Shared synthetic SEC fixture; the test suite never needs the network."""

import json
from pathlib import Path

import pytest


@pytest.fixture
def companyfacts():
    """Return fresh facts so mutation in one test cannot affect another."""
    return json.loads((Path(__file__).parent / "fixtures/companyfacts.json").read_text())


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    """Fail immediately if an offline test accidentally contacts a service."""
    import socket

    def blocked(*args, **kwargs):
        raise AssertionError("Tests must not access the network")

    monkeypatch.setattr(socket.socket, "connect", blocked)


@pytest.fixture(autouse=True)
def isolated_growth_ledger(monkeypatch, tmp_path):
    """Headless UI tests must never write synthetic updates into the real ledger."""
    monkeypatch.setattr("data.growth_experiment.CACHE_DIR", tmp_path)
