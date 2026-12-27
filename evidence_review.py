"""Evidence traceability, presentation summaries and non-destructive tribunal review."""
from __future__ import annotations

import copy
import hashlib
import re
from datetime import date, datetime, timezone
from html import escape

STATUSES = ("explained", "needs_review", "unexplained")
HEARING_LABELS = {
    "unknown": "Insufficient Information",
    "fits": "No Conflict Identified",
    "tight": "Tight Timetable — No Review Buffer",
    "conflict": "Conflict",
    "post_hearing": "Conflict — Filing After Scheduled Hearing",
    "elapsed": "Past Hearing — Updated Timetable Required",
}


def match_quote(source: str, quote: object) -> tuple[int, int] | None:
    """Locate a verbatim excerpt allowing whitespace differences only, never fuzzy matching."""
    if not isinstance(quote, str) or len(quote.strip()) < 12 or len(quote) > 1500:
        return None
    tokens = quote.strip().split()
    m = re.search(r"\s+".join(re.escape(t) for t in tokens), source)
    return (m.start(), m.end()) if m else None


def source_reference(payload: dict, quote: object, supporting_only: bool = False) -> dict | None:
    full = str(payload.get("source_document_text") or payload.get("document_text") or "")
    supp = str(payload.get("supporting_records_text") or "")
    # Prefer the supporting section. Full document references may be narrative only.
    for kind, source in (("supporting_records", supp), ("full_document", full)):
        if supporting_only and kind != "supporting_records":
            continue
        span = match_quote(source, quote)
        if not span:
            continue
        start, end = span
        excerpt = source[start:end]
        ref_id = "EV-" + hashlib.sha256(f"{kind}:{start}:{excerpt}".encode()).hexdigest()[:12]
        return {
            "id": ref_id, "source": kind,
            "filename": str(payload.get("source_filename") or "Submitted record"),
            "start": start, "end": end,
            "quote": excerpt,
        }
    return None


def highlighted_source(payload: dict, ref: dict, context: int = 450) -> str:
    source = str(payload.get("supporting_records_text") or "") if ref["source"] == "supporting_records" else str(payload.get("source_document_text") or payload.get("document_text") or "")
    start, end = ref["start"], ref["end"]
    if source[start:end] != ref["quote"]:
        return "Source unavailable or changed."
    left, right = max(0, start-context), min(len(source), end+context)
    return ("… " if left else "") + escape(source[left:start]) + "<mark>" + escape(source[start:end]) + "</mark>" + escape(source[end:right]) + (" …" if right < len(source) else "")


def executive_summary(report: dict) -> dict:
    db = report.get("delay_breakdown") or {}
    tt = report.get("timetable_conflict") or {}
    total = db.get("total_delay_days")
    conflicts = report.get("narrative_vs_record_conflicts") or []
    supporting = report.get("supporting_record_available", False)
    unverified_conflicts = (report.get("grounding_audit") or {}).get("conflict_warnings") or []
    findings = []
    if total is None:
        findings.append("Delay cannot be calculated without both filing dates.")
    elif total <= 0:
        findings.append("No post-deadline delay to classify.")
    else:
        findings.append(f"{db.get('explained_days', 0)} days documented; {db.get('needs_review_days', 0)} days need review; {db.get('unexplained_days', 0)} days unexplained/unverified.")
    if db.get("prior_extensions_days", 0):
        findings.append(f"{db['prior_extensions_days']} calendar days of recorded prior extensions; separate from the current late-filing interval.")
    if db.get("dropped_ungrounded_extensions", 0):
        findings.append("Some proposed or ambiguous historical extensions were not counted; verify original orders and dates.")
    if any(seg.get("duration_basis") == "documented_dependency" for seg in db.get("segments", [])):
        findings.append("Explained includes a documented delivery dependency; necessity, diligence and evidentiary weight remain for tribunal review.")
    findings.append(tt.get("summary") or "Hearing timetable cannot be assessed.")
    if conflicts:
        findings.append(f"{len(conflicts)} potential narrative/record conflict(s) flagged for verification.")
    elif unverified_conflicts:
        findings.append("Potential conflict allegations lack matched source quotations; human verification is required.")
    elif not supporting:
        findings.append("No separate supporting record available for a conflict comparison.")
    else:
        findings.append("No direct narrative/record contradiction flagged; this is not a finding that none exists.")
    return {
        "total_delay_days": total,
        "explained_days": db.get("explained_days") if total is not None else None,
        "needs_review_days": db.get("needs_review_days") if total is not None else None,
        "unexplained_days": db.get("unexplained_days") if total is not None else None,
        "record_conflict": (f"{len(conflicts)} flagged" if conflicts else ("Needs Review" if unverified_conflicts else ("None flagged" if supporting else "Insufficient Information"))),
        "hearing_conflict": HEARING_LABELS.get(tt.get("status"), "Insufficient Information"),
        "key_findings": findings,
    }


def apply_human_review(report: dict, overrides: list[dict], reviewer: str) -> dict:
    """Preserve original AI classifications and narration; record separate reviewed classifications."""
    if not reviewer.strip():
        raise ValueError("Reviewer name or initials are required.")
    copied = copy.deepcopy(report)
    segments = copied.get("delay_breakdown", {}).get("segments", [])
    totals = {status: 0 for status in STATUSES}
    decisions = []
    by_index = {}
    for item in overrides:
        idx = item.get("index")
        if isinstance(idx, bool) or not isinstance(idx, int) or not 0 <= idx < len(segments) or idx in by_index:
            raise ValueError("Invalid or duplicate segment in human review.")
        status = item.get("status")
        remark = str(item.get("remark") or "").strip()
        if status not in STATUSES:
            raise ValueError("Invalid review classification.")
        if status != segments[idx]["status"] and not remark:
            raise ValueError("A remark is required for every changed classification.")
        by_index[idx] = (status, remark)
    for idx, seg in enumerate(segments):
        status, remark = by_index.get(idx, (seg["status"], ""))
        totals[status] += seg["days"]
        if status != seg["status"] or remark:
            decisions.append({"start_date": seg["start_date"], "end_date": seg["end_date"], "days": seg["days"], "original_status": seg["status"], "reviewed_status": status, "remark": remark or "No classification change."})
    new_review = {
        "reviewer": reviewer.strip(), "reviewed_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "decisions": decisions, "reviewed_totals": totals,
        "note": "Human review of classifications only. AI analysis and scenario text remain the original assessment; no admission/exclusion ruling is made.",
    }
    prior = copied.get("human_review")
    if prior:
        new_review["previous_reviews"] = [*prior.get("previous_reviews", []), {k: v for k, v in prior.items() if k != "previous_reviews"}]
    copied["human_review"] = new_review
    return copied
