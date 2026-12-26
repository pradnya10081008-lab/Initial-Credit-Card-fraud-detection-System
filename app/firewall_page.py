"""Firewall monitoring. Shows ONLY events that were genuinely stored, and says plainly where they came from.

A simulated firewall event (local demo) is always tagged SIMULATED. A real event comes from a configured, tested source.
If no real source is connected, the page says so: it never implies a firewall is protecting the system."""
import sqlalchemy as sa
import streamlit as st

from app import dashboard, data_source as ds

SOURCE_TEXT = {"cloud_armor": "Google Cloud Armor", "vpc_firewall": "VPC firewall rules", "vpc_flow": "VPC flow logs",
               "syslog": "Syslog from a firewall"}


def _events(engine, limit=300):
    with engine.connect() as c:
        return c.execute(sa.text(
            "SELECT event_time, source, action, src_ip, dst_ip, dst_port, protocol, rule, is_simulated "
            "FROM network_events ORDER BY event_time DESC, id DESC LIMIT :n"), {"n": limit}).mappings().all()


def _source_status(engine):
    with engine.connect() as c:
        real = c.execute(sa.text("SELECT count(*) FROM network_events WHERE NOT is_simulated")).scalar()
        sim = c.execute(sa.text("SELECT count(*) FROM network_events WHERE is_simulated")).scalar()
        last = c.execute(sa.text("SELECT max(ingested_at) FROM network_events WHERE NOT is_simulated")).scalar()
    return int(real), int(sim), last


def render_firewall():
    dashboard.page_header("Firewall monitoring", "Network events from firewalls. Real and simulated events are shown "
                          "separately and labelled.", crumb="Network security")
    repo, why = ds.repository()
    if repo is None:
        dashboard.no_live_data_message(why)
        return
    engine = repo.engine
    real, sim, last = _source_status(engine)
    if real == 0:
        st.warning("NO REAL FIREWALL IS CONNECTED. Nothing in the tables below comes from a firewall that protects this "
                   "system. Connect Google Cloud Armor, VPC firewall logs or a syslog source (see the README, section "
                   "'Firewall integration') to see real events.")
    else:
        st.success(f"Real firewall events stored: {real:,}. Last ingested: {last:%Y-%m-%d %H:%M:%S} UTC.")
    if sim:
        st.info(f"{sim:,} SIMULATED firewall events are stored for demonstration. They are not real network activity.")
    events = _events(engine)
    if not events:
        st.info("No firewall events are stored yet.")
        return
    allowed = sum(1 for e in events if e["action"] == "ALLOW")
    blocked = sum(1 for e in events if e["action"] in ("DENY", "THROTTLE"))
    suspicious = sum(1 for e in events if e["action"] == "PREVIEW_DENY")
    dashboard.kpi_strip([
        ("Allowed", f"{allowed:,}", "in the last 300 events", "good"),
        ("Blocked", f"{blocked:,}", "denied or throttled", "fraud"),
        ("Suspicious", f"{suspicious:,}", "preview-mode denials", "warn"),
        ("Simulated", f"{sum(1 for e in events if e['is_simulated']):,}", "demo events in this list", "info"),
    ])
    dashboard.section("Event log", "Newest first. SIMULATED rows come from the local demonstration source.")
    rows = [{"Time (UTC)": f"{e['event_time']:%Y-%m-%d %H:%M:%S}",
             "Data": "SIMULATED" if e["is_simulated"] else "REAL",
             "Source": SOURCE_TEXT.get(e["source"], e["source"]),
             "Action": e["action"], "Source IP": str(e["src_ip"] or ""), "Destination": (f"{e['dst_ip'] or ''}:{e['dst_port'] or ''}"),
             "Protocol": e["protocol"] or "", "Rule": e["rule"] or ""} for e in events]
    dashboard.show_table(rows, height=420)
