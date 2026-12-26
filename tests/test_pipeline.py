"""Tests for data loading, preprocessing, training, saving, loading and prediction.

Run from the project root:
    python -m unittest discover -s tests -v

All tests use REAL rows from data/creditcard.csv (the 492 fraud rows plus a sample of
legitimate rows) so they stay fast. No synthetic data is created.
"""
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import joblib
import numpy as np
import pandas as pd
from sklearn.metrics import roc_auc_score
from sklearn.model_selection import train_test_split

from src import config, evaluate_model, predict, preprocessing, train_model

RAW = None
SUBSET = None
FITTED = {}


def setUpModule():
    global RAW, SUBSET
    RAW = preprocessing.load_data()
    fraud = RAW[RAW.Class == 1]
    legit = RAW[RAW.Class == 0].sample(6000, random_state=1)
    SUBSET = pd.concat([fraud, legit]).sample(frac=1, random_state=1).reset_index(drop=True)
    X, y = preprocessing.split_features_target(SUBSET)
    FITTED["split"] = train_test_split(X, y, test_size=0.25, stratify=y, random_state=0)
    X_tr, _, y_tr, _ = FITTED["split"]
    FITTED["pipe"] = train_model.make_pipeline("Logistic Regression", "class_weight").fit(X_tr, y_tr)


def artifacts_from_fitted(threshold=0.5):
    pipe = FITTED["pipe"]
    return {"model": pipe.named_steps["clf"], "preprocessor": pipe.named_steps["preprocess"],
            "threshold": threshold, "feature_columns": config.FEATURE_COLUMNS, "metadata": {}}


class TestDatasetLoading(unittest.TestCase):
    def test_dimensions_and_columns(self):
        self.assertEqual(RAW.shape, (284807, 31))
        self.assertEqual(list(RAW.columns), config.FEATURE_COLUMNS + [config.TARGET])

    def test_overview_matches_file(self):
        o = preprocessing.dataset_overview(RAW)
        self.assertEqual(o["legitimate"] + o["fraud"], len(RAW))
        self.assertEqual(o["fraud"], int(RAW.Class.sum()))
        self.assertEqual(o["duplicate_rows"], int(RAW.duplicated().sum()))
        self.assertEqual(o["missing_values_total"], int(RAW.isna().sum().sum()))

    def test_missing_file_gives_clear_error(self):
        with self.assertRaises(FileNotFoundError) as ctx:
            preprocessing.load_data(Path("does/not/exist.csv"))
        self.assertIn("kaggle.com", str(ctx.exception))

    def test_schema_validation_rejects_missing_column(self):
        with self.assertRaises(ValueError):
            preprocessing.validate_schema(RAW.drop(columns=["V5"]))


class TestCleaning(unittest.TestCase):
    def test_duplicates_removed(self):
        base = SUBSET.head(100)
        with_dupes = pd.concat([base, base.head(7)], ignore_index=True)
        clean, removed = preprocessing.remove_duplicates(with_dupes)
        self.assertEqual(removed, 7)
        self.assertEqual(len(clean), 100)

    def test_rows_without_label_are_dropped(self):
        df = SUBSET.head(50).copy()
        df.loc[[3, 9], "Class"] = np.nan
        self.assertEqual(len(preprocessing.handle_missing_target(df)), 48)

    def test_missing_features_are_imputed_by_pipeline(self):
        X_tr, X_te, _, _ = FITTED["split"]
        broken = X_te.head(20).copy()
        broken.loc[broken.index[:5], "V3"] = np.nan
        broken.loc[broken.index[5:8], "Amount"] = np.nan
        out = FITTED["pipe"].named_steps["preprocess"].transform(broken)
        self.assertFalse(np.isnan(out).any())
        self.assertEqual(out.shape, (20, 30))


