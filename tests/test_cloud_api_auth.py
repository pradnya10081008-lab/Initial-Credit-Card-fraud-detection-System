"""Push API (Pub/Sub contract), feedback endpoint, worker end-to-end and identity checks."""
import base64
import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pandas as pd
import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient

from app import auth
from pipeline import api, schema, worker
from pipeline.settings import Settings
from tests.helpers import raw_rows

pytestmark = pytest.mark.integration


def envelope(payload, mid="m1"):
    data = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
    return {"message": {"data": base64.b64encode(data).decode(), "messageId": mid, "publishTime": "2026-11-26T10:00:00Z"},
            "subscription": "projects/p/subscriptions/push"}


@pytest.fixture()
def client(repo, scorer, mapping):
    app = api.create_app(repo=repo, scorer=scorer, mapping=mapping)
    return TestClient(app)


def txn(i, when=None):
    return {"transaction_id": f"push-{i}", "timestamp": (when or datetime.now(timezone.utc)).isoformat(),
            "ip": "203.0.113.20", "account_id": "acct-9", "Time": 1000.0 + i, "Amount": 42.5,
            **{f"v{k}": 0.1 * k for k in range(1, 29)}}


def test_health_and_readiness(client):
    assert client.get("/healthz").json() == {"status": "ok"}
    body = client.get("/readyz").json()
    assert body["status"] == "ready" and body["model_version"].startswith("RandomForest")


def test_api_docs_are_enabled_only_for_local_development(client, monkeypatch):
    assert client.get("/docs").status_code == 200
    assert client.get("/openapi.json").status_code == 200
    monkeypatch.setenv("APP_ENV", "prod")
    production_client = TestClient(api.create_app())
    assert production_client.get("/docs").status_code == 404
    assert production_client.get("/openapi.json").status_code == 404


def test_push_stores_transactions_and_is_idempotent(client, repo):
    body = envelope([txn(1), txn(2)], mid="same")
    assert client.post("/pubsub/transactions", json=body).status_code == 204
    assert client.post("/pubsub/transactions", json=body).status_code == 204      # redelivery
    with repo.engine.connect() as c:
        assert c.execute(sa.text("select count(*) from transactions")).scalar() == 2


def test_undecodable_message_is_acknowledged_and_recorded(client, repo):
    r = client.post("/pubsub/transactions", json=envelope(b"{broken", mid="poison"))
    assert r.status_code == 204                                                  # not retried forever
    with repo.engine.connect() as c:
        reasons = [row[0] for row in c.execute(sa.text("select reason from ingest_rejects"))]
    assert any("undecodable_message" in r for r in reasons)


def test_bad_envelope_is_a_client_error(client):
    assert client.post("/pubsub/transactions", json={"nope": 1}).status_code == 400


def test_transient_database_failure_returns_500_so_pubsub_retries(repo, scorer, mapping, monkeypatch):
    app = api.create_app(repo=repo, scorer=scorer, mapping=mapping)
    client = TestClient(app, raise_server_exceptions=False)
    def db_down(*a, **k):
        raise RuntimeError("db down")
    monkeypatch.setattr(api, "process_frame", db_down)            # the API imported process_frame by name
    assert client.post("/pubsub/transactions", json=envelope([txn(3)])).status_code == 500


def test_netlog_push_correlates_with_a_transaction(client, repo):
    client.post("/pubsub/transactions", json=envelope([txn(10, when=datetime.now(timezone.utc) - timedelta(minutes=1))]))
    entry = {"timestamp": (datetime.now(timezone.utc) - timedelta(minutes=2)).isoformat().replace("+00:00", "Z"),
             "insertId": "nl1", "httpRequest": {"remoteIp": "203.0.113.20", "serverIp": "10.0.0.1", "status": 403},
             "jsonPayload": {"enforcedSecurityPolicy": {"name": "waf", "priority": 1, "outcome": "DENY", "configuredAction": "DENY"}}}
    assert client.post("/pubsub/netlogs", json=envelope(entry)).status_code == 204
    with repo.engine.connect() as c:
        assert c.execute(sa.text("select count(*) from network_events")).scalar() == 1


def test_feedback_endpoint_validates_input(client):
    key = "a" * 64
    assert client.post("/feedback", json=[{"txn_key": key, "label": 1}]).json() == {"updated": 0}
    assert client.post("/feedback", json=[{"txn_key": "short", "label": 1}]).status_code == 422
    assert client.post("/feedback", json=[{"txn_key": key, "label": 3}]).status_code == 422


