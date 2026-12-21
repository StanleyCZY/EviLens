import json


def build_markdown_report(report: dict, payload: dict) -> str:
    sections = report.get("report_sections") or {}
    lines = [
        f"# {report.get('product_title', 'EviLens')} — Tribunal Assessment Report",
        "",
        f"> {report.get('core_principle', '')}",
        "",
        f"- **Generated:** {report.get('generated_at', '')}",
        f"- **Model:** {report.get('model_used', '')}",
        f"- **Case Title:** {payload.get('case_title', '')}",
        f"- **Deadline / Actual Submission:** {payload.get('original_deadline', 'N/A')} / {payload.get('actual_submission_date', 'N/A')}",
        f"- **Rules / Seat:** {payload.get('applicable_rules', 'N/A')} / {payload.get('arbitration_seat', 'N/A')}",
        "",
        "## 1. Case Background",
        sections.get("1_case_background", ""),
        "",
        "## 2. Applicable Arbitration Rules",
        sections.get("2_applicable_arbitration_rules", ""),
        "",
        "## 3. Four-Factor Analysis",
        sections.get("3_four_factor_analysis", ""),
        "",
        "## 4. Relevant Case Authorities",
        sections.get("4_relevant_case_authorities", ""),
        "",
        "## 5. Comparison of Procedural Options",
        sections.get("5_comparison_of_procedural_options", ""),
        "",
        "## 6. Possible Procedural Measures",
        sections.get("6_possible_procedural_measures", ""),
        "",
        "## 7. Matters Requiring Human Consideration",
        sections.get("7_matters_requiring_human_consideration", ""),
        "",
        "## Tribunal Questions",
    ]
    for idx, q in enumerate(report.get("tribunal_questions") or [], 1):
        lines.append(f"{idx}. {q}")
    return "\n".join(lines)


def build_json_report(report: dict, payload: dict) -> str:
    return json.dumps({"input": payload, "report": report}, indent=2, ensure_ascii=False)