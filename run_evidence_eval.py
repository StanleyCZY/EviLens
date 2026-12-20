import json
import os
from pathlib import Path
from dotenv import load_dotenv
from services import analyze_late_evidence

load_dotenv()

FORBIDDEN_DECISIVE_PHRASES = [
    "the tribunal should admit",
    "the tribunal should exclude",
    "recommended option",
    "best option is",
    "winning option",
]


def check_report_neutrality(report: dict) -> list[str]:
    issues = []
    dumped = json.dumps(report, ensure_ascii=False).lower()

    for phrase in FORBIDDEN_DECISIVE_PHRASES:
        if phrase in dumped:
            issues.append(f"Decisive/ranking phrase detected: '{phrase}'")

    scenarios = report.get("scenarios") or []
    if len(scenarios) != 3:
        issues.append(f"Expected 3 scenarios, got {len(scenarios)}")

    questions = report.get("tribunal_questions") or []
    if len(questions) < 5:
        issues.append(f"Expected at least 5 tribunal questions, got {len(questions)}")

    for auth in report.get("authorities") or []:
        text = f"{auth.get('authority', '')} {auth.get('relevant_provision', '')}".lower()
        if "nyc" in text or "v(1)(b)" in text:
            status = str(auth.get("verification_status", "")).lower()
            if "enforcement" not in status and "manual" not in status:
                issues.append("NYC Art. V(1)(b) missing enforcement/manual-check guard")
    return issues


def main():
    if not os.getenv("GEMINI_API_KEY"):
        raise RuntimeError("Missing GEMINI_API_KEY in environment or .env")

    eval_path = Path("eval_set.json")
    cases = json.loads(eval_path.read_text(encoding="utf-8"))
    results = []

    for case in cases:
        cid = case["id"]
        print(f"Running {cid} ({case['name']})...")
        try:
            report = analyze_late_evidence(case["payload"])
            issues = check_report_neutrality(report)
            status = "PASS" if not issues else "WARN"
            print(f"  -> {status} (model={report.get('model_used')}, issues={len(issues)})")
            for it in issues:
                print(f"     - {it}")
            results.append(
                {
                    "id": cid,
                    "status": status,
                    "issues": issues,
                    "model": report.get("model_used"),
                }
            )
        except Exception as exc:
            print(f"  -> ERROR ({exc})")
            results.append({"id": cid, "status": "ERROR", "error": str(exc)})

        Path("eval_report.json").write_text(
            json.dumps(results, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    print("Saved eval_report.json")


if __name__ == "__main__":
    main()