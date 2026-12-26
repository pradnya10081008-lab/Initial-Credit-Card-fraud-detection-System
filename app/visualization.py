"""Plotly chart builders. Each function takes real data/results and returns a figure.

One visual language for every chart: IBM Plex Sans, hairline grids, a single hover style, teal for
legitimate/primary, red reserved for fraud/risk, and a fixed colour per model across all pages.
"""
import numpy as np
import plotly.graph_objects as go
from plotly.subplots import make_subplots

from app.data_processing import FRAUD, LEGIT

INK, TEXT2, MUTED, GRID = "#101828", "#344054", "#667085", "#EAECF0"
TEAL, RED, AMBER, INDIGO, VIOLET, SLATE = "#0E7C6B", "#D92D20", "#E0892B", "#5B6CF0", "#8E5CD9", "#98A2B3"
COLORS = {LEGIT: TEAL, FRAUD: RED}
MODEL_COLORS = {"Logistic Regression": INDIGO, "Decision Tree": AMBER, "Random Forest": TEAL,
                "Gradient Boosting": VIOLET}
FONT = "IBM Plex Sans, Segoe UI, system-ui, Helvetica, Arial, sans-serif"


def model_color(name):
    return MODEL_COLORS.get(name, SLATE)


def _style(fig, title=None, height=380, legend=True):
    fig.update_layout(
        height=height, template="plotly_white",
        title=dict(text=title or "", x=0, xanchor="left", font=dict(size=14, color=INK)),
        font=dict(family=FONT, color=TEXT2, size=12),
        margin=dict(l=12, r=12, t=56 if title else 18, b=12),
        paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)",
        hoverlabel=dict(bgcolor=INK, bordercolor=INK, font=dict(family=FONT, color="#FFFFFF", size=12)),
        showlegend=legend,
        legend=dict(orientation="h", yanchor="bottom", y=1.0, xanchor="right", x=1, font=dict(size=11)),
    )
    fig.update_xaxes(showgrid=False, zeroline=False, linecolor=GRID, tickfont=dict(color=MUTED, size=11),
                     title_font=dict(color=MUTED, size=11))
    fig.update_yaxes(gridcolor=GRID, zeroline=False, linecolor="rgba(0,0,0,0)", tickfont=dict(color=MUTED, size=11),
                     title_font=dict(color=MUTED, size=11))
    return fig


# ---------------------------------------------------------------------------------- EDA
def class_balance_figure(counts):
    fig = go.Figure(go.Bar(
        x=list(counts.index), y=list(counts.values), marker=dict(color=[COLORS[k] for k in counts.index]),
        text=[f"{v:,}" for v in counts.values], textposition="outside", cliponaxis=False, width=0.5,
        hovertemplate="%{x}: %{y:,} transactions<extra></extra>"))
    fig.update_yaxes(type="log", title_text="Transactions (log scale)")
    return _style(fig, "Transactions by class (log scale, because fraud is so rare)", 360, legend=False)


def _histogram_figure(hist, title, x_title, y_title="Share of the class's transactions"):
    centers = (hist["edges"][:-1] + hist["edges"][1:]) / 2
    width = np.diff(hist["edges"])
    fig = go.Figure()
    for name, share in hist["share"].items():
        fig.add_trace(go.Bar(x=centers, y=share, width=width * 0.92, name=name, marker=dict(color=COLORS[name]),
                             opacity=0.72, hovertemplate=name + ": %{y:.1%}<extra></extra>"))
    fig.update_layout(barmode="overlay", bargap=0.02)
    fig.update_xaxes(title_text=x_title)
    fig.update_yaxes(title_text=y_title, tickformat=".0%")
    return _style(fig, title)


def amount_distribution_figure(hist):
    return _histogram_figure(hist, "Transaction amount distribution by class", "log10(1 + Amount)")


def time_distribution_figure(hist):
    return _histogram_figure(hist, "When transactions happen (hours since the first transaction)",
                             "Hours since first transaction")


