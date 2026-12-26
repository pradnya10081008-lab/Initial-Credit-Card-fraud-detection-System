"""Ingestion orchestration: pull -> map -> validate -> de-duplicate -> score -> store (atomically) -> alert.

CLI
    python -m pipeline.worker run --source bigquery|sheets|gcs|pubsub|replay [--loop --interval 30]
    python -m pipeline.worker backfill --source bigquery --start 2026-01-01 --end 2026-02-01 [--window-hours 24]
    python -m pipeline.worker rescore [--limit 1000]
    python -m pipeline.worker netlogs [--loop --interval 30]      # pull firewall logs from Pub/Sub and correlate
"""
import argparse
import logging
import os
import sys
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

import pandas as pd

from pipeline import alerts
from pipeline.db import Repository, get_engine
from pipeline.logging_setup import setup_logging
from pipeline.netlogs.normalize import parse_payload
from pipeline.schema import MappingError, load_mapping, map_frame, validate_frame
from pipeline.scoring import Scorer
from pipeline.settings import load_settings
from pipeline.sources.base import BackfillNotSupported, Source, SourceError

log = logging.getLogger("pipeline.worker")
CHUNK_ROWS = 2000
MAX_BATCHES_PER_RUN = 20


@dataclass
class Report:
    received: int = 0
    rejected: int = 0
    duplicates: int = 0
    inserted: int = 0
    flagged: int = 0
    batches: int = 0

    def add(self, other: "Report") -> None:
        for k in self.__dataclass_fields__:
            setattr(self, k, getattr(self, k) + getattr(other, k))


def process_frame(repo: Repository, scorer: Scorer, raw: pd.DataFrame, *, source: str, source_id: str, kind: str,
                  mapping, allow_old: bool = False, cursor: dict | None = None, file: tuple | None = None,
                  publisher=None, topic: str | None = None) -> Report:
    """One batch through the whole pipeline. MappingError propagates (it is a contract problem, not a bad row)."""
    report = Report(received=len(raw), batches=1)
    if raw.empty:
        repo.ingest_batch(_empty_scored(), model_version=scorer.version, threshold=scorer.threshold, source_id=source_id,
                          kind=kind, cursor=cursor, file=file)
        return report
    validated = validate_frame(map_frame(raw, mapping), mapping, source=source, allow_old=allow_old)
    repo.record_rejects(source, validated.rejects)
    report.rejected = len(validated.rejects)
    valid = validated.valid
    scored = valid.join(scorer.score(valid)) if len(valid) else _empty_scored()
    result = repo.ingest_batch(scored, model_version=scorer.version, threshold=scorer.threshold, source_id=source_id,
                               kind=kind, cursor=cursor, file=file)
    report.inserted = result.inserted
    report.duplicates = result.duplicates + validated.duplicates_in_batch
    report.flagged = len(result.flagged_new)
    alerts.emit_fraud_alerts(result.flagged_new, model_version=scorer.version, source=source, publisher=publisher, topic=topic)
    log.info("batch processed", extra={"event": "ingest_batch", "source_id": source_id, **report.__dict__})
    return report


def _empty_scored() -> pd.DataFrame:
    from pipeline.schema import FEATURES
    cols = ["txn_key", "source", "external_id", "event_time"] + FEATURES + ["client_ip", "account_ref", "merchant_id",
            "raw_json", "fraud_probability", "flagged"]
    return pd.DataFrame(columns=cols)


def _handle_batch(repo, scorer, source: Source, batch, mapping, *, allow_old=False, cursor_override=None,
                  publisher=None, topic=None) -> Report:
    total = Report()
    if batch.rejects:
        repo.record_rejects(source.source_id, pd.DataFrame(batch.rejects, columns=["reason", "payload"]))
        total.rejected += len(batch.rejects)
    frame = batch.frame
    chunks = [frame.iloc[i:i + CHUNK_ROWS] for i in range(0, max(len(frame), 1), CHUNK_ROWS)]
    for i, chunk in enumerate(chunks):
        last = i == len(chunks) - 1
        try:
            total.add(process_frame(repo, scorer, chunk, source=source.kind, source_id=source.source_id, kind=source.kind,
                                    mapping=mapping, allow_old=allow_old,
                                    cursor=(cursor_override or batch.cursor) if last else None,
                                    file=batch.file if last else None, publisher=publisher, topic=topic))
        except MappingError as exc:
            if not source.poison_on_mapping_error:
                raise
            repo.record_rejects(source.source_id, pd.DataFrame([("mapping_error", str(exc))], columns=["reason", "payload"]))
            total.rejected += len(chunk)
    if batch.ack:
        batch.ack()                     # only after the database commit
    return total


def run_once(source: Source, repo: Repository, scorer: Scorer, mapping, *, limit: int = 5000,
             max_batches: int = MAX_BATCHES_PER_RUN, publisher=None, topic=None) -> Report:
    total = Report()
    for _ in range(max_batches):
        cursor = repo.get_cursor(source.source_id)
        try:
            batch = source.pull(cursor, limit)
            if batch is None:
                break
            total.add(_handle_batch(repo, scorer, source, batch, mapping, publisher=publisher, topic=topic))
        except (SourceError, MappingError) as exc:
            repo.record_error(source.source_id, source.kind, str(exc))
            log.error("source failed", extra={"event": "ingest_source_error", "source_id": source.source_id, "error": str(exc)})
            raise
    return total


