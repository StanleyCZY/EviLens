import json


def to_markdown_report(case_input: dict, report: dict) -> str:
    positions = report.get("party_positions", {})
    ffb = report.get("four_factor_balance", {})

    lines = [
        "# EviLens — Tribunal Procedural Assessment Report",
        f"- **Generated:** {report.get('generated_at', '')}",
        f"- **Model:** {report.get('model_used', '')}",
        f"- **Scope:** Sole Arbitrator / Tribunal Decision Support (Non-Binding)",
        f"> {report.get('disclaimer', '')}",
        "",
        "## 01 — Case & Evidence Intake",
        f"- **Case:** {case_input.get('case_title', '')}",
        f"- **Procedural Stage:** {case_input.get('stage', '')}",
        f"- **Submitting Party:** {case_input.get('submitting_party', '')}",
        f"- **Rebuttal Days Needed:** {case_input.get('rebuttal_days_needed', 0)}",
        f"- **Late Reason:** {case_input.get('late_reason', '')}",
        f"- **Opposing Objection:** {case_input.get('opposing_objection', '')}",
        f"- **Evidence Summary:** {case_input.get('evidence_summary', '')}",
        "",
        "### Neutral Framing of Party Positions",
        f"- **Submitting Party (Strongest Case):** {positions.get('submitting_party_strongest_case', '')}",
        f"- **Opposing Party (Strongest Case):** {positions.get('opposing_party_strongest_case', '')}",
        "",
        "## 02 — Four-Factor Procedural Analysis",
        f"- **Procedural Fairness:** {ffb.get('procedural_fairness', '')}",
        f"- **Efficiency:** {ffb.get('efficiency', '')}",
        f"- **Relevance of Evidence:** {ffb.get('relevance_of_evidence', '')}",
        f"- **Right to Be Heard:** {ffb.get('right_to_be_heard', '')}",
        f"- **Late Reason Assessment:** {ffb.get('late_reason_assessment', '')}",
        "",
        "## 03 — Scenario Comparison",
    ]

    for sc in report.get("scenarios", []):
        anchors = ", ".join(sc.get("supporting_anchors", []))
        lines.extend([
            f"### {sc.get('option_name', '')}",
            f"- **Fairness Impact:** {sc.get('fairness_impact', '')}",
            f"- **Efficiency Impact:** {sc.get('efficiency_impact', '')}",
            f"- **Added Steps:** {sc.get('procedural_steps_added', '')}",
            "- **Key Risks:** " + ("; ".join(sc.get("key_risks", [])) or "None noted"),
            f"- **Supporting Anchors:** {anchors or 'See authority table'}",
            "",
        ])

    lines.append("## 04 — Authority & Verification")
    for auth in report.get("authorities", []):
        lines.append(
            f"- **{auth.get('authority', '')}** | {auth.get('relevant_provision', '')} | "
            f"Status: *{auth.get('verification_status', '')}* | Source: {auth.get('source', '')}"
        )
        lines.append(f"  - Principle: {auth.get('legal_principle', '')}")
        lines.append(f"  - Application: {auth.get('application', '')}")

    lines.extend(["", "## 05 — Questions Requiring Tribunal Consideration"])
    for idx, q in enumerate(report.get("tribunal_questions", []), start=1):
        lines.append(f"{idx}. {q}")

    return "\n".join(lines)


def to_json_report(case_input: dict, report: dict) -> str:
    return json.dumps(
        {"case_input": case_input, "report": report},
        ensure_ascii=False,
        indent=2,
    )