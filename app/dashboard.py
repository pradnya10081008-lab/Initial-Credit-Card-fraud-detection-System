"""All dashboard pages. Each render_* function draws one page."""
import logging
import hashlib

import pandas as pd
import streamlit as st

from app import components as C
from app import data_processing as dp
from app import data_source as ds
from app import prediction as pred
from app import visualization as viz
from app.theme import CSS
from src import config

log = logging.getLogger("app.dashboard")
PLOT_CONFIG = {"displayModeBar": False, "displaylogo": False}
APP_NAME = "Fraud Detection System"


# ----------------------------------------------------------------------------------
# Look and feel helpers
# ----------------------------------------------------------------------------------
def inject_css():
    compact = "\n".join(line for line in CSS.splitlines() if line.strip())  # no blank lines inside <style>
    st.markdown(f"<style>{compact}</style>", unsafe_allow_html=True)


def status_pills():
    """Live status shown at the top of every page. Everything here is read from real files."""
    pills = []
    artifacts, _ = pred.artifacts_or_error()
    if artifacts:
        pills.append((f"Model ready: {artifacts['metadata']['model_name']}", "good"))
    else:
        pills.append(("Model not trained", "warn"))
    pills.append(ds.live_status())
    return pills


def page_header(title, subtitle, crumb=APP_NAME):
    st.markdown(C.header_html(crumb, title, subtitle, status_pills()), unsafe_allow_html=True)


def section(title, caption=None):
    st.markdown(C.section_html(title, caption), unsafe_allow_html=True)


def kpi_strip(items):
    """items: (label, value, note, tone) or (label, value, note, tone, bar_share). Tone is
    '', 'good', 'fraud', 'warn' or 'info'."""
    st.markdown(C.kpi_cards_html(items), unsafe_allow_html=True)


def callout(text_html, tone="info"):
    st.markdown(C.callout_html(text_html, tone), unsafe_allow_html=True)


def show_chart(fig):
    """Works across Streamlit versions (the width argument was renamed)."""
    try:  # newer Streamlit: width="stretch" (use_container_width is deprecated and prints warnings)
        st.plotly_chart(fig, width="stretch", theme=None, config=PLOT_CONFIG)
    except (TypeError, ValueError):  # older Streamlit
        st.plotly_chart(fig, use_container_width=True, theme=None, config=PLOT_CONFIG)


def progress_column(label):
    """A 0-1 value drawn as a bar inside a table (None on very old Streamlit versions)."""
    cc = getattr(st, "column_config", None)
    return cc.ProgressColumn(label, min_value=0.0, max_value=1.0, format="%.3f") if cc else None


def show_table(df, height=None, column_config=None):
    kwargs = {"hide_index": True}
    if height:
        kwargs["height"] = height
    if column_config:
        kwargs["column_config"] = {k: v for k, v in column_config.items() if v is not None}
    try:  # newer Streamlit: width="stretch" (use_container_width is deprecated and prints warnings)
        st.dataframe(df, width="stretch", **kwargs)
    except (TypeError, ValueError):  # older Streamlit
        st.dataframe(df, use_container_width=True, **kwargs)


def pct(x, digits=1):
    return f"{100 * x:.{digits}f}%"


def _go(page):
    """Button callback: jump to another page through the sidebar navigation state."""
    st.session_state["nav"] = page


# ----------------------------------------------------------------------------------
# Cached data access (so charts do not recompute on every click)
# ----------------------------------------------------------------------------------
@st.cache_data(show_spinner=False)
def cached_summary(df):
    return dp.summarise_dataset(df)


@st.cache_data(show_spinner=False)
def cached_column_info(df):
    return dp.column_info(df)


@st.cache_data(show_spinner="Calculating correlations...")
def cached_correlation(df):
    return dp.correlation_matrix(df)


@st.cache_data(show_spinner=False)
def cached_boxplot_sample(df):
    return dp.boxplot_sample(df)


@st.cache_data(show_spinner=False)
def cached_insights(df):
    return dp.eda_insights(df)


