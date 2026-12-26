"""Interactive map of India (Leaflet via folium) showing transaction locations.

Labelling rules (non-negotiable):
  * Every marker for a simulated transaction is shown with the word SIMULATED and a permanent banner says the
    locations are demonstration locations, not cardholder locations.
  * Authorised locations (from a real provider) are drawn separately and labelled AUTHORISED.
  * A transaction with no coordinates is never plotted.
"""
import folium
import pandas as pd
import sqlalchemy as sa

from pipeline import geo

INDIA_CENTER = (22.5, 80.0)
INDIA_ZOOM = 5
NORMAL_COLOUR = "#22d3ee"      # cyan
SUSPICIOUS_COLOUR = "#ef4444"  # red
DEMO_BANNER = "DEMO MODE: SIMULATED TRANSACTION LOCATIONS. These are not real cardholder locations."


def load_points(engine, *, hours: int = 24, status: str = "all", city: str | None = None,
                since=None, limit: int = 2000) -> pd.DataFrame:
    """Transactions that have coordinates, filtered by status, city and time. Values are bound parameters."""
    clauses = ["latitude IS NOT NULL", "longitude IS NOT NULL"]
    params = {"n": int(limit)}
    if since is not None:
        clauses.append("event_time >= :since"); params["since"] = since
    else:
        clauses.append("event_time >= now() - make_interval(hours => :h)"); params["h"] = int(hours)
    if status == "suspicious":
        clauses.append("flagged")
    elif status == "normal":
        clauses.append("NOT flagged")
    if city:
        clauses.append("city = :city"); params["city"] = city
    sql = ("SELECT id, external_id, event_time, amount::float8 AS amount, fraud_probability, flagged, city, state, "
           "latitude, longitude, location_source, is_demo FROM transactions WHERE " + " AND ".join(clauses) +
           " ORDER BY event_time DESC, id DESC LIMIT :n")
    with engine.connect() as c:
        rows = c.execute(sa.text(sql), params).mappings().all()
    return pd.DataFrame(rows)


def build_map(points: pd.DataFrame) -> folium.Map:
    m = folium.Map(location=INDIA_CENTER, zoom_start=INDIA_ZOOM, tiles="OpenStreetMap", control_scale=True)
    if points.empty:
        folium.Marker(INDIA_CENTER, tooltip="No transactions with a location in this filter.").add_to(m)
        return m
    for row in points.itertuples(index=False):
        if not geo.is_within_india(row.latitude, row.longitude):
            continue                                   # never plot an out-of-range point as if it were real
        colour = SUSPICIOUS_COLOUR if row.flagged else NORMAL_COLOUR
        label = "SIMULATED" if row.is_demo else ("AUTHORISED" if row.location_source == geo.LOCATION_AUTHORIZED else "UNLABELLED")
        status = "Suspicious (potential fraud)" if row.flagged else "Successful (not flagged)"
        popup = folium.Popup(
            f"<div style='font-family:sans-serif;font-size:13px;min-width:230px'>"
            f"<b>Transaction</b> {row.external_id or row.id}<br>"
            f"<b>Amount</b> {row.amount:,.2f}<br>"
            f"<b>City</b> {row.city or 'Unknown'}, {row.state or ''}<br>"
            f"<b>Time (UTC)</b> {pd.Timestamp(row.event_time):%Y-%m-%d %H:%M:%S}<br>"
            f"<b>Prediction</b> {'Fraud' if row.flagged else 'Legitimate'}<br>"
            f"<b>Fraud probability</b> {row.fraud_probability:.2%}<br>"
            f"<b>Status</b> {status}<br>"
            f"<b>Location</b> <span style='color:#b45309'>{label}</span></div>", max_width=280)
        folium.CircleMarker(location=[row.latitude, row.longitude], radius=7 if row.flagged else 5,
                            color=colour, fill=True, fill_color=colour, fill_opacity=0.85, weight=1,
                            popup=popup, tooltip=f"{row.city}: {'SUSPICIOUS' if row.flagged else 'successful'}").add_to(m)
    legend = ("<div style='position:fixed;bottom:24px;left:24px;z-index:9999;background:#0b1220;color:#e5e7eb;"
              "padding:10px 12px;border:1px solid #1f2a44;border-radius:8px;font:12px sans-serif'>"
              f"<div style='color:#fbbf24;font-weight:600;margin-bottom:6px'>{DEMO_BANNER}</div>"
              f"<div><span style='color:{NORMAL_COLOUR}'>&#9679;</span> Successful</div>"
              f"<div><span style='color:{SUSPICIOUS_COLOUR}'>&#9679;</span> Suspicious (potential fraud)</div></div>")
    m.get_root().html.add_child(folium.Element(legend))
    return m
