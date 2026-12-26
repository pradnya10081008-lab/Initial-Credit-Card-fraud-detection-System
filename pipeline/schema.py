"""Column mapping, row-level validation and de-duplication keys for incoming transactions.

The trained model needs exactly 30 numeric features (Time, V1..V28, Amount). Everything else in this module exists to
make sure only clean, de-duplicated, card-number-free rows ever reach the model and the database.
"""
import hashlib
import ipaddress
import json
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pandas as pd
import yaml

from src import config

FEATURES = list(config.FEATURE_COLUMNS)                       # Time, V1..V28, Amount
META = ["txn_id", "event_time", "client_ip", "account_ref", "merchant_id"]
DEFAULT_MAPPING_FILE = Path(__file__).parent / "mappings" / "default.yaml"
VALID_TIME_MODES = {"payload", "event_time_seconds_of_day"}


class MappingError(ValueError):
    """The incoming data does not match the contract (a configuration or producer problem, not a bad row)."""


@dataclass
class Mapping:
    aliases: dict
    time_mode: str = "payload"
    max_future_seconds: int = 600
    max_age_days: int | None = 7
    version: int = 1


def load_mapping(path=None, overrides: dict | None = None) -> Mapping:
    raw = yaml.safe_load(Path(path or DEFAULT_MAPPING_FILE).read_text(encoding="utf-8")) or {}
    aliases = {k: list(v) for k, v in (raw.get("fields") or {}).items()}
    for name in FEATURES + META:
        aliases.setdefault(name, [name])
    time_mode = raw.get("time_mode", "payload")
    if time_mode not in VALID_TIME_MODES:
        raise MappingError(f"time_mode must be one of {sorted(VALID_TIME_MODES)}, got {time_mode!r}.")
    limits = raw.get("limits") or {}
    m = Mapping(aliases=aliases, time_mode=time_mode, version=int(raw.get("version", 1)),
                max_future_seconds=int(limits.get("max_future_seconds", 600)),
                max_age_days=limits.get("max_age_days", 7))
    for key, value in (overrides or {}).items():
        setattr(m, key, value)
    return m


# --------------------------------------------------------------------------------------------------
# Card-number guard: this system must never store a card number (PAN).
# --------------------------------------------------------------------------------------------------
# A card number is a STANDALONE run of 13-19 digits (optionally grouped by single spaces or dashes). A digit run inside a
# longer letter/digit identifier (SIM-20261128-47374D4ACE, a hex id) is not a card number, and neither is a fractional
# number such as 0.10490011715303971 (the '.' is part of the number), so neither is matched.
_PAN_CANDIDATE = re.compile(r"(?<![A-Za-z0-9.])(?:\d[ -]?){13,19}(?![A-Za-z0-9.])")


def luhn_valid(digits: str) -> bool:
    nums = [int(c) for c in digits][::-1]
    total = sum(nums[0::2]) + sum(sum(divmod(2 * d, 10)) for d in nums[1::2])
    return total % 10 == 0


def contains_pan(text) -> bool:
    if text is None or (isinstance(text, float) and np.isnan(text)):
        return False
    for m in _PAN_CANDIDATE.finditer(str(text)):
        digits = re.sub(r"\D", "", m.group())
        if 13 <= len(digits) <= 19 and luhn_valid(digits):
            return True
    return False


# --------------------------------------------------------------------------------------------------
# Mapping
# --------------------------------------------------------------------------------------------------
def map_frame(raw: pd.DataFrame, mapping: Mapping) -> pd.DataFrame:
    """Rename source columns to the canonical names. Raises MappingError if model features cannot be found."""
    lower = {str(c).strip().lower(): c for c in raw.columns}
    out = pd.DataFrame(index=raw.index)
    missing = []
    for name in FEATURES + META:
        source_col = next((lower[a.lower()] for a in mapping.aliases.get(name, [name]) if a.lower() in lower), None)
        if source_col is None:
            if name in FEATURES and not (name == "Time" and mapping.time_mode != "payload"):
                missing.append(name)
            continue
        out[name] = raw[source_col]
    if missing:
        raise MappingError("Required model feature(s) not found in the data: " + ", ".join(missing)
                           + ". Fix the source or edit the mapping file.")
    out["raw_json"] = raw.apply(lambda r: json.dumps({str(k): (None if pd.isna(v) else v) for k, v in r.items()}, default=str),
                            axis=1)
    return out


# --------------------------------------------------------------------------------------------------
# Validation
# --------------------------------------------------------------------------------------------------
def _parse_time(series: pd.Series) -> pd.Series:
    if pd.api.types.is_numeric_dtype(series):
        unit = "ms" if series.dropna().abs().max() > 1e11 else "s"
        return pd.to_datetime(series, unit=unit, utc=True, errors="coerce")
    return pd.to_datetime(series, utc=True, errors="coerce", format="mixed")


