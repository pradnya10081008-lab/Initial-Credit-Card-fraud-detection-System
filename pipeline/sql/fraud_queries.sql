-- Sample fraud and operations queries. Each block starts with "-- name: <id>" so the test-suite can run every one of them
-- against a real PostgreSQL. All of them use the indexes created in migrations/0002 and 0003.

-- name: top_risky_last_hour
-- Highest-probability transactions that still await review.   [transactions_event_time_idx, fraud_flags_pending_idx]
SELECT t.id, t.event_time, t.amount, t.fraud_probability, f.severity, f.network_denies
  FROM fraud_flags f
  JOIN transactions t ON t.id = f.txn_id
 WHERE f.status = 'pending' AND t.event_time >= now() - interval '1 hour'
 ORDER BY t.fraud_probability DESC
 LIMIT 50;

-- name: alert_rate_by_hour
-- Share of transactions flagged per hour, last 24 hours.   [transactions_event_time_idx]
SELECT date_trunc('hour', event_time) AS hour,
       count(*)                       AS transactions,
       count(*) FILTER (WHERE flagged) AS flagged,
       round(100.0 * count(*) FILTER (WHERE flagged) / nullif(count(*), 0), 3) AS flagged_percent
  FROM transactions
 WHERE event_time >= now() - interval '24 hours'
 GROUP BY 1 ORDER BY 1;

-- name: velocity_by_account
-- Accounts with 5 or more transactions inside any 10 minutes (card-testing / burst pattern).   [transactions_account_time_idx]
SELECT account_ref, count(*) AS transactions_10min, sum(amount) AS total_amount, max(fraud_probability) AS peak_probability
  FROM transactions
 WHERE account_ref IS NOT NULL AND event_time >= now() - interval '10 minutes'
 GROUP BY account_ref
HAVING count(*) >= 5
 ORDER BY transactions_10min DESC;

-- name: repeat_flagged_accounts
-- Accounts flagged more than once in the last 7 days.   [transactions_flagged_time_idx]
SELECT account_ref, count(*) AS flagged_transactions, max(event_time) AS last_flagged
  FROM transactions
 WHERE flagged AND account_ref IS NOT NULL AND event_time >= now() - interval '7 days'
 GROUP BY account_ref
HAVING count(*) > 1
 ORDER BY flagged_transactions DESC;

-- name: flagged_with_firewall_blocks
-- Flagged transactions whose client IP was blocked by the WAF / firewall around the same time.   [transactions_ip_time_idx, network_events_ip_time_idx]
SELECT c.txn_id, c.event_time, c.client_ip, c.fraud_probability, c.blocked_events, c.rules
  FROM v_txn_network_context c
 WHERE c.flagged AND c.blocked_events > 0 AND c.event_time >= now() - interval '24 hours'
 ORDER BY c.blocked_events DESC, c.fraud_probability DESC;

-- name: ips_hitting_many_accounts
-- One client IP used across many accounts in an hour (credential stuffing / mule pattern).
SELECT client_ip, count(DISTINCT account_ref) AS accounts, count(*) AS transactions, count(*) FILTER (WHERE flagged) AS flagged
  FROM transactions
 WHERE client_ip IS NOT NULL AND event_time >= now() - interval '1 hour'
 GROUP BY client_ip
HAVING count(DISTINCT account_ref) >= 5
 ORDER BY accounts DESC;

-- name: precision_recall_confirmed
-- Live model quality using only transactions whose outcome is confirmed.   [transactions_labeled_idx]
SELECT count(*) FILTER (WHERE flagged AND label = 1)     AS true_positives,
       count(*) FILTER (WHERE flagged AND label = 0)     AS false_positives,
       count(*) FILTER (WHERE NOT flagged AND label = 1) AS false_negatives,
       round((count(*) FILTER (WHERE flagged AND label = 1))::numeric
             / nullif(count(*) FILTER (WHERE flagged), 0), 4) AS precision,
       round((count(*) FILTER (WHERE flagged AND label = 1))::numeric
             / nullif(count(*) FILTER (WHERE label = 1), 0), 4) AS recall
  FROM transactions
 WHERE label IS NOT NULL;

-- name: pipeline_freshness
-- How old is the newest data per source? (alert if this grows)
SELECT source, max(event_time) AS newest_event, max(ingested_at) AS last_ingested,
       round(extract(epoch FROM now() - max(ingested_at))::numeric, 0) AS seconds_since_ingest
  FROM transactions
 GROUP BY source ORDER BY seconds_since_ingest;

-- name: rejects_by_reason_24h
-- Why rows are being rejected (a sudden rise means a producer changed its format).   [ingest_rejects_received_idx]
SELECT source, split_part(reason, ':', 1) AS reason, count(*) AS rows
  FROM ingest_rejects
 WHERE received_at >= now() - interval '24 hours'
 GROUP BY 1, 2 ORDER BY rows DESC;

-- name: source_health
-- Cursor position, last success and last error of every ingestion source.
SELECT source_id, kind, last_success_at, last_error, updated_at FROM ingest_sources ORDER BY source_id;
