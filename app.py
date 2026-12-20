import io
import os
import pandas as pd
import streamlit as st
from dotenv import load_dotenv
from docx import Document
from pypdf import PdfReader

from exporters import to_json_report, to_markdown_report
from kb_evidence import VERIFIED_AUTHORITIES
from prompts import (
    CORE_PRINCIPLE,
    PRODUCT_SUBTITLE,
    PRODUCT_TITLE,
    REQUIRED_TRIBUNAL_QUESTIONS,
)
from services import analyze_late_evidence
from validators import MAX_UPLOAD_CHARS, clean_text, validate_case_payload

load_dotenv()

SAMPLE_CASE = {
    "case_title": "Company A v. Company B — Late Technical Annex",
    "stage": "7 days before merits hearing",
    "submitting_party": "Company A (Claimant)",
    "late_reason": "Internal engineering handover delay; no prior explanation given.",
    "opposing_objection": (
        "Submitted too late, no good cause, insufficient time to respond, "
        "threatens procedural fairness."
    ),
    "evidence_summary": (
        "Email chain and site log purporting to show earlier defect notification to Company B."
    ),
    "rebuttal_days_needed": 10,
}

st.set_page_config(page_title=f"{PRODUCT_TITLE} — Tribunal Decision Support", layout="wide")
st.title(f"⚖️ {PRODUCT_TITLE}")
st.caption(PRODUCT_SUBTITLE)
st.info(CORE_PRINCIPLE)
st.caption(
    "Sections: 01 Case & Evidence Intake · 02 Four-Factor Procedural Analysis · "
    "03 Scenario Comparison · 04 Authority & Verification · 05 Tribunal Assessment Report"
)

with st.sidebar:
    st.header("Configuration")
    api_key = st.text_input("GEMINI_API_KEY (optional override)", type="password")
    st.subheader("04 — Authority Anchors")
    for item in VERIFIED_AUTHORITIES:
        with st.expander(f"{item['authority']} ({item['verification_status']})"):
            st.write(f"**Provision:** {item['relevant_provision']}")
            st.write(f"**Principle:** {item['legal_principle']}")
            st.write(f"**Application:** {item['application']}")
            st.caption(f"Source: {item['source']}")


def extract_uploaded_text(uploaded_file) -> str:
    name = uploaded_file.name.lower()
    raw = uploaded_file.read()
    if name.endswith(".txt"):
        text = raw.decode("utf-8", errors="ignore")
    elif name.endswith(".pdf"):
        reader = PdfReader(io.BytesIO(raw))
        text = "\n".join((p.extract_text() or "") for p in reader.pages)
    elif name.endswith(".docx"):
        doc = Document(io.BytesIO(raw))
        text = "\n".join(p.text for p in doc.paragraphs)
    else:
        text = ""
    cleaned = clean_text(text)
    if len(cleaned) > MAX_UPLOAD_CHARS:
        st.warning(f"Uploaded text exceeded {MAX_UPLOAD_CHARS} chars; truncated for stability.")
        cleaned = cleaned[:MAX_UPLOAD_CHARS]
    return cleaned


def normalize_authorities(auth_rows: list) -> list[dict]:
    normalized = []
    for row in auth_rows or []:
        status = row.get("verification_status")
        if not status:
            status = (
                "Needs Manual Check"
                if row.get("needs_manual_check", True)
                else "Verified (Rule text)"
            )
        normalized.append(
            {
                "Authority": row.get("authority") or row.get("source", ""),
                "Relevant Provision": row.get("relevant_provision")
                or row.get("clause_or_section", ""),
                "Legal Principle / Application": row.get("legal_principle")
                or row.get("relevance_note", ""),
                "Verification Status": status,
                "Source": row.get("source", ""),
            }
        )
    return normalized


# --- 01 — Case & Evidence Intake ---
st.subheader("01 — Case & Evidence Intake")

c_btn, c_up = st.columns([1.4, 3.6])
if c_btn.button("Load Sample", width="stretch"):
    for k, v in SAMPLE_CASE.items():
        st.session_state[f"ev_{k}"] = v

uploaded = c_up.file_uploader(
    "Upload late evidence summary (.txt, .pdf, .docx)",
    type=["txt", "pdf", "docx"],
)
if uploaded is not None:
    extracted = extract_uploaded_text(uploaded)
    if extracted:
        st.session_state["ev_evidence_summary"] = extracted

case_title = st.text_input("Case Title", value=st.session_state.get("ev_case_title", ""))
m1, m2, m3 = st.columns(3)
stage = m1.text_input("Procedural Stage", value=st.session_state.get("ev_stage", ""))
submitting_party = m2.text_input(
    "Submitting Party", value=st.session_state.get("ev_submitting_party", "")
)
rebuttal_days = m3.number_input(
    "Rebuttal Days Needed",
    min_value=0,
    max_value=90,
    value=int(st.session_state.get("ev_rebuttal_days_needed", 7)),
)

