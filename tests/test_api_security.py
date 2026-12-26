"""Authentication, roles, rate limiting and card-data refusal for the transaction API.

These tests use the real FastAPI application and the real HTTP stack (TestClient). Tokens are supplied through the
environment, exactly as in production; none is hardcoded in the repository."""
import os

import pytest
from fastapi.testclient import TestClient

from pipeline import api
from pipeline.security import Authenticator, RateLimiter, load_tokens

READER = "reader-token-" + "x" * 24
WRITER = "writer-token-" + "y" * 24
ADMIN = "admin-token-" + "z" * 25


@pytest.fixture()
def tokens(monkeypatch):
    monkeypatch.setenv("API_TOKEN_READER", READER)
    monkeypatch.setenv("API_TOKEN_WRITER", WRITER)
    monkeypatch.setenv("API_TOKEN_ADMIN", ADMIN)
    monkeypatch.setenv("API_RATE_PER_SECOND", "1000")      # keep rate limiting out of auth tests
    monkeypatch.setenv("API_RATE_BURST", "1000")
    return {"reader": READER, "writer": WRITER, "admin": ADMIN}


@pytest.fixture()
def client(tokens):
    return TestClient(api.create_app(), raise_server_exceptions=False)


def auth(token):
    return {"Authorization": f"Bearer {token}"}


VALID_BODY = {"transaction_id": "TXN-1", "amount": 10.0, "time_s": 1.0,
              "features": {f"V{i}": 0.0 for i in range(1, 29)}}


# ---------------------------------------------------------------- authentication
def test_missing_token_is_401(client):
    assert client.get("/transactions").status_code == 401


def test_wrong_token_is_401(client):
    assert client.get("/transactions", headers=auth("not-a-real-token-" + "q" * 20)).status_code == 401


def test_401_carries_a_bearer_challenge(client):
    r = client.get("/fraud-alerts")
    assert r.status_code == 401 and r.headers.get("www-authenticate") == "Bearer"


def test_authorization_scheme_must_be_bearer(client):
    assert client.get("/transactions", headers={"Authorization": f"Basic {READER}"}).status_code == 401


def test_no_configured_tokens_means_no_access(monkeypatch):
    for role in ("READER", "WRITER", "ADMIN"):
        monkeypatch.delenv(f"API_TOKEN_{role}", raising=False)
    c = TestClient(api.create_app(), raise_server_exceptions=False)
    assert c.get("/transactions", headers=auth("anything-" + "a" * 30)).status_code == 401


# ---------------------------------------------------------------- roles
def test_reader_cannot_submit_transactions(client):
    assert client.post("/transactions", headers=auth(READER), json=VALID_BODY).status_code == 403


def test_writer_cannot_change_alert_status(client):
    r = client.patch("/fraud-alerts/1", headers=auth(WRITER), json={"status": "confirmed"})
    assert r.status_code == 403


def test_reader_cannot_change_alert_status(client):
    r = client.patch("/fraud-alerts/1", headers=auth(READER), json={"status": "confirmed"})
    assert r.status_code == 403


def test_role_ranking_allows_higher_roles(tokens):
    a = Authenticator({READER: "reader", WRITER: "writer", ADMIN: "admin"})

    class Req:
        def __init__(self, t): self.headers = {"authorization": f"Bearer {t}"}
    assert a.authenticate(Req(ADMIN), minimum="reader").role == "admin"
    assert a.authenticate(Req(WRITER), minimum="reader").role == "writer"
    with pytest.raises(Exception):
        a.authenticate(Req(READER), minimum="writer")


def test_token_is_never_echoed_in_responses(client):
    body = client.get("/transactions", headers=auth("bad-" + "k" * 30)).text
    assert "bad-" not in body and "kkkk" not in body


# ---------------------------------------------------------------- token configuration
def test_short_tokens_are_refused():
    with pytest.raises(RuntimeError, match="at least 24"):
        load_tokens({"API_TOKEN_READER": "short"})


def test_tokens_come_only_from_the_environment(tokens):
    assert load_tokens({"API_TOKEN_WRITER": WRITER}) == {WRITER: "writer"}
    assert load_tokens({}) == {}


# ---------------------------------------------------------------- rate limiting
def test_rate_limiter_allows_a_burst_then_blocks():
    now = [0.0]
    rl = RateLimiter(rate=1.0, burst=3, clock=lambda: now[0])
    assert [rl.allow("c") for _ in range(3)] == [True, True, True]
    assert rl.allow("c") is False


def test_rate_limiter_refills_over_time():
    now = [0.0]
    rl = RateLimiter(rate=1.0, burst=1, clock=lambda: now[0])
    assert rl.allow("c") and not rl.allow("c")
    now[0] = 1.5
    assert rl.allow("c")


def test_rate_limiter_is_per_client():
    now = [0.0]
    rl = RateLimiter(rate=1.0, burst=1, clock=lambda: now[0])
    assert rl.allow("a") and rl.allow("b")


def test_http_rate_limit_returns_429_with_retry_after(monkeypatch, tokens):
    monkeypatch.setenv("API_RATE_PER_SECOND", "0.001")
    monkeypatch.setenv("API_RATE_BURST", "2")
    c = TestClient(api.create_app(), raise_server_exceptions=False)
    codes = [c.get("/transactions", headers=auth(READER)).status_code for _ in range(4)]
    assert codes[-1] == 429
    r = c.get("/transactions", headers=auth(READER))
    assert r.status_code == 429 and r.headers.get("retry-after") == "1"


# ---------------------------------------------------------------- sensitive data is refused
@pytest.mark.parametrize("field", ["cvv", "pin", "password", "card_number", "cvc"])
def test_forbidden_fields_are_refused(client, field):
    r = client.post("/transactions", headers=auth(WRITER), json={**VALID_BODY, field: "123"})
    assert r.status_code == 422


def test_card_number_in_an_id_is_refused(client):
    r = client.post("/transactions", headers=auth(WRITER), json={**VALID_BODY, "transaction_id": "4111 1111 1111 1111"})
    assert r.status_code == 422


def test_card_number_pattern_in_a_feature_name_is_refused(client):
    body = {**VALID_BODY, "features": {**VALID_BODY["features"], "V1": 0.0}, "merchant_id": "4111111111111111"}
    assert client.post("/transactions", headers=auth(WRITER), json=body).status_code == 422


def test_unknown_fields_are_rejected(client):
    r = client.post("/transactions", headers=auth(WRITER), json={**VALID_BODY, "surprise": 1})
    assert r.status_code == 422


@pytest.mark.parametrize("token", ["NaN", "Infinity", "-Infinity"])
def test_non_finite_feature_is_rejected(client, token):
    """Standard JSON cannot carry NaN, so the test client refuses to send it. We send the raw token the way a non-standard
    client might, to prove the server's own validation rejects non-finite numbers."""
    import json
    payload = json.dumps({**VALID_BODY, "features": {**VALID_BODY["features"], "V2": 0}}).replace('"V2": 0', f'"V2": {token}')
    r = client.post("/transactions", headers={**auth(WRITER), "content-type": "application/json"}, content=payload)
    assert r.status_code == 422


@pytest.mark.parametrize("bad", [
    {"amount": -1.0}, {"time_s": -5}, {"transaction_id": ""}, {"transaction_id": "has space"},
    {"latitude": 95.0}, {"longitude": 200.0}, {"features": {"V1": 1.0}},
])
def test_invalid_fields_are_422(client, bad):
    assert client.post("/transactions", headers=auth(WRITER), json={**VALID_BODY, **bad}).status_code == 422
