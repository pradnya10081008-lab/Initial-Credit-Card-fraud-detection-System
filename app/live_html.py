"""HTML and inline-SVG builders for the Live Monitor page.

Design direction (from the mockup the project owner supplied): a dark control-room screen, near-black
navy panels with thin cyan-tinted borders, cyan for normal activity and red ONLY for anomalies.
Everything here is a pure function (data in, markup out), so it is easy to test and never touches Streamlit.
All markup is built on a single line: Markdown treats indented or blank-line-separated HTML as code.
"""
import math
from datetime import datetime, timezone
from html import escape

import numpy as np

from pipeline.snapshot import AMOUNT_LABELS, HIGH_RISK, HOURS, RISK_WINDOW

CYAN, RED, BLUE, PANEL = "#27E1F2", "#FF3B4E", "#2B7BE4", "#0E1E31"


def _e(value) -> str:
    return escape(str(value), quote=True)


def _clock(dt) -> str:
    return dt.strftime("%H:%M:%S") if isinstance(dt, datetime) else _e(dt)


# ----------------------------------------------------------------------------------
# Stylesheet (only injected while the Live Monitor page is open)
# ----------------------------------------------------------------------------------
CSS = """
@import url('https://fonts.googleapis.com/css2?family=Barlow+Condensed:wght@400;500;600&family=IBM+Plex+Mono:wght@400;500&display=swap');
.stApp { background: #050B14 !important; }
[data-testid="stHeader"] { background: transparent !important; }
.block-container { max-width: 1600px !important; padding-top: 1.1rem !important; }
.stApp [data-testid="stWidgetLabel"] p, .stApp [data-testid="stWidgetLabel"] label, .stApp .stToggle label p { color: #9FB6CC !important; font-size: 13px !important; }
.stApp div[data-baseweb="select"] > div, .stApp [data-testid="stSelectbox"] > div > div { background: #0A1624 !important; border: 1px solid #15344F !important; color: #D9E7F5 !important; }
.stApp div[data-baseweb="select"] *, .stApp [data-testid="stSelectbox"] > div > div * { color: #D9E7F5 !important; }
.stApp [data-testid="stSelectbox"] svg { fill: #7F97AE !important; }
.stApp .stButton > button { background: #0A1624 !important; border: 1px solid #1F4B6E !important; color: #D9E7F5 !important; box-shadow: none !important; }
.stApp .stButton > button * { color: #D9E7F5 !important; }
.stApp .stButton > button:hover { border-color: #27E1F2 !important; }
.stApp .stButton > button:hover * { color: #27E1F2 !important; }
.stApp .stCaption, .stApp [data-testid="stCaptionContainer"] { color: #7F97AE !important; }
.stApp [data-testid="stAlert"] * { color: inherit; }

.lv { --panel:#0A1624; --line:#15344F; --text:#D9E7F5; --muted:#7F97AE; --cyan:#27E1F2; --red:#FF3B4E; --amber:#FFB020;
      font-family:'IBM Plex Sans','Segoe UI',system-ui,sans-serif; color:var(--text); }
.lv * { box-sizing: border-box; }
.lv-top { display:flex; align-items:center; gap:18px; flex-wrap:wrap; padding:12px 18px; margin-bottom:12px;
          border:1px solid var(--line); border-radius:10px; background:linear-gradient(180deg,#0B1A2C,#081321); }
.lv-title { font-family:'Barlow Condensed','Segoe UI',sans-serif; font-size:27px; font-weight:500; letter-spacing:.04em; text-transform:uppercase; color:#E6F1FB; }
.lv-live { display:inline-flex; align-items:center; gap:7px; margin-left:10px; color:var(--red); }
.lv-live i { width:9px; height:9px; border-radius:50%; background:var(--red); box-shadow:0 0 10px var(--red); animation:lvpulse 1.6s ease-in-out infinite; }
.lv-paused { color:var(--amber); }
.lv-paused i { background:var(--amber); box-shadow:none; animation:none; }
@keyframes lvpulse { 50% { opacity:.3; } }
@media (prefers-reduced-motion: reduce) { .lv-live i { animation:none; } }
.lv-meta { margin-left:auto; color:var(--muted); font-size:13px; }

.lv-stats { display:grid; grid-template-columns:repeat(auto-fit,minmax(150px,1fr)); gap:10px; margin-bottom:12px; }
.lv-stat { background:var(--panel); border:1px solid var(--line); border-radius:10px; padding:9px 14px; }
.lv-stat b { display:block; font-family:'Barlow Condensed',sans-serif; font-size:31px; font-weight:500; line-height:1.15; color:#E6F1FB; }
.lv-stat span { font-size:12px; color:var(--muted); }
.lv-stat.red b { color:var(--red); }
.lv-stat.cyan b { color:var(--cyan); }

.lv-grid { display:grid; gap:12px; grid-template-columns:minmax(0,1.5fr) minmax(0,1.15fr) minmax(0,.75fr);
           grid-template-areas:"feed gauge review" "feed behav review"; }
.lv-panel { background:var(--panel); border:1px solid var(--line); border-radius:10px; padding:14px 16px; min-width:0; }
.lv-panel h3 { margin:0 0 10px; font-family:'Barlow Condensed',sans-serif; font-weight:500; font-size:20px; letter-spacing:.05em; text-transform:uppercase; color:#E6F1FB; }
.lv-feed { grid-area:feed; } .lv-gauge { grid-area:gauge; } .lv-behav { grid-area:behav; } .lv-review { grid-area:review; }
@media (max-width:1150px) {
  .lv-grid { grid-template-columns:1fr; grid-template-areas:"gauge" "feed" "behav" "review"; }
}

.lv-row { display:grid; grid-template-columns:.75fr 1fr .8fr .65fr 1.7fr; gap:8px; align-items:center; padding:7px 10px;
          border:1px solid transparent; border-radius:6px; font-family:'IBM Plex Mono',ui-monospace,monospace; font-size:12.5px; font-variant-numeric:tabular-nums; }
.lv-row:nth-child(even) { background:#0C1B2D; }
.lv-row .r { text-align:right; }
.lv-head { color:var(--muted); font-size:11px; letter-spacing:.06em; text-transform:uppercase; border-bottom:1px solid var(--line); border-radius:0; margin-bottom:3px; }
.lv-row .ok { color:var(--muted); }
.lv-row.bad { border-color:var(--red); background:rgba(255,59,78,.10); box-shadow:0 0 12px rgba(255,59,78,.22); color:#FFDADE; }
.lv-row > span { white-space:nowrap; min-width:0; }
.lv-row .st .short { display:none; }
@media (max-width:1250px) { .lv-row .st .full { display:none; } .lv-row .st .short { display:inline; } }
.lv-row.bad .st { color:#FF6B79; font-weight:500; }
.lv-empty { color:var(--muted); font-size:13px; padding:18px 4px; }

.lv-gauge svg { display:block; margin:0 auto; width:100%; max-width:440px; height:auto; }
.lv svg text { fill:#7F97AE; font-size:10.5px; font-family:'IBM Plex Sans',sans-serif; }
.lv svg text.gnum { font-family:'Barlow Condensed',sans-serif; font-size:50px; font-weight:500; }
.lv-chip { display:table; margin:2px auto 0; padding:3px 14px; border-radius:999px; font-size:12px; letter-spacing:.05em; border:1px solid var(--cyan); color:var(--cyan); }
.lv-chip.bad { border-color:var(--red); color:var(--red); background:rgba(255,59,78,.10); }
.lv-cap { color:var(--muted); font-size:12px; margin:6px 0 0; text-align:center; }
.lv-maps { display:grid; grid-template-columns:1fr 1fr; gap:14px; margin-top:12px; }
@media (max-width:700px) { .lv-maps { grid-template-columns:1fr; } }
.lv-sub { color:#BFD3E6; font-size:13px; margin:0 0 2px; }
.lv-note { color:var(--muted); font-size:12px; margin:2px 0 0; }
.lv svg.chart { width:100%; height:auto; display:block; }
.lv svg.line text { font-size:11px; }
.lv svg.hm text { font-size:9px; }
.lv-legend { display:flex; gap:16px; align-items:center; margin:0 0 4px; font-size:12px; color:var(--muted); }
.lv-legend i { display:inline-block; width:10px; height:10px; border-radius:50%; margin-right:6px; vertical-align:-1px; }

.lv-grp-h { display:flex; justify-content:space-between; align-items:center; padding:8px 10px; margin:0 0 6px; background:#0E2238; border-radius:6px; font-size:13px; color:#BFD3E6; }
.lv-grp-h em { font-style:normal; color:var(--text); font-family:'IBM Plex Mono',monospace; }
.lv-alert { display:grid; grid-template-columns:1fr auto auto; gap:10px; align-items:center; padding:8px 10px; margin-bottom:5px; background:#0C1B2D; border-radius:6px; font-size:13px; }
.lv-alert .id { font-family:'IBM Plex Mono',monospace; }
.lv-alert .p { font-family:'IBM Plex Mono',monospace; color:#FF6B79; }
.lv-alert.warn .p { color:var(--amber); }
.lv-alert .fw { font-style:normal; font-size:11px; color:var(--amber); border:1px solid #5A4010; border-radius:4px; padding:0 5px; margin-left:6px; }
.lv-alert .t { color:var(--muted); font-size:12px; font-family:'IBM Plex Mono',monospace; }
.lv-foot { margin-top:10px; color:var(--muted); font-size:12px; line-height:1.5; }
.lv-foot.warn { color:var(--amber); border:1px solid #5A4010; background:rgba(255,176,32,.07); border-radius:8px; padding:8px 12px; }
"""


