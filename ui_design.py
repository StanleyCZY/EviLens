"""EviLens visual system. Presentation only; it never changes assessment data."""
from __future__ import annotations

from html import escape
import streamlit as st
from evidence_review import highlighted_source
from services import safe_text

LIGHT = {
    "canvas": "#F1F3F3", "sidebar": "#E8EDEE", "surface": "#FCFCF8",
    "raised": "#FFFFFF", "input": "#F1F4F4", "line": "#C6D0D3", "input_line": "#71858D",
    "text": "#20333D", "secondary": "#3F535D", "muted": "#526871",
    "brand": "#183B4B", "accent": "#1B6668", "accent_hover": "#145356",
    "on_accent": "#FFFFFF", "subtle": "#E1ECE9", "focus": "#147C82",
    "ring": "#D3E9E8", "disabled": "#DFE5E7", "disabled_text": "#5A6D76",
    "teal": "#21685F", "teal_bg": "#E0F0E9", "amber": "#805514",
    "amber_bg": "#F6EBCF", "red": "#944A42", "red_bg": "#F7E5E0",
    "highlight": "#F2D994", "highlight_text": "#362D16",
    "shadow": "0 2px 5px rgba(25,50,60,.045)",
}
DARK = {
    "canvas": "#151F27", "sidebar": "#111B23", "surface": "#1D2B35",
    "raised": "#23333E", "input": "#16242D", "line": "#455E6B", "input_line": "#718B96",
    "text": "#E7EDEE", "secondary": "#CAD6DA", "muted": "#A8BBC3",
    "brand": "#D4E3E6", "accent": "#83C6BD", "accent_hover": "#A1D9D0",
    "on_accent": "#15353A", "subtle": "#29454A", "focus": "#8DD7CF",
    "ring": "#305A60", "disabled": "#2C3D47", "disabled_text": "#A1B3BA",
    "teal": "#98D9C7", "teal_bg": "#234640", "amber": "#F1CF85",
    "amber_bg": "#473B29", "red": "#F2ACA0", "red_bg": "#493238",
    "highlight": "#D9BB72", "highlight_text": "#24251C",
    "shadow": "0 2px 5px rgba(0,0,0,.12)",
}


