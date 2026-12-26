"""Builds every dashboard chart from REAL data and checks the figures.

- If Plotly is installed, the figures are real: Plotly itself rejects any invalid property while they
  are built, and every figure must also serialise to JSON (which is what Streamlit sends to the browser).
- If Plotly is not installed (for example in a sandbox), a recording stand-in checks the data going into
  each chart: matching array lengths, matching shapes, no NaN, valid colours.
"""
import importlib.util
import json
import re
import sys
import types
import unittest

import numpy as np
import pandas as pd

from src import config, predict, preprocessing

HAS_PLOTLY = importlib.util.find_spec("plotly") is not None
HAS_MODEL = config.MODEL_PATH.exists() and (config.REPORTS_DIR / "evaluation_results.json").exists()
COLOR = re.compile(r"^(#[0-9A-Fa-f]{6}|rgba?\([^)]*\))$")
viz = dp = None
_installed = False


class Trace(dict):
    def __init__(self, kind, **kw):
        super().__init__(kw)
        self.kind = kind


class FakeFigure:
    def __init__(self, data=None):
        self.data = [] if data is None else [data]
        self.layout = {}

    def add_trace(self, trace, **kw):
        self.data.append(trace)

    def update_layout(self, **kw):
        self.layout.update(kw)

    update_xaxes = update_yaxes = add_vline = lambda self, **kw: self


def _install_stub():
    go = types.SimpleNamespace(Figure=FakeFigure, **{n: (lambda n=n, **kw: Trace(n, **kw))
                                                       for n in ("Bar", "Scatter", "Heatmap", "Box", "Histogram")})
    sub = types.SimpleNamespace(make_subplots=lambda **kw: FakeFigure())
    plotly = types.ModuleType("plotly")
    plotly.graph_objects, plotly.subplots = go, sub
    sys.modules.update({"plotly": plotly, "plotly.graph_objects": go, "plotly.subplots": sub})


def setUpModule():
    global viz, dp, _installed
    if not HAS_PLOTLY:
        _install_stub()
        _installed = True
    _forget_app_modules("visualization")
    viz = importlib.import_module("app.visualization")
    dp = importlib.import_module("app.data_processing")


def _forget_app_modules(*names):
    """Drop modules from sys.modules AND from the `app` package object, otherwise
    `from app import x` would silently hand back the stale copy."""
    for name in names:
        sys.modules.pop(f"app.{name}", None)
        pkg = sys.modules.get("app")
        if pkg is not None and hasattr(pkg, name):
            delattr(pkg, name)


def tearDownModule():
    if _installed:
        for name in ("plotly", "plotly.graph_objects", "plotly.subplots"):
            sys.modules.pop(name, None)
        _forget_app_modules("visualization")


def _colors_in(obj):
    """Every colour-like string stored under a key that ends with 'color'."""
    found = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            if str(k).endswith("color") and isinstance(v, str):
                found.append(v)
            elif str(k).endswith("color") and isinstance(v, (list, tuple, np.ndarray)):
                found.extend(c for c in v if isinstance(c, str))
            else:
                found.extend(_colors_in(v))
    return found