def page_css() -> str:
    return "\n".join(line for line in CSS.splitlines() if line.strip())


# ----------------------------------------------------------------------------------
# Small helpers
# ----------------------------------------------------------------------------------
def _mix(a: str, b: str, t: float) -> str:
    t = min(max(t, 0.0), 1.0)
    ca = [int(a[i:i + 2], 16) for i in (1, 3, 5)]
    cb = [int(b[i:i + 2], 16) for i in (1, 3, 5)]
    return "#" + "".join(f"{round(x + (y - x) * t):02x}" for x, y in zip(ca, cb))


def _age(seconds) -> str:
    if seconds is None:
        return "no data yet &nbsp;|&nbsp; "
    text = f"{seconds:,.0f} s" if seconds < 120 else f"{seconds / 60:,.0f} min" if seconds < 7200 else f"{seconds / 3600:,.1f} h"
    return f"latest transaction {text} ago &nbsp;|&nbsp; "


# ----------------------------------------------------------------------------------
# Panels
# ----------------------------------------------------------------------------------
def topbar_html(model_name, threshold, live: bool, updated: datetime, data_age=None) -> str:
    badge = ('<span class="lv-live"><i></i>LIVE</span>' if live
             else '<span class="lv-live lv-paused"><i></i>PAUSED</span>')
    return (f'<div class="lv-top"><div class="lv-title">Credit card fraud detection system{badge}</div>'
            f'<div class="lv-meta">{_e(model_name)} &nbsp;|&nbsp; alert threshold {threshold:.2f} &nbsp;|&nbsp; {_age(data_age)}updated {_clock(updated)} UTC</div></div>')


