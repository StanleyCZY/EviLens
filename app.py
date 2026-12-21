import base64
import io
import os
from pathlib import Path
from dotenv import load_dotenv
import streamlit as st
from exporters import build_json_report, build_markdown_report
from kb_evidence import VERIFIED_AUTHORITIES
from prompts import CORE_PRINCIPLE, NEUTRAL_DISCLAIMER, PRODUCT_SUBTITLE, PRODUCT_TITLE
from services import (
    analyze_late_evidence,
    assess_document_relevance,
    build_smart_excerpt,
    compute_delay_days,
    extract_case_fields_from_text,
    safe_text,
)

load_dotenv()

st.set_page_config(page_title=PRODUCT_TITLE, layout="wide")

LOGO_PATH = Path(__file__).resolve().parent / "evilens_logo.png"


def _logo_data_uri(path: Path) -> str:
    if not path.exists():
        return ""
    encoded = base64.b64encode(path.read_bytes()).decode("ascii")
    return f"data:image/png;base64,{encoded}"


def _detect_default_theme_mode() -> str:
    config_path = Path(__file__).resolve().parent / ".streamlit" / "config.toml"
    if config_path.exists():
        content = config_path.read_text(encoding="utf-8", errors="ignore").lower()
        if 'base = "light"' in content or "base = 'light'" in content:
            return "light"
        if 'base = "dark"' in content or "base = 'dark'" in content:
            return "dark"
    try:
        theme_obj = getattr(st.context, "theme", None)
        mode = getattr(theme_obj, "type", None)
        if mode in ("light", "dark"):
            return mode
    except Exception:
        pass
    return "light"


