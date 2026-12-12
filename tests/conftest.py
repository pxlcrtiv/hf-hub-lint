"""Shared offline guard: no test may open a real socket."""

import urllib.request

import pytest


@pytest.fixture(autouse=True)
def _no_network(monkeypatch):
    """Block the real HTTP transport for the whole suite.

    The seam is the socket, not HubClient._get: adapter tests inject a FakeHub
    and never reach urlopen, while any accidental network call still fails.
    """

    def boom(*args, **kwargs):
        raise AssertionError("network access in tests")

    monkeypatch.setattr(urllib.request, "urlopen", boom)
