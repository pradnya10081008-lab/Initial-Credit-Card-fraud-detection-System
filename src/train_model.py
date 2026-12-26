"""Train four classifiers under several class-imbalance strategies.

    python -m src.train_model

How the comparison works (in plain words)
-----------------------------------------
1. Only the TRAINING split is used here. The test split is never touched.
2. Every (model, imbalance strategy) pair is scored with 3-fold stratified
   cross-validation. Each fold re-fits the scaler and the oversampler on that
   fold's training part only, so nothing leaks into the validation part.
3. For each model, the strategy with the best cross-validated PR-AUC wins.
4. A decision threshold is picked from the cross-validated probabilities
   (the one with the best F1). It is saved and later applied to the test set.
5. The winning pipeline of each model is re-fitted on the full training split
   and saved to models/candidates/ for evaluate_model.py.
"""
import argparse
import json
import logging
import time

import joblib
import numpy as np
from sklearn.ensemble import GradientBoostingClassifier, RandomForestClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import average_precision_score, precision_recall_curve, roc_auc_score
from sklearn.model_selection import StratifiedKFold, cross_val_predict
from sklearn.pipeline import Pipeline as SkPipeline
from sklearn.tree import DecisionTreeClassifier

from src import config
from src.estimators import BalancedGradientBoosting
from src.preprocessing import build_preprocessor, get_train_test_data

# imbalanced-learn's Pipeline applies samplers (SMOTE etc.) during fit only,
# never during predict, and never to validation folds.
try:
    from imblearn.over_sampling import SMOTE, RandomOverSampler
    from imblearn.pipeline import Pipeline as ImbPipeline

    HAS_IMBLEARN = True
except ImportError:  # pragma: no cover - depends on the machine
    HAS_IMBLEARN = False

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s: %(message)s",
                    datefmt="%H:%M:%S")
log = logging.getLogger(__name__)

MODEL_NAMES = ["Logistic Regression", "Decision Tree", "Random Forest", "Gradient Boosting"]
ALL_STRATEGIES = ["baseline", "class_weight", "random_oversampling", "smote"]


def available_strategies():
    if HAS_IMBLEARN:
        return ALL_STRATEGIES
    log.warning("imbalanced-learn is not installed: skipping random_oversampling and smote.")
    return ["baseline", "class_weight"]


def make_classifier(name: str, strategy: str):
    """Build one classifier. `class_weight` makes mistakes on fraud cost more."""
    weighted = strategy == "class_weight"
    seed = config.RANDOM_STATE
    if name == "Logistic Regression":
        return LogisticRegression(max_iter=1000, random_state=seed,
                                  class_weight="balanced" if weighted else None)
    if name == "Decision Tree":
        return DecisionTreeClassifier(max_depth=8, min_samples_leaf=5, random_state=seed,
                                      class_weight="balanced" if weighted else None)
    if name == "Random Forest":
        # max_samples keeps each tree small so training stays fast on modest hardware.
        return RandomForestClassifier(n_estimators=100, max_depth=12, min_samples_leaf=2,
                                      max_samples=0.3, n_jobs=-1, random_state=seed,
                                      class_weight="balanced_subsample" if weighted else None)
    if name == "Gradient Boosting":
        cls = BalancedGradientBoosting if weighted else GradientBoostingClassifier
        return cls(n_estimators=100, max_depth=3, subsample=0.5, random_state=seed)
    raise ValueError(f"Unknown model: {name}")