class TestFeaturePreparation(unittest.TestCase):
    def test_x_y_split_and_column_order(self):
        X, y = preprocessing.split_features_target(SUBSET)
        self.assertEqual(list(X.columns), config.FEATURE_COLUMNS)
        self.assertNotIn("Class", X.columns)
        self.assertEqual(int(y.sum()), int(SUBSET.Class.sum()))

    def test_stratified_split_keeps_fraud_share(self):
        _, _, y_tr, y_te = FITTED["split"]
        self.assertAlmostEqual(y_tr.mean(), y_te.mean(), delta=0.002)

    def test_scaler_is_fitted_on_training_data_only(self):
        X_tr, X_te, _, _ = FITTED["split"]
        scaler = FITTED["pipe"].named_steps["preprocess"].named_transformers_["scale_time_amount"].named_steps["scale"]
        # RobustScaler centre = median of the data it was fitted on (Time is the first column).
        self.assertAlmostEqual(scaler.center_[0], X_tr["Time"].median(), places=6)
        self.assertNotAlmostEqual(scaler.center_[0], X_te["Time"].median(), places=6)

    def test_transformed_column_count(self):
        X_tr, _, _, _ = FITTED["split"]
        out = preprocessing.build_preprocessor().fit_transform(X_tr)
        self.assertEqual(out.shape[1], 30)


class TestTraining(unittest.TestCase):
    def test_all_four_models_train_and_predict_probabilities(self):
        X_tr, X_te, y_tr, y_te = FITTED["split"]
        for name in train_model.MODEL_NAMES:
            with self.subTest(model=name):
                pipe = train_model.make_pipeline(name, "class_weight").fit(X_tr, y_tr)
                proba = pipe.predict_proba(X_te)
                self.assertEqual(proba.shape, (len(X_te), 2))
                self.assertGreater(roc_auc_score(y_te, proba[:, 1]), 0.85)

    def test_gradient_boosting_applies_balanced_weights(self):
        from src.estimators import BalancedGradientBoosting
        self.assertIsInstance(train_model.make_classifier("Gradient Boosting", "class_weight"),
                              BalancedGradientBoosting)

    def test_threshold_search_returns_valid_values(self):
        _, X_te, _, y_te = FITTED["split"]
        proba = FITTED["pipe"].predict_proba(X_te)[:, 1]
        thr, f1 = train_model.best_f1_threshold(y_te, proba)
        self.assertTrue(0 <= thr <= 1 and 0 < f1 <= 1)

    @unittest.skipUnless(train_model.HAS_IMBLEARN, "imbalanced-learn is not installed here")
    def test_oversampling_only_happens_while_fitting(self):
        X_tr, X_te, y_tr, _ = FITTED["split"]
        for strategy in ("random_oversampling", "smote"):
            pipe = train_model.make_pipeline("Logistic Regression", strategy).fit(X_tr, y_tr)
            self.assertEqual(len(pipe.predict(X_te)), len(X_te))


class TestSavingAndLoading(unittest.TestCase):
    def test_save_and_reload_without_retraining(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            patches = {"MODELS_DIR": tmp, "PREPROCESSOR_PATH": tmp / "pre.pkl",
                       "MODEL_PATH": tmp / "model.pkl", "METADATA_PATH": tmp / "meta.json"}
            with mock.patch.multiple(config, **patches):
                log = {"chosen": {"Logistic Regression": {"strategy": "class_weight", "cv_threshold": 0.5}}}
                evaluate_model.save_final_artifacts("Logistic Regression", FITTED["pipe"], log, {"f1": 0.0}, {})
                art = predict.load_artifacts(patches["MODEL_PATH"], patches["PREPROCESSOR_PATH"],
                                             patches["METADATA_PATH"])
            _, X_te, _, _ = FITTED["split"]
            reloaded = art["model"].predict_proba(art["preprocessor"].transform(X_te))[:, 1]
            original = FITTED["pipe"].predict_proba(X_te)[:, 1]
            self.assertTrue(np.allclose(reloaded, original))
            self.assertEqual(art["feature_columns"], config.FEATURE_COLUMNS)
            self.assertEqual(art["threshold"], 0.5)

    def test_missing_model_files_give_helpful_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)
            with self.assertRaises(predict.ArtifactsMissingError) as ctx:
                predict.load_artifacts(p / "a.pkl", p / "b.pkl", p / "c.json")
            self.assertIn("python -m src.train_model", str(ctx.exception))