def fraud_rate_time_figure(rate):
    fig = go.Figure(go.Bar(
        x=rate["hour"], y=rate["fraud_per_10k"], marker=dict(color=RED), width=3.2,
        customdata=np.stack([rate["transactions"], rate["fraud"]], axis=-1),
        hovertemplate="Hours %{x} onward<br>%{y} per 10,000<br>%{customdata[1]} fraud of "
                      "%{customdata[0]:,} transactions<extra></extra>"))
    fig.update_xaxes(title_text="Hours since first transaction (start of each 4-hour block)")
    fig.update_yaxes(title_text="Fraud per 10,000 transactions")
    return _style(fig, "Fraud rate over time", legend=False)


def amount_box_figure(sample):
    fig = go.Figure()
    for name in (LEGIT, FRAUD):
        s = sample.loc[sample["class_name"] == name, "Amount"]
        fig.add_trace(go.Box(y=np.log10(1 + s.clip(lower=0)), name=name, marker=dict(color=COLORS[name]),
                             line=dict(color=COLORS[name]), boxpoints=False))
    fig.update_yaxes(title_text="log10(1 + Amount)")
    return _style(fig, "Amount by class (box plot)", 380, legend=False)


def feature_boxplots_figure(sample, features):
    fig = make_subplots(rows=1, cols=len(features), subplot_titles=features)
    for i, feat in enumerate(features, start=1):
        for name in (LEGIT, FRAUD):
            fig.add_trace(go.Box(y=sample.loc[sample["class_name"] == name, feat], name=name,
                                 marker=dict(color=COLORS[name]), line=dict(color=COLORS[name]),
                                 boxpoints=False, showlegend=(i == 1)), row=1, col=i)
    return _style(fig, "Box plots of selected features (all fraud rows + a sample of legitimate rows)", 420)


def correlation_heatmap_figure(corr):
    fig = go.Figure(go.Heatmap(
        z=corr.values, x=list(corr.columns), y=list(corr.index), zmin=-1, zmax=1, xgap=1, ygap=1,
        colorscale=[[0.0, "#3E4C9E"], [0.5, "#F8FAFC"], [1.0, "#C2410C"]],
        colorbar=dict(title=dict(text="r"), thickness=12, outlinewidth=0),
        hovertemplate="%{y} vs %{x}: %{z:.2f}<extra></extra>"))
    fig.update_yaxes(autorange="reversed", showgrid=False)
    fig.update_xaxes(tickangle=-60)
    return _style(fig, "Feature correlation heatmap", 600, legend=False)


# ---------------------------------------------------------------------------- predictions
def probability_histogram_figure(results, threshold):
    """Bars to the right of the decision threshold are red: those are the flagged transactions."""
    counts, edges = np.histogram(results["fraud_probability"].to_numpy(dtype=float), bins=40, range=(0, 1))
    centers = (edges[:-1] + edges[1:]) / 2
    flagged = centers >= threshold
    fig = go.Figure(go.Bar(
        x=centers, y=counts, width=np.diff(edges) * 0.92,
        marker=dict(color=[RED if f else TEAL for f in flagged]),
        hovertemplate="Probability about %{x:.2f}: %{y:,} transactions<extra></extra>"))
    fig.add_vline(x=threshold, line_dash="dash", line_color=INK, annotation_text=f"threshold {threshold:.2f}",
                  annotation_position="top")
    fig.update_xaxes(title_text="Estimated fraud probability", range=[0, 1])
    fig.update_yaxes(title_text="Transactions", type="log")
    return _style(fig, "Distribution of estimated fraud probabilities (log scale)", 340, legend=False)


