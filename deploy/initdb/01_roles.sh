#!/bin/sh
# Runs ONCE, the first time the database volume is created. Creates the application roles with passwords taken from
# the environment (never written to a file). Least privilege: the app role cannot change the schema.
set -eu
: "${FRAUD_APP_PASSWORD:?FRAUD_APP_PASSWORD must be set}"
: "${FRAUD_INGEST_PASSWORD:?FRAUD_INGEST_PASSWORD must be set}"
: "${FRAUD_MIGRATOR_PASSWORD:?FRAUD_MIGRATOR_PASSWORD must be set}"
psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" <<SQL
CREATE ROLE fraud_migrator LOGIN PASSWORD '${FRAUD_MIGRATOR_PASSWORD}';
CREATE ROLE fraud_app LOGIN PASSWORD '${FRAUD_APP_PASSWORD}';
CREATE ROLE fraud_ingest LOGIN PASSWORD '${FRAUD_INGEST_PASSWORD}';
GRANT CONNECT ON DATABASE fraud TO fraud_migrator, fraud_app, fraud_ingest;
REVOKE ALL ON SCHEMA public FROM PUBLIC;
GRANT USAGE, CREATE ON SCHEMA public TO fraud_migrator;
GRANT USAGE ON SCHEMA public TO fraud_app, fraud_ingest;
SQL
