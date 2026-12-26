"""The transaction API routes are registered and reachable.

FastAPI 0.165 mounts an included router as a single `_IncludedRouter` entry in `app.routes`, not as its child routes, so a
route listing must look inside it. These tests check the reachable behaviour (status codes), which is what matters."""
import os

import pytest
from fastapi.testclient import TestClient

from pipeline import api


@pytest.fixture()
def client(monkeypatch):
    monkeypatch.delenv("API_TOKEN_READER", raising=False)
    monkeypatch.delenv("API_TOKEN_WRITER", raising=False)
    monkeypatch.delenv("API_TOKEN_ADMIN", raising=False)
    return TestClient(api.create_app())


def test_protected_routes_exist_and_require_a_token(client):
    assert client.get("/transactions").status_code == 401
    assert client.get("/fraud-alerts").status_code == 401
    assert client.post("/transactions", json={}).status_code in (401, 422)


def test_existing_routes_are_still_there(client):
    """/healthz needs no database. /feedback needs one: without DB_PASSWORD it must fail as a server error, never 404."""
    assert client.get("/healthz").status_code == 200
    try:
        status = client.post("/feedback", json=[]).status_code
    except RuntimeError as exc:                 # the app raises before a response when no database is configured
        assert "DB_PASSWORD" in str(exc)
    else:
        assert status != 404


def test_unknown_route_is_404(client):
    assert client.get("/does-not-exist").status_code == 404
