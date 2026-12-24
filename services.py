import html
import io
import json
import os
import re
import time
from datetime import date, datetime, timedelta, timezone

from google import genai
from google.genai import types

from kb_evidence import KB_VERSION, VERIFIED_AUTHORITIES, get_authority_applicability
from prompts import (
    CORE_PRINCIPLE,
    NEUTRAL_DISCLAIMER,
    PRODUCT_TITLE,
    REQUIRED_TRIBUNAL_QUESTIONS,
    build_assessment_prompt,  # kept for backward compatibility
)

EVIDENCE_AUTHORITIES = VERIFIED_AUTHORITIES

# Current active Gemini API models (Dec 2026) — gemini-3.5-flash is deprecated
FAST_MODELS = ("gemini-3.5-flash-lite", "gemini-3.6-flash")
DEEP_ANALYSIS_MODELS = ("gemini-3.6-flash", "gemini-3.5-flash-lite")

_SUPPORTING_MARKERS = (
    "supporting records",
    "supporting evidence",
    "supporting documents",
    "procedural orders",
    "exhibits",
    "chronology",
    "annex",
    "appendix",
)

_BLANK_TOKENS = {"", "n/a", "na", "none", "null", "tbd", "-", "—", "--"}

_MONTH_DATE_RE = re.compile(
    r"\b(\d{1,2})\s+(Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|"
    r"Jul(?:y)?|Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)"
    r"\s+(\d{4})\b",
    flags=re.IGNORECASE,
)
_US_MONTH_DATE_RE = re.compile(
    r"\b(Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|"
    r"Jul(?:y)?|Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)"
    r"\s+(\d{1,2}),?\s+(\d{4})\b",
    flags=re.IGNORECASE,
)
_ISO_DATE_RE = re.compile(r"\b(\d{4}-\d{2}-\d{2})\b")
_SLASH_DATE_RE = re.compile(r"\b(\d{1,2}/\d{1,2}/\d{4})\b")


def safe_text(value: object) -> str:
    return html.escape(str(value or ""), quote=True)


def _is_blank(value: object) -> bool:
    if value is None:
        return True
    if isinstance(value, (list, tuple, dict, set)):
        return len(value) == 0
    return str(value).strip().lower() in _BLANK_TOKENS


def _clean_text(value: object, fallback: str = "") -> str:
    if _is_blank(value):
        return fallback
    return re.sub(r"\s+", " ", str(value)).strip()


def _parse_positive_int(value: object, default: int = 7) -> int:
    if isinstance(value, bool):
        return default
    if isinstance(value, (int, float)):
        return max(0, int(value))
    m = re.search(r"\d+", str(value or ""))
    return int(m.group(0)) if m else default


def _extract_docx_text_full(raw_bytes: bytes) -> str:
    """Extract .docx paragraphs AND tables in exact document order."""
    from docx import Document
    from docx.oxml.ns import qn
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    doc = Document(io.BytesIO(raw_bytes))
    blocks: list[str] = []

    def _emit_table(tbl: Table) -> None:
        for row in tbl.rows:
            cells = [re.sub(r"\s+", " ", c.text).strip() for c in row.cells]
            deduped: list[str] = []
            for cell in cells:
                if cell and (not deduped or cell != deduped[-1]):
                    deduped.append(cell)
            if deduped:
                blocks.append(" | ".join(deduped))

    for child in doc.element.body.iterchildren():
        if child.tag == qn("w:p"):
            para = Paragraph(child, doc)
            text = para.text.strip()
            if text:
                blocks.append(text)
        elif child.tag == qn("w:tbl"):
            _emit_table(Table(child, doc))

    extra: list[str] = []
    for section in doc.sections:
        for part in (section.header, section.footer):
            if part:
                for p in part.paragraphs:
                    t = p.text.strip()
                    if t and t not in extra:
                        extra.append(t)
    if extra:
        blocks.append("[HEADER/FOOTER NOTES]\n" + "\n".join(extra))

    return "\n".join(blocks).strip()


def _extract_pdf_text_full(raw_bytes: bytes) -> str:
    """Extract PDF text cleanly with pypdf (fallback to pdfplumber if installed)."""
    try:
        from pypdf import PdfReader

        reader = PdfReader(io.BytesIO(raw_bytes))
        pages = [(p.extract_text() or "").strip() for p in reader.pages]
        joined = "\n\n".join(t for t in pages if t)
        if joined:
            return joined
    except Exception:
        pass
    try:
        import pdfplumber

        with pdfplumber.open(io.BytesIO(raw_bytes)) as pdf:
            pages = []
            for page in pdf.pages:
                t = (page.extract_text() or "").strip()
                if t:
                    pages.append(t)
                for tbl in (page.extract_tables() or []):
                    for row in tbl:
                        vals = [re.sub(r"\s+", " ", str(c or "")).strip() for c in row]
                        vals = [v for v in vals if v]
                        if vals:
                            pages.append(" | ".join(vals))
            return "\n\n".join(pages).strip()
    except Exception:
        pass
    return ""


def extract_text_from_bytes(raw_bytes: bytes, filename: str = "") -> str:
    """Unified file parser for .txt, .docx (paragraphs + tables + headers/footers), and .pdf."""
    ext = os.path.splitext((filename or "").lower())[1]
    if ext == ".docx":
        return _extract_docx_text_full(raw_bytes)
    if ext == ".pdf":
        return _extract_pdf_text_full(raw_bytes)
    for enc in ("utf-8-sig", "utf-8", "cp1252", "latin-1"):
        try:
            return raw_bytes.decode(enc).strip()
        except UnicodeDecodeError:
            continue
    return raw_bytes.decode("utf-8", errors="replace").strip()


def extract_supporting_records_section(text: str) -> str:
    """Locate and return the trailing Supporting records / Exhibits section verbatim."""
    raw = (text or "").strip()
    if not raw:
        return ""
    lowered = raw.lower()
    best_idx = -1
    for marker in _SUPPORTING_MARKERS:
        m = re.search(rf"(?:^|\n)\s*{re.escape(marker)}\b", lowered)
        if m and (best_idx == -1 or m.start() < best_idx):
            best_idx = m.start()
    if best_idx != -1:
        return raw[best_idx:].strip()
    return ""


def build_smart_excerpt(text: str, max_chars: int = 18000) -> str:
    """Keep full document when <= max_chars; otherwise preserve head + FULL supporting records tail."""
    cleaned = (text or "").strip()
    if len(cleaned) <= max_chars:
        return cleaned

    supporting = extract_supporting_records_section(cleaned)
    if supporting and len(supporting) <= int(max_chars * 0.60):
        sep = "\n\n[... MIDDLE SECTION OMITTED — FULL SUPPORTING RECORDS PRESERVED BELOW ...]\n\n"
        head_budget = max_chars - len(supporting) - len(sep)
        if head_budget > 500:
            return cleaned[:head_budget].rstrip() + sep + supporting

    head_len = int(max_chars * 0.50)
    tail_len = max_chars - head_len - 80
    return (
        cleaned[:head_len].rstrip()
        + "\n\n[... MIDDLE SECTION OMITTED FOR LENGTH ...]\n\n"
        + cleaned[-tail_len:].lstrip()
    )


def parse_flex_date(value: object) -> date | None:
    """Parse dates even when wrapped in annotations like '2027-03-01 (operative deadline)'."""
    s = str(value or "").strip()
    if not s:
        return None

    m = _ISO_DATE_RE.search(s)
    if m:
        try:
            return datetime.strptime(m.group(1), "%Y-%m-%d").date()
        except ValueError:
            pass

    m = _MONTH_DATE_RE.search(s)
    if m:
        candidate = f"{m.group(1)} {m.group(2)} {m.group(3)}"
        for fmt in ("%d %B %Y", "%d %b %Y"):
            try:
                return datetime.strptime(candidate, fmt).date()
            except ValueError:
                continue

    m = _US_MONTH_DATE_RE.search(s)
    if m:
        candidate = f"{m.group(1)} {m.group(2)} {m.group(3)}"
        for fmt in ("%B %d %Y", "%b %d %Y"):
            try:
                return datetime.strptime(candidate, fmt).date()
            except ValueError:
                continue

    m = _SLASH_DATE_RE.search(s)
    if m:
        for fmt in ("%d/%m/%Y", "%m/%d/%Y"):
            try:
                return datetime.strptime(m.group(1), fmt).date()
            except ValueError:
                continue

    return None