def backfill(source: Source, repo: Repository, scorer: Scorer, mapping, *, start: datetime, end: datetime,
             window: timedelta = timedelta(hours=24), limit: int = 5000) -> Report:
    """Re-read history window by window. It is idempotent (the database drops rows it already has), resumable (progress is
    stored under its own key) and never touches the live watermark, so it can run while live ingestion continues."""
    key = f"backfill:{source.source_id}"
    progress = repo.get_cursor(key) or {}
    cursor_start = datetime.fromisoformat(progress["window_start"]) if progress.get("window_start") else start
    total, state = Report(), progress.get("state")
    while cursor_start < end:
        win_end = min(cursor_start + window, end)
        while True:
            batch = source.pull_range(state, cursor_start, win_end, limit)
            if batch is None:
                break
            total.add(_handle_batch(repo, scorer, source, batch, mapping, allow_old=True, cursor_override=None))
            state = batch.cursor
        cursor_start, state = win_end, None
        repo.set_cursor(key, "backfill", {"window_start": cursor_start.isoformat(), "state": None})
        log.info("backfill window done", extra={"event": "backfill_window", "source_id": source.source_id,
                                                "up_to": cursor_start.isoformat()})
    return total


def ingest_network_payloads(repo: Repository, payloads: list, *, correlate: bool = True) -> int:
    events = [e.to_record() for p in payloads for e in parse_payload(p)]
    inserted = repo.insert_network_events(events)
    if correlate and inserted:
        repo.correlate_recent()
    return inserted


# ------------------------------------------------------------------------------------------------ factories / CLI
def build_source(name: str, repo: Repository) -> Source:
    env = os.environ
    if name == "bigquery":
        from pipeline.sources.bigquery import BigQuerySource
        return BigQuerySource(env["BQ_TABLE"], watermark_column=env.get("BQ_WATERMARK_COLUMN", "ingested_at"),
                              id_column=env.get("BQ_ID_COLUMN") or None, project=load_settings().gcp_project)
    if name == "sheets":
        from pipeline.sources.sheets import SheetsSource
        return SheetsSource(env["SHEETS_SPREADSHEET_ID"], sheet_name=env.get("SHEETS_SHEET_NAME", "Transactions"),
                            min_filled_cells=int(env.get("SHEETS_MIN_FILLED_CELLS", "0")) or None)
    if name == "gcs":
        from pipeline.sources.gcs import GcsSource
        return GcsSource(env["GCS_BUCKET"], env.get("GCS_PREFIX", ""), is_processed=repo.file_processed)
    if name == "pubsub":
        from pipeline.sources.pubsub import PubSubPullSource
        return PubSubPullSource(env["PUBSUB_SUBSCRIPTION"])
    if name == "replay":
        from pipeline.sources.replay import ReplaySource
        return ReplaySource()
    raise SystemExit(f"Unknown source {name!r}")


def main(argv=None) -> int:
    setup_logging()
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", required=True)
    run = sub.add_parser("run"); run.add_argument("--source", required=True)
    run.add_argument("--loop", action="store_true"); run.add_argument("--interval", type=int, default=30)
    bf = sub.add_parser("backfill"); bf.add_argument("--source", required=True)
    bf.add_argument("--start", required=True); bf.add_argument("--end", required=True)
    bf.add_argument("--window-hours", type=int, default=24)
    rs = sub.add_parser("rescore"); rs.add_argument("--limit", type=int, default=1000)
    nl = sub.add_parser("netlogs"); nl.add_argument("--loop", action="store_true"); nl.add_argument("--interval", type=int, default=30)
    args = parser.parse_args(argv)

    repo = Repository(get_engine())
    scorer = Scorer()
    mapping = load_mapping(os.environ.get("MAPPING_FILE"))
    publisher, topic = alerts.make_publisher(load_settings().fraud_alert_topic)

    if args.cmd == "rescore":
        done = 0
        while True:
            n = repo.rescore(scorer, args.limit)
            done += n
            if n < args.limit:
                break
        print(f"rescored {done} rows with model {scorer.version}")
        return 0

    if args.cmd == "netlogs":
        from pipeline.sources.pubsub import PubSubPullSource
        sub_path = os.environ["NETLOG_SUBSCRIPTION"]
        client = PubSubPullSource(sub_path).client
        while True:
            resp = client.pull(request={"subscription": sub_path, "max_messages": 100}, timeout=15)
            msgs = list(resp.received_messages)
            if msgs:
                ingest_network_payloads(repo, [m.message.data for m in msgs])
                client.acknowledge(request={"subscription": sub_path, "ack_ids": [m.ack_id for m in msgs]})
            if not args.loop and not msgs:
                return 0
            if args.loop and not msgs:
                time.sleep(args.interval)

    source = build_source(args.source, repo)
    if args.cmd == "backfill":
        def as_dt(text):
            d = datetime.fromisoformat(text)
            return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
        try:
            report = backfill(source, repo, scorer, mapping, start=as_dt(args.start), end=as_dt(args.end),
                              window=timedelta(hours=args.window_hours))
        except BackfillNotSupported as exc:
            print(exc)
            return 2
        print(report)
        return 0

    while True:
        report = run_once(source, repo, scorer, mapping, publisher=publisher, topic=topic)
        if args.source == "replay" and getattr(source, "last_network_events", None):
            repo.insert_network_events(source.last_network_events)
            repo.correlate_recent()
        if not args.loop:
            print(report)
            return 0
        time.sleep(args.interval)


if __name__ == "__main__":
    sys.exit(main())
