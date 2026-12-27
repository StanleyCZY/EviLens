import base64
from datetime import date
import hashlib
import os
import re
from pathlib import Path
from dotenv import load_dotenv
import streamlit as st
from evidence_review import STATUSES, apply_human_review, executive_summary
from ui_design import apply_examiner_theme, chip, render_delay_bar, render_reference
from sample_cases import SAMPLE_CASES, get_sample, get_sample_file
from exporters import build_json_report, build_markdown_report, build_pdf_report
from kb_evidence import VERIFIED_AUTHORITIES
from prompts import CORE_PRINCIPLE, NEUTRAL_DISCLAIMER, PRODUCT_SUBTITLE, PRODUCT_TITLE
from services import (
    analyze_late_evidence,
    _normalize_report,
    parse_flex_date,
    assess_document_relevance,
    build_smart_excerpt,
    compute_delay_days,
    extract_case_fields_from_text,
    extract_supporting_records_section,
    extract_text_from_bytes,
    safe_text,
)

load_dotenv()

LOGO_PATH = Path(__file__).resolve().parent / "evilens_logo.png"
st.set_page_config(page_title=PRODUCT_TITLE, page_icon=str(LOGO_PATH) if LOGO_PATH.exists() else "⚖️", layout="wide")


def _logo_data_uri(path: Path) -> str:
    if not path.exists():
        return ""
    encoded = base64.b64encode(path.read_bytes()).decode("ascii")
    return f"data:image/png;base64,{encoded}"


def _pick_text(data: dict, *keys: str, default: str = "Not specified.") -> str:
    if not isinstance(data, dict):
        return default
    for key in keys:
        val = data.get(key)
        if val is not None and str(val).strip():
            return str(val).strip()
    return default


def _to_bytes(content) -> bytes:
    if isinstance(content, (bytes, bytearray)):
        return bytes(content)
    return str(content or "").encode("utf-8")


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


def render_hero_and_stepper(title: str, subtitle: str, principle: str) -> None:
    uri = _logo_data_uri(LOGO_PATH)
    logo = f'<img src="{uri}" alt="EviLens logo">' if uri else ""
    st.markdown(
        f'<div class="ev-hero"><div class="ev-hero-row">{logo}<div class="ev-hero-copy">'
        f'<div class="ev-hero-kicker">Arbitral procedural decision-support</div>'
        f'<h1>{safe_text(title)}</h1>'
        f'<div class="ev-subtitle">{safe_text(subtitle)}</div>'
        f'<div class="ev-principle">{safe_text(principle)}</div>'
        f'</div></div></div>',
        unsafe_allow_html=True,
    )


if "ev_theme_mode" not in st.session_state:
    st.session_state["ev_theme_mode"] = _detect_default_theme_mode()

if "ev_rebuttal_days_needed" not in st.session_state:
    st.session_state["ev_rebuttal_days_needed"] = None

if "ev_uploader_key_ver" not in st.session_state:
    st.session_state["ev_uploader_key_ver"] = 0

INTAKE_FIELDS = (
    "case_title",
    "stage",
    "original_deadline",
    "actual_submission_date",
    "hearing_date",
    "rebuttal_requested_by",
    "applicable_rules",
    "arbitration_seat",
    "issues_in_dispute",
    "submitting_party",
    "late_reason",
    "opposing_objection",
    "evidence_summary",
)

AUTOFILL_EXTRA_KEYS = (
    "early_extension_sought",
    "prior_extensions",
    "timeline_events",
    "supporting_records_summary",
    "narrative_vs_record_conflicts",
    "duplicate_evidence_flags",
)


def _active_api_key(override_key: str | None) -> str | None:
    val = (override_key or "").strip() or os.getenv("GEMINI_API_KEY", "").strip() or os.getenv("GOOGLE_API_KEY", "").strip()
    return val or None


def _upload_signature(uploaded_file) -> str:
    raw = uploaded_file.getvalue()
    digest = hashlib.sha256(raw).hexdigest()[:16]
    return f"{uploaded_file.name}:{len(raw)}:{digest}"


def _parse_int_days(value: object) -> int | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return value if 0 <= value <= 90 else None
    if isinstance(value, float):
        iv = int(value)
        return iv if 0 <= iv <= 90 else None
    m = re.search(r"\d+", str(value))
    if not m:
        return None
    iv = int(m.group(0))
    return iv if 0 <= iv <= 90 else None


def _clear_report_state() -> None:
    st.session_state.pop("ev_report", None)
    st.session_state.pop("ev_report_payload", None)
    st.session_state.pop("ev_report_original_file", None)
    st.session_state["ev_review_version"] = st.session_state.get("ev_review_version", 0) + 1


def _clear_upload_state(reset_widget: bool = False) -> None:
    st.session_state.pop("ev_sample_name", None)
    st.session_state.pop("ev_sample_payload", None)
    st.session_state.pop("ev_sample_raw", None)
    st.session_state.pop("ev_doc_fit", None)
    st.session_state.pop("ev_last_upload_sig", None)
    st.session_state.pop("ev_uploaded_text", None)
    st.session_state.pop("ev_uploaded_filename", None)
    st.session_state.pop("ev_autofill_extras", None)
    st.session_state.pop("ev_extraction_warning", None)
    st.session_state.pop("ev_force_off_topic", None)
    if reset_widget:
        st.session_state["ev_uploader_key_ver"] = st.session_state.get("ev_uploader_key_ver", 0) + 1


