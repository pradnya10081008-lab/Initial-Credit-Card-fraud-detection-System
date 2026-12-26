"""Entry point:  streamlit run app/main.py"""
import sys
from pathlib import Path

# Make `src` and `app` importable no matter where Streamlit is launched from.
ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import streamlit as st  # noqa: E402

st.set_page_config(page_title="Credit Card Fraud Detection", page_icon="🛡️", layout="wide",
                   initial_sidebar_state="expanded")

from app import auth  # noqa: E402
from app import components as C  # noqa: E402
from app import dashboard  # noqa: E402
from app import live_monitor  # noqa: E402
from app import prediction  # noqa: E402
from app import intelligence_page  # noqa: E402
from app import map_page  # noqa: E402
from app import review_page  # noqa: E402
from app import firewall_page  # noqa: E402

PAGES = {
    "Fraud Intelligence": intelligence_page.render_intelligence,
    "Transaction map": map_page.render_map,
    "Alert review": review_page.render_review,
    "Firewall": firewall_page.render_firewall,
    "Home": dashboard.render_home,
    "Live Monitor": live_monitor.render_live_monitor,
    "Live Data": dashboard.render_live_data,
    "Exploratory Data Analysis": dashboard.render_eda,
    "Fraud Detection": dashboard.render_fraud_detection,
    "Model Performance": dashboard.render_model_performance,
}


def main():
    dashboard.inject_css()
    auth.require_user()
    with st.sidebar:
        st.markdown(C.brand_html(), unsafe_allow_html=True)
        st.markdown(C.nav_label_html(), unsafe_allow_html=True)
        page = st.radio("Navigate", list(PAGES), key="nav", label_visibility="collapsed")
        artifacts, _ = prediction.artifacts_or_error()
        if artifacts:
            st.markdown(C.sidebar_status_html(artifacts["metadata"]["model_name"], artifacts["threshold"]),
                        unsafe_allow_html=True)
        else:
            st.markdown(C.sidebar_status_html(), unsafe_allow_html=True)
        st.markdown(C.disclaimer_html(), unsafe_allow_html=True)
    try:
        PAGES[page]()
    except Exception as exc:  # keep the app alive and explain the problem
        st.error(f"Something went wrong on this page: {type(exc).__name__}: {exc}")


main()