@st.cache_data(ttl=30, show_spinner="Loading live transactions...")
def _live_frame(hours):
    repo, why = ds.repository()
    if repo is None:
        return None, why
    try:
        return repo.analysis_frame(hours=hours), None
    except Exception as exc:
        log.warning("live frame query failed", extra={"event": "live_frame_failed", "error": type(exc).__name__})
        return None, "unavailable"


def live_dataset(hours=24):
    """Recent live transactions in the shape the analysis code expects (Time, V1..V28, Amount, Class).

    Class = the confirmed outcome when one has been fed back, otherwise the model's own decision. Returns
    (DataFrame, meta) or (None, reason)."""
    df, why = _live_frame(hours)
    if df is None or df.empty:
        return None, why or "empty"
    confirmed = int((df["label_source"] == "confirmed").sum())
    meta = {"confirmed": confirmed,
            "caption": f"Live data from the last {hours} hours: {len(df):,} transactions "
                       f"({confirmed:,} with a confirmed outcome, {len(df) - confirmed:,} labelled by the model's decision)."}
    return df.drop(columns=["label_source"]), meta


CLASS_BASIS_NOTE = ("<b>Class</b> means the confirmed outcome when one has been fed back, otherwise the model's decision. "
                    "Until outcomes are fed back, these views describe what the model flags, not proven fraud.")


def no_live_data_message(reason):
    texts = {
        "not_configured": "The database is not configured. Set the DB_HOST, DB_NAME, DB_USER and DB_PASSWORD settings "
                          "(see docs/RUNBOOK.md), then reload.",
        "unavailable": "The database is not reachable right now. The ingestion pipeline keeps running; this page "
                       "will work again as soon as the connection is back.",
        "empty": "No transactions have arrived yet. Check that a source is connected and the ingestion job is running "
                 "(see docs/RUNBOOK.md).",
    }
    st.warning(texts.get(reason, texts["unavailable"]))


def require_model_files():
    """Returns the loaded artifacts, or shows a notice and returns None."""
    artifacts, error = pred.artifacts_or_error()
    if artifacts is None:
        st.error("The trained model is not available yet.")
        st.code(error)
        return None
    return artifacts


