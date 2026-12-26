"""The dashboard's only door to data: the PostgreSQL database that the ingestion pipeline fills.

Nothing here raises into the UI. Callers get (value, None) or (None, reason) with reason one of
"not_configured" (no database settings), "unavailable" (cannot connect / query failed) or "empty"."""
import logging

import streamlit as st

from pipeline.db import Repository, get_engine

log = logging.getLogger("app.data_source")


@st.cache_resource(show_spinner=False)
def engine():
    return get_engine()


def repository():
    """(Repository, None) or (None, reason)."""
    try:
        return Repository(engine()), None
    except RuntimeError:                    # DB_PASSWORD / DATABASE_URL missing
        return None, "not_configured"
    except Exception as exc:
        log.warning("database engine could not be created", extra={"event": "db_engine_failed", "error": type(exc).__name__})
        return None, "unavailable"


@st.cache_data(ttl=10, show_spinner=False)
def live_status() -> tuple:
    """(label, tone) for the status pill shown on every page."""
    repo, why = repository()
    if repo is None:
        return ("Live data: not configured", "warn") if why == "not_configured" else ("Live data: database unavailable", "warn")
    try:
        with repo.engine.connect() as conn:
            import sqlalchemy as sa
            age = conn.execute(sa.text("SELECT extract(epoch FROM now() - max(event_time)) FROM transactions")).scalar()
    except Exception as exc:
        log.warning("status query failed", extra={"event": "db_status_failed", "error": type(exc).__name__})
        return ("Live data: database unavailable", "warn")
    if age is None:
        return ("Live data: connected, no transactions yet", "info")
    age = float(age)
    text = f"{age:,.0f} s ago" if age < 120 else f"{age / 60:,.0f} min ago" if age < 7200 else f"{age / 3600:,.1f} h ago"
    return (f"Live data: last transaction {text}", "good" if age < 300 else "warn")
