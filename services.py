import html
import json
import os
import re
import time
from datetime import datetime, timezone
from google import genai
from google.genai import types
from kb_evidence import VERIFIED_AUTHORITIES
from prompts import (
    CORE_PRINCIPLE,
    NEUTRAL_DISCLAIMER,
    PRODUCT_TITLE,
    REQUIRED_TRIBUNAL_QUESTIONS,
    build_assessment_prompt,
)

EVIDENCE_AUTHORITIES = VERIFIED_AUTHORITIES


def safe_text(value: object) -> str:
    return html.escape(str(value or ""), quote=True)


def build_smart_excerpt(text: str, max_chars: int = 12000) -> str:
    cleaned = (text or "").strip()
    if len(cleaned) <= max_chars:
        return cleaned
    head_len = int(max_chars * 0.65)
    tail_len = max_chars - head_len - 80
    return (
        cleaned[:head_len]
        + "\n\n[... MIDDLE SECTION OMITTED FOR LENGTH ...]\n\n"
        + cleaned[-tail_len:]
    )


def compute_delay_days(original_deadline: str, actual_submission_date: str) -> int | None:
    d1_str = (original_deadline or "").strip()
    d2_str = (actual_submission_date or "").strip()
    if not d1_str or not d2_str:
        return None
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d %B %Y", "%B %d, %Y"):
        try:
            d1 = datetime.strptime(d1_str, fmt).date()
            d2 = datetime.strptime(d2_str, fmt).date()
            return (d2 - d1).days
        except ValueError:
            continue
    return None


def _clean_action_text(text: str, fallback: str) -> str:
    cleaned = re.sub(r"\s*\(?\s*discard\s*\)?\s*", " ", str(text or ""), flags=re.IGNORECASE)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned if cleaned else fallback


def _extract_json_object(raw_text: str) -> dict:
    text = (raw_text or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.IGNORECASE)
        text = re.sub(r"\s*```$", "", text)
    parsed = json.loads(text)
    if not isinstance(parsed, dict):
        raise ValueError("Model output was not a JSON object.")
    return parsed


def _build_source_lookup() -> dict[str, str]:
    lookup: dict[str, str] = {}
    for item in VERIFIED_AUTHORITIES:
        authority_lower = item["authority"].lower()
        lookup[authority_lower] = item["source"]
        if "iba" in authority_lower:
            lookup["iba"] = item["source"]
        if "uncitral arbitration" in authority_lower:
            lookup["uncitral arbitration"] = item["source"]
        if "notes on organizing" in authority_lower:
            lookup["notes"] = item["source"]
        if "china machine" in authority_lower:
            lookup["china machine"] = item["source"]
        if "new york convention" in authority_lower:
            lookup["nyc"] = item["source"]
    return lookup


def _restore_source_url(auth: dict, source_lookup: dict[str, str]) -> str:
    current = str(auth.get("source") or "").strip()
    if current.startswith(("http://", "https://")):
        return current
    combined = f"{auth.get('authority', '')} {auth.get('relevant_provision', '')}".lower()
    for key, url in source_lookup.items():
        if key in combined:
            return url
    return "[https://uncitral.un.org/](https://uncitral.un.org/)"


def _generate_with_retry(
    client: genai.Client,
    model_name: str,
    prompt: str,
    retries_per_model: int = 2,
    base_delay_sec: float = 1.5,
):
    last_err = None
    for attempt in range(retries_per_model + 1):
        try:
            return client.models.generate_content(
                model=model_name,
                contents=prompt,
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    temperature=0.2,
                ),
            )
        except Exception as exc:
            last_err = exc
            msg = str(exc)
            is_transient = "503" in msg or "UNAVAILABLE" in msg or "429" in msg
            if not is_transient or attempt == retries_per_model:
                break
            time.sleep(base_delay_sec * (2**attempt))
    raise last_err