def _clean_ip(value):
    if value is None or (isinstance(value, float) and np.isnan(value)):
        return None
    try:
        return str(ipaddress.ip_address(str(value).strip()))
    except ValueError:
        return None


def make_txn_key(source: str, row: pd.Series) -> str:
    """Stable de-duplication key: the producer's id if it has one, otherwise a hash of the content."""
    ext = row.get("txn_id")
    if ext is not None and not (isinstance(ext, float) and np.isnan(ext)) and str(ext).strip():
        basis = f"{source}|id|{str(ext).strip()}"
    else:
        basis = "|".join([source, "content", row["event_time"].isoformat()] + [repr(float(row[f])) for f in FEATURES])
    return hashlib.sha256(basis.encode()).hexdigest()


@dataclass
class ValidationResult:
    valid: pd.DataFrame
    rejects: pd.DataFrame
    duplicates_in_batch: int = 0
    notes: dict = field(default_factory=dict)


def validate_frame(mapped: pd.DataFrame, mapping: Mapping, *, source: str, now: datetime | None = None,
                   allow_old: bool = False) -> ValidationResult:
    """Row-level validation. Bad rows are returned in `rejects` with a reason; good rows are cleaned and keyed."""
    now = now or datetime.now(timezone.utc)
    df = mapped.copy()
    reasons = pd.Series([[] for _ in range(len(df))], index=df.index, dtype=object)

    def flag(mask, reason):
        for idx in df.index[mask.fillna(False).to_numpy(dtype=bool)]:
            reasons[idx] = reasons[idx] + [reason]

    # event time (missing column -> use the ingest time)
    if "event_time" in df.columns:
        df["event_time"] = _parse_time(df["event_time"])
        flag(df["event_time"].isna(), "event_time_unparseable")
    else:
        df["event_time"] = pd.Timestamp(now)
    flag(df["event_time"] > pd.Timestamp(now + timedelta(seconds=mapping.max_future_seconds)), "event_time_in_future")
    if not allow_old and mapping.max_age_days is not None:
        flag(df["event_time"] < pd.Timestamp(now - timedelta(days=mapping.max_age_days)), "event_time_too_old")

    # numeric features
    if mapping.time_mode == "event_time_seconds_of_day":
        t = df["event_time"].dt
        df["Time"] = (t.hour * 3600 + t.minute * 60 + t.second).astype(float)
    for col in FEATURES:
        df[col] = pd.to_numeric(df[col], errors="coerce")
        flag(~np.isfinite(df[col]), f"non_numeric_or_missing:{col}")
    flag(df["Amount"] < 0, "negative_amount")

    # optional fields
    for col in ("client_ip", "account_ref", "merchant_id", "txn_id"):
        if col not in df.columns:
            df[col] = None
    df["client_ip"] = df["client_ip"].map(_clean_ip)
    for col in ("account_ref", "merchant_id", "txn_id"):
        df[col] = df[col].map(lambda v: None if v is None or (isinstance(v, float) and np.isnan(v)) else str(v).strip() or None)

    # never accept a card number anywhere in the row
    pan = df[["txn_id", "account_ref", "merchant_id", "raw_json"]].apply(lambda col: col.map(contains_pan)).any(axis=1)
    flag(pan, "card_number_detected")

    bad = reasons.map(bool)
    rejects = pd.DataFrame({"reason": reasons[bad].map(lambda r: ",".join(r)),
                            # a rejected row can contain a card number, so its payload is never stored for those
                            "payload": df.loc[bad, "raw_json"].where(~pan[bad], "[redacted: card number detected]")})
    good = df[~bad].copy()
    if good.empty:                                 # nothing valid: return an empty result with the expected columns
        cols = ["txn_key", "source", "external_id", "event_time"] + FEATURES + ["client_ip", "account_ref", "merchant_id", "raw_json"]
        return ValidationResult(valid=pd.DataFrame(columns=cols),
                                rejects=pd.DataFrame({"reason": reasons[bad].map(lambda r: ",".join(r)),
                                                      "payload": df.loc[bad, "raw_json"].where(~pan[bad], "[redacted: card number detected]")}).reset_index(drop=True))
    good["source"] = source
    good["txn_key"] = pd.Series([make_txn_key(source, r) for _, r in good.iterrows()], index=good.index, dtype=object)
    before = len(good)
    good = good.drop_duplicates("txn_key", keep="first")
    good = good.rename(columns={"txn_id": "external_id"})
    cols = ["txn_key", "source", "external_id", "event_time"] + FEATURES + ["client_ip", "account_ref", "merchant_id", "raw_json"]
    return ValidationResult(valid=good[cols].reset_index(drop=True), rejects=rejects.reset_index(drop=True),
                            duplicates_in_batch=before - len(good))
