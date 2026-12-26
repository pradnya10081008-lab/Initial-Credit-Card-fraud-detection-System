"""Cloud edition of the fraud detection system: ingestion, storage, scoring, alerting.

Layout
    settings.py     environment-driven configuration (Cloud Run injects values; secrets come from Secret Manager)
    secrets.py      Secret Manager access with an environment-variable override for local development
    logging_setup.py  structured JSON logs that Cloud Logging understands
    schema.py       column mapping, row-level validation, card-number guard, de-duplication keys
    scoring.py      the trained model, wrapped with a version stamp
    db.py           PostgreSQL repository (inserts, watermarks, reads) and migrations live in migrations/
    sources/        Google Sheets, BigQuery, Cloud Storage, Pub/Sub (and a dev-only replay source)
    netlogs/        Cloud Armor, VPC firewall / flow and syslog parsers
    alerts.py       fraud alerts: structured log line (for Cloud Monitoring) and optional Pub/Sub message
    worker.py       pull loop, backfill, rescoring (CLI)
    api.py          Pub/Sub push endpoints (Cloud Run service)
    snapshot.py     the read model behind the Live Monitor page
"""
