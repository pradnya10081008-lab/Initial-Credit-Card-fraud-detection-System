"""Tests for the HTML components and the stylesheet (no Streamlit or Plotly needed)."""
import re
import unittest
from html.parser import HTMLParser

from app import components as C
from app.theme import CSS

VOID = {"br", "img", "hr", "input", "meta", "link", "path"}


class _Balance(HTMLParser):
    """Checks that every opened tag is closed in the right order."""

    def __init__(self):
        super().__init__()
        self.stack, self.problems = [], []

    def handle_starttag(self, tag, attrs):
        if tag not in VOID:
            self.stack.append(tag)

    def handle_startendtag(self, tag, attrs):
        pass

    def handle_endtag(self, tag):
        if tag in VOID:
            return
        if not self.stack or self.stack[-1] != tag:
            self.problems.append(f"unexpected </{tag}> (open: {self.stack[-3:]})")
        else:
            self.stack.pop()


def assert_well_formed(test, html):
    p = _Balance()
    p.feed(html)
    test.assertEqual(p.problems, [], html[:120])
    test.assertEqual(p.stack, [], f"unclosed tags {p.stack}")
    test.assertNotIn("\n", html, "HTML must be one line: a blank line would end the Markdown HTML block")


class TestHtmlComponents(unittest.TestCase):
    def test_every_builder_returns_well_formed_single_line_html(self):
        result = {"predicted_class": 1, "fraud_probability": 0.873, "threshold": 0.46,
                  "status": "Potentially fraudulent transaction"}
        outputs = [
            C.kpi_cards_html([("Recall", "72.6%", "69 of 95", "good", 0.726), ("Fraud", "492", "Class 1", "fraud"),
                              ("Plain", "1", "", "")]),
            C.header_html("Crumb", "Title", "Subtitle", [("Model ready", "good"), ("Dataset", "info")]),
            C.section_html("Title", "caption"), C.section_html("No caption"),
            C.insight_cards_html(["one", "two"]), C.info_cards_html([("t", "x")]),
            C.callout_html("<b>bold</b> text"), C.verdict_html(result),
            C.verdict_html({**result, "predicted_class": 0, "fraud_probability": 0.01}),
            C.brand_html(), C.nav_label_html(), C.sidebar_status_html("Random Forest", 0.4608),
            C.sidebar_status_html(), C.disclaimer_html(), C.pills_html([("x", "warn")]),
        ]
        for html in outputs:
            with self.subTest(html=html[:60]):
                assert_well_formed(self, html)

    def test_text_from_data_is_escaped(self):
        evil = '<script>alert("x")</script>'
        for html in (C.kpi_cards_html([(evil, evil, evil, "good")]), C.section_html(evil, evil),
                     C.insight_cards_html([evil]), C.info_cards_html([(evil, evil)]),
                     C.header_html(evil, evil, evil, [(evil, "good")])):
            self.assertNotIn("<script>", html)
            self.assertIn("&lt;script&gt;", html)

    def test_percentages_are_clamped_and_bad_values_are_safe(self):
        self.assertEqual(C.clamp_pct(0.5), 50.0)
        self.assertEqual(C.clamp_pct(7), 100.0)
        self.assertEqual(C.clamp_pct(-3), 0.0)
        self.assertEqual(C.clamp_pct(None), 0.0)
        self.assertEqual(C.clamp_pct("abc"), 0.0)
        self.assertIn("width:100.0%", C.kpi_cards_html([("a", "b", "c", "", 5)]))

    def test_kpi_bar_only_when_requested(self):
        self.assertNotIn("kpi-bar", C.kpi_cards_html([("a", "b", "c", "")]))
        self.assertIn("kpi-bar", C.kpi_cards_html([("a", "b", "c", "", 0.3)]))

    def test_verdict_reflects_the_prediction(self):
        fraud = C.verdict_html({"predicted_class": 1, "fraud_probability": 0.873, "threshold": 0.46, "status": "Potentially fraudulent transaction"})
        legit = C.verdict_html({"predicted_class": 0, "fraud_probability": 0.012, "threshold": 0.46, "status": "Legitimate transaction"})
        self.assertIn("verdict-fraud", fraud); self.assertIn("87.3%", fraud); self.assertIn("left:46.0%", fraud)
        self.assertIn("Flagged for review", fraud)
        self.assertIn("verdict-legit", legit); self.assertIn("1.2%", legit); self.assertIn("Passed", legit)
        self.assertIn("not proof", fraud)  # the estimate is never presented as certainty

    def test_sidebar_status_for_missing_model_explains_what_to_run(self):
        self.assertIn("python -m src.train_model", C.sidebar_status_html())