# ------------------------------------------------------------------------------- performance
def confusion_matrix_figure(tn, fp, fn, tp, title="Confusion matrix"):
    """Cells are coloured by meaning: teal = correct, amber = false alarm, red = missed fraud."""
    code = [[0, 1], [2, 3]]
    stops = [[0.0, "#CFEFE9"], [1 / 6, "#CFEFE9"], [1 / 6, "#FDE7C3"], [0.5, "#FDE7C3"],
             [0.5, "#FBCFCB"], [5 / 6, "#FBCFCB"], [5 / 6, "#7ED3C4"], [1.0, "#7ED3C4"]]
    text = [[f"<b>{tn:,}</b><br>True negative", f"<b>{fp:,}</b><br>False positive"],
            [f"<b>{fn:,}</b><br>False negative", f"<b>{tp:,}</b><br>True positive"]]
    fig = go.Figure(go.Heatmap(
        z=code, zmin=0, zmax=3, colorscale=stops, showscale=False, xgap=4, ygap=4, text=text,
        texttemplate="%{text}", textfont=dict(size=14, color=INK), hoverinfo="skip",
        x=["Predicted legitimate", "Predicted fraud"], y=["Actually legitimate", "Actually fraud"]))
    fig.update_yaxes(autorange="reversed", showgrid=False)
    fig.update_xaxes(side="top")
    return _style(fig, title, 380, legend=False)


def metric_bars_figure(table, metric, label):
    colors = [model_color(m) for m in table["model"]]
    fig = go.Figure(go.Bar(
        x=table["model"], y=table[metric], marker=dict(color=colors), width=0.55,
        text=[f"{v:.3f}" for v in table[metric]], textposition="outside", cliponaxis=False,
        hovertemplate="%{x}: %{y:.4f}<extra></extra>"))
    fig.update_yaxes(range=[0, 1.12], title_text=label)
    return _style(fig, f"{label} by model (test set)", 330, legend=False)


def pr_curves_figure(curves, table):
    fig = go.Figure()
    for name, c in curves.items():
        auc = table.loc[table["model"] == name, "pr_auc"].iloc[0]
        fig.add_trace(go.Scatter(x=c["recall"], y=c["precision"], mode="lines", name=f"{name} (PR-AUC {auc:.3f})",
                                 line=dict(color=model_color(name), width=2.4),
                                 hovertemplate="Recall %{x:.2f}, precision %{y:.2f}<extra></extra>"))
    fig.update_xaxes(title_text="Recall (share of fraud caught)", range=[0, 1])
    fig.update_yaxes(title_text="Precision (share of alerts that are fraud)", range=[0, 1.02])
    return _style(fig, "Precision-recall curves (test set)", 440)


def scorecard_figure(metrics):
    """Horizontal bars for one model. `metrics` maps a label to a value between 0 and 1."""
    labels, values = list(metrics), list(metrics.values())
    fig = go.Figure(go.Bar(
        y=labels, x=values, orientation="h", marker=dict(color=TEAL), width=0.55,
        text=[f"{v:.3f}" for v in values], textposition="outside", cliponaxis=False,
        hovertemplate="%{y}: %{x:.4f}<extra></extra>"))
    fig.update_xaxes(range=[0, 1.12], showgrid=True, gridcolor=GRID)
    fig.update_yaxes(autorange="reversed", showgrid=False)
    return _style(fig, "Selected model: test-set scorecard", 320, legend=False)


def strategy_comparison_figure(cv):
    """Cross-validated PR-AUC for every imbalance strategy, grouped by model. `cv` has columns
    model, strategy, cv_pr_auc."""
    fig = go.Figure()
    palette = {"baseline": SLATE, "class_weight": TEAL, "random_oversampling": AMBER, "smote": INDIGO}
    for strategy in list(dict.fromkeys(cv["strategy"])):
        part = cv[cv["strategy"] == strategy]
        fig.add_trace(go.Bar(x=part["model"], y=part["cv_pr_auc"], name=strategy.replace("_", " "),
                             marker=dict(color=palette.get(strategy, SLATE)),
                             hovertemplate="%{x}, " + strategy.replace("_", " ") + ": %{y:.3f}<extra></extra>"))
    fig.update_layout(barmode="group", bargap=0.25)
    fig.update_yaxes(range=[0, 1], title_text="Cross-validated PR-AUC")
    return _style(fig, "Imbalance strategies compared (cross-validation on the training data)", 380)
