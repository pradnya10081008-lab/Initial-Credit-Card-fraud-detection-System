"""Starts an embedded PostgreSQL for local use on a PC without Docker or a database installer.

It uses the `pgserver` package (already in requirements-cloud.txt). The data is kept in ./local_pgdata inside the project,
so transactions survive restarts. The server listens only on this computer (a Unix-socket/loopback-only setup handled by
pgserver), never on the network.
"""
import logging
import os
from pathlib import Path

log = logging.getLogger("pipeline.local_db")
DATA_DIR = Path(__file__).resolve().parents[1] / "local_pgdata"


def start() -> str:
    """Starts (or reuses) the embedded server and returns a SQLAlchemy URL for the 'fraud' database."""
    import pgserver
    import sqlalchemy as sa
    DATA_DIR.mkdir(exist_ok=True)
    server = pgserver.get_server(str(DATA_DIR), cleanup_mode=None)     # keep running after this process exits
    base = server.get_uri().replace("postgresql://", "postgresql+psycopg://", 1)
    admin = sa.create_engine(base, isolation_level="AUTOCOMMIT")
    with admin.connect() as c:
        exists = c.execute(sa.text("SELECT 1 FROM pg_database WHERE datname = 'fraud'")).first()
        if exists is None:
            c.execute(sa.text("CREATE DATABASE fraud"))
    admin.dispose()
    return base.rsplit("/", 1)[0] + "/fraud" if "?" not in base else base.replace("/postgres?", "/fraud?", 1)