def stats_html(stream) -> str:
    tiles = [("Transactions, last 24 h", f"{stream.processed:,}", ""),
             ("Alerts raised", f"{stream.flagged:,}", "red" if stream.flagged else "")]
    if stream.has_labels:
        tiles += [("Fraud caught", f"{stream.caught:,}", "cyan"),
                  ("False alarms", f"{stream.false_alarms:,}", ""),
                  ("Fraud missed", f"{stream.missed:,}", "red" if stream.missed else "")]
    else:
        share = f"{100 * stream.flagged / stream.processed:.2f}%" if stream.processed else "0%"
        tiles.append(("Share flagged", share, ""))
    return '<div class="lv-stats">' + "".join(
        f'<div class="lv-stat {tone}"><b>{_e(value)}</b><span>{_e(label)}</span></div>' for label, value, tone in tiles) + "</div>"


def feed_html(rows, n: int = 16) -> str:
    head = ('<div class="lv-row lv-head"><span>Time</span><span>Txn ID</span><span class="r">Amount</span>'
            '<span class="r">Risk</span><span class="r">Status</span></div>')
    if rows is None or len(rows) == 0:
        return head + '<div class="lv-empty">Waiting for the first transaction...</div>'
    out = [head]
    for r in rows.head(n).itertuples():
        bad = bool(r.flagged)
        status = '<span class="full">ANOMALY DETECTED</span><span class="short">ANOMALY</span>' if bad else "Normal"
        out.append(
            f'<div class="lv-row{" bad" if bad else ""}"><span>{_clock(r.arrived)}</span>'
            f'<span>TX-{int(r.txn_id):06d}</span><span class="r">{r.amount:,.2f}</span>'
            f'<span class="r">{100 * r.probability:.1f}%</span>'
            f'<span class="r st{"" if bad else " ok"}">{status}</span></div>')
    return "".join(out)