def make_pipeline(name: str, strategy: str):
    """preprocessing -> (optional oversampler) -> classifier."""
    if strategy in ("random_oversampling", "smote") and not HAS_IMBLEARN:
        raise RuntimeError(f"Strategy '{strategy}' needs imbalanced-learn. Install it with: "
                           "pip install imbalanced-learn")
    steps = [("preprocess", build_preprocessor())]
    if strategy == "random_oversampling":
        steps.append(("sampler", RandomOverSampler(sampling_strategy=config.OVERSAMPLING_RATIO,
                                                   random_state=config.RANDOM_STATE)))
    elif strategy == "smote":
        steps.append(("sampler", SMOTE(sampling_strategy=config.OVERSAMPLING_RATIO,
                                       random_state=config.RANDOM_STATE)))
    steps.append(("clf", make_classifier(name, strategy)))
    return (ImbPipeline if HAS_IMBLEARN else SkPipeline)(steps)


def best_f1_threshold(y_true, proba):
    """Return (threshold, f1) that maximises F1 on the given probabilities."""
    precision, recall, thresholds = precision_recall_curve(y_true, proba)
    f1 = 2 * precision[:-1] * recall[:-1] / np.clip(precision[:-1] + recall[:-1], 1e-12, None)
    i = int(np.nanargmax(f1))
    return float(thresholds[i]), float(f1[i])


def cross_validate_combo(name, strategy, X, y):
    """3-fold CV; returns metrics plus the threshold chosen from out-of-fold probabilities."""
    cv = StratifiedKFold(n_splits=config.CV_FOLDS, shuffle=True, random_state=config.RANDOM_STATE)
    start = time.time()
    oof = cross_val_predict(make_pipeline(name, strategy), X, y, cv=cv,
                            method="predict_proba")[:, 1]
    threshold, f1 = best_f1_threshold(y, oof)
    return {
        "cv_pr_auc": float(average_precision_score(y, oof)),
        "cv_roc_auc": float(roc_auc_score(y, oof)),
        "cv_best_f1": f1,
        "cv_threshold": threshold,
        "cv_seconds": round(time.time() - start, 1),
    }


def main(models=None, strategies=None):
    models = models or MODEL_NAMES
    strategies = strategies or available_strategies()
    unavailable = [s for s in strategies if s not in available_strategies()]
    if unavailable:
        raise SystemExit(f"Strategy {unavailable} needs imbalanced-learn. "
                         "Install it with:  pip install imbalanced-learn")
    config.CANDIDATES_DIR.mkdir(parents=True, exist_ok=True)
    config.REPORTS_DIR.mkdir(exist_ok=True)
    X_train, _, y_train, _, info = get_train_test_data()
    log.info("Training split: %d rows, %d fraud.", len(y_train), int(y_train.sum()))

    results, chosen = [], {}

    for name in models:
        combos = []
        for strategy in strategies:
            log.info("Cross-validating %s + %s ...", name, strategy)
            row = {"model": name, "strategy": strategy, **cross_validate_combo(name, strategy, X_train, y_train)}
            log.info("   PR-AUC=%.4f  F1=%.4f  (%.1fs)", row["cv_pr_auc"], row["cv_best_f1"], row["cv_seconds"])
            combos.append(row)
            results.append(row)
        best = max(combos, key=lambda r: r["cv_pr_auc"])
        chosen[name] = best
        log.info("-> %s: best strategy = %s", name, best["strategy"])

        log.info("Fitting final %s (%s) on the full training split ...", name, best["strategy"])
        final = make_pipeline(name, best["strategy"]).fit(X_train, y_train)
        joblib.dump(final, config.CANDIDATES_DIR / f"{name.replace(' ', '_').lower()}.pkl")

    with open(config.REPORTS_DIR / "training_log.json", "w") as f:
        json.dump({"imbalanced_learn_available": HAS_IMBLEARN, "strategies_compared": strategies,
                   "cv_folds": config.CV_FOLDS, "all_results": results, "chosen": chosen,
                   "data": info}, f, indent=2)
    log.info("Saved candidates to models/candidates/ and reports/training_log.json")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--models", nargs="*", choices=MODEL_NAMES)
    parser.add_argument("--strategies", nargs="*", choices=ALL_STRATEGIES)
    args = parser.parse_args()
    main(args.models, args.strategies)
