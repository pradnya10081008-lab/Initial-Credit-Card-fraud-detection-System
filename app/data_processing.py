"""Dashboard-side data helpers. No Streamlit code in here, so everything is testable."""
import io
import json
from functools import lru_cache

import numpy as np
import pandas as pd

from src import config

LEGIT, FRAUD = "Legitimate", "Fraudulent"


# ---------- loading ----------
def read_json(path):
    """Load a JSON report or return None if it does not exist yet."""
    if not path.exists():
        return None
    with open(path) as f:
        return json.load(f)


def read_uploaded_csv(uploaded_file, max_bytes=25 * 1024 * 1024) -> pd.DataFrame:
    """Read a bounded CSV upload, supporting comma and semicolon separators."""
    try:
        raw = uploaded_file.getvalue()
    except AttributeError:
        raw = uploaded_file.read()
    if not raw:
        raise ValueError("The file is empty. Upload a CSV containing transaction rows.")
    if len(raw) > max_bytes:
        raise ValueError(f"The file is larger than the {max_bytes // (1024 * 1024)} MB upload limit.")
    try:
        frame = pd.read_csv(io.BytesIO(raw), sep=None, engine="python")
    except (UnicodeError, pd.errors.ParserError, ValueError) as exc:
        raise ValueError("Could not read this file as a CSV. Check its encoding and delimiter.") from exc
    if frame.empty:
        raise ValueError("The file has no transaction rows.")
    return frame


# ---------- dataset explorer ----------
def summarise_dataset(df: pd.DataFrame) -> dict:
    has_target = config.TARGET in df.columns
    out = {"rows": int(len(df)), "columns": int(df.shape[1]),
           "missing_total": int(df.isna().sum().sum()),
           "duplicates": int(df.duplicated().sum()), "has_target": has_target}
    if has_target:
        labels = pd.to_numeric(df[config.TARGET], errors="coerce")
        out["legitimate"] = int((labels == 0).sum())
        out["fraud"] = int((labels == 1).sum())
        labelled = out["legitimate"] + out["fraud"]
        out["fraud_percent"] = round(100 * out["fraud"] / labelled, 4) if labelled else 0.0
    return out


def column_info(df: pd.DataFrame) -> pd.DataFrame:
    return pd.DataFrame({
        "column": df.columns,
        "data type": [str(t) for t in df.dtypes],
        "non-null values": df.notna().sum().to_numpy(),
        "missing": df.isna().sum().to_numpy(),
        "unique values": df.nunique().to_numpy(),
    })


# ---------- EDA calculations ----------
def class_counts(df: pd.DataFrame) -> pd.Series:
    labels = pd.to_numeric(df[config.TARGET], errors="coerce")
    return pd.Series({LEGIT: int((labels == 0).sum()), FRAUD: int((labels == 1).sum())})


def _split_by_class(df, column):
    """Values of one column for each class. Text/invalid entries become NaN and are ignored."""
    labels = pd.to_numeric(df[config.TARGET], errors="coerce")
    values = pd.to_numeric(df[column], errors="coerce")
    return {LEGIT: values[labels == 0], FRAUD: values[labels == 1]}


def shared_histogram(series_by_class: dict, bins: int = 40) -> dict:
    """Histogram of each class on the SAME bins, as a share of that class.

    Using shares (not raw counts) lets us compare 492 fraud rows with 284k legitimate rows.
    """
    values = pd.concat(series_by_class.values()).dropna()
    values = values[np.isfinite(values)]
    if values.empty:  # nothing numeric to draw (e.g. the column is all text)
        return {"edges": np.array([0.0, 1.0]), "share": {k: np.zeros(1) for k in series_by_class}}
    edges = np.histogram_bin_edges(values, bins=bins)
    out = {"edges": edges, "share": {}}
    for name, s in series_by_class.items():
        s = s[np.isfinite(s)]
        counts, _ = np.histogram(s, bins=edges)
        out["share"][name] = counts / counts.sum() if counts.sum() else counts.astype(float)
    return out


def amount_histogram(df, bins=40) -> dict:
    """Amounts are very skewed, so the histogram uses log10(1 + Amount)."""
    by_class = {k: np.log10(1 + v.clip(lower=0)) for k, v in _split_by_class(df, "Amount").items()}
    return shared_histogram(by_class, bins)


def time_histogram(df, bins=48) -> dict:
    by_class = {k: v / 3600 for k, v in _split_by_class(df, "Time").items()}  # seconds -> hours
    return shared_histogram(by_class, bins)


