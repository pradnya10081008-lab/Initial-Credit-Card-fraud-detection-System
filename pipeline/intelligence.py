"""Data for the Fraud Intelligence Center. Every number comes from PostgreSQL, never from a static report.

Definitions (also shown on the dashboard):
  Total transactions            every stored transaction in the window
  Successful transactions       transactions the model did NOT flag (no suspicion raised)
  Fraudulent transactions       transactions the model flagged as potential fraud
  Fraud detection rate          flagged / total   (a share of traffic flagged, not proven fraud)
  Suspicious value              sum of amounts of flagged transactions
  Confirmed-fraud precision     confirmed fraud / (confirmed fraud + dismissed), only from reviewed alerts
A demonstration (simulated) transaction is counted in the same KPIs, so the dashboard always shows whether a figure
includes simulated rows (see the 'demo' split).
"""
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

import pandas as pd
import sqlalchemy as sa


@dataclass
class Kpis:
    total: int = 0
    successful: int = 0
    flagged: int = 0
    suspicious_value: float = 0.0
    total_value: float = 0.0
    confirmed: int = 0
    dismissed: int = 0
    pending: int = 0
    demo_total: int = 0
    real_total: int = 0

    @property
    def detection_rate(self) -> float:
        return self.flagged / self.total if self.total else 0.0

    @property
    def review_precision(self):
        decided = self.confirmed + self.dismissed
        return self.confirmed / decided if decided else None


def _window_sql(hours: int) -> str:
    return "event_time >= now() - make_interval(hours => :h)"


def kpis(engine, hours: int = 24) -> Kpis:
    with engine.connect() as c:
        r = c.execute(sa.text(f"""
            SELECT count(*)                                              AS total,
                   count(*) FILTER (WHERE NOT flagged)                   AS successful,
                   count(*) FILTER (WHERE flagged)                       AS flagged,
                   coalesce(sum(amount) FILTER (WHERE flagged), 0)::float8 AS suspicious_value,
                   coalesce(sum(amount), 0)::float8                      AS total_value,
                   count(*) FILTER (WHERE is_demo)                       AS demo_total,
                   count(*) FILTER (WHERE NOT is_demo)                   AS real_total
              FROM transactions WHERE {_window_sql(hours)}"""), {"h": hours}).mappings().one()
        a = c.execute(sa.text(f"""
            SELECT count(*) FILTER (WHERE f.status = 'confirmed') AS confirmed,
                   count(*) FILTER (WHERE f.status = 'dismissed') AS dismissed,
                   count(*) FILTER (WHERE f.status = 'pending')   AS pending
              FROM fraud_flags f JOIN transactions t ON t.id = f.txn_id
             WHERE t.event_time >= now() - make_interval(hours => :h)"""), {"h": hours}).mappings().one()
    return Kpis(total=r["total"], successful=r["successful"], flagged=r["flagged"],
                suspicious_value=float(r["suspicious_value"]), total_value=float(r["total_value"]),
                confirmed=a["confirmed"], dismissed=a["dismissed"], pending=a["pending"],
                demo_total=r["demo_total"], real_total=r["real_total"])


def live_feed(engine, limit: int = 25) -> pd.DataFrame:
    with engine.connect() as c:
        rows = c.execute(sa.text(
            "SELECT id, external_id, event_time, amount::float8 AS amount, fraud_probability, flagged, "
            "city, is_demo, location_source FROM transactions ORDER BY event_time DESC, id DESC LIMIT :n"),
            {"n": int(limit)}).mappings().all()
    df = pd.DataFrame(rows)
    if not df.empty:
        df["status"] = df["flagged"].map({True: "Suspicious", False: "Successful"})
        df["prediction"] = df["flagged"].map({True: "Fraud", False: "Legitimate"})
    return df


