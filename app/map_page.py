"""Interactive map page: transaction locations across India, with filters and details on every marker."""
from datetime import datetime, timedelta, timezone

import streamlit as st
from streamlit_folium import st_folium

from app import dashboard, data_source as ds, map_view
from pipeline import geo


def render_map():
    dashboard.page_header("Transaction map", "Where transactions were scored. Markers show the model's verdict. "
                          "Locations on this page are simulated for the demonstration.", crumb="Map")
    st.error(map_view.DEMO_BANNER)
    repo, why = ds.repository()
    if repo is None:
        dashboard.no_live_data_message(why)
        return
    c1, c2, c3, c4 = st.columns([1.2, 1, 1, 1.2])
    status = c1.radio("Show", ["all", "suspicious", "normal"], horizontal=True,
                      format_func={"all": "All", "suspicious": "Suspicious", "normal": "Successful"}.get, key="map_status")
    cities = ["All cities"] + [c for c, *_ in geo.CITIES]
    city = c2.selectbox("City", cities, key="map_city")
    window = c3.selectbox("Time window", ["Last 1 hour", "Last 24 hours", "Last 7 days"], index=1, key="map_window")
    hours = {"Last 1 hour": 1, "Last 24 hours": 24, "Last 7 days": 168}[window]
    c4.caption("Time window is applied on the database side. Dates are shown in UTC.")
    points = map_view.load_points(repo.engine, hours=hours, status=status,
                                  city=None if city == "All cities" else city, limit=2000)
    st.caption(f"{len(points):,} transactions with a location match these filters.")
    m = map_view.build_map(points)
    try:
        st_folium(m, height=620, use_container_width=True, returned_objects=[])
    except Exception:
        st.warning("The map could not be drawn. It needs internet access to load Leaflet and OpenStreetMap tiles. "
                   "The same transactions are listed below.")
    st.caption("If the map is blank: it needs internet access to load the Leaflet library and OpenStreetMap tiles. "
               "The table below always shows the same transactions.")
    if not points.empty:
        with st.expander("Table of the plotted transactions", expanded=True):
            table = points.assign(
                time=points["event_time"].dt.strftime("%Y-%m-%d %H:%M:%S"),
                location=points["latitude"].round(3).astype(str) + ", " + points["longitude"].round(3).astype(str),
                source=points["is_demo"].map({True: "SIMULATED", False: "REAL"}))
            dashboard.show_table(table[["external_id", "time", "amount", "city", "fraud_probability", "flagged", "source"]], height=300)