class TestFiguresFromRealData(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        raw = preprocessing.load_data()
        cls.df = pd.concat([raw[raw.Class == 1], raw[raw.Class == 0].head(5000)]).reset_index(drop=True)
        cls.figs = {}
        f = cls.figs
        f["class_balance"] = viz.class_balance_figure(dp.class_counts(cls.df))
        f["amount_hist"] = viz.amount_distribution_figure(dp.amount_histogram(cls.df))
        f["time_hist"] = viz.time_distribution_figure(dp.time_histogram(cls.df))
        f["fraud_rate"] = viz.fraud_rate_time_figure(dp.fraud_rate_by_time(cls.df))
        sample = dp.boxplot_sample(cls.df, n_legit=800)
        f["amount_box"] = viz.amount_box_figure(sample)
        f["feature_box"] = viz.feature_boxplots_figure(sample, ["V14", "V17", "V12"])
        f["corr"] = viz.correlation_heatmap_figure(dp.correlation_matrix(cls.df))
        if HAS_MODEL:
            art = predict.load_artifacts()
            _, results = predict.predict_upload(cls.df.head(400), art)
            f["prob_hist"] = viz.probability_histogram_figure(results, art["threshold"])
            with open(config.REPORTS_DIR / "evaluation_results.json") as fh:
                ev = json.load(fh)
            table = pd.DataFrame([{"model": n, **r} for n, r in ev["results"].items()])
            r = ev["results"][ev["selected_model"]]
            f["confusion"] = viz.confusion_matrix_figure(r["tn"], r["fp"], r["fn"], r["tp"], "t")
            for m, lab in (("precision", "Precision"), ("recall", "Recall"), ("f1", "F1"), ("pr_auc", "PR-AUC")):
                f["bars_" + m] = viz.metric_bars_figure(table, m, lab)
            f["pr_curves"] = viz.pr_curves_figure(ev["pr_curves"], table)
            f["scorecard"] = viz.scorecard_figure({"Precision": r["precision"], "Recall": r["recall"], "F1": r["f1"]})
            f["strategies"] = viz.strategy_comparison_figure(pd.DataFrame(ev["cv_results"]))

    def test_every_chart_was_built(self):
        expected = 7 + (9 if HAS_MODEL else 0)  # 7 data charts + 9 model charts
        self.assertEqual(len(self.figs), expected)
        for name, fig in self.figs.items():
            self.assertGreater(len(fig.data), 0, name)

    @unittest.skipUnless(HAS_PLOTLY, "needs real Plotly")
    def test_figures_serialise_to_json_like_streamlit_sends_them(self):
        for name, fig in self.figs.items():
            with self.subTest(chart=name):
                self.assertGreater(len(json.loads(fig.to_json())["data"]), 0)

    @unittest.skipIf(HAS_PLOTLY, "real Plotly validates the figures itself")
    def test_array_lengths_shapes_and_values_are_consistent(self):
        for name, fig in self.figs.items():
            for t in fig.data:
                with self.subTest(chart=name, trace=t.kind):
                    if t.kind in ("Bar", "Scatter") and "x" in t and "y" in t:
                        self.assertEqual(len(list(t["x"])), len(list(t["y"])))
                        for key in ("x", "y"):
                            arr = np.asarray(list(t[key]))
                            if arr.dtype.kind in "fi":
                                self.assertFalse(np.isnan(arr.astype(float)).any(), f"NaN in {key}")
                        color = t.get("marker", {}).get("color")
                        if isinstance(color, list):
                            self.assertEqual(len(color), len(list(t["x"])))
                        for key in ("text", "customdata"):
                            if key in t:
                                self.assertEqual(len(t[key]), len(list(t["x"])))
                    if t.kind == "Heatmap":
                        z = np.asarray(t["z"])
                        self.assertEqual(z.shape, (len(list(t["y"])), len(list(t["x"]))))
                        self.assertFalse(np.isnan(z.astype(float)).any())
                        if "text" in t:
                            self.assertEqual(np.asarray(t["text"]).shape, z.shape)

    @unittest.skipIf(HAS_PLOTLY, "real Plotly validates colours itself")
    def test_all_colours_are_valid(self):
        for name, fig in self.figs.items():
            for t in fig.data:
                for c in _colors_in(dict(t)):
                    self.assertRegex(c, COLOR, f"{name}: bad colour {c!r}")

    @unittest.skipIf(HAS_PLOTLY, "stub-only check")
    def test_correlation_heatmap_is_square_with_every_feature(self):
        z = np.asarray(self.figs["corr"].data[0]["z"])
        self.assertEqual(z.shape, (31, 31))
        self.assertTrue(np.allclose(np.diag(z), 1.0))

    @unittest.skipUnless(HAS_MODEL, "needs model files")
    @unittest.skipIf(HAS_PLOTLY, "stub-only check")
    def test_confusion_matrix_cells_use_the_real_counts(self):
        with open(config.REPORTS_DIR / "evaluation_results.json") as fh:
            ev = json.load(fh)
        r = ev["results"][ev["selected_model"]]
        text = np.asarray(self.figs["confusion"].data[0]["text"]).ravel()
        for count, cell in zip((r["tn"], r["fp"], r["fn"], r["tp"]), text):
            self.assertIn(f"{count:,}", cell)

    @unittest.skipUnless(HAS_MODEL, "needs model files")
    @unittest.skipIf(HAS_PLOTLY, "stub-only check")
    def test_probability_histogram_colours_follow_the_threshold(self):
        bar = self.figs["prob_hist"].data[0]
        threshold = predict.load_artifacts()["threshold"]
        for x, colour in zip(bar["x"], bar["marker"]["color"]):
            self.assertEqual(colour == viz.RED, x >= threshold)


if __name__ == "__main__":
    unittest.main()
