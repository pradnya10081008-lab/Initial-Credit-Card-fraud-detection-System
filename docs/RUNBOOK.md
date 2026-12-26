# Runbook

## First-time setup (once per environment)
1. Create a state bucket and apply Terraform:
   ```bash
   gcloud storage buckets create gs://<project>-tfstate --location=europe-west1 --uniform-bucket-level-access
   cd infra/terraform
   terraform init -backend-config=backend.tfvars
   cp prod.tfvars.example prod.tfvars      # fill in your values
   terraform apply -var-file=prod.tfvars
   ```
2. Make the database usable by the app roles (as the Cloud SQL admin, through Cloud SQL Studio or `gcloud sql connect`):
   `\i deploy/bootstrap_db.sql`
3. Run migrations (Cloud Build does this on every deploy; for the first run you can do it by hand, as `fraud_migrator`):
   `python -m pipeline.migrate --status` then `python -m pipeline.migrate`
4. Deploy: push to `main` (Cloud Build trigger) or run `deploy/deploy.sh`.
5. Enable IAP on the dashboard's load balancer and add the users to `allowed_emails`.
6. Set the Pub/Sub push endpoint: the first deploy prints the `fraud-ingest-api` URL; set it on the
   `fraud-transactions-push` subscription (the Terraform placeholder is replaced by this).

## Connect a source
| Source | Steps |
|---|---|
| **BigQuery** | Grant `roles/bigquery.dataViewer` on the dataset to `fraud-ingest@…`. Set `BQ_TABLE=project.dataset.table`, `BQ_WATERMARK_COLUMN` (a monotonically increasing timestamp), optional `BQ_ID_COLUMN`. Run `python -m pipeline.worker run --source bigquery --loop`. |
| **Google Sheets** | Share the sheet (Viewer) with `fraud-ingest@…`. Set `SHEETS_SPREADSHEET_ID`, `SHEETS_SHEET_NAME`. The sheet must be append-only. |
| **Cloud Storage** | Give `fraud-ingest@…` `objectViewer` on the bucket. Set `GCS_BUCKET`, `GCS_PREFIX`. Upstream writes files; they are never moved or deleted by us. |
| **Pub/Sub** | Two options. *Push* (recommended, Terraform does this): the subscription posts to `/pubsub/transactions` with the `fraud-pubsub-push` identity. *Pull* (a worker): set `PUBSUB_SUBSCRIPTION=projects/<p>/subscriptions/<s>` and run `python -m pipeline.worker run --source pubsub --loop`. The producer publishes JSON to `fraud-transactions`. |
| **Firewall logs** | Create a log sink for Cloud Armor / VPC firewall logs to `fraud-netlogs`. Set `NETLOG_SUBSCRIPTION` and run `python -m pipeline.worker netlogs --loop`, or use the push endpoint `/pubsub/netlogs`. For external firewalls, point syslog at the collector (see Terraform `syslog_source_cidrs`) and forward to `fraud-netlogs` through a small forwarder. |

## Backfill
```bash
python -m pipeline.worker backfill --source bigquery --start 2026-01-01T00:00:00Z --end 2026-02-01T00:00:00Z --window-hours 24
```
Backfill is idempotent (duplicates are dropped by the database), resumable (progress is stored per window) and does not move the
live watermark, so live ingestion keeps running. Very old rows are accepted during backfill only.

## Retrain and rescore
After training a new model (`python -m src.train_model`), rescore stored rows so the dashboard matches:
```bash
python -m pipeline.worker rescore --limit 1000     # repeat until it reports 0 rows
```

## Record confirmed outcomes (precision and recall on live data)
`POST /feedback` (IAP-protected endpoint) with `[{"txn_key": "<64 hex>", "label": 0|1}]`. Confirmed fraud closes the review
item as *confirmed*; confirmed legitimate closes it as *dismissed*. Query `precision_recall_confirmed` in `pipeline/sql/fraud_queries.sql`.

## Fraud alert: what to do
The alert e-mail says a transaction was scored at or above 90% (*critical*) or 46% (*high*).
1. Open **Live Monitor**, find the TX id in *Compliance review*. The FW badge shows firewall blocks from the same client IP.
2. Check the transaction's history with `velocity_by_account` and `ips_hitting_many_accounts` in `pipeline/sql/fraud_queries.sql`.
3. Decide, then record the outcome with `/feedback` (or mark the batch reviewed in the dashboard).
The model is an estimate, not proof of fraud. Never block a customer on the score alone.

## Alert: "No transactions ingested"
1. *Pipeline health* tab: which source has a `last_error`, and when was its `last_success_at`?
2. Logs: `resource.type="cloud_run_revision" jsonPayload.event="ingest_source_error"`.
3. Common causes: a revoked grant (BigQuery/Sheets/Storage), a changed sheet header, a database outage, an expired secret version.
4. Fix the cause; the next run resumes from the stored cursor. Nothing is lost or repeated.

## Alert: rejected rows rising
*Pipeline health → Rejected rows*. A new reason means the producer changed its format. Check `docs/DATA_CONTRACT.md` and
`pipeline/mappings/default.yaml`. Rows are stored as rejects, so they can be replayed after the mapping is fixed.

## Rotate the database password
Add a new secret version in Secret Manager (`fraud-db-app-password`), then redeploy the service (or restart it). Old versions can be disabled once no revision uses them.

## Roll back
`gcloud run services update-traffic fraud-dashboard --to-revisions=<previous>=100 --region=europe-west1`
Database migrations are forward-only; a rollback of the code must still work with the current schema (add-only migrations).

## Stop the pipeline safely
Scale the ingest service to zero (`--min-instances=0 --max-instances=0`). Pub/Sub keeps messages for up to seven days, so nothing is lost.