def extract_uploaded_text(uploaded_file) -> str:
    return extract_text_from_bytes(uploaded_file.getvalue(), uploaded_file.name)


def reset_form() -> None:
    for field in INTAKE_FIELDS:
        st.session_state[f"ev_{field}"] = ""
    st.session_state["ev_rebuttal_days_needed"] = None
    st.session_state["ev_assessment_mode"] = "Current assessment"
    st.session_state["ev_assessment_date"] = date.today().isoformat()
    _clear_upload_state(reset_widget=True)
    _clear_report_state()


with st.sidebar:
    theme_mode = st.session_state["ev_theme_mode"]
    sidebar_logo_uri = _logo_data_uri(LOGO_PATH)
    brand_icon_html = f'<img src="{sidebar_logo_uri}" alt="EviLens logo">' if sidebar_logo_uri else ""
    st.markdown(
        f'<div class="ev-brand">{brand_icon_html}<div><div class="ev-brand-name">{safe_text(PRODUCT_TITLE)}</div>'
        '<div class="ev-brand-note">Arbitral procedural support</div></div></div>',
        unsafe_allow_html=True,
    )

    st.markdown("**Workspace**")
    nav = [("01", "Case & evidence intake", "ev-intake")]
    if st.session_state.get("ev_report"):
        nav += [
            ("", "Executive summary", "ev-summary"),
            ("02", "Four-factor analysis", "ev-factors"),
            ("", "Evidence library", "ev-evidence"),
            ("", "Human review", "ev-human-review"),
            ("03", "Scenario comparison", "ev-scenarios"),
            ("04", "Authorities", "ev-authorities"),
            ("05", "Assessment report", "ev-report"),
        ]
    st.markdown('<nav class="ev-nav" aria-label="Workspace sections">' + "".join(
        f'<a href="#{anchor}"><span class="ev-nav-index">{idx}</span>{safe_text(label)}</a>'
        for idx, label, anchor in nav) + '</nav>', unsafe_allow_html=True)
    st.divider()
    st.markdown("**Appearance**")
    mode_label = "Dark Mode Active" if theme_mode == "dark" else "Light Mode Active"
    st.markdown(
        f'<div class="ev-mode-badge"><span class="ev-mode-dot"></span>{mode_label}</div>',
        unsafe_allow_html=True,
    )
    if st.button(
        "Switch to Light Mode" if theme_mode == "dark" else "Switch to Dark Mode",
        key="ev_theme_toggle_btn", type="secondary", width="stretch",
    ):
        st.session_state["ev_theme_mode"] = "light" if theme_mode == "dark" else "dark"
        st.rerun()

    with st.expander("API Key Setting", expanded=False):
        api_key = st.text_input(
            "GEMINI_API_KEY (optional override)", type="password", key="ev_api_key_override",
        )

    with st.expander("Reference anchors", expanded=False):
        st.caption("Baseline sources. Case-specific applications appear in Authorities.")
        for auth in VERIFIED_AUTHORITIES:
            st.markdown(f"**{safe_text(auth['authority'])}**")
            st.caption(f"{auth['relevant_provision']} · {auth['verification_status']}")
            st.markdown(f"[Official source]({auth['source']})")

theme_mode = st.session_state["ev_theme_mode"]
apply_examiner_theme(theme_mode)

render_hero_and_stepper(PRODUCT_TITLE, PRODUCT_SUBTITLE, CORE_PRINCIPLE)

