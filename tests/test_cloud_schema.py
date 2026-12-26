"""Mapping, validation and de-duplication keys (no database needed)."""
from datetime import datetime, timedelta, timezone

import numpy as np
import pandas as pd
import pytest

from pipeline import schema
from tests.helpers import raw_rows


@pytest.fixture()
def m():
    return schema.load_mapping()


def run(raw, m, **kw):
    return schema.validate_frame(schema.map_frame(raw, m), m, source="unit", **kw)


def test_aliases_are_found_case_insensitively(m):
    out = schema.map_frame(raw_rows(3), m)
    assert {"txn_id", "event_time", "client_ip", "account_ref", "Time", "Amount", "V1", "V28"} <= set(out.columns)


def test_missing_model_feature_is_a_contract_error(m):
    with pytest.raises(schema.MappingError, match="V5"):
        schema.map_frame(raw_rows(3).drop(columns=["v5"]), m)


def test_time_can_be_derived_from_event_time(m):
    m2 = schema.load_mapping(overrides={"time_mode": "event_time_seconds_of_day"})
    recent = datetime.now(timezone.utc).replace(hour=1, minute=2, second=3, microsecond=0)
    if recent > datetime.now(timezone.utc):                 # keep it inside the 10-minute future allowance
        recent -= timedelta(days=1)
    raw = raw_rows(2, event_time=recent).drop(columns=["Time"])
    res = run(raw, m2)
    assert list(res.valid["Time"]) == [3723.0, 3723.0]


@pytest.mark.parametrize("mutate, reason", [
    (lambda d: d.__setitem__("amount", [-1] + list(d["amount"][1:])), "negative_amount"),
    (lambda d: d.__setitem__("v3", [np.nan] + list(d["v3"][1:])), "non_numeric_or_missing:V3"),
    (lambda d: d.__setitem__("timestamp", ["not a date"] + list(d["timestamp"][1:])), "event_time_unparseable"),
    (lambda d: d.__setitem__("timestamp", [(datetime.now(timezone.utc) + timedelta(hours=3)).isoformat()] + list(d["timestamp"][1:])),
     "event_time_in_future"),
    (lambda d: d.__setitem__("timestamp", [(datetime.now(timezone.utc) - timedelta(days=30)).isoformat()] + list(d["timestamp"][1:])),
     "event_time_too_old"),
    (lambda d: d.__setitem__("transaction_id", ["4111 1111 1111 1111"] + list(d["transaction_id"][1:])), "card_number_detected"),
])
def test_bad_rows_are_rejected_with_a_reason_and_good_rows_survive(m, mutate, reason):
    raw = raw_rows(4)
    mutate(raw)
    res = run(raw, m)
    assert len(res.valid) == 3 and len(res.rejects) == 1
    assert reason in res.rejects.iloc[0]["reason"]


def test_old_events_are_accepted_for_a_backfill(m):
    raw = raw_rows(2, event_time=datetime.now(timezone.utc) - timedelta(days=90))
    assert len(run(raw, m).valid) == 0
    assert len(run(raw, m, allow_old=True).valid) == 2


def test_rejected_card_number_is_never_kept_in_the_reject_payload(m):
    raw = raw_rows(2)
    raw.loc[0, "account_id"] = "5500-0000-0000-0004"
    res = run(raw, m)
    assert "5500" not in res.rejects.iloc[0]["payload"] and "redacted" in res.rejects.iloc[0]["payload"]


def test_pan_detection_has_no_false_positives_on_ordinary_ids():
    assert schema.contains_pan("4111111111111111") and schema.contains_pan("4111 1111 1111 1111")
    assert not schema.contains_pan("1234567890123") and not schema.contains_pan("order-20260101-00042")
    assert not schema.contains_pan(None) and not schema.contains_pan(float("nan"))


def test_bad_ip_is_dropped_but_the_row_is_kept(m):
    raw = raw_rows(2)
    raw.loc[0, "ip"] = "999.1.1.1"
    res = run(raw, m)
    assert len(res.valid) == 2 and pd.isna(res.valid.loc[0, "client_ip"]) and res.valid.loc[1, "client_ip"] == "203.0.113.7"


def test_duplicates_inside_a_batch_are_dropped(m):
    raw = raw_rows(3)
    raw.loc[2, "transaction_id"] = raw.loc[1, "transaction_id"]
    res = run(raw, m)
    assert len(res.valid) == 2 and res.duplicates_in_batch == 1


def test_txn_key_is_stable_and_depends_on_the_source(m):
    raw = raw_rows(1)
    a = schema.validate_frame(schema.map_frame(raw, m), m, source="bigquery").valid.loc[0, "txn_key"]
    b = schema.validate_frame(schema.map_frame(raw, m), m, source="bigquery").valid.loc[0, "txn_key"]
    c = schema.validate_frame(schema.map_frame(raw, m), m, source="sheets").valid.loc[0, "txn_key"]
    assert a == b and a != c and len(a) == 64


def test_rows_without_an_id_get_a_content_hash_key(m):
    raw = raw_rows(2).drop(columns=["transaction_id"])
    res = run(raw, m)
    assert len(res.valid) == 2 and res.valid["txn_key"].nunique() == 2
    again = run(raw, m)
    assert list(res.valid["txn_key"]) == list(again.valid["txn_key"])


def test_empty_batch_returns_no_rows_instead_of_crashing(m):
    """An empty input (the old 'empty file' case) must give zero valid rows and zero rejects, not an exception."""
    res = run(raw_rows(10).head(0), m)
    assert len(res.valid) == 0 and len(res.rejects) == 0


def test_garbage_numbers_are_rejected_not_accepted(m):
    """The old 'binary garbage' case: non-numeric feature values are refused per row."""
    raw = raw_rows(2)
    raw["v1"] = "garbage"
    res = run(raw, m)
    assert len(res.valid) == 0 and len(res.rejects) == 2


def test_simulated_transaction_ids_are_never_read_as_card_numbers():
    """Regression: generated simulator ids were occasionally rejected as card numbers (a digit run that passed Luhn)."""
    import uuid
    from pipeline.schema import contains_pan
    hits = sum(1 for _ in range(20000) if contains_pan(f"SIM-20261129-{uuid.uuid4().hex[:12].upper()}"))
    assert hits == 0