# ----------------------------------------------------------------------------------
# Page 1 - Home
# ----------------------------------------------------------------------------------
def render_home():
    page_header("Intelligent Credit Card Fraud Detection System",
                "A machine learning prototype that learns from past card transactions which ones look "
                "fraudulent. Built for learning and demonstration; it is not a banking or "
                "payment-processing system.", crumb="Overview")

    overview = dp.read_json(config.REPORTS_DIR / "dataset_overview.json")
    raw = overview["raw"] if overview else None
    section("Dataset at a glance", "The original transaction data the model learns from.")
    if raw:
        kpi_strip([
            ("Total transactions", f"{raw['rows']:,}", "in the original dataset", "info"),
            ("Legitimate", f"{raw['legitimate']:,}", "Class 0", "good"),
            ("Fraudulent", f"{raw['fraud']:,}", "Class 1", "fraud"),
            ("Fraud share", f"{raw['fraud_percent']:.3f}%", "highly imbalanced", "fraud"),
        ])
    else:
        callout("Training-data statistics are not available (<code>reports/dataset_overview.json</code> is missing).", "warn")

    artifacts, error = pred.artifacts_or_error()
    if artifacts is None:
        callout("The model has not been trained yet. Run <code>python -m src.train_model</code> and then "
                "<code>python -m src.evaluate_model</code>; this page will then show the results.", "warn")
        return
    meta = artifacts["metadata"]
    m = meta["test_metrics"]
    section("Selected model", "Chosen by cross-validation on the training data; figures below are from the "
                              "held-out test set.")
    kpi_strip([
        ("Algorithm", meta["model_name"], f"imbalance handling: {meta['imbalance_strategy'].replace('_', ' ')}", "good"),
        ("Recall", pct(m["recall"]), f"{m['tp']} of {m['tp'] + m['fn']} fraud cases caught", "", m["recall"]),
        ("Precision", pct(m["precision"]), f"{m['tp']} of {m['tp'] + m['fp']} alerts were fraud", "", m["precision"]),
        ("F1-score", f"{m['f1']:.3f}", "balance of the two", "", m["f1"]),
        ("PR-AUC", f"{m['pr_auc']:.3f}", "ranking quality for rare fraud", "", m["pr_auc"]),
    ])

    left, right = st.columns([3, 2], gap="large")
    with left:
        show_chart(viz.scorecard_figure({"Precision": m["precision"], "Recall": m["recall"], "F1-score": m["f1"],
                                         "PR-AUC": m["pr_auc"], "ROC-AUC": m["roc_auc"]}))
    with right:
        callout(f'These figures come from <b>{meta["training_data"]["test"]["rows"]:,}</b> test transactions the '
                f'model never saw while training. A transaction is flagged when its estimated fraud probability is '
                f'at least <b>{meta["decision_threshold"]:.2f}</b>.')
        st.markdown("**Go to**")
        st.button("Check a transaction", key="go_detect", on_click=_go, args=("Fraud Detection",))
        st.button("Explore the live data", key="go_eda", on_click=_go, args=("Exploratory Data Analysis",))
        st.button("Compare all models", key="go_perf", on_click=_go, args=("Model Performance",))

    section("How it works")
    st.markdown(C.info_cards_html([
        ("1. Prepare", "Duplicates are removed, the data is split into training and test sets, and amounts are scaled "
                       "using the training data only."),
        ("2. Compare", "Four algorithms are trained and compared with cross-validation, with and without ways of "
                       "handling the rarity of fraud."),
        ("3. Tune", "A decision threshold balances catching fraud against raising false alarms."),
        ("4. Score", "The saved model scores every incoming transaction from your connected Google sources, stores the result and raises an alert."),
    ]), unsafe_allow_html=True)


# ----------------------------------------------------------------------------------
# Page 2 - Dataset Explorer
# ----------------------------------------------------------------------------------
def render_live_data():
    page_header("Live Data", "Transactions arriving from your connected Google sources, scored by the trained model.",
                crumb="Data")
    repo, why = ds.repository()
    if repo is None:
        no_live_data_message(why)
        return
    section("Data source", "Google Sheets, BigQuery, Cloud Storage and Pub/Sub feed the database; this page reads from it. "
                           "There is no file upload.")
    df, meta = live_dataset()
    summary = None
    if df is None:
        no_live_data_message(meta)
    else:
        st.caption(meta["caption"])
        summary = cached_summary(df)
        kpi_strip([("Rows", f"{summary['rows']:,}", "transactions in the window", "info"),
                   ("Columns", f"{summary['columns']}", "features and class", "info"),
                   ("Missing values", f"{summary['missing_total']:,}", "cells without a value",
                    "fraud" if summary["missing_total"] else "good"),
                   ("Duplicate rows", f"{summary['duplicates']:,}", "identical feature rows",
                    "fraud" if summary["duplicates"] else "good")])

    tab_latest, tab_schema, tab_quality, tab_class, tab_health = st.tabs(
        ["Latest transactions", "Schema", "Data quality", "Class distribution", "Pipeline health"])

    with tab_latest:
        section("Latest 100 transactions", "Newest first. Times are UTC.")
        try:
            show_table(repo.recent_transactions(100), height=420)
        except Exception as exc:
            log.warning("recent transactions failed", extra={"event": "recent_failed", "error": type(exc).__name__})
            st.warning("The latest transactions could not be loaded.")

    with tab_schema:
        section("Columns", "Data type, completeness and distinct values for every column.")
        if df is None:
            st.info("No live transactions in the window yet.")
        else:
            show_table(cached_column_info(df), height=520)

    with tab_quality:
        section("Missing values and duplicates")
        if df is None:
            st.info("No live transactions in the window yet.")
        else:
            miss = df.isna().sum()
            miss = miss[miss > 0]
            if miss.empty:
                st.success("No missing values in any column.")
            else:
                show_table(miss.rename("missing").reset_index().rename(columns={"index": "column"}))
            if summary["duplicates"]:
                st.warning(f"{summary['duplicates']:,} rows have identical feature values "
                           f"({100 * summary['duplicates'] / summary['rows']:.2f}% of rows). The pipeline already drops "
                           "repeated transaction ids; identical values with different ids can be genuine repeat purchases.")
            else:
                st.success("No rows with identical feature values.")

    with tab_class:
        section("Fraud distribution")
        if df is None:
            st.info("No live transactions in the window yet.")
        else:
            callout(CLASS_BASIS_NOTE)
            kpi_strip([("Legitimate", f"{summary['legitimate']:,}", "Class 0", "good"),
                       ("Fraudulent", f"{summary['fraud']:,}", "Class 1", "fraud"),
                       ("Fraud share", f"{summary['fraud_percent']:.3f}%", "of rows in the window", "fraud")])
            show_chart(viz.class_balance_figure(dp.class_counts(df)))

    with tab_health:
        section("Ingestion sources", "Last successful read and last error of every connected source.")
        try:
            show_table(repo.source_health(), height=240)
            section("Rejected rows, last 24 hours", "Rows that failed validation, by reason. A sudden rise means a producer "
                                                    "changed its format.")
            rejects = repo.rejects_summary(24)
            if rejects.empty:
                st.success("No rejected rows in the last 24 hours.")
            else:
                show_table(rejects, height=240)
        except Exception as exc:
            log.warning("health query failed", extra={"event": "health_failed", "error": type(exc).__name__})
            st.warning("Pipeline health could not be loaded.")