def apply_examiner_theme(mode: str) -> None:
    if mode == "light":
        palette = {
            "app_bg": "linear-gradient(180deg, #F5F7FB 0%, #EBF0F7 100%)",
            "sidebar_bg": "linear-gradient(180deg, #FFFFFF 0%, #F4F7FB 100%)",
            "sidebar_border": "rgba(15, 23, 42, 0.18)",
            "text_primary": "#0F172A",
            "text_secondary": "#1E293B",
            "text_muted": "#475569",
            "accent_link": "#1E3A8A",
            "guardrail_text": "#1E3A8A",
            "hero_bg": "linear-gradient(135deg, #FFFFFF 0%, #EFF6FF 62%, #F8FAFC 100%)",
            "hero_border": "rgba(30, 58, 138, 0.16)",
            "hero_shadow": "0 18px 40px rgba(15, 23, 42, 0.07)",
            "kicker_bg": "rgba(180, 83, 9, 0.09)",
            "kicker_border": "rgba(180, 83, 9, 0.24)",
            "kicker_text": "#92400E",
            "card_bg": "#FFFFFF",
            "card_border": "rgba(15, 23, 42, 0.12)",
            "card_shadow": "0 8px 22px rgba(15, 23, 42, 0.05)",
            "step_bg": "#FFFFFF",
            "step_border": "rgba(15, 23, 42, 0.12)",
            "input_bg": "#FFFFFF",
            "input_border": "#CBD5E1",
            "input_focus_bg": "#FFFFFF",
            "input_focus_border": "#2563EB",
            "input_focus_ring": "rgba(37, 99, 235, 0.16)",
            "input_text": "#0F172A",
            "placeholder_text": "#64748B",
            "stepper_btn_bg": "#FFFFFF",
            "dropzone_bg": "#FFFFFF",
            "dropzone_border": "#94A3B8",
            "primary_btn_bg": "#1D4ED8",
            "primary_btn_hover_bg": "#1E40AF",
            "primary_btn_text": "#FFFFFF",
            "secondary_btn_bg": "#FFFFFF",
            "secondary_btn_hover_bg": "#EFF6FF",
            "secondary_btn_border": "#CBD5E1",
            "disabled_btn_bg": "#CBD5E1",
            "disabled_btn_border": "#94A3B8",
            "disabled_btn_text": "#475569",
            "pill_ok_bg": "rgba(22, 163, 74, 0.12)",
            "pill_ok_text": "#166534",
            "pill_ok_border": "rgba(22, 163, 74, 0.30)",
            "pill_warn_bg": "rgba(217, 119, 6, 0.14)",
            "pill_warn_text": "#92400E",
            "pill_warn_border": "rgba(217, 119, 6, 0.32)",
            "mode_chip_bg": "rgba(30, 58, 138, 0.08)",
            "mode_chip_border": "rgba(30, 58, 138, 0.22)",
            "mode_chip_text": "#1E3A8A",
            "spinner_color": "#0F172A",
            "spinner_track": "rgba(15, 23, 42, 0.22)",
            "alert_ok_bg": "#DCFCE7",
            "alert_ok_border": "#86EFAC",
            "alert_ok_text": "#14532D",
            "alert_warn_bg": "#FEF3C7",
            "alert_warn_border": "#FCD34D",
            "alert_warn_text": "#78350F",
            "alert_err_bg": "#FEE2E2",
            "alert_err_border": "#FCA5A5",
            "alert_err_text": "#7F1D1D",
        }
    else:
        palette = {
            "app_bg": (
                "radial-gradient(950px 460px at 85% -5%, rgba(37, 99, 235, 0.24), transparent 60%),"
                "radial-gradient(720px 380px at 12% 10%, rgba(212, 175, 55, 0.09), transparent 55%),"
                "linear-gradient(180deg, #0B1220 0%, #070B14 100%)"
            ),
            "sidebar_bg": "linear-gradient(180deg, #0E1626 0%, #0A101C 100%)",
            "sidebar_border": "rgba(148, 163, 184, 0.22)",
            "text_primary": "#F8FAFC",
            "text_secondary": "#CBD5E1",
            "text_muted": "#94A3B8",
            "accent_link": "#60A5FA",
            "guardrail_text": "#93C5FD",
            "hero_bg": "linear-gradient(135deg, rgba(15, 23, 42, 0.96) 0%, rgba(23, 39, 73, 0.92) 65%, rgba(15, 23, 42, 0.98) 100%)",
            "hero_border": "rgba(148, 163, 184, 0.24)",
            "hero_shadow": "0 24px 52px rgba(0, 0, 0, 0.45), inset 0 1px 0 rgba(255, 255, 255, 0.06)",
            "kicker_bg": "rgba(212, 175, 55, 0.14)",
            "kicker_border": "rgba(212, 175, 55, 0.36)",
            "kicker_text": "#FDE68A",
            "card_bg": "rgba(15, 23, 42, 0.88)",
            "card_border": "rgba(148, 163, 184, 0.18)",
            "card_shadow": "0 12px 28px rgba(0, 0, 0, 0.28)",
            "step_bg": "rgba(15, 23, 42, 0.78)",
            "step_border": "rgba(148, 163, 184, 0.18)",
            "input_bg": "rgba(15, 25, 46, 0.82)",
            "input_border": "rgba(148, 163, 184, 0.34)",
            "input_focus_bg": "rgba(23, 39, 73, 0.96)",
            "input_focus_border": "#60A5FA",
            "input_focus_ring": "rgba(96, 165, 250, 0.22)",
            "input_text": "#F8FAFC",
            "placeholder_text": "#94A3B8",
            "stepper_btn_bg": "rgba(15, 25, 46, 0.92)",
            "dropzone_bg": "rgba(15, 25, 46, 0.82)",
            "dropzone_border": "rgba(148, 163, 184, 0.34)",
            "primary_btn_bg": "#2563EB",
            "primary_btn_hover_bg": "#1D4ED8",
            "primary_btn_text": "#FFFFFF",
            "secondary_btn_bg": "rgba(30, 41, 59, 0.82)",
            "secondary_btn_hover_bg": "rgba(51, 65, 85, 0.92)",
            "secondary_btn_border": "rgba(148, 163, 184, 0.32)",
            "disabled_btn_bg": "rgba(51, 65, 85, 0.55)",
            "disabled_btn_border": "rgba(148, 163, 184, 0.22)",
            "disabled_btn_text": "rgba(203, 213, 225, 0.55)",
            "pill_ok_bg": "rgba(22, 163, 74, 0.18)",
            "pill_ok_text": "#86EFAC",
            "pill_ok_border": "rgba(74, 222, 128, 0.35)",
            "pill_warn_bg": "rgba(217, 119, 6, 0.18)",
            "pill_warn_text": "#FDE68A",
            "pill_warn_border": "rgba(251, 191, 36, 0.35)",
            "mode_chip_bg": "rgba(59, 130, 246, 0.14)",
            "mode_chip_border": "rgba(96, 165, 250, 0.35)",
            "mode_chip_text": "#93C5FD",
            "spinner_color": "#60A5FA",
            "spinner_track": "rgba(96, 165, 250, 0.24)",
            "alert_ok_bg": "rgba(22, 163, 74, 0.18)",
            "alert_ok_border": "rgba(74, 222, 128, 0.35)",
            "alert_ok_text": "#F8FAFC",
            "alert_warn_bg": "rgba(217, 119, 6, 0.20)",
            "alert_warn_border": "rgba(251, 191, 36, 0.40)",
            "alert_warn_text": "#FEF3C7",
            "alert_err_bg": "rgba(220, 38, 38, 0.22)",
            "alert_err_border": "rgba(248, 113, 113, 0.45)",
            "alert_err_text": "#FEE2E2",
        }

    color_scheme = "light" if mode == "light" else "dark"

    st.markdown(
        f"""
        <style>
        .stApp, [data-testid="stAppViewContainer"], [data-testid="stHeader"] {{
            background: {palette["app_bg"]} !important;
            color: {palette["text_primary"]} !important;
            color-scheme: {color_scheme} !important;
        }}
        [data-testid="stHeader"] {{
            background: transparent !important;
        }}
        [data-testid="stSidebar"], [data-testid="stSidebar"] > div {{
            background: {palette["sidebar_bg"]} !important;
            border-right: 1px solid {palette["sidebar_border"]} !important;
            color: {palette["text_primary"]} !important;
            color-scheme: {color_scheme} !important;
        }}
        [data-testid="stSidebar"] label,
        [data-testid="stSidebar"] .stMarkdown,
        [data-testid="stSidebar"] .stCaption,
        [data-testid="stSidebar"] summary {{
            color: {palette["text_primary"]} !important;
        }}
        [data-testid="stSidebar"] a {{
            color: {palette["accent_link"]} !important;
            font-weight: 600;
        }}
        [data-testid="stSidebar"] hr,
        [data-testid="stDivider"],
        [data-testid="stDivider"] hr {{
            border: none !important;
            border-top: 1px solid {palette["sidebar_border"]} !important;
            background: transparent !important;
            opacity: 1 !important;
            height: 1px !important;
            margin: 14px 0 !important;
        }}
        .block-container {{
            padding-top: 2.0rem !important;
            padding-bottom: 3.5rem !important;
            max-width: 1320px !important;
        }}
        h1, h2, h3, .stMarkdown h1, .stMarkdown h2, .stMarkdown h3 {{
            letter-spacing: -0.025em !important;
            color: {palette["text_primary"]} !important;
        }}
        label, .stTextInput label, .stTextArea label, .stNumberInput label,
        .stFileUploader label, .stCheckbox label {{
            color: {palette["text_secondary"]} !important;
            font-weight: 600 !important;
        }}
        [data-testid="stCaptionContainer"], .stCaption {{
            color: {palette["text_muted"]} !important;
        }}

        /* Checkbox box styling */
        [data-testid="stCheckbox"] label span[data-baseweb="checkbox"] > div,
        [data-testid="stCheckbox"] [role="checkbox"] {{
            background-color: #FFFFFF !important;
            border-color: #475569 !important;
            border-radius: 6px !important;
        }}
        [data-testid="stCheckbox"] [aria-checked="true"] {{
            background-color: #1D4ED8 !important;
            border-color: #1D4ED8 !important;
        }}

        /* Unified single-border styling for inputs and text areas */
        [data-testid="stTextInput"],
        [data-testid="stTextArea"],
        [data-testid="stNumberInput"] {{
            color-scheme: {color_scheme} !important;
        }}
        [data-testid="stTextInput"] [data-testid="stTextInputRootElement"],
        [data-testid="stNumberInput"] [data-testid="stNumberInputContainer"],
        [data-testid="stTextArea"] [data-baseweb="textarea"] {{
            background: {palette["dropzone_bg"]} !important;
            background-color: {palette["dropzone_bg"]} !important;
            border: 1px solid {palette["input_border"]} !important;
            border-radius: 12px !important;
            box-shadow: none !important;
            outline: none !important;
            overflow: hidden !important;
            transition: border-color 0.15s ease, box-shadow 0.15s ease !important;
        }}
        [data-testid="stTextArea"] > div,
        [data-testid="stTextArea"] > div > div,
        [data-testid="stTextArea"] [data-baseweb="base-input"],
        [data-testid="stTextInput"] [data-baseweb="base-input"],
        [data-testid="stTextInput"] [data-baseweb="input"],
        [data-testid="stNumberInput"] [data-baseweb="base-input"],
        [data-testid="stNumberInput"] [data-baseweb="input"],
        [data-testid="stTextArea"] [data-baseweb="textarea"] > div {{
            background: transparent !important;
            background-color: transparent !important;
            border: none !important;
            box-shadow: none !important;
            outline: none !important;
        }}
        [data-testid="stTextInput"] input,
        [data-testid="stNumberInput"] input {{
            background: transparent !important;
            background-color: transparent !important;
            color: {palette["input_text"]} !important;
            -webkit-text-fill-color: {palette["input_text"]} !important;
            border: none !important;
            box-shadow: none !important;
            outline: none !important;
        }}
        [data-testid="stTextArea"] textarea {{
            background: {palette["dropzone_bg"]} !important;
            background-color: {palette["dropzone_bg"]} !important;
            color: {palette["input_text"]} !important;
            -webkit-text-fill-color: {palette["input_text"]} !important;
            border: none !important;
            box-shadow: none !important;
            outline: none !important;
        }}
        [data-testid="stTextInput"] input:-webkit-autofill,
        [data-testid="stTextInput"] input:-webkit-autofill:focus,
        [data-testid="stTextArea"] textarea:-webkit-autofill,
        [data-testid="stTextArea"] textarea:-webkit-autofill:focus {{
            -webkit-box-shadow: 0 0 0 1000px {palette["dropzone_bg"]} inset !important;
            -webkit-text-fill-color: {palette["input_text"]} !important;
        }}
        [data-testid="stTextInput"] input::placeholder,
        [data-testid="stTextArea"] textarea::placeholder {{
            color: {palette["placeholder_text"]} !important;
            -webkit-text-fill-color: {palette["placeholder_text"]} !important;
        }}
        [data-testid="stTextInput"] [data-testid="InputInstructions"],
        [data-testid="stTextArea"] [data-testid="InputInstructions"] {{
            color: {palette["placeholder_text"]} !important;
        }}
        [data-testid="stTextInput"] [data-testid="stTextInputRootElement"]:focus-within,
        [data-testid="stNumberInput"] [data-baseweb="base-input"]:focus-within,
        [data-testid="stTextArea"] [data-baseweb="textarea"]:focus-within {{
            background: {palette["input_focus_bg"]} !important;
            background-color: {palette["input_focus_bg"]} !important;
            border-color: {palette["input_focus_border"]} !important;
            box-shadow: 0 0 0 3px {palette["input_focus_ring"]} !important;
            outline: none !important;
        }}
        [data-testid="stNumberInputStepDown"],
        [data-testid="stNumberInputStepUp"] {{
            background: {palette["stepper_btn_bg"]} !important;
            background-color: {palette["stepper_btn_bg"]} !important;
            color: {palette["text_primary"]} !important;
            border-left: 1px solid {palette["dropzone_border"]} !important;
        }}

        [data-testid="stTextInput"] input::-ms-reveal,
        [data-testid="stTextInput"] input::-ms-clear,
        [data-testid="stTextInput"] input::-webkit-credentials-auto-fill-button,
        [data-testid="stTextInput"] input::-webkit-password-toggle-button {{
            display: none !important;
            -webkit-appearance: none !important;
        }}
        [data-testid="stTextInput"] button,
        [data-testid="stTextInput"] button svg,
        [data-testid="stTextInput"] [data-baseweb="input"] button,
        [data-testid="stTextInput"] [data-baseweb="input"] button svg {{
            color: {palette["text_primary"]} !important;
            fill: currentColor !important;
            opacity: 0.92 !important;
        }}

        /* File uploader dropzone: scope theme colors ONLY to empty dropzone & instructions,
           so they NEVER leak into the uploaded file chip in Streamlit 1.56+ */
        [data-testid="stFileUploaderDropzone"] {{
            background-color: {palette["dropzone_bg"]} !important;
            border: 1.5px dashed {palette["dropzone_border"]} !important;
            border-radius: 12px !important;
            padding: 14px 18px !important;
            margin-top: 8px !important;
        }}
        [data-testid="stFileUploaderDropzoneInstructions"],
        [data-testid="stFileUploaderDropzoneInstructions"] span,
        [data-testid="stFileUploaderDropzoneInstructions"] small,
        [data-testid="stFileUploaderDropzoneInstructions"] div,
        [data-testid="stFileUploaderDropzoneInstructions"] svg {{
            color: {palette["text_secondary"]} !important;
            fill: currentColor !important;
        }}
        [data-testid="stFileUploaderDropzone"] [data-testid="stBaseButton-secondary"] {{
            background-color: {palette["secondary_btn_bg"]} !important;
            color: {palette["text_primary"]} !important;
            -webkit-text-fill-color: {palette["text_primary"]} !important;
            border: 1px solid {palette["secondary_btn_border"]} !important;
            border-radius: 8px !important;
            min-height: 36px !important;
            padding: 4px 14px !important;
        }}
        [data-testid="stFileUploader"] button[aria-label*="Add"],
        [data-testid="stFileUploader"] button[title*="Add"] {{
            display: none !important;
        }}

        /* Uploaded file chip (legacy stFileUploaderFile AND redesigned chip inside dropzone):
           ALWAYS white background + dark ink + dark symbols in BOTH Light & Dark modes */
        [data-testid="stFileUploader"] [data-testid="stFileUploaderFile"],
        [data-testid="stFileUploader"] [data-testid="stFileUploaderFile"] :not(svg):not(path):not(circle):not(rect):not(line):not(polygon),
        [data-testid="stFileUploader"] [data-testid="stFileUploaderDropzone"] li,
        [data-testid="stFileUploader"] [data-testid="stFileUploaderDropzone"] li :not(svg):not(path):not(circle):not(rect):not(line):not(polygon),
        [data-testid="stFileUploader"] [data-testid="stFileUploaderDropzone"] [role="listitem"],
        [data-testid="stFileUploader"] [data-testid="stFileUploaderDropzone"] [role="listitem"] :not(svg):not(path):not(circle):not(rect):not(line):not(polygon),
        [data-testid="stFileUploader"] [data-testid="stFileUploaderDropzone"] [data-testid*="FileName"],
        [data-testid="stFileUploader"] [data-testid="stFileUploaderDropzone"] [data-testid*="FileSize"],
        [data-testid="stFileUploader"] [data-testid="stFileUploaderDropzone"] [data-testid*="FileData"],
        [data-testid="stFileUploader"] [data-testid="stFileUploaderDropzone"] [data-testid*="Chip"] {{
            background: #FFFFFF !important;
            background-color: #FFFFFF !important;
            color: #0F172A !important;
            -webkit-text-fill-color: #0F172A !important;
            opacity: 1 !important;
        }}
        [data-testid="stFileUploader"] [data-testid="stFileUploaderFile"],
        [data-testid="stFileUploader"] [data-testid="stFileUploaderDropzone"] li,
        [data-testid="stFileUploader"] [data-testid="stFileUploaderDropzone"] [role="listitem"] {{
            border: 1px solid #CBD5E1 !important;
            border-radius: 12px !important;
            padding: 6px 10px !important;
            box-shadow: none !important;
        }}

        /* Left document icon container inside chip (excludes empty dropzone instructions) */
        [data-testid="stFileUploader"] [data-testid="stFileUploaderDropzone"] [data-testid*="FileIcon"],
        [data-testid="stFileUploader"] [data-testid="stFileUploaderFile"] > div:first-child,
        [data-testid="stFileUploader"] [data-testid="stFileUploaderDropzone"] li > div:first-child,
        [data-testid="stFileUploader"] [data-testid="stFileUploaderDropzone"] [role="listitem"] > div:first-child,
        [data-testid="stFileUploader"] [data-testid="stFileUploaderDropzone"] div:not([data-testid="stFileUploaderDropzoneInstructions"]):not([data-testid="stFileUploaderDropzoneInstructions"] *):has(> svg),
        [data-testid="stFileUploader"] [data-testid="stFileUploaderDropzone"] span:not([data-testid="stFileUploaderDropzoneInstructions"]):not([data-testid="stFileUploaderDropzoneInstructions"] *):has(> svg) {{
            background: #FFFFFF !important;
            background-color: #FFFFFF !important;
            color: #0F172A !important;
            -webkit-text-fill-color: #0F172A !important;
            border: 1px solid #CBD5E1 !important;
            border-radius: 8px !important;
            opacity: 1 !important;
        }}

        /* Delete/Remove (×) button inside uploaded file chip */
        [data-testid="stFileUploader"] [data-testid="stFileUploaderFile"] button,
        [data-testid="stFileUploader"] [data-testid="stFileUploaderDropzone"] li button,
        [data-testid="stFileUploader"] [data-testid="stFileUploaderDropzone"] [role="listitem"] button,
        [data-testid="stFileUploader"] [data-testid="stFileUploaderDropzone"] [data-testid*="Delete"] button,
        [data-testid="stFileUploader"] [data-testid="stFileUploaderDropzone"] [data-testid*="Remove"] button,
        [data-testid="stFileUploader"] [data-testid="stFileUploaderDropzone"] button[aria-label*="Remove"],
        [data-testid="stFileUploader"] [data-testid="stFileUploaderDropzone"] button[aria-label*="Delete"],
        [data-testid="stFileUploader"] [data-testid="stFileUploaderDropzone"] button[aria-label*="Clear"],
        [data-testid="stFileUploader"] [data-testid="stFileUploaderDropzone"] button[title*="Remove"],
        [data-testid="stFileUploader"] [data-testid="stFileUploaderDropzone"] button[title*="Delete"],
        [data-testid="stFileUploader"] [data-testid="stFileUploaderDropzone"] button[data-testid="stBaseButton-minimal"],
        [data-testid="stFileUploader"] [data-testid="stFileUploaderDropzone"] button[data-testid="stBaseButton-tertiary"],
        [data-testid="stFileUploader"] [data-testid="stFileUploaderDropzone"] button:has(svg) {{
            background: #FFFFFF !important;
            background-color: #FFFFFF !important;
            color: #0F172A !important;
            -webkit-text-fill-color: #0F172A !important;
            border: 1px solid #CBD5E1 !important;
            border-radius: 8px !important;
            min-height: 32px !important;
            padding: 4px 8px !important;
            box-shadow: none !important;
            opacity: 1 !important;
        }}
        [data-testid="stFileUploader"] [data-testid="stFileUploaderFile"] button span,
        [data-testid="stFileUploader"] [data-testid="stFileUploaderDropzone"] li button span,
        [data-testid="stFileUploader"] [data-testid="stFileUploaderDropzone"] button[aria-label*="Remove"] span,
        [data-testid="stFileUploader"] [data-testid="stFileUploaderDropzone"] button[aria-label*="Delete"] span,
        [data-testid="stFileUploader"] [data-testid="stFileUploaderDropzone"] button:has(svg) span {{
            background: transparent !important;
            border: none !important;
            color: #0F172A !important;
            -webkit-text-fill-color: #0F172A !important;
            opacity: 1 !important;
        }}
        /* Use fill: currentColor so circle-× icon cutout stays crisp */
        [data-testid="stFileUploader"] [data-testid="stFileUploaderFile"] svg,
        [data-testid="stFileUploader"] [data-testid="stFileUploaderDropzone"] li svg,
        [data-testid="stFileUploader"] [data-testid="stFileUploaderDropzone"] [role="listitem"] svg,
        [data-testid="stFileUploader"] [data-testid="stFileUploaderDropzone"] [data-testid*="FileIcon"] svg,
        [data-testid="stFileUploader"] [data-testid="stFileUploaderDropzone"] button[aria-label*="Remove"] svg,
        [data-testid="stFileUploader"] [data-testid="stFileUploaderDropzone"] button[aria-label*="Delete"] svg,
        [data-testid="stFileUploader"] [data-testid="stFileUploaderDropzone"] button:has(svg) svg,
        [data-testid="stFileUploader"] [data-testid="stFileUploaderDropzone"] div:not([data-testid="stFileUploaderDropzoneInstructions"]):not([data-testid="stFileUploaderDropzoneInstructions"] *):has(> svg) > svg,
        [data-testid="stFileUploader"] [data-testid="stFileUploaderDropzone"] span:not([data-testid="stFileUploaderDropzoneInstructions"]):not([data-testid="stFileUploaderDropzoneInstructions"] *):has(> svg) > svg {{
            color: #0F172A !important;
            fill: currentColor !important;
            stroke: none !important;
            opacity: 1 !important;
        }}

        /* Alert banners */
        [data-testid="stAlert"]:has([data-testid="stAlertContentSuccess"]),
        [data-testid="stAlert"]:has(.stAlertContentSuccess) {{
            background-color: {palette["alert_ok_bg"]} !important;
            border: 1px solid {palette["alert_ok_border"]} !important;
            border-radius: 12px !important;
            padding: 2px 4px !important;
        }}
        [data-testid="stAlert"]:has([data-testid="stAlertContentSuccess"]) p,
        [data-testid="stAlert"]:has([data-testid="stAlertContentSuccess"]) span,
        [data-testid="stAlert"]:has([data-testid="stAlertContentSuccess"]) div {{
            color: {palette["alert_ok_text"]} !important;
        }}
        [data-testid="stAlert"]:has([data-testid="stAlertContentSuccess"]) [data-testid="stIconMaterial"],
        [data-testid="stAlert"]:has([data-testid="stAlertContentSuccess"]) svg {{
            color: {palette["alert_ok_text"]} !important;
            fill: currentColor !important;
            opacity: 1 !important;
            visibility: visible !important;
        }}

        [data-testid="stAlert"]:has([data-testid="stAlertContentWarning"]),
        [data-testid="stAlert"]:has(.stAlertContentWarning) {{
            background-color: {palette["alert_warn_bg"]} !important;
            border: 1px solid {palette["alert_warn_border"]} !important;
            border-radius: 12px !important;
            padding: 2px 4px !important;
        }}
        [data-testid="stAlert"]:has([data-testid="stAlertContentWarning"]) p,
        [data-testid="stAlert"]:has([data-testid="stAlertContentWarning"]) span,
        [data-testid="stAlert"]:has([data-testid="stAlertContentWarning"]) div {{
            color: {palette["alert_warn_text"]} !important;
        }}
        [data-testid="stAlert"]:has([data-testid="stAlertContentWarning"]) [data-testid="stIconMaterial"],
        [data-testid="stAlert"]:has([data-testid="stAlertContentWarning"]) svg {{
            color: {palette["alert_warn_text"]} !important;
            fill: currentColor !important;
            opacity: 1 !important;
            visibility: visible !important;
        }}

        [data-testid="stAlert"]:has([data-testid="stAlertContentError"]),
        [data-testid="stAlert"]:has(.stAlertContentError) {{
            background-color: {palette["alert_err_bg"]} !important;
            border: 1px solid {palette["alert_err_border"]} !important;
            border-radius: 12px !important;
            padding: 2px 4px !important;
        }}
        [data-testid="stAlert"]:has([data-testid="stAlertContentError"]) p,
        [data-testid="stAlert"]:has([data-testid="stAlertContentError"]) span,
        [data-testid="stAlert"]:has([data-testid="stAlertContentError"]) div {{
            color: {palette["alert_err_text"]} !important;
        }}
        [data-testid="stAlert"]:has([data-testid="stAlertContentError"]) [data-testid="stIconMaterial"],
        [data-testid="stAlert"]:has([data-testid="stAlertContentError"]) svg {{
            color: {palette["alert_err_text"]} !important;
            fill: currentColor !important;
            opacity: 1 !important;
            visibility: visible !important;
        }}

        [data-testid="stAlert"] > div,
        [data-testid="stAlertContentSuccess"],
        [data-testid="stAlertContentInfo"],
        [data-testid="stAlertContentWarning"],
        [data-testid="stAlertContentError"] {{
            background: transparent !important;
            background-color: transparent !important;
            border: none !important;
            box-shadow: none !important;
        }}

        /* Buttons: enabled vs disabled states */
        .stButton > button,
        .stDownloadButton > button {{
            border-radius: 10px !important;
            font-weight: 600 !important;
            min-height: 42px !important;
            padding: 0 18px !important;
            transition: all 0.15s ease !important;
        }}
        .stButton > button[kind="primary"]:not(:disabled),
        .stButton > button[kind="primary"]:not(:disabled):hover,
        .stButton > button[kind="primary"]:not(:disabled):focus,
        .stButton > button[kind="primary"]:not(:disabled):active {{
            background: {palette["primary_btn_bg"]} !important;
            color: #FFFFFF !important;
            -webkit-text-fill-color: #FFFFFF !important;
            border: 1px solid {palette["primary_btn_bg"]} !important;
            box-shadow: 0 6px 16px rgba(37, 99, 235, 0.24) !important;
        }}
        .stButton > button[kind="primary"]:not(:disabled):hover {{
            background: {palette["primary_btn_hover_bg"]} !important;
            border-color: {palette["primary_btn_hover_bg"]} !important;
        }}
        .stButton > button[kind="primary"]:not(:disabled) * {{
            color: #FFFFFF !important;
            -webkit-text-fill-color: #FFFFFF !important;
        }}
        .stButton > button[kind="primary"]:disabled,
        .stButton > button[kind="primary"][disabled],
        .stButton > button[kind="primary"]:disabled:hover {{
            background: {palette["disabled_btn_bg"]} !important;
            background-color: {palette["disabled_btn_bg"]} !important;
            color: {palette["disabled_btn_text"]} !important;
            -webkit-text-fill-color: {palette["disabled_btn_text"]} !important;
            border: 1px solid {palette["disabled_btn_border"]} !important;
            box-shadow: none !important;
            opacity: 0.65 !important;
            cursor: not-allowed !important;
        }}
        .stButton > button[kind="primary"]:disabled * {{
            color: {palette["disabled_btn_text"]} !important;
            -webkit-text-fill-color: {palette["disabled_btn_text"]} !important;
        }}
        .stButton > button[kind="secondary"]:not(:disabled),
        .stDownloadButton > button:not(:disabled) {{
            background: {palette["secondary_btn_bg"]} !important;
            color: {palette["text_primary"]} !important;
            -webkit-text-fill-color: {palette["text_primary"]} !important;
            border: 1px solid {palette["secondary_btn_border"]} !important;
        }}
        .stButton > button[kind="secondary"]:not(:disabled):hover,
        .stDownloadButton > button:not(:disabled):hover {{
            background: {palette["secondary_btn_hover_bg"]} !important;
            border-color: {palette["accent_link"]} !important;
        }}

        /* Top-left expand/collapse sidebar button (includes stExpandSidebarButton for Streamlit ≥1.36)
           and top-right toolbar buttons — single border only */
        div[data-testid="stExpandSidebarButton"],
        div[data-testid="stSidebarCollapseButton"],
        div[data-testid="collapsedControl"],
        [data-testid="stMainMenu"],
        [data-testid="stToolbarActionButton"] {{
            background: transparent !important;
            border: none !important;
            box-shadow: none !important;
            padding: 0 !important;
            opacity: 1 !important;
            visibility: visible !important;
        }}
        button[data-testid="stExpandSidebarButton"],
        div[data-testid="stExpandSidebarButton"] > button,
        button[data-testid="stSidebarCollapseButton"],
        div[data-testid="stSidebarCollapseButton"] > button,
        div[data-testid="collapsedControl"] > button,
        [data-testid="stMainMenu"] > button,
        [data-testid="stToolbarActionButton"] > button {{
            background: {palette["secondary_btn_bg"]} !important;
            background-color: {palette["secondary_btn_bg"]} !important;
            color: {palette["text_primary"]} !important;
            -webkit-text-fill-color: {palette["text_primary"]} !important;
            border: 1px solid {palette["secondary_btn_border"]} !important;
            border-radius: 10px !important;
            box-shadow: 0 2px 8px rgba(15, 23, 42, 0.14) !important;
            opacity: 1 !important;
            visibility: visible !important;
        }}
        button[data-testid="stExpandSidebarButton"]:hover,
        div[data-testid="stExpandSidebarButton"] > button:hover,
        button[data-testid="stSidebarCollapseButton"]:hover,
        div[data-testid="stSidebarCollapseButton"] > button:hover,
        div[data-testid="collapsedControl"] > button:hover,
        [data-testid="stMainMenu"] > button:hover,
        [data-testid="stToolbarActionButton"] > button:hover {{
            background: {palette["secondary_btn_hover_bg"]} !important;
            border-color: {palette["accent_link"]} !important;
        }}
        [data-testid="stExpandSidebarButton"] span,
        [data-testid="stExpandSidebarButton"] svg,
        [data-testid="stSidebarCollapseButton"] span,
        [data-testid="stSidebarCollapseButton"] svg,
        [data-testid="collapsedControl"] span,
        [data-testid="collapsedControl"] svg,
        [data-testid="stMainMenu"] span[data-testid="stIconMaterial"],
        [data-testid="stMainMenu"] svg,
        [data-testid="stToolbarActionButton"] span[data-testid="stIconMaterial"],
        [data-testid="stToolbarActionButton"] svg {{
            background: transparent !important;
            color: {palette["text_primary"]} !important;
            -webkit-text-fill-color: {palette["text_primary"]} !important;
            fill: currentColor !important;
            stroke: none !important;
            opacity: 1 !important;
            visibility: visible !important;
        }}

        .ev-mode-badge {{
            display: inline-flex;
            align-items: center;
            gap: 8px;
            padding: 6px 12px;
            border-radius: 999px;
            font-size: 12px;
            font-weight: 700;
            letter-spacing: 0.04em;
            background: {palette["mode_chip_bg"]};
            border: 1px solid {palette["mode_chip_border"]};
            color: {palette["mode_chip_text"]};
            margin-bottom: 10px;
            user-select: none;
        }}
        .ev-mode-dot {{
            width: 8px;
            height: 8px;
            border-radius: 50%;
            background: currentColor;
        }}

        [data-testid="stExpander"] {{
            background: {palette["card_bg"]} !important;
            border: 1px solid {palette["card_border"]} !important;
            border-radius: 12px !important;
            overflow: hidden !important;
        }}
        [data-testid="stExpander"] summary,
        [data-testid="stExpander"] summary:hover,
        [data-testid="stExpander"] details[open] > summary {{
            background: {palette["card_bg"]} !important;
            color: {palette["text_primary"]} !important;
            -webkit-text-fill-color: {palette["text_primary"]} !important;
            opacity: 1 !important;
        }}
        [data-testid="stExpander"] [data-testid="stExpanderDetails"] {{
            background: {palette["card_bg"]} !important;
            color: {palette["text_primary"]} !important;
            border-top: 1px solid {palette["card_border"]} !important;
            opacity: 1 !important;
        }}

        [data-testid="stSpinner"] svg,
        [data-testid="stSpinner"] svg circle,
        [data-testid="stSpinner"] svg path {{
            stroke: {palette["spinner_color"]} !important;
            fill: none !important;
            opacity: 1 !important;
        }}

        .ev-matrix-grid {{
            display: grid;
            grid-template-columns: repeat(3, minmax(0, 1fr));
            gap: 0 18px;
            align-items: stretch;
            margin-bottom: 18px;
        }}
        .ev-matrix-head {{
            font-size: 20px;
            font-weight: 800;
            color: {palette["text_primary"]};
            padding: 14px 16px;
            background: {palette["card_bg"]};
            border: 1px solid {palette["card_border"]};
            border-bottom: 2px solid {palette["accent_link"]};
            border-radius: 12px 12px 0 0;
            display: flex;
            align-items: center;
            line-height: 1.25;
        }}
        .ev-matrix-cell {{
            background: {palette["card_bg"]};
            border-left: 1px solid {palette["card_border"]};
            border-right: 1px solid {palette["card_border"]};
            border-bottom: 1px solid {palette["card_border"]};
            padding: 12px 16px;
            font-size: 13.5px;
            line-height: 1.55;
            color: {palette["text_secondary"]};
        }}
        .ev-matrix-cell strong {{
            color: {palette["text_primary"]};
        }}
        .ev-matrix-risks {{
            color: {palette["text_muted"]};
            font-size: 12.5px;
            padding-top: 10px;
            padding-bottom: 14px;
        }}
        .ev-matrix-risks ul {{
            margin: 0;
            padding-left: 18px;
        }}
        .ev-matrix-risks li {{
            margin-bottom: 4px;
        }}
        .ev-matrix-auth {{
            padding: 0;
            border-radius: 0 0 12px 12px;
            overflow: hidden;
        }}
        .ev-matrix-auth-title {{
            padding: 12px 16px;
            font-weight: 700;
            font-size: 13.5px;
            color: {palette["text_primary"]};
            background: {palette["card_bg"]};
            border-bottom: 1px solid {palette["card_border"]};
        }}
        .ev-matrix-auth-body {{
            padding: 12px 16px 14px 16px;
            font-size: 13px;
            line-height: 1.55;
            color: {palette["text_secondary"]};
        }}
        @media (max-width: 960px) {{
            .ev-matrix-grid {{
                grid-template-columns: 1fr;
                gap: 10px;
            }}
            .ev-matrix-head,
            .ev-matrix-cell,
            .ev-matrix-auth {{
                border-radius: 12px;
                border: 1px solid {palette["card_border"]};
            }}
        }}

        .ev-hero-banner {{
            display: flex;
            align-items: center;
            gap: 28px;
            background: {palette["hero_bg"]};
            border: 1px solid {palette["hero_border"]};
            box-shadow: {palette["hero_shadow"]};
            border-radius: 20px;
            padding: 30px 34px;
            margin-bottom: 16px;
            position: relative;
            overflow: hidden;
        }}
        .ev-hero-banner::before {{
            content: "";
            position: absolute;
            top: 0;
            left: 0;
            right: 0;
            height: 3px;
            background: linear-gradient(90deg, #D4AF37 0%, #3B82F6 55%, transparent 100%);
        }}
        .ev-logo-frame {{
            flex: 0 0 112px;
            width: 112px;
            height: 112px;
            min-width: 112px;
            aspect-ratio: 1 / 1;
            box-sizing: border-box;
            border-radius: 50%;
            padding: 4px;
            background: linear-gradient(135deg, rgba(212, 175, 55, 0.9), rgba(59, 130, 246, 0.8));
            box-shadow: 0 14px 30px rgba(0, 0, 0, 0.28);
            overflow: hidden;
        }}
        .ev-logo-frame img {{
            width: 100%;
            height: 100%;
            max-width: 100%;
            object-fit: cover;
            object-position: center;
            border-radius: 50%;
            display: block;
            background: #FFFFFF;
        }}
        .ev-hero-kicker {{
            display: inline-flex;
            align-items: center;
            gap: 6px;
            font-size: 12px;
            font-weight: 700;
            letter-spacing: 0.1em;
            text-transform: uppercase;
            color: {palette["kicker_text"]};
            background: {palette["kicker_bg"]};
            border: 1px solid {palette["kicker_border"]};
            padding: 5px 13px;
            border-radius: 999px;
            margin-bottom: 10px;
        }}
        .ev-hero-title {{
            margin: 0 0 6px 0;
            font-size: 38px;
            font-weight: 800;
            color: {palette["text_primary"]};
            line-height: 1.12;
        }}
        .ev-hero-sub {{
            color: {palette["text_secondary"]};
            font-size: 15.5px;
            line-height: 1.58;
            margin-bottom: 10px;
            max-width: 920px;
        }}
        .ev-hero-guardrail {{
            color: {palette["guardrail_text"]};
            font-size: 13.5px;
            line-height: 1.5;
            border-left: 3px solid #3B82F6;
            padding-left: 12px;
        }}
        .ev-stepper {{
            display: grid;
            grid-template-columns: repeat(5, minmax(0, 1fr));
            gap: 12px;
            margin-bottom: 24px;
        }}
        .ev-step {{
            background: {palette["step_bg"]};
            border: 1px solid {palette["step_border"]};
            border-radius: 13px;
            padding: 12px 14px;
            font-size: 12.5px;
            color: {palette["text_muted"]};
            box-shadow: {palette["card_shadow"]};
        }}
        .ev-step strong {{
            display: block;
            color: {palette["text_primary"]};
            font-size: 13.5px;
            margin-bottom: 3px;
        }}
        .ev-card {{
            background: {palette["card_bg"]};
            border: 1px solid {palette["card_border"]};
            border-radius: 14px;
            padding: 18px 20px;
            margin-bottom: 14px;
            box-shadow: {palette["card_shadow"]};
        }}
        .ev-card-title {{
            font-size: 14.5px;
            font-weight: 700;
            color: {palette["text_primary"]};
            margin-bottom: 8px;
            padding-bottom: 6px;
            border-bottom: 1px solid {palette["card_border"]};
        }}
        .ev-auth-card {{
            background: {palette["card_bg"]};
            border: 1px solid {palette["card_border"]};
            border-left: 4px solid #3B82F6;
            border-radius: 12px;
            padding: 16px 20px;
            margin-bottom: 12px;
            box-shadow: {palette["card_shadow"]};
        }}
        .ev-auth-card.manual {{
            border-left-color: #F59E0B;
        }}
        .ev-auth-header {{
            display: flex;
            justify-content: space-between;
            align-items: center;
            gap: 12px;
            flex-wrap: wrap;
            margin-bottom: 6px;
        }}
        .ev-auth-name {{
            font-size: 15.5px;
            font-weight: 700;
            color: {palette["text_primary"]};
        }}
        .ev-pill-ok {{
            font-size: 11.5px;
            font-weight: 700;
            color: {palette["pill_ok_text"]};
            background: {palette["pill_ok_bg"]};
            border: 1px solid {palette["pill_ok_border"]};
            padding: 3px 11px;
            border-radius: 999px;
            white-space: nowrap;
        }}
        .ev-pill-warn {{
            font-size: 11.5px;
            font-weight: 700;
            color: {palette["pill_warn_text"]};
            background: {palette["pill_warn_bg"]};
            border: 1px solid {palette["pill_warn_border"]};
            padding: 3px 11px;
            border-radius: 999px;
            white-space: nowrap;
        }}
        .ev-auth-meta {{
            font-size: 13.5px;
            color: {palette["text_secondary"]};
            line-height: 1.6;
            margin: 4px 0;
        }}
        .ev-auth-link {{
            display: inline-block;
            margin-top: 6px;
            font-size: 12.5px;
            font-weight: 600;
            color: {palette["accent_link"]};
            text-decoration: none;
        }}
        .ev-auth-link:hover {{
            text-decoration: underline;
        }}

        [data-testid="stAppViewContainer"] [data-testid="stMarkdownContainer"],
        [data-testid="stAppViewContainer"] [data-testid="stMarkdownContainer"] p,
        [data-testid="stAppViewContainer"] [data-testid="stMarkdownContainer"] li {{
            color: {palette["text_primary"]} !important;
            opacity: 1 !important;
        }}
        [data-testid="stTooltipContent"],
        [data-baseweb="tooltip"] > div {{
            background-color: {palette["card_bg"]} !important;
            color: {palette["text_primary"]} !important;
            border: 1px solid {palette["card_border"]} !important;
            opacity: 1 !important;
        }}
        @media (max-width: 900px) {{
            .ev-hero-banner {{
                flex-direction: column;
                align-items: flex-start;
                padding: 22px;
            }}
            .ev-hero-title {{
                font-size: 30px;
            }}
            .ev-stepper {{
                grid-template-columns: repeat(2, minmax(0, 1fr));
            }}
        }}
        </style>
        """,
        unsafe_allow_html=True,
    )