class TestStylesheet(unittest.TestCase):
    def test_braces_balanced_and_variables_defined(self):
        self.assertEqual(CSS.count("{"), CSS.count("}"))
        used = set(re.findall(r"var\(--([a-z0-9-]+)\)", CSS))
        defined = set(re.findall(r"--([a-z0-9-]+)\s*:", CSS))
        self.assertEqual(used - defined, set())

    def test_every_class_the_components_emit_is_styled(self):
        emitted = set()
        samples = [C.kpi_cards_html([("a", "b", "c", "good", 0.5)]), C.header_html("c", "t", "s", [("x", "good")]),
                   C.section_html("t", "c"), C.insight_cards_html(["x"]),
                   C.info_cards_html([("t", "x")]), C.callout_html("x"), C.brand_html(), C.nav_label_html(),
                   C.sidebar_status_html("m", 0.5), C.sidebar_status_html(), C.disclaimer_html(),
                   C.verdict_html({"predicted_class": 1, "fraud_probability": .5, "threshold": .5, "status": "s"})]
        for html in samples:
            for group in re.findall(r'class="([^"]+)"', html):
                emitted.update(group.split())
        missing = sorted(c for c in emitted if f".{c}" not in CSS)
        self.assertEqual(missing, [])

    def test_responsive_rules_and_accessibility_basics(self):
        self.assertIn("@media (max-width: 640px)", CSS)
        self.assertIn("@media (max-width: 992px)", CSS)
        self.assertIn("minmax(", CSS)                      # self-wrapping grids
        self.assertIn("tabular-nums", CSS)                 # figures line up
        self.assertIn("focus-visible", CSS)                # keyboard focus is visible
        self.assertIn("system-ui", CSS)                    # fallback fonts if Google Fonts is unreachable

    def test_text_colours_have_enough_contrast(self):
        def lum(hex_):
            r, g, b = (int(hex_[i:i + 2], 16) / 255 for i in (1, 3, 5))
            f = lambda c: c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
            return 0.2126 * f(r) + 0.7152 * f(g) + 0.0722 * f(b)

        def ratio(a, b):
            la, lb = sorted((lum(a), lum(b)), reverse=True)
            return (la + 0.05) / (lb + 0.05)

        pairs = {"body text on canvas": ("#344054", "#F4F6F9"), "muted on white": ("#667085", "#FFFFFF"),
                 "heading on white": ("#101828", "#FFFFFF"), "fraud red on white": ("#D92D20", "#FFFFFF"),
                 "white on accent button": ("#FFFFFF", "#0E7C6B"), "sidebar text on ink": ("#C7D2E1", "#0B1627"),
                 "sidebar muted on ink": ("#8FA1B9", "#0B1627"), "white on selected nav": ("#FFFFFF", "#1D3453"),
                 "good pill": ("#067647", "#ECFDF3"), "warn pill": ("#B54708", "#FFFAEB")}
        for name, (fg, bg) in pairs.items():
            with self.subTest(pair=name):
                self.assertGreaterEqual(ratio(fg, bg), 4.5, f"{name}: {ratio(fg, bg):.2f}")


if __name__ == "__main__":
    unittest.main()