# ----------------------------------------------------------------------------------
# Page 3 - EDA
# ----------------------------------------------------------------------------------
def render_eda():
    page_header("Exploratory Data Analysis", "How do fraudulent transactions differ from legitimate ones?",
                crumb="Analysis")
    df, meta = live_dataset()
    if df is None:
        no_live_data_message(meta)
        return
    needed = {config.TARGET, "Time", "Amount"}
    if not needed <= set(df.columns):
        st.error(f"This analysis needs the columns {sorted(needed)}. "
                 f"Missing: {sorted(needed - set(df.columns))}.")
        return
    st.caption(meta["caption"])
    callout(CLASS_BASIS_NOTE)

    section("Key observations", "Every figure below is calculated from the live data shown.")
    st.markdown(C.insight_cards_html(cached_insights(df)), unsafe_allow_html=True)

    tab_class, tab_amount, tab_time, tab_corr, tab_box = st.tabs(
        ["Class balance", "Amount", "Time", "Correlations", "Feature box plots"])

    with tab_class:
        section("Fraud versus legitimate transactions")
        show_chart(viz.class_balance_figure(dp.class_counts(df)))

    with tab_amount:
        section("Transaction amount", "Amounts are very skewed, so they are shown on a log scale.")
        left, right = st.columns(2, gap="medium")
        with left:
            show_chart(viz.amount_distribution_figure(dp.amount_histogram(df)))
        with right:
            show_chart(viz.amount_box_figure(cached_boxplot_sample(df)))
        show_table(dp.amount_stats(df))

    with tab_time:
        section("Time", "Time is the number of seconds since the first transaction in the dataset, not clock time.")
        left, right = st.columns(2, gap="medium")
        with left:
            show_chart(viz.time_distribution_figure(dp.time_histogram(df)))
        with right:
            show_chart(viz.fraud_rate_time_figure(dp.fraud_rate_by_time(df)))

    corr = cached_correlation(df)
    with tab_corr:
        section("Correlation heatmap", "V1 to V28 are anonymised PCA components, so their names carry no "
                                       "business meaning.")
        show_chart(viz.correlation_heatmap_figure(corr))

    with tab_box:
        section("Box plots")
        top = list(dp.top_class_correlations(corr, 4).index)
        options = [c for c in config.FEATURE_COLUMNS if c in df.columns]
        chosen = st.multiselect("Features to compare (default: most correlated with fraud)", options,
                                default=top, max_selections=6)
        if chosen:
            show_chart(viz.feature_boxplots_figure(cached_boxplot_sample(df), chosen))
        else:
            st.info("Pick at least one feature to draw its box plot.")


