-- 0001_init: transactions, fraud flags and ingestion bookkeeping.
-- Money and model features: Amount is a model feature, so it keeps 4 decimals; V1..V28 are PCA components (double precision).
-- Card numbers are NEVER stored (the pipeline rejects them before this point); client_ip / account_ref are pseudonymous.

CREATE TABLE ingest_sources (
  source_id        text PRIMARY KEY,
  kind             text NOT NULL,
  cursor           jsonb NOT NULL DEFAULT '{}'::jsonb,
  updated_at       timestamptz NOT NULL DEFAULT now(),
  last_success_at  timestamptz,
  last_error       text
);

CREATE TABLE ingest_files (
  source_id    text NOT NULL,
  object_name  text NOT NULL,
  generation   text NOT NULL,
  rows_in      integer NOT NULL DEFAULT 0,
  processed_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (source_id, object_name, generation)
);

CREATE TABLE ingest_rejects (
  id          bigserial PRIMARY KEY,
  source      text NOT NULL,
  reason      text NOT NULL,
  payload     text,
  received_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE transactions (
  id                bigserial PRIMARY KEY,
  txn_key           text NOT NULL,
  source            text NOT NULL,
  external_id       text,
  event_time        timestamptz NOT NULL,
  ingested_at       timestamptz NOT NULL DEFAULT now(),
  time_s            double precision NOT NULL,
  v1 double precision NOT NULL,
  v2 double precision NOT NULL,
  v3 double precision NOT NULL,
  v4 double precision NOT NULL,
  v5 double precision NOT NULL,
  v6 double precision NOT NULL,
  v7 double precision NOT NULL,
  v8 double precision NOT NULL,
  v9 double precision NOT NULL,
  v10 double precision NOT NULL,
  v11 double precision NOT NULL,
  v12 double precision NOT NULL,
  v13 double precision NOT NULL,
  v14 double precision NOT NULL,
  v15 double precision NOT NULL,
  v16 double precision NOT NULL,
  v17 double precision NOT NULL,
  v18 double precision NOT NULL,
  v19 double precision NOT NULL,
  v20 double precision NOT NULL,
  v21 double precision NOT NULL,
  v22 double precision NOT NULL,
  v23 double precision NOT NULL,
  v24 double precision NOT NULL,
  v25 double precision NOT NULL,
  v26 double precision NOT NULL,
  v27 double precision NOT NULL,
  v28 double precision NOT NULL,
  amount            numeric(18,4) NOT NULL CHECK (amount >= 0),
  client_ip         inet,
  account_ref       text,
  merchant_id       text,
  fraud_probability double precision NOT NULL CHECK (fraud_probability BETWEEN 0 AND 1),
  flagged           boolean NOT NULL,
  model_version     text NOT NULL,
  threshold         double precision NOT NULL,
  scored_at         timestamptz NOT NULL DEFAULT now(),
  label             smallint CHECK (label IN (0, 1)),
  labeled_at        timestamptz,
  raw               jsonb
);
COMMENT ON COLUMN transactions.label IS 'Confirmed outcome (1 = fraud) from chargeback / analyst feedback. NULL = not yet known.';

CREATE TABLE fraud_flags (
  id              bigserial PRIMARY KEY,
  txn_id          bigint NOT NULL UNIQUE REFERENCES transactions (id) ON DELETE CASCADE,
  probability     double precision NOT NULL,
  severity        text NOT NULL DEFAULT 'high' CHECK (severity IN ('high', 'critical')),
  status          text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'reviewed', 'dismissed', 'confirmed')),
  network_denies  integer NOT NULL DEFAULT 0,
  created_at      timestamptz NOT NULL DEFAULT now(),
  reviewed_at     timestamptz,
  reviewed_by     text,
  notes           text
);
