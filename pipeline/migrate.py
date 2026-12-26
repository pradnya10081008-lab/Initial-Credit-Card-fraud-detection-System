"""Minimal, dependable SQL migration runner.

    python -m pipeline.migrate            apply everything that has not been applied
    python -m pipeline.migrate --status   show applied / pending migrations

Files in pipeline/migrations are applied in name order, each in its own transaction, under an advisory lock so two
deployments cannot migrate at once. A file whose first line is `-- migrate:no-transaction` runs outside a transaction
(needed for CREATE INDEX CONCURRENTLY on a large production table).
"""
import argparse
import logging
import sys
from pathlib import Path

import sqlalchemy as sa

from pipeline.logging_setup import setup_logging

MIGRATIONS_DIR = Path(__file__).parent / "migrations"
LOCK_ID = 727274
log = logging.getLogger("pipeline.migrate")


def _files() -> list[Path]:
    return sorted(MIGRATIONS_DIR.glob("*.sql"))


def applied_versions(engine) -> set:
    with engine.connect() as conn:
        exists = conn.execute(sa.text("SELECT to_regclass('public.schema_migrations') IS NOT NULL")).scalar()
        if not exists:
            return set()
        return {r[0] for r in conn.execute(sa.text("SELECT version FROM schema_migrations"))}


def status(engine) -> list[tuple]:
    done = applied_versions(engine)
    return [(f.stem, f.stem in done) for f in _files()]


def migrate(engine) -> list[str]:
    """Apply pending migrations. Returns the versions applied now."""
    applied_now = []
    with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as lock_conn:
        lock_conn.execute(sa.text("SELECT pg_advisory_lock(:id)"), {"id": LOCK_ID})
        try:
            lock_conn.execute(sa.text("CREATE TABLE IF NOT EXISTS schema_migrations ("
                                      "version text PRIMARY KEY, applied_at timestamptz NOT NULL DEFAULT now())"))
            done = {r[0] for r in lock_conn.execute(sa.text("SELECT version FROM schema_migrations"))}
            for path in _files():
                if path.stem in done:
                    continue
                sql = path.read_text(encoding="utf-8")
                log.info("applying migration", extra={"event": "migration", "version": path.stem})
                if sql.lstrip().startswith("-- migrate:no-transaction"):
                    lock_conn.exec_driver_sql(sql)
                    lock_conn.execute(sa.text("INSERT INTO schema_migrations (version) VALUES (:v)"), {"v": path.stem})
                else:
                    with engine.begin() as conn:       # one transaction per file: all or nothing
                        conn.exec_driver_sql(sql)
                        conn.execute(sa.text("INSERT INTO schema_migrations (version) VALUES (:v)"), {"v": path.stem})
                applied_now.append(path.stem)
        finally:
            lock_conn.execute(sa.text("SELECT pg_advisory_unlock(:id)"), {"id": LOCK_ID})
    return applied_now


def main(argv=None) -> int:
    setup_logging()
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--status", action="store_true")
    args = parser.parse_args(argv)
    from pipeline.db import get_engine
    engine = get_engine()
    if args.status:
        for version, done in status(engine):
            print(f"{'applied ' if done else 'PENDING '} {version}")
        return 0
    applied = migrate(engine)
    print("applied:", applied or "nothing to do")
    return 0


if __name__ == "__main__":
    sys.exit(main())