# ----------------------------------------------------------------------------------
# Page 4 - Fraud Detection
# ----------------------------------------------------------------------------------
def _load_example(flagged):
    repo, _ = ds.repository()
    values = None
    if repo is not None:
        try:
            values = repo.example_features(bool(flagged))
        except Exception as exc:
            log.warning("example query failed", extra={"event": "example_failed", "error": type(exc).__name__})
    if not values:
        st.session_state["single_notice"] = "No recent transaction of that kind is available yet."
        return
    for col, value in values.items():
        st.session_state[f"in_{col}"] = value
    st.session_state["single_notice"] = None
    st.session_state.pop("single_result", None)


def _verdict_html(result):
    return C.verdict_html(result)


def _single_tab():
    section("Check one transaction",
            "Enter the 30 numeric features of one transaction. V1 to V28 are anonymised PCA components, so there "
            "is nothing to look up: load a recent transaction from the live data, or type numbers in.")
    c1, c2, _ = st.columns([1, 1, 2])
    c1.button("Load a recent normal transaction", on_click=_load_example, args=(0,))
    c2.button("Load a recent flagged transaction", on_click=_load_example, args=(1,))
    if st.session_state.get("single_notice"):
        st.warning(st.session_state["single_notice"])

    for col in config.FEATURE_COLUMNS:
        st.session_state.setdefault(f"in_{col}", 0.0)
    t_col, a_col, _ = st.columns([1, 1, 2])
    t_col.number_input("Time (seconds since first transaction)", key="in_Time", format="%.2f", step=1.0, min_value=0.0)
    a_col.number_input("Amount", key="in_Amount", format="%.2f", step=1.0, min_value=0.0)
    with st.expander("Anonymised PCA components V1 to V28", expanded=False):
        cols = st.columns(4)
        for i, col in enumerate(config.PCA_FEATURES):
            cols[i % 4].number_input(col, key=f"in_{col}", format="%.6f", step=0.1)

    if st.button("Check transaction", type="primary"):
        values = {c: st.session_state[f"in_{c}"] for c in config.FEATURE_COLUMNS}
        try:
            st.session_state["single_result"] = pred.run_single(values)
        except ValueError as exc:
            st.session_state.pop("single_result", None)
            st.error(f"Could not check this transaction. {exc}")
    if st.session_state.get("single_result"):
        st.markdown(_verdict_html(st.session_state["single_result"]), unsafe_allow_html=True)


def _batch_step_tracker(state):
    labels = ("Upload CSV", "Validate features", "Score transactions", "Download report")
    active = {"empty": 0, "invalid": 1, "ready": 2, "complete": 3}.get(state, 0)
    steps = []
    for i, label in enumerate(labels):
        css = "step-done" if i < active else "step-active" if i == active else "step-pending"
        if state == "invalid" and i == 1:
            css = "step-failed"
        steps.append(f'<span class="step {css}"><b>{i + 1}</b> {label}</span>')
    st.empty().markdown('<div class="step-tracker">' + "".join(steps) + '</div>', unsafe_allow_html=True)


