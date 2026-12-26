"""The dashboard stylesheet.

Design direction: institutional financial analytics. A deep-ink sidebar, a cool grey canvas,
white cards with hairline borders, one teal accent, and red used ONLY for fraud/risk.
Numbers use tabular figures so columns of figures line up.

Streamlit's internal markup (data-testid values) changes between versions, so every rule that
targets it is cosmetic: if a selector stops matching, the widget simply keeps Streamlit's
default look. Nothing here affects behaviour.
"""

CSS = """
@import url('https://fonts.googleapis.com/css2?family=IBM+Plex+Sans:wght@400;500;600;700&display=swap');

:root {
  --ink: #0B1627; --ink-2: #13243B; --ink-3: #1D3453;
  --canvas: #F4F6F9; --surface: #FFFFFF; --line: #E4E7EC; --line-2: #D0D5DD;
  --text: #101828; --text-2: #344054; --muted: #667085;
  --accent: #0E7C6B; --accent-dark: #0A5F52; --accent-soft: #E6F4F1;
  --fraud: #D92D20; --fraud-soft: #FEF3F2;
  --warn: #B54708; --warn-soft: #FFFAEB;
  --ok: #067647; --ok-soft: #ECFDF3;
  --info: #3E4C9E; --info-soft: #EEF0FB;
  --radius: 12px;
  --shadow: 0 1px 2px rgba(16,24,40,.05), 0 1px 3px rgba(16,24,40,.07);
  --font: 'IBM Plex Sans', 'Segoe UI', system-ui, -apple-system, Helvetica, Arial, sans-serif;
}

/* ---------- base ---------- */
html, body, .stApp, [class*="css"], .stMarkdown, button, input, textarea, select {
  font-family: var(--font);
}
.stApp { background: var(--canvas); color: var(--text); }
.block-container { padding: 1.6rem 2.2rem 3.5rem; max-width: 1320px; }
header[data-testid="stHeader"] { background: transparent; }
#MainMenu, footer { visibility: hidden; }
p, li { color: var(--text-2); line-height: 1.6; }
a { color: var(--accent-dark); }
code { background: #EEF2F6; color: var(--text); border-radius: 4px; padding: 1px 5px; font-size: .88em; }
h1, h2, h3, h4 { font-family: var(--font) !important; color: var(--text); letter-spacing: -0.012em; }
h2 { font-size: 1.25rem !important; font-weight: 600 !important; }
h3 { font-size: 1.05rem !important; font-weight: 600 !important; }

/* ---------- page header ---------- */
.page-head { display: flex; justify-content: space-between; align-items: flex-end; gap: 1rem 2rem;
  flex-wrap: wrap; padding-bottom: 1.1rem; margin-bottom: 1.4rem; border-bottom: 1px solid var(--line); }
.page-head-text { min-width: 260px; flex: 1 1 420px; }
.crumb { font-size: .8rem; color: var(--muted); margin-bottom: .35rem; }
.page-title { font-size: 1.85rem; font-weight: 700; line-height: 1.2; margin: 0; padding: 0; color: var(--text); }
.page-sub { margin: .45rem 0 0 0; color: var(--muted); max-width: 70ch; font-size: .95rem; line-height: 1.55; }
.pill-row { display: flex; flex-wrap: wrap; gap: .45rem; }
.pill { display: inline-flex; align-items: center; gap: .45rem; font-size: .78rem; font-weight: 500;
  padding: .28rem .7rem; border-radius: 999px; border: 1px solid var(--line); background: var(--surface);
  color: var(--text-2); white-space: nowrap; }
.pill i { width: 7px; height: 7px; border-radius: 50%; background: var(--muted); display: inline-block; }
.pill-good { background: var(--ok-soft); border-color: #ABEFC6; color: var(--ok); } .pill-good i { background: #12B76A; }
.pill-warn { background: var(--warn-soft); border-color: #FEDF89; color: var(--warn); } .pill-warn i { background: #F79009; }
.pill-info { background: var(--info-soft); border-color: #D5D9F5; color: var(--info); } .pill-info i { background: #6172F3; }
.pill-fraud { background: var(--fraud-soft); border-color: #FECDCA; color: var(--fraud); } .pill-fraud i { background: var(--fraud); }

/* ---------- section headings ---------- */
.section-head { margin: 1.7rem 0 .8rem; }
.section-title { font-size: 1.08rem; font-weight: 600; color: var(--text); letter-spacing: -0.01em; }
.section-caption { margin: .2rem 0 0; font-size: .86rem; color: var(--muted); max-width: 75ch; }

/* ---------- KPI cards ---------- */
.kpi-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(var(--kpi-min, 190px), 1fr)); gap: .9rem; margin: .3rem 0 1.2rem; }
.kpi-card { background: var(--surface); border: 1px solid var(--line); border-radius: var(--radius);
  box-shadow: var(--shadow); padding: 1rem 1.15rem 1.05rem; position: relative; overflow: hidden; min-width: 0; }
.kpi-card::before { content: ""; position: absolute; left: 0; top: 0; bottom: 0; width: 3px; background: var(--line-2); }
.kpi-card.tone-good::before { background: var(--accent); }
.kpi-card.tone-fraud::before { background: var(--fraud); }
.kpi-card.tone-warn::before { background: #F79009; }
.kpi-card.tone-info::before { background: #6172F3; }
.kpi-label { font-size: .82rem; font-weight: 500; color: var(--muted); }
.kpi-value { font-size: 1.85rem; font-weight: 600; color: var(--text); line-height: 1.2; margin-top: .3rem;
  font-variant-numeric: lining-nums tabular-nums; letter-spacing: -0.02em; overflow-wrap: anywhere; }
.kpi-card.tone-fraud .kpi-value { color: var(--fraud); }
.kpi-note { font-size: .78rem; color: var(--muted); margin-top: .3rem; line-height: 1.4; }
.kpi-bar { height: 5px; border-radius: 3px; background: #EAECF0; margin-top: .7rem; overflow: hidden; }
.kpi-bar span { display: block; height: 100%; border-radius: 3px; background: var(--accent); }
.kpi-card.tone-fraud .kpi-bar span { background: var(--fraud); }

/* ---------- callouts, insights, info cards ---------- */
.callout { background: var(--surface); border: 1px solid var(--line); border-left: 4px solid var(--accent);
  border-radius: 8px; padding: .85rem 1.1rem; margin: .5rem 0 1.1rem; color: var(--text-2); font-size: .92rem; line-height: 1.55; }
.callout-warn { border-left-color: #F79009; background: var(--warn-soft); }
.callout-info { border-left-color: #6172F3; }
.callout b { color: var(--text); }
.insight-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(300px, 1fr)); gap: .8rem; margin: .4rem 0 1rem; }
.insight { display: flex; gap: .8rem; align-items: flex-start; background: var(--surface); border: 1px solid var(--line);
  border-radius: var(--radius); padding: .9rem 1rem; box-shadow: var(--shadow); }
.insight p { margin: 0; font-size: .88rem; line-height: 1.55; }
.insight-n { flex: 0 0 26px; height: 26px; border-radius: 50%; background: var(--accent-soft); color: var(--accent-dark);
  font-size: .8rem; font-weight: 600; display: inline-flex; align-items: center; justify-content: center; }
.info-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(230px, 1fr)); gap: .85rem; margin: .4rem 0 1rem; }
.info-card { background: var(--surface); border: 1px solid var(--line); border-radius: var(--radius); padding: 1rem 1.1rem; box-shadow: var(--shadow); }
.info-title { font-weight: 600; color: var(--text); margin-bottom: .25rem; }
.info-card p { margin: 0; font-size: .88rem; color: var(--muted); line-height: 1.55; }


/* ---------- verdict card (single transaction) ---------- */
.verdict { background: var(--surface); border: 1px solid var(--line); border-top: 5px solid var(--accent); border-radius: var(--radius);
  box-shadow: var(--shadow); padding: 1.2rem 1.4rem 1.1rem; margin: 1rem 0; }
.verdict-fraud { border-top-color: var(--fraud); }
.verdict-head { display: flex; flex-wrap: wrap; align-items: center; gap: .7rem; }
.verdict-badge { font-size: .76rem; font-weight: 600; padding: .22rem .6rem; border-radius: 6px; background: var(--ok-soft); color: var(--ok); }
.verdict-fraud .verdict-badge { background: var(--fraud-soft); color: var(--fraud); }
.verdict-title { font-size: 1.25rem; font-weight: 600; color: var(--text); letter-spacing: -0.01em; }
.verdict-prob { display: flex; align-items: baseline; gap: .6rem; margin: .8rem 0 .5rem; flex-wrap: wrap; }
.verdict-num { font-size: 2.6rem; font-weight: 700; color: var(--text); line-height: 1; font-variant-numeric: lining-nums tabular-nums; letter-spacing: -0.03em; }
.verdict-fraud .verdict-num { color: var(--fraud); }
.verdict-cap { color: var(--muted); font-size: .88rem; }
.gauge { position: relative; height: 10px; background: #EAECF0; border-radius: 5px; margin: .5rem 0 .35rem; }
.gauge-fill { height: 10px; border-radius: 5px; background: var(--accent); }
.verdict-fraud .gauge-fill { background: var(--fraud); }
.gauge-marker { position: absolute; top: -5px; width: 3px; height: 20px; background: var(--text); border-radius: 2px; transform: translateX(-1px); }
.gauge-scale { display: flex; justify-content: space-between; gap: .5rem; font-size: .76rem; color: var(--muted); }
.verdict-note { margin: .8rem 0 0; font-size: .84rem; color: var(--muted); }

/* ---------- Streamlit widgets ---------- */
div[data-testid="stPlotlyChart"], div[data-testid="stDataFrame"], div[data-testid="stExpander"] {
  background: var(--surface); border: 1px solid var(--line); border-radius: var(--radius); box-shadow: var(--shadow); overflow: hidden; }
div[data-testid="stPlotlyChart"] { padding: .35rem .5rem .1rem; }
div[data-testid="stExpander"] details { border: none; }
div[data-testid="stAlert"] { border-radius: 10px; }
.stButton > button, .stDownloadButton > button {
  border-radius: 8px; font-weight: 500; border: 1px solid var(--line-2); background: var(--surface); color: var(--text);
  padding: .5rem 1rem; box-shadow: 0 1px 2px rgba(16,24,40,.05); transition: border-color .15s, background .15s; }
.stButton > button:hover, .stDownloadButton > button:hover { border-color: var(--accent); color: var(--accent-dark); }
.stButton > button[kind="primary"], .stDownloadButton > button[kind="primary"],
.stButton > button[data-testid="stBaseButton-primary"], .stDownloadButton > button[data-testid="stBaseButton-primary"] {
  background: var(--accent); border-color: var(--accent); color: #fff; }
.stButton > button[kind="primary"]:hover, .stDownloadButton > button[kind="primary"]:hover,
.stButton > button[data-testid="stBaseButton-primary"]:hover, .stDownloadButton > button[data-testid="stBaseButton-primary"]:hover {
  background: var(--accent-dark); border-color: var(--accent-dark); color: #fff; }
/* Newer Streamlit wraps button labels in <p>; without this the label keeps the dark body-text colour. */
.stButton > button[kind="primary"] *, .stDownloadButton > button[kind="primary"] *,
.stButton > button[data-testid="stBaseButton-primary"] *, .stDownloadButton > button[data-testid="stBaseButton-primary"] * {
  color: #fff !important; }
.stButton > button:focus-visible, .stDownloadButton > button:focus-visible { outline: 2px solid var(--accent); outline-offset: 2px; }
div[data-baseweb="tab-list"] { gap: .35rem; border-bottom: 1px solid var(--line); }
button[data-baseweb="tab"] { font-weight: 500; color: var(--muted); padding: .55rem .9rem; background: transparent; }
button[data-baseweb="tab"][aria-selected="true"] { color: var(--text); font-weight: 600; }
div[data-baseweb="tab-highlight"] { background-color: var(--accent) !important; height: 3px !important; }
section[data-testid="stFileUploaderDropzone"], div[data-testid="stFileUploadDropzone"] {
  background: var(--surface); border: 1.5px dashed var(--line-2); border-radius: var(--radius); }
div[data-testid="stNumberInput"] input { font-variant-numeric: tabular-nums; }
label[data-testid="stWidgetLabel"] p { font-size: .84rem; font-weight: 500; color: var(--text-2); }

/* ---------- sidebar ---------- */
section[data-testid="stSidebar"] { background: var(--ink); border-right: 1px solid var(--ink-3); }
section[data-testid="stSidebar"] * { color: #C7D2E1; }
section[data-testid="stSidebar"] div[data-testid="stSidebarContent"] { padding-top: .5rem; }
/* Use a familiar three-line menu for the collapsed sidebar toggle. */
button[aria-label="Expand sidebar"] { display: flex; align-items: center; justify-content: center; }
button[aria-label="Expand sidebar"] > span { display: none; }
button[aria-label="Expand sidebar"]::after {
  content: ""; display: block; width: 16px; height: 12px;
  background: linear-gradient(currentColor, currentColor) 0 0 / 100% 2px no-repeat,
              linear-gradient(currentColor, currentColor) 0 5px / 100% 2px no-repeat,
              linear-gradient(currentColor, currentColor) 0 10px / 100% 2px no-repeat;
}
.brand { display: flex; align-items: center; gap: .75rem; padding: .4rem .2rem 1.2rem; margin-bottom: .8rem; border-bottom: 1px solid var(--ink-3); }
.brand-mark { width: 38px; height: 38px; border-radius: 10px; background: linear-gradient(135deg, #12B8A0, #0E7C6B);
  display: flex; align-items: center; justify-content: center; flex: 0 0 38px; }
section[data-testid="stSidebar"] .brand-mark svg, section[data-testid="stSidebar"] .brand-mark svg * { color: #fff; fill: #fff; }
section[data-testid="stSidebar"] .brand-mark svg path:last-child { fill: none; stroke: #0E7C6B; }
section[data-testid="stSidebar"] .brand-name { color: #FFFFFF; font-weight: 600; font-size: 1.02rem; letter-spacing: -0.01em; }
.brand-sub { font-size: .76rem; color: #8FA1B9; }
section[data-testid="stSidebar"] .side-label { font-size: .74rem; color: #7F93AD; margin: .4rem .3rem .45rem; font-weight: 500; }
section[data-testid="stSidebar"] div[role="radiogroup"] { gap: .15rem; }
section[data-testid="stSidebar"] div[role="radiogroup"] label[data-baseweb="radio"] {
  width: 100%; padding: .55rem .75rem; border-radius: 8px; margin: 0; border-left: 3px solid transparent; cursor: pointer; transition: background .12s; }
section[data-testid="stSidebar"] div[role="radiogroup"] label[data-baseweb="radio"] > div:first-child { display: none; }
section[data-testid="stSidebar"] div[role="radiogroup"] label[data-baseweb="radio"]:hover { background: var(--ink-2); }
section[data-testid="stSidebar"] div[role="radiogroup"] label[data-baseweb="radio"]:has(input:checked) {
  background: var(--ink-3); border-left-color: #2DD4BF; }
section[data-testid="stSidebar"] div[role="radiogroup"] label[data-baseweb="radio"]:has(input:checked) * { color: #FFFFFF; font-weight: 600; }
section[data-testid="stSidebar"] div[role="radiogroup"] label[data-baseweb="radio"] p { font-size: .93rem; }
.side-status { margin-top: 1.4rem; padding: .85rem .95rem; background: var(--ink-2); border: 1px solid var(--ink-3); border-radius: 10px; }
.side-status-row { display: flex; align-items: center; gap: .5rem; font-size: .8rem; color: #AFC0D6; }
.dot { width: 8px; height: 8px; border-radius: 50%; display: inline-block; }
.dot-good { background: #32D583; } .dot-warn { background: #F79009; }
section[data-testid="stSidebar"] .side-status-main { color: #FFFFFF; font-weight: 600; margin: .35rem 0 .15rem; }
.side-status-sub { font-size: .76rem; color: #8FA1B9; line-height: 1.45; }
.side-disclaimer { margin-top: 1rem; font-size: .74rem; color: #7F93AD; line-height: 1.5; padding: 0 .2rem; }

/* ---------- responsive ---------- */
@media (max-width: 992px) {
  .block-container { padding: 1.2rem 1.2rem 3rem; }
  .page-title { font-size: 1.6rem; }
}
@media (max-width: 640px) {
  .block-container { padding: 1rem .85rem 2.5rem; }
  .page-title { font-size: 1.4rem; }
  .page-head { align-items: flex-start; }
  .kpi-grid { grid-template-columns: repeat(auto-fit, minmax(150px, 1fr)); gap: .65rem; }
  .kpi-value { font-size: 1.45rem; }
  .verdict-num { font-size: 2.1rem; }
  .insight-grid, .info-grid { grid-template-columns: 1fr; }
}
"""