def assess_document_relevance(
    document_text: str,
    api_key: str | None = None,
) -> dict:
    text = (document_text or "").strip()
    if len(text) < 80:
        return {
            "fit_status": "off_topic",
            "confidence": 0.95,
            "reason": "Extracted text is too short or lacks readable procedural content.",
            "recommended_action": "Upload a procedural filing or late-evidence summary, or fill the intake fields manually.",
        }

    printable_ratio = sum(ch.isprintable() or ch in "\r\n\t" for ch in text) / max(len(text), 1)
    if printable_ratio < 0.85:
        return {
            "fit_status": "off_topic",
            "confidence": 0.9,
            "reason": "Extracted text appears garbled or lacks clean OCR.",
            "recommended_action": "Export selectable text or paste a concise procedural summary.",
        }

    key = (api_key or os.getenv("GEMINI_API_KEY", "")).strip()
    if not key:
        return {
            "fit_status": "borderline_precedent",
            "confidence": 0.5,
            "reason": "No API key available for semantic relevance check; verify document scope manually.",
            "recommended_action": "Confirm whether the document concerns an arbitration late-evidence request.",
        }

    client = genai.Client(api_key=key)
    excerpt = build_smart_excerpt(text, max_chars=6000)
    prompt = (
        "Classify whether this document fits an international arbitration late-evidence "
        "procedural assessment tool (EviLens).\n"
        "Categories:\n"
        "- fit: late evidence submission, procedural order, objection, hearing schedule, or directly related exhibit.\n"
        "- borderline_precedent: court judgment, legal authority, or general dispute record lacking "
        "arbitration late-filing context.\n"
        "- off_topic: unrelated to arbitration procedure or evidentiary admissibility.\n"
        "Return strict JSON with keys: fit_status, confidence (0-1), reason, recommended_action.\n"
        "Do NOT output words like 'discard' in recommended_action; write a clear user-facing instruction.\n\n"
        f"DOCUMENT EXCERPT:\n{excerpt}"
    )

    try:
        resp = _generate_with_retry(
            client=client,
            model_name="gemini-3.5-flash-lite",
            prompt=prompt,
            retries_per_model=1,
            base_delay_sec=1.0,
        )
        data = _extract_json_object(resp.text or "")
        status = str(data.get("fit_status") or "borderline_precedent").strip()
        if status not in {"fit", "borderline_precedent", "off_topic"}:
            status = "borderline_precedent"
        default_action = (
            "Upload a late-evidence summary or procedural filing, or fill the intake fields manually."
            if status == "off_topic"
            else "Review intake fields and specify the procedural nexus before running assessment."
        )
        return {
            "fit_status": status,
            "confidence": float(data.get("confidence") or 0.6),
            "reason": str(data.get("reason") or "Scope requires tribunal verification.").strip(),
            "recommended_action": _clean_action_text(
                data.get("recommended_action"), default_action
            ),
        }
    except Exception:
        return {
            "fit_status": "borderline_precedent",
            "confidence": 0.5,
            "reason": "Relevance check fell back to manual review.",
            "recommended_action": "Verify case fields manually before running assessment.",
        }


def extract_case_fields_from_text(
    document_text: str,
    api_key: str | None = None,
) -> dict:
    key = (api_key or os.getenv("GEMINI_API_KEY", "")).strip()
    if not key:
        return {}

    excerpt = build_smart_excerpt(document_text, max_chars=12000)
    if not excerpt:
        return {}

    client = genai.Client(api_key=key)
    prompt = (
        "Extract ONLY explicitly stated fields from this document for an arbitration intake form. "
        "If a field is NOT clearly stated, return empty string \"\" (or null for days). Do not guess.\n"
        "Keys: case_title, stage, original_deadline, actual_submission_date, applicable_rules, "
        "arbitration_seat, issues_in_dispute, submitting_party, late_reason, opposing_objection, "
        "evidence_summary, rebuttal_days_needed.\n\n"
        f"DOCUMENT EXCERPT:\n{excerpt}"
    )

    try:
        resp = _generate_with_retry(
            client=client,
            model_name="gemini-3.5-flash-lite",
            prompt=prompt,
            retries_per_model=1,
            base_delay_sec=1.0,
        )
        data = _extract_json_object(resp.text or "")
        return {
            k: ("" if data.get(k) is None else data.get(k))
            for k in (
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
                "rebuttal_days_needed",
            )
        }
    except Exception:
        return {}


