"""Live Monitor page for stored pipeline transactions or the read-only local demo replay.

The production view shows PostgreSQL data; when PostgreSQL is not configured, a clearly labeled local replay uses the
saved model and held-out test data without writing to a database.
"""
import logging
from datetime import datetime, timezone

import streamlit as st

from app import dashboard
from app import data_source as ds
from app import live_demo
from app import live_html as H
from pipeline.snapshot import clear_cache, load_snapshot

log = logging.getLogger("app.live_monitor")
INTERVALS = {"1 second": 1.0, "2 seconds": 2.0, "5 seconds": 5.0, "10 seconds": 10.0}
STALE_AFTER_SECONDS = 300


def _wide_button(column, label, callback):
    try:  # newer Streamlit: width="stretch"
        column.button(label, on_click=callback, width="stretch")
    except (TypeError, ValueError):  # older Streamlit
        column.button(label, on_click=callback, use_container_width=True)


def _mark_reviewed():
    repo, _ = ds.repository()
    if repo is not None:
        try:
            repo.mark_alerts_reviewed(st.session_state.get("user_email"))
        except Exception as exc:
            log.warning("could not mark alerts reviewed", extra={"event": "review_failed", "error": type(exc).__name__})
    clear_cache()


def render_live_monitor():
    st.markdown(f"<style>{H.page_css()}</style>", unsafe_allow_html=True)

    artifacts = dashboard.require_model_files()
    if artifacts is None:
        return
    repo, why = ds.repository()
    demo = repo is None and why == "not_configured"
    if repo is None and not demo:
        dashboard.no_live_data_message(why)
        return

    if demo:
        st.info("LOCAL DEMO: PostgreSQL is not configured. This view replays held-out transactions from "
                "data/creditcard.csv in memory; it does not write to a database or show incoming live transactions.")

    st.session_state.setdefault("live_on", True)
    st.session_state.setdefault("live_every", "2 seconds")
    c = st.columns([1.0, 1.3, 1.6, 2.5], vertical_alignment="bottom")
    c[0].toggle("Live updates", key="live_on")
    c[1].selectbox("Update every", list(INTERVALS), key="live_every")
    if not demo:
        _wide_button(c[2], "Mark alerts reviewed", _mark_reviewed)

    live = bool(st.session_state["live_on"])
    every = INTERVALS[st.session_state["live_every"]] if live else None
    model_name = artifacts["metadata"]["model_name"]
    threshold = float(artifacts["threshold"])

    def draw():
        if demo:
            try:
                snap = live_demo.load_demo_snapshot(artifacts)
            except Exception as exc:
                log.warning("local demo replay failed", extra={"event": "demo_replay_failed", "error": type(exc).__name__})
                st.error(f"Could not load the local demo replay: {type(exc).__name__}: {exc}")
                return
            note = ("LOCAL DEMO: a random sample of held-out test transactions is replayed with simulated timestamps. "
                    "Scores are from the saved model; labels are used only for the demo counters.")
            st.markdown(H.page_html(snap, model_name, live, note, datetime.now(timezone.utc),
                                    data_age=snap.data_age_seconds), unsafe_allow_html=True)
            return
        try:
            snap = load_snapshot(repo.engine, threshold, ttl=min(1.5, (every or 1.5)))
        except Exception as exc:       # never show connection details to the user
            log.warning("snapshot failed", extra={"event": "snapshot_failed", "error": type(exc).__name__})
            st.warning("Live data is temporarily unavailable. The ingestion pipeline is not affected; this screen "
                       "recovers by itself when the database is reachable again.")
            return
        age = snap.data_age_seconds
        stale = age is not None and age > STALE_AFTER_SECONDS
        note = (f"Live data from the last 24 hours, read from the database (times are UTC). "
                f"{'No new transactions for ' + format(age / 60, ',.0f') + ' minutes: check the ingestion pipeline (docs/RUNBOOK.md).' if stale else ''}")
        st.markdown(H.page_html(snap, model_name, live, note, datetime.now(timezone.utc), warn=stale, data_age=age),
                    unsafe_allow_html=True)

    fragment = getattr(st, "fragment", None)
    if fragment is None:   # old Streamlit: no automatic refresh
        st.info("This Streamlit version cannot refresh by itself. Run `pip install -U streamlit` for live updates.")
        st.button("Refresh now")
        draw()
    else:
        fragment(run_every=every)(draw)()
