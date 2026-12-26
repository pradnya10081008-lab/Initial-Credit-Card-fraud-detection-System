"""Dashboard tests.

1. FakeStreamlitSmokeTest - runs every page function against a tiny fake of Streamlit
   (used only when the real packages are not installed). It checks that the page code
   runs end to end with real data and real model files, that buttons trigger real
   predictions and that the report bytes are a valid CSV. It does NOT draw anything.
2. RealStreamlitTest - uses Streamlit's own AppTest runner when streamlit is installed.
"""
import importlib.util
import io
import runpy
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

import pandas as pd

from src import config

ROOT = Path(__file__).resolve().parents[1]
HAS_STREAMLIT = importlib.util.find_spec("streamlit") is not None
HAS_MODEL = config.MODEL_PATH.exists() and (config.REPORTS_DIR / "evaluation_results.json").exists()


class _Upload(io.BytesIO):
    def __init__(self, data, name):
        super().__init__(data)
        self.name, self.size = name, len(data)


class _Slot:
    """What st.empty() returns: records the HTML the page writes into it."""

    def __init__(self, sink):
        self.sink = sink

    def markdown(self, html, **kw):
        self.sink.append(html)


class FakeStreamlit(types.ModuleType):
    """Just enough of the Streamlit API for our pages. Records what the pages do."""

    def __init__(self):
        super().__init__("streamlit")
        self.session_state = {}
        self.buttons, self.uploads, self.radio_choice = {}, {}, None
        self.errors, self.warnings, self.downloads, self.charts, self.tables = [], [], [], [], []
        self.sidebar = mock.MagicMock()
        self.column_config = mock.MagicMock()
        self.slot_html = []
        for name in ("markdown", "title", "caption", "subheader", "success", "info", "code", "write",
                     "set_page_config", "rerun", "dataframe"):
            setattr(self, name, mock.MagicMock())

    def cache_data(self, *a, **k):
        return a[0] if a and callable(a[0]) else (lambda f: f)

    cache_resource = cache_data

    def error(self, msg, *a, **k):
        self.errors.append(str(msg))

    def warning(self, msg, *a, **k):
        self.warnings.append(str(msg))

    def columns(self, spec, **k):
        return [mock.MagicMock() for _ in range(spec if isinstance(spec, int) else len(spec))]

    def empty(self):
        return _Slot(self.slot_html)

    def tabs(self, labels):
        return [mock.MagicMock() for _ in labels]

    def expander(self, *a, **k):
        return mock.MagicMock()

    spinner = expander

    def button(self, label, **k):
        return self.buttons.get(label, False)

    def download_button(self, label, data, file_name=None, mime=None, **k):
        self.downloads.append((label, data, file_name))
        return False

    def file_uploader(self, label, **k):
        return self.uploads.get(k.get("key"))

    def multiselect(self, label, options, default=None, **k):
        return list(default or [])

    def selectbox(self, label, options, index=0, **k):
        return list(options)[index]

    def radio(self, label, options, **k):
        return self.radio_choice or list(options)[0]

    def number_input(self, label, key=None, **k):
        return self.session_state.get(key, 0.0)

    def plotly_chart(self, fig, **k):
        self.charts.append(fig)


def _install_fakes():
    fake_st = FakeStreamlit()
    go, subplots = mock.MagicMock(), mock.MagicMock()
    plotly = types.ModuleType("plotly")
    plotly.graph_objects, plotly.subplots = go, subplots
    mods = {"streamlit": fake_st, "plotly": plotly, "plotly.graph_objects": go, "plotly.subplots": subplots}
    _forget_app_modules("dashboard", "visualization", "main")
    sys.modules.update(mods)
    return fake_st


def _forget_app_modules(*names):
    """Drop modules from sys.modules AND from the `app` package object, otherwise
    `from app import x` would silently hand back a stale copy bound to an old fake."""
    for name in names:
        sys.modules.pop(f"app.{name}", None)
        pkg = sys.modules.get("app")
        if pkg is not None and hasattr(pkg, name):
            delattr(pkg, name)


