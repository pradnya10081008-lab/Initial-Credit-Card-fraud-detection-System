# Review changelog

Findings from a full review of the project (leakage, preprocessing, evaluation, train/predict consistency).

## Verified correct (no change needed)
- No train/test overlap: row indices are disjoint and no identical transaction appears in both sets.
- Duplicates are removed before the stratified split; scaler/imputer are fitted on training data only; oversampling lives inside the pipeline.
- Reported test metrics reproduce exactly when recomputed independently from the saved model files.
- The saved model, the public prediction API and the evaluation code give identical predictions.
- `Time` is not driving the model (rank 23 of 30 by importance; removing it changes PR-AUC by about 0.002).

## Fixed
- Duplicate column names in an uploaded file crashed prediction with a raw TypeError; now a clear error.
- EDA page crashed when `Time` had missing values or `Amount` was stored as text; now handled.
- `--strategies smote` without imbalanced-learn raised a confusing NameError; now a clear install message.
- Negative `Time` / `Amount` in uploads passed silently; now a warning.
- Semicolon- or tab-separated CSVs are auto-detected instead of rejected.
- Batch tab re-read and re-validated the whole file on every click; now done once per upload.
- Predictions from a previous file could stay on screen after a new file was uploaded; now cleared.
- The dashboard kept using a stale model after retraining; the cache now follows the model files.
- `evaluate_model` could run against a changed dataset/split; it now verifies a split fingerprint saved by training.
- Hard-coded figures on the About and Model Performance pages now come from the data.

## Documented limitations
- Random (not chronological) split; threshold tuned on cross-validated predictions; very few fraud cases in the test set.
- Random oversampling and SMOTE code paths could not be executed in the review environment (imbalanced-learn unavailable).

## Dashboard redesign (visual only, behaviour unchanged)
- New design system (`app/theme.py`): dark-ink sidebar with a brand block, active-page indicator and live model status;
  cool-grey canvas; white hairline-bordered cards; one teal accent, with red reserved for fraud and risk.
- KPI cards (`app/components.py`): responsive card grid, tone-coded edges, progress bars for 0-1 metrics.
- Every page restructured: page header with live status pills; tabs on Dataset Explorer, EDA and Model Performance;
  key observations as cards; a 4-step tracker on the batch tab driven by the real upload/predict state; a verdict card
  with a probability gauge and decision-threshold marker; probability bars inside result tables.
- Charts (`app/visualization.py`): one visual language, no toolbar clutter, a fixed colour per model, a confusion matrix
  coloured by error type, a probability histogram split at the threshold, plus a scorecard and a strategy-comparison chart.
- Responsive: self-wrapping grids, 992px and 640px breakpoints, no horizontal overflow at 390, 820 and 1360px.
- Home page quick-action buttons navigate through the sidebar state.
- Tests added: HTML well-formedness and escaping, stylesheet checks (variables, styled classes, WCAG contrast),
  chart data checks on real data, and step-tracker behaviour.
- Preserved: every page, widget key, button label, session key, validation message and download.
