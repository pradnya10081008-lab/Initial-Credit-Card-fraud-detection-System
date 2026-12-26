"""Load the saved model and score transactions (one row or a whole CSV).

The same code path is used by the dashboard and by the tests, so uploaded data is
always transformed exactly like the training data was.

    python -m src.predict path/to/transactions.csv      # writes reports/predictions.csv
"""
import json
import sys
from dataclasses import dataclass, field

import joblib
import numpy as np
import pandas as pd

from src import config
from src.estimators import BalancedGradientBoosting  # noqa: F401  (needed to unpickle)

STATUS_LEGIT = "Legitimate transaction"
STATUS_FRAUD = "Potentially fraudulent transaction"


class ArtifactsMissingError(FileNotFoundError):
    """Raised when the trained model files have not been created yet."""


@dataclass
class ValidationResult:
    data: pd.DataFrame = None            # cleaned feature table (None when invalid)
    errors: list = field(default_factory=list)
    warnings: list = field(default_factory=list)
    has_target: bool = False
    target: pd.Series = None

    @property
    def ok(self) -> bool:
        return not self.errors


def load_artifacts(model_path=config.MODEL_PATH, preprocessor_path=config.PREPROCESSOR_PATH,
                   metadata_path=config.METADATA_PATH) -> dict:
    """Load model, preprocessing pipeline and metadata from disk (no retraining)."""
    missing = [p.name for p in (model_path, preprocessor_path, metadata_path) if not p.exists()]
    if missing:
        raise ArtifactsMissingError(
            f"Missing model files: {', '.join(missing)}. Create them with:\n"
            "  python -m src.train_model\n  python -m src.evaluate_model"
        )
    with open(metadata_path) as f:
        metadata = json.load(f)
    return {
        "model": joblib.load(model_path),
        "preprocessor": joblib.load(preprocessor_path),
        "metadata": metadata,
        "threshold": float(metadata["decision_threshold"]),
        "feature_columns": list(metadata["feature_columns"]),
    }


def validate_upload(df: pd.DataFrame, feature_columns=None) -> ValidationResult:
    """Check an uploaded table and return a cleaned copy plus clear messages.

    Errors stop the prediction. Warnings are shown but do not stop it.
    """
    feature_columns = feature_columns or config.FEATURE_COLUMNS
    res = ValidationResult()

    if df is None or df.empty:
        res.errors.append("The file has no rows. Upload a CSV that contains transactions.")
        return res

    # --- column names ---
    repeated = sorted({str(c) for c in df.columns[df.columns.duplicated()]})
    if repeated:
        res.errors.append(f"Column name(s) appear more than once: {', '.join(repeated)}. "
                          "Each column must appear exactly once.")
        return res
    present = set(df.columns)
    missing = [c for c in feature_columns if c not in present]
    if missing:
        lowered = {str(c).strip().lower(): c for c in df.columns}
        hints = [f"'{lowered[m.lower()]}' should be written '{m}'" for m in missing if m.lower() in lowered]
        msg = f"Required column(s) missing: {', '.join(missing)}."
        if hints:
            msg += " Check spelling and capitals: " + "; ".join(hints) + "."
        res.errors.append(msg)

    extras = [c for c in df.columns if c not in feature_columns and c != config.TARGET]
    if extras:
        res.warnings.append(f"Unexpected column(s) ignored: {', '.join(map(str, extras))}.")
    if config.TARGET in df.columns:
        res.has_target = True
        res.warnings.append("Column 'Class' was found. It is NOT used for prediction; "
                            "it is only shown next to the result so you can compare.")
    if res.errors:
        return res

    # --- values must be numeric and finite ---
    numeric = pd.DataFrame(index=df.index)
    for col in feature_columns:
        converted = pd.to_numeric(df[col], errors="coerce")
        bad = converted.isna() & df[col].notna() & (df[col].astype(str).str.strip() != "")
        if bad.any():
            rows = (np.flatnonzero(bad.to_numpy())[:5] + 1).tolist()
            res.errors.append(f"Column '{col}' has {int(bad.sum())} non-numeric value(s) "
                              f"(first rows: {rows}). Every feature must be a number.")
        numeric[col] = converted
    if res.errors:
        return res

    infinite = np.isinf(numeric.to_numpy(dtype=float)).sum(axis=0)
    for col, n in zip(feature_columns, infinite):
        if n:
            res.errors.append(f"Column '{col}' has {int(n)} infinite value(s).")

    # --- implausible values (allowed, but worth a warning) ---
    for col in ("Time", "Amount"):
        negative = int((numeric[col] < 0).sum())
        if negative:
            res.warnings.append(f"Column '{col}' has {negative} negative value(s). The training data "
                                f"has none, so those predictions may be unreliable.")

    # --- missing values ---
    empty = numeric.isna().sum()
    all_empty = [c for c in feature_columns if empty[c] == len(numeric)]
    if all_empty:
        res.errors.append(f"Column(s) with no values at all: {', '.join(all_empty)}.")
    partial = {c: int(n) for c, n in empty.items() if 0 < n < len(numeric)}
    if partial and not res.errors:
        summary = ", ".join(f"{c} ({n})" for c, n in list(partial.items())[:8])
        more = " ..." if len(partial) > 8 else ""
        res.warnings.append(f"Missing values filled with the training-data median: {summary}{more}.")
    if res.errors:
        return res

    res.data = numeric[feature_columns].astype(float).reset_index(drop=True)
    if res.has_target:
        res.target = pd.to_numeric(df[config.TARGET], errors="coerce").reset_index(drop=True)
    return res


