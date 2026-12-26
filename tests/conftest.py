import sys
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src import config  # noqa: E402

HAS_MODEL = all(p.exists() for p in (config.MODEL_PATH, config.PREPROCESSOR_PATH, config.METADATA_PATH))
TABLES = "transactions, fraud_flags, network_events, ingest_sources, ingest_files, ingest_rejects"


@pytest.fixture(scope="session")
def pg_url():
    """A real PostgreSQL for the whole test session (embedded server from the pgserver package)."""
    pgserver = pytest.importorskip("pgserver")
    import sqlalchemy as sa
    server = pgserver.get_server(tempfile.mkdtemp(prefix="fraud_pg_"), cleanup_mode="stop")
    url = server.get_uri().replace("postgresql://", "postgresql+psycopg://", 1)
    engine = sa.create_engine(url)
    with engine.begin() as conn:                                    # the roles Terraform creates in the cloud
        conn.execute(sa.text("CREATE ROLE fraud_app LOGIN PASSWORD 'app'"))
        conn.execute(sa.text("CREATE ROLE fraud_ingest LOGIN PASSWORD 'ingest'"))
    from pipeline import migrate
    migrate.migrate(engine)
    engine.dispose()
    yield url
    server.cleanup()


@pytest.fixture()
def engine(pg_url):
    import sqlalchemy as sa
    from pipeline.db import get_engine
    eng = get_engine(pg_url)
    with eng.begin() as conn:
        conn.execute(sa.text(f"TRUNCATE {TABLES} RESTART IDENTITY CASCADE"))
    from pipeline import snapshot
    snapshot.clear_cache()
    return eng


@pytest.fixture()
def repo(engine):
    from pipeline.db import Repository
    return Repository(engine)


@pytest.fixture(scope="session")
def scorer():
    if not HAS_MODEL:
        pytest.skip("needs the trained model files")
    from pipeline.scoring import Scorer
    return Scorer()


@pytest.fixture()
def mapping():
    from pipeline.schema import load_mapping
    return load_mapping()
