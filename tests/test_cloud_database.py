"""Real PostgreSQL tests (the embedded server from the pgserver package is started once for the session)."""
from datetime import datetime, timedelta, timezone

import pandas as pd
import pytest
import sqlalchemy as sa

from pipeline import migrate, schema
from pipeline.db import Repository
from pipeline.netlogs.model import NetworkEvent
from pipeline.scoring import Scorer
from pipeline.worker import process_frame
from tests.helpers import raw_rows

pytestmark = pytest.mark.integration


def scored_batch(scorer, mapping, raw, source="unit"):
    v = schema.validate_frame(schema.map_frame(raw, mapping), mapping, source=source)
    return v, v.valid.join(scorer.score(v.valid)) if len(v.valid) else v.valid


def test_migrations_apply_once_and_are_recorded(pg_url):
    eng = sa.create_engine(pg_url)
    assert migrate.migrate(eng) == []                            # already applied by the fixture
    assert [done for _, done in migrate.status(eng)] == [True] * len(migrate.status(eng))
    eng.dispose()


def test_expected_tables_indexes_and_view_exist(engine):
    with engine.connect() as c:
        tables = {r[0] for r in c.execute(sa.text("select tablename from pg_tables where schemaname='public'"))}
        assert {"transactions", "fraud_flags", "network_events", "ingest_sources", "ingest_files",
                "ingest_rejects", "schema_migrations"} <= tables
        indexes = {r[0] for r in c.execute(sa.text("select indexname from pg_indexes where tablename='transactions'"))}
        assert {"transactions_txn_key_uq", "transactions_event_time_idx", "transactions_flagged_time_idx",
                "transactions_account_time_idx", "transactions_ip_time_idx"} <= indexes
        views = {r[0] for r in c.execute(sa.text("select viewname from pg_views where schemaname='public'"))}
        assert "v_txn_network_context" in views


def test_money_and_probability_constraints_are_enforced(engine):
    with engine.begin() as c:
        with pytest.raises(sa.exc.IntegrityError):
            c.execute(sa.text("INSERT INTO transactions (txn_key,source,event_time,time_s,amount,fraud_probability,flagged,"
                              "model_version,threshold," + ",".join(f"v{i}" for i in range(1, 29)) + ") VALUES "
                              "('k','s',now(),0,-5,0.5,false,'m',0.5," + ",".join(["0"] * 28) + ")"))


def test_ingest_stores_scores_and_flags_and_dedupes(repo, scorer, mapping):
    raw = raw_rows(12, fraud_like=4, seed=2)
    v, scored = scored_batch(scorer, mapping, raw)
    first = repo.ingest_batch(scored, model_version=scorer.version, threshold=scorer.threshold, source_id="s1",
                              kind="unit", cursor={"n": 1})
    assert first.inserted == len(scored) and first.duplicates == 0
    assert len(first.flagged_new) == int(scored["flagged"].sum())
    again = repo.ingest_batch(scored, model_version=scorer.version, threshold=scorer.threshold, source_id="s1",
                              kind="unit", cursor={"n": 2})
    assert again.inserted == 0 and again.duplicates == len(scored) and again.flagged_new == []
    assert repo.get_cursor("s1") == {"n": 2}


def test_batch_is_all_or_nothing(repo, scorer, mapping, monkeypatch):
    v, scored = scored_batch(scorer, mapping, raw_rows(5, seed=9))
    before = repo.recent_transactions(1000).shape[0]
    original = Repository._set_cursor

    def boom(conn, *a, **k):
        raise RuntimeError("simulated crash between the rows and the cursor")
    monkeypatch.setattr(Repository, "_set_cursor", staticmethod(boom))
    with pytest.raises(RuntimeError):
        repo.ingest_batch(scored, model_version=scorer.version, threshold=scorer.threshold, source_id="s2",
                          kind="unit", cursor={"n": 1})
    monkeypatch.setattr(Repository, "_set_cursor", original)
    assert repo.recent_transactions(1000).shape[0] == before        # the rows were rolled back too
    assert repo.get_cursor("s2") is None


def test_redelivery_after_a_crash_is_harmless(repo, scorer, mapping):
    """Pub/Sub redelivers unacknowledged messages: the same batch twice must store each transaction once."""
    v, scored = scored_batch(scorer, mapping, raw_rows(6, seed=4), source="pubsub")
    repo.ingest_batch(scored, model_version=scorer.version, threshold=scorer.threshold, source_id="p", kind="pubsub")
    repo.ingest_batch(scored, model_version=scorer.version, threshold=scorer.threshold, source_id="p", kind="pubsub")
    with repo.engine.connect() as c:
        assert c.execute(sa.text("select count(*) from transactions")).scalar() == 6


