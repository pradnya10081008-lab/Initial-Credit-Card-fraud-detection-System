-- 0004_roles: least-privilege grants. The roles are created by Terraform (google_sql_user); this file only grants.
-- fraud_app     the Streamlit dashboard: read everything it shows, and update the review state of alerts
-- fraud_ingest  the ingestion service / jobs: insert and maintain pipeline data, never delete
DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'fraud_app') THEN
    GRANT SELECT ON transactions, fraud_flags, network_events, ingest_sources, ingest_rejects,
                    v_txn_network_context TO fraud_app;
    GRANT UPDATE (status, reviewed_at, reviewed_by, notes) ON fraud_flags TO fraud_app;
  END IF;
  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'fraud_ingest') THEN
    GRANT SELECT, INSERT ON transactions, fraud_flags, network_events, ingest_rejects, ingest_files TO fraud_ingest;
    GRANT SELECT, INSERT, UPDATE ON ingest_sources TO fraud_ingest;
    GRANT UPDATE (fraud_probability, flagged, model_version, threshold, scored_at, label, labeled_at) ON transactions TO fraud_ingest;
    GRANT UPDATE (probability, severity, network_denies, status) ON fraud_flags TO fraud_ingest;
    GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO fraud_ingest;
    GRANT SELECT ON v_txn_network_context TO fraud_ingest;
  END IF;
END
$$;