def gauge_svg(score: float, threshold_pct: float) -> str:
    """Semicircle gauge, 0-100. The red zone starts at the model's alert threshold."""
    score = min(max(float(score), 0.0), 100.0)
    cx, cy, r = 150, 150, 112

    def pt(v, rad=r):
        a = math.pi * (1 - v / 100)
        return cx + rad * math.cos(a), cy - rad * math.sin(a)

    def arc(v1, v2, color, width=16):
        (x1, y1), (x2, y2) = pt(v1), pt(v2)
        return (f'<path d="M{x1:.1f} {y1:.1f} A{r} {r} 0 0 1 {x2:.1f} {y2:.1f}" fill="none" stroke="{color}" '
                f'stroke-width="{width}" filter="url(#lvglow)"/>')

    hot = score >= threshold_pct
    color = RED if hot else CYAN
    parts = ['<svg viewBox="0 0 300 232" role="img" aria-label="Risk score gauge">',
             '<defs><filter id="lvglow" x="-30%" y="-30%" width="160%" height="160%"><feGaussianBlur stdDeviation="2.6" result="b"/>'
             '<feMerge><feMergeNode in="b"/><feMergeNode in="SourceGraphic"/></feMerge></filter></defs>',
             arc(0, threshold_pct, "#1A8FA0"), arc(threshold_pct, 100, "#C2283A")]
    for v in range(0, 101, 20):
        (x1, y1), (x2, y2), (tx, ty) = pt(v, r - 15), pt(v, r + 8), pt(v, r + 23)
        parts.append(f'<line x1="{x1:.1f}" y1="{y1:.1f}" x2="{x2:.1f}" y2="{y2:.1f}" stroke="#35597A" stroke-width="1.5"/>'
                     f'<text x="{tx:.1f}" y="{ty + 3:.1f}" text-anchor="middle">{v}</text>')
    (nx1, ny1), (nx2, ny2) = pt(threshold_pct, r - 13), pt(threshold_pct, r + 13)
    parts.append(f'<line x1="{nx1:.1f}" y1="{ny1:.1f}" x2="{nx2:.1f}" y2="{ny2:.1f}" stroke="#E6F1FB" stroke-width="2"/>')
    tipx, tipy = pt(score, r - 24)
    parts.append(f'<line x1="{cx}" y1="{cy}" x2="{tipx:.1f}" y2="{tipy:.1f}" stroke="{color}" stroke-width="3.2" '
                 f'stroke-linecap="round" filter="url(#lvglow)"/>'
                 f'<circle cx="{cx}" cy="{cy}" r="10" fill="#050B14" stroke="{color}" stroke-width="3"/>'
                 f'<text class="gnum" x="{cx}" y="205" text-anchor="middle" style="fill:{color}">{score:.0f}</text>'
                 f'<text x="{cx}" y="224" text-anchor="middle">Peak risk, last {RISK_WINDOW} transactions</text></svg>')
    return "".join(parts)


