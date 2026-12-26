"""Tests for the Live Monitor's HTML builders and the database read model.

The HTML tests need no database. The read-model tests run against the real PostgreSQL started for the test session."""
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src import config  # noqa: E402

HAS_MODEL = all(p.exists() for p in (config.MODEL_PATH, config.PREPROCESSOR_PATH, config.METADATA_PATH))


def _snapshot(**kw):
    from pipeline.snapshot import DbSnapshot
    base = dict(threshold=0.46, processed=3, flagged=1, caught=0, false_alarms=0, missed=0, labelled=0,
                rows=pd.DataFrame([{"txn_id": 1, "arrived": datetime(2026, 1, 1, 12, tzinfo=timezone.utc),
                                    "amount": 9.5, "probability": 0.9, "flagged": True}]),
                ticks=[{"arrived": datetime(2026, 1, 1, 12, tzinfo=timezone.utc), "mean": 10, "peak": 90, "alerts": 1}] * 3,
                peak_probability=0.9, last_event_at=None)
    base.update(kw)
    return DbSnapshot(**base)


class LiveHtmlTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from app import live_html
        cls.H = live_html
        cls.stream = _snapshot()

    def test_page_html_is_one_line_with_balanced_tags(self):
        html = self.H.page_html(self.stream, "Random Forest", True, "note", datetime(2026, 1, 1, 12, 0, 0))
        self.assertNotIn("\n", html)       # Markdown would turn indented / blank-separated HTML into code
        for tag in ("div", "section", "svg"):
            self.assertEqual(html.count(f"<{tag}"), html.count(f"</{tag}>"), tag)

    def test_anomaly_rows_are_marked_only_for_flagged_transactions(self):
        rows = self.stream.recent(24)
        html = self.H.feed_html(rows, 24)
        self.assertEqual(html.count("ANOMALY DETECTED"), int(rows.head(24)["flagged"].sum()))

    def test_gauge_handles_the_extremes(self):
        for score in (0, 45.9, 46.0, 100, 150, -5):
            svg = self.H.gauge_svg(score, 46.08)
            self.assertTrue(svg.startswith("<svg") and svg.endswith("</svg>"))

    def test_empty_states_do_not_crash(self):
        empty = _snapshot(processed=0, flagged=0, rows=pd.DataFrame(), ticks=[], peak_probability=0.0)
        html = self.H.page_html(empty, "Random Forest", False, "note")
        self.assertIn("PAUSED", html)
        self.assertIn("Waiting for the first transaction", html)
        self.assertIn("No pending alerts", html)

    def test_text_is_escaped(self):
        html = self.H.page_html(self.stream, "<b>x</b>", True, "<script>alert(1)</script>")
        self.assertNotIn("<script>", html)
        self.assertNotIn("<b>x</b>", html)

    def test_local_demo_snapshot_builds_counters_without_database_rows(self):
        from app.live_demo import build_demo_snapshot

        features = pd.DataFrame({"Amount": [5.0, 25.0, 600.0]})
        labels = [1, 0, 1]
        scored = pd.DataFrame({"fraud_probability": [0.95, 0.2, 0.3], "predicted_class": [1, 0, 0]})
        arrived = [datetime(2026, 1, 1, hour, tzinfo=timezone.utc) for hour in (10, 11, 12)]

        snap = build_demo_snapshot(features, labels, scored, [7, 8, 9], arrived, 0.46)

        self.assertEqual((snap.processed, snap.flagged, snap.caught, snap.false_alarms, snap.missed, snap.labelled),
                         (3, 1, 1, 0, 1, 3))
        self.assertEqual(len(snap.rows), 3)
        self.assertEqual(len(snap.pending_alerts()), 1)
        self.assertEqual(int(snap.activity.sum()), 3)
        self.assertEqual(int(snap.alert_map.sum()), 1)


if __name__ == "__main__":
    unittest.main()


@pytest.mark.integration
def test_snapshot_counts_match_what_was_stored(repo, scorer, mapping):
    from pipeline.snapshot import clear_cache, load_snapshot
    from tests.helpers import raw_rows
    from pipeline import schema
    raw = raw_rows(10, fraud_like=3, seed=31)
    v = schema.validate_frame(schema.map_frame(raw, mapping), mapping, source="rm")
    scored = v.valid.join(scorer.score(v.valid))
    repo.ingest_batch(scored, model_version=scorer.version, threshold=scorer.threshold, source_id="rm", kind="unit")
    clear_cache()
    snap = load_snapshot(repo.engine, scorer.threshold, ttl=0)
    assert snap.processed == len(scored)
    assert snap.flagged == int(scored["flagged"].sum())
    assert snap.peak_probability == pytest.approx(float(scored["fraud_probability"].max()))
    assert len(snap.pending_alerts()) == int(scored["flagged"].sum())
    assert snap.activity.sum() == snap.processed and snap.alert_map.sum() == snap.flagged


@pytest.mark.integration
def test_snapshot_is_cached_briefly(repo):
    from pipeline.snapshot import clear_cache, load_snapshot
    clear_cache()
    a = load_snapshot(repo.engine, 0.46, ttl=60)
    b = load_snapshot(repo.engine, 0.46, ttl=60)
    assert a is b


@pytest.mark.integration
def test_review_button_clears_pending_alerts(repo, scorer, mapping):
    from app import live_monitor
    from pipeline.snapshot import clear_cache, load_snapshot
    from tests.helpers import raw_rows
    from pipeline import schema
    v = schema.validate_frame(schema.map_frame(raw_rows(6, fraud_like=6, seed=44), mapping), mapping, source="rv")
    repo.ingest_batch(v.valid.join(scorer.score(v.valid)), model_version=scorer.version, threshold=scorer.threshold,
                      source_id="rv", kind="unit")
    assert repo.mark_alerts_reviewed("ops@example.com") > 0
    clear_cache()
    assert load_snapshot(repo.engine, 0.46, ttl=0).pending_alerts() == []
