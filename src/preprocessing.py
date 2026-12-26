"""Data loading, cleaning, splitting and the scaling pipeline.

Run directly to print a dataset report:
    python -m src.preprocessing
"""
import hashlib
import json
import logging

import pandas as pd
from sklearn.compose import ColumnTransformer
from sklearn.impute import SimpleImputer
from sklearn.model_selection import train_test_split
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import RobustScaler

from src import config

logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
log = logging.getLogger(__name__)

EXPECTED_COLUMNS = config.FEATURE_COLUMNS + [config.TARGET]


def load_data(path=config.DATA_PATH) -> pd.DataFrame:
    """Load the CSV. Raises a clear error if the file is missing."""
    if not path.exists():
        raise FileNotFoundError(
            f"Dataset not found at {path}.\n"
            "Download creditcard.csv from "
            "https://www.kaggle.com/datasets/mlg-ulb/creditcardfraud "
            "and place it in the data/ folder."
        )
    return pd.read_csv(path)


def validate_schema(df: pd.DataFrame) -> None:
    """Make sure the training file has every column we expect."""
    missing = [c for c in EXPECTED_COLUMNS if c not in df.columns]
    if missing:
        raise ValueError(f"Dataset is missing required columns: {missing}")
    if not set(df[config.TARGET].dropna().unique()) <= {0, 1}:
        raise ValueError("Target column 'Class' must only contain 0 and 1.")


def dataset_overview(df: pd.DataFrame) -> dict:
    """Facts about the dataset, all computed from the actual file."""
    counts = df[config.TARGET].value_counts()
    legit, fraud = int(counts.get(0, 0)), int(counts.get(1, 0))
    return {
        "rows": int(df.shape[0]),
        "columns": int(df.shape[1]),
        "column_names": list(df.columns),
        "dtypes": {c: str(t) for c, t in df.dtypes.items()},
        "missing_values_total": int(df.isna().sum().sum()),
        "missing_values_by_column": {c: int(n) for c, n in df.isna().sum().items() if n},
        "duplicate_rows": int(df.duplicated().sum()),
        "legitimate": legit,
        "fraud": fraud,
        "fraud_percent": round(100 * fraud / len(df), 4) if len(df) else 0.0,
    }


def handle_missing_target(df: pd.DataFrame) -> pd.DataFrame:
    """Rows without a label cannot be used for training, so they are dropped.

    Missing *feature* values are handled later by a median imputer that is part
    of the preprocessing pipeline (so it is fitted on training data only).
    """
    before = len(df)
    df = df.dropna(subset=[config.TARGET])
    if len(df) != before:
        log.info("Dropped %d rows with a missing Class label.", before - len(df))
    return df


def remove_duplicates(df: pd.DataFrame):
    """Drop exact duplicate rows. Returns (clean_df, number_removed)."""
    before = len(df)
    clean = df.drop_duplicates().reset_index(drop=True)
    removed = before - len(clean)
    log.info("Removed %d duplicate rows (%d -> %d).", removed, before, len(clean))
    return clean, removed


def split_features_target(df: pd.DataFrame):
    """Return X (features, fixed column order) and y (target)."""
    return df[config.FEATURE_COLUMNS].copy(), df[config.TARGET].astype(int).copy()


def build_preprocessor() -> ColumnTransformer:
    """Imputer + scaler, built unfitted.

    - Time and Amount: median-impute, then RobustScaler. RobustScaler uses the
      median and IQR, so the few very large transaction amounts do not distort it.
    - V1..V28: already PCA-transformed, so only median-imputed (a safety net for
      uploaded files; the training data has no missing values).
    """
    scale_cols = Pipeline([
        ("impute", SimpleImputer(strategy="median")),
        ("scale", RobustScaler()),
    ])
    return ColumnTransformer(
        [
            ("scale_time_amount", scale_cols, config.SCALE_FEATURES),
            ("pca_features", SimpleImputer(strategy="median"), config.PCA_FEATURES),
        ],
        remainder="drop",
    )


def split_fingerprint(X_train, X_test, y_train, y_test) -> str:
    """A short hash of the exact rows in the train and test sets.

    Training stores it; evaluation recomputes it. If the dataset file or the split
    settings changed in between, the hashes differ and evaluation refuses to run,
    because rows used for training could otherwise end up in the "unseen" test set.
    """
    digest = hashlib.sha256()
    for part in (X_train, X_test, y_train, y_test):
        digest.update(pd.util.hash_pandas_object(part, index=True).to_numpy().tobytes())
    return digest.hexdigest()


def get_train_test_data(path=config.DATA_PATH):
    """Full, reproducible preparation used by training AND evaluation.

    Returns X_train, X_test, y_train, y_test, plus a dict describing what was done.
    The split is stratified so both sets keep the same small fraud share.
    Nothing is fitted here, so there is no data leakage at this stage.
    """
    raw = load_data(path)
    validate_schema(raw)
    info = {"raw": dataset_overview(raw)}
    df = handle_missing_target(raw)
    df, removed = remove_duplicates(df)
    info["duplicates_removed"] = removed
    X, y = split_features_target(df)
    X_train, X_test, y_train, y_test = train_test_split(
        X, y, test_size=config.TEST_SIZE, stratify=y, random_state=config.RANDOM_STATE
    )
    info["after_cleaning"] = {"rows": int(len(df)), "fraud": int(y.sum())}
    info["train"] = {"rows": int(len(y_train)), "fraud": int(y_train.sum())}
    info["test"] = {"rows": int(len(y_test)), "fraud": int(y_test.sum())}
    info["split_fingerprint"] = split_fingerprint(X_train, X_test, y_train, y_test)
    return X_train, X_test, y_train, y_test, info


def main():
    X_train, X_test, y_train, y_test, info = get_train_test_data()
    raw = info["raw"]
    print(f"Rows x columns : {raw['rows']:,} x {raw['columns']}")
    print(f"Missing values : {raw['missing_values_total']}")
    print(f"Duplicate rows : {raw['duplicate_rows']:,} (removed: {info['duplicates_removed']:,})")
    print(f"Legitimate     : {raw['legitimate']:,}")
    print(f"Fraud          : {raw['fraud']:,} ({raw['fraud_percent']}%)")
    print(f"Train          : {info['train']['rows']:,} rows, {info['train']['fraud']} fraud")
    print(f"Test           : {info['test']['rows']:,} rows, {info['test']['fraud']} fraud")
    config.REPORTS_DIR.mkdir(exist_ok=True)
    with open(config.REPORTS_DIR / "dataset_overview.json", "w") as f:
        json.dump(info, f, indent=2)
    print("Saved reports/dataset_overview.json")


if __name__ == "__main__":
    main()
