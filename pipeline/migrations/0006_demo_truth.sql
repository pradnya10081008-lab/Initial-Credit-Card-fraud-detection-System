-- 0006_demo_truth: the true label of a SIMULATED transaction, kept apart from the model's prediction.
--
-- demo_label is ground truth from the historical dataset. It is used only to evaluate the model (the dashboard compares it
-- with `flagged`). It is NEVER used to make a prediction, and it is NULL for real transactions, where the truth is not
-- known until feedback arrives (transactions.label).
ALTER TABLE transactions
  ADD COLUMN demo_label smallint CHECK (demo_label IS NULL OR demo_label IN (0, 1));
CREATE INDEX transactions_demo_truth_idx ON transactions (is_demo, demo_label, event_time DESC) WHERE is_demo;

DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'fraud_ingest') THEN
    GRANT UPDATE (demo_label) ON transactions TO fraud_ingest;
  END IF;
END
$$;
