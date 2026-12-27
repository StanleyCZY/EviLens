import json

PRODUCT_TITLE = "EviLens"
PRODUCT_SUBTITLE = (
    "AI-Powered Procedural Decision Support for Evidence Admission in International Arbitration"
)
CORE_PRINCIPLE = (
    "EviLens is not an AI Arbitrator. "
    "It is an AI Procedural Decision-Support Assistant for Arbitral Tribunals."
)
NEUTRAL_DISCLAIMER = (
    f"{CORE_PRINCIPLE} This report provides neutral procedural analysis only for a Sole Arbitrator "
    "(or as a reference draft prior to multi-member deliberation) and does NOT make rulings, "
    "rank options, or substitute for arbitral deliberation."
)

REQUIRED_TRIBUNAL_QUESTIONS = [
    "Why was the evidence unavailable before the applicable deadline?",
    "Was the late submission caused by circumstances beyond the submitting party's reasonable control?",
    "Would admitting the evidence materially prejudice the opposing party?",
    "Could the prejudice be remedied through additional response time?",
    "Would exclusion disproportionately affect the tribunal's ability to assess material facts?",
]


def build_assessment_prompt(payload: dict, authorities: list) -> str:
    authorities_json = json.dumps(authorities, ensure_ascii=False, indent=2)
    payload_json = json.dumps(payload, ensure_ascii=False, indent=2)
    questions_json = json.dumps(REQUIRED_TRIBUNAL_QUESTIONS, ensure_ascii=False)

    return f"""
You are {PRODUCT_TITLE}, an AI procedural decision-support assistant for international arbitration tribunals.
Core principle: {CORE_PRINCIPLE}

Strict neutrality & anti-hallucination rules:
1. Do NOT decide whether to admit or exclude the evidence, and do NOT declare a "recommended" or "winning" option.
2. Do NOT assume the submitting party is at fault solely because the evidence is late.
3. Do NOT assume the objecting party suffers unfair prejudice automatically.
4. Do NOT treat high probative value alone as a reason to admit, or lateness alone as a reason to exclude.
5. First articulate the strongest neutral framing of BOTH sides' positions before the four-factor balance.
6. Keep New York Convention Article V(1)(b) strictly framed as a downstream recognition/enforcement risk, never as a direct evidentiary exclusion power.
7. Do NOT fabricate case citations or docket numbers. Only reference authorities grounded in the provided list; mark any external/case point as needing manual verification.
8. Label any hypothetical procedural deadlines not explicitly stated in the case record (e.g., 48-hour cure window, 7-day reply if unrequested) as "(illustrative)", use neutral "schedule impact" phrasing rather than loaded "disruption" wording, and do not repeat baseline tribunal questions near-verbatim.

Reference Authorities:
{authorities_json}

Baseline Tribunal Questions (incorporate and tailor to the record):
{questions_json}

Case & Late Evidence Input:
{payload_json}

Return ONLY valid JSON with this exact schema:
{{
  "party_positions": {{
    "submitting_party_strongest_case": "...",
    "opposing_party_strongest_case": "..."
  }},
  "four_factor_balance": {{
    "procedural_fairness": "...",
    "efficiency": "...",
    "relevance_of_evidence": "...",
    "right_to_be_heard": "...",
    "late_reason_assessment": "..."
  }},
  "scenarios": [
    {{
      "option_name": "Option A: Exclude Evidence",
      "fairness_impact": "...",
      "efficiency_impact": "...",
      "procedural_steps_added": "...",
      "key_risks": ["..."],
      "supporting_anchors": ["IBA Rules (2020) Art. 9"]
    }},
    {{
      "option_name": "Option B: Admit with Rebuttal Window",
      "fairness_impact": "...",
      "efficiency_impact": "...",
      "procedural_steps_added": "...",
      "key_risks": ["..."],
      "supporting_anchors": ["UNCITRAL Art. 17(1)"]
    }},
    {{
      "option_name": "Option C: Conditional / Limited Admission",
      "fairness_impact": "...",
      "efficiency_impact": "...",
      "procedural_steps_added": "...",
      "key_risks": ["..."],
      "supporting_anchors": ["IBA Rules (2020) Art. 9", "UNCITRAL Art. 17(1)"]
    }}
  ],
  "authorities": [
    {{
      "authority": "...",
      "relevant_provision": "...",
      "legal_principle": "...",
      "application": "...",
      "verification_status": "Verified (Rule text) or Needs Manual Check",
      "source": "https://..."
    }}
  ],
  "tribunal_questions": [
    "..."
  ]
}}
""".strip()