def compute_delay_days(original_deadline: str, actual_submission_date: str) -> int | None:
    d1 = parse_flex_date(original_deadline)
    d2 = parse_flex_date(actual_submission_date)
    if d1 is None or d2 is None:
        return None
    return (d2 - d1).days


def compute_delay_breakdown(
    original_deadline: str,
    actual_submission_date: str,
    segments: list[dict] | None = None,
    prior_extensions: list[dict] | None = None,
    early_extension_sought: bool | None = None,
) -> dict:
    """Deterministically reconcile delay segments so explained + needs_review + unexplained == total."""
    d_orig = parse_flex_date(original_deadline)
    d_actual = parse_flex_date(actual_submission_date)

    norm_ext: list[dict] = []
    ext_total = 0
    for ext in (prior_extensions or []):
        if not isinstance(ext, dict):
            continue
        fd = parse_flex_date(ext.get("from_date"))
        td = parse_flex_date(ext.get("to_date"))
        if fd and td and td > fd:
            days = (td - fd).days
            ext_total += days
            norm_ext.append({
                "order": _clean_text(ext.get("order"), "Prior procedural order"),
                "from_date": fd.isoformat(),
                "to_date": td.isoformat(),
                "days": days,
                "note": _clean_text(ext.get("note"), ""),
            })
        elif isinstance(ext.get("days"), (int, float)) and int(ext["days"]) > 0:
            days = int(ext["days"])
            ext_total += days
            norm_ext.append({
                "order": _clean_text(ext.get("order"), "Prior procedural order"),
                "from_date": str(ext.get("from_date") or "").strip(),
                "to_date": str(ext.get("to_date") or "").strip(),
                "days": days,
                "note": _clean_text(ext.get("note"), ""),
            })

    if d_orig is None or d_actual is None:
        return {
            "operative_deadline": str(original_deadline or "").strip(),
            "actual_submission_date": str(actual_submission_date or "").strip(),
            "total_delay_days": None,
            "explained_days": 0,
            "needs_review_days": 0,
            "unexplained_days": 0,
            "explained_pct": 0.0,
            "needs_review_pct": 0.0,
            "unexplained_pct": 0.0,
            "segments": [],
            "prior_extensions": norm_ext,
            "prior_extensions_days": ext_total,
            "early_extension_sought": early_extension_sought,
            "reconciled": False,
        }

    total_days = (d_actual - d_orig).days
    if total_days <= 0:
        return {
            "operative_deadline": d_orig.isoformat(),
            "actual_submission_date": d_actual.isoformat(),
            "total_delay_days": total_days,
            "explained_days": 0,
            "needs_review_days": 0,
            "unexplained_days": 0,
            "explained_pct": 0.0,
            "needs_review_pct": 0.0,
            "unexplained_pct": 0.0,
            "segments": [],
            "prior_extensions": norm_ext,
            "prior_extensions_days": ext_total,
            "early_extension_sought": early_extension_sought,
            "reconciled": True,
        }

    raw_valid: list[dict] = []
    valid_statuses = {"explained", "needs_review", "unexplained"}
    for seg in (segments or []):
        if not isinstance(seg, dict):
            continue
        sd = parse_flex_date(seg.get("start_date"))
        ed = parse_flex_date(seg.get("end_date"))
        if sd is None or ed is None or ed <= sd:
            continue
        sd = max(sd, d_orig)
        ed = min(ed, d_actual)
        if ed <= sd:
            continue
        st = str(seg.get("status") or "needs_review").strip().lower()
        if st not in valid_statuses:
            if "explain" in st and "un" not in st:
                st = "explained"
            elif "unexplain" in st or "idle" in st or "unsupported" in st:
                st = "unexplained"
            else:
                st = "needs_review"
        raw_valid.append({
            "start": sd,
            "end": ed,
            "status": st,
            "label": _clean_text(seg.get("label"), "Delay segment"),
            "evidence_ref": _clean_text(seg.get("evidence_ref"), "Review supporting record"),
            "assessment_note": _clean_text(seg.get("assessment_note"), ""),
        })

    # Assign each calendar day bucket [d_orig + i, d_orig + i + 1) to prevent overlaps / double counting
    priority = {"explained": 2, "needs_review": 1, "unexplained": 3}
    day_assign: list[dict | None] = [None] * total_days
    for seg in sorted(raw_valid, key=lambda x: (x["start"], x["end"])):
        s_idx = (seg["start"] - d_orig).days
        e_idx = (seg["end"] - d_orig).days
        for i in range(s_idx, e_idx):
            prev = day_assign[i]
            if prev is None or priority[seg["status"]] >= priority[prev["status"]]:
                day_assign[i] = seg

    final_segments: list[dict] = []
    i = 0
    while i < total_days:
        cur = day_assign[i]
        j = i + 1
        while j < total_days and day_assign[j] is cur:
            j += 1
        seg_start = d_orig + timedelta(days=i)
        seg_end = d_orig + timedelta(days=j)
        days = j - i
        if cur is None:
            final_segments.append({
                "start_date": seg_start.isoformat(),
                "end_date": seg_end.isoformat(),
                "days": days,
                "status": "unexplained",
                "label": "Unexplained delay / no objective record covering this period",
                "evidence_ref": "No corroborating record identified for this date range",
                "assessment_note": "Claimant should account for why filing did not occur during this interval.",
            })
        else:
            final_segments.append({
                "start_date": seg_start.isoformat(),
                "end_date": seg_end.isoformat(),
                "days": days,
                "status": cur["status"],
                "label": cur["label"],
                "evidence_ref": cur["evidence_ref"],
                "assessment_note": cur["assessment_note"],
            })
        i = j

    explained_days = sum(s["days"] for s in final_segments if s["status"] == "explained")
    needs_review_days = sum(s["days"] for s in final_segments if s["status"] == "needs_review")
    unexplained_days = sum(s["days"] for s in final_segments if s["status"] == "unexplained")

    return {
        "operative_deadline": d_orig.isoformat(),
        "actual_submission_date": d_actual.isoformat(),
        "total_delay_days": total_days,
        "explained_days": explained_days,
        "needs_review_days": needs_review_days,
        "unexplained_days": unexplained_days,
        "explained_pct": round(explained_days / total_days * 100, 1),
        "needs_review_pct": round(needs_review_days / total_days * 100, 1),
        "unexplained_pct": round(unexplained_days / total_days * 100, 1),
        "segments": final_segments,
        "prior_extensions": norm_ext,
        "prior_extensions_days": ext_total,
        "early_extension_sought": early_extension_sought,
        "reconciled": (explained_days + needs_review_days + unexplained_days) == total_days,
    }


def _clean_action_text(text: str, fallback: str) -> str:
    cleaned = re.sub(r"\s*\(?\s*discard\s*\)?\s*", " ", str(text or ""), flags=re.IGNORECASE)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned if cleaned else fallback


def _extract_json_object(raw_text: str) -> dict:
    text = (raw_text or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.IGNORECASE)
        text = re.sub(r"\s*```$", "", text)
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        start = text.find("{")
        end = text.rfind("}")
        if start == -1 or end == -1 or end <= start:
            raise
        parsed = json.loads(text[start : end + 1])
    if not isinstance(parsed, dict):
        raise ValueError("Model output was not a JSON object.")
    return parsed


def _build_source_lookup() -> dict[str, str]:
    lookup: dict[str, str] = {}
    for item in VERIFIED_AUTHORITIES:
        url = item["source"]
        if item.get("id"):
            lookup[item["id"].lower()] = url
        auth_l = item["authority"].lower()
        lookup[auth_l] = url
        if "uncitral arbitration" in auth_l:
            lookup["uncitral arbitration"] = url
        if "singapore international arbitration act" in auth_l:
            lookup["singapore"] = url
            lookup["iaa 1994"] = url
            lookup["iaa"] = url
        if "lcia" in auth_l:
            lookup["lcia"] = url
        if "iba" in auth_l:
            lookup["iba"] = url
        if "notes on organizing" in auth_l:
            lookup["notes"] = url
        if "china machine" in auth_l:
            lookup["china machine"] = url
        if "new york convention" in auth_l:
            lookup["new york convention"] = url
            lookup["nyc"] = url
    return lookup


