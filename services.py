import json
import os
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

# Backward-compatible alias for legacy imports
EVIDENCE_AUTHORITIES = VERIFIED_AUTHORITIES


def _build_source_lookup() -> dict[str, str]:
    lookup: dict[str, str] = {}
    for item in VERIFIED_AUTHORITIES:
        authority_lower = item["authority"].lower()
        lookup[authority_lower] = item["source"]
        if "iba" in authority_lower:
            lookup["iba"] = item["source"]
        if "uncitral" in authority_lower:
            lookup["uncitral"] = item["source"]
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
    return current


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


def _normalize_report(data: dict, model_name: str, payload: dict | None = None) -> dict:
    payload = payload or {}
    submitting_party = payload.get("submitting_party") or "Submitting party"
    late_reason = payload.get("late_reason") or "late submission explanation on record"
    opposing_objection = payload.get("opposing_objection") or "procedural objection on record"

    # 1. Fallback framing for both parties to avoid blank cards
    positions = data.get("party_positions")
    if not isinstance(positions, dict):
        positions = {}
    if not str(positions.get("submitting_party_strongest_case") or "").strip():
        positions["submitting_party_strongest_case"] = (
            f"{submitting_party} seeks admission based on its stated context "
            f"({late_reason}) and argues the material merits warrant consideration."
        )
    if not str(positions.get("opposing_party_strongest_case") or "").strip():
        positions["opposing_party_strongest_case"] = (
            f"Opposing party resists late admission on grounds including: "
            f"{opposing_objection}."
        )
    data["party_positions"] = positions

    # 2. Fallback for four-factor balance fields
    ffb = data.get("four_factor_balance")
    if not isinstance(ffb, dict):
        ffb = {}
    for key in (
        "procedural_fairness",
        "efficiency",
        "relevance_of_evidence",
        "right_to_be_heard",
        "late_reason_assessment",
    ):
        if not str(ffb.get(key) or "").strip():
            ffb[key] = "Requires tribunal evaluation based on the record."
    data["four_factor_balance"] = ffb

    # 3. Fallback for scenario comparison cards
    scenarios = data.get("scenarios")
    if not isinstance(scenarios, list) or not scenarios:
        data["scenarios"] = [
            {
                "option_name": "Option A: Exclude Evidence",
                "fairness_impact": "Protects existing timetable; limits late record.",
                "efficiency_impact": "Minimal disruption.",
                "procedural_steps_added": "Issue procedural order.",
                "key_risks": ["Potential challenge or completeness review."],
                "supporting_anchors": ["IBA Rules (2020) Art. 9"],
            },
            {
                "option_name": "Option B: Admit with Rebuttal Window",
                "fairness_impact": "Allows response; may affect schedule.",
                "efficiency_impact": "Moderate to high schedule impact.",
                "procedural_steps_added": "Grant rebuttal deadline and adjust calendar.",
                "key_risks": ["Delay and added costs."],
                "supporting_anchors": ["UNCITRAL Art. 17(1)"],
            },
            {
                "option_name": "Option C: Conditional / Limited Admission",
                "fairness_impact": "Targeted mitigation if scope is defined.",
                "efficiency_impact": "Depends on clarity of conditions.",
                "procedural_steps_added": "Define scope and cost reservation.",
                "key_risks": ["Scope disputes."],
                "supporting_anchors": ["IBA Rules (2020) Art. 9", "UNCITRAL Art. 17(1)"],
            },
        ]

    # 4. Deduplicate and backfill tribunal questions without duplicating tailored items
    questions = data.get("tribunal_questions") or []
    merged_questions = [str(q).strip() for q in questions if str(q).strip()]
    if len(merged_questions) < 5:
        for base_q in REQUIRED_TRIBUNAL_QUESTIONS:
            if base_q not in merged_questions:
                merged_questions.append(base_q)
    data["tribunal_questions"] = merged_questions[:6]

    # 5. Restore verified authority URLs and enforce NYC enforcement-stage status
    source_lookup = _build_source_lookup()
    authorities = data.get("authorities") or [dict(x) for x in VERIFIED_AUTHORITIES]
    normalized_auth = []
    for auth in authorities:
        item = dict(auth)
        item["source"] = _restore_source_url(item, source_lookup)
        combined_text = f"{item.get('authority', '')} {item.get('relevant_provision', '')}".lower()
        if "nyc" in combined_text or "v(1)(b)" in combined_text:
            status = str(item.get("verification_status") or "").lower()
            if "enforcement" not in status and "manual" not in status:
                item["verification_status"] = "Needs Manual Check (Enforcement-stage reference)"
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

    client = genai.Client(api_key=key)
    prompt = build_assessment_prompt(payload, VERIFIED_AUTHORITIES)

    last_err = None
    for model_name in ("gemini-3.5-flash-lite", "gemini-3.5-flash"):
        try:
            resp = _generate_with_retry(client, model_name, prompt)
            raw_text = (resp.text or "").strip()
            if not raw_text:
                raise ValueError("Empty response from model.")
            data = json.loads(raw_text)
            if not isinstance(data, dict):
                raise ValueError("Model output was not a JSON object.")
            return _normalize_report(data, model_name, payload=payload)
        except Exception as exc:
            last_err = exc

    raise RuntimeError(f"Assessment failed across primary and fallback models: {last_err}")