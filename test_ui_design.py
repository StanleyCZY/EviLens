"""Offline visual-system regression checks. No Gemini API key is required."""
from copy import deepcopy
from pathlib import Path
from PIL import Image
from streamlit.testing.v1 import AppTest
from ui_design import LIGHT, DARK


def _contrast(a, b):
    def lum(h):
        rgb = [int(h[i:i+2], 16) / 255 for i in (1, 3, 5)]
        return sum(w * (v / 12.92 if v <= .04045 else ((v + .055) / 1.055) ** 2.4)
                   for w, v in zip((.2126, .7152, .0722), rgb))
    lo, hi = sorted((lum(a), lum(b)))
    return (hi + .05) / (lo + .05)


def test_ui_palette_contrast_and_logo():
    for p in (LIGHT, DARK):
        for foreground, background in (
            ("text", "canvas"), ("text", "surface"), ("text", "input"),
            ("muted", "input"), ("muted", "sidebar"), ("on_accent", "accent"),
            ("highlight_text", "highlight"), ("teal", "teal_bg"),
            ("amber", "amber_bg"), ("red", "red_bg"),
        ):
            assert _contrast(p[foreground], p[background]) >= 4.5
        assert _contrast(p["input_line"], p["input"]) >= 3
    logo = Path(__file__).with_name("evilens_logo.png")
    with Image.open(logo) as im:
        assert im.size == (512, 512)
        im.verify()


def test_ui_review_sources_and_mode_switch_preserve_assessment():
    app = AppTest.from_file(str(Path(__file__).with_name("app.py")), default_timeout=60).run()
    assert not app.exception

    def button(label):
        return next(w for w in app.button if w.label == label)

    def css():
        return next(m.value for m in app.markdown if "--ev-input-line:" in m.value)

    next(w for w in app.selectbox if w.label == "Sample case").select("Translation Report")
    button("Load Sample").click().run()
    assert not app.exception
    button("Run Offline Demo").click().run()
    assert not app.exception and not app.error
    report = deepcopy(app.session_state["ev_report"])
    assert report["executive_summary"]["explained_days"] == 9
    assert report["executive_summary"]["unexplained_days"] == 21
    assert report["executive_summary"]["hearing_conflict"] == "Insufficient Information"
    assert any('role="img" aria-label="Explained: 9 days; Needs review: 0 days; Unexplained / unverified: 21 days"' in m.value for m in app.markdown)
    assert any("Read surrounding source text" in m.value and "<mark>" in m.value for m in app.markdown)
    assert any("Evidence library" == x.value for x in app.subheader)
    references = report["evidence_references"]
    source_select = next(w for w in app.selectbox if w.label == "Evidence reference")
    assert len(source_select.options) == len(references)
    # Source selection must not mutate the underlying assessment.
    source_select.select(list(references)[-1]).run()
    assert not app.exception
    assert app.session_state["ev_report"] == report
    initial_mode = app.session_state["ev_theme_mode"]
    for _ in range(2):
        app.button(key="ev_theme_toggle_btn").click().run()
        assert not app.exception and not app.error
        assert app.session_state["ev_report"] == report
        assert "[data-testid=\"stTextArea\"] textarea" in css()
        assert "var(--ev-input-line)" in css()
        assert "--ev-input:" + (DARK if app.session_state["ev_theme_mode"] == "dark" else LIGHT)["input"] in css()
    assert app.session_state["ev_theme_mode"] == initial_mode
    assert next(w for w in app.text_area if w.label == "Review remarks").placeholder.startswith("Record your reason")
    # Human review remains separate from the immutable baseline.
    next(w for w in app.text_input if w.label == "Reviewer name / initials").set_value("UX QA")
    next(w for w in app.selectbox if w.key and w.key.startswith("ev_review_") and w.key.endswith("_1")).select("needs_review")
    next(w for w in app.text_area if w.key and w.key.endswith("_1") and w.label == "Review remarks").set_value("Check the original filing log.")
    button("Save Human Review").click().run()
    assert not app.exception and not app.error
    reviewed = app.session_state["ev_report"]
    assert reviewed["delay_breakdown"] == report["delay_breakdown"]
    assert reviewed["executive_summary"] == report["executive_summary"]
    assert reviewed["human_review"]["reviewed_totals"]["needs_review"] == 21