def _restore_source_url(auth: dict, source_lookup: dict[str, str]) -> str:
    current = str(auth.get("source") or "").strip()
    md_match = re.match(r"^\[[^\]]+\]\((https?://[^)\s]+)\)$", current)
    if md_match:
        return md_match.group(1)
    if current.startswith(("http://", "https://")) and "](" not in current:
        return current
    aid = str(auth.get("id") or "").strip().lower()
    if aid and aid in source_lookup:
        return source_lookup[aid]
    combined = f"{auth.get('authority', '')} {auth.get('relevant_provision', '')}".lower()
    for key, url in source_lookup.items():
        if key in combined:
            return url
    return "https://uncitral.un.org/"


def _generate_with_retry(
    client: genai.Client,
    model_name: str,
    prompt: str,
    retries_per_model: int = 1,
    base_delay_sec: float = 1.0,
):
    """Call Gemini without deprecated sampling params (temperature/top_p/top_k)."""
    last_err = None
    for attempt in range(retries_per_model + 1):
        try:
            return client.models.generate_content(
                model=model_name,
                contents=prompt,
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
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
    excerpt = build_smart_excerpt(text, max_chars=8000)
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

    last_err = None
    for model_name in FAST_MODELS:
        try:
            resp = _generate_with_retry(
                client=client,
                model_name=model_name,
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
        except Exception as exc:
            last_err = exc

    return {
        "fit_status": "borderline_precedent",
        "confidence": 0.5,
        "reason": f"Relevance check fell back to manual review ({last_err}).",
        "recommended_action": "Verify case fields manually before running assessment.",
    }


def extract_case_fields_from_text(
    document_text: str,
    api_key: str | None = None,
) -> dict:
    """Extract intake fields PLUS full supporting records, timeline, prior extensions & conflicts."""
    full_text = build_smart_excerpt(document_text, max_chars=18000)
    if not full_text:
        return {}

    supporting_raw = extract_supporting_records_section(document_text)
    key = (api_key or os.getenv("GEMINI_API_KEY", "")).strip()
    if not key:
        return {
            "supporting_records_text": supporting_raw,
            "source_document_text": full_text,
        }

    client = genai.Client(api_key=key)
    prompt = (
        "Extract ONLY explicitly stated facts from the ENTIRE arbitration filing below — "
        "do NOT stop before the 'Supporting records' section at the end. "
        "Read every dated log, procedural order, email exchange, receipt register, "
        "bank statement reference, translator delivery email, and filing receipt.\n"
        "Normalize dates to YYYY-MM-DD when clearly stated.\n"
        "If a field is NOT clearly stated, return \"\" (or [] for lists, null for booleans/ints). Do not guess.\n\n"
        "Return strict JSON with keys:\n"
        "- case_title (string, e.g. 'Amelia Tan v Daniel Lim — Structural engineering report')\n"
        "- stage (string)\n"
        "- original_deadline (YYYY-MM-DD, the OPERATIVE deadline for this filing)\n"
        "- actual_submission_date (YYYY-MM-DD)\n"
        "- applicable_rules (string)\n"
        "- arbitration_seat (string)\n"
        "- issues_in_dispute (string)\n"
        "- submitting_party (string)\n"
        "- late_reason (string — party's stated explanation)\n"
        "- opposing_objection (string)\n"
        "- evidence_summary (string)\n"
        "- rebuttal_days_needed (integer)\n"
        "- early_extension_sought (boolean or null — true if extension was sought before deadline, false if expressly not)\n"
        "- prior_extensions (array of {order, from_date, to_date, note} for earlier extensions covering THIS SAME evidence)\n"
        "- timeline_events (array of {date, source, detail} covering ALL dated events in the filing and Supporting records)\n"
        "- supporting_records_summary (string summarizing ALL records after 'Supporting records')\n"
        "- narrative_vs_record_conflicts (array of strings flagging discrepancies between party's 'Why was it submitted late?' explanation and objective Supporting records)\n"
        "- duplicate_evidence_flags (array of strings noting existing exhibits such as bank statements covering the same facts)\n\n"
        f"FULL DOCUMENT TEXT:\n{full_text}"
    )

    last_err = None
    for model_name in FAST_MODELS:
        try:
            resp = _generate_with_retry(
                client=client,
                model_name=model_name,
                prompt=prompt,
                retries_per_model=1,
                base_delay_sec=1.0,
            )
            data = _extract_json_object(resp.text or "")
            out: dict = {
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
                    "supporting_records_summary",
                )
            }
            out["early_extension_sought"] = (
                data.get("early_extension_sought")
                if isinstance(data.get("early_extension_sought"), bool)
                else None
            )
            out["prior_extensions"] = data.get("prior_extensions") if isinstance(data.get("prior_extensions"), list) else []
            out["timeline_events"] = data.get("timeline_events") if isinstance(data.get("timeline_events"), list) else []
            out["narrative_vs_record_conflicts"] = (
                data.get("narrative_vs_record_conflicts")
                if isinstance(data.get("narrative_vs_record_conflicts"), list)
                else []
            )
            out["duplicate_evidence_flags"] = (
                data.get("duplicate_evidence_flags")
                if isinstance(data.get("duplicate_evidence_flags"), list)
                else []
            )
            out["supporting_records_text"] = supporting_raw
            out["source_document_text"] = full_text
            return out
        except Exception as exc:
            last_err = exc

    return {
        "supporting_records_text": supporting_raw,
        "source_document_text": full_text,
        "_extraction_warning": str(last_err) if last_err else "",
    }


def _build_v2_assessment_prompt(
    payload: dict,
    authorities: list[dict],
    baseline_delay_days: int | None,
) -> str:
    """Self-contained v2.0 prompt enforcing fact-anchored, non-generic analysis across ALL records."""
    source_doc = build_smart_excerpt(
        str(payload.get("source_document_text") or payload.get("document_text") or ""),
        max_chars=18000,
    )
    supporting_text = str(payload.get("supporting_records_text") or "").strip()
    if not supporting_text and source_doc:
        supporting_text = extract_supporting_records_section(source_doc)

    rules_str = str(payload.get("applicable_rules") or "")
    seat_str = str(payload.get("arbitration_seat") or "")
    auth_catalog = []
    for a in authorities:
        app_info = get_authority_applicability(a, rules_str, seat_str)
        auth_catalog.append({
            "id": a.get("id"),
            "authority": a.get("authority"),
            "relevant_provision": a.get("relevant_provision"),
            "binding_status": a.get("binding_status"),
            "applicability_tier": app_info["tier"],
            "source": a.get("source"),
        })

    intake_summary = {
        "case_title": payload.get("case_title", ""),
        "stage": payload.get("stage", ""),
        "submitting_party": payload.get("submitting_party", ""),
        "applicable_rules": rules_str,
        "arbitration_seat": seat_str,
        "operative_deadline": payload.get("original_deadline", ""),
        "actual_submission_date": payload.get("actual_submission_date", ""),
        "calculated_total_delay_days": baseline_delay_days,
        "rebuttal_days_requested": payload.get("rebuttal_days_needed", 7),
        "issues_in_dispute": payload.get("issues_in_dispute", ""),
        "party_stated_late_reason": payload.get("late_reason", ""),
        "opposing_objection": payload.get("opposing_objection", ""),
        "evidence_summary": payload.get("evidence_summary", ""),
        "prior_extensions_hint": payload.get("prior_extensions", []),
        "timeline_events_hint": payload.get("timeline_events", []),
    }

    return f"""You are EviLens, a neutral AI procedural decision-support assistant for international arbitration tribunals.
{CORE_PRINCIPLE}

CRITICAL ANTI-GENERIC RULES (MANDATORY):
1. READ THE ENTIRE RECORD INCLUDING "SUPPORTING RECORDS" AT THE END. Do NOT rely only on the party's stated excuse ("party_stated_late_reason"). When the party's narrative conflicts with objective records (logs, emails, delivery timestamps, earlier procedural orders, bank statements, issue dates), TRUST THE OBJECTIVE RECORD and explicitly highlight every conflict!
2. EVERY SINGLE section (delay_breakdown, four_factor_balance, every scenario cell, every authority application_to_case, and report_sections) MUST cite SPECIFIC facts from THIS filing (exact dates, timestamps, document/order names, test readings, amounts, clauses, percentage of claim). Generic boilerplate is strictly forbidden.
3. DELAY BREAKDOWN SEGMENTATION (between operative_deadline and actual_submission_date ONLY):
   - Break the ENTIRE post-deadline interval into contiguous non-overlapping date segments [start_date, end_date] in YYYY-MM-DD.
   - Classify each segment status strictly as one of:
     * "explained": objectively supported by documented external impediment or active necessary work (e.g., laboratory equipment failure until completion date; awaiting certified translation until delivery date).
     * "needs_review": minor verification/filing buffer or ambiguous overlap requiring tribunal scrutiny (e.g., 2-day check after report completion).
     * "unexplained": idle period after evidence was already available/delivered, or delay contradicted by records (e.g., receipts indexed months earlier; translation received and opened weeks before filing).
   - Also list ANY prior_extensions covering THIS SAME evidence BEFORE the operative deadline (e.g., PO2, PO3 with from_date/to_date).
   - Set early_extension_sought (true/false/null) based on the record.
4. ZERO BLANK CELLS IN SCENARIOS: Provide EXACTLY 3 neutral options (no ranking/final decision):
   - "Option A: Exclude Evidence"
   - "Option B: Admit with Rebuttal Window"
   - "Option C: Conditional Admission"
   Every single field in every scenario MUST be non-empty, specific to this filing, and non-repetitive.
5. AUTHORITY APPLICATION TO THIS CASE: Evaluate ALL {len(auth_catalog)} authorities listed below. For each one, write a DISTINCT, case-specific `application_to_case` tying that exact provision to THIS filing's dates, contradictions, materiality, and seat/rules. Respect `applicability_tier`:
   - NEVER treat LCIA Rules as binding in a UNCITRAL arbitration (mark clearly as comparative reference).
   - NEVER treat New York Convention Art. V(1)(b) as a tribunal admissibility rule (enforcement-stage risk warning only).
   - Clearly identify UNCITRAL Notes (2016/2023) and IBA Rules (2020) as non-binding guidance unless adopted.
6. SELF-CONTAINED REPORT SECTIONS: Write complete analytical prose inside `report_sections` keys 1..7. NEVER write "See Section 02", "See Section 04", or similar cross-references!
7. Compute percentages/totals accurately ONLY from facts present in the record; do not invent facts, citations, or unstated dates.

CASE INTAKE RECORD:
{json.dumps(intake_summary, ensure_ascii=False, indent=2)}

SUPPORTING RECORDS (FULL TEXT):
{supporting_text or "(Included in full document text below, if present.)"}

FULL DOCUMENT TEXT:
{source_doc or "(No raw document uploaded; analyze from intake fields above.)"}

AUTHORITY CATALOG (analyze ALL {len(auth_catalog)} entries by exact id):
{json.dumps(auth_catalog, ensure_ascii=False, indent=2)}

Return STRICT JSON matching this exact schema:
{{
  "delay_breakdown": {{
    "early_extension_sought": true/false/null,
    "prior_extensions": [
      {{"order": "Procedural Order 2", "from_date": "YYYY-MM-DD", "to_date": "YYYY-MM-DD", "note": "..."}}
    ],
    "segments": [
      {{
        "start_date": "YYYY-MM-DD",
        "end_date": "YYYY-MM-DD",
        "status": "explained|needs_review|unexplained",
        "label": "short specific label",
        "evidence_ref": "exact dated record",
        "assessment_note": "why this segment belongs in this status"
      }}
    ]
  }},
  "narrative_vs_record_conflicts": [
    "Specific conflict citing both the party's claim and the contradicting objective record"
  ],
  "duplicate_evidence_flags": [
    "Specific overlap with already-filed evidence (or empty array if none)"
  ],
  "party_positions": {{
    "submitting_party_strongest_case": "fact-anchored paragraph",
    "opposing_party_strongest_case": "fact-anchored paragraph"
  }},
  "four_factor_balance": {{
    "reason_for_delay": "rich case-specific paragraph citing >=2 objective dates/records",
    "relevance_and_materiality": "rich case-specific paragraph citing specific clauses/readings/amounts/duplication",
    "prejudice_and_right_to_be_heard": "rich case-specific paragraph addressing rebuttal window, surprise, and due process",
    "procedural_efficiency": "rich case-specific paragraph addressing prior extensions, timetable disruption, and costs"
  }},
  "four_factor_details": {{
    "reason_for_delay": {{"rating": "Strong|Mixed|Weak", "finding": "...", "evidence_refs": ["..."], "risk_gap": "..."}},
    "relevance_and_materiality": {{"rating": "High|Moderate|Low / Duplicative", "finding": "...", "evidence_refs": ["..."], "risk_gap": "..."}},
    "prejudice_and_right_to_be_heard": {{"rating": "High Risk|Moderate Risk|Manageable", "finding": "...", "evidence_refs": ["..."], "risk_gap": "..."}},
    "procedural_efficiency": {{"rating": "Low Disruption|Moderate Disruption|High Disruption", "finding": "...", "evidence_refs": ["..."], "risk_gap": "..."}}
  }},
  "scenarios": [
    {{
      "option_name": "Option A: Exclude Evidence",
      "decision_summary": "...",
      "recommended_measures": "...",
      "article_18_fairness": "...",
      "fairness_impact": "...",
      "delay_timetable_impact": "...",
      "efficiency_impact": "...",
      "cost_allocation": "...",
      "prejudice_mitigation": "...",
      "procedural_safeguards": "...",
      "party_rights_impact": "...",
      "additional_procedural_steps": "...",
      "key_risk_summary": "...",
      "key_risks": ["..."],
      "suitability_assessment": "...",
      "supporting_anchors": ["..."],
      "exact_authority_mapping": {{
        "legal_finding": "...",
        "supporting_authority": "...",
        "ai_explanation": "...",
        "verification_note": "..."
      }}
    }}
  ],
  "authorities": [
    {{
      "id": "exact id from catalog",
      "application_to_case": "specific analysis applying this provision to THIS case's exact dates, facts & conflicts",
      "procedural_direction": "concrete neutral implication for tribunal consideration"
    }}
  ],
  "tribunal_questions": ["5-6 sharp case-specific questions grounded in the record"],
  "report_sections": {{
    "1_case_background": "complete self-contained narrative including conflicts and evidence facts",
    "2_applicable_arbitration_rules": "complete summary of governing rules vs seat law vs guidance vs comparative",
    "3_four_factor_analysis": "complete self-contained analysis of all 4 factors (NO 'See Section X')",
    "4_relevant_case_authorities": "complete self-contained summary of all authorities applied to this case (NO 'See Section X')",
    "5_comparison_of_procedural_options": "complete neutral comparison of Options A, B, and C with exact trade-offs",
    "6_possible_procedural_measures": "concrete draft procedural order elements and safeguards for tribunal review",
    "7_matters_requiring_human_consideration": "record gaps, manual legal checks needed, and human tribunal responsibility"
  }}
}}"""


def _build_fact_grounded_four_factors(
    payload: dict,
    delay: dict,
    conflicts: list[str],
    duplicates: list[str],
) -> dict:
    title = _clean_text(payload.get("case_title"), "this late filing")
    late_reason = _clean_text(payload.get("late_reason"), "the submitting party's stated explanation")
    objection = _clean_text(payload.get("opposing_objection"), "the opposing party's procedural objection")
    evidence_summary = _clean_text(payload.get("evidence_summary"), "the attached evidentiary exhibit")
    rebuttal_days = _parse_positive_int(payload.get("rebuttal_days_needed"), 7)
    total_d = delay.get("total_delay_days")
    exp_d = delay.get("explained_days", 0)
    rev_d = delay.get("needs_review_days", 0)
    unexp_d = delay.get("unexplained_days", 0)
    ext_d = delay.get("prior_extensions_days", 0)
    early_ext = delay.get("early_extension_sought")

    ext_note = (
        f" Earlier extensions on the same evidence total {ext_d} calendar days."
        if ext_d > 0
        else " No prior extensions are recorded for this filing."
    )
    early_note = (
        " An extension was sought prior to the operative deadline."
        if early_ext is True
        else (" No extension request was filed before the operative deadline." if early_ext is False else "")
    )
    conflict_note = f" Key record conflict: {conflicts[0]}" if conflicts else ""
    dup_note = f" Duplication check: {duplicates[0]}" if duplicates else ""

    return {
        "reason_for_delay": (
            f"For {title}, the filing arrived {total_d if total_d is not None else 'N/A'} calendar days past "
            f"the operative deadline ({delay.get('operative_deadline') or 'unspecified'} to "
            f"{delay.get('actual_submission_date') or 'unspecified'}). Objective breakdown shows "
            f"{exp_d} day(s) supported by documented external constraints, {rev_d} day(s) requiring tribunal "
            f"verification, and {unexp_d} day(s) unexplained.{early_note} Stated reason: {late_reason}.{conflict_note}"
        ),
        "relevance_and_materiality": (
            f"The filing addresses: {evidence_summary}.{dup_note} The tribunal should weigh whether this "
            f"evidence provides unique probative value on liability or quantum versus duplicating material "
            f"already on the record."
        ),
        "prejudice_and_right_to_be_heard": (
            f"Opposing party position: {objection}. Admitting the exhibit without sufficient response time "
            f"creates due-process risk; the requested {rebuttal_days}-day rebuttal window must be tested "
            f"against the technical/evidentiary burden of responding."
        ),
        "procedural_efficiency": (
            f"Total post-deadline delay stands at {total_d if total_d is not None else 'N/A'} day(s), "
            f"with {unexp_d} unexplained day(s).{ext_note} Evaluating hearing proximity, review costs, "
            f"and proportional cost allocation is required to prevent further schedule erosion."
        ),
    }


def _normalize_four_factor_details(
    raw_details: object,
    ffb_text: dict,
    delay: dict,
    duplicates: list[str],
) -> dict:
    details = raw_details if isinstance(raw_details, dict) else {}
    total_d = delay.get("total_delay_days") or 0
    exp_d = delay.get("explained_days", 0)
    unexp_d = delay.get("unexplained_days", 0)
    ext_d = delay.get("prior_extensions_days", 0)

    if unexp_d >= 15 or (total_d > 0 and exp_d == 0):
        delay_rating = "Weak"
    elif exp_d >= max(1, int(total_d * 0.7)):
        delay_rating = "Strong"
    else:
        delay_rating = "Mixed"

    rel_rating = "Low / Duplicative" if duplicates else "High / Requires Weighting"
    eff_rating = "High Disruption" if (ext_d > 0 or unexp_d >= 15) else "Moderate Disruption"

    default_ratings = {
        "reason_for_delay": delay_rating,
        "relevance_and_materiality": rel_rating,
        "prejudice_and_right_to_be_heard": "Moderate Risk",
        "procedural_efficiency": eff_rating,
    }
    out = {}
    for k, default_r in default_ratings.items():
        d = details.get(k) if isinstance(details.get(k), dict) else {}
        refs = d.get("evidence_refs") if isinstance(d.get("evidence_refs"), list) else []
        refs = [str(r).strip() for r in refs if str(r).strip()]
        out[k] = {
            "rating": _clean_text(d.get("rating"), default_r),
            "finding": _clean_text(d.get("finding"), ffb_text[k]),
            "evidence_refs": refs or [s["evidence_ref"] for s in delay.get("segments", [])[:2] if s.get("evidence_ref")],
            "risk_gap": _clean_text(d.get("risk_gap"), "Confirm supporting primary records directly at tribunal review."),
        }
    return out


def _normalize_scenarios(
    raw_scenarios: object,
    payload: dict,
    delay: dict,
    duplicates: list[str],
    conflicts: list[str],
) -> list[dict]:
    rules = _clean_text(payload.get("applicable_rules"), "applicable arbitration rules")
    seat = _clean_text(payload.get("arbitration_seat"), "the seat of arbitration")
    rebuttal_days = _parse_positive_int(payload.get("rebuttal_days_needed"), 7)
    total_d = delay.get("total_delay_days")
    exp_d = delay.get("explained_days", 0)
    unexp_d = delay.get("unexplained_days", 0)
    ext_d = delay.get("prior_extensions_days", 0)
    dup_flag = bool(duplicates)
    conflict_note = conflicts[0] if conflicts else "Any record discrepancy requires verification."

    d_lbl = f"{total_d} days" if total_d is not None else "reported delay"
    fallback_templates = [
        {
            "option_name": "Option A: Exclude Evidence",
            "decision_summary": (
                f"Decline admission of the late filing submitted {d_lbl} after the operative deadline "
                f"({exp_d}d explained, {unexp_d}d unexplained)."
            ),
            "recommended_measures": (
                "Issue a reasoned procedural order excluding the late exhibit, noting operative deadlines "
                f"and any prior extensions ({ext_d}d)."
            ),
            "article_18_fairness": (
                "Enforces equal adherence to deadlines; risk under Art. 18 (Model Law / SG IAA) only if "
                "exclusion prevents a party from presenting essential, non-duplicative evidence."
            ),
            "fairness_impact": (
                "Protects timetable certainty and the opposing party against late-stage surprise; "
                f"{'low deprivation risk because overlapping evidence exists.' if dup_flag else 'heightened completeness scrutiny because no identical substitute is noted.'}"
            ),
            "delay_timetable_impact": "Minimal to zero schedule slippage; existing hearing milestones remain intact.",
            "efficiency_impact": "Highest procedural economy; avoids reopening evidentiary or expert reply rounds.",
            "cost_allocation": (
                "No additional expert/rebuttal costs incurred; tribunal may reserve costs of the "
                "late-application exchange against the submitting party."
            ),
            "prejudice_mitigation": "Eliminates review burden and ambush risk for the opposing party.",
            "procedural_safeguards": (
                "State clear factual findings on delay breakdown and explain why existing record "
                "remains adequate to safeguard due-process defensibility."
            ),
            "party_rights_impact": (
                "Restricts the submitting party's supplemental record; must be weighed carefully "
                "against substantive materiality."
            ),
            "additional_procedural_steps": (
                "Record ruling and underlying chronology in a concise procedural order."
            ),
            "key_risk_summary": (
                "Potential Art. V(1)(b) / setting-aside challenge if excluded material is central and irreplaceable."
                if not dup_flag
                else "Low due-process risk given overlapping record evidence; verify exact scope match."
            ),
            "key_risks": [
                "Post-award challenge risk if evidence is indispensable to a core claim or defence.",
                "Perceived rigidity if substantial portion of delay was objectively justified.",
            ],
            "suitability_assessment": (
                "Strongest fit where delay is largely unexplained, prior extensions occurred, or evidence duplicates existing exhibits."
                if (dup_flag or unexp_d >= 15)
                else "Use cautiously where objective impediment drove most of the delay and material is irreplaceable."
            ),
            "supporting_anchors": [
                f"{rules} (time-limit & admissibility powers)",
                "IBA Rules on Evidence (2020), Art. 9.2(g) (procedural economy & fairness)",
            ],
            "exact_authority_mapping": {
                "legal_finding": f"Tribunal may exclude late filings to protect equality and procedural economy ({d_lbl} late; {unexp_d}d unexplained).",
                "supporting_authority": f"{rules}; IBA Rules (2020) Art. 9.2",
                "ai_explanation": f"Balances timetable discipline against due-process exposure in a {seat}-seated proceeding.",
                "verification_note": "Verify exact operative procedural order terms before ruling.",
            },
        },
        {
            "option_name": "Option B: Admit with Rebuttal Window",
            "decision_summary": (
                f"Admit the filing into the record and grant the opposing party a structured "
                f"{rebuttal_days}-day (or expanded) response window."
            ),
            "recommended_measures": (
                f"Admit the filing and issue an amended calendar granting opposing counsel/experts "
                f"at least {rebuttal_days} calendar days to review and file targeted rebuttal material."
            ),
            "article_18_fairness": (
                "Strongly preserves both parties' opportunity to present their case and respond under "
                "Art. 18 (SG IAA First Schedule) and Art. 17(1) (UNCITRAL), curing surprise."
            ),
            "fairness_impact": (
                "Broadens evidentiary completeness while giving the opposing party a defined right to answer; "
                "test whether the requested window is genuinely sufficient."
            ),
            "delay_timetable_impact": (
                f"Adds at least {rebuttal_days} calendar days (potentially more if expert testing/rebuttal is needed); "
                "moderate schedule impact."
            ),
            "efficiency_impact": "Moderate to high disruption due to supplemental reply cycle and preparation costs.",
            "cost_allocation": (
                "Consider ordering the submitting party to bear reasonable incremental review and "
                "rebuttal costs thrown away by the late filing, or reserving costs to the final award."
            ),
            "prejudice_mitigation": (
                f"Cures procedural surprise via dedicated {rebuttal_days}+ day rebuttal submission and "
                "option for responsive expert comment."
            ),
            "procedural_safeguards": (
                "Fix firm, final rebuttal deadline; restrict responsive filings to matters newly raised; "
                "confirm no further late exhibits without leave."
            ),
            "party_rights_impact": (
                "Fully protects the submitting party's evidentiary presentation while protecting the "
                "opposing party's reply rights, at higher cost/time burden."
            ),
            "additional_procedural_steps": (
                "Consult parties on realistic rebuttal duration (assess if expert review needs >7 days) "
                "and amend the procedural timetable."
            ),
            "key_risk_summary": (
                "Schedule slippage before hearing and risk of encouraging future non-compliance if "
                f"{unexp_d} unexplained day(s) carry no cost consequence."
            ),
            "key_risks": [
                "Downstream hearing disruption if opposing expert cannot respond within proposed window.",
                "Moral hazard / erosion of procedural order credibility when unexplained delay goes unpenalised.",
            ],
            "suitability_assessment": (
                "Strongest fit where evidence is highly material/unique and delay is substantially justified by objective events."
                if exp_d >= unexp_d and not dup_flag
                else "Ensure incremental costs and unexplained-delay critique are expressly addressed if selected."
            ),
            "supporting_anchors": [
                f"{rules} (reasonable opportunity to present case)",
                "Singapore IAA (1994) First Schedule, Art. 18 & Art. 19(2)" if "singapore" in seat.lower() else f"Seat law of {seat}",
            ],
            "exact_authority_mapping": {
                "legal_finding": f"Admission paired with structured rebuttal preserves equal treatment after a {d_lbl} late submission.",
                "supporting_authority": f"{rules}; UNCITRAL Notes (2016/2023) para. 74",
                "ai_explanation": "Translates natural-justice protection into a bounded response deadline rather than open-ended delay.",
                "verification_note": "Confirm adequacy of proposed rebuttal days with opposing party.",
            },
        },
        {
            "option_name": "Option C: Conditional Admission",
            "decision_summary": (
                "Admit the filing strictly subject to tailored scope limits, fixed rebuttal parameters, "
                "and express cost/weight consequences addressing unexplained delay."
            ),
            "recommended_measures": (
                "Admit only the discrete probative portions; fix a concise rebuttal window; record any "
                "unexplained delay on costs; prohibit further supplemental filings without prior leave."
            ),
            "article_18_fairness": (
                "Proportionately balances both sides' rights — avoids outright deprivation while "
                "penalising unexcused delay and protecting the opposing party from open-ended burden."
            ),
            "fairness_impact": (
                f"Directly addresses tension between substantive materiality and delay conduct ({conflict_note})."
            ),
            "delay_timetable_impact": (
                f"Contained slippage (~{rebuttal_days} calendar days or narrower targeted response) "
                "without reopening settled phases."
            ),
            "efficiency_impact": (
                "Moderate disruption — lower than full reopening under Option B while capturing necessary evidence."
            ),
            "cost_allocation": (
                f"Strong basis to order wasted/incremental review costs to be borne by submitting party "
                f"regardless of outcome, reflecting {unexp_d} unexplained day(s) and {ext_d}d prior extensions."
            ),
            "prejudice_mitigation": (
                "Caps scope strictly to identified disputed clauses/issues, sets focused rebuttal deadline, "
                "and notes weight may reflect lateness or unverified defects."
            ),
            "procedural_safeguards": (
                "Specify exact admitted pages/clauses, response deadline, cost-bearing trigger, and "
                "explicit warning that future breaches risk exclusion."
            ),
            "party_rights_impact": (
                "Preserves core probative material while protecting opposing party's cost exposure "
                "and timetable stability."
            ),
            "additional_procedural_steps": (
                "Draft targeted conditional order listing admitted scope, rebuttal window, cost reservation, "
                "and written explanation demand for unexplained interval."
            ),
            "key_risk_summary": (
                "Satellite disputes over admitted scope boundaries and enforcement of cost sanctions."
            ),
            "key_risks": [
                "Disagreements during hearing over whether cross-examination exceeds narrowed scope.",
                "Added complexity in tracking and allocating incremental review costs.",
            ],
            "suitability_assessment": (
                "Well-suited to mixed-delay cases (material evidence paired with significant unexplained idle period or prior delay)."
            ),
            "supporting_anchors": [
                f"{rules} (timetable discretion & admissibility/weight)",
                "China Machine New Energy Corp v Jaguar Energy Guatemala LLC [2020] SGCA 12",
            ],
            "exact_authority_mapping": {
                "legal_finding": "Targeted conditions and cost orders reconcile material-evidence admission with procedural discipline.",
                "supporting_authority": "China Machine v Jaguar [2020] SGCA 12; IBA Rules (2020) Art. 9",
                "ai_explanation": "Operationalises proportionality where neither unconditional admission nor total exclusion fully resolves competing equities.",
                "verification_note": "Confirm tribunal cost-award powers under governing rules and seat law.",
            },
        },
    ]

    items = raw_scenarios if isinstance(raw_scenarios, list) else []
    normalized: list[dict] = []
    for idx, tpl in enumerate(fallback_templates):
        src = items[idx] if idx < len(items) and isinstance(items[idx], dict) else {}
        merged: dict = {}
        for k in (
            "option_name",
            "decision_summary",
            "recommended_measures",
            "article_18_fairness",
            "fairness_impact",
            "delay_timetable_impact",
            "efficiency_impact",
            "cost_allocation",
            "prejudice_mitigation",
            "procedural_safeguards",
            "party_rights_impact",
            "additional_procedural_steps",
            "key_risk_summary",
            "suitability_assessment",
        ):
            merged[k] = _clean_text(src.get(k), tpl[k])

        if _is_blank(src.get("article_18_fairness")) and not _is_blank(src.get("fairness_impact")):
            merged["article_18_fairness"] = merged["fairness_impact"]
        if _is_blank(src.get("delay_timetable_impact")) and not _is_blank(src.get("efficiency_impact")):
            merged["delay_timetable_impact"] = merged["efficiency_impact"]

        raw_risks = src.get("key_risks")
        if isinstance(raw_risks, list) and any(not _is_blank(r) for r in raw_risks):
            merged["key_risks"] = [_clean_text(r) for r in raw_risks if not _is_blank(r)]
        else:
            merged["key_risks"] = tpl["key_risks"]

        raw_anchors = src.get("supporting_anchors")
        if isinstance(raw_anchors, list) and any(not _is_blank(r) for r in raw_anchors):
            merged["supporting_anchors"] = [_clean_text(r) for r in raw_anchors if not _is_blank(r)]
        else:
            merged["supporting_anchors"] = tpl["supporting_anchors"]

        raw_map = src.get("exact_authority_mapping")
        src_map = raw_map if isinstance(raw_map, dict) else {}
        tpl_map = tpl["exact_authority_mapping"]
        merged["exact_authority_mapping"] = {
            mk: _clean_text(src_map.get(mk), tpl_map[mk])
            for mk in ("legal_finding", "supporting_authority", "ai_explanation", "verification_note")
        }
        normalized.append(merged)

    return normalized


def _normalize_authorities(
    raw_authorities: object,
    payload: dict,
    delay: dict,
    conflicts: list[str],
    duplicates: list[str],
) -> list[dict]:
    """Guarantee ALL 8 KB authorities appear with verified URLs, scope tier, and CASE-SPECIFIC analysis."""
    rules_str = str(payload.get("applicable_rules") or "")
    seat_str = str(payload.get("arbitration_seat") or "")
    case_title = _clean_text(payload.get("case_title"), "this filing")
    ev_summary = _clean_text(payload.get("evidence_summary"), "the late evidence")
    total_d = delay.get("total_delay_days")
    exp_d = delay.get("explained_days", 0)
    unexp_d = delay.get("unexplained_days", 0)
    ext_d = delay.get("prior_extensions_days", 0)
    rebuttal_days = _parse_positive_int(payload.get("rebuttal_days_needed"), 7)
    d_lbl = f"{total_d}d" if total_d is not None else "late"
    conflict_clause = f" Notable conflict: {conflicts[0]}" if conflicts else ""
    dup_clause = f" Record overlap: {duplicates[0]}" if duplicates else ""

    source_lookup = _build_source_lookup()

    llm_by_id: dict[str, dict] = {}
    llm_by_name: dict[str, dict] = {}
    if isinstance(raw_authorities, list):
        for row in raw_authorities:
            if not isinstance(row, dict):
                continue
            rid = str(row.get("id") or "").strip().lower()
            if rid:
                llm_by_id[rid] = row
            rname = str(row.get("authority") or "").strip().lower()
            if rname:
                llm_by_name[rname] = row

    def _dynamic_fallback_app(kb_entry: dict, tier: str) -> str:
        eid = kb_entry.get("id", "")
        if eid == "uncitral_2021_art_17_1":
            return (
                f"Applies directly to {case_title} ({d_lbl} late: {exp_d}d explained, {unexp_d}d unexplained). "
                f"Guides whether granting a {rebuttal_days}-day rebuttal window preserves equality and "
                f"avoids unnecessary delay/expense.{conflict_clause}"
            )
        if eid == "uncitral_2021_art_17_2_27_4":
            return (
                f"Governs deadline control (Art. 17(2)) and evidentiary admissibility/weight (Art. 27(4)) "
                f"for {ev_summary}. Prior extensions total {ext_d}d; tribunal weighs admissibility against "
                f"unexplained delay ({unexp_d}d).{dup_clause}"
            )
        if eid == "sg_iaa_1994_sch1_art_18_19_2":
            return (
                f"[{tier}] In a {seat_str or 'Singapore'}-seated arbitration, Art. 18 anchors whether "
                f"excluding or admitting {ev_summary} affords full opportunity to present/answer a case, "
                f"while Art. 19(2) empowers admissibility and weight decisions on this {d_lbl} filing."
            )
        if eid == "lcia_2020_art_14_22":
            return (
                f"[{tier}] Referenced only for institutional comparison (parties chose {rules_str or 'non-LCIA rules'}). "
                f"Mirrors the balance between avoiding delay/expense (2020 Art. 14.1; joint proposals Art. 14.4) "
                f"and retroactive deadline/evidence powers (Art. 22.1(ii), (vi)) on this {d_lbl} filing."
            )
        if eid == "iba_2020_art_9":
            return (
                f"Provides structured criteria (materiality, burden, proportionality, procedural economy) "
                f"for evaluating {ev_summary} against {unexp_d}d unexplained delay.{dup_clause}"
            )
        if eid == "uncitral_notes_2016_2023_p74":
            return (
                f"Non-binding procedural checklist for managing the {d_lbl} late filing, testing whether "
                f"a {rebuttal_days}-day response window avoids hearing disruption (manual check of exact para. 74 text advised)."
            )
        if eid == "sgca_2020_12_china_machine":
            return (
                f"Supervisory-review benchmark for {case_title}: tests whether excluding or conditionally "
                f"admitting {ev_summary} (given {exp_d}d explained, {unexp_d}d unexplained, {ext_d}d prior extensions) "
                f"falls within what a fair-minded tribunal could reasonably order."
            )
        if eid == "nyc_1958_art_v_1_b":
            return (
                f"Post-award enforcement warning only (not an admissibility rule). Flags risk only if "
                f"ruling on {ev_summary} leaves a party unable to present a central, non-duplicative case "
                f"or answer newly admitted material."
            )
        return (
            f"Applied to {case_title} ({d_lbl} late: {exp_d}d explained, {unexp_d}d unexplained) "
            f"concerning {ev_summary}."
        )

    normalized: list[dict] = []
    for kb_entry in VERIFIED_AUTHORITIES:
        eid = kb_entry["id"].lower()
        ename = kb_entry["authority"].lower()
        matched = llm_by_id.get(eid) or llm_by_name.get(ename) or {}
        app_info = get_authority_applicability(kb_entry, rules_str, seat_str)

        raw_app = _clean_text(matched.get("application_to_case") or matched.get("application"), "")
        kb_static = _clean_text(kb_entry.get("application"), "")
        if not raw_app or raw_app.lower() == kb_static.lower() or "see section" in raw_app.lower():
            final_app = _dynamic_fallback_app(kb_entry, app_info["tier"])
        else:
            final_app = raw_app

        direction = _clean_text(
            matched.get("procedural_direction"),
            f"Consider under {app_info['tier']} tier when structuring procedural order for {case_title}.",
        )

        normalized.append({
            "id": kb_entry["id"],
            "short_title": kb_entry["short_title"],
            "authority": kb_entry["authority"],
            "relevant_provision": kb_entry["relevant_provision"],
            "legal_principle": kb_entry["legal_principle"],
            "application": final_app,
            "application_to_case": final_app,
            "procedural_direction": direction,
            "verification_status": kb_entry["verification_status"],
            "scope_type": kb_entry["scope_type"],
            "binding_status": kb_entry["binding_status"],
            "applicability_tier": app_info["tier"],
            "is_primary": app_info["is_primary"],
            "source": _restore_source_url(kb_entry, source_lookup),
        })

    return normalized


def _build_self_contained_sections(
    raw_sections: object,
    payload: dict,
    delay: dict,
    ffb: dict,
    scenarios: list[dict],
    authorities: list[dict],
    conflicts: list[str],
    duplicates: list[str],
    questions: list[str],
) -> dict:
    src = raw_sections if isinstance(raw_sections, dict) else {}

    def _usable(val: object) -> str:
        t = _clean_text(val, "")
        if not t:
            return ""
        if re.search(r"\bsee\s+section\s+0?\d", t, flags=re.IGNORECASE):
            return ""
        return t

    case_title = _clean_text(payload.get("case_title"), "Late Evidence Filing")
    rules = _clean_text(payload.get("applicable_rules"), "Rules unspecified")
    seat = _clean_text(payload.get("arbitration_seat"), "Seat unspecified")
    stage = _clean_text(payload.get("stage"), "Procedural evidence submission")
    party = _clean_text(payload.get("submitting_party"), "Submitting party")
    ev_sum = _clean_text(payload.get("evidence_summary"), "No evidence summary supplied.")
    d_total = delay.get("total_delay_days")
    seg_lines = [
        f"{s['start_date']} to {s['end_date']} ({s['days']}d, {s['status']}): {s['label']} [{s['evidence_ref']}]"
        for s in delay.get("segments", [])
    ]
    seg_text = "; ".join(seg_lines) if seg_lines else "No date-segmented delay breakdown available."
    conflict_text = " ".join(conflicts) if conflicts else "No direct narrative-vs-record conflict flagged."
    dup_text = " ".join(duplicates) if duplicates else "No duplicative filing overlap flagged."

    auth_inline = " ".join(
        f"[{a['short_title']} — {a['applicability_tier']}] {a['application_to_case']}"
        for a in authorities
    )
    scen_inline = " ".join(
        f"{s['option_name']}: {s['decision_summary']} Fairness: {s['article_18_fairness']} "
        f"Delay/Timetable: {s['delay_timetable_impact']} Costs: {s['cost_allocation']} "
        f"Suitability: {s['suitability_assessment']}"
        for s in scenarios
    )
    primary_rules = [a["short_title"] for a in authorities if a["scope_type"] in ("governing_rule", "seat_statute") and a["is_primary"]]
    guidance_rules = [a["short_title"] for a in authorities if a["scope_type"] == "guidance"]
    comp_rules = [a["short_title"] for a in authorities if not a["is_primary"] and a["scope_type"] in ("governing_rule", "comparative_rule", "seat_statute")]

    defaults = {
        "1_case_background": (
            f"{case_title} | Stage: {stage} | Submitting party: {party} | Rules: {rules} | Seat: {seat}. "
            f"Operative deadline: {delay.get('operative_deadline') or 'N/A'}; Actual filing: "
            f"{delay.get('actual_submission_date') or 'N/A'}; Total delay: {d_total if d_total is not None else 'N/A'} calendar days "
            f"(Explained: {delay.get('explained_days', 0)}d; Needs Review: {delay.get('needs_review_days', 0)}d; "
            f"Unexplained: {delay.get('unexplained_days', 0)}d; Prior extensions: {delay.get('prior_extensions_days', 0)}d). "
            f"Evidence summary: {ev_sum} Timeline segments: {seg_text}. Conflicts: {conflict_text} Duplication: {dup_text}"
        ),
        "2_applicable_arbitration_rules": (
            f"Primary governing / seat authorities: {', '.join(primary_rules) or rules}. "
            f"Non-binding guidance: {', '.join(guidance_rules) or 'IBA Rules / UNCITRAL Notes'}. "
            f"Comparative-only rules (not binding here): {', '.join(comp_rules) or 'None'}. "
            f"New York Convention (1958) Art. V(1)(b) is tracked solely as a downstream enforcement-stage risk warning."
        ),
        "3_four_factor_analysis": (
            f"Reason for Delay: {ffb['reason_for_delay']} | "
            f"Relevance & Materiality: {ffb['relevance_and_materiality']} | "
            f"Prejudice & Right to Be Heard: {ffb['prejudice_and_right_to_be_heard']} | "
            f"Procedural Efficiency: {ffb['procedural_efficiency']}"
        ),
        "4_relevant_case_authorities": auth_inline,
        "5_comparison_of_procedural_options": scen_inline,
        "6_possible_procedural_measures": (
            "Draft procedural order options for tribunal review (without ranking): "
            "(1) Exclude the late exhibit with documented timetable reasoning; "
            f"(2) Admit subject to a defined rebuttal deadline (starting from {payload.get('rebuttal_days_needed', 7)} calendar days, adjusted if expert review requires more); "
            "(3) Conditional admission limiting scope/issues, reserving or allocating incremental review costs, and restricting further late filings without leave."
        ),
        "7_matters_requiring_human_consideration": (
            f"{CORE_PRINCIPLE} Manual verification items: verify exact rule/paragraph wording flagged as "
            "'Needs Manual Check', confirm primary record exhibits directly, and address tribunal questions: "
            + " ".join(questions[:3])
        ),
    }

    return {k: (_usable(src.get(k)) or defaults[k]) for k in defaults}


def _normalize_report(data: dict, model_name: str, payload: dict | None = None) -> dict:
    payload = payload or {}

    raw_db = data.get("delay_breakdown") if isinstance(data.get("delay_breakdown"), dict) else {}
    raw_prior = raw_db.get("prior_extensions") or payload.get("prior_extensions") or []
    early_ext = raw_db.get("early_extension_sought")
    if not isinstance(early_ext, bool):
        early_ext = payload.get("early_extension_sought") if isinstance(payload.get("early_extension_sought"), bool) else None

    delay_breakdown = compute_delay_breakdown(
        original_deadline=str(payload.get("original_deadline") or ""),
        actual_submission_date=str(payload.get("actual_submission_date") or ""),
        segments=raw_db.get("segments") if isinstance(raw_db.get("segments"), list) else [],
        prior_extensions=raw_prior if isinstance(raw_prior, list) else [],
        early_extension_sought=early_ext,
    )

    conflicts = [
        _clean_text(x)
        for x in (data.get("narrative_vs_record_conflicts") or payload.get("narrative_vs_record_conflicts") or [])
        if not _is_blank(x)
    ]
    duplicates = [
        _clean_text(x)
        for x in (data.get("duplicate_evidence_flags") or payload.get("duplicate_evidence_flags") or [])
        if not _is_blank(x)
    ]

    submitting_party = _clean_text(payload.get("submitting_party"), "Submitting party")
    late_reason = _clean_text(payload.get("late_reason"), "late submission explanation on record")
    opposing_objection = _clean_text(payload.get("opposing_objection"), "procedural objection on record")
    positions = data.get("party_positions") if isinstance(data.get("party_positions"), dict) else {}
    positions = {
        "submitting_party_strongest_case": _clean_text(
            positions.get("submitting_party_strongest_case"),
            f"{submitting_party} seeks admission based on its stated record ({late_reason}).",
        ),
        "opposing_party_strongest_case": _clean_text(
            positions.get("opposing_party_strongest_case"),
            f"Opposing party objects on grounds including: {opposing_objection}.",
        ),
    }

    ffb_defaults = _build_fact_grounded_four_factors(payload, delay_breakdown, conflicts, duplicates)
    raw_ffb = data.get("four_factor_balance") if isinstance(data.get("four_factor_balance"), dict) else {}
    ffb: dict = {}
    for k, default_val in ffb_defaults.items():
        val = _clean_text(raw_ffb.get(k), "")
        if not val or "requires tribunal assessment based on the record" in val.lower():
            ffb[k] = default_val
        else:
            ffb[k] = val
    ffb_details = _normalize_four_factor_details(data.get("four_factor_details"), ffb, delay_breakdown, duplicates)

    scenarios = _normalize_scenarios(data.get("scenarios"), payload, delay_breakdown, duplicates, conflicts)
    authorities = _normalize_authorities(data.get("authorities"), payload, delay_breakdown, conflicts, duplicates)

    raw_q = data.get("tribunal_questions") if isinstance(data.get("tribunal_questions"), list) else []
    merged_questions = [_clean_text(q) for q in raw_q if not _is_blank(q)]
    for base_q in REQUIRED_TRIBUNAL_QUESTIONS:
        if len(merged_questions) >= 5:
            break
        if base_q not in merged_questions:
            merged_questions.append(base_q)
    tribunal_questions = merged_questions[:6]

    report_sections = _build_self_contained_sections(
        data.get("report_sections"),
        payload,
        delay_breakdown,
        ffb,
        scenarios,
        authorities,
        conflicts,
        duplicates,
        tribunal_questions,
    )

    out = dict(data)
    out.update({
        "delay_breakdown": delay_breakdown,
        "calculated_delay_days": delay_breakdown.get("total_delay_days"),
        "narrative_vs_record_conflicts": conflicts,
        "duplicate_evidence_flags": duplicates,
        "party_positions": positions,
        "four_factor_balance": ffb,
        "four_factor_details": ffb_details,
        "scenarios": scenarios,
        "authorities": authorities,
        "tribunal_questions": tribunal_questions,
        "report_sections": report_sections,
        "kb_version": KB_VERSION,
        "product_title": PRODUCT_TITLE,
        "model_used": model_name,
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        "core_principle": CORE_PRINCIPLE,
        "disclaimer": NEUTRAL_DISCLAIMER,
    })
    return out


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
    prompt = _build_v2_assessment_prompt(enriched_payload, VERIFIED_AUTHORITIES, delay_days)

    last_err = None
    for model_name in DEEP_ANALYSIS_MODELS:
        try:
            resp = _generate_with_retry(
                client=client,
                model_name=model_name,
                prompt=prompt,
                retries_per_model=1,
                base_delay_sec=1.0,
            )
            data = _extract_json_object(resp.text or "")
            return _normalize_report(data, model_name, payload=enriched_payload)
        except Exception as exc:
            last_err = exc

    raise RuntimeError(f"Assessment failed across primary and fallback models: {last_err}")