def amount_stats(df) -> pd.DataFrame:
    rows = []
    for name, s in _split_by_class(df, "Amount").items():
        rows.append({"class": name, "transactions": len(s), "mean": s.mean(), "median": s.median(),
                     "75th percentile": s.quantile(0.75), "max": s.max()})
    return pd.DataFrame(rows).round(2)


def fraud_rate_by_time(df, hours_per_bin: int = 4) -> pd.DataFrame:
    """Fraud per 10,000 transactions for each block of elapsed hours."""
    labels = pd.to_numeric(df[config.TARGET], errors="coerce")
    time = pd.to_numeric(df["Time"], errors="coerce")
    usable = time.notna() & np.isfinite(time) & labels.isin([0, 1])  # rows we can place in a time block
    block = (time[usable] // (3600 * hours_per_bin)).astype(int) * hours_per_bin
    g = pd.DataFrame({"hour": block, "fraud": (labels[usable] == 1).astype(int)}).groupby("hour")
    out = g.agg(transactions=("fraud", "size"), fraud=("fraud", "sum")).reset_index()
    out["fraud_per_10k"] = (10000 * out["fraud"] / out["transactions"]).round(2)
    return out


def correlation_matrix(df) -> pd.DataFrame:
    cols = [c for c in config.FEATURE_COLUMNS + [config.TARGET] if c in df.columns]
    return df[cols].apply(pd.to_numeric, errors="coerce").corr()


def top_class_correlations(corr: pd.DataFrame, n: int = 6) -> pd.Series:
    s = corr[config.TARGET].drop(config.TARGET).dropna()
    return s.reindex(s.abs().sort_values(ascending=False).index).head(n)


def boxplot_sample(df, n_legit: int = 20000, seed: int = 42) -> pd.DataFrame:
    """All fraud rows + a random sample of legitimate rows (keeps the charts light)."""
    labels = pd.to_numeric(df[config.TARGET], errors="coerce")
    legit = df[labels == 0]
    legit = legit.sample(min(n_legit, len(legit)), random_state=seed)
    out = pd.concat([legit, df[labels == 1]]).copy()
    for col in config.FEATURE_COLUMNS:  # plotting needs numbers; text entries become NaN
        if col in out.columns:
            out[col] = pd.to_numeric(out[col], errors="coerce")
    out["class_name"] = np.where(pd.to_numeric(out[config.TARGET], errors="coerce") == 1, FRAUD, LEGIT)
    return out


def eda_insights(df: pd.DataFrame) -> list:
    """Plain-language observations. Every number is computed from the data shown."""
    s = summarise_dataset(df)
    if not s["has_target"] or s["fraud"] == 0 or s["legitimate"] == 0:
        return ["Both fraudulent and legitimate rows are needed to compare the two groups."]
    notes = [
        f"Fraud is rare: {s['fraud']:,} of {s['fraud'] + s['legitimate']:,} transactions "
        f"({s['fraud_percent']}%). A model that always answered 'legitimate' would still be "
        f"about {100 - s['fraud_percent']:.2f}% accurate, which is why accuracy alone is misleading here."
    ]
    st_ = amount_stats(df).set_index("class")
    if {LEGIT, FRAUD} <= set(st_.index):
        notes.append(
            f"Median amount: {st_.loc[FRAUD, 'median']:,.2f} for fraud versus {st_.loc[LEGIT, 'median']:,.2f} "
            f"for legitimate. Largest amount: {st_.loc[FRAUD, 'max']:,.2f} (fraud) and "
            f"{st_.loc[LEGIT, 'max']:,.2f} (legitimate)."
        )
    corr = top_class_correlations(correlation_matrix(df), 3)
    if len(corr):
        names = ", ".join(f"{k} ({v:+.2f})" for k, v in corr.items())
        notes.append(
            f"Features most correlated with the fraud label: {names}. V1 to V28 are anonymised PCA "
            "components, so these names carry no business meaning; they only show which components "
            "separate the two groups most."
        )
    rate = fraud_rate_by_time(df)
    rate = rate[rate["transactions"] >= 500]
    if len(rate):
        hi = rate.loc[rate["fraud_per_10k"].idxmax()]
        lo = rate.loc[rate["fraud_per_10k"].idxmin()]
        notes.append(
            f"Time: the highest fraud rate is in hours {int(hi['hour'])} to {int(hi['hour']) + 4} after the "
            f"first transaction ({hi['fraud_per_10k']:.1f} per 10,000), the lowest in hours {int(lo['hour'])} "
            f"to {int(lo['hour']) + 4} ({lo['fraud_per_10k']:.1f} per 10,000). Time is measured from the "
            "start of the data, not clock time."
        )
    return notes
