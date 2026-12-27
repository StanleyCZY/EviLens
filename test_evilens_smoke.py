import os
import pytest
from dotenv import load_dotenv

from exporters import to_json_report, to_markdown_report
from services import _normalize_report, analyze_late_evidence

load_dotenv()

SAMPLE_PAYLOAD = {
    "case_title": "Company A v. Company B — Late Technical Annex",
    "stage": "7 days before merits hearing",
    "submitting_party": "Company A (Claimant)",
    "late_reason": "Internal engineering handover delay; no prior explanation given.",
    "opposing_objection": "Submitted too late, no good cause, insufficient time to respond.",
    "evidence_summary": "Email chain and site log purporting to show earlier defect notification.",
    "rebuttal_days_needed": 10,
}


def test_offline_normalization_and_export():
    raw_model_output = {
        "four_factor_balance": {
            "procedural_fairness": "Balanced test needed.",
            "efficiency": "Schedule impact moderate.",
            "relevance_of_evidence": "Potentially material.",
            "right_to_be_heard": "Rebuttal window relevant.",
            "late_reason_assessment": "Unexplained handover delay.",
        },
        "scenarios": [
            {
                "option_name": "Option A: Exclude Evidence",
                "fairness_impact": "Protects timetable.",
                "efficiency_impact": "High.",
                "procedural_steps_added": "None.",
                "key_risks": ["Challenge risk"],
                "supporting_anchors": ["IBA Rules (2020) Art. 9"],
            }
        ],
        "authorities": [
            {
                "authority": "New York Convention (1958)",
                "relevant_provision": "Article V(1)(b)",
                "legal_principle": "Post-award safeguard.",
                "application": "Enforcement risk only.",
                "verification_status": "Verified (Rule text)",
                "source": "New York Convention (1958)",
            }
        ],
        "tribunal_questions": [],
    }

    normalized = _normalize_report(raw_model_output, "gemini-3.5-flash-lite", SAMPLE_PAYLOAD)

    assert "Not provided" not in normalized["party_positions"]["submitting_party_strongest_case"]
    assert "Not provided" not in normalized["party_positions"]["opposing_party_strongest_case"]
    assert len(normalized["tribunal_questions"]) >= 5
    assert normalized["authorities"][0]["source"].startswith("https://")
    nyc = next(a for a in normalized["authorities"] if "New York Convention" in a["authority"])
    assert "enforcement" in nyc["verification_status"].lower() or "manual" in nyc["verification_status"].lower()

    md = to_markdown_report(SAMPLE_PAYLOAD, normalized)
    js = to_json_report(SAMPLE_PAYLOAD, normalized)
    assert "Executive Summary" in md
    assert "Questions for Tribunal Deliberation" in md
    assert '"party_positions"' in js
    print("[PASS] Offline normalization & export checks passed.")


def test_live_api_if_configured():
    if not os.getenv("GEMINI_API_KEY"):
        pytest.skip("GEMINI_API_KEY not configured; live API smoke test not run.")
    report = analyze_late_evidence(SAMPLE_PAYLOAD)
    assert report["party_positions"]["submitting_party_strongest_case"]
    assert report["party_positions"]["opposing_party_strongest_case"]
    assert len(report["scenarios"]) == 3
    assert len(report["tribunal_questions"]) >= 5
    print(f"[PASS] Live API smoke test passed using model: {report['model_used']}")


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))