def test_least_privilege_for_the_dashboard_role(engine):
    """fraud_app may read and review alerts only. It can never insert, change or delete transactions."""
    denied = ["DELETE FROM transactions", "INSERT INTO ingest_rejects(source,reason) VALUES('x','y')",
              "UPDATE transactions SET flagged = false", "DROP TABLE transactions"]
    allowed = ["SELECT count(*) FROM transactions", "UPDATE fraud_flags SET status = status"]
    for stmt in denied + allowed:
        with engine.connect() as c:
            c.execute(sa.text("SET ROLE fraud_app"))
            try:
                c.execute(sa.text(stmt))
                result = "allowed"
            except sa.exc.ProgrammingError:
                result = "denied"
            finally:
                c.rollback()
        expected = "allowed" if stmt in allowed else "denied"
        assert result == expected, stmt


def test_ingest_role_cannot_delete(engine):
    with engine.connect() as c:
        c.execute(sa.text("SET ROLE fraud_ingest"))
        with pytest.raises(sa.exc.ProgrammingError):
            c.execute(sa.text("DELETE FROM transactions"))
        c.rollback()


def test_labels_close_the_review_item(repo, scorer, mapping):
    v, scored = scored_batch(scorer, mapping, raw_rows(12, fraud_like=3, seed=5))
    res = repo.ingest_batch(scored, model_version=scorer.version, threshold=scorer.threshold, source_id="l", kind="unit")
    assert res.flagged_new
    key = scored.loc[scored["flagged"], "txn_key"].iloc[0]
    assert repo.set_labels([{"txn_key": key, "label": 0}]) == 1
    with repo.engine.connect() as c:
        status = c.execute(sa.text("select f.status from fraud_flags f join transactions t on t.id=f.txn_id where t.txn_key=:k"),
                           {"k": key}).scalar()
    assert status == "dismissed"
    with pytest.raises(ValueError):
        repo.set_labels([{"txn_key": key, "label": 7}])


def test_network_events_correlate_with_flagged_transactions(repo, scorer, mapping):
    now = datetime.now(timezone.utc)
    raw = raw_rows(4, fraud_like=4, seed=8, ip="198.51.100.9", event_time=now - timedelta(minutes=1))
    v, scored = scored_batch(scorer, mapping, raw)
    repo.ingest_batch(scored, model_version=scorer.version, threshold=scorer.threshold, source_id="n", kind="unit")
    events = [NetworkEvent(event_time=now - timedelta(minutes=2 + i), source="cloud_armor", src_ip="198.51.100.9",
                           action="DENY", rule="block#1", insert_id=f"e{i}").to_record() for i in range(4)]
    assert repo.insert_network_events(events) == 4
    assert repo.insert_network_events(events) == 0                         # idempotent
    repo.correlate_recent(window_minutes=60, critical_denies=3)
    with repo.engine.connect() as c:
        rows = c.execute(sa.text("select f.network_denies, f.severity from fraud_flags f")).all()
    assert rows and all(r.network_denies == 4 for r in rows)
    assert all(r.severity == "critical" for r in rows)


def test_rescoring_updates_stale_rows_and_keeps_fresh_ones(repo, scorer, mapping):
    v, scored = scored_batch(scorer, mapping, raw_rows(5, seed=6))
    repo.ingest_batch(scored, model_version="old-model-000000000000", threshold=0.46, source_id="r", kind="unit")
    assert repo.rescore(scorer, limit=100) == 5
    assert repo.rescore(scorer, limit=100) == 0                              # nothing stale any more


def test_worker_reports_mapping_and_validation_counts(repo, scorer, mapping):
    raw = raw_rows(5, seed=12)
    raw.loc[0, "amount"] = -1
    report = process_frame(repo, scorer, raw, source="unit", source_id="w", kind="unit", mapping=mapping)
    assert (report.received, report.rejected, report.inserted) == (5, 1, 4)


def test_fraud_queries_file_runs_against_the_schema(engine, repo, scorer, mapping):
    """Every named query in pipeline/sql/fraud_queries.sql must execute on a real database."""
    import re
    from pathlib import Path
    v, scored = scored_batch(scorer, mapping, raw_rows(8, fraud_like=3, seed=21))
    repo.ingest_batch(scored, model_version=scorer.version, threshold=scorer.threshold, source_id="q", kind="unit")
    text = Path("pipeline/sql/fraud_queries.sql").read_text(encoding="utf-8")
    blocks = re.split(r"^-- name: ", text, flags=re.M)[1:]
    assert len(blocks) == 10
    with engine.connect() as c:
        for block in blocks:
            name, _, body = block.partition("\n")
            c.execute(sa.text(body.rstrip().rstrip(";")))
            c.rollback()
