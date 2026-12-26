"""Local, read-only replay data for the Live Monitor when PostgreSQL is not configured."""
from datetime import datetime, timedelta, timezone

import numpy as np
import pandas as pd
import streamlit as st

from pipeline.snapshot import DbSnapshot
from src import predict


def _amount_band(amount):
    return 0 if amount < 10 else 1 if amount < 50 else 2 if amount < 100 else 3 if amount < 500 else 4


@st.cache_data(show_spinner="Loading held-out transactions for the local demo...")
def _held_out_data():
    from src.preprocessing import get_train_test_data

    _, features, _, labels, _ = get_train_test_data()
    return features.reset_index(drop=True), labels.reset_index(drop=True)


def build_demo_snapshot(features, labels, scored, indices, arrived, threshold):
    """Build the same display model as the database snapshot, without storing demo rows."""
    labels = np.asarray(labels, dtype=int)
    probabilities = scored["fraud_probability"].to_numpy(dtype=float)
    flagged = scored["predicted_class"].to_numpy(dtype=int) == 1
    arrived = list(arrived)
    if not (len(features) == len(labels) == len(probabilities) == len(indices) == len(arrived)):
        raise ValueError("Demo features, labels, predictions, indices and timestamps must have equal lengths.")

    rows = pd.DataFrame({
        "txn_id": np.asarray(indices, dtype=int) + 1,
        "arrived": arrived,
        "amount": features["Amount"].to_numpy(dtype=float),
        "probability": probabilities,
        "flagged": flagged,
    }).sort_values("arrived", ascending=False, ignore_index=True)

    snap = DbSnapshot(
        threshold=float(threshold),
        processed=len(features),
        flagged=int(flagged.sum()),
        caught=int((flagged & (labels == 1)).sum()),
        false_alarms=int((flagged & (labels == 0)).sum()),
        missed=int((~flagged & (labels == 1)).sum()),
        labelled=len(labels),
        rows=rows,
        peak_probability=float(probabilities.max()) if len(probabilities) else 0.0,
        last_event_at=max(arrived) if arrived else None,
        last_ingested_at=max(arrived) if arrived else None,
    )

    amounts = features["Amount"].to_numpy(dtype=float)
    for amount, event_time in zip(amounts, arrived):
        snap.activity[_amount_band(amount), event_time.hour] += 1
    for amount, event_time, is_flagged in zip(amounts, arrived, flagged):
        if is_flagged:
            snap.alert_map[_amount_band(amount), event_time.hour] += 1

    ordered = np.argsort([event_time.timestamp() for event_time in arrived])
    if len(ordered):
        for group in np.array_split(ordered, min(10, len(ordered))):
            snap.ticks.append({
                "arrived": arrived[int(group[-1])],
                "mean": 100 * float(probabilities[group].mean()),
                "peak": 100 * float(probabilities[group].max()),
                "alerts": int(flagged[group].sum()),
            })

    alert_rows = rows[rows["flagged"]]
    snap.alerts = [
        {"txn_id": int(row.txn_id), "probability": float(row.probability), "severity": "demo",
         "network_denies": 0, "arrived": row.arrived, "reviewed": False}
        for row in alert_rows.itertuples()
    ]
    return snap


def load_demo_snapshot(artifacts, count=64):
    features, labels = _held_out_data()
    if features.empty:
        raise ValueError("The held-out dataset has no rows to replay.")

    rng = np.random.default_rng()
    indices = rng.choice(len(features), size=min(count, len(features)), replace=False)
    sample = features.iloc[indices].reset_index(drop=True)
    scored = predict.predict_dataframe(sample, artifacts)
    now = datetime.now(timezone.utc)
    arrived = [now - timedelta(seconds=float(age)) for age in rng.uniform(0, 24 * 60 * 60, len(indices))]
    return build_demo_snapshot(
        sample, labels.iloc[indices].reset_index(drop=True), scored, indices, arrived, artifacts["threshold"]
    )