def predict_dataframe(df: pd.DataFrame, artifacts: dict) -> pd.DataFrame:
    """Score validated features. Returns one row per transaction."""
    X = df[artifacts["feature_columns"]]
    proba = artifacts["model"].predict_proba(artifacts["preprocessor"].transform(X))[:, 1]
    predicted = (proba >= artifacts["threshold"]).astype(int)
    return pd.DataFrame({
        "row_number": np.arange(1, len(X) + 1),
        "predicted_class": predicted,
        "fraud_probability": np.round(proba, 6),
        "status": np.where(predicted == 1, STATUS_FRAUD, STATUS_LEGIT),
    })


def predict_upload(df: pd.DataFrame, artifacts: dict):
    """Validate then predict. Returns (ValidationResult, results_or_None)."""
    res = validate_upload(df, artifacts["feature_columns"])
    if not res.ok:
        return res, None
    results = predict_dataframe(res.data, artifacts)
    if res.has_target:
        results["actual_class_in_file"] = res.target
    return res, results


def predict_single(values: dict, artifacts: dict) -> dict:
    """Score one transaction given as {feature_name: number}. Raises ValueError if invalid."""
    res = validate_upload(pd.DataFrame([values]), artifacts["feature_columns"])
    if not res.ok:
        raise ValueError(" ".join(res.errors))
    row = predict_dataframe(res.data, artifacts).iloc[0]
    return {"predicted_class": int(row.predicted_class),
            "fraud_probability": float(row.fraud_probability),
            "status": row.status, "threshold": artifacts["threshold"]}


def results_to_csv_bytes(results: pd.DataFrame) -> bytes:
    """The downloadable report."""
    return results.to_csv(index=False).encode("utf-8")


def main(argv=None):
    argv = argv or sys.argv[1:]
    if not argv:
        print("Usage: python -m src.predict <transactions.csv>")
        return 1
    artifacts = load_artifacts()
    res, results = predict_upload(pd.read_csv(argv[0]), artifacts)
    for w in res.warnings:
        print("Warning:", w)
    if results is None:
        for e in res.errors:
            print("Error:", e)
        return 1
    out = config.REPORTS_DIR / "predictions.csv"
    out.write_bytes(results_to_csv_bytes(results))
    print(f"Scored {len(results):,} rows; {int(results.predicted_class.sum()):,} flagged. Saved {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
