"""Alert review: stored in PostgreSQL, audited, and visible afterwards. Uses a real database and the real HTTP API."""
import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient

from pipeline import api, simulator
from pipeline.db import Repository
from pipeline.schema import load_mapping
from pipeline.scoring import Scorer

pytestmark = pytest.mark.integration
ADMIN = "adm-" + "a" * 30
READER = "rdr-" + "r" * 30


@pytest.fixture()
def seeded(engine, scorer):
    """A few real simulated transactions, so there are genuine flagged alerts to review."""
    X, y = simulator.load_held_out()
    sim = simulator.Simulator(engine, X, y, scorer, seed=21)
    for _ in range(60):
        sim.process_one(0.3)
    with engine.connect() as c:
        n = c.execute(sa.text("SELECT count(*) FROM fraud_flags")).scalar()
    assert n > 0, "the seeded data must contain alerts to review"
    return engine


@pytest.fixture()
def client(seeded, scorer, monkeypatch):
    monkeypatch.setenv("API_TOKEN_ADMIN", ADMIN)
    monkeypatch.setenv("API_TOKEN_READER", READER)
    monkeypatch.setenv("API_RATE_PER_SECOND", "1000")
    monkeypatch.setenv("API_RATE_BURST", "1000")
    app = api.create_app(repo=Repository(seeded), scorer=scorer, mapping=load_mapping())
    return TestClient(app, raise_server_exceptions=False)


def hdr(t):
    return {"Authorization": f"Bearer {t}"}


def first_alert_id(client):
    return client.get("/fraud-alerts?limit=1", headers=hdr(READER)).json()["items"][0]["alert_id"]


def test_alerts_come_from_the_database_with_investigation_fields(client):
    items = client.get("/fraud-alerts?limit=5", headers=hdr(READER)).json()["items"]
    assert items
    for a in items:
        assert {"alert_id", "amount", "probability", "severity", "status", "detected_at", "is_demo"} <= set(a)
        assert a["status"] in {"pending", "reviewed", "confirmed", "dismissed"}


def test_confirm_then_history_shows_the_decision_and_note(client):
    aid = first_alert_id(client)
    r = client.patch(f"/fraud-alerts/{aid}", headers=hdr(ADMIN), json={"status": "confirmed", "note": "chargeback received"})
    assert r.status_code == 200 and r.json()["status"] == "confirmed"
    hist = client.get(f"/fraud-alerts/{aid}/history", headers=hdr(READER)).json()["decisions"]
    assert hist[0]["to_status"] == "confirmed" and hist[0]["note"] == "chargeback received"
    assert hist[0]["action"] == "confirm"


def test_dismiss_records_a_false_positive(client):
    aid = first_alert_id(client)
    client.patch(f"/fraud-alerts/{aid}", headers=hdr(ADMIN), json={"status": "dismissed", "note": "customer confirmed purchase"})
    items = client.get("/fraud-alerts?status=dismissed", headers=hdr(READER)).json()["items"]
    assert any(i["alert_id"] == aid for i in items)


def test_every_decision_is_audited_with_from_and_to_status(client, engine):
    aid = first_alert_id(client)
    client.patch(f"/fraud-alerts/{aid}", headers=hdr(ADMIN), json={"status": "reviewed"})
    client.patch(f"/fraud-alerts/{aid}", headers=hdr(ADMIN), json={"status": "confirmed"})
    with engine.connect() as c:
        rows = c.execute(sa.text("SELECT from_status, to_status FROM alert_actions WHERE flag_id = :i ORDER BY id"),
                         {"i": aid}).all()
    assert [tuple(r) for r in rows] == [("pending", "reviewed"), ("reviewed", "confirmed")]


def test_reviewer_is_a_token_fingerprint_never_the_token(client, engine):
    aid = first_alert_id(client)
    client.patch(f"/fraud-alerts/{aid}", headers=hdr(ADMIN), json={"status": "confirmed"})
    with engine.connect() as c:
        who = c.execute(sa.text("SELECT reviewed_by FROM fraud_flags WHERE id = :i"), {"i": aid}).scalar()
    assert who.startswith("token:") and ADMIN not in who and len(who) == len("token:") + 8


def test_reader_cannot_change_status(client):
    aid = first_alert_id(client)
    assert client.patch(f"/fraud-alerts/{aid}", headers=hdr(READER), json={"status": "confirmed"}).status_code == 403


def test_unknown_alert_is_404(client):
    assert client.patch("/fraud-alerts/99999999", headers=hdr(ADMIN), json={"status": "confirmed"}).status_code == 404
    assert client.get("/fraud-alerts/99999999/history", headers=hdr(READER)).status_code == 404


def test_invalid_status_is_422(client):
    aid = first_alert_id(client)
    assert client.patch(f"/fraud-alerts/{aid}", headers=hdr(ADMIN), json={"status": "deleted"}).status_code == 422


def test_overlong_note_is_422(client):
    aid = first_alert_id(client)
    r = client.patch(f"/fraud-alerts/{aid}", headers=hdr(ADMIN), json={"status": "reviewed", "note": "x" * 501})
    assert r.status_code == 422


def test_alert_status_is_only_changed_by_the_database_constraint_path(engine):
    """The dashboard role can update status and audit notes but not delete alerts."""
    with engine.connect() as c:
        c.execute(sa.text("SET ROLE fraud_app"))
        with pytest.raises(sa.exc.ProgrammingError):
            c.execute(sa.text("DELETE FROM fraud_flags"))
        c.rollback()