def _batch_tab():
    section("Score a CSV of transactions",
            "Upload a CSV with Time, V1 to V28, and Amount. Class, if present, is shown only for comparison and is never used to score.")
    uploaded = st.file_uploader("Choose a transaction CSV", type=["csv"], key="batch_upload")
    if uploaded is None:
        st.session_state.pop("batch_results", None)
        st.session_state.pop("batch_cache", None)
        _batch_step_tracker("empty")
        st.caption("Your file is processed in this local app session and is not written to the database.")
        return

    raw = uploaded.getvalue()
    fingerprint = hashlib.sha256(raw).hexdigest()
    cache = st.session_state.get("batch_cache")
    if not cache or cache.get("fingerprint") != fingerprint:
        st.session_state.pop("batch_results", None)
        cache = {"fingerprint": fingerprint, "frame": None, "errors": [], "warnings": []}
        try:
            frame = dp.read_uploaded_csv(uploaded)
            validation = pred.core.validate_upload(frame, pred.get_artifacts()["feature_columns"])
            cache.update(frame=frame, errors=validation.errors, warnings=validation.warnings)
        except Exception as exc:
            cache["errors"] = [str(exc)]
        st.session_state["batch_cache"] = cache

    if cache["errors"]:
        _batch_step_tracker("invalid")
        st.error("Could not use this file. " + " ".join(cache["errors"]))
        return
    for warning in cache["warnings"]:
        st.warning(warning)

    results_state = st.session_state.get("batch_results")
    if st.button("Predict", type="primary"):
        validation, results = pred.core.predict_upload(cache["frame"], pred.get_artifacts())
        if not validation.ok or results is None:
            st.session_state.pop("batch_results", None)
            cache["errors"] = validation.errors or ["Prediction could not be completed."]
            st.session_state["batch_cache"] = cache
            _batch_step_tracker("invalid")
            for error in cache["errors"]:
                st.error(error)
            return
        results_state = (results, uploaded.name)
        st.session_state["batch_results"] = results_state

    if results_state:
        results, _ = results_state
        _batch_step_tracker("complete")
        st.info(f"Scored {len(results):,} transactions; {int(results['predicted_class'].sum()):,} flagged for review.")
        show_table(results.head(500))
        st.download_button("Download prediction report", pred.core.results_to_csv_bytes(results),
                           file_name="fraud_predictions.csv", mime="text/csv")
    else:
        _batch_step_tracker("ready")
        st.caption(f"Validated {len(cache['frame']):,} rows. Select Predict to score them.")


def render_fraud_detection():
    page_header("Fraud Detection",
                "Check one transaction against the trained model. The probability shown is the model's estimate, "
                "not a guarantee. Never enter card numbers, CVVs, PINs or passwords: this model does "
                "not use them.", crumb="Detection")
    if require_model_files() is None:
        return
    single, batch = st.tabs(["Single transaction", "Batch CSV"])
    with single:
        _single_tab()
    with batch:
        _batch_tab()