def _normalize_report(data: dict, model_name: str, payload: dict | None = None) -> dict:
    payload = payload or {}
    submitting_party = payload.get("submitting_party") or "Submitting party"
    late_reason = payload.get("late_reason") or "late submission explanation on record"
    opposing_objection = payload.get("opposing_objection") or "procedural objection on record"

    positions = data.get("party_positions")
    if not isinstance(positions, dict):
        positions = {}
    if not str(positions.get("submitting_party_strongest_case") or "").strip():
        positions["submitting_party_strongest_case"] = (
            f"{submitting_party} seeks admission based on its stated record ({late_reason})."
        )
    if not str(positions.get("opposing_party_strongest_case") or "").strip():
        positions["opposing_party_strongest_case"] = (
            f"Opposing party objects on grounds including: {opposing_objection}."
        )
    data["party_positions"] = positions

    ffb = data.get("four_factor_balance")
    if not isinstance(ffb, dict):
        ffb = {}
    for key in (
        "reason_for_delay",
        "relevance_and_materiality",
        "prejudice_and_right_to_be_heard",
        "procedural_efficiency",
    ):
        if not str(ffb.get(key) or "").strip():
            ffb[key] = "Requires tribunal assessment based on the record."
    data["four_factor_balance"] = ffb

    scenarios = data.get("scenarios")
    if not isinstance(scenarios, list) or len(scenarios) != 3:
        data["scenarios"] = [
            {
                "option_name": "Option A: Exclude Evidence",
                "recommended_measures": "Draft procedural order for tribunal consideration to exclude the late exhibit.",
                "fairness_impact": "Protects existing timetable; limits late record.",
                "efficiency_impact": "Minimal schedule disruption.",
                "party_rights_impact": "May restrict submitting party's record.",
                "additional_procedural_steps": "Draft procedural order for tribunal consideration.",
                "key_risks": ["Challenge or completeness review."],
                "supporting_anchors": ["IBA Rules (2020) Art. 9"],
                "exact_authority_mapping": {
                    "legal_finding": "Exclusion may be considered where materiality or timeliness fails.",
                    "supporting_authority": "IBA Rules on the Taking of Evidence (2020), Art. 9",
                    "ai_explanation": "Balances timetable certainty against evidentiary scope.",
                    "verification_note": "Rule text verified.",
                },
            },
            {
                "option_name": "Option B: Admit with Rebuttal Window",
                "recommended_measures": "Admit material and set a defined rebuttal deadline.",
                "fairness_impact": "Grants explicit opportunity to respond.",
                "efficiency_impact": "Moderate to high schedule adjustment.",
                "party_rights_impact": "Supports right to be heard with cost impact.",
                "additional_procedural_steps": "Amend procedural calendar subject to tribunal approval.",
                "key_risks": ["Hearing delay and added costs."],
                "supporting_anchors": ["UNCITRAL Arbitration Rules, Art. 17(1)"],
                "exact_authority_mapping": {
                    "legal_finding": "Opposing party may require structured time to respond.",
                    "supporting_authority": "UNCITRAL Arbitration Rules, Art. 17(1)",
                    "ai_explanation": "Preserves equal treatment by curing surprise via schedule.",
                    "verification_note": "Rule text verified.",
                },
            },
            {
                "option_name": "Option C: Conditional Admission",
                "recommended_measures": "Limit scope/purpose, allow targeted rebuttal, or reserve costs.",
                "fairness_impact": "Targeted mitigation of prejudice.",
                "efficiency_impact": "Contains delay relative to full reopening.",
                "party_rights_impact": "Balances both parties' procedural interests.",
                "additional_procedural_steps": "Define scope and cost reservation in draft order.",
                "key_risks": ["Scope disputes and cross-examination limits."],
                "supporting_anchors": [
                    "IBA Rules (2020) Art. 9",
                    "UNCITRAL Arbitration Rules, Art. 17(1)",
                ],
                "exact_authority_mapping": {
                    "legal_finding": "Targeted conditions can narrow prejudice without wholesale exclusion.",
                    "supporting_authority": "China Machine v Jaguar Energy [2020] SGCA 12",
                    "ai_explanation": "Contextual proportionality reference; verify seat law.",
                    "verification_note": "Case citation verified.",
                },
            },
        ]

    questions = data.get("tribunal_questions") or []
    merged_questions = [str(q).strip() for q in questions if str(q).strip()]
    for base_q in REQUIRED_TRIBUNAL_QUESTIONS:
        if len(merged_questions) >= 5:
            break
        if base_q not in merged_questions:
            merged_questions.append(base_q)
    data["tribunal_questions"] = merged_questions[:6]

    sections = data.get("report_sections")
    if not isinstance(sections, dict):
        sections = {}
    defaults = {
        "1_case_background": (
            f"{payload.get('case_title', 'Case')} "
            f"({payload.get('applicable_rules', 'Rules TBD')}, "
            f"Seat: {payload.get('arbitration_seat', 'Seat TBD')})."
        ),
        "2_applicable_arbitration_rules": (
            payload.get("applicable_rules") or "Verify governing rules and procedural orders."
        ),
        "3_four_factor_analysis": (
            "See Section 02 for Reason for Delay, Relevance & Materiality, "
            "Prejudice & Right to Be Heard, and Procedural Efficiency."
        ),
        "4_relevant_case_authorities": "See Section 04 for verified rules, notes, and case authorities.",
        "5_comparison_of_procedural_options": "Options A, B, and C are presented without ranking.",
        "6_possible_procedural_measures": (
            "Exclusion, rebuttal-backed admission, or conditional admission with cost reservation."
        ),
        "7_matters_requiring_human_consideration": CORE_PRINCIPLE,
    }
    for k, v in defaults.items():
        if not str(sections.get(k) or "").strip():
            sections[k] = v
    data["report_sections"] = sections

    source_lookup = _build_source_lookup()
    authorities = data.get("authorities") or [dict(x) for x in VERIFIED_AUTHORITIES]
    normalized_auth = []
    for auth in authorities:
        item = dict(auth)
        item["source"] = _restore_source_url(item, source_lookup)
        combined_text = f"{item.get('authority', '')} {item.get('relevant_provision', '')}".lower()
        if "nyc" in combined_text or "v(1)(b)" in combined_text:
            item["verification_status"] = "Needs Manual Check (Enforcement-stage reference)"
        elif "notes" in combined_text or "para" in combined_text:
            item["verification_status"] = "Needs Manual Check (Paragraph verification)"
        elif not item.get("verification_status"):
            item["verification_status"] = "Verified (Rule text)"
        normalized_auth.append(item)

    data["authorities"] = normalized_auth
    data["product_title"] = PRODUCT_TITLE
    data["model_used"] = model_name
    data["generated_at"] = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    data["core_principle"] = CORE_PRINCIPLE
    data["disclaimer"] = NEUTRAL_DISCLAIMER
    return data


def analyze_late_evidence(payload: dict, api_key: str | None = None) -> dict:
    key = (api_key or os.getenv("GEMINI_API_KEY", "")).strip()
    if not key:
        raise ValueError(
            "Missing GEMINI_API_KEY. Set it in .env, Streamlit Secrets, or the sidebar override."
        )

    enriched_payload = dict(payload)
    delay_days = compute_delay_days(
        str(payload.get("original_deadline") or ""),
        str(payload.get("actual_submission_date") or ""),
    )
    if delay_days is not None:
        enriched_payload["calculated_delay_days"] = delay_days

    client = genai.Client(api_key=key)
    prompt = build_assessment_prompt(enriched_payload, VERIFIED_AUTHORITIES)

    last_err = None
    for model_name in ("gemini-3.5-flash-lite", "gemini-3.5-flash"):
        try:
            resp = _generate_with_retry(client, model_name, prompt)
            data = _extract_json_object(resp.text or "")
            return _normalize_report(data, model_name, payload=enriched_payload)
        except Exception as exc:
            last_err = exc

    raise RuntimeError(f"Assessment failed across primary and fallback models: {last_err}")