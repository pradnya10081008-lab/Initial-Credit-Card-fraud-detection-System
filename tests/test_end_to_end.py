"""Slow end-to-end test (about 1-2 minutes): real data -> train -> evaluate -> save -> reload -> predict.

Everything is written to a temporary folder, so your real models/ and reports/ are never touched.
Skip it with:  FRAUD_SKIP_SLOW=1 python -m unittest discover -s tests -t .
"""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

from src import config, evaluate_model, predict, preprocessing, train_model


@unittest.skipIf(os.environ.get("FRAUD_SKIP_SLOW"), "FRAUD_SKIP_SLOW is set")
class TestTrainEvaluatePredictPipeline(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        tmp = Path(cls._tmp.name)
        cls.paths = {
            "MODELS_DIR": tmp / "models", "CANDIDATES_DIR": tmp / "models" / "candidates",
            "REPORTS_DIR": tmp / "reports", "FIGURES_DIR": tmp / "reports" / "figures",
            "MODEL_PATH": tmp / "models" / "model.pkl", "PREPROCESSOR_PATH": tmp / "models" / "pre.pkl",
            "METADATA_PATH": tmp / "models" / "meta.json",
        }
        cls.patcher = mock.patch.multiple(config, **cls.paths)
        cls.patcher.start()
        # Two quick models and two strategies keep the test short; the code path is the same as the full run.
        train_model.main(models=["Logistic Regression", "Decision Tree"],
                         strategies=["baseline", "class_weight"])
        cls.metadata = evaluate_model.main()
        cls.X_train, cls.X_test, cls.y_train, cls.y_test, cls.info = preprocessing.get_train_test_data()

    @classmethod
    def tearDownClass(cls):
        cls.patcher.stop()
        cls._tmp.cleanup()

    def test_all_artifacts_were_written(self):
        for key in ("MODEL_PATH", "PREPROCESSOR_PATH", "METADATA_PATH"):
            self.assertTrue(self.paths[key].exists(), key)
        self.assertTrue((self.paths["REPORTS_DIR"] / "model_comparison.csv").exists())
        self.assertTrue((self.paths["FIGURES_DIR"] / "confusion_matrices.png").exists())

    def test_training_log_stores_the_split_fingerprint(self):
        with open(self.paths["REPORTS_DIR"] / "training_log.json") as f:
            log = json.load(f)
        self.assertEqual(log["data"]["split_fingerprint"], self.info["split_fingerprint"])
        self.assertEqual(len(log["all_results"]), 4)  # 2 models x 2 strategies

    def test_saved_model_reloads_and_scores_the_test_set(self):
        art = predict.load_artifacts(self.paths["MODEL_PATH"], self.paths["PREPROCESSOR_PATH"],
                                     self.paths["METADATA_PATH"])
        res, out = predict.predict_upload(self.X_test, art)
        self.assertTrue(res.ok)
        flagged = out.predicted_class.to_numpy() == 1
        tp = int((flagged & (self.y_test.to_numpy() == 1)).sum())
        self.assertEqual(tp, self.metadata["test_metrics"]["tp"])
        self.assertEqual(int(flagged.sum()) - tp, self.metadata["test_metrics"]["fp"])

    def test_evaluation_refuses_to_run_if_the_split_changed(self):
        log_path = self.paths["REPORTS_DIR"] / "training_log.json"
        original = log_path.read_text()
        try:
            tampered = json.loads(original)
            tampered["data"]["split_fingerprint"] = "f" * 64
            log_path.write_text(json.dumps(tampered))
            with self.assertRaises(RuntimeError):
                evaluate_model.main()
        finally:
            log_path.write_text(original)


if __name__ == "__main__":
    unittest.main()
