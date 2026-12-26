-- Run once as the Cloud SQL admin (cloudsqlsuperuser) BEFORE the first migration.
-- The Terraform creates the users; this only makes the database usable by them.
\connect fraud
REVOKE ALL ON SCHEMA public FROM PUBLIC;
GRANT USAGE ON SCHEMA public TO fraud_app, fraud_ingest, fraud_migrator;
GRANT CREATE ON SCHEMA public TO fraud_migrator;     -- migrations run as this role; app roles cannot change the schema
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT ON TABLES TO fraud_app;
