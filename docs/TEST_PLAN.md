# Test plan and acceptance criteria

## Automated (run by Cloud Build on every commit)
| Suite | What it proves | Needs |
|---|---|---|
| `tests/test_cloud_schema.py` | Column aliases, every rejection reason, card-number guard (Luhn), de-duplication keys, time windows | nothing |
| `tests/test_cloud_sources.py` | Safe identifiers and parameterised SQL, BigQuery watermark, Sheets cursor and header-change guard, Cloud Storage once-per-generation, Pub/Sub ack-after-commit and poison-message handling, Cloud Armor / VPC / syslog parsing, alert content | fakes for Google APIs |
| `tests/test_cloud_database.py` | Migrations, indexes, constraints, all-or-nothing batches, redelivery idempotency, least-privilege roles, label feedback, network correlation, rescoring, every SQL query in `fraud_queries.sql` | embedded PostgreSQL |
| `tests/test_cloud_api_auth.py` | Push contract (204 / 400 / 500), feedback validation, worker end-to-end, backfill resume, IAP identity and allow-list | embedded PostgreSQL |
| `tests/test_live_monitor.py`, `test_components.py`, `test_dashboard.py`, and the existing suites | Model, dashboard helpers, styling | the trained model files |

## Acceptance criteria
| # | Criterion | How it is verified |
|---|---|---|
| A1 | The About page does not exist: no route, no sidebar entry, no code | grep in CI; `tests/test_dashboard.py` page list |
| A2 | No CSV upload or download exists in the UI | grep for `file_uploader` and `download_button` (both zero) |
| A3 | Live data is visible on the Live Monitor and Live Data pages within 10 seconds of ingestion | Live Monitor refresh + the `last transaction … ago` indicator |
| A4 | Every stored probability is produced by the saved model, and every row records its model version | `tests/test_cloud_database.py` (scores match the scorer) |
| A5 | A duplicate transaction, retry or redelivery is stored exactly once | `test_redelivery_after_a_crash_is_harmless`, `test_ingest_stores_scores_and_flags_and_dedupes` |
| A6 | A crash never leaves a half-written batch or a cursor ahead of its data | `test_batch_is_all_or_nothing` |
| A7 | No card number is ever stored | `test_rejected_card_number_is_never_kept_in_the_reject_payload`, PAN tests |
| A8 | The dashboard role cannot modify or delete transactions | `test_least_privilege_for_the_dashboard_role` |
| A9 | Pub/Sub messages that cannot be parsed do not block the queue | `test_pull_source_acks_only_when_asked_and_stores_poison_messages` |
| A10 | A flagged transaction produces an alert log line and, if configured, a `fraud-alerts` message without personal data | `test_alerts_are_logged_and_published_without_personal_data` |
| A11 | Firewall blocks from the same IP escalate a flag to critical | `test_network_events_correlate_with_flagged_transactions` |
| A12 | Access requires a verified IAP identity on the allow-list | `test_iap_rejects_a_bad_token_and_accepts_an_allowed_user` |
| A13 | The replay (synthetic) source cannot run in production | `test_prod_settings_refuse_the_replay_source` |
| A14 | Secrets never appear in logs or code | `grep -rn "password" pipeline/` reviewed; passwords only through `get_secret` |

## Manual checks after deployment
1. Open the dashboard through IAP as an allowed user; as any other user, expect "Your account does not have access".
2. Send one test message to the push topic; it appears on Live Monitor within 10 seconds.
3. Send one message containing a card number; it appears under *Rejected rows* and the card number is not visible anywhere.
4. Trigger a *critical* test alert; the on-call e-mail arrives.
5. Stop the source; after 15 minutes the "No transactions ingested" alert arrives.
