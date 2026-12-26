-- 0005_locations: where a transaction happened, and where that location came from.
--
-- A location is only ever shown on the map with its provenance:
--   'demo'       clearly simulated coordinates assigned to demonstration transactions (never a real cardholder location)
--   'authorized' coordinates supplied by an authorised provider feed (reserved for a future real integration)
-- The map must never present a 'demo' location as real.

ALTER TABLE transactions
  ADD COLUMN city            text,
  ADD COLUMN state           text,
  ADD COLUMN latitude        double precision CHECK (latitude  IS NULL OR latitude  BETWEEN -90 AND 90),
  ADD COLUMN longitude       double precision CHECK (longitude IS NULL OR longitude BETWEEN -180 AND 180),
  ADD COLUMN location_source text CHECK (location_source IN ('demo', 'authorized')),
  ADD COLUMN is_demo         boolean NOT NULL DEFAULT false;

-- Map and city views: only rows that actually have coordinates
CREATE INDEX transactions_geo_idx ON transactions (city, event_time DESC) WHERE latitude IS NOT NULL;
CREATE INDEX transactions_demo_idx ON transactions (is_demo, event_time DESC);

-- Fraud intelligence: the investigation lifecycle of an alert.
-- The brief's labels map onto the existing status values:
--   Under Review    -> pending       Confirmed -> confirmed       Dismissed -> dismissed
--   Potential Fraud / High Risk / Critical come from severity + probability (see the dashboard)
ALTER TABLE fraud_flags
  ADD COLUMN assigned_to text,
  ADD COLUMN updated_at  timestamptz NOT NULL DEFAULT now();

CREATE INDEX fraud_flags_status_time_idx ON fraud_flags (status, created_at DESC);

-- Audit trail of every investigation decision (who changed what, when, and why).
CREATE TABLE alert_actions (
  id          bigserial PRIMARY KEY,
  flag_id     bigint NOT NULL REFERENCES fraud_flags (id) ON DELETE CASCADE,
  action      text NOT NULL CHECK (action IN ('review', 'assign', 'confirm', 'dismiss', 'reopen')),
  from_status text,
  to_status   text NOT NULL,
  actor       text NOT NULL,
  note        text,
  created_at  timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX alert_actions_flag_idx ON alert_actions (flag_id, created_at DESC);

-- Simulator heartbeat and control state, so the dashboard can show whether the demo transaction feed is running.
CREATE TABLE simulator_state (
  id           integer PRIMARY KEY CHECK (id = 1),
  status       text NOT NULL CHECK (status IN ('stopped', 'running', 'paused')),
  interval_s   double precision NOT NULL DEFAULT 2.0 CHECK (interval_s > 0),
  sample_fraud double precision NOT NULL DEFAULT 0.03 CHECK (sample_fraud BETWEEN 0 AND 1),
  started_at   timestamptz,
  heartbeat_at timestamptz,
  produced     bigint NOT NULL DEFAULT 0,
  last_error   text
);
INSERT INTO simulator_state (id, status) VALUES (1, 'stopped');

-- Firewall simulator: keep simulated events distinguishable from real ones.
ALTER TABLE network_events
  ADD COLUMN is_simulated boolean NOT NULL DEFAULT false;
CREATE INDEX network_events_simulated_idx ON network_events (is_simulated, event_time DESC);

-- Grants for the new objects (same least-privilege pattern as 0004).
DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'fraud_app') THEN
    GRANT SELECT ON alert_actions, simulator_state TO fraud_app;
    GRANT UPDATE (assigned_to, updated_at, status, reviewed_at, reviewed_by, notes) ON fraud_flags TO fraud_app;
    GRANT INSERT ON alert_actions TO fraud_app;
    GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO fraud_app;
  END IF;
  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'fraud_ingest') THEN
    GRANT SELECT, INSERT ON alert_actions TO fraud_ingest;
    GRANT SELECT, UPDATE ON simulator_state TO fraud_ingest;
    GRANT UPDATE (city, state, latitude, longitude, location_source, is_demo) ON transactions TO fraud_ingest;
  END IF;
END
$$;