st.subheader("01 — Case & Evidence Intake", anchor="ev-intake")
with st.expander("Case intake — review or edit filing", expanded=not bool(st.session_state.get("ev_report"))):
    st.caption("Load a prepared demonstration filing or upload a case record. Offline Demo uses a prepared fixture, not live AI.")
    sample_name = st.selectbox("Sample case", list(SAMPLE_CASES), key="ev_sample_choice")
    sample_cols = st.columns(2)
    if sample_cols[0].button("Load Sample", type="secondary", width="stretch", key="ev_load_sample"):
        try:
            sample_payload, sample_raw = get_sample(sample_name)
            _clear_upload_state(reset_widget=True)
            _clear_report_state()
            st.session_state["ev_sample_name"] = sample_name
            st.session_state["ev_sample_payload"] = sample_payload
            st.session_state["ev_sample_raw"] = sample_raw
            for k in INTAKE_FIELDS:
                st.session_state[f"ev_{k}"] = sample_payload.get(k, "")
            st.session_state["ev_rebuttal_days_needed"] = sample_payload["rebuttal_days_needed"]
            st.session_state["ev_assessment_mode"] = "Simulation"
            st.session_state["ev_assessment_date"] = sample_payload["assessment_date"]
            st.rerun()
        except Exception as exc:
            st.error(f"Could not load sample filing: {exc}")
    if sample_cols[1].button("Reset Form", width="stretch"):
        reset_form()
        st.rerun()

    uploader_key = f"ev_filing_uploader_single_{st.session_state.get('ev_uploader_key_ver', 0)}"
    uploaded = st.file_uploader(
        "Filing Upload (.txt, .pdf, .docx) — 1 file max",
        type=["txt", "pdf", "docx"],
        accept_multiple_files=False,
        key=uploader_key,
    )
    if uploaded is None:
        if (
            st.session_state.get("ev_last_upload_sig")
            or st.session_state.get("ev_doc_fit")
            or st.session_state.get("ev_uploaded_text")
        ):
            _clear_upload_state(reset_widget=False)
    else:
        raw_bytes = uploaded.getvalue()
        sig = _upload_signature(uploaded)
        if len(raw_bytes) == 0:
            _clear_upload_state(reset_widget=False)
            _clear_report_state()
            st.error("Uploaded file is empty (0 bytes). Check file save/sync and re-upload.")
        elif st.session_state.get("ev_last_upload_sig") != sig:
            _clear_report_state()
            st.session_state.pop("ev_sample_name", None)
            st.session_state.pop("ev_sample_payload", None)
            st.session_state.pop("ev_sample_raw", None)
            st.session_state["ev_assessment_mode"] = "Current assessment"
            st.session_state.pop("ev_force_off_topic", None)
            st.session_state.pop("ev_autofill_extras", None)
            st.session_state.pop("ev_extraction_warning", None)
            st.session_state.pop("ev_doc_fit", None)
            try:
                extracted = extract_uploaded_text(uploaded)
            except Exception as exc:
                extracted = ""
                st.error(f"Failed to read uploaded file: {exc}")
            st.session_state["ev_last_upload_sig"] = sig
            st.session_state["ev_uploaded_text"] = extracted
            st.session_state["ev_uploaded_filename"] = uploaded.name
            if not extracted.strip():
                st.warning("File has bytes, but no readable text could be extracted.")
            else:
                active_key = _active_api_key(api_key)
                fit = assess_document_relevance(extracted, api_key=active_key)
                st.session_state["ev_doc_fit"] = fit

                if fit.get("fit_status") == "fit":
                    # Clear prior intake fields so switching files never leaks stale data
                    for field in INTAKE_FIELDS:
                        st.session_state[f"ev_{field}"] = ""
                    st.session_state["ev_rebuttal_days_needed"] = None

                    autofill = extract_case_fields_from_text(extracted, api_key=active_key)
                    if autofill.get("_extraction_warning"):
                        st.session_state["ev_extraction_warning"] = str(autofill["_extraction_warning"])
                    for field in INTAKE_FIELDS:
                        val = str(autofill.get(field) or "").strip()
                        if val:
                            st.session_state[f"ev_{field}"] = val
                    days = _parse_int_days(autofill.get("rebuttal_days_needed"))
                    if days is not None:
                        st.session_state["ev_rebuttal_days_needed"] = days
                    st.session_state["ev_evidence_summary"] = (
                        str(autofill.get("evidence_summary") or "").strip()
                        or build_smart_excerpt(extracted, max_chars=4000)
                    )
                    st.session_state["ev_autofill_extras"] = {
                        k: autofill.get(k)
                        for k in AUTOFILL_EXTRA_KEYS
                        if autofill.get(k) not in (None, "", [])
                    }
                elif fit.get("fit_status") == "borderline_precedent":
                    st.session_state["ev_evidence_summary"] = build_smart_excerpt(
                        extracted, max_chars=4000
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

    extraction_warn = st.session_state.get("ev_extraction_warning")
    if extraction_warn:
        st.warning(
            f"Auto-fill encountered an issue ({extraction_warn}); full document text and supporting records "
            "were still preserved for assessment. Please verify the intake fields below."
        )

    _preview_text = st.session_state.get("ev_uploaded_text") or ""
    if uploaded is not None and _preview_text.strip():
        _preview_supp = ""
        try:
            _preview_supp = extract_supporting_records_section(_preview_text) or ""
        except Exception:
            _preview_supp = ""
        _supp_note = (
            f" · Supporting records detected ({len(_preview_supp):,} chars)"
            if _preview_supp
            else " · No separate 'Supporting records' header detected (full text passed)"
        )
        st.caption(
            f"Extracted {len(_preview_text):,} chars from "
            f"{st.session_state.get('ev_uploaded_filename') or uploaded.name}{_supp_note}."
        )
        with st.expander("Preview Extracted Text & Supporting Records", expanded=False):
            st.text(_preview_text)

    st.markdown('<div class="ev-module-title">Case details</div>', unsafe_allow_html=True)
    case_title = st.text_input("Case Title", key="ev_case_title", placeholder="Parties and evidence description")
    c1, c2, c3 = st.columns(3)
    stage = c1.text_input("Procedural Stage", key="ev_stage")
    submitting_party = c2.text_input("Submitting Party", key="ev_submitting_party")
    rebuttal_days = c3.number_input(
        "Rebuttal Days Needed (blank if unknown)", min_value=0, max_value=90, value=None, key="ev_rebuttal_days_needed"
    )

    rules_col, seat_col = st.columns([2, 1])
    applicable_rules = rules_col.text_input("Applicable Rules", key="ev_applicable_rules", placeholder="Applicable arbitration rules")
    arbitration_seat = seat_col.text_input("Arbitration Seat", key="ev_arbitration_seat", placeholder="City or jurisdiction")

    st.markdown('<div class="ev-module-title">Procedural timetable</div>', unsafe_allow_html=True)
    d1, d2 = st.columns(2)
    original_deadline = d1.text_input("Original Deadline (YYYY-MM-DD)", key="ev_original_deadline", placeholder="YYYY-MM-DD")
    actual_submission_date = d2.text_input("Actual Submission Date (YYYY-MM-DD)", key="ev_actual_submission_date", placeholder="YYYY-MM-DD")

    h_col, r_col = st.columns(2)
    hearing_date = h_col.text_input("Confirmed Hearing Date (YYYY-MM-DD; blank if unknown)", key="ev_hearing_date")
    rebuttal_requested_by = r_col.text_input("Rebuttal Requested By (party; blank if unknown)", key="ev_rebuttal_requested_by")
    mode = st.radio("Assessment Mode", ["Current assessment", "Simulation"], horizontal=True, key="ev_assessment_mode")
    assessment_date = date.today().isoformat()
    if mode == "Simulation":
        if "ev_assessment_date" not in st.session_state:
            st.session_state["ev_assessment_date"] = assessment_date
        assessment_date = st.text_input("Assessment Date (YYYY-MM-DD)", key="ev_assessment_date")
        st.info("Simulation: procedural timing is assessed as of this date, not today's date. The generation timestamp remains the actual timestamp.")

    delay_days = compute_delay_days(original_deadline, actual_submission_date)
    if delay_days is not None:
        if delay_days > 0:
            st.caption(f"Calculated delay: {delay_days} day(s) after original deadline.")
        elif delay_days == 0:
            st.caption("Calculated delay: Submitted on the original deadline.")
        else:
            st.caption(f"Calculated delay: Submitted {abs(delay_days)} day(s) before deadline.")

    st.markdown('<div class="ev-module-title">Parties’ positions and relevance</div>', unsafe_allow_html=True)
    issues_in_dispute = st.text_area("Issues in Dispute", key="ev_issues_in_dispute", height=90, placeholder="Identify the contested issues this evidence relates to.")
    reason_col, objection_col = st.columns(2)
    late_reason = reason_col.text_area("Why was it submitted late?", key="ev_late_reason", height=150, placeholder="State the reason and relevant supporting record.")
    opposing_objection = objection_col.text_area("Opposing Party's Objection", key="ev_opposing_objection", height=150, placeholder="Describe the objection and any claimed procedural prejudice.")
    evidence_summary = st.text_area("Evidence Summary / Relevance", key="ev_evidence_summary", height=115, placeholder="Describe what the evidence is intended to establish.")

    allow_run = True
    if (fit_info or {}).get("fit_status") == "off_topic":
        allow_run = st.checkbox(
            "I understand this file appears off-topic and still want to run a manual assessment.",
            value=False,
            key="ev_force_off_topic",
        )

    _sample = st.session_state.get("ev_sample_payload") or {}
    uploaded_text = str(_sample.get("source_document_text") or "")
    uploaded_filename = str(_sample.get("source_filename") or "")
    if uploaded is not None and len(uploaded.getvalue()) > 0:
        current_sig = _upload_signature(uploaded)
        if st.session_state.get("ev_last_upload_sig") == current_sig and "ev_uploaded_text" in st.session_state:
            uploaded_text = st.session_state["ev_uploaded_text"]
        else:
            try:
                uploaded_text = extract_uploaded_text(uploaded)
            except Exception:
                uploaded_text = ""
            st.session_state["ev_last_upload_sig"] = current_sig
            st.session_state["ev_uploaded_text"] = uploaded_text
            st.session_state["ev_uploaded_filename"] = uploaded.name
        uploaded_filename = st.session_state.get("ev_uploaded_filename") or uploaded.name

    try:
        supporting_text = (extract_supporting_records_section(uploaded_text) or "") if uploaded_text else ""
    except Exception:
        supporting_text = ""

    payload = {
        "case_title": case_title,
        "hearing_date": hearing_date,
        "rebuttal_requested_by": rebuttal_requested_by,
        "assessment_mode": "simulation" if mode == "Simulation" else "current",
        "assessment_date": assessment_date,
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
        "source_filename": uploaded_filename,
        "source_document_text": uploaded_text,
        "document_text": uploaded_text,
        "supporting_records_text": supporting_text,
    }

    if uploaded_text.strip():
        for _ek, _ev in (st.session_state.get("ev_autofill_extras") or {}).items():
            if _ev not in (None, "", []):
                payload[_ek] = _ev

    if _sample:
        st.caption("Demonstration filing supplied by the project author. Original extracted records are preserved.")
        with st.expander("Sample supporting evidence", expanded=False):
            st.text(supporting_text)
            sample_filename, sample_bytes = get_sample_file(st.session_state["ev_sample_name"])
            st.download_button("Download original sample filing", sample_bytes, file_name=sample_filename, mime="application/vnd.openxmlformats-officedocument.wordprocessingml.document")
    valid_dates = all(not str(v).strip() or parse_flex_date(v) for v in (original_deadline, actual_submission_date, hearing_date))
    valid_assessment = parse_flex_date(assessment_date) is not None
    if mode == "Simulation" and parse_flex_date(actual_submission_date) and valid_assessment:
        valid_assessment = parse_flex_date(assessment_date) >= parse_flex_date(actual_submission_date)
    if not valid_dates or not valid_assessment:
        st.error("Enter valid dates. A simulation assessment date must not precede the actual filing date.")
    buttons = st.columns(2) if _sample else [st.container()]
    run_live = buttons[0].button("Run Neutral Assessment", type="primary", disabled=not allow_run or not valid_dates or not valid_assessment, width="stretch")
    # Demo fixture is tied to unchanged original data; edited inputs require live reassessment.
    fixture_same = bool(_sample) and all(payload.get(k) == _sample.get(k) for k in INTAKE_FIELDS + ("assessment_mode", "assessment_date", "rebuttal_days_needed"))
    run_demo = False
    if _sample:
        run_demo = buttons[1].button("Run Offline Demo", disabled=not fixture_same, width="stretch", help="Uses prepared structured fixture through the same normalization and evidence-verification pipeline; not a live AI response.")
    if run_live or run_demo:
        if not any([case_title.strip(), late_reason.strip(), evidence_summary.strip(), uploaded_text.strip()]):
            st.warning("Please upload a filing, load a sample, or enter case details.")
        else:
            _clear_report_state()
            try:
                with st.spinner("Running neutral procedural assessment..."):
                    if run_demo:
                        result = _normalize_report(st.session_state["ev_sample_raw"], "Offline prepared fixture — not live AI", payload)
                    else:
                        result = analyze_late_evidence(payload, api_key=_active_api_key(api_key))
                    st.session_state["ev_report"] = result
                    st.session_state["ev_report_payload"] = dict(payload)
                    if uploaded is not None:
                        st.session_state["ev_report_original_file"] = (uploaded.name, bytes(uploaded.getvalue()))
                    elif _sample:
                        st.session_state["ev_report_original_file"] = get_sample_file(st.session_state["ev_sample_name"])
                st.rerun()
            except Exception as exc:
                st.error(str(exc))

report = st.session_state.get("ev_report")
if report:
    _rep_payload = st.session_state.get("ev_report_payload") or payload
    if payload != _rep_payload:
        st.warning("Intake changed since the last run. The report and its sources below remain tied to the previous assessment. Run again to assess changes.")
    summary = report.get("executive_summary") or executive_summary(report)
    st.subheader("Executive Summary", anchor="ev-summary")
    with st.container(border=True, key="ev_panel_summary"):
        st.markdown(
            f'<div class="ev-case-name">{safe_text(_rep_payload.get("case_title") or "Untitled assessment")}</div>'
            f'<div class="ev-meta-line"><span>Assessment: {safe_text(report.get("assessment_date", "Not specified"))}</span>'
            f'<span>{safe_text(str(report.get("assessment_mode", "current")).title())}</span>'
            f'<span>{safe_text(report.get("model_used", ""))}</span></div>',
            unsafe_allow_html=True,
        )
        st.caption(f"Rebuttal requested by: {report.get('rebuttal_requested_by', 'Requester not confirmed')}")
        metrics = st.columns(4)
        for col, label, key in zip(metrics, ("Total delay", "Explained", "Needs review", "Unexplained / unverified"), ("total_delay_days", "explained_days", "needs_review_days", "unexplained_days")):
            val = summary.get(key)
            col.metric(label, "Unknown" if val is None else f"{max(0, val)} d")
        render_delay_bar(summary)
        c1, c2 = st.columns(2)
        c1.metric("Record conflict", summary["record_conflict"])
        c2.metric("Hearing conflict", summary["hearing_conflict"])
        if summary.get("key_findings"):
            st.markdown('<div class="ev-module-title">Key findings</div><ul class="ev-finding-list">' + "".join(
                f'<li>{safe_text(finding)}</li>' for finding in summary["key_findings"]) + '</ul>', unsafe_allow_html=True)
        st.caption("Classifications describe record support only. They are not an admission or exclusion ruling.")

    st.subheader("02 — Four-Factor Procedural Analysis", anchor="ev-factors")
    tt_info = report.get("timetable_conflict") or {}
    if tt_info.get("has_hearing_conflict"):
        st.warning(tt_info.get("summary") or "")

    db_info = report.get("delay_breakdown") or {}
    segments = db_info.get("segments") or []
    references = report.get("evidence_references") or {}
    if db_info.get("total_delay_days") is not None:
        cards = []
        for seg in segments:
            raw_status = str(seg.get("status", ""))
            source_ids = [r.get("id") for r in seg.get("evidence_references", []) if isinstance(r, dict) and r.get("id")]
            source_note = ", ".join(source_ids) or str(seg.get("evidence_ref") or "No matched excerpt")
            cards.append(
                f'<div class="ev-segment"><div class="ev-segment-head"><div>'
                f'<div class="ev-segment-title">{safe_text(seg.get("label", "Delay interval"))}</div>'
                f'<div class="ev-small">{safe_text(seg.get("start_date", ""))} → {safe_text(seg.get("end_date", ""))} · {safe_text(seg.get("days", 0))} days</div>'
                f'</div>{chip(raw_status)}</div>'
                f'<div class="ev-body">{safe_text(seg.get("assessment_note") or "")}</div>'
                f'<div class="ev-small">Source: {safe_text(source_note)} · <a href="#ev-evidence">Evidence library</a></div></div>'
            )
        st.markdown(
            '<div class="ev-card"><div class="ev-card-title">Delay breakdown &amp; record grounding</div>'
            + f'<div class="ev-small">Current late-filing interval: {safe_text(db_info.get("total_delay_days"))} days · Recorded prior extensions: {safe_text(db_info.get("prior_extensions_days", 0))} days</div>'
            + "".join(cards) + '</div>', unsafe_allow_html=True,
        )
        for label, flags in (("Narrative vs. record conflicts", report.get("narrative_vs_record_conflicts") or []), ("Duplicate evidence flags", report.get("duplicate_evidence_flags") or [])):
            if flags:
                st.markdown("**" + label + "**")
                for flag in flags:
                    st.warning(str(flag))
    if db_info.get("prior_extensions"):
        with st.expander("Prior extensions — separate from current delay", expanded=True):
            st.caption("Recorded changes ending at the operative deadline; verify the original orders and scope.")
            for ext in db_info["prior_extensions"]:
                st.write(f"{ext['order']} · {ext['from_date']} → {ext['to_date']} · {ext['days']} days")
                st.caption(ext["note"])
    st.caption("Explained means the record supports a causal explanation, not a finding of sufficient cause, unavoidable delay or admissibility.")

    pos = report.get("party_positions") or {}
    _rep_payload = st.session_state.get("ev_report_payload") or payload
    _sub_lbl = str(_rep_payload.get("submitting_party") or "").strip()
    _opp_lbl = str(_rep_payload.get("opposing_party") or "").strip()
    if not _opp_lbl and _sub_lbl:
        _sl = _sub_lbl.lower()
        _sc = re.sub(r"\s*\((?:claimant|respondent)\)\s*", "", _sl, flags=re.IGNORECASE).strip()
        _orole = "Respondent" if "claimant" in _sl else ("Claimant" if "respondent" in _sl else "")
        _ct_h = re.split(r"\s+[—–-]\s+", str(_rep_payload.get("case_title") or ""), maxsplit=1)[0]
        _vs = re.split(r"\s+(?:v\.?|vs\.?)\s+", _ct_h, maxsplit=1, flags=re.IGNORECASE)
        if len(_vs) == 2:
            if _sc and _sc in _vs[0].lower():
                _opp_lbl = f"{_vs[1].strip()} ({_orole})" if _orole and _orole.lower() not in _vs[1].lower() else _vs[1].strip()
            elif _sc and _sc in _vs[1].lower():
                _opp_lbl = f"{_vs[0].strip()} ({_orole})" if _orole and _orole.lower() not in _vs[0].lower() else _vs[0].strip()
        if not _opp_lbl:
            _opp_lbl = _orole
    _p1_title = f"Submitting Party: {safe_text(_sub_lbl)}" if _sub_lbl else "Submitting Party (Strongest Framing)"
    _p2_title = f"Opposing Party: {safe_text(_opp_lbl)}" if _opp_lbl else "Opposing Party (Strongest Framing)"
    p1, p2 = st.columns(2)
    p1.markdown(
        f"""
        <div class="ev-card">
            <div class="ev-card-title">{_p1_title}</div>
            <div class="ev-body">{safe_text(_pick_text(pos, "submitting_party_strongest_case"))}</div>
        </div>
        """,
        unsafe_allow_html=True,
    )
    p2.markdown(
        f"""
        <div class="ev-card">
            <div class="ev-card-title">{_p2_title}</div>
            <div class="ev-body">{safe_text(_pick_text(pos, "opposing_party_strongest_case"))}</div>
        </div>
        """,
        unsafe_allow_html=True,
    )

    ffb = report.get("four_factor_balance") or {}
    details = report.get("four_factor_details") or {}
    factor_specs = (
        ("1. Reason for Delay", "reason_for_delay", "late_reason_assessment"),
        ("2. Relevance & Materiality", "relevance_and_materiality", "relevance_of_evidence"),
        ("3. Prejudice & Right to Be Heard", "prejudice_and_right_to_be_heard", "right_to_be_heard", "procedural_fairness"),
        ("4. Procedural Efficiency", "procedural_efficiency", "efficiency"),
    )
    for heading, canonical, *aliases in factor_specs:
        detail = details.get(canonical) or {}
        matched = list(dict.fromkeys(i for i in detail.get("evidence_reference_ids", []) if i in references))
        with st.container(border=True, key=f"ev_panel_factor_{canonical}"):
            finding = _pick_text(ffb, canonical, *aliases, default=_pick_text(detail, "finding"))
            rating = str(detail.get("rating") or "").strip()
            rating_html = chip("needs_review" if rating in ("Needs Review", "Insufficient Information") else "", "Assessment: " + rating) if rating else ""
            risk_gap = str(detail.get("risk_gap") or "").strip()
            st.markdown(
                f'<div class="ev-factor-head"><div class="ev-card-title">{safe_text(heading)}</div>{rating_html}</div>'
                f'<div class="ev-body">{safe_text(finding)}</div>'
                + (f'<div class="ev-prompt-box"><strong>For tribunal review</strong><br>{safe_text(risk_gap)}</div>' if risk_gap else ""),
                unsafe_allow_html=True,
            )
            if matched:
                with st.expander(f"Supporting evidence · {len(matched)} matched excerpt" + ("s" if len(matched) != 1 else "")):
                    for ref_id in matched:
                        render_reference(_rep_payload, references[ref_id], context=450)
                    st.caption("Exact extracted text matches, not a finding of authenticity or evidentiary weight.")
            else:
                st.caption("No verified quotation; primary-record review required.")

    st.subheader("Evidence library", anchor="ev-evidence")
    st.caption("Select a reference to read the exact matched passage, then open the surrounding source context.")
    with st.container(border=True, key="ev_panel_source"):
        if references:
            def _source_option(rid):
                ref = references[rid]
                kind = "Supporting records" if ref.get("source") == "supporting_records" else "Full filing"
                snippet = " ".join(str(ref.get("quote") or "").split())
                return f"{kind} · {snippet[:78]}" + ("…" if len(snippet) > 78 else "") + f" · {rid}"
            chosen = st.selectbox("Evidence reference", list(references), format_func=_source_option,
                                  key=f"ev_source_choice_{st.session_state.get('ev_review_version', 0)}")
            if chosen in references:
                render_reference(_rep_payload, references[chosen], context=650)
            st.caption(f"{len(references)} matched source excerpts · matching verifies quotations against the extracted record, not authenticity.")
        else:
            st.caption("No verbatim source excerpts verified. Review primary materials manually.")
        if _rep_payload.get("source_document_text") or _rep_payload.get("supporting_records_text"):
            with st.expander("View full original extracted record"):
                st.text(_rep_payload.get("source_document_text") or _rep_payload.get("supporting_records_text") or "")
        _original = st.session_state.get("ev_report_original_file")
        if _original is not None:
            st.download_button("Download original uploaded file", _original[1], file_name=_original[0], key="ev_original_download")
        elif _rep_payload.get("source_document_text"):
            st.download_button("Download extracted record", _rep_payload["source_document_text"], file_name="evidence_record.txt", mime="text/plain", key="ev_original_download")

    st.subheader("Human Review", anchor="ev-human-review")
    if segments:
        st.caption("Review the classifications interval by interval. The original AI assessment stays intact. A changed classification requires a remark.")
        with st.expander("Open tribunal review" if not report.get("human_review") else "Edit tribunal review", expanded=False):
            rv = st.session_state.get("ev_review_version", 0)
            prior_review = report.get("human_review") or {}
            prior_decisions = {(d["start_date"], d["end_date"]): d for d in prior_review.get("decisions", [])}
            reviewer = st.text_input("Reviewer name / initials", value=prior_review.get("reviewer", ""), key=f"ev_reviewer_{rv}", placeholder="Enter the reviewer's initials or name")
            selections = []
            for i, seg in enumerate(segments):
                existing = prior_decisions.get((seg["start_date"], seg["end_date"]), {})
                with st.container(border=True, key=f"ev_panel_review_{rv}_{i}"):
                    st.markdown(
                        f'<div class="ev-review-head"><div class="ev-segment-head"><div><div class="ev-segment-title">{safe_text(seg.get("label") or "Delay interval")}</div>'
                        f'<div class="ev-small">{safe_text(seg["start_date"])} → {safe_text(seg["end_date"])} · {safe_text(seg["days"])} days</div></div>'
                        f'{chip(seg["status"], "AI: " + seg["status"].replace("_", " ").title())}</div></div>',
                        unsafe_allow_html=True,
                    )
                    classification = st.selectbox("Reviewed classification", STATUSES, index=STATUSES.index(existing.get("reviewed_status", seg["status"])), format_func=lambda x: x.replace("_", " ").title(), key=f"ev_review_{rv}_{i}")
                    remark = st.text_area("Review remarks", value=existing.get("remark", ""), key=f"ev_remark_{rv}_{i}", height=120, placeholder="Record your reason, missing evidence or points requiring confirmation.")
                    selections.append({"index": i, "status": classification, "remark": remark})
            if st.button("Save Human Review", key=f"ev_save_review_{rv}", type="primary", width="stretch"):
                try:
                    report = apply_human_review(report, selections, reviewer)
                    st.session_state["ev_report"] = report
                    st.success("Human review saved. Original AI assessment retained.")
                    st.rerun()
                except ValueError as exc:
                    st.error(str(exc))
    else:
        st.caption("No post-deadline intervals are available for classification review.")
    if report.get("human_review"):
        review = report["human_review"]
        with st.container(border=True, key="ev_panel_saved_review"):
            st.markdown("**Human-reviewed classifications (separate from AI baseline)**")
            st.caption(f"Reviewer: {review['reviewer']} · {review['reviewed_at']}")
            cols = st.columns(3)
            for col, status in zip(cols, STATUSES):
                col.metric(status.replace("_", " ").title(), f"{review['reviewed_totals'][status]} d")
            for d in review["decisions"]:
                st.write(f"{d['start_date']} → {d['end_date']}: {d['original_status'].replace('_', ' ').title()} → {d['reviewed_status'].replace('_', ' ').title()} — {d['remark']}")

    st.subheader("03 — Scenario Comparison", anchor="ev-scenarios")
    st.caption("Three procedural options, compared on the same dimensions. No option is ranked or recommended.")
    scenarios = (report.get("scenarios") or [])[:3]
    if scenarios:
        names = [safe_text(_pick_text(sc, "option_name", default="Procedural Option")) for sc in scenarios]
        parts = ['<div class="ev-comparison">']
        for name in names:
            parts.append(f'<div class="ev-compare-head">{name}</div>')
        field_specs = [
            ("Procedural measures", ("recommended_measures",)),
            ("Impact on fairness", ("fairness_impact",)),
            ("Impact on efficiency", ("efficiency_impact",)),
            ("Impact on party rights", ("party_rights_impact",)),
            ("Additional procedural steps", ("additional_procedural_steps", "procedural_steps_added")),
        ]
        for label, keys in field_specs:
            parts.append(f'<div class="ev-compare-row-label">{safe_text(label)}</div>')
            for name, sc in zip(names, scenarios):
                val = safe_text(_pick_text(sc, *keys))
                parts.append(f'<div class="ev-compare-cell"><span class="ev-mobile-option">{name}</span>{val}</div>')
        parts.append('<div class="ev-compare-row-label">Key risks</div>')
        for name, sc in zip(names, scenarios):
            risks = sc.get("key_risks") or []
            if isinstance(risks, str):
                risks = [risks] if risks.strip() else []
            risk_html = "<ul>" + "".join(f"<li>{safe_text(r)}</li>" for r in risks) + "</ul>" if risks else "No specific risks noted."
            parts.append(f'<div class="ev-compare-cell"><span class="ev-mobile-option">{name}</span>{risk_html}</div>')
        parts.append("</div>")
        st.markdown("".join(parts), unsafe_allow_html=True)

        st.markdown('<div class="ev-module-title">Legal basis by option</div>', unsafe_allow_html=True)
        for name, sc in zip(names, scenarios):
            mapping = sc.get("exact_authority_mapping") or {}
            anchors = sc.get("supporting_anchors") or []
            anchor_fallback = ", ".join(str(a).strip() for a in anchors if str(a).strip()) if isinstance(anchors, list) else str(anchors).strip()
            with st.expander(str(sc.get("option_name") or "Procedural Option")):
                st.markdown(
                    f'<div class="ev-auth-meta"><strong>Finding</strong><div class="ev-body">{safe_text(_pick_text(mapping, "legal_finding"))}</div></div>'
                    f'<div class="ev-auth-meta"><strong>Authority</strong><div class="ev-body">{safe_text(_pick_text(mapping, "supporting_authority", default=anchor_fallback or "Not specified."))}</div></div>'
                    f'<div class="ev-auth-meta"><strong>Explanation</strong><div class="ev-body">{safe_text(_pick_text(mapping, "ai_explanation"))}</div></div>'
                    f'<div class="ev-small">{safe_text(_pick_text(mapping, "verification_note", default=""))}</div>', unsafe_allow_html=True,
                )

    st.subheader("04 — Authority & Verification", anchor="ev-authorities")
    st.caption("Review the case-specific application and check the underlying primary authority.")
    for auth in report.get("authorities") or []:
        status = str(auth.get("verification_status") or "Needs Manual Check")
        is_manual = "manual" in status.lower() or "check" in status.lower()
        card_cls = "ev-auth-card"
        status_html = chip("manual" if is_manual else "verified", status)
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
                    {status_html}
                </div>
                <div class="ev-auth-meta"><strong>Provision:</strong> {safe_text(auth.get("relevant_provision", ""))}</div>
                <div class="ev-auth-meta"><strong>Applicability:</strong> {safe_text(auth.get("applicability_tier", ""))} · {safe_text(auth.get("binding_status", ""))}</div>
                <div class="ev-auth-meta"><strong>Application to case</strong><div class="ev-body">{safe_text(auth.get("application", ""))}</div></div>
                <div class="ev-auth-meta"><strong>Procedural consideration:</strong> {safe_text(auth.get("procedural_direction", ""))}</div>
                <details><summary>Read legal principle &amp; exact source excerpt</summary>
                    <div class="ev-auth-meta"><strong>Legal principle (summary):</strong> {safe_text(auth.get("legal_principle", ""))}</div>
                    <div class="ev-small">Source excerpt — {safe_text(auth.get("excerpt_locator", ""))}</div>
                    <div class="ev-authority-quote">“{safe_text(auth.get("authority_excerpt", ""))}”</div>
                </details>
                <div class="ev-small">Source verified: {safe_text(auth.get("source_verified_on", ""))} · source and provision, not a legal decision</div>
                {link_html}
            </div>
            """,
            unsafe_allow_html=True,
        )

    st.subheader("05 — Tribunal Assessment Report", anchor="ev-report")
    st.caption("Export the neutral assessment with supporting sources and any saved human review.")

    sections = report.get("report_sections") or {}
    section_titles = [
        ("1_case_background", "1. Case Background"),
        ("2_applicable_arbitration_rules", "2. Applicable Arbitration Rules"),
        ("3_four_factor_analysis", "3. Four-Factor Analysis"),
        ("4_relevant_case_authorities", "4. Relevant Legal Authorities"),
        ("5_comparison_of_procedural_options", "5. Comparison of Procedural Options"),
        ("6_possible_procedural_measures", "6. Possible Procedural Measures"),
        ("7_matters_requiring_human_consideration", "7. Matters Requiring Human Consideration"),
    ]
    export_payload = st.session_state.get("ev_report_payload") or payload
    md_bytes = _to_bytes(build_markdown_report(report, export_payload))
    json_bytes = _to_bytes(build_json_report(report, export_payload))

    pdf_bytes = None
    pdf_error = None
    try:
        pdf_bytes = _to_bytes(build_pdf_report(report, export_payload))
    except Exception as exc:
        pdf_error = str(exc)

    e1, e2, e3 = st.columns(3)
    e1.download_button(
        "Download Markdown Report",
        data=md_bytes,
        file_name="evilens_report.md",
        mime="text/markdown",
        key="ev_dl_md",
        width="stretch",
    )
    e2.download_button(
        "Download Machine-Readable JSON",
        data=json_bytes,
        file_name="evilens_report.json",
        mime="application/json",
        key="ev_dl_json",
        width="stretch",
    )
    if pdf_bytes is not None:
        e3.download_button(
            "Download PDF Report",
            data=pdf_bytes,
            file_name="evilens_report.pdf",
            mime="application/pdf",
            key="ev_dl_pdf",
            width="stretch",
        )
    else:
        e3.button("PDF Unavailable", disabled=True, width="stretch")
        st.error(f"PDF export failed: {pdf_error}")
    with st.expander("Matters requiring tribunal consideration", expanded=True):
        for idx, q in enumerate(report.get("tribunal_questions") or [], 1):
            st.markdown(f"{idx}. {q}")
    with st.expander("Preview Full 7-Section Assessment Report", expanded=False):
        for key, label in section_titles:
            st.markdown(f'<div class="ev-module-title">{safe_text(label)}</div>', unsafe_allow_html=True)
            st.write(sections.get(key) or "Not provided in this report.")

st.caption(NEUTRAL_DISCLAIMER)