def render_hero_and_stepper(title: str, subtitle: str, principle: str) -> None:
    uri = _logo_data_uri(LOGO_PATH)
    logo_html = (
        f'<div class="ev-logo-frame"><img src="{uri}" alt="EviLens logo" /></div>'
        if uri
        else '<div class="ev-logo-frame" style="display:flex;align-items:center;justify-content:center;font-size:38px;">&#9878;</div>'
    )
    st.markdown(
        f"""
        <div class="ev-hero-banner">
            {logo_html}
            <div>
                <div class="ev-hero-kicker">Arbitral Procedural Decision-Support</div>
                <div class="ev-hero-title">{safe_text(title)}</div>
                <div class="ev-hero-sub">{safe_text(subtitle)}</div>
                <div class="ev-hero-guardrail">{safe_text(principle)}</div>
            </div>
        </div>
        <div class="ev-stepper">
            <div class="ev-step"><strong>01 Intake</strong>Relevance gate &amp; filing</div>
            <div class="ev-step"><strong>02 Four-Factor</strong>Fairness &amp; delay balance</div>
            <div class="ev-step"><strong>03 Scenarios</strong>Three neutral options</div>
            <div class="ev-step"><strong>04 Authorities</strong>Verification &amp; links</div>
            <div class="ev-step"><strong>05 Report</strong>7-section export</div>
        </div>
        """,
        unsafe_allow_html=True,
    )


