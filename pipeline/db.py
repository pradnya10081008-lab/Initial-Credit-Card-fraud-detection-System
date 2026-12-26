"""PostgreSQL access. All SQL that writes data lives here so it can be reviewed in one place.

Design rules
  * Every batch is written in ONE transaction: transactions, fraud flags, the source cursor and the processed-file
    marker either all commit or none do. A crash can therefore never skip data or double-count it.
  * De-duplication is enforced by the database (unique txn_key + ON CONFLICT DO NOTHING), not just by the application.
  * All queries use bound parameters. Nothing user-supplied is ever formatted into SQL text.
"""
import json
import logging
from dataclasses import dataclass, field
from functools import lru_cache

import numpy as np
import pandas as pd
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import INET, JSONB, insert as pg_insert

from pipeline.schema import FEATURES
from pipeline.settings import database_url

log = logging.getLogger("pipeline.db")
CRITICAL_PROBABILITY = 0.90
metadata = sa.MetaData()

_v_cols = [sa.Column(f"v{i}", sa.Float, nullable=False) for i in range(1, 29)]
transactions = sa.Table(
    "transactions", metadata,
    sa.Column("id", sa.BigInteger, primary_key=True),
    sa.Column("txn_key", sa.Text, nullable=False), sa.Column("source", sa.Text, nullable=False),
    sa.Column("external_id", sa.Text), sa.Column("event_time", sa.DateTime(timezone=True), nullable=False),
    sa.Column("time_s", sa.Float, nullable=False), *_v_cols,
    sa.Column("amount", sa.Numeric(18, 4), nullable=False),
    sa.Column("client_ip", INET), sa.Column("account_ref", sa.Text), sa.Column("merchant_id", sa.Text),
    sa.Column("fraud_probability", sa.Float, nullable=False), sa.Column("flagged", sa.Boolean, nullable=False),
    sa.Column("model_version", sa.Text, nullable=False), sa.Column("threshold", sa.Float, nullable=False),
    sa.Column("raw", JSONB),
    sa.Column("city", sa.Text), sa.Column("state", sa.Text),
    sa.Column("latitude", sa.Float), sa.Column("longitude", sa.Float),
    sa.Column("location_source", sa.Text), sa.Column("is_demo", sa.Boolean, nullable=False, default=False),
    sa.Column("demo_label", sa.SmallInteger),
)
fraud_flags = sa.Table(
    "fraud_flags", metadata,
    sa.Column("id", sa.BigInteger, primary_key=True), sa.Column("txn_id", sa.BigInteger, nullable=False),
    sa.Column("probability", sa.Float, nullable=False), sa.Column("severity", sa.Text, nullable=False),
)
network_events = sa.Table(
    "network_events", metadata,
    sa.Column("id", sa.BigInteger, primary_key=True), sa.Column("event_key", sa.Text, nullable=False),
    sa.Column("event_time", sa.DateTime(timezone=True), nullable=False), sa.Column("source", sa.Text, nullable=False),
    sa.Column("src_ip", INET), sa.Column("dst_ip", INET), sa.Column("dst_port", sa.Integer),
    sa.Column("protocol", sa.Text), sa.Column("action", sa.Text, nullable=False), sa.Column("rule", sa.Text),
    sa.Column("country", sa.Text), sa.Column("bytes", sa.BigInteger), sa.Column("raw", JSONB),
)

# model feature name -> column name
FEATURE_TO_COLUMN = {"Time": "time_s", "Amount": "amount", **{f"V{i}": f"v{i}" for i in range(1, 29)}}


@lru_cache(maxsize=4)
def _engine_for(url_key: str, url):
    return sa.create_engine(url, pool_size=5, max_overflow=5, pool_pre_ping=True, pool_recycle=1800,
                            connect_args={"connect_timeout": 10})


def get_engine(url=None):
    """Shared engine. `url` is only passed by tests; production reads settings + Secret Manager."""
    url = url or database_url()
    return _engine_for(sa.engine.make_url(url).render_as_string(hide_password=False), url)


def _none(v):
    if v is None or (isinstance(v, float) and np.isnan(v)) or v is pd.NaT:
        return None
    return v


@dataclass
class IngestResult:
    received: int = 0
    inserted: int = 0
    duplicates: int = 0
    flagged_new: list = field(default_factory=list)    # [{txn_id, txn_key, probability, severity}]