class TestPrediction(unittest.TestCase):
    def setUp(self):
        self.art = artifacts_from_fitted(threshold=0.5)

    def test_single_prediction(self):
        row = SUBSET[SUBSET.Class == 1].iloc[0][config.FEATURE_COLUMNS].to_dict()
        out = predict.predict_single(row, self.art)
        self.assertIn(out["status"], (predict.STATUS_FRAUD, predict.STATUS_LEGIT))
        self.assertTrue(0 <= out["fraud_probability"] <= 1)

    def test_single_prediction_rejects_bad_value(self):
        row = SUBSET.iloc[0][config.FEATURE_COLUMNS].to_dict()
        row["V1"] = "abc"
        with self.assertRaises(ValueError):
            predict.predict_single(row, self.art)

    def test_batch_prediction_structure_and_status(self):
        batch = SUBSET.head(300)
        res, out = predict.predict_upload(batch, self.art)
        self.assertTrue(res.ok)
        self.assertEqual(len(out), 300)
        self.assertEqual(list(out.row_number), list(range(1, 301)))
        self.assertTrue(out.fraud_probability.between(0, 1).all())
        flagged = out.fraud_probability >= 0.5
        self.assertTrue((out.predicted_class == flagged.astype(int)).all())
        self.assertTrue((out.status[flagged] == predict.STATUS_FRAUD).all())
        self.assertIn("actual_class_in_file", out.columns)  # Class column was uploaded

    def test_batch_without_class_column(self):
        res, out = predict.predict_upload(SUBSET.head(20)[config.FEATURE_COLUMNS], self.art)
        self.assertTrue(res.ok)
        self.assertNotIn("actual_class_in_file", out.columns)

    def test_report_csv_roundtrip(self):
        _, out = predict.predict_upload(SUBSET.head(25), self.art)
        back = pd.read_csv(__import__("io").BytesIO(predict.results_to_csv_bytes(out)))
        self.assertEqual(len(back), 25)
        self.assertEqual(list(back.columns), list(out.columns))


class TestInvalidUploads(unittest.TestCase):
    def setUp(self):
        self.art = artifacts_from_fitted()
        self.good = SUBSET.head(10)[config.FEATURE_COLUMNS].copy()

    def test_missing_columns_reported(self):
        res, out = predict.predict_upload(self.good.drop(columns=["V7", "Amount"]), self.art)
        self.assertIsNone(out)
        self.assertIn("V7", res.errors[0])
        self.assertIn("Amount", res.errors[0])

    def test_wrong_capitalisation_gives_hint(self):
        res, _ = predict.predict_upload(self.good.rename(columns={"Amount": "amount"}), self.art)
        self.assertFalse(res.ok)
        self.assertIn("should be written 'Amount'", res.errors[0])

    def test_non_numeric_values_rejected(self):
        bad = self.good.astype(object)
        bad.loc[bad.index[2], "V4"] = "hello"
        res, out = predict.predict_upload(bad, self.art)
        self.assertIsNone(out)
        self.assertTrue(any("V4" in e and "non-numeric" in e for e in res.errors))

    def test_infinite_values_rejected(self):
        bad = self.good.copy()
        bad.loc[bad.index[0], "V2"] = np.inf
        res, _ = predict.predict_upload(bad, self.art)
        self.assertTrue(any("infinite" in e for e in res.errors))

    def test_missing_values_filled_with_warning(self):
        gappy = self.good.copy()
        gappy.loc[gappy.index[:2], "V9"] = np.nan
        res, out = predict.predict_upload(gappy, self.art)
        self.assertTrue(res.ok)
        self.assertEqual(len(out), 10)
        self.assertTrue(any("median" in w and "V9" in w for w in res.warnings))
        self.assertFalse(out.fraud_probability.isna().any())

    def test_column_with_no_values_rejected(self):
        bad = self.good.copy()
        bad["V11"] = np.nan
        res, _ = predict.predict_upload(bad, self.art)
        self.assertTrue(any("no values at all" in e for e in res.errors))

    def test_unexpected_columns_reported_but_ignored(self):
        extra = self.good.copy()
        extra["CardHolder"] = "x"
        res, out = predict.predict_upload(extra, self.art)
        self.assertTrue(res.ok)
        self.assertTrue(any("CardHolder" in w for w in res.warnings))
        self.assertEqual(len(out), 10)

    def test_empty_file_rejected(self):
        res, out = predict.predict_upload(self.good.iloc[0:0], self.art)
        self.assertIsNone(out)
        self.assertTrue(res.errors)


if __name__ == "__main__":
    unittest.main()