if "ev_theme_mode" not in st.session_state:
    st.session_state["ev_theme_mode"] = _detect_default_theme_mode()

if "ev_rebuttal_days_needed" not in st.session_state:
    st.session_state["ev_rebuttal_days_needed"] = 7

INTAKE_FIELDS = (
    "case_title",
    "stage",
    "original_deadline",
    "actual_submission_date",
    "applicable_rules",
    "arbitration_seat",
    "issues_in_dispute",
    "submitting_party",
    "late_reason",
    "opposing_objection",
    "evidence_summary",
)

SAMPLE_CASE = {
    "case_title": "Meridian Energy Ltd v. Pacific Grid Corp — Late Commissioning Log",
    "stage": "8 days before merits hearing",
    "original_deadline": "2026-12-01",
    "actual_submission_date": "2026-12-10",
    "applicable_rules": "UNCITRAL Arbitration Rules and IBA Rules (2020)",
    "arbitration_seat": "Singapore",
    "issues_in_dispute": "Whether commissioning delays caused turbine failure",
    "submitting_party": "Meridian Energy Ltd (Claimant)",
    "late_reason": "Subcontractor archive was restored only after server migration; no advance application was filed.",
    "opposing_objection": "Submitted 9 days past deadline without leave; insufficient time for Respondent's technical expert to inspect.",
    "evidence_summary": "14-page commissioning log dated May 2025 showing voltage spikes prior to handover.",
    "rebuttal_days_needed": 10,
}