class Repository:
    def __init__(self, engine):
        self.engine = engine

    # ------------------------------------------------------------------ health
    def ping(self) -> bool:
        with self.engine.connect() as conn:
            return conn.execute(sa.text("SELECT 1")).scalar() == 1

    # ------------------------------------------------------------------ cursors (watermarks)
    def get_cursor(self, source_id: str) -> dict | None:
        with self.engine.connect() as conn:
            row = conn.execute(sa.text("SELECT cursor FROM ingest_sources WHERE source_id = :s"), {"s": source_id}).first()
        return dict(row[0]) if row else None

    @staticmethod
    def _set_cursor(conn, source_id: str, kind: str, cursor: dict) -> None:
        conn.execute(sa.text(
            "INSERT INTO ingest_sources (source_id, kind, cursor, updated_at, last_success_at, last_error) "
            "VALUES (:s, :k, CAST(:c AS jsonb), now(), now(), NULL) "
            "ON CONFLICT (source_id) DO UPDATE SET cursor = EXCLUDED.cursor, updated_at = now(), "
            "last_success_at = now(), last_error = NULL"), {"s": source_id, "k": kind, "c": json.dumps(cursor)})

    def set_cursor(self, source_id: str, kind: str, cursor: dict) -> None:
        with self.engine.begin() as conn:
            self._set_cursor(conn, source_id, kind, cursor)

    def record_error(self, source_id: str, kind: str, message: str) -> None:
        with self.engine.begin() as conn:
            conn.execute(sa.text(
                "INSERT INTO ingest_sources (source_id, kind, last_error, updated_at) VALUES (:s, :k, :m, now()) "
                "ON CONFLICT (source_id) DO UPDATE SET last_error = EXCLUDED.last_error, updated_at = now()"),
                {"s": source_id, "k": kind, "m": message[:1000]})

    def file_processed(self, source_id: str, name: str, generation: str) -> bool:
        with self.engine.connect() as conn:
            return conn.execute(sa.text("SELECT 1 FROM ingest_files WHERE source_id=:s AND object_name=:n AND generation=:g"),
                                {"s": source_id, "n": name, "g": str(generation)}).first() is not None

    # ------------------------------------------------------------------ rejects
    def record_rejects(self, source: str, rejects: pd.DataFrame) -> None:
        if rejects is None or rejects.empty:
            return
        with self.engine.begin() as conn:
            conn.execute(sa.text("INSERT INTO ingest_rejects (source, reason, payload) VALUES (:s, :r, :p)"),
                         [{"s": source, "r": r.reason, "p": r.payload} for r in rejects.itertuples()])

    # ------------------------------------------------------------------ transactions
    def ingest_batch(self, scored: pd.DataFrame, *, model_version: str, threshold: float, source_id: str,
                     kind: str = "unknown", cursor: dict | None = None, file: tuple | None = None) -> IngestResult:
        """Write one validated + scored batch atomically.

        scored: validated rows (pipeline.schema) plus fraud_probability and flagged columns.
        cursor: new watermark for the source, committed in the same transaction.
        file:   (object_name, generation, rows) marker for object-based sources (Cloud Storage).
        """
        result = IngestResult(received=len(scored))
        records = []
        for r in scored.itertuples(index=False):
            rec = {"txn_key": r.txn_key, "source": r.source, "external_id": _none(r.external_id),
                   "event_time": r.event_time.to_pydatetime(), "client_ip": _none(r.client_ip),
                   "account_ref": _none(r.account_ref), "merchant_id": _none(r.merchant_id),
                   "fraud_probability": float(r.fraud_probability), "flagged": bool(r.flagged),
                   "model_version": model_version, "threshold": float(threshold), "raw": json.loads(r.raw_json)}
            for feat, col in FEATURE_TO_COLUMN.items():
                rec[col] = float(getattr(r, feat))
            # optional location (present only for simulated or authorised transactions; NULL otherwise)
            for col in ("city", "state", "latitude", "longitude", "location_source"):
                rec[col] = _none(getattr(r, col, None)) if hasattr(r, col) else None
            rec["is_demo"] = bool(getattr(r, "is_demo", False)) if hasattr(r, "is_demo") else False
            # ground truth for SIMULATED rows only: evaluation data, never an input to the prediction
            rec["demo_label"] = int(r.demo_label) if rec["is_demo"] and hasattr(r, "demo_label") else None
            records.append(rec)

        with self.engine.begin() as conn:
            if records:
                stmt = (pg_insert(transactions).on_conflict_do_nothing(index_elements=["txn_key"])
                        .returning(transactions.c.id, transactions.c.txn_key))
                inserted = {row.txn_key: row.id for row in conn.execute(stmt, records)}
                result.inserted = len(inserted)
                result.duplicates = len(records) - len(inserted)
                flags = []
                for rec in records:
                    txn_id = inserted.get(rec["txn_key"])
                    if txn_id is not None and rec["flagged"]:
                        severity = "critical" if rec["fraud_probability"] >= CRITICAL_PROBABILITY else "high"
                        flags.append({"txn_id": txn_id, "probability": rec["fraud_probability"], "severity": severity})
                        result.flagged_new.append({"txn_id": txn_id, "txn_key": rec["txn_key"],
                                                   "probability": rec["fraud_probability"], "severity": severity})
                if flags:
                    conn.execute(pg_insert(fraud_flags).on_conflict_do_nothing(index_elements=["txn_id"]), flags)
            if cursor is not None:
                self._set_cursor(conn, source_id, kind, cursor)
            else:
                # heartbeat for sources without a cursor (Pub/Sub, Cloud Storage); throttled so a busy push endpoint
                # does not turn one row into a hot spot
                conn.execute(sa.text(
                    "INSERT INTO ingest_sources (source_id, kind, last_success_at, updated_at) VALUES (:s, :k, now(), now()) "
                    "ON CONFLICT (source_id) DO UPDATE SET last_success_at = now(), last_error = NULL, updated_at = now() "
                    "WHERE ingest_sources.last_success_at IS NULL OR ingest_sources.last_success_at < now() - interval '10 seconds'"),
                    {"s": source_id, "k": kind})
            if file is not None:
                conn.execute(sa.text("INSERT INTO ingest_files (source_id, object_name, generation, rows_in) "
                                     "VALUES (:s, :n, :g, :r) ON CONFLICT DO NOTHING"),
                             {"s": source_id, "n": file[0], "g": str(file[1]), "r": int(file[2])})
        return result

    # ------------------------------------------------------------------ network events
    def insert_network_events(self, events: list[dict]) -> int:
        if not events:
            return 0
        with self.engine.begin() as conn:
            stmt = pg_insert(network_events).on_conflict_do_nothing(index_elements=["event_key"]).returning(network_events.c.id)
            return len(conn.execute(stmt, events).all())

    def correlate_recent(self, window_minutes: int = 30, critical_denies: int = 3) -> int:
        """Attach firewall context to recent fraud flags and escalate to 'critical' when the same client IP was blocked
        several times around the transaction. Rule-based context: the model itself never sees network data."""
        with self.engine.begin() as conn:
            res = conn.execute(sa.text("""
                UPDATE fraud_flags f
                   SET network_denies = c.blocked,
                       severity = CASE WHEN c.blocked >= :crit THEN 'critical' ELSE f.severity END
                  FROM (SELECT t.id AS txn_id,
                               count(n.id) FILTER (WHERE n.action IN ('DENY', 'THROTTLE')) AS blocked
                          FROM fraud_flags ff
                          JOIN transactions t ON t.id = ff.txn_id AND t.client_ip IS NOT NULL
                          LEFT JOIN network_events n
                                 ON n.src_ip = t.client_ip
                                AND n.event_time BETWEEN t.event_time - interval '15 minutes'
                                                     AND t.event_time + interval '5 minutes'
                         WHERE ff.created_at >= now() - make_interval(mins => :w)
                         GROUP BY t.id) c
                 WHERE c.txn_id = f.txn_id AND c.blocked IS DISTINCT FROM f.network_denies
            """), {"w": int(window_minutes), "crit": int(critical_denies)})
            return res.rowcount

    # ------------------------------------------------------------------ feedback labels
    def set_labels(self, labels: list[dict]) -> int:
        """labels: [{txn_key, label (0/1)}]. Also closes the matching review item (confirmed / dismissed)."""
        n = 0
        with self.engine.begin() as conn:
            for item in labels:
                if int(item["label"]) not in (0, 1):
                    raise ValueError("label must be 0 or 1")
                res = conn.execute(sa.text("UPDATE transactions SET label = :l, labeled_at = now() WHERE txn_key = :k"),
                                   {"l": int(item["label"]), "k": item["txn_key"]})
                if res.rowcount:
                    n += 1
                    conn.execute(sa.text(
                        "UPDATE fraud_flags SET status = CASE WHEN :l = 1 THEN 'confirmed' ELSE 'dismissed' END, "
                        "reviewed_at = COALESCE(reviewed_at, now()) "
                        "WHERE txn_id = (SELECT id FROM transactions WHERE txn_key = :k)"),
                        {"l": int(item["label"]), "k": item["txn_key"]})
        return n

    # ------------------------------------------------------------------ rescoring (after retraining a model)
    def rescore(self, scorer, limit: int = 1000) -> int:
        """Re-score rows that were scored by an older model version. Returns how many rows were updated."""
        cols = ", ".join(FEATURE_TO_COLUMN.values())
        with self.engine.connect() as conn:
            rows = pd.DataFrame(conn.execute(sa.text(
                f"SELECT id, {cols} FROM transactions WHERE model_version <> :v ORDER BY id LIMIT :n"),
                {"v": scorer.version, "n": int(limit)}).mappings().all())
        if rows.empty:
            return 0
        frame = rows.rename(columns={v: k for k, v in FEATURE_TO_COLUMN.items()})
        frame["Amount"] = frame["Amount"].astype(float)
        scored = scorer.score(frame)
        params = [{"id": int(i), "p": float(p), "f": bool(f), "v": scorer.version, "t": scorer.threshold}
                  for i, p, f in zip(rows["id"], scored["fraud_probability"], scored["flagged"])]
        with self.engine.begin() as conn:
            conn.execute(sa.text("UPDATE transactions SET fraud_probability=:p, flagged=:f, model_version=:v, "
                                 "threshold=:t, scored_at=now() WHERE id=:id"), params)
            conn.execute(sa.text("""
                INSERT INTO fraud_flags (txn_id, probability, severity)
                SELECT id, fraud_probability, CASE WHEN fraud_probability >= :crit THEN 'critical' ELSE 'high' END
                  FROM transactions WHERE id = ANY(:ids) AND flagged
                ON CONFLICT (txn_id) DO UPDATE SET probability = EXCLUDED.probability
            """), {"ids": [p["id"] for p in params], "crit": CRITICAL_PROBABILITY})
            conn.execute(sa.text("UPDATE fraud_flags SET status = 'dismissed', notes = 'rescored below threshold' "
                                 "WHERE status = 'pending' AND txn_id IN (SELECT id FROM transactions "
                                 "WHERE id = ANY(:ids) AND NOT flagged)"), {"ids": [p["id"] for p in params]})
        return len(params)

    # ------------------------------------------------------------------ reads used by the dashboard
    def mark_alerts_reviewed(self, user: str | None) -> int:
        with self.engine.begin() as conn:
            return conn.execute(sa.text("UPDATE fraud_flags SET status='reviewed', reviewed_at=now(), reviewed_by=:u "
                                        "WHERE status='pending'"), {"u": user or "unknown"}).rowcount

    def recent_transactions(self, limit: int = 100) -> pd.DataFrame:
        with self.engine.connect() as conn:
            return pd.DataFrame(conn.execute(sa.text(
                "SELECT id, event_time, source, amount::float8 AS amount, fraud_probability, flagged, label "
                "FROM transactions ORDER BY event_time DESC, id DESC LIMIT :n"), {"n": int(limit)}).mappings().all())

    def analysis_frame(self, hours: int = 24, limit: int = 50000) -> pd.DataFrame:
        """Rows in the shape the EDA code expects. Class = confirmed label when known, otherwise the model's decision;
        label_source says which."""
        cols = ", ".join(f"{col} AS \"{feat}\"" for feat, col in FEATURE_TO_COLUMN.items() if feat != "Amount")
        with self.engine.connect() as conn:
            df = pd.DataFrame(conn.execute(sa.text(
                f"SELECT {cols}, amount::float8 AS \"Amount\", COALESCE(label, flagged::int) AS \"Class\", "
                "CASE WHEN label IS NULL THEN 'model' ELSE 'confirmed' END AS label_source "
                "FROM transactions WHERE event_time >= now() - make_interval(hours => :h) "
                "ORDER BY event_time DESC LIMIT :n"), {"h": int(hours), "n": int(limit)}).mappings().all())
        return df

    def source_health(self) -> pd.DataFrame:
        with self.engine.connect() as conn:
            return pd.DataFrame(conn.execute(sa.text(
                "SELECT source_id, kind, last_success_at, last_error, updated_at FROM ingest_sources "
                "WHERE source_id NOT LIKE 'backfill:%' ORDER BY source_id")).mappings().all(),
                columns=["source_id", "kind", "last_success_at", "last_error", "updated_at"])

    def rejects_summary(self, hours: int = 24) -> pd.DataFrame:
        with self.engine.connect() as conn:
            return pd.DataFrame(conn.execute(sa.text(
                "SELECT source, split_part(reason, ':', 1) AS reason, count(*) AS rows FROM ingest_rejects "
                "WHERE received_at >= now() - make_interval(hours => :h) GROUP BY 1, 2 ORDER BY rows DESC"),
                {"h": int(hours)}).mappings().all(), columns=["source", "reason", "rows"])

    def example_features(self, flagged: bool) -> dict | None:
        cols = ", ".join(f"{col} AS \"{feat}\"" for feat, col in FEATURE_TO_COLUMN.items() if feat != "Amount")
        with self.engine.connect() as conn:
            row = conn.execute(sa.text(
                f"SELECT {cols}, amount::float8 AS \"Amount\" FROM transactions WHERE flagged = :f "
                "ORDER BY event_time DESC LIMIT 1"), {"f": flagged}).mappings().first()
        return {k: float(row[k]) for k in FEATURES} if row else None
