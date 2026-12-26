"""Alert review: an administrator opens an alert, records a decision and a note, and every decision is audited.

The actions call the same database functions as the API, so the web page and the API cannot disagree about a decision."""
import sqlalchemy as sa
import streamlit as st

from app import dashboard, data_source as ds
from pipeline import intelligence as I

from pipeline.labels import review_label, risk_label
STATUS_LABEL = {"pending": "Under Review", "reviewed": "Under Review", "confirmed": "Confirmed", "dismissed": "Dismissed"}
DECISIONS = {"reviewed": "Mark as reviewed (still under review)", "confirmed": "Confirm as fraud",
             "dismissed": "Dismiss as false positive"}


def _history(engine, alert_id):
    with engine.connect() as c:
        return c.execute(sa.text(
            "SELECT action, from_status, to_status, actor, note, created_at FROM alert_actions "
            "WHERE flag_id = :i ORDER BY created_at DESC, id DESC LIMIT 50"), {"i": alert_id}).mappings().all()


def _apply(engine, alert_id, new_status, note, actor):
    if new_status not in STATUS_LABEL:
        raise ValueError("unknown status")
    with engine.begin() as c:
        current = c.execute(sa.text("SELECT status FROM fraud_flags WHERE id = :i FOR UPDATE"), {"i": alert_id}).scalar()
        if current is None:
            raise LookupError("alert not found")
        c.execute(sa.text("UPDATE fraud_flags SET status = :s, reviewed_at = now(), reviewed_by = :a, "
                          "notes = COALESCE(NULLIF(:n, ''), notes), updated_at = now() WHERE id = :i"),
                  {"s": new_status, "a": actor, "n": note, "i": alert_id})
        action = {"pending": "reopen", "reviewed": "review", "confirmed": "confirm", "dismissed": "dismiss"}[new_status]
        c.execute(sa.text("INSERT INTO alert_actions (flag_id, action, from_status, to_status, actor, note) "
                          "VALUES (:i, :act, :f, :t, :a, :n)"),
                  {"i": alert_id, "act": action, "f": current, "t": new_status, "a": actor, "n": note or None})


def render_review():
    dashboard.page_header("Alert review", "Open a suspicious transaction, record your decision and a note. "
                          "Every decision is saved and can be audited.", crumb="Fraud alerts")
    repo, why = ds.repository()
    if repo is None:
        dashboard.no_live_data_message(why)
        return
    engine = repo.engine
    choice = st.radio("Show", ["pending", "reviewed", "confirmed", "dismissed", "all"], horizontal=True,
                      format_func=lambda s: {"pending": "Under review", "reviewed": "Reviewed", "confirmed": "Confirmed",
                                             "dismissed": "Dismissed", "all": "All"}[s], key="review_filter")
    alerts = I.recent_alerts(engine, 200)
    if choice != "all" and not alerts.empty:
        alerts = alerts[alerts["status"] == choice]
    if alerts.empty:
        st.info("No alerts match this filter.")
        return
    shown = alerts.assign(risk=alerts["severity"].map(risk_label),
                          prob=alerts["probability"].map(lambda p: f"{p:.1%}"),
                          state=alerts["status"].map(review_label))
    dashboard.show_table(shown[["alert_id", "transaction_id", "amount", "city", "prob", "risk", "state", "detected_at"]],
                         height=300)
    options = {f"Alert {r.alert_id} · {r.transaction_id} · {r.amount:,.2f}": int(r.alert_id) for r in alerts.itertuples()}
    picked = st.selectbox("Open an alert", list(options), key="review_pick")
    alert_id = options[picked]
    with engine.connect() as c:
        a = c.execute(sa.text(
            "SELECT f.id, t.external_id, t.amount::float8 AS amount, t.city, t.state, t.event_time, f.probability, "
            "f.severity, f.status, f.network_denies, f.notes, t.is_demo FROM fraud_flags f JOIN transactions t ON t.id = f.txn_id "
            "WHERE f.id = :i"), {"i": alert_id}).mappings().first()
    if a is None:
        st.error("That alert no longer exists.")
        return
    left, right = st.columns([1, 1])
    with left:
        dashboard.section("Alert details")
        st.markdown(f"**Transaction:** {a['external_id']}  \n**Amount:** ₹{a['amount']:,.2f}  \n"
                    f"**Location:** {a['city'] or 'Unknown'}, {a['state'] or ''} "
                    f"({'SIMULATED demo location' if a['is_demo'] else 'authorised location'})  \n"
                    f"**Detected (UTC):** {a['event_time']:%Y-%m-%d %H:%M:%S}  \n"
                    f"**Fraud probability:** {a['probability']:.2%}  \n"
                    f"**Risk:** {risk_label(a['severity'])}  \n"
                    f"**Review status:** {review_label(a['status'])}  \n"
                    f"**Firewall blocks from same IP:** {a['network_denies']}")
        if a["is_demo"]:
            st.caption("This is a simulated transaction. The decision you record is part of the demonstration.")
    with right:
        dashboard.section("Record a decision")
        note = st.text_area("Review note (required for a decision)", max_chars=500, key=f"note_{alert_id}")
        decision = st.radio("Decision", list(DECISIONS), format_func=DECISIONS.get, key=f"dec_{alert_id}")
        actor = st.session_state.get("user_email") or "dashboard-user"
        if st.button("Save decision", type="primary", key=f"save_{alert_id}"):
            if not note.strip():
                st.error("Add a review note before saving a decision.")
            else:
                try:
                    _apply(engine, alert_id, decision, note.strip(), actor)
                    st.success(f"Saved: {review_label(decision)}.")
                    st.rerun()
                except Exception as exc:
                    st.error(f"The decision could not be saved ({type(exc).__name__}). Nothing was changed.")
    dashboard.section("Previous decisions", "Newest first, from the audit trail.")
    rows = _history(engine, alert_id)
    if not rows:
        st.info("No decisions have been recorded for this alert yet.")
    else:
        st.dataframe([{"When (UTC)": f"{r['created_at']:%Y-%m-%d %H:%M}", "Action": r["action"],
                       "From": r["from_status"] or "", "To": r["to_status"], "By": r["actor"], "Note": r["note"] or ""}
                      for r in rows], hide_index=True)