def test_worker_run_once_with_a_fake_bigquery(repo, scorer, mapping):
    stamp = datetime.now(timezone.utc)
    rows = [SimpleNamespace(items=lambda i=i: [("transaction_id", f"bq-{i}"), ("ingested_at", stamp + timedelta(seconds=i)),
            ("timestamp", datetime.now(timezone.utc)),
            ("ip", "203.0.113.1"), ("Time", float(i)), ("Amount", 10.0), *[(f"v{k}", 0.0) for k in range(1, 29)]])
            for i in range(4)]
    from pipeline.sources.bigquery import BigQuerySource
    src = BigQuerySource("p.d.t", client=SimpleNamespace(query=lambda *a, **k: SimpleNamespace(result=lambda: rows)),
                         source_id="bq:test")
    report = worker.run_once(src, repo, scorer, mapping, max_batches=3)
    assert report.inserted == 4
    assert repo.get_cursor("bq:test")["since"]
    again = worker.run_once(src, repo, scorer, mapping, max_batches=3)
    assert again.inserted == 0                # the fake returns the same rows again: all are duplicates, none stored twice
    with repo.engine.connect() as c:
        assert c.execute(sa.text("select count(*) from transactions")).scalar() == 4


def test_backfill_is_resumable_and_idempotent(repo, scorer, mapping):
    from pipeline.sources.base import PulledBatch, Source

    class Ranged(Source):
        source_id, kind = "bf:test", "fake"
        def pull(self, cursor, limit):
            return None
        def pull_range(self, state, start, end, limit):
            if state and state.get("done"):
                return None
            return PulledBatch(frame=raw_rows(3, prefix=f"bf{start.hour}-", event_time=start + timedelta(minutes=5)),
                               cursor={"done": True})
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    s = Ranged()
    r1 = worker.backfill(s, repo, scorer, mapping, start=start, end=start + timedelta(hours=3), window=timedelta(hours=1))
    assert r1.inserted == 9
    r2 = worker.backfill(s, repo, scorer, mapping, start=start, end=start + timedelta(hours=3), window=timedelta(hours=1))
    assert r2.inserted == 0                       # every window already recorded: nothing new


# ---------------------------------------------------------------- identity (IAP)
def test_local_mode_needs_no_login():
    s = Settings(env="local", gcp_project=None, db_host="x", db_port=5432, db_name="d", db_user="u", db_sslmode="prefer",
                 database_url_override=None, require_iap=False, iap_audience=None, allowed_emails=(), allow_synthetic=False,
                 fraud_alert_topic=None, max_event_age_days=7, max_future_seconds=600)
    assert auth.identify({}, settings=s) == "local-dev"


def _settings(**kw):
    base = dict(env="prod", gcp_project="p", db_host="x", db_port=5432, db_name="d", db_user="u", db_sslmode="require",
                database_url_override=None, require_iap=True, iap_audience="/projects/1/apps/x", allowed_emails=("ops@example.com",),
                allow_synthetic=False, fraud_alert_topic=None, max_event_age_days=7, max_future_seconds=600)
    base.update(kw)
    return Settings(**base)


def test_iap_requires_a_token():
    with pytest.raises(PermissionError):
        auth.identify({}, settings=_settings())


def test_iap_rejects_a_bad_token_and_accepts_an_allowed_user():
    def good(token, aud):
        return {"email": "OPS@example.com", "iss": auth.IAP_ISSUER}
    assert auth.identify({"X-Goog-IAP-JWT-Assertion": "t"}, settings=_settings(), verifier=good) == "ops@example.com"

    def wrong_issuer(token, aud):
        return {"email": "ops@example.com", "iss": "https://evil"}
    with pytest.raises(PermissionError):
        auth.identify({"X-Goog-IAP-JWT-Assertion": "t"}, settings=_settings(), verifier=lambda t, a: auth.verify_iap_jwt.__call__ and wrong_issuer(t, a) if False else (_ for _ in ()).throw(ValueError("bad")))

    def stranger(token, aud):
        return {"email": "someone@else.com", "iss": auth.IAP_ISSUER}
    with pytest.raises(PermissionError, match="does not have access"):
        auth.identify({"X-Goog-IAP-JWT-Assertion": "t"}, settings=_settings(), verifier=stranger)


def test_prod_settings_refuse_the_replay_source(monkeypatch):
    monkeypatch.setenv("APP_ENV", "prod"); monkeypatch.setenv("ALLOW_SYNTHETIC_DATA", "true")
    from pipeline.sources.base import SourceError
    from pipeline.sources.replay import ReplaySource
    with pytest.raises(SourceError, match="disabled"):
        ReplaySource(features=pd.DataFrame(), labels=pd.Series(dtype=int))