@unittest.skipIf(HAS_STREAMLIT, "real Streamlit is installed; see RealStreamlitTest")
@unittest.skipUnless(HAS_MODEL, "trained model files are missing; train the model first")
class FakeStreamlitSmokeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.real_pred = sys.modules.get("app.prediction")
        cls.st = _install_fakes()
        import importlib
        cls.dashboard = importlib.import_module("app.dashboard")
        raw = pd.read_csv(config.DATA_PATH)
        cls.sample = pd.concat([raw[raw.Class == 1].head(40), raw[raw.Class == 0].head(160)])
        cls.dashboard.bundled_dataset = lambda: raw  # reuse the one load of the real file

    @classmethod
    def tearDownClass(cls):
        for k in ("streamlit", "plotly", "plotly.graph_objects", "plotly.subplots"):
            sys.modules.pop(k, None)
        _forget_app_modules("dashboard", "visualization", "main")

    def setUp(self):
        self.st.session_state.clear()
        self.st.buttons.clear(), self.st.uploads.clear()
        self.st.errors.clear(), self.st.warnings.clear(), self.st.downloads.clear(), self.st.charts.clear()
        self.st.slot_html.clear()
        self.st.radio_choice = None

    def test_every_static_page_renders(self):
        for fn in (self.dashboard.render_home, self.dashboard.render_dataset_explorer, self.dashboard.render_eda,
                   self.dashboard.render_model_performance, self.dashboard.render_about):
            with self.subTest(page=fn.__name__):
                fn()
        self.assertEqual(self.st.errors, [])
        self.assertGreater(len(self.st.charts), 10)

    def test_single_prediction_button_runs_real_model(self):
        self.st.buttons["Check transaction"] = True
        self.dashboard.render_fraud_detection()
        result = self.st.session_state["single_result"]
        self.assertIn(result["status"], ("Legitimate transaction", "Potentially fraudulent transaction"))
        self.assertTrue(0 <= result["fraud_probability"] <= 1)

    def test_load_real_fraud_example_fills_all_inputs(self):
        self.dashboard._load_example(1)
        for col in config.FEATURE_COLUMNS:
            self.assertIn(f"in_{col}", self.st.session_state)
        self.assertNotEqual(self.st.session_state["in_V14"], 0.0)

    def test_batch_prediction_and_report_download(self):
        csv = self.sample.to_csv(index=False).encode()
        self.st.uploads["batch_upload"] = _Upload(csv, "batch.csv")
        self.st.buttons["Predict"] = True
        self.dashboard.render_fraud_detection()
        results, name = self.st.session_state["batch_results"]
        self.assertEqual(len(results), 200)
        report = [d for d in self.st.downloads if d[2] == "fraud_predictions.csv"]
        self.assertEqual(len(report), 1)
        back = pd.read_csv(io.BytesIO(report[0][1]))
        self.assertEqual(len(back), 200)
        self.assertEqual(list(back.columns[:4]), ["row_number", "predicted_class", "fraud_probability", "status"])
        self.assertEqual(self.st.errors, [])

    def test_uploaded_file_is_parsed_only_once_across_reruns(self):
        self.st.uploads["batch_upload"] = _Upload(self.sample.to_csv(index=False).encode(), "once.csv")
        with mock.patch.object(self.dashboard.dp, "read_uploaded_csv",
                               wraps=self.dashboard.dp.read_uploaded_csv) as reader:
            for _ in range(3):  # Streamlit re-runs the page on every click
                self.dashboard.render_fraud_detection()
        self.assertEqual(reader.call_count, 1)

    def test_results_of_a_previous_file_are_never_shown_for_a_new_file(self):
        self.st.uploads["batch_upload"] = _Upload(self.sample.to_csv(index=False).encode(), "first.csv")
        self.st.buttons["Predict"] = True
        self.dashboard.render_fraud_detection()
        self.assertIn("batch_results", self.st.session_state)
        # a different file arrives and Predict is not pressed
        self.st.buttons.clear()
        self.st.uploads["batch_upload"] = _Upload(self.sample.head(50).to_csv(index=False).encode(), "second.csv")
        self.dashboard.render_fraud_detection()
        self.assertNotIn("batch_results", self.st.session_state)

    def test_removing_the_file_clears_results(self):
        self.st.uploads["batch_upload"] = _Upload(self.sample.to_csv(index=False).encode(), "gone.csv")
        self.st.buttons["Predict"] = True
        self.dashboard.render_fraud_detection()
        self.st.buttons.clear()
        self.st.uploads.clear()
        self.dashboard.render_fraud_detection()
        self.assertNotIn("batch_results", self.st.session_state)
        self.assertNotIn("batch_cache", self.st.session_state)

    def test_semicolon_csv_can_be_predicted(self):
        data = self.sample.drop(columns=["Class"]).to_csv(index=False, sep=";").encode()
        self.st.uploads["batch_upload"] = _Upload(data, "semi.csv")
        self.st.buttons["Predict"] = True
        self.dashboard.render_fraud_detection()
        self.assertEqual(len(self.st.session_state["batch_results"][0]), 200)

    def _active_step(self):
        """(number of the active/failed step, how many steps are done) from the last tracker drawn."""
        html = self.st.slot_html[-1]
        done = html.count("step step-done")
        active = html.count("step step-active") + html.count("step step-failed")
        return done, active, "step-failed" in html

    def test_step_tracker_follows_the_real_state_of_the_batch_tab(self):
        self.dashboard.render_fraud_detection()                       # nothing uploaded yet
        self.assertEqual(self._active_step(), (0, 1, False))
        self.st.uploads["batch_upload"] = _Upload(self.sample.drop(columns=["V3"]).to_csv(index=False).encode(), "bad.csv")
        self.dashboard.render_fraud_detection()                       # invalid file
        self.assertEqual(self._active_step(), (1, 1, True))
        self.setUp()
        self.st.uploads["batch_upload"] = _Upload(self.sample.to_csv(index=False).encode(), "ok.csv")
        self.dashboard.render_fraud_detection()                       # valid, not yet predicted
        self.assertEqual(self._active_step(), (2, 1, False))
        self.st.buttons["Predict"] = True
        self.dashboard.render_fraud_detection()                       # predicted
        self.assertEqual(self._active_step(), (3, 1, False))

    def test_go_to_buttons_change_the_navigation_state(self):
        self.dashboard._go("Model Performance")
        self.assertEqual(self.st.session_state["nav"], "Model Performance")

    def test_status_pills_report_real_state(self):
        pills = dict((text.split(":")[0], tone) for text, tone in self.dashboard.status_pills())
        self.assertEqual(pills["Model ready"], "good")
        self.assertEqual(pills["Dataset loaded"], "info")

    def test_invalid_uploads_show_errors_and_do_not_crash(self):
        cases = {
            "missing columns": self.sample.drop(columns=["V3", "Amount"]).to_csv(index=False).encode(),
            "text value": self.sample.astype(object).assign(V1="oops").to_csv(index=False).encode(),
            "empty file": b"",
            "binary garbage": bytes(range(128, 256)) * 10,
        }
        for label, data in cases.items():
            with self.subTest(case=label):
                self.setUp()
                self.st.uploads["batch_upload"] = _Upload(data, "bad.csv")
                self.st.buttons["Predict"] = True
                self.dashboard.render_fraud_detection()
                self.assertTrue(self.st.errors, f"no error shown for {label}")
                self.assertNotIn("batch_results", self.st.session_state)

    def test_explorer_accepts_valid_and_rejects_invalid_upload(self):
        self.st.uploads["explorer_upload"] = _Upload(b"", "empty.csv")
        self.dashboard.render_dataset_explorer()
        self.assertTrue(any("Could not use this file" in e for e in self.st.errors))
        self.setUp()
        self.st.uploads["explorer_upload"] = _Upload(self.sample.to_csv(index=False).encode(), "mine.csv")
        self.dashboard.render_dataset_explorer()
        self.assertEqual(len(self.st.session_state["uploaded_df"]), 200)

    def test_sidebar_navigation_reaches_every_page(self):
        pages = ["Home", "Dataset Explorer", "Exploratory Data Analysis", "Fraud Detection",
                 "Model Performance", "About Project"]
        for page in pages:
            with self.subTest(page=page):
                self.setUp()
                self.st.radio_choice = page
                sys.modules.pop("app.main", None)
                runpy.run_path(str(ROOT / "app" / "main.py"), run_name="app_main_test")
                self.assertFalse([e for e in self.st.errors if "Something went wrong" in e], self.st.errors)


@unittest.skipUnless(HAS_STREAMLIT and HAS_MODEL, "needs streamlit and trained model files")
class RealStreamlitTest(unittest.TestCase):
    def test_all_pages_load_without_exceptions(self):
        from streamlit.testing.v1 import AppTest
        at = AppTest.from_file(str(ROOT / "app" / "main.py"), default_timeout=120).run()
        self.assertFalse(at.exception)
        for page in at.sidebar.radio[0].options:
            at.sidebar.radio[0].set_value(page).run()
            self.assertFalse(at.exception, f"exception on page {page}")


if __name__ == "__main__":
    unittest.main()