def gauge_panel_html(score: float, threshold: float) -> str:
    hot = 100 * threshold <= score
    chip = '<div class="lv-chip bad">ALERT LEVEL</div>' if hot else '<div class="lv-chip">NORMAL</div>'
    return (f'<h3>Risk scoring</h3>{gauge_svg(score, 100 * threshold)}{chip}'
            f'<p class="lv-cap">The red zone starts at the model\'s alert threshold ({100 * threshold:.0f}).</p>')


def line_svg(ticks) -> str:
    """Average and peak model risk for each update (last 60 updates)."""
    if len(ticks) < 2:
        return '<div class="lv-empty">Collecting data...</div>'
    W, H, L, R, T, B = 440, 190, 30, 8, 8, 24
    n = len(ticks)
    xs = [L + (W - L - R) * i / (n - 1) for i in range(n)]

    def y(v):
        return T + (H - T - B) * (1 - min(max(v, 0), 100) / 100)

    parts = [f'<svg class="chart line" viewBox="0 0 {W} {H}" role="img" aria-label="Risk over the last updates">',
             f'<defs><linearGradient id="lvfill" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="{RED}" stop-opacity=".32"/>'
             f'<stop offset="1" stop-color="{RED}" stop-opacity="0"/></linearGradient></defs>']
    for v in range(0, 101, 20):
        parts.append(f'<line x1="{L}" y1="{y(v):.1f}" x2="{W - R}" y2="{y(v):.1f}" stroke="#14304A" stroke-width="1"/>'
                     f'<text x="{L - 6}" y="{y(v) + 3:.1f}" text-anchor="end">{v}</text>')
    peak = " ".join(f"{x:.1f},{y(t['peak']):.1f}" for x, t in zip(xs, ticks))
    mean = " ".join(f"{x:.1f},{y(t['mean']):.1f}" for x, t in zip(xs, ticks))
    parts.append(f'<polygon points="{xs[0]:.1f},{y(0):.1f} {peak} {xs[-1]:.1f},{y(0):.1f}" fill="url(#lvfill)"/>'
                 f'<polyline points="{peak}" fill="none" stroke="{RED}" stroke-width="2" stroke-linejoin="round"/>'
                 f'<polyline points="{mean}" fill="none" stroke="{CYAN}" stroke-width="2" stroke-linejoin="round"/>')
    labels = ((0, "start"), (n - 1, "end")) if n < 8 else ((0, "start"), (n // 2, "middle"), (n - 1, "end"))
    for i, anchor in labels:
        parts.append(f'<text x="{xs[i]:.1f}" y="{H - 8}" text-anchor="{anchor}">{_clock(ticks[i]["arrived"])}</text>')
    parts.append("</svg>")
    return "".join(parts)


def heatmap_svg(matrix, top_color: str, unit: str) -> str:
    """Hour (columns) by amount band (rows). Cell colour is the count, on a square-root scale."""
    W, H, L, T, B = 210, 135, 40, 4, 18
    cw, ch = (W - L - 4) / HOURS, (H - T - B) / len(AMOUNT_LABELS)
    vmax = int(np.max(matrix)) if np.size(matrix) else 0
    parts = [f'<svg class="chart hm" viewBox="0 0 {W} {H}" role="img">']
    for row in range(len(AMOUNT_LABELS)):
        yy = T + ch * (len(AMOUNT_LABELS) - 1 - row)          # smallest amounts at the bottom
        parts.append(f'<text x="{L - 5}" y="{yy + ch / 2 + 3:.1f}" text-anchor="end">{AMOUNT_LABELS[row]}</text>')
        for col in range(HOURS):
            v = int(matrix[row][col])
            colour = _mix("#0C1B2D", top_color, math.sqrt(v / vmax)) if vmax else "#0C1B2D"
            parts.append(f'<rect x="{L + cw * col:.1f}" y="{yy:.1f}" width="{cw - 1:.1f}" height="{ch - 1:.1f}" rx="2" fill="{colour}">'
                         f'<title>Hour {col}, amount {AMOUNT_LABELS[row]}: {v} {unit}</title></rect>')
    for col in (0, 6, 12, 18, 23):
        parts.append(f'<text x="{L + cw * col + cw / 2:.1f}" y="{H - 6}" text-anchor="middle">{col}</text>')
    parts.append("</svg>")
    return "".join(parts)


def behaviour_panel_html(stream) -> str:
    return ('<h3>Behavioral pattern graphs</h3>'
            '<p class="lv-sub">Model risk over the last updates (0-100)</p>'
            f'<div class="lv-legend"><span><i style="background:{CYAN}"></i>Average risk</span><span><i style="background:{RED}"></i>Peak risk</span></div>'
            + line_svg(stream.ticks) +
            '<div class="lv-maps">'
            '<div><p class="lv-sub">Transaction activity</p>' + heatmap_svg(stream.activity, CYAN, "transactions") +
            '<p class="lv-note">Hour of day, UTC (columns) by amount band (rows).</p></div>'
            '<div><p class="lv-sub">Alert hotspots</p>' + heatmap_svg(stream.alert_map, RED, "alerts") +
            '<p class="lv-note">Where the model raised alerts.</p></div></div>')


def _fw(alert) -> str:
    n = alert.get("network_denies") or 0
    return f' <em class="fw" title="Firewall blocks from the same IP around this transaction">FW {n}</em>' if n else ""


def review_html(stream) -> str:
    pending = stream.pending_alerts()
    high = [a for a in pending if a["probability"] >= HIGH_RISK]
    other = [a for a in pending if a["probability"] < HIGH_RISK]

    def items(alerts, cls, limit):
        return "".join(
            f'<div class="lv-alert {cls}"><span class="id">TX-{a["txn_id"]:06d}{_fw(a)}</span>'
            f'<span class="p">{100 * a["probability"]:.1f}%</span><span class="t">{_clock(a["arrived"])}</span></div>'
            for a in alerts[:limit])

    body = ['<h3>Compliance review</h3>']
    if not pending:
        body.append('<div class="lv-empty">No pending alerts. A transaction appears here as soon as the model flags it.</div>')
    else:
        body.append(f'<div class="lv-grp-h"><span>High risk ({HIGH_RISK * 100:.0f}% or more)</span><em>{len(high)}</em></div>'
                    + (items(high, "", 5) or '<div class="lv-empty">None right now.</div>'))
        body.append(f'<div class="lv-grp-h" style="margin-top:10px"><span>Needs review</span><em>{len(other)}</em></div>'
                    + (items(other, "warn", 8) or '<div class="lv-empty">None right now.</div>'))
    body.append(f'<p class="lv-note" style="margin-top:10px">Reviewed so far: {stream.reviewed_count()}</p>')
    return "".join(body)


def page_html(stream, model_name: str, live: bool, source_note: str, updated: datetime = None, warn: bool = False,
              data_age=None) -> str:
    updated = updated or datetime.now(timezone.utc)
    threshold = stream.threshold
    return (
        '<div class="lv">'
        + topbar_html(model_name, threshold, live, updated, data_age)
        + stats_html(stream)
        + '<div class="lv-grid">'
        + f'<section class="lv-panel lv-feed"><h3>Real-time transaction feed</h3>{feed_html(stream.recent(24), 24)}</section>'
        + f'<section class="lv-panel lv-gauge">{gauge_panel_html(stream.risk_score(), threshold)}</section>'
        + f'<section class="lv-panel lv-behav">{behaviour_panel_html(stream)}</section>'
        + f'<section class="lv-panel lv-review">{review_html(stream)}</section>'
        + '</div>'
        + f'<p class="lv-foot{" warn" if warn else ""}">{_e(source_note)}</p></div>')