def recent_alerts(engine, limit: int = 15) -> pd.DataFrame:
    with engine.connect() as c:
        rows = c.execute(sa.text(
            "SELECT f.id AS alert_id, t.external_id AS transaction_id, t.amount::float8 AS amount, t.city, "
            "t.event_time AS detected_at, f.probability, f.severity, f.status, f.network_denies, t.is_demo "
            "FROM fraud_flags f JOIN transactions t ON t.id = f.txn_id "
            "ORDER BY f.created_at DESC, f.id DESC LIMIT :n"), {"n": int(limit)}).mappings().all()
    return pd.DataFrame(rows)


def hourly_volume(engine, hours: int = 24) -> pd.DataFrame:
    with engine.connect() as c:
        rows = c.execute(sa.text(f"""
            SELECT date_trunc('hour', event_time) AS hour, count(*) AS total,
                   count(*) FILTER (WHERE flagged) AS flagged
              FROM transactions WHERE {_window_sql(hours)} GROUP BY 1 ORDER BY 1"""), {"h": hours}).mappings().all()
    return pd.DataFrame(rows, columns=["hour", "total", "flagged"])


def city_activity(engine, hours: int = 24) -> pd.DataFrame:
    with engine.connect() as c:
        rows = c.execute(sa.text(f"""
            SELECT coalesce(city, 'Unknown') AS city, count(*) AS total,
                   count(*) FILTER (WHERE flagged) AS flagged,
                   coalesce(sum(amount) FILTER (WHERE flagged), 0)::float8 AS suspicious_value
              FROM transactions WHERE {_window_sql(hours)} GROUP BY 1 ORDER BY flagged DESC, total DESC"""),
            {"h": hours}).mappings().all()
    return pd.DataFrame(rows, columns=["city", "total", "flagged", "suspicious_value"])


def probability_histogram(engine, hours: int = 24, bins: int = 20) -> pd.DataFrame:
    with engine.connect() as c:
        rows = c.execute(sa.text(f"""
            SELECT least(floor(fraud_probability * :b)::int, :b - 1) AS bucket, count(*) AS n
              FROM transactions WHERE {_window_sql(hours)} GROUP BY 1 ORDER BY 1"""),
            {"h": hours, "b": bins}).mappings().all()
    counts = {int(r["bucket"]): int(r["n"]) for r in rows}
    return pd.DataFrame({"low": [i / bins for i in range(bins)],
                         "high": [(i + 1) / bins for i in range(bins)],
                         "count": [counts.get(i, 0) for i in range(bins)]})


def network_events_over_time(engine, hours: int = 24) -> pd.DataFrame:
    with engine.connect() as c:
        rows = c.execute(sa.text(f"""
            SELECT date_trunc('hour', event_time) AS hour,
                   count(*) FILTER (WHERE action IN ('DENY','THROTTLE')) AS blocked,
                   count(*) FILTER (WHERE action = 'ALLOW') AS allowed
              FROM network_events WHERE event_time >= now() - make_interval(hours => :h) GROUP BY 1 ORDER BY 1"""),
            {"h": hours}).mappings().all()
    return pd.DataFrame(rows, columns=["hour", "blocked", "allowed"])


def health(engine) -> dict:
    """Each check reports True only when it actually succeeded in this call."""
    out = {"database": False, "last_ingest": None, "rejected_24h": 0, "simulator": None, "errors": []}
    try:
        with engine.connect() as c:
            c.execute(sa.text("SELECT 1"))
            out["database"] = True
            out["last_ingest"] = c.execute(sa.text("SELECT max(ingested_at) FROM transactions")).scalar()
            out["rejected_24h"] = int(c.execute(sa.text(
                "SELECT count(*) FROM ingest_rejects WHERE received_at >= now() - interval '24 hours'")).scalar())
            sim = c.execute(sa.text("SELECT status, heartbeat_at, produced, last_error FROM simulator_state WHERE id = 1")).mappings().first()
            out["simulator"] = dict(sim) if sim else None
    except Exception as exc:
        out["errors"].append(f"database: {type(exc).__name__}")
    return out
