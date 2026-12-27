"""Load the three demonstration filings supplied by the EviLens project author.

The source DOCX bytes are retained unchanged. Fixtures are conservative offline
illustrations, not Gemini responses or findings of the tribunal.
"""
from pathlib import Path
import re

SAMPLE_DIR = Path(__file__).resolve().parent / "sample_documents"
SAMPLE_CASES = {
    "Engineering Report": "EviLens_2027_01_Engineering.docx",
    "Payment Receipts": "EviLens_2027_02_Receipts.docx",
    "Translation Report": "EviLens_2027_03_Translation.docx",
}


def get_sample_file(name):
    filename = SAMPLE_CASES[name]
    return filename, (SAMPLE_DIR / filename).read_bytes()


def _required_match(pattern, text, label):
    match = re.search(pattern, text, re.M | re.I)
    if not match:
        raise ValueError(f"Sample document missing expected field: {label}")
    return match.group(1).strip()


def _field(text, label):
    return _required_match(r"^" + re.escape(label) + r"\s+([^\n]+)$", text, label)


def _section(text, heading, next_heading):
    return _required_match(
        r"^" + re.escape(heading) + r"[ \t]*\n([\s\S]*?)^" + re.escape(next_heading) + r"[ \t]*$",
        text, heading,
    )


def _date(text, label):
    return _required_match(r"^" + re.escape(label) + r"[ \t]+(\d{4}-\d{2}-\d{2})\b", text, label)


def _segment(start, end, status, label, quote, note):
    return {
        "start_date": start,
        "end_date": end,
        "status": status,
        "label": label,
        "evidence_quotes": [quote] if quote else [],
        "duration_basis": "endpoints_only" if status == "needs_review" else "unsupported",
        "duration_quote": "",
        "assessment_note": note,
    }


def _prepared_fixture(name, p):
    start = p["original_deadline"]
    end = p["actual_submission_date"]
    if name == "Engineering Report":
        segments = [
            _segment(start, "2027-03-29", "needs_review", "Laboratory interruption and completion milestones",
                     "Our compression testing machine failed its calibration check today. We have suspended testing. The nearest alternative facility has no opening before April.",
                     "Equipment failure and follow-up are documented, but the record does not establish the precise duration through report completion."),
            _segment("2027-03-29", end, "needs_review", "Report completion to filing",
                     "The tribunal received the report and sample register at 10.15 am. Both parties received copies.",
                     "The stated sample-identifier checks are not independently dated across this interval."),
        ]
    elif name == "Payment Receipts":
        segments = [
            _segment(start, end, "unexplained", "Receipts available before operative deadline",
                     "All five PDF files were available to the claims team from that date. No outage was recorded.",
                     "The records show receipt availability and retrieval before the operative deadline. No cause of the subsequent delay is documented."),
        ]
    else:
        segments = [
            _segment(start, "2027-03-10", "explained", "Translation delivery dependency",
                     "I confirm receipt of the 100 pages today. I will deliver the complete certified English translation by 10 March.",
                     "The completed deliverable and receipt corroborate the waiting period, not the necessity of every day of work."),
            _segment("2027-03-10", end, "unexplained", "Completed translation to filing",
                     "We confirm receipt and have opened both files successfully.",
                     "Counsel confirmed receipt on 10 March. No subsequent cause of the 21-day filing interval is documented."),
        ]
    # Include the additional exact source excerpts that clarify milestones.
    if name == "Engineering Report":
        segments[0]["evidence_quotes"].extend([
            "Amelia Tan requested a revised completion date on 23 February and asked about transferring the samples on 9 March. The laboratory confirmed that it had booked the first available replacement machine.",
            "Samples B1, B2 and B3 measured 22, 24 and 23 MPa respectively.",
        ])
    elif name == "Payment Receipts":
        segments[0]["evidence_quotes"].append("09.24   Finance to Counsel — All five files are attached.")
    else:
        segments[0]["duration_basis"] = "documented_dependency"
        segments[0]["dependency_evidence"] = {
            "requirement_quote": "We needed a complete English translation of all 100 pages before we could submit them to the tribunal.",
            "acceptance_quote": "We accept that translation was necessary.",
            "assignment_quote": "20 Feb 2027   /   Translator Mei Chen’s confirmation\nI confirm receipt of the 100 pages today. I will deliver the complete certified English translation by 10 March.",
            "delivery_quote": "10 Mar 2027   /   Delivery email, 9.05 am\nAttached are the final certified translation of Annexes A–D and the terminology list. All 100 pages are included. No further work is pending on my side.",
            "receipt_quote": "10 Mar 2027   /   Reply from counsel, 11.20 am\nWe confirm receipt and have opened both files successfully.",
        }
        segments[0]["evidence_quotes"].extend([
            "Attached are the final certified translation of Annexes A–D and the terminology list. All 100 pages are included. No further work is pending on my side.",
            "We confirm receipt and have opened both files successfully.",
        ])
        segments[1]["evidence_quotes"].append(
            "The tribunal received Annexes A–D and the translation certificate. The submitted translation bears the translator’s issue date of 10 March 2027."
        )
    result = {"delay_breakdown": {"segments": segments}}
    if name == "Payment Receipts":
        result["narrative_vs_record_conflicts"] = [{
            "claim_quote": "We needed additional time to locate and organise five receipts for remedial work.",
            "record_quote": "09.24   Finance to Counsel — All five files are attached.",
            "finding": "Counsel first requested the receipts on 28 February and finance attached them the same morning, before the operative deadline. The claimed need for further retrieval time calls for clarification.",
        }]
        result["duplicate_evidence_flags"] = ["Bank statement B-12 records the same five payees, amounts and payment references; determine the receipts' incremental evidentiary value."]
    return result


def get_sample(name):
    # Reuse the same document extraction route used by the regular file uploader.
    from services import extract_text_from_bytes, extract_supporting_records_section
    filename, data = get_sample_file(name)
    text = extract_text_from_bytes(data, filename)
    lines = [s.strip() for s in text.splitlines() if s.strip()]
    if len(lines) < 2:
        raise ValueError(f"Unreadable sample: {filename}")
    start = _date(text, "Deadline for this filing")
    end = _date(text, "Actual submission date")
    p = {
        "case_title": f"{lines[1]} — {lines[0]}",
        "stage": _field(text, "Stage"),
        "submitting_party": _field(text, "Submitting party"),
        "applicable_rules": _field(text, "Applicable rules"),
        "arbitration_seat": _field(text, "Seat"),
        "original_deadline": start,
        "actual_submission_date": end,
        "rebuttal_days_needed": int(_required_match(r"^Rebuttal days requested[ \t]+(\d+)\b", text, "Rebuttal days requested")),
        # Neither a confirmed hearing date nor the requester is explicitly identified.
        "hearing_date": "",
        "rebuttal_requested_by": "",
        "issues_in_dispute": _section(text, "Issues in dispute", "Why was it submitted late?"),
        "late_reason": _section(text, "Why was it submitted late?", "Opposing party’s objection"),
        "opposing_objection": _section(text, "Opposing party’s objection", "Evidence summary and relevance"),
        "evidence_summary": _section(text, "Evidence summary and relevance", "Supporting records"),
        "source_filename": filename,
        "source_document_text": text,
        "supporting_records_text": extract_supporting_records_section(text),
        # These source cases are dated March 2027. Simulation uses filing day.
        "assessment_mode": "simulation",
        "assessment_date": end,
    }
    if not p["supporting_records_text"]:
        raise ValueError(f"Sample supporting records missing: {filename}")
    return p, _prepared_fixture(name, p)
