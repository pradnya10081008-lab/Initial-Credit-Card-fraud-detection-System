"""HTML building blocks for the dashboard (no Streamlit code, so they can be unit-tested).

Every function returns ONE line of HTML with no blank lines: Markdown ends an HTML block at a blank
line, which would break the layout. All text coming from data is escaped.
"""
from html import escape

SHIELD_SVG = ('<svg viewBox="0 0 24 24" width="20" height="20" aria-hidden="true">'
              '<path d="M12 2.2 20 5.4v5.9c0 4.9-3.3 9.2-8 10.6-4.7-1.4-8-5.7-8-10.6V5.4z" fill="currentColor"/>'
              '<path d="m8.6 12.2 2.4 2.4 4.5-4.9" fill="none" stroke="#0B1627" stroke-width="2" '
              'stroke-linecap="round" stroke-linejoin="round"/></svg>')


def _e(value) -> str:
    return escape(str(value), quote=True)


def clamp_pct(value) -> float:
    """A 0-1 share as a percentage limited to 0-100 (bad input becomes 0)."""
    try:
        return max(0.0, min(100.0, 100.0 * float(value)))
    except (TypeError, ValueError):
        return 0.0


def kpi_cards_html(items) -> str:
    """items: (label, value, note, tone) or (label, value, note, tone, bar_share_0_to_1)."""
    cards = []
    for item in items:
        label, value, note, tone = item[:4]
        bar = item[4] if len(item) > 4 else None
        css = "kpi-card" + (f" tone-{_e(tone)}" if tone else "")
        note_html = f'<div class="kpi-note">{_e(note)}</div>' if note else ""
        bar_html = f'<div class="kpi-bar"><span style="width:{clamp_pct(bar):.1f}%"></span></div>' if bar is not None else ""
        cards.append(f'<div class="{css}"><div class="kpi-label">{_e(label)}</div>'
                     f'<div class="kpi-value">{_e(value)}</div>{note_html}{bar_html}</div>')
    # five cards need a smaller minimum width to share one row on a laptop-sized screen
    style = ' style="--kpi-min:160px"' if len(cards) >= 5 else ""
    return f'<div class="kpi-grid"{style}>' + "".join(cards) + "</div>"


def pills_html(pills) -> str:
    """pills: list of (text, tone) with tone in good / warn / info / fraud."""
    return "".join(f'<span class="pill pill-{_e(tone)}"><i></i>{_e(text)}</span>' for text, tone in pills)


def header_html(crumb, title, subtitle, pills=()) -> str:
    return ('<div class="page-head"><div class="page-head-text">'
            f'<div class="crumb">{_e(crumb)}</div><h1 class="page-title">{_e(title)}</h1>'
            f'<p class="page-sub">{_e(subtitle)}</p></div>'
            f'<div class="pill-row">{pills_html(pills)}</div></div>')


def section_html(title, caption=None) -> str:
    cap = f'<p class="section-caption">{_e(caption)}</p>' if caption else ""
    return f'<div class="section-head"><div class="section-title">{_e(title)}</div>{cap}</div>'


def insight_cards_html(notes) -> str:
    cards = "".join(f'<div class="insight"><span class="insight-n">{i}</span><p>{_e(n)}</p></div>'
                    for i, n in enumerate(notes, start=1))
    return f'<div class="insight-grid">{cards}</div>'


def info_cards_html(items) -> str:
    """items: (title, text) pairs shown as a grid of small cards."""
    cards = "".join(f'<div class="info-card"><div class="info-title">{_e(t)}</div><p>{_e(x)}</p></div>'
                    for t, x in items)
    return f'<div class="info-grid">{cards}</div>'


def callout_html(text_html: str, tone="info") -> str:
    """`text_html` is trusted markup written in this project (it may contain <b>)."""
    return f'<div class="callout callout-{_e(tone)}">{text_html}</div>'


def verdict_html(result: dict) -> str:
    """The single-transaction result: verdict, probability and where the threshold sits."""
    fraud = result["predicted_class"] == 1
    prob = clamp_pct(result["fraud_probability"])
    thr = clamp_pct(result["threshold"])
    kind = "fraud" if fraud else "legit"
    badge = "Flagged for review" if fraud else "Passed"
    return (f'<div class="verdict verdict-{kind}"><div class="verdict-head">'
            f'<span class="verdict-badge">{badge}</span>'
            f'<span class="verdict-title">{_e(result["status"])}</span></div>'
            f'<div class="verdict-prob"><span class="verdict-num">{prob:.1f}%</span>'
            f'<span class="verdict-cap">estimated fraud probability</span></div>'
            f'<div class="gauge"><div class="gauge-fill" style="width:{max(prob, 0.8):.1f}%"></div>'
            f'<div class="gauge-marker" style="left:{thr:.1f}%"></div></div>'
            f'<div class="gauge-scale"><span>0%</span><span>decision threshold {thr:.0f}%</span><span>100%</span></div>'
            '<p class="verdict-note">A model estimate, not proof. A flagged transaction should be reviewed, '
            'not assumed to be fraud.</p></div>')


# ---- sidebar ----------------------------------------------------------------------------
def brand_html() -> str:
    return (f'<div class="brand"><div class="brand-mark">{SHIELD_SVG}</div><div>'
            '<div class="brand-name">Fraud Detection</div>'
            '<div class="brand-sub">Card transaction analytics</div></div></div>')


def nav_label_html() -> str:
    return '<div class="side-label">Navigation</div>'


def sidebar_status_html(model_name=None, threshold=None) -> str:
    if model_name:
        body = (f'<div class="side-status-row"><span class="dot dot-good"></span>Model ready</div>'
                f'<div class="side-status-main">{_e(model_name)}</div>'
                f'<div class="side-status-sub">Flags transactions at a probability of {float(threshold):.2f} or higher</div>')
    else:
        body = ('<div class="side-status-row"><span class="dot dot-warn"></span>Model not trained</div>'
                '<div class="side-status-sub">Run python -m src.train_model, then python -m src.evaluate_model</div>')
    return f'<div class="side-status">{body}</div>'


def disclaimer_html() -> str:
    return '<div class="side-disclaimer">Educational prototype. Not for real payment decisions.</div>'
