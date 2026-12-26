"""FRAUD INTELLIGENCE CENTER: the real-time overview. Every number comes from PostgreSQL.

The page refreshes itself (st.fragment with run_every) so new transactions appear without a browser reload. When the
database is unavailable the page says so, instead of showing old or invented numbers.
"""
import logging

import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

from app import dashboard
from app import data_source as ds
from pipeline import intelligence as I
from pipeline.labels import review_label, risk_label

log = logging.getLogger("app.intelligence")
REFRESH_SECONDS = 5
DEMO_NOTE = ("DEMO MODE: transactions are SIMULATED from held-out data and scored by the saved model. "
             "They are not real banking transactions.")


def _money(v: float) -> str:
    return f"₹{v:,.2f}"


def _health_tile(label, ok, detail):
    tone = "good" if ok else "fraud"
    st.markdown(
        f"<div style='border:1px solid #1f2a44;border-radius:8px;padding:10px 12px;background:#0b1220'>"
        f"<div style='color:#94a3b8;font-size:12px'>{label}</div>"
        f"<div style='color:{'#22c55e' if ok else '#ef4444'};font-weight:600'>{'Connected' if ok else 'Not connected'}</div>"
        f"<div style='color:#64748b;font-size:12px'>{detail}</div></div>", unsafe_allow_html=True)


def _simulator_controls(engine):
    """Start / Pause / Stop for the local demonstration feed. The buttons only write the requested state to the database;
    the simulator process reads that state on every tick."""
    from pipeline import simulator as S
    with engine.connect() as c:
        import sqlalchemy as sa
        row = c.execute(sa.text("SELECT status, interval_s, sample_fraud FROM simulator_state WHERE id = 1")).mappings().first()
    status = row["status"] if row else "unknown"
    st.markdown("**Demonstration transaction feed** (simulated, labelled as demo)")
    c1, c2, c3, c4 = st.columns([1, 1, 1, 2.2], vertical_alignment="center")
    if c1.button("Start", key="sim_start", disabled=status == "running"):
        S.set_control(engine, status="running"); st.rerun()
    if c2.button("Pause", key="sim_pause", disabled=status != "running"):
        S.set_control(engine, status="paused"); st.rerun()
    if c3.button("Stop", key="sim_stop", disabled=status == "stopped"):
        S.set_control(engine, status="stopped"); st.rerun()
    c4.caption(f"State: {status}. The feed runs only while the simulator process is started (see the README).")


