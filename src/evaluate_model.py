"""Evaluate the trained candidates on the untouched test split, pick the best, save it.

    python -m src.evaluate_model

Why the model is NOT chosen on the test set
-------------------------------------------
The test set is only for an honest final report. The winner is chosen from the
cross-validation results on the training split (best F1 at the tuned threshold,
PR-AUC as tie-breaker). F1 balances catching fraud (recall) against raising
false alarms (precision), which is exactly the trade-off this project cares about.
"""
import json
import logging
import platform
from datetime import datetime, timezone

import joblib
import matplotlib

matplotlib.use("Agg")  # draw to files, no window needed
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import seaborn as sns
import sklearn
from sklearn.metrics import (accuracy_score, average_precision_score, confusion_matrix, f1_score,
                             precision_recall_curve, precision_score, recall_score, roc_auc_score)

from src import config
from src.estimators import BalancedGradientBoosting  # noqa: F401  (needed to unpickle)
from src.preprocessing import get_train_test_data

logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
log = logging.getLogger(__name__)

sns.set_theme(style="whitegrid")
PALETTE = {"legit": "#1F7A6D", "fraud": "#C8382E"}


def compute_metrics(y_true, proba, threshold: float) -> dict:
    """All metrics for one model. Class labels use `proba >= threshold`."""
    pred = (proba >= threshold).astype(int)
    tn, fp, fn, tp = confusion_matrix(y_true, pred, labels=[0, 1]).ravel()
    return {
        "accuracy": float(accuracy_score(y_true, pred)),
        "precision": float(precision_score(y_true, pred, zero_division=0)),
        "recall": float(recall_score(y_true, pred, zero_division=0)),
        "f1": float(f1_score(y_true, pred, zero_division=0)),
        "roc_auc": float(roc_auc_score(y_true, proba)),
        "pr_auc": float(average_precision_score(y_true, proba)),
        "threshold": float(threshold),
        "tn": int(tn), "fp": int(fp), "fn": int(fn), "tp": int(tp),
    }


def downsampled_pr_curve(y_true, proba, points=300) -> dict:
    precision, recall, _ = precision_recall_curve(y_true, proba)
    idx = np.unique(np.linspace(0, len(precision) - 1, points).astype(int))
    return {"precision": precision[idx].round(5).tolist(), "recall": recall[idx].round(5).tolist()}


def verify_same_split(info: dict, training_log: dict) -> None:
    """Refuse to evaluate if the data/split differs from what the models were trained on."""
    trained_with = training_log.get("data", {}).get("split_fingerprint")
    if trained_with is None:
        log.warning("This training log has no split fingerprint (it was created by an older version), "
                    "so the train/test split cannot be verified. Retrain to enable the check.")
        return
    if trained_with != info["split_fingerprint"]:
        raise RuntimeError(
            "The dataset or the train/test split has changed since the models were trained, so the test "
            "set may contain rows the models already saw. Retrain with:\n"
            "  python -m src.train_model && python -m src.evaluate_model")


def select_best(training_log: dict) -> str:
    """Pick the winner using cross-validation results only (never the test set)."""
    chosen = training_log["chosen"]
    return max(chosen, key=lambda m: (round(chosen[m]["cv_best_f1"], 6), chosen[m]["cv_pr_auc"]))


# ---------- plots ----------
def plot_confusion_matrices(results: dict, path):
    fig, axes = plt.subplots(1, len(results), figsize=(4.2 * len(results), 4))
    axes = np.atleast_1d(axes)
    for ax, (name, r) in zip(axes, results.items()):
        cm = np.array([[r["tn"], r["fp"]], [r["fn"], r["tp"]]])
        sns.heatmap(cm, annot=True, fmt=",d", cmap="Greens", cbar=False, ax=ax,
                    xticklabels=["Legitimate", "Fraud"], yticklabels=["Legitimate", "Fraud"])
        ax.set_title(name)
        ax.set_xlabel("Predicted")
        ax.set_ylabel("Actual")
    fig.tight_layout()
    fig.savefig(path, dpi=130)
    plt.close(fig)


def plot_metric_comparison(table: pd.DataFrame, path):
    metrics = ["accuracy", "precision", "recall", "f1"]
    long = table.melt(id_vars="model", value_vars=metrics, var_name="metric", value_name="score")
    fig, ax = plt.subplots(figsize=(9, 4.5))
    sns.barplot(data=long, x="metric", y="score", hue="model", ax=ax)
    ax.set_ylim(0, 1.05)
    ax.set_title("Model comparison on the test set")
    ax.legend(loc="lower left", fontsize=8)
    fig.tight_layout()
    fig.savefig(path, dpi=130)
    plt.close(fig)