# ----------------------------------------------------------------------------------
# Page 5 - Model Performance
# ----------------------------------------------------------------------------------
def render_model_performance():
    page_header("Model Performance", "Four algorithms, evaluated on transactions they never saw during training.",
                crumb="Evaluation")
    evaluation = dp.read_json(config.REPORTS_DIR / "evaluation_results.json")
    if not evaluation:
        st.info("No evaluation results yet. Run `python -m src.train_model` and then "
                "`python -m src.evaluate_model`.")
        return
    results = evaluation["results"]
    table = pd.DataFrame([{"model": n, **r} for n, r in results.items()])
    selected = evaluation["selected_model"]
    sel = results[selected]

    if not evaluation.get("imbalanced_learn_available", True):
        callout("These results were produced without imbalanced-learn, so only the baseline and class-weight "
                "strategies were compared. Install imbalanced-learn and retrain to include random oversampling "
                "and SMOTE.", "warn")
    callout(f"Selected model: <b>{selected}</b>. It was chosen using cross-validation on the training data "
            "(best F1 at a tuned threshold), not by looking at the test results below.")

    kpi_strip([("Precision", f"{sel['precision']:.3f}", f"{sel['tp']} of {sel['tp'] + sel['fp']} alerts were fraud", "", sel["precision"]),
               ("Recall", f"{sel['recall']:.3f}", f"{sel['tp']} of {sel['tp'] + sel['fn']} fraud cases caught", "", sel["recall"]),
               ("F1-score", f"{sel['f1']:.3f}", "balance of precision and recall", "", sel["f1"]),
               ("PR-AUC", f"{sel['pr_auc']:.3f}", "ranking quality for rare fraud", "", sel["pr_auc"]),
               ("ROC-AUC", f"{sel['roc_auc']:.3f}", "overall separation of the classes", "", sel["roc_auc"])])

    tab_compare, tab_matrix, tab_pr, tab_cv = st.tabs(
        ["Algorithm comparison", "Confusion matrix", "Precision-recall curves", "Imbalance strategies"])

    with tab_compare:
        section("Algorithm comparison", "All metrics are measured on the held-out test set.")
        shown = table[["model", "strategy", "accuracy", "precision", "recall", "f1", "roc_auc", "pr_auc"]].copy()
        shown.insert(0, "selected", ["Yes" if m == selected else "" for m in shown["model"]])
        shown.columns = ["Selected", "Model", "Imbalance strategy", "Accuracy", "Precision", "Recall", "F1-score", "ROC-AUC", "PR-AUC"]
        shown = shown.round(4)
        show_table(shown, column_config={c: progress_column(c) for c in
                                         ("Precision", "Recall", "F1-score", "ROC-AUC", "PR-AUC")})
        test_set = evaluation.get("test_set", {})
        if test_set.get("rows"):
            legit_share = 100 * (1 - test_set["fraud"] / test_set["rows"])
            st.caption(f"Accuracy looks excellent for every model because {legit_share:.2f}% of the test transactions "
                       f"are legitimate. The test set holds only {test_set['fraud']} fraud cases, so one or two cases "
                       "change recall noticeably. Judge the models by recall, precision, F1 and PR-AUC.")
        c1, c2 = st.columns(2, gap="medium")
        with c1:
            show_chart(viz.metric_bars_figure(table, "precision", "Precision"))
            show_chart(viz.metric_bars_figure(table, "f1", "F1-score"))
        with c2:
            show_chart(viz.metric_bars_figure(table, "recall", "Recall"))
            show_chart(viz.metric_bars_figure(table, "pr_auc", "PR-AUC"))

    with tab_matrix:
        section("Confusion matrix", "Teal cells are correct decisions, amber cells are false alarms and red cells are "
                                    "fraud the model missed.")
        model_name = st.selectbox("Model", list(results), index=list(results).index(selected))
        r = results[model_name]
        left, right = st.columns([3, 2], gap="large")
        with left:
            show_chart(viz.confusion_matrix_figure(r["tn"], r["fp"], r["fn"], r["tp"],
                                                   f"{model_name} (threshold {r['threshold']:.2f})"))
        with right:
            kpi_strip([("Fraud caught", f"{r['tp']}", f"of {r['tp'] + r['fn']} fraud cases", "good"),
                       ("Fraud missed", f"{r['fn']}", "false negatives", "fraud"),
                       ("False alarms", f"{r['fp']}", f"among {r['tn'] + r['fp']:,} legitimate", "warn")])
        with st.expander("What do true/false positives and negatives mean?"):
            st.markdown(
                "- **True positive**: a fraudulent transaction the model flagged. Good.\n"
                "- **True negative**: a legitimate transaction the model let through. Good.\n"
                "- **False positive**: a legitimate transaction flagged by mistake (a false alarm).\n"
                "- **False negative**: a fraudulent transaction the model missed. Usually the costliest error.\n"
                "- **Precision** = true positives / everything flagged. **Recall** = true positives / all real fraud.")

    with tab_pr:
        section("Precision-recall curves", "Curves further to the top right are better. Useful when fraud is rare.")
        show_chart(viz.pr_curves_figure(evaluation["pr_curves"], table))

    with tab_cv:
        section("Which imbalance strategy worked best?",
                "Cross-validation on the training data. Oversampling does not automatically help: compare each "
                "strategy with the baseline.")
        cv_raw = pd.DataFrame(evaluation["cv_results"])
        show_chart(viz.strategy_comparison_figure(cv_raw))
        cv = cv_raw[["model", "strategy", "cv_pr_auc", "cv_best_f1", "cv_roc_auc", "cv_seconds"]].copy()
        cv.columns = ["Model", "Strategy", "CV PR-AUC", "CV F1 (tuned threshold)", "CV ROC-AUC", "Seconds"]
        show_table(cv.round(4))