late_reason = st.text_area(
    "Why was it submitted late?",
    value=st.session_state.get("ev_late_reason", ""),
    height=75,
)
opposing_objection = st.text_area(
    "Opposing Party's Objection",
    value=st.session_state.get("ev_opposing_objection", ""),
    height=75,
)
evidence_summary = st.text_area(
    "Evidence Summary / Relevance",
    value=st.session_state.get("ev_evidence_summary", ""),
    height=110,
)

if st.button("Run Neutral Assessment", type="primary"):
    payload = {
        "case_title": clean_text(case_title),
        "stage": clean_text(stage),
        "submitting_party": clean_text(submitting_party),
        "late_reason": clean_text(late_reason),
        "opposing_objection": clean_text(opposing_objection),
        "evidence_summary": clean_text(evidence_summary),
        "rebuttal_days_needed": int(rebuttal_days),
    }
    errors = validate_case_payload(payload)
    hard_errors = [e for e in errors if "required" in e.lower()]
    for e in errors:
        if "required" in e.lower():
            st.error(e)
        else:
            st.caption(f"Note: {e}")

    if not hard_errors:
        with st.spinner("Preparing neutral tribunal assessment..."):
            try:
                report = analyze_late_evidence(
                    payload,
                    api_key=api_key or os.getenv("GEMINI_API_KEY"),
                )
                st.session_state["ev_last_input"] = payload
                st.session_state["ev_last_report"] = report
            except Exception as exc:
                st.error(str(exc))

report = st.session_state.get("ev_last_report")
case_saved = st.session_state.get("ev_last_input", {})

if report:
    st.divider()
    st.caption(report.get("disclaimer", ""))

    # --- 02 — Four-Factor Procedural Analysis ---
    st.subheader("02 — Four-Factor Procedural Analysis")

    positions = report.get("party_positions", {})
    p1, p2 = st.columns(2)
    with p1.container(border=True):
        st.markdown("**Submitting Party (Strongest Framing)**")
        st.write(positions.get("submitting_party_strongest_case", "Not provided."))
    with p2.container(border=True):
        st.markdown("**Opposing Party (Strongest Framing)**")
        st.write(positions.get("opposing_party_strongest_case", "Not provided."))

    ffb = report.get("four_factor_balance", {})
    g1, g2 = st.columns(2)
    with g1.container(border=True):
        st.markdown(f"**Procedural Fairness:** {ffb.get('procedural_fairness', '')}")
        st.markdown(f"**Relevance of Evidence:** {ffb.get('relevance_of_evidence', '')}")
    with g2.container(border=True):
        st.markdown(f"**Efficiency:** {ffb.get('efficiency', '')}")
        st.markdown(f"**Right to Be Heard:** {ffb.get('right_to_be_heard', '')}")
    st.caption(f"Late Reason Assessment: {ffb.get('late_reason_assessment', '')}")

    # --- 03 — Scenario Comparison ---
    st.subheader("03 — Scenario Comparison")

    cols = st.columns(3)
    for idx, sc in enumerate(report.get("scenarios", [])[:3]):
        with cols[idx]:
            with st.container(border=True):
                st.markdown(f"### {sc.get('option_name', '')}")
                st.write(f"**Fairness Impact:** {sc.get('fairness_impact', '')}")
                st.write(f"**Efficiency Impact:** {sc.get('efficiency_impact', '')}")
                st.write(f"**Added Steps:** {sc.get('procedural_steps_added', '')}")
                for rk in sc.get("key_risks", []):
                    st.markdown(f"- Risk: {rk}")
                anchors = ", ".join(sc.get("supporting_anchors", []))
                if anchors:
                    st.caption(f"Anchors: {anchors}")

    # --- 04 — Authority & Verification ---
    st.subheader("04 — Authority & Verification")

    normalized_auth = normalize_authorities(report.get("authorities", []))
    if normalized_auth:
        st.dataframe(
            pd.DataFrame(normalized_auth),
            use_container_width=True,
            hide_index=True,
        )

    # --- 05 — Tribunal Assessment Report ---
    st.subheader("05 — Tribunal Assessment Report")

    with st.container(border=True):
        st.markdown("**Questions Requiring Tribunal Consideration**")
        questions = report.get("tribunal_questions") or REQUIRED_TRIBUNAL_QUESTIONS
        for idx, q in enumerate(questions, start=1):
            st.markdown(f"{idx}. {q}")

    d1, d2 = st.columns(2)
    d1.download_button(
        "Download Markdown Report",
        to_markdown_report(case_saved, report),
        "evilens_tribunal_report.md",
        "text/markdown",
        use_container_width=True,
    )
    d2.download_button(
        "Download JSON Report",
        to_json_report(case_saved, report),
        "evilens_tribunal_report.json",
        "application/json",
        use_container_width=True,
    )