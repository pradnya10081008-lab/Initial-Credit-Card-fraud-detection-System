"""Tests added after the project review: data leakage, evaluation correctness,
train/predict consistency, and the bugs found and fixed.

Everything uses the real data/creditcard.csv and (where needed) the saved model files.
"""
import io
import json
import logging
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np
import pandas as pd
from sklearn.metrics import (average_precision_score, confusion_matrix, f1_score, precision_score,
                             recall_score, roc_auc_score)

from app import data_processing as dp
from app import prediction as app_prediction
from src import config, evaluate_model, predict, preprocessing, train_model

HAS_MODEL = config.MODEL_PATH.exists() and config.METADATA_PATH.exists()
SPLIT = None


def setUpModule():
    global SPLIT
    SPLIT = preprocessing.get_train_test_data()  # X_train, X_test, y_train, y_test, info


# ----------------------------------------------------------------------------- leakage
class TestNoDataLeakage(unittest.TestCase):
    def test_train_and_test_rows_are_disjoint(self):
        X_tr, X_te, _, _, _ = SPLIT
        self.assertEqual(len(set(X_tr.index) & set(X_te.index)), 0)

    def test_no_identical_transaction_in_both_sets(self):
        X_tr, X_te, _, _, _ = SPLIT
        self.assertEqual(int(pd.concat([X_tr, X_te]).duplicated().sum()), 0)

    def test_split_is_stratified_and_complete(self):
        X_tr, X_te, y_tr, y_te, info = SPLIT
        self.assertEqual(len(X_tr) + len(X_te), info["after_cleaning"]["rows"])
        self.assertEqual(int(y_tr.sum() + y_te.sum()), info["after_cleaning"]["fraud"])
        self.assertAlmostEqual(y_tr.mean(), y_te.mean(), delta=0.0002)

    def test_target_is_never_a_feature(self):
        X_tr, X_te, _, _, _ = SPLIT
        self.assertNotIn(config.TARGET, X_tr.columns)
        self.assertNotIn(config.TARGET, X_te.columns)

    def test_preprocessing_and_sampler_sit_inside_the_cross_validated_pipeline(self):
        # Because they are pipeline steps, every CV fold re-fits them on its own training part only.
        for strategy in ("baseline", "class_weight"):
            names = [n for n, _ in train_model.make_pipeline("Logistic Regression", strategy).steps]
            self.assertEqual(names, ["preprocess", "clf"])
        if train_model.HAS_IMBLEARN:
            names = [n for n, _ in train_model.make_pipeline("Random Forest", "smote").steps]
            self.assertEqual(names, ["preprocess", "sampler", "clf"])


class TestSplitFingerprint(unittest.TestCase):
    def test_fingerprint_is_stable_and_stored(self):
        X_tr, X_te, y_tr, y_te, info = SPLIT
        self.assertEqual(info["split_fingerprint"], preprocessing.split_fingerprint(X_tr, X_te, y_tr, y_te))

    def test_fingerprint_changes_when_data_changes(self):
        X_tr, X_te, y_tr, y_te, info = SPLIT
        self.assertNotEqual(info["split_fingerprint"],
                            preprocessing.split_fingerprint(X_tr, X_te.iloc[1:], y_tr, y_te.iloc[1:]))
        flipped = y_te.copy()
        flipped.iloc[0] = 1 - flipped.iloc[0]
        self.assertNotEqual(info["split_fingerprint"],
                            preprocessing.split_fingerprint(X_tr, X_te, y_tr, flipped))

    def test_evaluation_refuses_a_changed_split(self):
        info = SPLIT[4]
        evaluate_model.verify_same_split(info, {"data": {"split_fingerprint": info["split_fingerprint"]}})
        with self.assertRaises(RuntimeError) as ctx:
            evaluate_model.verify_same_split(info, {"data": {"split_fingerprint": "0" * 64}})
        self.assertIn("python -m src.train_model", str(ctx.exception))

    def test_old_logs_without_fingerprint_only_warn(self):
        with self.assertLogs(evaluate_model.log, level=logging.WARNING):
            evaluate_model.verify_same_split(SPLIT[4], {"data": {}})