def apply_examiner_theme(mode: str) -> None:
    p = LIGHT if mode == "light" else DARK
    scheme = "light" if mode == "light" else "dark"
    variables = ";".join(f"--ev-{k.replace('_', '-')}:{v}" for k, v in p.items())
    # Avoid selectors tied to generated Emotion class names. Both current React Aria
    # and older Base Web selectors are supported for selectboxes and inputs.
    css = r'''
:root { __VARS__; }
.stApp, [data-testid="stAppViewContainer"] {
    background:var(--ev-canvas)!important; color:var(--ev-text)!important; color-scheme:__SCHEME__!important;
}
[data-testid="stHeader"] {background:transparent!important;color:var(--ev-text)!important;}
[data-testid="stSidebar"], [data-testid="stSidebar"]>div {
    background:var(--ev-sidebar)!important;color:var(--ev-text)!important; color-scheme:__SCHEME__!important;
    border-color:var(--ev-line)!important;
}
[data-testid="stSidebar"] [data-testid="stSidebarContent"] {padding-top:1.5rem;}
.block-container {max-width:1220px!important;padding:2.25rem 2.25rem 4rem!important;}
@media(max-width:850px){.block-container{padding:1.5rem 1rem 3rem!important;}}
[data-testid="stAppViewContainer"] :is(h1,h2,h3,h4), [data-testid="stSidebar"] :is(h1,h2,h3,h4) {
    color:var(--ev-text)!important;letter-spacing:-.025em!important;font-weight:680!important;
}
[data-testid="stAppViewContainer"] h2 {font-size:1.65rem!important;line-height:1.28!important;}
[data-testid="stAppViewContainer"] h3 {font-size:1.25rem!important;}
[data-testid="stSidebar"] h2,[data-testid="stSidebar"] h3 {font-size:1.05rem!important;}
:is([data-testid="stAppViewContainer"],[data-testid="stSidebar"]) [data-testid="stMarkdownContainer"],
:is([data-testid="stAppViewContainer"],[data-testid="stSidebar"]) [data-testid="stMarkdownContainer"] :is(p,li) {
    color:var(--ev-text)!important;line-height:1.62!important;
}
:is([data-testid="stAppViewContainer"],[data-testid="stSidebar"]) :is([data-testid="stCaptionContainer"],.stCaption),
:is([data-testid="stAppViewContainer"],[data-testid="stSidebar"]) :is([data-testid="stCaptionContainer"],.stCaption) :is(div,p,span,small) {
    color:var(--ev-muted)!important;-webkit-text-fill-color:var(--ev-muted)!important;opacity:1!important;line-height:1.55!important;
}
[data-testid="stAppViewContainer"] a,[data-testid="stSidebar"] a {
    color:var(--ev-accent)!important;text-decoration-thickness:1px;text-underline-offset:3px;
}
[data-testid="stAppViewContainer"] label,[data-testid="stSidebar"] label {
    color:var(--ev-secondary)!important; font-weight:550!important;
}
:is([data-testid="stAppViewContainer"],[data-testid="stSidebar"]) label :is(p,span) {
    color:var(--ev-secondary)!important;
}
[data-testid="stDivider"] hr, [data-testid="stSidebar"] hr {border-color:var(--ev-line)!important;opacity:.75;}
/* Focusable, visibly bounded input surfaces. Textareas get their own border, not
   an ancestor's (which had previously been overwritten by a transparent rule). */
:is([data-testid="stTextInput"],[data-testid="stTextArea"],[data-testid="stNumberInput"],[data-testid="stSelectbox"]) {
    color-scheme:__SCHEME__!important;
}
[data-testid="stTextInput"] :is([data-testid="stTextInputRootElement"],[data-baseweb="input"]),
[data-testid="stNumberInput"] :is([data-testid="stNumberInputContainer"],[data-baseweb="input"]),
[data-testid="stSelectbox"] :is([role="group"]:has(input[role="combobox"]),div:has(>input[role="combobox"]),[data-baseweb="select"]>div) {
    background:var(--ev-input)!important;border:1px solid var(--ev-input-line)!important;border-radius:9px!important;
    color:var(--ev-text)!important;box-shadow:none!important;min-height:2.65rem;
}
[data-testid="stTextInput"] [data-baseweb="base-input"],
[data-testid="stNumberInput"] [data-baseweb="base-input"],
[data-testid="stTextArea"] [data-baseweb="base-input"],
[data-testid="stTextArea"] [data-baseweb="textarea"] {
    background:transparent!important;border:none!important;box-shadow:none!important;
}
[data-testid="stTextInput"] [data-testid="stTextInputRootElement"] [data-baseweb="input"],
[data-testid="stNumberInput"] [data-testid="stNumberInputContainer"] [data-baseweb="input"] {
    border:none!important;background:transparent!important;
}
:is([data-testid="stTextInput"],[data-testid="stNumberInput"],[data-testid="stSelectbox"]) input {
    background:transparent!important;color:var(--ev-text)!important;-webkit-text-fill-color:var(--ev-text)!important;
    box-shadow:none!important;font-size:.96rem!important;caret-color:var(--ev-focus)!important;
}
[data-testid="stTextArea"] textarea {
    background:var(--ev-input)!important;color:var(--ev-text)!important;-webkit-text-fill-color:var(--ev-text)!important;
    border:1px solid var(--ev-input-line)!important;border-radius:9px!important;
    padding:12px 14px!important;line-height:1.6!important;font-size:.96rem!important;box-shadow:none!important;
    caret-color:var(--ev-focus)!important;resize:vertical;
}
:is([data-testid="stTextInput"],[data-testid="stNumberInput"],[data-testid="stSelectbox"],[data-testid="stTextArea"]) :is(input,textarea)::placeholder {
    color:var(--ev-muted)!important;-webkit-text-fill-color:var(--ev-muted)!important;opacity:1!important;
}
[data-testid="stTextInput"] :is([data-testid="stTextInputRootElement"],[data-baseweb="input"]):focus-within,
[data-testid="stNumberInput"] [data-testid="stNumberInputContainer"]:focus-within,
[data-testid="stSelectbox"] :is([role="group"]:has(input[role="combobox"]),div:has(>input[role="combobox"]),[data-baseweb="select"]>div):focus-within,
[data-testid="stTextArea"] textarea:focus {
    border-color:var(--ev-focus)!important;box-shadow:0 0 0 3px var(--ev-ring)!important;outline:none!important;
}
[data-testid="stTextInput"] input:-webkit-autofill,[data-testid="stTextArea"] textarea:-webkit-autofill {
    -webkit-box-shadow:0 0 0 1000px var(--ev-input) inset!important;-webkit-text-fill-color:var(--ev-text)!important;
}
:is([data-testid="stTextInput"],[data-testid="stNumberInput"],[data-testid="stSelectbox"]) button {
    background:transparent!important;color:var(--ev-text)!important;
}
[data-testid="stSelectbox"] :is([data-baseweb="select"] span,[data-baseweb="select"] [role="combobox"],[data-baseweb="select"]>div>div,[role="group"] svg,[data-baseweb="select"] svg) {
    color:var(--ev-text)!important;-webkit-text-fill-color:var(--ev-text)!important;background:transparent!important;
}
[data-testid="stNumberInputStepUp"],[data-testid="stNumberInputStepDown"] {border-left:1px solid var(--ev-line)!important;}
:is([data-testid="stSelectboxVirtualDropdown"],[data-baseweb="popover"]:has([role="listbox"])) {
    background:var(--ev-raised)!important;border:1px solid var(--ev-line)!important;border-radius:10px!important;
    color:var(--ev-text)!important;color-scheme:__SCHEME__!important;box-shadow:var(--ev-shadow)!important;
}
:is([data-testid="stSelectboxVirtualDropdown"],[data-baseweb="popover"]:has([role="listbox"])) :is([role="listbox"],[role="option"],ul,li,span,[data-item-hl]) {
    background:transparent!important;color:var(--ev-text)!important;-webkit-text-fill-color:var(--ev-text)!important;
}
:is([data-testid="stSelectboxVirtualDropdown"],[data-baseweb="popover"]:has([role="listbox"])) [role="option"]:is(:hover,[data-hovered="true"],[data-focused="true"],[aria-selected="true"]) {
    background:var(--ev-subtle)!important;
}
:is([data-testid="stSelectboxVirtualDropdown"],[data-baseweb="popover"]:has([role="listbox"])) [role="option"]:focus-visible {outline:2px solid var(--ev-focus)!important;outline-offset:-2px;}
[data-testid="stSelectbox"] [aria-invalid="true"],[data-testid="stFileChip"][aria-invalid="true"]{border-color:var(--ev-red)!important;}
[data-testid="stRadio"] [role="radiogroup"] {color:var(--ev-text)!important;}
[data-testid="stCheckbox"] label span[data-baseweb="checkbox"]>div,[data-testid="stCheckbox"] [role="checkbox"] {background:var(--ev-input)!important;border-color:var(--ev-input-line)!important;}
[data-testid="stCheckbox"] [aria-checked="true"]{background:var(--ev-accent)!important;border-color:var(--ev-accent)!important;}
/* Buttons including tooltip-wrapped controls and text inside Markdown labels. */
:is(.stButton,.stDownloadButton) button {
    border-radius:9px!important;min-height:42px!important;font-weight:600!important;padding:.45rem 1rem!important;
    box-shadow:none!important;transition:background-color .12s,border-color .12s;
}
:is(.stButton,.stDownloadButton) button:not(:disabled) {
    background:var(--ev-surface)!important;border:1px solid var(--ev-input-line)!important;
    color:var(--ev-text)!important;-webkit-text-fill-color:var(--ev-text)!important;
}
:is(.stButton,.stDownloadButton) button:not(:disabled):hover {background:var(--ev-subtle)!important;border-color:var(--ev-accent)!important;}
:is(.stButton,.stDownloadButton) button:is([kind="primary"],[data-testid="stBaseButton-primary"]):not(:disabled) {
    background:var(--ev-accent)!important;border-color:var(--ev-accent)!important;color:var(--ev-on-accent)!important;
    -webkit-text-fill-color:var(--ev-on-accent)!important;
}
:is(.stButton,.stDownloadButton) button:is([kind="primary"],[data-testid="stBaseButton-primary"]):not(:disabled):hover {background:var(--ev-accent-hover)!important;}
:is(.stButton,.stDownloadButton) button:disabled {
    background:var(--ev-disabled)!important;border:1px solid var(--ev-line)!important;color:var(--ev-disabled-text)!important;
    -webkit-text-fill-color:var(--ev-disabled-text)!important;opacity:1!important;cursor:not-allowed!important;
}
:is([data-testid="stAppViewContainer"],[data-testid="stSidebar"]) :is(.stButton,.stDownloadButton) button * {
    color:inherit!important;-webkit-text-fill-color:inherit!important;
}
:is(.stButton,.stDownloadButton) button:focus-visible, [data-testid="stFileUploader"] button:focus-visible {outline:2px solid var(--ev-focus)!important;outline-offset:2px!important;}
[data-testid="stFileUploaderDropzone"] {background:var(--ev-input)!important;border:1.5px dashed var(--ev-input-line)!important;border-radius:11px!important;padding:14px 16px!important;}
[data-testid="stFileUploader"] :is([data-testid="stFileUploaderDropzoneInstructions"],[data-testid="stFileUploaderDropzoneInstructions"] *) {color:var(--ev-secondary)!important;}
[data-testid="stFileUploader"] button {background:var(--ev-surface)!important;border:1px solid var(--ev-line)!important;border-radius:8px!important;color:var(--ev-text)!important;-webkit-text-fill-color:var(--ev-text)!important;}
[data-testid="stFileUploader"] button[aria-label*="Add"],[data-testid="stFileUploader"] button[title*="Add"]{display:none!important;}
[data-testid="stFileUploader"] :is([data-testid="stFileChip"],[data-testid="stFileUploaderFile"],[data-testid="stFileUploaderDropzone"] li:not(:has([data-testid="stFileChip"]))) {
    background:var(--ev-raised)!important;color:var(--ev-text)!important;border:1px solid var(--ev-line)!important;border-radius:8px!important;
}
[data-testid="stFileUploader"] :is([data-testid="stFileChip"],[data-testid="stFileUploaderFile"],[data-testid="stFileUploaderDropzone"] li) :is(div,span,p,small,svg){
    color:var(--ev-text)!important;-webkit-text-fill-color:var(--ev-text)!important;opacity:1!important;background:transparent!important;
}
[data-testid="stFileUploader"] [data-testid="stFileChip"][aria-invalid="true"]{border-color:var(--ev-red)!important;}
/* Native content containers and document previews. */
[data-testid="stExpander"] {background:var(--ev-surface)!important;color:var(--ev-text)!important;border:1px solid var(--ev-line)!important;border-radius:10px!important;}
[data-testid="stExpander"] details,[data-testid="stExpander"] summary,[data-testid="stExpanderDetails"] {
    background:var(--ev-surface)!important;color:var(--ev-text)!important;border-color:var(--ev-line)!important;
}
[data-testid="stExpander"] summary {padding:.75rem .9rem!important;}
[data-testid="stExpander"] summary:hover {background:var(--ev-subtle)!important;}
[data-testid="stExpander"] summary :is(p,span,svg){color:var(--ev-text)!important;}
[data-testid="stText"],[data-testid="stText"] :is(div,pre,span,p){color:var(--ev-text)!important;-webkit-text-fill-color:var(--ev-text)!important;opacity:1!important;overflow-wrap:anywhere;line-height:1.65!important;}
[data-testid="stVerticalBlockBorderWrapper"] {border-color:var(--ev-line)!important;}
/* Current Streamlit styles bordered containers through the keyed block. */
[class*="st-key-ev_panel_"] {background:var(--ev-surface)!important;border-radius:13px!important;}
[data-testid="stMetric"] {background:var(--ev-surface)!important;border:1px solid var(--ev-line)!important;border-radius:12px!important;padding:15px 18px!important;min-height:104px;box-shadow:var(--ev-shadow);}
[data-testid="stMetricLabel"],[data-testid="stMetricLabel"] :is(p,span){color:var(--ev-muted)!important;font-weight:600!important;white-space:normal!important;line-height:1.35!important;}
[data-testid="stMetricValue"],[data-testid="stMetricValue"]>div {color:var(--ev-text)!important;font-weight:650!important;font-size:clamp(1.25rem,2vw,1.9rem)!important;white-space:normal!important;overflow-wrap:anywhere;line-height:1.25!important;overflow:visible!important;}
[data-testid="stMetricValue"]{text-overflow:clip!important;}
.st-key-ev_panel_summary [data-testid="stHorizontalBlock"]:first-of-type [data-testid="stMetric"] {border-top:3px solid var(--ev-line)!important;}
.st-key-ev_panel_summary [data-testid="stHorizontalBlock"]:first-of-type [data-testid="stColumn"]:nth-child(2) [data-testid="stMetric"] {border-top-color:var(--ev-teal)!important;}
.st-key-ev_panel_summary [data-testid="stHorizontalBlock"]:first-of-type [data-testid="stColumn"]:nth-child(3) [data-testid="stMetric"] {border-top-color:var(--ev-amber)!important;}
.st-key-ev_panel_summary [data-testid="stHorizontalBlock"]:first-of-type [data-testid="stColumn"]:nth-child(4) [data-testid="stMetric"] {border-top-color:var(--ev-red)!important;}
/* Streamlit can paint the native notification inside stAlert independently
   of the outer wrapper. Use a single theme-aware surface, including st.info. */
[data-testid="stAlert"],
[data-testid="stAlertContainer"]:not([data-testid="stAlert"] *) {
    border-radius:10px!important;border:1px solid var(--ev-line)!important;
    background:var(--ev-subtle)!important;color:var(--ev-text)!important;
    -webkit-text-fill-color:var(--ev-text)!important;
}
[data-testid="stAlert"]:has([data-testid="stAlertContentInfo"]),
[data-testid="stAlertContainer"]:not([data-testid="stAlert"] *):has([data-testid="stAlertContentInfo"]) {
    background:var(--ev-subtle)!important;border-color:var(--ev-accent)!important;
}
[data-testid="stAlert"]:has([data-testid="stAlertContentSuccess"]),
[data-testid="stAlertContainer"]:not([data-testid="stAlert"] *):has([data-testid="stAlertContentSuccess"]) {
    background:var(--ev-teal-bg)!important;border-color:var(--ev-teal)!important;
}
[data-testid="stAlert"]:has([data-testid="stAlertContentWarning"]),
[data-testid="stAlertContainer"]:not([data-testid="stAlert"] *):has([data-testid="stAlertContentWarning"]) {
    background:var(--ev-amber-bg)!important;border-color:var(--ev-amber)!important;
}
[data-testid="stAlert"]:has([data-testid="stAlertContentError"]),
[data-testid="stAlertContainer"]:not([data-testid="stAlert"] *):has([data-testid="stAlertContentError"]) {
    background:var(--ev-red-bg)!important;border-color:var(--ev-red)!important;
}
/* Neutralize both legacy Base Web and newer nested alert backgrounds.
   Do not apply transparency to the outer status surface itself. */
:is([data-testid="stAlert"],[data-testid="stAlertContainer"]) :is(div,[data-baseweb="notification"],[role="alert"]) {
    background:transparent!important;box-shadow:none!important;border-color:transparent!important;
}
:is([data-testid="stAlert"],[data-testid="stAlertContainer"]) :is(p,span,div,svg,li,strong,em) {
    color:var(--ev-text)!important;-webkit-text-fill-color:var(--ev-text)!important;opacity:1!important;
}
[data-testid="stTooltipContent"],[data-baseweb="tooltip"]>div {background:var(--ev-raised)!important;color:var(--ev-text)!important;border:1px solid var(--ev-line)!important;}
:is([data-testid="stExpandSidebarButton"],[data-testid="stSidebarCollapseButton"],[data-testid="stMainMenu"],[data-testid="stToolbarActionButton"]) button,
button:is([data-testid="stExpandSidebarButton"],[data-testid="stSidebarCollapseButton"]) {background:var(--ev-surface)!important;border:1px solid var(--ev-line)!important;color:var(--ev-text)!important;border-radius:8px!important;}
:is([data-testid="stExpandSidebarButton"],[data-testid="stSidebarCollapseButton"],[data-testid="stMainMenu"],[data-testid="stToolbarActionButton"]) :is(span,svg) {color:var(--ev-text)!important;}
/* Layout: restrained institutional typography, long-form reading, strong hierarchy. */
.ev-brand {display:flex;align-items:center;gap:12px;padding:0 0 16px;border-bottom:1px solid var(--ev-line);margin-bottom:8px;}
.ev-brand img {width:49px;height:49px;object-fit:contain;flex:0 0 49px;}
.ev-brand-name {font-size:1.43rem;line-height:1.1;font-weight:750;letter-spacing:-.045em;color:var(--ev-text);}
.ev-brand-note {font-size:.76rem;color:var(--ev-muted);margin-top:4px;}
.ev-nav {display:flex;flex-direction:column;gap:3px;margin:8px 0;}
.ev-nav a {display:flex;gap:12px;align-items:center;padding:9px 11px;border-radius:7px;text-decoration:none!important;font-size:.91rem;font-weight:530;color:var(--ev-text)!important;}
.ev-nav a:hover,.ev-nav a:focus-visible {background:var(--ev-subtle);color:var(--ev-accent)!important;}
.ev-nav-index {font-size:.7rem;font-variant-numeric:tabular-nums;color:var(--ev-muted);width:23px;}
/* Brand presentation: original left-logo / right-copy arrangement, using
   the new institutional palette and the unchanged modern EviLens mark. */
.ev-hero {
    position:relative;background:linear-gradient(112deg,var(--ev-surface),var(--ev-raised));
    border:1px solid var(--ev-line);border-radius:16px;padding:24px 30px;
    box-shadow:var(--ev-shadow);overflow:hidden;
}
.ev-hero:before {
    content:"";position:absolute;left:0;right:0;top:0;height:4px;
    background:linear-gradient(90deg,#DAC28A 0%,var(--ev-accent) 55%,var(--ev-line) 100%);
}
.ev-hero-row {display:flex;align-items:center;gap:24px;min-width:0;}
.ev-hero-copy {flex:1;min-width:0;display:flex;flex-direction:column;align-items:flex-start;gap:7px;}
.ev-hero-kicker {
    display:inline-block;max-width:100%;margin:0;padding:5px 11px;
    border-radius:999px;border:1px solid var(--ev-line);background:var(--ev-subtle);
    color:var(--ev-accent);font-size:.74rem;font-weight:680;letter-spacing:.075em;
    line-height:1.4;text-transform:uppercase;overflow-wrap:anywhere;
}
.ev-hero h1, [data-testid="stAppViewContainer"] .ev-hero h1 {
    font-size:clamp(2rem,3.2vw,2.65rem)!important;line-height:1.12!important;
    margin:0!important;padding:0!important;letter-spacing:-.04em!important;font-weight:750!important;
}
.ev-hero .ev-subtitle {
    font-size:.98rem;line-height:1.5;color:var(--ev-secondary);overflow-wrap:anywhere;margin:0;
}
.ev-hero .ev-principle {
    font-size:.86rem;line-height:1.6;color:var(--ev-secondary);
    margin-top:3px;padding:1px 0 1px 11px;border-left:3px solid var(--ev-accent);
    overflow-wrap:anywhere;
}
.ev-hero img {
    display:block;width:104px;height:104px;object-fit:contain;flex:0 0 104px;
}
@media(max-width:760px){
    .ev-hero{padding:24px 22px;}
    .ev-hero-row{gap:18px;}
    .ev-hero img{width:86px;height:86px;flex-basis:86px;}
    .ev-hero-kicker{font-size:.68rem;letter-spacing:.045em;}
}
@media(max-width:480px){
    .ev-hero{padding:20px 18px;}
    .ev-hero-row{flex-direction:column;align-items:flex-start;gap:14px;}
    .ev-hero img{width:62px;height:62px;flex:0 0 auto;}
    [data-testid="stAppViewContainer"] .ev-hero h1{font-size:2rem!important;}
    .ev-hero .ev-subtitle{font-size:.94rem;}
}
.ev-module-title {font-size:1rem;font-weight:670;color:var(--ev-text);margin:10px 0 4px;letter-spacing:-.01em;}
.ev-small {font-size:.82rem;line-height:1.5;color:var(--ev-muted);overflow-wrap:anywhere;}
.ev-meta-line {display:flex;flex-wrap:wrap;gap:8px 20px;color:var(--ev-muted);font-size:.83rem;line-height:1.5;}
.ev-case-name {font-size:1.3rem;font-weight:650;letter-spacing:-.02em;margin:2px 0 8px;color:var(--ev-text);overflow-wrap:anywhere;}
.ev-card {background:var(--ev-surface);border:1px solid var(--ev-line);border-radius:12px;padding:20px 22px;box-shadow:var(--ev-shadow);height:100%;}
.ev-card-title {font-size:1.05rem;font-weight:680;color:var(--ev-text);letter-spacing:-.01em;margin-bottom:10px;line-height:1.4;}
.ev-body {font-size:.98rem;line-height:1.68;color:var(--ev-text);overflow-wrap:anywhere;white-space:pre-wrap;max-width:93ch;}
.ev-prompt-box {background:var(--ev-input);border-radius:9px;padding:12px 15px;margin:12px 0 0;line-height:1.6;font-size:.91rem;color:var(--ev-secondary);overflow-wrap:anywhere;}
.ev-chip {display:inline-flex;align-items:center;gap:5px;border-radius:6px;padding:4px 9px;background:var(--ev-subtle);color:var(--ev-text);font-size:.77rem;line-height:1.35;font-weight:620;max-width:100%;overflow-wrap:anywhere;}
.ev-chip.explained,.ev-chip.verified {background:var(--ev-teal-bg);color:var(--ev-teal);}
.ev-chip.needs_review,.ev-chip.manual {background:var(--ev-amber-bg);color:var(--ev-amber);}
.ev-chip.unexplained {background:var(--ev-red-bg);color:var(--ev-red);}
.ev-factor-head{display:flex;justify-content:space-between;align-items:flex-start;gap:12px;flex-wrap:wrap;margin:3px 0 10px;}
.ev-factor-head .ev-card-title{margin:0;}
.ev-finding-list {margin:10px 0 2px;padding:0;list-style:none;}
.ev-finding-list li {position:relative;margin:0!important;padding:9px 0 9px 18px;line-height:1.55;border-top:1px solid var(--ev-line);font-size:.94rem;}
.ev-finding-list li:before {content:"";position:absolute;left:1px;top:17px;width:6px;height:6px;background:var(--ev-accent);border-radius:50%;}
.ev-delay-strip {display:flex;gap:3px;height:13px;border-radius:6px;overflow:hidden;margin:6px 0 10px;background:var(--ev-line);}
.ev-delay-strip span.explained {background:var(--ev-teal);}
.ev-delay-strip span.needs_review {background:var(--ev-amber);}
.ev-delay-strip span.unexplained {background:var(--ev-red);}
.ev-delay-legend {display:flex;flex-wrap:wrap;gap:8px 20px;font-size:.84rem;color:var(--ev-secondary);}
.ev-delay-legend i {display:inline-block;width:10px;height:10px;border-radius:2px;margin-right:6px;}
.ev-delay-legend .explained i {background:var(--ev-teal);}
.ev-delay-legend .needs_review i {background:var(--ev-amber);}
.ev-delay-legend .unexplained i {background:var(--ev-red);}
.ev-segment {border-top:1px solid var(--ev-line);padding:14px 0 12px;}
.ev-segment:first-child {border-top:none;}
.ev-segment-head {display:flex;justify-content:space-between;align-items:flex-start;gap:12px;flex-wrap:wrap;margin-bottom:5px;}
.ev-segment-title {font-size:1rem;font-weight:650;color:var(--ev-text);overflow-wrap:anywhere;}
.ev-source-card {background:var(--ev-input);border:1px solid var(--ev-line);border-radius:9px;padding:14px 16px;margin:10px 0;}
.ev-source-meta {display:flex;align-items:center;flex-wrap:wrap;gap:5px 12px;line-height:1.4;font-size:.79rem;color:var(--ev-muted);margin-bottom:11px;}
.ev-ref-id {font-family:ui-monospace,SFMono-Regular,Consolas,monospace;font-size:.72rem;color:var(--ev-secondary);overflow-wrap:anywhere;}
.ev-source-quote {border-left:3px solid var(--ev-accent);padding:3px 0 3px 12px;font-size:.94rem;line-height:1.65;color:var(--ev-text);white-space:pre-wrap;overflow-wrap:anywhere;}
.ev-source-context {background:var(--ev-surface);border:1px solid var(--ev-line);border-radius:8px;padding:14px;white-space:pre-wrap;overflow-wrap:anywhere;line-height:1.72;max-height:420px;overflow:auto;font-size:.94rem;color:var(--ev-text);}
.ev-source-card details {margin-top:13px;color:var(--ev-secondary);font-size:.84rem;}
.ev-source-card summary:focus-visible,.ev-auth-card summary:focus-visible,.ev-nav a:focus-visible {outline:2px solid var(--ev-focus);outline-offset:3px;}
.ev-source-card summary {cursor:pointer;font-weight:620;color:var(--ev-accent);padding:5px 0;}
.ev-source-card mark {background:var(--ev-highlight)!important;color:var(--ev-highlight-text)!important;-webkit-text-fill-color:var(--ev-highlight-text)!important;padding:1px 1px;border-radius:2px;}
.ev-review-head {background:var(--ev-subtle);border:1px solid var(--ev-line);border-radius:9px;padding:12px 15px;margin:7px 0 5px;}
/* A single continuous comparison matrix. The option headers and shared
   dimensional labels now belong to the same surface as their aligned cells. */
.ev-comparison {
    display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:0;
    align-items:stretch;background:var(--ev-surface);
    border:1px solid var(--ev-line);border-top:3px solid var(--ev-accent);
    border-radius:12px;overflow:hidden;
}
.ev-compare-head {
    display:flex;align-items:center;background:var(--ev-raised);color:var(--ev-text);
    min-width:0;padding:19px 18px;font-weight:680;font-size:1rem;
    line-height:1.35;overflow-wrap:anywhere;
}
.ev-compare-head + .ev-compare-head,
.ev-compare-cell + .ev-compare-cell {border-left:1px solid var(--ev-line);}
.ev-compare-row-label {
    grid-column:1/-1;background:var(--ev-subtle);color:var(--ev-text);
    font-size:.85rem;letter-spacing:.01em;font-weight:680;
    padding:10px 18px;border-top:1px solid var(--ev-line);
    border-bottom:1px solid var(--ev-line);
}
.ev-compare-cell {
    min-width:0;background:var(--ev-surface);padding:17px 18px 20px;
    font-size:.93rem;line-height:1.6;color:var(--ev-text);overflow-wrap:anywhere;
}
.ev-compare-cell ul {padding-left:1rem;margin:0;}
.ev-compare-cell li+li {margin-top:6px;}
.ev-mobile-option {display:none;}
@media(max-width:760px){
    .ev-comparison{grid-template-columns:minmax(0,1fr);}
    .ev-compare-head{display:none;}
    .ev-compare-row-label{padding:10px 15px;}
    .ev-compare-row-label:nth-child(4){border-top:0;}
    .ev-mobile-option{display:block;color:var(--ev-muted);font-size:.76rem;font-weight:680;margin-bottom:5px;}
    .ev-compare-cell{padding:13px 15px 15px;}
    .ev-compare-cell + .ev-compare-cell{border-left:0;border-top:1px solid var(--ev-line);}
}
.ev-auth-card {background:var(--ev-surface);border:1px solid var(--ev-line);border-radius:11px;padding:20px 22px;margin:0 0 12px;}
.ev-auth-header {display:flex;justify-content:space-between;align-items:flex-start;gap:12px;flex-wrap:wrap;margin-bottom:8px;}
.ev-auth-name {font-weight:680;font-size:1.06rem;line-height:1.4;color:var(--ev-text);max-width:70ch;}
.ev-auth-meta {font-size:.93rem;line-height:1.65;color:var(--ev-secondary);margin:8px 0;overflow-wrap:anywhere;}
.ev-auth-meta strong {color:var(--ev-text);}
.ev-auth-link {display:inline-block;margin-top:10px;font-size:.88rem;font-weight:650;}
.ev-auth-card details {margin:12px 0 4px;border-top:1px solid var(--ev-line);padding-top:10px;}
.ev-auth-card summary {cursor:pointer;color:var(--ev-accent);font-size:.88rem;font-weight:650;}
.ev-authority-quote {white-space:pre-wrap;overflow-wrap:anywhere;background:var(--ev-input);border-left:3px solid var(--ev-line);border-radius:5px;padding:12px 14px;color:var(--ev-text);margin:8px 0;font-size:.93rem;line-height:1.65;}
.ev-mode-badge {display:inline-flex;align-items:center;gap:7px;background:var(--ev-subtle);color:var(--ev-text);border:1px solid var(--ev-line);border-radius:6px;padding:4px 9px;font-size:.77rem;font-weight:600;}
.ev-mode-dot {width:7px;height:7px;background:var(--ev-accent);border-radius:50%;}
.ev-sidebar-refs {font-size:.84rem;line-height:1.5;}
.ev-sidebar-refs li {margin:0 0 10px;}
.ev-report-body {max-width:88ch;font-size:1rem;line-height:1.7;}
@media(prefers-reduced-motion:reduce){*{scroll-behavior:auto!important;transition:none!important;}}
'''
    st.markdown("<style>" + css.replace("__VARS__", variables).replace("__SCHEME__", scheme) + "</style>", unsafe_allow_html=True)


