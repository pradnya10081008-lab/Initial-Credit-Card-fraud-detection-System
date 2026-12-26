"""Tests for the dashboard's Streamlit-free logic (app/data_processing.py, app/prediction.py).

Uses real rows from data/creditcard.csv.
"""
import io
import unittest

import numpy as np
import pandas as pd

from app import data_processing as dp
from app import prediction as pred
from src import config, preprocessing

DF = None


def setUpModule():
    global DF
    raw = preprocessing.load_data()
    DF = pd.concat([raw[raw.Class == 1], raw[raw.Class == 0].sample(8000, random_state=3)]).reset_index(drop=True)


class TestSummaries(unittest.TestCase):
    def test_summary_counts(self):
        s = dp.summarise_dataset(DF)
        self.assertEqual(s["rows"], len(DF))
        self.assertEqual(s["fraud"], 492)
        self.assertEqual(s["legitimate"], 8000)
        self.assertAlmostEqual(s["fraud_percent"], 100 * 492 / len(DF), places=3)

    def test_summary_without_target_column(self):
        s = dp.summarise_dataset(DF.drop(columns=["Class"]))
        self.assertFalse(s["has_target"])
        self.assertNotIn("fraud", s)

    def test_column_info(self):
        info = dp.column_info(DF)
        self.assertEqual(len(info), 31)
        self.assertEqual(int(info["missing"].sum()), 0)


class TestEdaCalculations(unittest.TestCase):
    def test_histograms_are_shares_that_sum_to_one(self):
        for hist in (dp.amount_histogram(DF), dp.time_histogram(DF)):
            for share in hist["share"].values():
                self.assertAlmostEqual(float(np.sum(share)), 1.0, places=6)
            self.assertEqual(len(hist["edges"]), len(next(iter(hist["share"].values()))) + 1)

    def test_fraud_rate_by_time_adds_up(self):
        rate = dp.fraud_rate_by_time(DF)
        self.assertEqual(int(rate["transactions"].sum()), len(DF))
        self.assertEqual(int(rate["fraud"].sum()), 492)

    def test_correlation_and_top_features(self):
        corr = dp.correlation_matrix(DF)
        self.assertEqual(corr.shape, (31, 31))
        top = dp.top_class_correlations(corr, 4)
        self.assertEqual(len(top), 4)
        self.assertTrue((top.abs().diff().dropna() <= 1e-12).all())  # sorted by strength

    def test_boxplot_sample_keeps_all_fraud(self):
        sample = dp.boxplot_sample(DF, n_legit=500)
        self.assertEqual(int((sample["class_name"] == dp.FRAUD).sum()), 492)
        self.assertEqual(int((sample["class_name"] == dp.LEGIT).sum()), 500)

    def test_insights_use_real_numbers(self):
        notes = dp.eda_insights(DF)
        self.assertGreaterEqual(len(notes), 3)
        self.assertIn("492", notes[0])

    def test_insights_without_both_classes(self):
        notes = dp.eda_insights(DF[DF.Class == 0])
        self.assertEqual(len(notes), 1)


if __name__ == "__main__":
    unittest.main()