# ---------------------------------------------------- evaluation and train/predict consistency
@unittest.skipUnless(HAS_MODEL, "trained model files are missing")
class TestSavedModelConsistency(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.art = predict.load_artifacts()
        _, cls.X_te, _, cls.y_te, _ = SPLIT
        cls.proba = cls.art["model"].predict_proba(cls.art["preprocessor"].transform(cls.X_te))[:, 1]
        cls.pred = (cls.proba >= cls.art["threshold"]).astype(int)

    def test_reported_metrics_match_independent_recomputation(self):
        reported = self.art["metadata"]["test_metrics"]
        self.assertAlmostEqual(reported["precision"], precision_score(self.y_te, self.pred), places=9)
        self.assertAlmostEqual(reported["recall"], recall_score(self.y_te, self.pred), places=9)
        self.assertAlmostEqual(reported["f1"], f1_score(self.y_te, self.pred), places=9)
        self.assertAlmostEqual(reported["roc_auc"], roc_auc_score(self.y_te, self.proba), places=9)
        self.assertAlmostEqual(reported["pr_auc"], average_precision_score(self.y_te, self.proba), places=9)
        tn, fp, fn, tp = confusion_matrix(self.y_te, self.pred).ravel()
        self.assertEqual((reported["tn"], reported["fp"], reported["fn"], reported["tp"]),
                         (tn, fp, fn, tp))

    def test_public_prediction_api_matches_evaluation(self):
        res, out = predict.predict_upload(self.X_te, self.art)
        self.assertTrue(res.ok)
        self.assertTrue((out.predicted_class.to_numpy() == self.pred).all())
        self.assertTrue(np.allclose(out.fraud_probability.to_numpy(), self.proba, atol=1e-6))

    def test_metadata_matches_training_log_and_config(self):
        with open(config.REPORTS_DIR / "training_log.json") as f:
            log = json.load(f)
        meta = self.art["metadata"]
        self.assertEqual(meta["decision_threshold"], log["chosen"][meta["model_name"]]["cv_threshold"])
        self.assertEqual(meta["feature_columns"], config.FEATURE_COLUMNS)
        self.assertEqual(meta["imbalance_strategy"], log["chosen"][meta["model_name"]]["strategy"])

    def test_selection_did_not_use_the_test_set(self):
        with open(config.REPORTS_DIR / "training_log.json") as f:
            log = json.load(f)
        self.assertEqual(evaluate_model.select_best(log), self.art["metadata"]["model_name"])

    def test_preprocessor_expects_exactly_the_feature_columns(self):
        self.assertEqual(list(self.art["preprocessor"].feature_names_in_), config.FEATURE_COLUMNS)


# ----------------------------------------------------------------------------- fixed bugs
class TestValidationFixes(unittest.TestCase):
    def setUp(self):
        self.good = SPLIT[1].head(10).copy()

    def test_duplicate_column_names_give_clear_error_not_a_crash(self):
        dup = pd.concat([self.good, self.good[["V1"]]], axis=1)
        res = predict.validate_upload(dup)
        self.assertFalse(res.ok)
        self.assertIn("more than once", res.errors[0])
        self.assertIn("V1", res.errors[0])

    def test_negative_time_or_amount_triggers_warning(self):
        bad = self.good.copy()
        bad.iloc[0, bad.columns.get_loc("Amount")] = -5.0
        bad.iloc[1, bad.columns.get_loc("Time")] = -1.0
        res = predict.validate_upload(bad)
        self.assertTrue(res.ok)
        self.assertTrue(any("'Amount'" in w and "negative" in w for w in res.warnings))
        self.assertTrue(any("'Time'" in w and "negative" in w for w in res.warnings))

    def test_clean_file_has_no_warnings(self):
        self.assertEqual(predict.validate_upload(self.good).warnings, [])


class TestEdaRobustness(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        raw = preprocessing.load_data()
        cls.df = pd.concat([raw[raw.Class == 1].head(60), raw[raw.Class == 0].head(1500)]).reset_index(drop=True)

    def test_missing_time_values_do_not_crash(self):
        d = self.df.copy()
        d.loc[[3, 40], "Time"] = np.nan
        rate = dp.fraud_rate_by_time(d)
        self.assertEqual(int(rate["transactions"].sum()), len(d) - 2)
        self.assertEqual(len(dp.time_histogram(d)["edges"]) - 1, len(dp.time_histogram(d)["share"][dp.LEGIT]))

    def test_amount_stored_as_text_does_not_crash(self):
        d = self.df.copy()
        d["Amount"] = d["Amount"].astype(str)
        d.loc[0, "Amount"] = "n/a"
        self.assertEqual(len(dp.amount_stats(d)), 2)
        self.assertAlmostEqual(float(np.sum(dp.amount_histogram(d)["share"][dp.LEGIT])), 1.0, places=6)
        self.assertTrue(pd.api.types.is_numeric_dtype(dp.boxplot_sample(d)["Amount"]))
        self.assertGreaterEqual(len(dp.eda_insights(d)), 3)

    def test_column_with_no_numbers_gives_an_empty_chart_not_an_error(self):
        d = self.df.copy()
        d["Amount"] = "text"
        hist = dp.amount_histogram(d)
        self.assertEqual(float(np.sum(hist["share"][dp.LEGIT])), 0.0)

    def test_class_labels_stored_as_text_still_work(self):
        d = self.df.copy()
        d["Class"] = d["Class"].astype(str)
        self.assertEqual(dp.class_counts(d)[dp.FRAUD], 60)


class TestTrainingGuards(unittest.TestCase):
    def test_oversampling_without_imbalanced_learn_gives_clear_message(self):
        with mock.patch.object(train_model, "HAS_IMBLEARN", False):
            with self.assertRaises(SystemExit) as ctx:
                train_model.main(models=["Logistic Regression"], strategies=["smote"])
        self.assertIn("pip install imbalanced-learn", str(ctx.exception))


    def test_building_an_oversampling_pipeline_without_the_library_gives_clear_error(self):
        with mock.patch.object(train_model, "HAS_IMBLEARN", False):
            for strategy in ("smote", "random_oversampling"):
                with self.assertRaises(RuntimeError) as ctx:
                    train_model.make_pipeline("Logistic Regression", strategy)
                self.assertIn("imbalanced-learn", str(ctx.exception))


class TestArtifactCache(unittest.TestCase):
    def test_signature_changes_when_model_file_is_replaced(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            paths = {"MODEL_PATH": tmp / "m.pkl", "PREPROCESSOR_PATH": tmp / "p.pkl", "METADATA_PATH": tmp / "d.json"}
            with mock.patch.multiple(config, **paths):
                self.assertEqual(app_prediction._file_signature(), (None, None, None))
                for p in paths.values():
                    p.write_text("x")
                before = app_prediction._file_signature()
                self.assertNotIn(None, before)
                later = os.stat(paths["MODEL_PATH"]).st_mtime_ns + 5_000_000_000
                os.utime(paths["MODEL_PATH"], ns=(later, later))
                self.assertNotEqual(app_prediction._file_signature(), before)

    def test_artifacts_are_reloaded_only_when_signature_changes(self):
        app_prediction._load.cache_clear()
        sig = iter([("a",), ("a",), ("b",)])
        with mock.patch.object(app_prediction, "_file_signature", side_effect=lambda: next(sig)), \
             mock.patch.object(app_prediction.core, "load_artifacts", side_effect=lambda: {"obj": object()}):
            first, second, third = (app_prediction.get_artifacts() for _ in range(3))
        self.assertIs(first, second)
        self.assertIsNot(first, third)
        app_prediction._load.cache_clear()


if __name__ == "__main__":
    unittest.main()