def chip(status: str, label: str | None = None) -> str:
    status = str(status or "")
    css_cls = status if status in ("explained", "needs_review", "unexplained", "verified", "manual") else ""
    return f'<span class="ev-chip {css_cls}">{safe_text(label or status.replace("_", " ").title())}</span>'


def render_reference(payload: dict, ref: dict, *, context: int = 450) -> None:
    """Show the exact verified quotation first; surrounding record on demand."""
    kind = "Supporting records" if ref.get("source") == "supporting_records" else "Full filing"
    excerpt = highlighted_source(payload, ref, context=0)
    expanded = highlighted_source(payload, ref, context=context)
    st.markdown(
        f'<div class="ev-source-card"><div class="ev-source-meta"><strong>{safe_text(kind)}</strong>'
        f'<span>{safe_text(ref.get("filename", "Submitted record"))}</span>'
        f'<span class="ev-ref-id">{safe_text(ref.get("id", ""))}</span></div>'
        f'<div class="ev-source-quote">{excerpt}</div>'
        f'<details><summary>Read surrounding source text</summary><div class="ev-source-context">{expanded}</div></details>'
        f'</div>', unsafe_allow_html=True
    )


def render_delay_bar(summary: dict) -> None:
    values = [summary.get("explained_days"), summary.get("needs_review_days"), summary.get("unexplained_days")]
    total = summary.get("total_delay_days")
    if not isinstance(total, int) or total <= 0 or any(not isinstance(x, int) or x < 0 for x in values) or sum(values) != total:
        return
    statuses = ("explained", "needs_review", "unexplained")
    labels = ("Explained", "Needs review", "Unexplained / unverified")
    aria = "; ".join(f"{label}: {value} days" for label, value in zip(labels, values))
    bar = "".join(f'<span class="{status}" style="flex:{value} 1 0"></span>' for status, value in zip(statuses, values) if value)
    legend = "".join(f'<span class="{status}"><i></i>{label} · {value} d</span>' for status, label, value in zip(statuses, labels, values))
    st.markdown(f'<div class="ev-delay-strip" role="img" aria-label="{escape(aria, quote=True)}">{bar}</div><div class="ev-delay-legend">{legend}</div>', unsafe_allow_html=True)