def extract_uploaded_text(uploaded_file) -> str:
    name = uploaded_file.name.lower()
    raw = uploaded_file.getvalue()
    if name.endswith(".txt"):
        return raw.decode("utf-8", errors="ignore")
    if name.endswith(".pdf"):
        from pypdf import PdfReader

        reader = PdfReader(io.BytesIO(raw))
        return "\n".join((page.extract_text() or "") for page in reader.pages)
    if name.endswith(".docx"):
        from docx import Document

        doc = Document(io.BytesIO(raw))
        return "\n".join(p.text for p in doc.paragraphs if p.text.strip())
    return ""


def reset_form() -> None:
    for field in INTAKE_FIELDS:
        st.session_state[f"ev_{field}"] = ""
    st.session_state["ev_rebuttal_days_needed"] = 7
    st.session_state.pop("ev_doc_fit", None)
    st.session_state.pop("ev_last_upload_sig", None)
    st.session_state.pop("ev_report", None)
    st.session_state.pop("ev_force_off_topic", None)


with st.sidebar:
    theme_mode = st.session_state["ev_theme_mode"]
    sidebar_logo_uri = _logo_data_uri(LOGO_PATH)
    sidebar_text_color = "#0F172A" if theme_mode == "light" else "#F8FAFC"
    sidebar_sub_color = "#475569" if theme_mode == "light" else "#94A3B8"
    sidebar_divider_color = (
        "rgba(15, 23, 42, 0.18)" if theme_mode == "light" else "rgba(148, 163, 184, 0.22)"
    )

    brand_icon_html = (
        f'<img src="{sidebar_logo_uri}" alt="EviLens logo" '
        'style="width:56px;height:56px;border-radius:50%;object-fit:cover;'
        'border:2px solid rgba(212,175,55,0.75);background:#FFFFFF;flex:0 0 56px;" />'
        if sidebar_logo_uri
        else '<div style="width:56px;height:56px;border-radius:50%;display:flex;'
        'align-items:center;justify-content:center;background:rgba(59,130,246,0.2);'
        'border:1px solid rgba(148,163,184,0.3);font-size:24px;flex:0 0 56px;">&#9878;</div>'
    )
    st.markdown(
        f"""
        <div style="display:flex;align-items:center;gap:14px;padding:6px 0 14px 0;
                    border-bottom:1px solid {sidebar_divider_color};margin-bottom:14px;">
            {brand_icon_html}
            <div style="line-height:1.12;">
                <div style="font-size:25px;font-weight:800;color:{sidebar_text_color};letter-spacing:-0.02em;">
                    {safe_text(PRODUCT_TITLE)}
                </div>
                <div style="font-size:13px;color:{sidebar_sub_color};margin-top:3px;">
                    Procedural Support
                </div>
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )

    st.header("Configuration")
    mode_label = "Dark Mode Active" if theme_mode == "dark" else "Light Mode Active"
    st.markdown(
        f'<div class="ev-mode-badge"><span class="ev-mode-dot"></span>{mode_label}</div>',
        unsafe_allow_html=True,
    )
    if st.button(
        "Switch to Light Mode" if theme_mode == "dark" else "Switch to Dark Mode",
        key="ev_theme_toggle_btn",
        type="secondary",
        width="stretch",
    ):
        st.session_state["ev_theme_mode"] = "light" if theme_mode == "dark" else "dark"
        st.rerun()

    with st.expander("API Key Setting", expanded=False):
        api_key = st.text_input(
            "GEMINI_API_KEY (optional override)",
            type="password",
            key="ev_api_key_override",
        )

    st.divider()
    st.header("Reference Anchors")
    st.caption("Verified baseline sources (full mapping in Section 04).")
    for auth in VERIFIED_AUTHORITIES:
        short_status = auth["verification_status"].split(" (")[0]
        with st.expander(f"{auth['authority']} · {short_status}"):
            st.write(auth["relevant_provision"])
            st.caption(auth["legal_principle"])
            st.markdown(f"[Official Source &#8599;]({auth['source']})")

theme_mode = st.session_state["ev_theme_mode"]
apply_examiner_theme(theme_mode)

render_hero_and_stepper(PRODUCT_TITLE, PRODUCT_SUBTITLE, CORE_PRINCIPLE)

st.subheader("01 — Case & Evidence Intake")
b1, b2, _ = st.columns([1.25, 1.25, 3.5])
with b1:
    if st.button("Load Sample", type="primary", width="stretch"):
        for k, v in SAMPLE_CASE.items():
            st.session_state[f"ev_{k}"] = v
        st.session_state.pop("ev_doc_fit", None)
        st.session_state.pop("ev_force_off_topic", None)

with b2:
    if st.button("Reset Form", type="secondary", width="stretch"):
        reset_form()

uploaded = st.file_uploader(
    "Filing Upload (.txt, .pdf, .docx) — 1 file max",
    type=["txt", "pdf", "docx"],
    accept_multiple_files=False,
    key="ev_filing_uploader_single",
)
if uploaded is not None:
    raw_bytes = uploaded.getvalue()
    sig = f"{uploaded.name}:{len(raw_bytes)}"
    if len(raw_bytes) == 0:
        st.error("Uploaded file is empty (0 bytes). Check file save/sync and re-upload.")
    elif st.session_state.get("ev_last_upload_sig") != sig:
        extracted = extract_uploaded_text(uploaded)
        st.session_state["ev_last_upload_sig"] = sig
        if not extracted.strip():
            st.warning("File has bytes, but no readable text could be extracted.")
        else:
            active_key = api_key or os.getenv("GEMINI_API_KEY")
            fit = assess_document_relevance(extracted, api_key=active_key)
            st.session_state["ev_doc_fit"] = fit

            if fit["fit_status"] == "fit":
                autofill = extract_case_fields_from_text(extracted, api_key=active_key)
                for field in INTAKE_FIELDS[:-1]:
                    val = str(autofill.get(field) or "").strip()
                    if val:
                        st.session_state[f"ev_{field}"] = val
                days = autofill.get("rebuttal_days_needed")
                if isinstance(days, int) and 0 <= days <= 90:
                    st.session_state["ev_rebuttal_days_needed"] = days
                st.session_state["ev_evidence_summary"] = (
                    str(autofill.get("evidence_summary") or "").strip()
                    or build_smart_excerpt(extracted, max_chars=4000)
                )
            elif fit["fit_status"] == "borderline_precedent":
                st.session_state["ev_evidence_summary"] = build_smart_excerpt(
                    extracted, max_chars=1500
                )
            else:
                st.session_state["ev_evidence_summary"] = ""

fit_info = st.session_state.get("ev_doc_fit")
if fit_info:
    status = fit_info.get("fit_status")
    if status == "off_topic":
        st.error(f"Off-topic document: {fit_info['reason']} {fit_info['recommended_action']}")
    elif status == "borderline_precedent":
        st.warning(
            f"Borderline document: {fit_info['reason']} {fit_info['recommended_action']}"
        )
    else:
        st.success(f"Document matches procedural scope: {fit_info['reason']}")

case_title = st.text_input("Case Title", key="ev_case_title")
c1, c2, c3 = st.columns(3)
stage = c1.text_input("Procedural Stage", key="ev_stage")
submitting_party = c2.text_input("Submitting Party", key="ev_submitting_party")
rebuttal_days = c3.number_input(
    "Rebuttal Days Needed", min_value=0, max_value=90, key="ev_rebuttal_days_needed"
)

d1, d2, d3, d4 = st.columns(4)
original_deadline = d1.text_input("Original Deadline (YYYY-MM-DD)", key="ev_original_deadline")
actual_submission_date = d2.text_input(
    "Actual Submission Date (YYYY-MM-DD)", key="ev_actual_submission_date"
)
applicable_rules = d3.text_input("Applicable Rules", key="ev_applicable_rules")
arbitration_seat = d4.text_input("Arbitration Seat", key="ev_arbitration_seat")

delay_days = compute_delay_days(original_deadline, actual_submission_date)
if delay_days is not None:
    if delay_days > 0:
        st.caption(f"Calculated delay: {delay_days} day(s) after original deadline.")
    elif delay_days == 0:
        st.caption("Calculated delay: Submitted on the original deadline.")
    else:
        st.caption(f"Calculated delay: Submitted {abs(delay_days)} day(s) before deadline.")

issues_in_dispute = st.text_input("Issues in Dispute", key="ev_issues_in_dispute")
late_reason = st.text_area("Why was it submitted late?", key="ev_late_reason")
opposing_objection = st.text_area("Opposing Party's Objection", key="ev_opposing_objection")
evidence_summary = st.text_area("Evidence Summary / Relevance", key="ev_evidence_summary")

allow_run = True
if (fit_info or {}).get("fit_status") == "off_topic":
    allow_run = st.checkbox(
        "I understand this file appears off-topic and still want to run a manual assessment.",
        value=False,
        key="ev_force_off_topic",
    )

payload = {
    "case_title": case_title,
    "stage": stage,
    "original_deadline": original_deadline,
    "actual_submission_date": actual_submission_date,
    "applicable_rules": applicable_rules,
    "arbitration_seat": arbitration_seat,
    "issues_in_dispute": issues_in_dispute,
    "submitting_party": submitting_party,
    "late_reason": late_reason,
    "opposing_objection": opposing_objection,
    "evidence_summary": evidence_summary,
    "rebuttal_days_needed": rebuttal_days,
}

if st.button("Run Neutral Assessment", type="primary", disabled=not allow_run, width="stretch"):
    try:
        with st.spinner("Running neutral procedural assessment..."):
            st.session_state["ev_report"] = analyze_late_evidence(payload, api_key=api_key)
    except Exception as exc:
        st.error(str(exc))

report = st.session_state.get("ev_report")
if report:
    st.subheader("02 — Four-Factor Procedural Analysis")
    pos = report["party_positions"]
    p1, p2 = st.columns(2)
    p1.markdown(
        f"""
        <div class="ev-card">
            <div class="ev-card-title">Submitting Party (Strongest Framing)</div>
            <div class="ev-auth-meta">{safe_text(pos['submitting_party_strongest_case'])}</div>
        </div>
        """,
        unsafe_allow_html=True,
    )
    p2.markdown(
        f"""
        <div class="ev-card">
            <div class="ev-card-title">Opposing Party (Strongest Framing)</div>
            <div class="ev-auth-meta">{safe_text(pos['opposing_party_strongest_case'])}</div>
        </div>
        """,
        unsafe_allow_html=True,
    )

    ffb = report["four_factor_balance"]
    f1, f2 = st.columns(2)
    f1.markdown(
        f"""
        <div class="ev-card">
            <div class="ev-card-title">1. Reason for Delay</div>
            <div class="ev-auth-meta">{safe_text(ffb['reason_for_delay'])}</div>
        </div>
        """,
        unsafe_allow_html=True,
    )
    f2.markdown(
        f"""
        <div class="ev-card">
            <div class="ev-card-title">2. Relevance &amp; Materiality</div>
            <div class="ev-auth-meta">{safe_text(ffb['relevance_and_materiality'])}</div>
        </div>
        """,
        unsafe_allow_html=True,
    )
    f3, f4 = st.columns(2)
    f3.markdown(
        f"""
        <div class="ev-card">
            <div class="ev-card-title">3. Prejudice &amp; Right to Be Heard</div>
            <div class="ev-auth-meta">{safe_text(ffb['prejudice_and_right_to_be_heard'])}</div>
        </div>
        """,
        unsafe_allow_html=True,
    )
    f4.markdown(
        f"""
        <div class="ev-card">
            <div class="ev-card-title">4. Procedural Efficiency</div>
            <div class="ev-auth-meta">{safe_text(ffb['procedural_efficiency'])}</div>
        </div>
        """,
        unsafe_allow_html=True,
    )

    st.subheader("03 — Scenario Comparison")
    scenarios = (report.get("scenarios") or [])[:3]
    if scenarios:
        parts = ['<div class="ev-matrix-grid">']
        for sc in scenarios:
            parts.append(
                f'<div class="ev-matrix-head">{safe_text(sc.get("option_name", ""))}</div>'
            )

        field_specs = [
            ("Measures", "recommended_measures"),
            ("Fairness", "fairness_impact"),
            ("Efficiency", "efficiency_impact"),
            ("Party Rights", "party_rights_impact"),
            ("Additional Steps", "additional_procedural_steps"),
        ]
        for label, key in field_specs:
            for sc in scenarios:
                val = safe_text(sc.get(key, ""))
                parts.append(
                    f'<div class="ev-matrix-cell"><strong>{label}:</strong> {val}</div>'
                )

        for sc in scenarios:
            risks = sc.get("key_risks") or []
            if risks:
                items = "".join(f"<li>Risk: {safe_text(r)}</li>" for r in risks)
                risk_html = f"<ul>{items}</ul>"
            else:
                risk_html = "<span>No specific risks noted.</span>"
            parts.append(f'<div class="ev-matrix-cell ev-matrix-risks">{risk_html}</div>')

        for sc in scenarios:
            mapping = sc.get("exact_authority_mapping") or {}
            finding = safe_text(mapping.get("legal_finding", ""))
            authority = safe_text(mapping.get("supporting_authority", ""))
            explanation = safe_text(mapping.get("ai_explanation", ""))
            note = safe_text(mapping.get("verification_note", ""))
            auth_html = (
                '<div class="ev-matrix-cell ev-matrix-auth">'
                '<div class="ev-matrix-auth-title">Exact Legal Authority</div>'
                '<div class="ev-matrix-auth-body">'
                f"<div><strong>Finding:</strong> {finding}</div>"
                f"<div><strong>Authority:</strong> {authority}</div>"
                f"<div><strong>Explanation:</strong> {explanation}</div>"
                f'<div style="margin-top:6px;opacity:0.85;">{note}</div>'
                "</div>"
                "</div>"
            )
            parts.append(auth_html)

        parts.append("</div>")
        st.markdown("".join(parts), unsafe_allow_html=True)

    st.subheader("04 — Authority & Verification")
    for auth in report["authorities"]:
        status = str(auth.get("verification_status") or "Needs Manual Check")
        is_manual = "manual" in status.lower() or "check" in status.lower()
        card_cls = "ev-auth-card manual" if is_manual else "ev-auth-card"
        pill_cls = "ev-pill-warn" if is_manual else "ev-pill-ok"
        source_url = str(auth.get("source") or "").strip()
        link_html = (
            f'<a class="ev-auth-link" href="{safe_text(source_url)}" target="_blank">Verify Official Source &#8599;</a>'
            if source_url.startswith(("http://", "https://"))
            else ""
        )

        st.markdown(
            f"""
            <div class="{card_cls}">
                <div class="ev-auth-header">
                    <div class="ev-auth-name">{safe_text(auth.get("authority", ""))}</div>
                    <span class="{pill_cls}">{safe_text(status)}</span>
                </div>
                <div class="ev-auth-meta"><strong>Provision:</strong> {safe_text(auth.get("relevant_provision", ""))}</div>
                <div class="ev-auth-meta"><strong>Legal Principle:</strong> {safe_text(auth.get("legal_principle", ""))}</div>
                <div class="ev-auth-meta"><strong>Application to Case:</strong> {safe_text(auth.get("application", ""))}</div>
                {link_html}
            </div>
            """,
            unsafe_allow_html=True,
        )

    st.subheader("05 — Tribunal Assessment Report")
    for idx, q in enumerate(report["tribunal_questions"], 1):
        st.markdown(f"{idx}. {q}")

    sections = report.get("report_sections") or {}
    section_titles = [
        ("1_case_background", "1. Case Background"),
        ("2_applicable_arbitration_rules", "2. Applicable Arbitration Rules"),
        ("3_four_factor_analysis", "3. Four-Factor Analysis"),
        ("4_relevant_case_authorities", "4. Relevant Case Authorities"),
        ("5_comparison_of_procedural_options", "5. Comparison of Procedural Options"),
        ("6_possible_procedural_measures", "6. Possible Procedural Measures"),
        ("7_matters_requiring_human_consideration", "7. Matters Requiring Human Consideration"),
    ]
    with st.expander("Preview Full 7-Section Assessment Report", expanded=True):
        for key, label in section_titles:
            st.markdown(f"**{label}**")
            st.write(sections.get(key, ""))

    md_bytes = build_markdown_report(report, payload).encode("utf-8")
    json_bytes = build_json_report(report, payload).encode("utf-8")
    e1, e2 = st.columns(2)
    e1.download_button(
        "Download Markdown Report", md_bytes, "evilens_report.md", width="stretch"
    )
    e2.download_button(
        "Download JSON Report", json_bytes, "evilens_report.json", width="stretch"
    )

st.caption(NEUTRAL_DISCLAIMER)