-- 0002_indexes: every index below serves a query that exists in the app or in pipeline/sql/fraud_queries.sql.

-- de-duplication (INSERT ... ON CONFLICT (txn_key) DO NOTHING)
CREATE UNIQUE INDEX transactions_txn_key_uq ON transactions (txn_key);

-- Live Monitor and dashboards: newest first, and only the flagged ones
CREATE INDEX transactions_event_time_idx ON transactions (event_time DESC, id DESC);
CREATE INDEX transactions_flagged_time_idx ON transactions (event_time DESC) WHERE flagged;
-- cheap range scans over very large tables
CREATE INDEX transactions_event_time_brin ON transactions USING brin (event_time);

-- velocity / repeat-offender queries and firewall correlation
CREATE INDEX transactions_account_time_idx ON transactions (account_ref, event_time DESC) WHERE account_ref IS NOT NULL;
CREATE INDEX transactions_ip_time_idx ON transactions (client_ip, event_time) WHERE client_ip IS NOT NULL;

-- precision / recall once outcomes are known
CREATE INDEX transactions_labeled_idx ON transactions (event_time) WHERE label IS NOT NULL;

-- review queue
CREATE INDEX fraud_flags_pending_idx ON fraud_flags (created_at DESC) WHERE status = 'pending';
CREATE INDEX ingest_rejects_received_idx ON ingest_rejects (received_at DESC);