def render_intelligence():
    dashboard.page_header("FRAUD INTELLIGENCE CENTER", "REAL-TIME CREDIT CARD FRAUD DETECTION AND MONITORING SYSTEM",
                          crumb="Overview")
    st.info(DEMO_NOTE)
    repo, why = ds.repository()
    if repo is None:
        dashboard.no_live_data_message(why)
        return
    engine = repo.engine

    fragment = getattr(st, "fragment", None)
    _simulator_controls(engine)

    def body():
        try:
            k = I.kpis(engine, 24)
        except Exception as exc:
            log.warning("intelligence kpis failed", extra={"event": "intel_kpi_failed", "error": type(exc).__name__})
            st.warning("Live figures are temporarily unavailable. The page will refresh when the database responds.")
            return
        review = "—" if k.review_precision is None else f"{k.review_precision:.0%}"
        dashboard.kpi_strip([
            ("Total transactions", f"{k.total:,}", "last 24 hours", "info"),
            ("Successful", f"{k.successful:,}", "not flagged by the model", "good"),
            ("Fraudulent (flagged)", f"{k.flagged:,}", "potential fraud, for review", "fraud"),
            ("Fraud detection rate", f"{k.detection_rate:.1%}", "share of traffic flagged", "fraud"),
            ("Suspicious value", _money(k.suspicious_value), f"of {_money(k.total_value)} total", "warn"),
            ("Alerts under review", f"{k.pending:,}", f"confirmed {k.confirmed} · dismissed {k.dismissed}", "warn"),
        ])
        st.caption(f"Review precision (confirmed ÷ decided alerts): {review}. A flag is a model estimate, not proof of fraud.")

        left, right = st.columns([1.25, 1])
        with left:
            dashboard.section("Live transaction feed", "Newest first. Refreshes automatically.")
            feed = I.live_feed(engine, 15)
            if feed.empty:
                st.info("No transactions have been stored yet. Start the simulator (see the README).")
            else:
                view = feed.assign(time=feed["event_time"].dt.strftime("%H:%M:%S"), value=feed["amount"].map(_money),
                                   probability=feed["fraud_probability"].map(lambda p: f"{p:.1%}"),
                                   source=feed["is_demo"].map({True: "SIMULATED", False: "REAL"}))
                cols = ["external_id", "time", "value", "city", "probability", "status"]
                dashboard.show_table(view[cols].rename(columns={"external_id": "Transaction", "time": "Time (UTC)",
                                     "value": "Amount", "city": "Location", "probability": "Probability",
                                     "status": "Status"}), height=380)
        with right:
            dashboard.section("Recent fraud alerts", "Potential fraud awaiting review.")
            alerts = I.recent_alerts(engine, 8)
            if alerts.empty:
                st.success("No alerts have been raised.")
            else:
                st.dataframe(alerts.assign(Probability=alerts["probability"].map(lambda p: f"{p:.1%}"),
                                           Amount=alerts["amount"].map(_money),
                                           Risk=alerts["severity"].map(risk_label),
                                           Review=alerts["status"].map(review_label),
                                           Transaction=alerts["transaction_id"],
                                           Alert=alerts["alert_id"])
                             [["Alert", "Transaction", "Amount", "Probability", "Risk", "Review"]],
                             hide_index=True, height=380)

        dashboard.section("Analytics", "Charts are computed from the stored transactions.")
        c1, c2 = st.columns(2)
        hourly = I.hourly_volume(engine, 24)
        with c1:
            if hourly.empty:
                st.info("No hourly data yet.")
            else:
                fig = go.Figure()
                fig.add_bar(x=hourly["hour"], y=hourly["total"] - hourly["flagged"], name="Successful", marker_color="#22d3ee")
                fig.add_bar(x=hourly["hour"], y=hourly["flagged"], name="Suspicious", marker_color="#ef4444")
                fig.update_layout(barmode="stack", title="Transaction volume by hour", template="plotly_dark", height=320,
                                  margin=dict(l=10, r=10, t=40, b=10))
                dashboard.show_chart(fig)
        with c2:
            hist = I.probability_histogram(engine, 24, 20)
            if hist["count"].sum() == 0:
                st.info("No probabilities yet.")
            else:
                fig = px.bar(hist, x="low", y="count", title="Fraud probability distribution",
                             labels={"low": "Fraud probability (bin start)", "count": "Transactions"}, template="plotly_dark")
                fig.update_layout(height=320, margin=dict(l=10, r=10, t=40, b=10))
                dashboard.show_chart(fig)
        c3, c4 = st.columns(2)
        with c3:
            city = I.city_activity(engine, 24)
            if city.empty:
                st.info("No city activity yet.")
            else:
                fig = px.bar(city.head(12), x="city", y="flagged", title="Suspicious activity by city (demo locations)",
                             template="plotly_dark", labels={"flagged": "Suspicious transactions", "city": ""})
                fig.update_layout(height=320, margin=dict(l=10, r=10, t=40, b=10))
                dashboard.show_chart(fig)
        with c4:
            net = I.network_events_over_time(engine, 24)
            if net.empty:
                st.info("No firewall events recorded in the last 24 hours. See the Firewall page for the source status.")
            else:
                fig = go.Figure()
                fig.add_scatter(x=net["hour"], y=net["blocked"], name="Blocked", line=dict(color="#ef4444"))
                fig.add_scatter(x=net["hour"], y=net["allowed"], name="Allowed", line=dict(color="#22d3ee"))
                fig.update_layout(title="Firewall events over time", template="plotly_dark", height=320,
                                  margin=dict(l=10, r=10, t=40, b=10))
                dashboard.show_chart(fig)

        dashboard.section("System health", "Each status is shown as connected only when this check succeeded just now.")
        h = I.health(engine)
        sim = h["simulator"] or {}
        sim_ok = bool(sim) and sim.get("status") == "running"
        cols = st.columns(4)
        with cols[0]:
            _health_tile("PostgreSQL database", h["database"], "query succeeded" if h["database"] else "; ".join(h["errors"]))
        with cols[1]:
            _health_tile("Transaction simulator", sim_ok, f"state: {sim.get('status', 'unknown')} · produced {sim.get('produced', 0)}")
        with cols[2]:
            last = h["last_ingest"]
            _health_tile("Last ingestion", last is not None, f"last stored: {last:%H:%M:%S} UTC" if last else "nothing stored yet")
        with cols[3]:
            _health_tile("Rejected transactions (24 h)", h["rejected_24h"] == 0, f"{h['rejected_24h']} rejected")

    if fragment is None:
        st.info("This Streamlit version cannot refresh by itself. Run `pip install -U streamlit`.")
        body()
    else:
        fragment(run_every=REFRESH_SECONDS)(body)()
