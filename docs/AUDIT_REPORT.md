# Audit report: existing project before the real-time upgrade

Scope: the uploaded `Credit_Card_Fraud_Detection_1.zip` (Python 3.13 build, real 150 MB `creditcard.csv` included).
Method: every module listed in the brief was read; the test suite was run; the API and firewall parsers were exercised.

## 1. Already implemented and working
| Area | Evidence |
|---|---|
| Random Forest model + preprocessing | `models/fraud_detection_model.pkl`, `preprocessing_pipeline.pkl`, `model_metadata.json`; `src/predict.py` scores through them |
| Dashboard (6 pages, dark theme) | `app/dashboard.py`, `app/theme.py`, `app/visualization.py` |
| Live Monitor (reads PostgreSQL) | `app/live_monitor.py` calls `pipeline/snapshot.py` against the database |
| Live Demo fallback | `app/live_demo.py` replays held-out rows through the saved model (no database writes) |
| PostgreSQL schema | `pipeline/migrations/0001`–`0004`: transactions, fraud_flags, network_events, ingest_sources, ingest_files, ingest_rejects; least-privilege roles |
| Duplicate prevention | `transactions.txn_key` unique; `ingest_batch` uses `ON CONFLICT DO NOTHING` |
| Transactional ingestion | `pipeline/db.py` writes rows, flags and cursors in one transaction |
| Validation and card-number guard | `pipeline/schema.py` (Luhn-checked PAN detection, rejects stored) |
| Replay source (dev only) | `pipeline/sources/replay.py`, guarded by `ALLOW_SYNTHETIC_DATA` and `APP_ENV != prod` |
| Firewall parsers | `pipeline/netlogs/cloud_armor.py`, `vpc.py`, `syslog.py`, `normalize.py` (syslog verified: `DENY 203.0.113.9 22`) |
| Firewall correlation | `correlate_recent()` and the `v_txn_network_context` view |
| Pub/Sub push API | `pipeline/api.py` `/pubsub/transactions`, `/pubsub/netlogs`, `/healthz`, `/readyz` |
| Dashboard login (cloud) | `app/auth.py` verifies IAP JWTs and an e-mail allow-list |
| Alerting | structured `fraud_alert` log line; optional Pub/Sub publish |

## 2. Partially implemented
| Area | What exists | What is missing |
|---|---|---|
| Transaction API | Pub/Sub push endpoint and feedback endpoint | No `POST /transactions`, `GET /transactions`, `GET /fraud-alerts`; no local development endpoint |
| Alert investigation | `fraud_flags.status` column, `mark_alerts_reviewed` (bulk only) | Per-alert review with status changes (Under Review / Confirmed / Dismissed) from the UI |
| Health panel | Source health table, status pill | No API / ingestion / model / firewall / dashboard health grid; no rejected-count panel |
| Live Demo | Demo replay on the Live Monitor page | Writes nothing to PostgreSQL, so the dashboard never shows new transactions arriving |
| Firewall | Parsers and tables | No local simulated firewall source wired into the running demo; Windows Firewall not covered |
| Realtime refresh | `st.fragment(run_every=…)` on the Live Monitor | Only that page refreshes; other pages are static |
| Tests | 159 passing on the full dataset | 9 failing tests are stale (see section 4) |

## 3. Not connected or not configured
| Item | Status |
|---|---|
| `docker-compose.yml` | Absent (Docker is required by the brief) |
| `.env.example` | Absent |
| Windows start scripts | Absent |
| Database initialisation for local dev | `deploy/bootstrap_db.sql` is for Cloud SQL only |
| FastAPI service running locally | Crashes at start without `DB_PASSWORD` and no `.env` loader |
| API authentication | None: `/feedback` writes to the database without any credential; locally there is no protection |
| API rate limiting | None |
| Geographical data | No city, latitude or longitude columns exist in any table |
| Google Cloud | Terraform written but never applied; Cloud Armor never connected |

## 4. Failing tests in the uploaded project
9 failures, all for one reason: the CSV upload feature was removed in the previous round, but three test files still call `read_uploaded_csv`, `template_csv` and `example_row`. No application code calls them.
- `tests/test_app_logic.py`: 6 tests (`TestUploadReading`, `TestPredictionHelpers`)
- `tests/test_review_fixes.py`: `TestUploadReadingFixes` (1 test plus 2 subtests)

These are stale tests for removed features. They should be deleted, not "fixed", because the feature is intentionally gone.

## 5. Gaps against the brief (summary)
1. No transaction API for authorized events (`POST /transactions`).
2. No authentication or rate limiting on the API.
3. No location data at all; the map cannot be built from stored data.
4. No simulator that writes demo transactions to PostgreSQL.
5. No Docker Compose, `.env.example`, or Windows start scripts.
6. Alert investigation actions are missing from the UI.
7. Firewall section is not a separate dashboard page and has no local simulated source.
8. Health panel does not cover all six components.

## 6. Files to modify
| File | Change |
|---|---|
| `pipeline/api.py` | Add `POST/GET /transactions`, `GET /fraud-alerts`, API-key auth, rate limit |
| `pipeline/migrations/` | New migration: location columns, alert investigation fields |
| `pipeline/db.py` | Location, alert status update, transaction listing queries |
| `pipeline/settings.py` | `.env` loading and new settings |
| `pipeline/sources/replay.py` | Simulated locations; write through the real ingestion path |
| `app/live_monitor.py` | Map, alert panel, per-alert actions |
| `app/dashboard.py` | Fraud Intelligence Center home, firewall page, health panel |
| `app/main.py` | Register new pages |
| `tests/test_app_logic.py`, `tests/test_review_fixes.py`, `tests/test_dashboard.py` | Remove stale upload tests |
| `README.md`, `requirements*.txt`, `.gitignore` | Local setup, dependencies, ignore `.env` |

## 7. Files to create
`docker-compose.yml`, `deploy/initdb/*.sql`, `.env.example`, `scripts/*.ps1` and `*.bat`, `pipeline/simulator.py`, `pipeline/geo.py`, `pipeline/firewall_sim.py`, `app/map_view.py`, `app/firewall_page.py`, `app/health.py`, new tests under `tests/`.