def plot_pr_curves(curves: dict, table: pd.DataFrame, path):
    fig, ax = plt.subplots(figsize=(6.5, 5))
    for name, c in curves.items():
        auc = table.loc[table.model == name, "pr_auc"].iloc[0]
        ax.plot(c["recall"], c["precision"], label=f"{name} (PR-AUC {auc:.3f})")
    ax.set_xlabel("Recall")
    ax.set_ylabel("Precision")
    ax.set_title("Precision-recall curves (test set)")
    ax.legend(fontsize=8)
    fig.tight_layout()
    fig.savefig(path, dpi=130)
    plt.close(fig)


def save_final_artifacts(best_name, pipeline, training_log, metrics, info):
    """Split the winning pipeline into preprocessor + classifier and save them."""
    config.MODELS_DIR.mkdir(exist_ok=True)
    preprocessor = pipeline.named_steps["preprocess"]  # fitted on training data only
    classifier = pipeline.named_steps["clf"]
    joblib.dump(preprocessor, config.PREPROCESSOR_PATH)
    joblib.dump(classifier, config.MODEL_PATH)
    chosen = training_log["chosen"][best_name]
    metadata = {
        "model_name": best_name,
        "imbalance_strategy": chosen["strategy"],
        "decision_threshold": chosen["cv_threshold"],
        "feature_columns": config.FEATURE_COLUMNS,
        "target": config.TARGET,
        "class_labels": {"0": "Legitimate transaction", "1": "Potentially fraudulent transaction"},
        "selection_rule": "Highest cross-validated F1 at the tuned threshold among the four models "
                          "(PR-AUC as tie-breaker). The test set was not used for selection.",
        "cv_results": chosen,
        "test_metrics": metrics,
        "training_data": info,
        "trained_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "versions": {"python": platform.python_version(), "scikit_learn": sklearn.__version__,
                     "pandas": pd.__version__, "numpy": np.__version__},
        "disclaimer": "Educational prototype. The probability is a model estimate, not proof of fraud.",
    }
    with open(config.METADATA_PATH, "w") as f:
        json.dump(metadata, f, indent=2)
    return metadata


def main():
    config.FIGURES_DIR.mkdir(parents=True, exist_ok=True)
    with open(config.REPORTS_DIR / "training_log.json") as f:
        training_log = json.load(f)
    _, X_test, _, y_test, info = get_train_test_data()
    verify_same_split(info, training_log)
    if len(training_log["chosen"]) < 4:
        log.warning("Only %d of the 4 models were trained; the comparison is incomplete.",
                    len(training_log["chosen"]))

    results, curves, pipelines = {}, {}, {}
    for name, chosen in training_log["chosen"].items():
        pipe = joblib.load(config.CANDIDATES_DIR / f"{name.replace(' ', '_').lower()}.pkl")
        proba = pipe.predict_proba(X_test)[:, 1]
        r = compute_metrics(y_test, proba, chosen["cv_threshold"])
        r["strategy"] = chosen["strategy"]
        results[name], pipelines[name] = r, pipe
        curves[name] = downsampled_pr_curve(y_test, proba)
        log.info("%-20s [%s] P=%.3f R=%.3f F1=%.3f PR-AUC=%.3f ROC-AUC=%.4f",
                 name, r["strategy"], r["precision"], r["recall"], r["f1"], r["pr_auc"], r["roc_auc"])

    table = pd.DataFrame([{"model": n, **r} for n, r in results.items()])
    cols = ["model", "strategy", "accuracy", "precision", "recall", "f1", "roc_auc", "pr_auc",
            "threshold", "tn", "fp", "fn", "tp"]
    table = table[cols]
    table.to_csv(config.REPORTS_DIR / "model_comparison.csv", index=False)

    best = select_best(training_log)
    log.info("Selected model (by cross-validation): %s", best)
    metadata = save_final_artifacts(best, pipelines[best], training_log, results[best], info)

    with open(config.REPORTS_DIR / "evaluation_results.json", "w") as f:
        json.dump({"selected_model": best, "results": results, "pr_curves": curves,
                   "cv_results": training_log["all_results"],
                   "imbalanced_learn_available": training_log["imbalanced_learn_available"],
                   "test_set": info["test"]}, f, indent=2)

    plot_confusion_matrices(results, config.FIGURES_DIR / "confusion_matrices.png")
    plot_metric_comparison(table, config.FIGURES_DIR / "metric_comparison.png")
    plot_pr_curves(curves, table, config.FIGURES_DIR / "precision_recall_curves.png")

    # Prove the saved files reproduce the in-memory pipeline exactly (no retraining needed).
    pre = joblib.load(config.PREPROCESSOR_PATH)
    clf = joblib.load(config.MODEL_PATH)
    sample = X_test.head(2000)
    reloaded = clf.predict_proba(pre.transform(sample))[:, 1]
    original = pipelines[best].predict_proba(sample)[:, 1]
    assert np.allclose(reloaded, original), "Saved model does not match the trained pipeline!"
    log.info("Reload check passed: saved model reproduces the trained pipeline on %d rows.", len(sample))
    return metadata


if __name__ == "__main__":
    main()
