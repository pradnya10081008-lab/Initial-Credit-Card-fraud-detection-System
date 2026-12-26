-- 0003_network_events: normalised firewall / WAF / syslog events and the view that joins them to transactions.

CREATE TABLE network_events (
  id           bigserial PRIMARY KEY,
  event_key    text NOT NULL UNIQUE,
  event_time   timestamptz NOT NULL,
  ingested_at  timestamptz NOT NULL DEFAULT now(),
  source       text NOT NULL CHECK (source IN ('cloud_armor', 'vpc_firewall', 'vpc_flow', 'syslog')),
  src_ip       inet,
  dst_ip       inet,
  dst_port     integer,
  protocol     text,
  action       text NOT NULL CHECK (action IN ('ALLOW', 'DENY', 'THROTTLE', 'PREVIEW_DENY', 'UNKNOWN')),
  rule         text,
  country      text,
  bytes        bigint,
  raw          jsonb
);
CREATE INDEX network_events_ip_time_idx ON network_events (src_ip, event_time DESC);
CREATE INDEX network_events_time_brin ON network_events USING brin (event_time);
CREATE INDEX network_events_blocked_idx ON network_events (event_time DESC) WHERE action IN ('DENY', 'THROTTLE');

-- Transactions with the firewall activity seen from the same client IP shortly before and after them.
-- Window: 15 minutes before to 5 minutes after the transaction. (Rule-based context, not a model input.)
CREATE VIEW v_txn_network_context AS
SELECT t.id                                                       AS txn_id,
       t.event_time,
       t.client_ip,
       t.fraud_probability,
       t.flagged,
       count(n.id) FILTER (WHERE n.action IN ('DENY', 'THROTTLE')) AS blocked_events,
       count(n.id)                                                AS total_events,
       array_remove(array_agg(DISTINCT n.rule), NULL)             AS rules,
       min(n.event_time)                                          AS first_seen,
       max(n.event_time)                                          AS last_seen
FROM transactions t
LEFT JOIN network_events n
       ON n.src_ip = t.client_ip
      AND n.event_time BETWEEN t.event_time - interval '15 minutes' AND t.event_time + interval '5 minutes'
WHERE t.client_ip IS NOT NULL
GROUP BY t.id;
