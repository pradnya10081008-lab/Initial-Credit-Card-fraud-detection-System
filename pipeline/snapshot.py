"""Read model behind the Live Monitor page: one consistent view of "what is happening now", loaded from PostgreSQL.

The dashboard role only needs SELECT (plus the review UPDATE on fraud_flags). A short shared cache (default 1.5 s) means
fifty people watching the screen cost the database one set of queries, not fifty.
"""
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone

import numpy as np
import pandas as pd
import sqlalchemy as sa

AMOUNT_LABELS = ["0-10", "10-50", "50-100", "100-500", "500+"]
HOURS = 24
RISK_WINDOW = 50      # the gauge shows the highest probability among this many latest transactions
HIGH_RISK = 0.90      # alerts at or above this probability are grouped as "high risk"

_AMOUNT_BAND_SQL = "CASE WHEN amount < 10 THEN 0 WHEN amount < 50 THEN 1 WHEN amount < 100 THEN 2 WHEN amount < 500 THEN 3 ELSE 4 END"


@dataclass
class DbSnapshot:
    threshold: float
    processed: int = 0
    flagged: int = 0
    caught: int = 0
    false_alarms: int = 0
    missed: int = 0
    labelled: int = 0
    rows: pd.DataFrame = field(default_factory=pd.DataFrame)
    ticks: list = field(default_factory=list)
    activity: np.ndarray = field(default_factory=lambda: np.zeros((len(AMOUNT_LABELS), HOURS), dtype=int))
    alert_map: np.ndarray = field(default_factory=lambda: np.zeros((len(AMOUNT_LABELS), HOURS), dtype=int))
    alerts: list = field(default_factory=list)
    reviewed: int = 0
    peak_probability: float = 0.0
    last_event_at: datetime | None = None
    last_ingested_at: datetime | None = None

    # --- the interface app/live_html.py reads -------------------------------------------------
    @property
    def has_labels(self) -> bool:
        return self.labelled > 0

    def recent(self, n: int = 16) -> pd.DataFrame:
        return self.rows.head(n)

    def risk_score(self) -> float:
        return 100 * self.peak_probability

    def pending_alerts(self) -> list:
        return self.alerts

    def reviewed_count(self) -> int:
        return self.reviewed

    @property
    def data_age_seconds(self) -> float | None:
        if self.last_event_at is None:
            return None
        return max(0.0, (datetime.now(timezone.utc) - self.last_event_at).total_seconds())


_cache: dict = {}
_lock = threading.Lock()


def load_snapshot(engine, threshold: float, *, window_hours: int = 24, feed_rows: int = 24, ttl: float = 1.5) -> DbSnapshot:
    key = (str(engine.url), window_hours, feed_rows)
    now = time.monotonic()
    with _lock:
        hit = _cache.get(key)
        if hit and now - hit[0] < ttl:
            return hit[1]
    snap = _query(engine, threshold, window_hours, feed_rows)
    with _lock:
        _cache[key] = (time.monotonic(), snap)
    return snap


def clear_cache() -> None:
    with _lock:
        _cache.clear()


def _query(engine, threshold: float, hours: int, feed_rows: int) -> DbSnapshot:
    snap = DbSnapshot(threshold=threshold)
    h = {"h": int(hours)}
    with engine.connect() as conn:
        c = conn.execute(sa.text("""
            SELECT count(*)                                              AS processed,
                   count(*) FILTER (WHERE flagged)                       AS flagged,
                   count(*) FILTER (WHERE flagged AND label = 1)         AS caught,
                   count(*) FILTER (WHERE flagged AND label = 0)         AS false_alarms,
                   count(*) FILTER (WHERE NOT flagged AND label = 1)     AS missed,
                   count(label)                                          AS labelled,
                   max(event_time)                                       AS last_event_at,
                   max(ingested_at)                                      AS last_ingested_at
              FROM transactions WHERE event_time >= now() - make_interval(hours => :h)"""), h).mappings().one()
        for k in ("processed", "flagged", "caught", "false_alarms", "missed", "labelled", "last_event_at", "last_ingested_at"):
            setattr(snap, k, c[k])

        snap.rows = pd.DataFrame(conn.execute(sa.text(
            "SELECT id AS txn_id, event_time AS arrived, amount::float8 AS amount, fraud_probability AS probability, flagged "
            "FROM transactions ORDER BY event_time DESC, id DESC LIMIT :n"), {"n": feed_rows}).mappings().all())

        snap.peak_probability = float(conn.execute(sa.text(
            "SELECT coalesce(max(fraud_probability), 0) FROM (SELECT fraud_probability FROM transactions "
            "ORDER BY event_time DESC, id DESC LIMIT :n) s"), {"n": RISK_WINDOW}).scalar())

        snap.ticks = [{"arrived": r.b, "mean": 100 * float(r.mean), "peak": 100 * float(r.peak), "alerts": int(r.alerts)}
                      for r in conn.execute(sa.text("""
            SELECT date_bin('30 seconds', event_time, TIMESTAMPTZ '2000-01-01 00:00:00+00') AS b,
                   avg(fraud_probability) AS mean, max(fraud_probability) AS peak, count(*) FILTER (WHERE flagged) AS alerts
              FROM transactions WHERE event_time >= now() - interval '30 minutes' GROUP BY 1 ORDER BY 1"""))]

        for r in conn.execute(sa.text(f"""
            SELECT {_AMOUNT_BAND_SQL} AS band, extract(hour FROM event_time AT TIME ZONE 'UTC')::int AS hr,
                   count(*) AS n, count(*) FILTER (WHERE flagged) AS alerts
              FROM transactions WHERE event_time >= now() - make_interval(hours => :h) GROUP BY 1, 2"""), h):
            snap.activity[r.band, r.hr] = r.n
            snap.alert_map[r.band, r.hr] = r.alerts

        snap.alerts = [{"flag_id": r.id, "txn_id": r.txn_id, "probability": float(r.probability), "severity": r.severity,
                        "network_denies": r.network_denies, "arrived": r.event_time, "reviewed": False}
                       for r in conn.execute(sa.text("""
            SELECT f.id, f.txn_id, f.probability, f.severity, f.network_denies, t.event_time
              FROM fraud_flags f JOIN transactions t ON t.id = f.txn_id
             WHERE f.status = 'pending' ORDER BY t.event_time DESC, f.id DESC LIMIT 60"""))]
        snap.reviewed = conn.execute(sa.text(
            "SELECT count(*) FROM fraud_flags WHERE status <> 'pending' AND created_at >= now() - make_interval(hours => :h)"),
            h).scalar()
    return snap
