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
_DAY_MONTH_RE = re.compile(
    r"\b(\d{1,2})\s+(Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|"
    r"Jul(?:y)?|Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)\b"
    r"(?!\s+\d{4}\b)",
    flags=re.IGNORECASE,
)
_PAIRED_SHARED_YEAR_RE = re.compile(
    r"\b((?:\d{1,2}\s+(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|"
    r"Jul(?:y)?|Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)\s*(?:,|and|&|/|-)\s*)+)"
    r"(\d{1,2})\s+(Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|"
    r"Jul(?:y)?|Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)\s+(\d{4})\b",
    flags=re.IGNORECASE,
)
_RELATIVE_HEARING_RE = re.compile(
    r"\b(\d{1,3})\s+(?:calendar\s+)?days?\s+(?:before|prior\s+to)\s+(?:the\s+)?"
    r"(?:final\s+|evidentiary\s+|merits\s+|main\s+)?hearing\b",
    flags=re.IGNORECASE,
)

# Procedural order reference extraction (e.g., PO1, PO 2, Procedural Order No. 3)
_PO_REF_RE = re.compile(
    r"\b(?:PO\s*(?:No\.?\s*)?(\d+)|Procedural\s+Order\s*(?:No\.?\s*)?(\d+))\b",
    flags=re.IGNORECASE,
)

# Hearing date extraction when no dedicated hearing_date field is passed
_HEARING_CONTEXT_RE = re.compile(
    r"(?:final\s+|evidentiary\s+|merits\s+|main\s+)?hearing"
    r"[^.;\n]{0,55}?"
    r"(\d{4}-\d{2}-\d{2}"
    r"|\d{1,2}\s+(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|"
    r"Jul(?:y)?|Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)\s+\d{4}"
    r"|(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|"
    r"Jul(?:y)?|Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)\s+\d{1,2},?\s+\d{4}"
    r"|\d{1,2}/\d{1,2}/\d{4})",
    flags=re.IGNORECASE,
)

# Stray LaTeX delimiter patterns around legal citations (preserves currency like $10,000)
_LATEX_LEGAL_PATTERNS = (
    re.compile(r"\$((?:Art(?:icle)?\.?|Rule|Sec(?:tion)?\.?|Para\.?|Clause|Sch\.?)\s*[^$\n]{1,28}[;:,]?)\$", re.IGNORECASE),
    re.compile(r"\$([IVX]+\(\d+\)(?:\([a-z0-9]+\))+[;:,]?)\$"),
    re.compile(r"\$(\d+(?:\.\d+)?(?:\([a-z0-9]+\))+[;:,]?)\$", re.IGNORECASE),
    re.compile(r"\$([0-9]+(?:\.[0-9]+)?\([a-z0-9]+\)(?:\s*(?:&|and|,|-)\s*[0-9]+(?:\.[0-9]+)?\([a-z0-9]+\))+[;:,]?)\$", re.IGNORECASE),
)

# Neutrality scrubber rules (avoids ranking / recommending options)
_NEUTRAL_REPLACEMENTS = (
    (re.compile(r"\brecommended\s+concrete\s+procedural\s+measures\b", re.IGNORECASE), "illustrative procedural measures"),
    (re.compile(r"\bconcrete\s+recommended\s+measures\b", re.IGNORECASE), "illustrative procedural measures"),
    (re.compile(r"\brecommended\s+measures\b", re.IGNORECASE), "illustrative measures"),
    (re.compile(r"\brecommended\s+option\b", re.IGNORECASE), "option for tribunal consideration"),
    (re.compile(r"\bpreferred\s+option\b", re.IGNORECASE), "option for tribunal consideration"),
    (re.compile(r"\boptimal\s+option\b", re.IGNORECASE), "option for tribunal consideration"),
    (re.compile(r"\bbest\s+option\b", re.IGNORECASE), "option for tribunal consideration"),
    (re.compile(r"\bideal\s+option\b", re.IGNORECASE), "option for tribunal consideration"),
    (re.compile(r"\b(?:is|are)\s+highly\s+suitable\b", re.IGNORECASE), "may be considered"),
    (re.compile(r"\bhighly\s+suitable\b", re.IGNORECASE), "one option tribunals may consider"),
    (re.compile(r"\b(?:is|are)\s+not\s+recommended\b", re.IGNORECASE), "carries heightened competing trade-offs"),
    (re.compile(r"\bnot\s+recommended\b", re.IGNORECASE), "carries heightened competing trade-offs"),
    (re.compile(r"\b(?:is|are)\s+strongly\s+recommended\b", re.IGNORECASE), "may be considered"),
    (re.compile(r"\b(?:is|are)\s+recommended\b", re.IGNORECASE), "may be considered"),
    (re.compile(r"\bstrongly\s+recommended\b", re.IGNORECASE), "illustrative"),
    (re.compile(r"\brecommended\b", re.IGNORECASE), "illustrative"),
    (re.compile(r"\bstrongest\s+fit\b", re.IGNORECASE), "commonly considered"),
    (re.compile(r"\bbest\s+fit\b", re.IGNORECASE), "commonly considered"),
    (re.compile(r"\bwell-suited\b", re.IGNORECASE), "frequently examined"),
    (re.compile(r"\bmost\s+appropriate\b", re.IGNORECASE), "potentially relevant"),
    (re.compile(r"\bshould\s+elect\s+to\s+adopt\b", re.IGNORECASE), "may weigh whether to adopt"),
    (re.compile(r"\bregardless\s+of\s+the\s+final\s+award\s+outcome\b", re.IGNORECASE), "subject to the tribunal's cost discretion (including reserving costs to the final award)"),
    (re.compile(r"\bregardless\s+of\s+outcome\b", re.IGNORECASE), "subject to the tribunal's cost discretion"),
    (re.compile(r"\bsingle\s+unexcused\s+segment\b", re.IGNORECASE), "single unexplained / unverified segment"),
    (re.compile(r"\bunexcused\s+nature\s+of\b", re.IGNORECASE), "unexplained / unverified status of"),
    (re.compile(r"\bunexcused\b", re.IGNORECASE), "unexplained/unverified"),
)

_STANDALONE_BIASED_LABELS = {
    "recommended",
    "strongly recommended",
    "not recommended",
    "highly suitable",
    "preferred",
    "best option",
    "optimal",
    "ideal",
}


def safe_text(value: object) -> str:
    return html.escape("" if value is None else str(value), quote=True)


def strip_stray_latex(text: str) -> str:
    """Remove accidental LaTeX $...$ around legal citations while keeping currency intact."""
    out = str(text or "")
    for pat in _LATEX_LEGAL_PATTERNS:
        out = pat.sub(r"\1", out)
    # Catch residual isolated $Art. 17(1)$ style if wrapped with punctuation outside
    out = re.sub(r"\bArt\.?\s*\$(\d+(?:\(\d+\))*[a-z]?)\$", r"Art. \1", out, flags=re.IGNORECASE)
    out = re.sub(r"\bArticle\s+\$([IVX\d]+(?:\([a-z0-9]+\))*)\$", r"Article \1", out, flags=re.IGNORECASE)
    return out


def _normalize_case_citations(text: str) -> str:
    """Ensure full party name appears in China Machine citation."""
    out = str(text or "")
    out = re.sub(
        r"\bChina Machine New Energy Corp\.?\s+v\.?\s+Jaguar Energy\s+LLC\b",
        "China Machine New Energy Corp v Jaguar Energy Guatemala LLC",
        out,
        flags=re.IGNORECASE,
    )
    out = re.sub(
        r"\bChina Machine\s+v\.?\s+Jaguar\s+(?=\[2020\]\s*SGCA\s*12)",
        "China Machine New Energy Corp v Jaguar Energy Guatemala LLC ",
        out,
        flags=re.IGNORECASE,
    )
    return out


def _day_word(n: int | None, hyphenated: bool = False) -> str:
    """Format exact singular/plural day labels ('1 calendar day' vs '2 calendar days')."""
    if n is None:
        return "calendar days"
    if hyphenated:
        return f"{n}-calendar-day"
    return f"{n} calendar day" if abs(n) == 1 else f"{n} calendar days"


def _polish_prose_text(text: str) -> str:
    """Normalize operators, singular/plural day(s), duplicate (illustrative), and ambiguous clauses."""
    out = str(text or "")
    if not out:
        return out
    # Replace ASCII/Unicode inequality operators with formal legal wording
    out = re.sub(r"(?:>=|≥)\s*(\d+)", r"at least \1", out)
    out = re.sub(r"(?:<=|≤)\s*(\d+)", r"at most \1", out)
    # Fix singular/plural calendar day(s) and day(s)
    def _fix_cal_days(m: re.Match) -> str:
        num_s = m.group(1)
        return f"{num_s} calendar day" if int(num_s) == 1 else f"{num_s} calendar days"
    def _fix_days(m: re.Match) -> str:
        num_s = m.group(1)
        return f"{num_s} day" if int(num_s) == 1 else f"{num_s} days"
    out = re.sub(r"\b(\d+)\s+calendar\s+day\(s\)", _fix_cal_days, out, flags=re.IGNORECASE)
    out = re.sub(r"\b(\d+)\s+day\(s\)", _fix_days, out, flags=re.IGNORECASE)
    out = re.sub(r"\b(\d+)\s+calendar\s+day\s+(delay|period|window|extension|overflow|adjournment)\b", r"\1-calendar-day \2", out, flags=re.IGNORECASE)
    # Collapse duplicate 'illustrative ... (illustrative)' within the same sentence/clause
    out = re.sub(
        r"\b(illustrative\s+[^.;:()]{2,70}?)\s*\(\s*illustrative\s*\)",
        r"\1",
        out,
        flags=re.IGNORECASE,
    )
    out = re.sub(
        r"\b(\d+-(?:day|calendar-day|hour))\s*\(\s*illustrative\s*\)([^.;:]{0,65}?)\(\s*illustrative\s*\)",
        r"\1\2 (illustrative)",
        out,
        flags=re.IGNORECASE,
    )
    out = re.sub(r"\(\s*illustrative\s*\)(?:\s*\(\s*illustrative\s*\))+", "(illustrative)", out, flags=re.IGNORECASE)
    # Disambiguate binding UNCITRAL Rules vs non-binding IBA Rules in Section 2 prose
    out = re.sub(
        r"The arbitration is governed by the UNCITRAL Arbitration Rules\s*(\(\d{4}\))?\s*and the IBA Rules on the Taking of Evidence\s*(\(\d{4}\))?,\s*which apply as non-binding guidance\.",
        lambda m: (
            f"The arbitration is governed by the UNCITRAL Arbitration Rules {m.group(1) or '(2021)'} (binding). "
            f"The IBA Rules on the Taking of Evidence {m.group(2) or '(2020)'} apply as non-binding guidance "
            "unless expressly adopted by the parties or a procedural order."
        ),
        out,
        flags=re.IGNORECASE,
    )
    # Clean trailing/double spaces before punctuation
    out = re.sub(r"\s{2,}", " ", out)
    out = re.sub(r"\s+([.,;:])", r"\1", out)
    return out.strip()


def _enforce_neutral_language(text: str, neutral_fallback: str = "") -> str:
    """Scrub directive/ranking wording to preserve neutral, unranked decision-support."""
    s = strip_stray_latex(str(text or "")).strip()
    if not s:
        return neutral_fallback
    stripped_core = s.rstrip(".!").strip().lower()
    if stripped_core in _STANDALONE_BIASED_LABELS and neutral_fallback:
        return neutral_fallback
    for pat, repl in _NEUTRAL_REPLACEMENTS:
        s = pat.sub(repl, s)
    return _polish_prose_text(s)


def _is_blank(value: object) -> bool:
    if value is None:
        return True
    if isinstance(value, (list, tuple, dict, set)):
        return len(value) == 0
    return str(value).strip().lower() in _BLANK_TOKENS


def _clean_text(value: object, fallback: str = "") -> str:
    if _is_blank(value):
        return fallback
    cleaned = re.sub(r"\s+", " ", str(value)).strip()
    cleaned = strip_stray_latex(cleaned)
    return _normalize_case_citations(cleaned)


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


def _extract_all_dates_from_text(text: str) -> set[date]:
    """Return all explicitly stated calendar dates found inside raw text.

    Also handles shared-year date lists (e.g. '23 Feb and 9 Mar 2027') and
    yearless 'DD Month' mentions ONLY when a single unambiguous year governs
    the line/paragraph or the entire document.
    """
    found: set[date] = set()
    s = str(text or "")
    for m in _ISO_DATE_RE.finditer(s):
        d = parse_flex_date(m.group(1))
        if d:
            found.add(d)
    for m in _MONTH_DATE_RE.finditer(s):
        d = parse_flex_date(m.group(0))
        if d:
            found.add(d)
    for m in _US_MONTH_DATE_RE.finditer(s):
        d = parse_flex_date(m.group(0))
        if d:
            found.add(d)
    for m in _SLASH_DATE_RE.finditer(s):
        d = parse_flex_date(m.group(0))
        if d:
            found.add(d)
    # Shared-year date lists: e.g. "23 Feb and 9 Mar 2027", "5 Jan, 23 Feb & 9 Mar 2027"
    for m in _PAIRED_SHARED_YEAR_RE.finditer(s):
        shared_year = m.group(4)
        for dm in _DAY_MONTH_RE.finditer(m.group(1)):
            d = parse_flex_date(f"{dm.group(1)} {dm.group(2)} {shared_year}")
            if d:
                found.add(d)
    # Yearless "DD Month" mentions: inherit ONLY when unambiguous
    doc_years = {d.year for d in found}
    for line in s.splitlines():
        if not line.strip():
            continue
        line_years = {int(y) for y in re.findall(r"\b(19\d{2}|20\d{2})\b", line)}
        inferred_year = None
        if len(line_years) == 1:
            inferred_year = next(iter(line_years))
        elif len(line_years) == 0 and len(doc_years) == 1:
            inferred_year = next(iter(doc_years))
        if inferred_year is not None:
            for dm in _DAY_MONTH_RE.finditer(line):
                d = parse_flex_date(f"{dm.group(1)} {dm.group(2)} {inferred_year}")
                if d:
                    found.add(d)
    return found


def _build_input_corpus(payload: dict) -> str:
    """Concatenate all user-supplied / extracted source text for grounding checks."""
    parts: list[str] = []
    for k in (
        "case_title",
        "stage",
        "original_deadline",
        "actual_submission_date",
        "hearing_date",
        "applicable_rules",
        "arbitration_seat",
        "issues_in_dispute",
        "submitting_party",
        "late_reason",
        "opposing_objection",
        "evidence_summary",
        "supporting_records_summary",
        "supporting_records_text",
        "source_document_text",
        "document_text",
    ):
        v = payload.get(k)
        if v:
            parts.append(str(v))
    for k in ("prior_extensions", "timeline_events"):
        val = payload.get(k)
        if val:
            parts.append(json.dumps(val, ensure_ascii=False))
    return "\n".join(parts)


def _extract_po_numbers(text: str) -> set[str]:
    nums: set[str] = set()
    for m in _PO_REF_RE.finditer(str(text or "")):
        num = m.group(1) or m.group(2)
        if num:
            nums.add(str(int(num)))
    return nums


def _filter_ungrounded_conflicts(conflicts: list[str], corpus: str) -> tuple[list[str], list[str]]:
    """Strip or flag conflict statements that cite PO numbers absent from the record."""
    known_pos = _extract_po_numbers(corpus)
    kept: list[str] = []
    warnings: list[str] = []
    for item in conflicts:
        item_pos = _extract_po_numbers(item)
        phantom_pos = sorted(item_pos - known_pos)
        if phantom_pos:
            lbl = ", ".join(f"PO{p}" for p in phantom_pos)
            warnings.append(
                f"Filtered ungrounded conflict reference citing {lbl}, which does not appear in the submitted record."
            )
            continue
        kept.append(item)
    return kept, warnings


def _extract_hearing_date(payload: dict) -> date | None:
    explicit = parse_flex_date(payload.get("hearing_date"))
    if explicit:
        return explicit
    for field in (
        "stage",
        "issues_in_dispute",
        "opposing_objection",
        "late_reason",
        "evidence_summary",
        "supporting_records_text",
        "source_document_text",
        "document_text",
    ):
        raw = str(payload.get(field) or "")
        if not raw:
            continue
        m = _HEARING_CONTEXT_RE.search(raw)
        if m:
            d = parse_flex_date(m.group(1))
            if d:
                return d
    # Handle relative hearing phrasing (e.g. "8 days before merits hearing")
    d_actual = parse_flex_date(payload.get("actual_submission_date"))
    if d_actual is not None:
        for field in ("stage", "opposing_objection", "late_reason", "evidence_summary"):
            raw = str(payload.get(field) or "")
            if not raw:
                continue
            rm = _RELATIVE_HEARING_RE.search(raw)
            if rm:
                days_ahead = int(rm.group(1))
                if 0 <= days_ahead <= 730:
                    return d_actual + timedelta(days=days_ahead)
    return None


def compute_timetable_conflict(
    actual_submission_date: str,
    rebuttal_days_needed: int | str | None,
    hearing_date: date | str | None,
) -> dict:
    """Deterministically check whether requested rebuttal days fit before the scheduled hearing."""
    d_actual = parse_flex_date(actual_submission_date)
    d_hearing = hearing_date if isinstance(hearing_date, date) else parse_flex_date(hearing_date)
    rebuttal_days = _parse_positive_int(rebuttal_days_needed, 7)

    if d_actual is None or d_hearing is None:
        return {
            "hearing_date": d_hearing.isoformat() if d_hearing else "",
            "actual_submission_date": d_actual.isoformat() if d_actual else str(actual_submission_date or "").strip(),
            "rebuttal_days_requested": rebuttal_days,
            "days_until_hearing": None,
            "rebuttal_end_date": (d_actual + timedelta(days=rebuttal_days)).isoformat() if d_actual else "",
            "rebuttal_overflow_days": None,
            "has_hearing_conflict": False,
            "status": "unknown",
            "summary": "No scheduled hearing date detected in the record; confirm rebuttal timing against the procedural calendar.",
        }

    days_until = (d_hearing - d_actual).days
    rebuttal_end = d_actual + timedelta(days=rebuttal_days)
    overflow = rebuttal_days - days_until

    if days_until < 0:
        status = "post_hearing"
        has_conflict = True
        summary = (
            f"TIMETABLE CONFLICT: Actual filing ({d_actual.isoformat()}) occurred "
            f"{_day_word(abs(days_until))} after the scheduled hearing ({d_hearing.isoformat()}). "
            f"A {rebuttal_days}-day rebuttal window would run to {rebuttal_end.isoformat()}."
        )
    elif overflow > 0:
        status = "conflict"
        has_conflict = True
        summary = (
            f"TIMETABLE CONFLICT: Actual filing ({d_actual.isoformat()}) is {_day_word(days_until)} "
            f"before the hearing ({d_hearing.isoformat()}). The requested {rebuttal_days}-day rebuttal window "
            f"runs to {rebuttal_end.isoformat()}, exceeding the hearing date by {_day_word(overflow)}. "
            f"Any admission with full {rebuttal_days}-day rebuttal requires adjourning the hearing by at least "
            f"{_day_word(overflow)} (plus tribunal review buffer) or shortening the rebuttal window."
        )
    elif overflow == 0:
        status = "tight"
        has_conflict = False
        summary = (
            f"TIGHT TIMETABLE: Actual filing ({d_actual.isoformat()}) is {_day_word(days_until)} before "
            f"the hearing ({d_hearing.isoformat()}). A {rebuttal_days}-day rebuttal window ends on the hearing date "
            f"itself ({rebuttal_end.isoformat()}), leaving 0 buffer days for tribunal/party review."
        )
    else:
        status = "fits"
        has_conflict = False
        summary = (
            f"Rebuttal fits before hearing: {_day_word(days_until)} remain from actual filing "
            f"({d_actual.isoformat()}) to hearing ({d_hearing.isoformat()}); a {rebuttal_days}-day rebuttal "
            f"ends {rebuttal_end.isoformat()}, leaving {_day_word(abs(overflow))} of pre-hearing buffer."
        )

    return {
        "hearing_date": d_hearing.isoformat(),
        "actual_submission_date": d_actual.isoformat(),
        "rebuttal_days_requested": rebuttal_days,
        "days_until_hearing": days_until,
        "rebuttal_end_date": rebuttal_end.isoformat(),
        "rebuttal_overflow_days": overflow,
        "has_hearing_conflict": has_conflict,
        "status": status,
        "summary": summary,
    }


def _fix_segment_day_wording(text: str, actual_days: int) -> str:
    """Fix exclusive-count wording bugs like 'this 5-day window' when segment spans 4 days."""
    s = str(text or "")
    def _repl(m: re.Match) -> str:
        prefix = m.group(1)
        stated = int(m.group(2))
        noun = m.group(3)
        if stated != actual_days:
            return f"{prefix}{actual_days}-day {noun}"
        return m.group(0)
    return re.sub(r"\b(this\s+|the\s+)(\d+)-day\s+(window|interval|period|segment)\b", _repl, s, flags=re.IGNORECASE)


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
    allowed_dates: set[date] | None = None,
    allowed_po_nums: set[str] | None = None,
) -> dict:
    """Deterministically reconcile delay segments and reject hallucinated split dates/PO refs."""
    d_orig = parse_flex_date(original_deadline)
    d_actual = parse_flex_date(actual_submission_date)
    dropped_ungrounded_segments = 0
    dropped_ungrounded_extensions = 0

    norm_ext: list[dict] = []
    ext_total = 0
    for ext in (prior_extensions or []):
        if not isinstance(ext, dict):
            continue
        order_lbl = _clean_text(ext.get("order"), "Prior procedural order")
        if allowed_po_nums is not None:
            ext_pos = _extract_po_numbers(order_lbl)
            if ext_pos and not (ext_pos <= allowed_po_nums):
                dropped_ungrounded_extensions += 1
                continue
        fd = parse_flex_date(ext.get("from_date"))
        td = parse_flex_date(ext.get("to_date"))
        if fd and td and td > fd:
            if allowed_dates and (fd not in allowed_dates or td not in allowed_dates):
                dropped_ungrounded_extensions += 1
                continue
            days = (td - fd).days
            ext_total += days
            norm_ext.append({
                "order": order_lbl,
                "from_date": fd.isoformat(),
                "to_date": td.isoformat(),
                "days": days,
                "note": _clean_text(ext.get("note"), ""),
            })
        elif isinstance(ext.get("days"), (int, float)) and int(ext["days"]) > 0 and not allowed_dates:
            days = int(ext["days"])
            ext_total += days
            norm_ext.append({
                "order": order_lbl,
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
            "has_dated_subsegments": False,
            "dropped_ungrounded_segments": dropped_ungrounded_segments,
            "dropped_ungrounded_extensions": dropped_ungrounded_extensions,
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
            "has_dated_subsegments": False,
            "dropped_ungrounded_segments": dropped_ungrounded_segments,
            "dropped_ungrounded_extensions": dropped_ungrounded_extensions,
        }

    # Include operative deadline & actual submission date in valid boundary dates
    valid_boundaries = set(allowed_dates) if allowed_dates else None
    if valid_boundaries is not None:
        valid_boundaries.add(d_orig)
        valid_boundaries.add(d_actual)

    raw_valid: list[dict] = []
    valid_statuses = {"explained", "needs_review", "unexplained"}
    for seg in (segments or []):
        if not isinstance(seg, dict):
            continue
        sd = parse_flex_date(seg.get("start_date"))
        ed = parse_flex_date(seg.get("end_date"))
        if sd is None or ed is None or ed <= sd:
            continue
        # Reject hallucinated intermediate split dates absent from the input record
        if valid_boundaries is not None and (sd not in valid_boundaries or ed not in valid_boundaries):
            dropped_ungrounded_segments += 1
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
        label = _clean_text(seg.get("label"), "Delay segment")
        ev_ref = _clean_text(seg.get("evidence_ref"), "Review supporting record")
        anote = _clean_text(seg.get("assessment_note"), "")
        if allowed_po_nums is not None:
            seg_pos = _extract_po_numbers(f"{label} {ev_ref} {anote}")
            if seg_pos and not (seg_pos <= allowed_po_nums):
                dropped_ungrounded_segments += 1
                continue
        raw_valid.append({
            "start": sd,
            "end": ed,
            "status": st,
            "label": label,
            "evidence_ref": ev_ref,
            "assessment_note": anote,
        })

    # Drop coarse full-span catch-all wrapper segments if strictly narrower valid segments exist
    has_narrow = any(not (s["start"] == d_orig and s["end"] == d_actual) for s in raw_valid)
    effective_segments = (
        [s for s in raw_valid if not (s["start"] == d_orig and s["end"] == d_actual)]
        if has_narrow
        else raw_valid
    )

    # Assign each calendar day bucket [d_orig + i, d_orig + i + 1) to prevent overlaps / double counting
    priority = {"explained": 2, "needs_review": 1, "unexplained": 3}
    day_assign: list[dict | None] = [None] * total_days
    for seg in sorted(effective_segments, key=lambda x: (x["start"], x["end"])):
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
            if dropped_ungrounded_segments > 0 and len(raw_valid) == 0:
                note = (
                    "No dated intermediate records were supplied in the input between the operative deadline "
                    "and actual filing date; the entire interval is kept unsplit pending primary-record verification."
                )
            else:
                note = "No corroborating dated record covers this interval; tribunal may request primary documentation."
            final_segments.append({
                "start_date": seg_start.isoformat(),
                "end_date": seg_end.isoformat(),
                "days": days,
                "status": "unexplained",
                "label": f"Unexplained / Unverified ({days} days)",
                "evidence_ref": "No dated intermediate corroborating record in submitted text",
                "assessment_note": note,
            })
        else:
            final_segments.append({
                "start_date": seg_start.isoformat(),
                "end_date": seg_end.isoformat(),
                "days": days,
                "status": cur["status"],
                "label": _fix_segment_day_wording(cur["label"], days),
                "evidence_ref": cur["evidence_ref"],
                "assessment_note": _fix_segment_day_wording(cur["assessment_note"], days),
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
        "has_dated_subsegments": len(raw_valid) > 0,
        "dropped_ungrounded_segments": dropped_ungrounded_segments,
        "dropped_ungrounded_extensions": dropped_ungrounded_extensions,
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
        current = md_match.group(1)
    if current.startswith(("http://", "https://")) and "](" not in current:
        return current.replace(" ", "%20")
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
        "- hearing_date (YYYY-MM-DD if explicitly stated, else \"\")\n"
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
        "- narrative_vs_record_conflicts (array of strings flagging discrepancies between party's explanation and objective Supporting records; cite ONLY PO numbers/dates literally present in text)\n"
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
                    "hearing_date",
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
    timetable_conflict: dict,
) -> str:
    """Self-contained v2.1 prompt enforcing neutrality, zero fabricated dates/POs, and legal accuracy."""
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
        "timetable_conflict_check": timetable_conflict,
        "issues_in_dispute": payload.get("issues_in_dispute", ""),
        "party_stated_late_reason": payload.get("late_reason", ""),
        "opposing_objection": payload.get("opposing_objection", ""),
        "evidence_summary": payload.get("evidence_summary", ""),
        "prior_extensions_hint": payload.get("prior_extensions", []),
        "timeline_events_hint": payload.get("timeline_events", []),
    }

    return f"""You are EviLens, a neutral AI procedural decision-support assistant for international arbitration tribunals.
{CORE_PRINCIPLE}

CRITICAL RULES (MANDATORY — VIOLATIONS FAIL AUDIT):
1. NO FABRICATED DATES, EXHIBITS, OR PROCEDURAL ORDERS:
   - Use ONLY dates, PO numbers (e.g., PO1, PO2), emails, logs, and exhibits that LITERALLY appear in the input below.
   - NEVER invent intermediate split dates (e.g., do NOT fabricate mid-delay dates just to break a 9-day delay into 4+5 days!). If NO dated intermediate records exist between operative_deadline and actual_submission_date, return ONE SINGLE segment covering [operative_deadline, actual_submission_date] with status "unexplained" (or "needs_review" if clearly documented as pending verification without a split date), and explain that no dated breakdown was provided.
   - Use exclusive day arithmetic: segment days = (end_date - start_date). NEVER write a contradictory "X-day window" label that differs from (end_date - start_date).
   - If no PO numbers exist in the input, do NOT mention "PO1", "PO2", or "Procedural Order 1/2" in conflicts or prior_extensions.
2. READ THE ENTIRE RECORD INCLUDING "SUPPORTING RECORDS" AT THE END. Do NOT rely only on "party_stated_late_reason". When the party's narrative genuinely conflicts with objective records present in the input, cite BOTH sides verbatim/accurately. If no objective supporting record contradicts the narrative, return an empty array [] for narrative_vs_record_conflicts.
3. STRICT NEUTRALITY — NO RANKING, NO RECOMMENDATIONS:
   - Present Options A, B, and C equally and neutrally without choosing, ranking, or favouring any option.
   - FORBIDDEN words/phrases when evaluating options or proposing measures: "recommended", "highly suitable", "preferred", "best option", "optimal", "ideal", "strongest fit", "well-suited", "most appropriate", "we recommend", "should choose".
   - In `suitability_assessment`, describe neutrally the *conditions/trade-offs* under which tribunals may consider that option (NOT whether you recommend it).
   - In `recommended_measures`, list *illustrative draft order elements if the tribunal independently elects this option*.
   - On costs, frame allocation neutrally as tribunal options (e.g., allocating incremental costs, reserving to the final award, or making no order) — do NOT declare costs "regardless of the final award outcome" as a default mandate.
4. PRECISE LEGAL TERMINOLOGY & CITATIONS:
   - UNCITRAL Arbitration Rules (2021) Art. 17(1): ALWAYS quote/paraphrase as **"reasonable opportunity"** — NEVER write "full opportunity" for Art. 17(1). Reserve "full opportunity" strictly for UNCITRAL Model Law / Singapore IAA (1994) First Schedule Art. 18.
   - Always cite the full case name: **China Machine New Energy Corp v Jaguar Energy Guatemala LLC [2020] SGCA 12** (include "Guatemala").
   - For **IBA Rules on the Taking of Evidence (2020)**: describe them accurately as non-binding soft-law guidance *unless* the parties or procedural order have expressly adopted them as binding rules.
   - Respect `applicability_tier`: NEVER treat LCIA Rules as binding in a UNCITRAL arbitration (comparative reference only). NEVER treat New York Convention Art. V(1)(b) as a tribunal admissibility rule (post-award enforcement-stage risk warning only).
   - DO NOT wrap legal citations in LaTeX `$...$` symbols (write `Art. 17(1)` and `Article V(1)(b)`, NEVER `$Art. 17(1)$` or `$V(1)(b)$`).
5. TIMETABLE & HEARING CONFLICT MATH:
   - Respect the exact `timetable_conflict_check` supplied in the intake JSON below. If `has_hearing_conflict` is true (e.g., requested rebuttal days > days until hearing), explicitly flag the exact day overflow inside Option B's `delay_timetable_impact` and `procedural_safeguards`, Option C's safeguards, and Sections 5 and 6 (stating that admitting with the full requested rebuttal requires adjourning the hearing or shortening the rebuttal window).
5b. ILLUSTRATIVE DEADLINES, NEUTRAL TONE & CLEAN FORMATTING:
   - Label any proposed or hypothetical deadline NOT explicitly stated in the case record (e.g., 48-hour cure period or an unrequested 7-day rebuttal window) with "(illustrative)" ONCE per clause — do NOT put both "illustrative" before the duration and "(illustrative)" after the end date.
   - Use neutral phrasing: write "unexplained/unverified" instead of "unexcused", "schedule impact" / "hearing schedule impact" instead of "disruption", and "at least N calendar days" instead of ">= N calendar day(s)".
   - In `four_factor_details.*.evidence_refs`, write concise human-readable legal labels (e.g., "Operative deadline: 2026-12-01", "Stated reason for delay"), NEVER raw JSON snake_case keys like `operative_deadline` or `party_stated_late_reason`.
   - In Section 2 prose, put binding rules (e.g., UNCITRAL Arbitration Rules) and non-binding guidance (e.g., IBA Rules unless adopted) in separate clear sentences so binding status is unambiguous.
   - In Section 6 prose, summarize draft order elements cleanly without pasting the raw uppercase `TIMETABLE CONFLICT:` alert block verbatim.
   - In Option C (`Conditional Admission`), always specify the consequence of non-compliance with any curative condition (e.g., failing which the late filing remains excluded).
6. ZERO BLANK CELLS IN SCENARIOS: Provide EXACTLY 3 options:
   - "Option A: Exclude Evidence"
   - "Option B: Admit with Rebuttal Window"
   - "Option C: Conditional Admission"
   Every single field must be non-empty, case-specific, and non-repetitive.
7. AUTHORITY APPLICATION TO THIS CASE: Evaluate ALL {len(auth_catalog)} authorities listed below by exact `id`, tying each provision distinctly to THIS filing's facts and timetable.
8. SELF-CONTAINED REPORT SECTIONS: Write complete analytical prose inside `report_sections` keys 1..7. NEVER write "See Section 02", "See Section 04", or similar cross-references. Use "Legal Authorities" (not "Case Authorities") in Section 4 prose because only one entry is case law.

CASE INTAKE RECORD:
{json.dumps(intake_summary, ensure_ascii=False, indent=2)}

SUPPORTING RECORDS (FULL TEXT):
{supporting_text or "(None separately supplied; see Full Document Text below if present.)"}

FULL DOCUMENT TEXT:
{source_doc or "(No raw document uploaded; analyze ONLY from the intake fields above — do NOT invent additional dates or PO numbers.)"}

AUTHORITY CATALOG (analyze ALL {len(auth_catalog)} entries by exact id):
{json.dumps(auth_catalog, ensure_ascii=False, indent=2)}

Return STRICT JSON matching this exact schema:
{{
  "delay_breakdown": {{
    "early_extension_sought": true/false/null,
    "prior_extensions": [
      {{"order": "Exact PO title from input only", "from_date": "YYYY-MM-DD", "to_date": "YYYY-MM-DD", "note": "..."}}
    ],
    "segments": [
      {{
        "start_date": "YYYY-MM-DD (must literally appear in input)",
        "end_date": "YYYY-MM-DD (must literally appear in input)",
        "status": "explained|needs_review|unexplained",
        "label": "short specific label",
        "evidence_ref": "exact dated record from input or 'No dated corroborating record supplied'",
        "assessment_note": "why this segment belongs in this status"
      }}
    ]
  }},
  "narrative_vs_record_conflicts": [
    "Specific conflict citing both the party's claim and a real contradicting record from input (or [] if none)"
  ],
  "duplicate_evidence_flags": [
    "Specific overlap with already-filed evidence (or [] if none)"
  ],
  "party_positions": {{
    "submitting_party_strongest_case": "fact-anchored paragraph",
    "opposing_party_strongest_case": "fact-anchored paragraph"
  }},
  "four_factor_balance": {{
    "reason_for_delay": "rich case-specific paragraph citing only real dates/records",
    "relevance_and_materiality": "rich case-specific paragraph citing specific issues/evidence/duplication",
    "prejudice_and_right_to_be_heard": "rich case-specific paragraph addressing rebuttal window, hearing conflict math, and due process",
    "procedural_efficiency": "rich case-specific paragraph addressing prior extensions (if any), timetable schedule impact, and costs"
  }},
  "four_factor_details": {{
    "reason_for_delay": {{"rating": "Strong|Mixed|Weak", "finding": "...", "evidence_refs": ["..."], "risk_gap": "..."}},
    "relevance_and_materiality": {{"rating": "High|Moderate|Low / Duplicative", "finding": "...", "evidence_refs": ["..."], "risk_gap": "..."}},
    "prejudice_and_right_to_be_heard": {{"rating": "High Risk|Moderate Risk|Manageable", "finding": "...", "evidence_refs": ["..."], "risk_gap": "..."}},
    "procedural_efficiency": {{"rating": "Low Schedule Impact|Moderate Schedule Impact|High Schedule Impact", "finding": "...", "evidence_refs": ["..."], "risk_gap": "..."}}
  }},
  "scenarios": [
    {{
      "option_name": "Option A: Exclude Evidence",
      "decision_summary": "...",
      "recommended_measures": "illustrative draft order elements if tribunal independently selects this option (neutral phrasing)",
      "article_18_fairness": "balance of equality and opportunity to present case (distinguish Art. 17(1) reasonable vs Art. 18 full opportunity)",
      "fairness_impact": "...",
      "delay_timetable_impact": "must cite exact timetable_conflict_check math when a hearing date is present",
      "efficiency_impact": "...",
      "cost_allocation": "neutral cost options (allocate, reserve to final award, or no order)",
      "prejudice_mitigation": "...",
      "procedural_safeguards": "concrete safeguards including hearing adjournment/shortened rebuttal when conflict exists",
      "party_rights_impact": "...",
      "additional_procedural_steps": "...",
      "key_risk_summary": "...",
      "key_risks": ["..."],
      "suitability_assessment": "neutral key trade-offs / factors tribunals weigh (NO 'recommended', 'highly suitable', 'preferred', or 'strongest fit')",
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
      "application_to_case": "specific analysis applying this provision to THIS case's exact facts & timetable (no LaTeX $ symbols)",
      "procedural_direction": "concrete neutral implication for tribunal consideration"
    }}
  ],
  "tribunal_questions": ["5-6 sharp case-specific questions grounded ONLY in facts present in the record"],
  "report_sections": {{
    "1_case_background": "complete self-contained narrative with only real dates/records and exact delay & hearing math",
    "2_applicable_arbitration_rules": "complete summary distinguishing binding rules, seat law, guidance (noting IBA applies as binding only if adopted), comparative rules, and enforcement warnings",
    "3_four_factor_analysis": "complete self-contained analysis of all 4 factors (NO 'See Section X')",
    "4_relevant_case_authorities": "complete self-contained summary of all 8 legal authorities applied to this case (NO 'See Section X'; call them Legal Authorities)",
    "5_comparison_of_procedural_options": "complete neutral unranked comparison of Options A, B, and C with exact trade-offs and hearing conflict math",
    "6_possible_procedural_measures": "neutral illustrative draft procedural order elements for each option without recommending B or C",
    "7_matters_requiring_human_consideration": "record gaps, manual legal checks needed, and human tribunal responsibility"
  }}
}}"""


def _build_fact_grounded_four_factors(
    payload: dict,
    delay: dict,
    conflicts: list[str],
    duplicates: list[str],
    timetable_conflict: dict,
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
    tt_note = f" {timetable_conflict['summary']}" if timetable_conflict.get("hearing_date") else ""

    return {
        "reason_for_delay": (
            f"For {title}, the filing arrived {total_d if total_d is not None else 'N/A'} calendar days past "
            f"the operative deadline ({delay.get('operative_deadline') or 'unspecified'} to "
            f"{delay.get('actual_submission_date') or 'unspecified'}). Objective breakdown shows "
            f"{_day_word(exp_d).replace('calendar ', '')} supported by documented external constraints, "
            f"{_day_word(rev_d).replace('calendar ', '')} requiring tribunal verification, and "
            f"{_day_word(unexp_d).replace('calendar ', '')} unexplained/unverified.{early_note} Stated reason: {late_reason}.{conflict_note}"
        ),
        "relevance_and_materiality": (
            f"The filing addresses: {evidence_summary}.{dup_note} The tribunal weighs whether this "
            f"evidence provides unique probative value on liability or quantum versus duplicating material "
            f"already on the record."
        ),
        "prejudice_and_right_to_be_heard": (
            f"Opposing party position: {objection}. Admitting the exhibit without sufficient response time "
            f"creates due-process risk; the requested {rebuttal_days}-day rebuttal window must be tested "
            f"against the technical/evidentiary burden of responding.{tt_note}"
        ),
        "procedural_efficiency": (
            f"Total post-deadline delay stands at {(_day_word(total_d) if total_d is not None else 'N/A')}, "
            f"with {unexp_d} unexplained/unverified {('day' if abs(unexp_d) == 1 else 'days')}.{ext_note}{tt_note} Evaluating hearing proximity, "
            f"review costs, and cost-allocation options helps assess timetable impact."
        ),
    }


def _normalize_four_factor_details(
    raw_details: object,
    ffb_text: dict,
    delay: dict,
    duplicates: list[str],
    timetable_conflict: dict,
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
    has_conflict = bool(timetable_conflict.get("has_hearing_conflict"))
    eff_rating = "High Schedule Impact" if (ext_d > 0 or unexp_d >= 15 or has_conflict) else "Moderate Schedule Impact"
    prej_rating = "High Risk" if has_conflict else "Moderate Risk"

    default_ratings = {
        "reason_for_delay": delay_rating,
        "relevance_and_materiality": rel_rating,
        "prejudice_and_right_to_be_heard": prej_rating,
        "procedural_efficiency": eff_rating,
    }
    out = {}
    for k, default_r in default_ratings.items():
        d = details.get(k) if isinstance(details.get(k), dict) else {}
        refs = d.get("evidence_refs") if isinstance(d.get("evidence_refs"), list) else []
        refs = [_clean_text(r) for r in refs if not _is_blank(r)]
        finding = _enforce_neutral_language(_clean_text(d.get("finding"), ffb_text[k]), ffb_text[k])
        if k in ("prejudice_and_right_to_be_heard", "procedural_efficiency") and has_conflict:
            overflow_str = f"{timetable_conflict['rebuttal_overflow_days']}"
            if overflow_str not in finding and "conflict" not in finding.lower():
                finding = f"{finding} {timetable_conflict['summary']}"
        out[k] = {
            "rating": _clean_text(d.get("rating"), default_r),
            "finding": finding,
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
    timetable_conflict: dict,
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
    has_h_conflict = bool(timetable_conflict.get("has_hearing_conflict"))
    overflow_d = timetable_conflict.get("rebuttal_overflow_days")
    h_date = timetable_conflict.get("hearing_date")
    days_until_h = timetable_conflict.get("days_until_hearing")

    d_lbl = f"{total_d} days" if total_d is not None else "reported delay"

    if has_h_conflict and h_date and overflow_d is not None:
        opt_b_delay = (
            f"Requested {rebuttal_days}-day rebuttal runs to {timetable_conflict['rebuttal_end_date']}, "
            f"exceeding the {h_date} hearing ({_day_word(days_until_h)} away) by {_day_word(overflow_d)}. "
            f"Full rebuttal requires adjourning the hearing by at least {_day_word(overflow_d)} "
            f"(plus review buffer) or shortening the rebuttal period."
        )
        opt_b_safeguards = (
            f"Resolve the {overflow_d}-day hearing conflict expressly: either adjourn the {h_date} hearing "
            f"by at least {_day_word(overflow_d)} or fix a compressed rebuttal deadline before hearing; restrict responsive "
            f"filings to newly raised points; confirm no further late exhibits without leave."
        )
        opt_c_delay = (
            f"Targeted response window must fit within the {_day_word(days_until_h)} before {h_date}, "
            f"or the hearing must be adjourned (full {rebuttal_days}-day rebuttal exceeds {h_date} by {_day_word(overflow_d)})."
        )
        opt_c_safeguards = (
            f"Specify exact admitted pages/issues, compressed response deadline fitting before {h_date} "
            f"(or confirm adjournment of at least {_day_word(overflow_d)}), cost direction options, and notice that future breaches risk exclusion."
        )
    else:
        opt_b_delay = (
            f"Adds at least {rebuttal_days} calendar days (potentially more if expert testing/rebuttal is needed); "
            "moderate schedule impact."
        )
        opt_b_safeguards = (
            "Fix firm, final rebuttal deadline; restrict responsive filings to matters newly raised; "
            "confirm no further late exhibits without leave."
        )
        opt_c_delay = (
            f"Contained slippage (~{rebuttal_days} calendar days or narrower targeted response) "
            "without reopening settled phases."
        )
        opt_c_safeguards = (
            "Specify exact admitted pages/clauses, response deadline, cost direction options, and "
            "explicit warning that future breaches risk exclusion."
        )

    fallback_templates = [
        {
            "option_name": "Option A: Exclude Evidence",
            "decision_summary": (
                f"Decline admission of the late filing submitted {d_lbl} after the operative deadline "
                f"({exp_d}d explained, {unexp_d}d unexplained/unverified)."
            ),
            "recommended_measures": (
                "Illustrative order elements if selected: issue a reasoned procedural order excluding the late exhibit, "
                f"recording operative deadlines and any prior extensions ({ext_d}d)."
            ),
            "article_18_fairness": (
                "Enforces equal adherence to deadlines; risk under Art. 18 (Model Law / SG IAA 'full opportunity') "
                "or Art. 17(1) (UNCITRAL 'reasonable opportunity') arises if exclusion prevents a party from presenting "
                "essential, non-duplicative evidence."
            ),
            "fairness_impact": (
                "Protects timetable certainty and the opposing party against late-stage surprise; "
                f"{'lower deprivation risk if overlapping evidence exists on record.' if dup_flag else 'heightened completeness scrutiny where no identical substitute is noted.'}"
            ),
            "delay_timetable_impact": "Zero schedule slippage; existing hearing milestones remain intact.",
            "efficiency_impact": "Preserves procedural economy; avoids reopening evidentiary or expert reply rounds.",
            "cost_allocation": (
                "No additional expert/rebuttal costs incurred; tribunal may allocate or reserve costs of the "
                "late-application exchange at its discretion."
            ),
            "prejudice_mitigation": "Eliminates late review burden and ambush risk for the opposing party.",
            "procedural_safeguards": (
                "Record clear factual findings on delay breakdown and explain why the existing record "
                "remains adequate to safeguard due-process defensibility."
            ),
            "party_rights_impact": (
                "Restricts the submitting party's supplemental record; weighed against substantive materiality "
                "and alternative evidence already filed."
            ),
            "additional_procedural_steps": (
                "Record ruling and underlying chronology in a concise procedural order."
            ),
            "key_risk_summary": (
                "Potential Art. V(1)(b) / setting-aside challenge if excluded material is central and irreplaceable."
                if not dup_flag
                else "Lower due-process risk given overlapping record evidence; verify exact scope match."
            ),
            "key_risks": [
                "Post-award challenge risk if evidence is indispensable to a core claim or defence.",
                "Perceived rigidity if a substantial portion of delay was objectively justified.",
            ],
            "suitability_assessment": (
                "Key trade-off: protects timetable integrity and avoids hearing schedule impact; tribunals weigh this "
                "option particularly where delay lacks verified support, prior extensions occurred, or exhibits duplicate the existing record."
            ),
            "supporting_anchors": [
                f"{rules} (time-limit & admissibility powers)",
                "IBA Rules on Evidence (2020), Art. 9.2 (non-binding guidance unless adopted as binding)",
            ],
            "exact_authority_mapping": {
                "legal_finding": f"Tribunal may exclude late filings to protect equality and procedural economy ({d_lbl} late; {unexp_d}d unexplained/unverified).",
                "supporting_authority": f"{rules}; IBA Rules (2020) Art. 9.2",
                "ai_explanation": f"Balances timetable discipline against due-process exposure in a {seat}-seated proceeding.",
                "verification_note": "Verify exact operative procedural order terms before ruling.",
            },
        },
        {
            "option_name": "Option B: Admit with Rebuttal Window",
            "decision_summary": (
                f"Admit the filing into the record and grant the opposing party a structured "
                f"{rebuttal_days}-day (or adjusted) response window."
            ),
            "recommended_measures": (
                f"Illustrative order elements if selected: admit the filing and issue an amended calendar granting "
                f"opposing counsel/experts a defined rebuttal window (requested: {rebuttal_days} calendar days)."
            ),
            "article_18_fairness": (
                "Preserves both parties' opportunity to present and answer the case under "
                "Art. 18 (SG IAA First Schedule 'full opportunity') and Art. 17(1) (UNCITRAL 'reasonable opportunity'), curing surprise."
            ),
            "fairness_impact": (
                "Broadens evidentiary completeness while giving the opposing party a defined right to answer; "
                "requires verifying whether the rebuttal window fits before the hearing."
            ),
            "delay_timetable_impact": opt_b_delay,
            "efficiency_impact": "Higher schedule impact due to supplemental reply cycle, potential hearing adjustment, and preparation costs.",
            "cost_allocation": (
                "Tribunal may consider allocating incremental review/rebuttal costs to the submitting party, "
                "reserving costs to the final award, or making no separate cost order."
            ),
            "prejudice_mitigation": (
                f"Addresses procedural surprise via dedicated rebuttal submission ({rebuttal_days}d requested) and "
                "opportunity for responsive expert comment."
            ),
            "procedural_safeguards": opt_b_safeguards,
            "party_rights_impact": (
                "Preserves the submitting party's evidentiary presentation and the opposing party's reply rights, "
                "at higher cost and timetable burden."
            ),
            "additional_procedural_steps": (
                "Consult parties on realistic rebuttal duration (checking hearing proximity) "
                "and amend the procedural timetable if necessary."
            ),
            "key_risk_summary": (
                f"Schedule collision ({overflow_d}d past {h_date} hearing) and risk of weakening deadline discipline if unexplained/unverified delay carries no cost scrutiny."
                if has_h_conflict
                else f"Schedule slippage before hearing and potential erosion of deadline discipline if {_day_word(unexp_d)} unexplained/unverified are not addressed."
            ),
            "key_risks": [
                (
                    f"Direct collision with {h_date} hearing ({rebuttal_days}d requested vs. {days_until_h}d remaining)."
                    if has_h_conflict
                    else "Downstream hearing schedule impact if opposing expert cannot respond within proposed window."
                ),
                "Potential erosion of procedural order credibility where unexplained delay goes unaddressed.",
            ],
            "suitability_assessment": (
                "Key trade-off: prioritises evidentiary completeness and natural-justice defensibility at the expense of "
                "timetable stability and review costs; tribunals examine hearing proximity and whether delay is substantiated."
            ),
            "supporting_anchors": [
                f"{rules} (reasonable opportunity to present case)",
                "Singapore IAA (1994) First Schedule, Art. 18 & Art. 19(2)" if "singapore" in seat.lower() else f"Seat law of {seat}",
            ],
            "exact_authority_mapping": {
                "legal_finding": f"Admission paired with structured rebuttal preserves equal treatment after a {d_lbl} late submission.",
                "supporting_authority": f"{rules}; " + ("Singapore IAA (1994) First Schedule Arts. 18 & 19(2); " if "singapore" in seat.lower() else "") + "China Machine New Energy Corp v Jaguar Energy Guatemala LLC [2020]\u00a0SGCA\u00a012; UNCITRAL Notes (2016/2023/2026) para.\u00a074",
                "ai_explanation": "Translates procedural-fairness protection into a bounded response deadline rather than open-ended delay.",
                "verification_note": "Confirm adequacy of proposed rebuttal days and check exact para. 74 wording in UNCITRAL Notes.",
            },
        },
        {
            "option_name": "Option C: Conditional Admission",
            "decision_summary": (
                "Admit the filing subject to tailored scope limits, fixed rebuttal parameters, "
                "and express cost/weight directions addressing late submission."
            ),
            "recommended_measures": (
                "Illustrative order elements if selected: admit discrete probative portions; fix a concise rebuttal window; "
                "address unexplained/unverified delay via cost reservation/allocation; specify that failure to satisfy conditions within the set deadline results in automatic exclusion; prohibit further supplemental filings without leave."
            ),
            "article_18_fairness": (
                "Balances both sides' rights — avoids outright deprivation while addressing unexplained/unverified delay "
                "and capping the opposing party's responsive burden."
            ),
            "fairness_impact": (
                f"Addresses tension between substantive materiality and delay conduct ({conflict_note})."
            ),
            "delay_timetable_impact": opt_c_delay,
            "efficiency_impact": (
                "Moderate schedule impact — lower than full reopening under Option B while capturing discrete contested evidence."
            ),
            "cost_allocation": (
                f"Tribunal may consider allocating incremental review costs to the submitting party, reserving costs to "
                f"the final award, or tying cost decisions to conduct ({unexp_d}d unexplained/unverified; {ext_d}d prior extensions)."
            ),
            "prejudice_mitigation": (
                "Caps scope strictly to identified disputed issues, sets focused rebuttal deadline, "
                "and notes weight may reflect lateness or unverified defects."
            ),
            "procedural_safeguards": opt_c_safeguards,
            "party_rights_impact": (
                "Preserves core probative material while containing opposing party's cost exposure "
                "and timetable schedule impact."
            ),
            "additional_procedural_steps": (
                "Draft targeted conditional order listing admitted scope, rebuttal window, cost direction options, "
                "and explanation request for unverified interval."
            ),
            "key_risk_summary": (
                "Potential satellite disputes over admitted scope boundaries and compliance with conditional deadlines/costs."
            ),
            "key_risks": [
                "Disagreements during hearing over whether cross-examination exceeds narrowed scope.",
                "Added complexity in tracking and allocating incremental review costs.",
            ],
            "suitability_assessment": (
                "Key trade-off: seeks a middle ground between exclusion and full admission; introduces drafting/monitoring "
                "complexity over scope limits and cost orders, weighed against mixed-delay records."
            ),
            "supporting_anchors": [
                f"{rules} (timetable discretion & admissibility/weight)",
                "China Machine New Energy Corp v Jaguar Energy Guatemala LLC [2020] SGCA 12",
            ],
            "exact_authority_mapping": {
                "legal_finding": "Targeted conditions and cost orders reconcile material-evidence admission with procedural discipline.",
                "supporting_authority": f"{rules}; " + ("Singapore IAA (1994) First Schedule Arts. 18 & 19(2); " if "singapore" in seat.lower() else "") + "China Machine New Energy Corp v Jaguar Energy Guatemala LLC [2020]\u00a0SGCA\u00a012; IBA Rules (2020) Art.\u00a09",
                "ai_explanation": "Operationalises proportionality where competing equities point against unconditioned admission or outright exclusion.",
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
            raw_val = _clean_text(src.get(k), tpl[k])
            merged[k] = _enforce_neutral_language(raw_val, neutral_fallback=tpl[k])

        if _is_blank(src.get("article_18_fairness")) and not _is_blank(src.get("fairness_impact")):
            merged["article_18_fairness"] = merged["fairness_impact"]
        if _is_blank(src.get("delay_timetable_impact")) and not _is_blank(src.get("efficiency_impact")):
            merged["delay_timetable_impact"] = merged["efficiency_impact"]

        # Enforce hearing conflict math deterministically in Option B and Option C
        if has_h_conflict and h_date and overflow_d is not None:
            if idx == 1:
                if f"{overflow_d}" not in merged["delay_timetable_impact"] and "adjourn" not in merged["delay_timetable_impact"].lower():
                    merged["delay_timetable_impact"] = f"{merged['delay_timetable_impact']} {opt_b_delay}"
                if "adjourn" not in merged["procedural_safeguards"].lower() and "shorten" not in merged["procedural_safeguards"].lower() and "compress" not in merged["procedural_safeguards"].lower():
                    merged["procedural_safeguards"] = f"{merged['procedural_safeguards']} Hearing conflict safeguard: adjourn {h_date} hearing by at least {_day_word(overflow_d)} or shorten the {rebuttal_days}-day rebuttal window."
            elif idx == 2:
                if "adjourn" not in merged["procedural_safeguards"].lower() and "shorten" not in merged["procedural_safeguards"].lower() and "compress" not in merged["procedural_safeguards"].lower() and f"{days_until_h}" not in merged["procedural_safeguards"]:
                    merged["procedural_safeguards"] = f"{merged['procedural_safeguards']} Fit rebuttal within {_day_word(days_until_h)} before {h_date} (or adjourn at least {_day_word(overflow_d)} if full {rebuttal_days}-day window is granted)."

        raw_risks = src.get("key_risks")
        if isinstance(raw_risks, list) and any(not _is_blank(r) for r in raw_risks):
            merged["key_risks"] = [_enforce_neutral_language(_clean_text(r)) for r in raw_risks if not _is_blank(r)]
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
            mk: _enforce_neutral_language(_clean_text(src_map.get(mk), tpl_map[mk]), tpl_map[mk])
            for mk in ("legal_finding", "supporting_authority", "ai_explanation", "verification_note")
        }
        # Guarantee full case name with Guatemala in China Machine mapping
        if "china machine" in merged["exact_authority_mapping"]["supporting_authority"].lower():
            merged["exact_authority_mapping"]["supporting_authority"] = _normalize_case_citations(
                merged["exact_authority_mapping"]["supporting_authority"]
            )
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
                f"Applies directly to {case_title} ({d_lbl} late: {exp_d}d explained, {unexp_d}d unexplained/unverified). "
                f"Guides whether granting a {rebuttal_days}-day rebuttal window preserves equality, a reasonable "
                f"opportunity to present the case, and avoids unnecessary delay/expense.{conflict_clause}"
            )
        if eid == "uncitral_2021_art_17_2_27_4":
            return (
                f"Governs deadline control (Art. 17(2)) and evidentiary admissibility/weight (Art. 27(4)) "
                f"for {ev_summary}. Prior extensions total {ext_d}d; tribunal weighs admissibility against "
                f"unexplained/unverified delay ({unexp_d}d).{dup_clause}"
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
                f"Non-binding guidance unless expressly adopted by the parties or procedural order as binding. "
                f"Provides structured criteria (materiality, burden, proportionality, procedural economy) "
                f"for evaluating {ev_summary} against {unexp_d}d unexplained/unverified delay.{dup_clause}"
            )
        if eid == "uncitral_notes_2016_2023_p74":
            return (
                f"Non-binding procedural checklist for managing the {d_lbl} late filing, testing whether "
                f"a {rebuttal_days}-day response window manages hearing schedule impact (2016 Notes para. 74; 2023 & 2026 additional notes adopted)."
            )
        if eid == "sgca_2020_12_china_machine":
            return (
                f"Supervisory-review benchmark for {case_title}: tests whether excluding or conditionally "
                f"admitting {ev_summary} (given {exp_d}d explained, {unexp_d}d unexplained/unverified, {ext_d}d prior extensions) "
                f"falls within what a fair-minded tribunal could reasonably order."
            )
        if eid == "nyc_1958_art_v_1_b":
            return (
                f"Post-award enforcement warning only (not an admissibility rule). Flags risk only if "
                f"ruling on {ev_summary} leaves a party unable to present a central, non-duplicative case "
                f"or answer newly admitted material."
            )
        return (
            f"Applied to {case_title} ({d_lbl} late: {exp_d}d explained, {unexp_d}d unexplained/unverified) "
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
            final_app = _enforce_neutral_language(raw_app)

        direction = _enforce_neutral_language(_clean_text(
            matched.get("procedural_direction"),
            f"Consider under {app_info['tier']} tier when structuring procedural order for {case_title}.",
        ))

        # Keep UNCITRAL Art. 17(1) terminology exact ("reasonable opportunity", NOT "full opportunity")
        if eid == "uncitral_2021_art_17_1":
            final_app = re.sub(r"\bfull\s+opportunity\b", "reasonable opportunity", final_app, flags=re.IGNORECASE)
            direction = re.sub(r"\bfull\s+opportunity\b", "reasonable opportunity", direction, flags=re.IGNORECASE)

        # Avoid asserting IBA Rules are unconditionally non-binding if rules mention IBA
        if eid == "iba_2020_art_9" and "iba" in rules_str.lower():
            if "unless" not in final_app.lower() and "adopted" in final_app.lower():
                final_app = re.sub(
                    r"non-binding\s+guidance\s+adopted\s+by\s+the\s+parties",
                    "guidance whose binding effect depends on whether the parties or an applicable procedural order adopted it as binding",
                    final_app,
                    flags=re.IGNORECASE,
                )

        normalized.append({
            "id": kb_entry["id"],
            "short_title": kb_entry["short_title"],
            "authority": _normalize_case_citations(kb_entry["authority"]),
            "relevant_provision": strip_stray_latex(kb_entry["relevant_provision"]),
            "legal_principle": strip_stray_latex(kb_entry["legal_principle"]),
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
    timetable_conflict: dict,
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
    tt_text = timetable_conflict.get("summary", "")

    auth_inline = " ".join(
        f"[{a['short_title']} — {a['applicability_tier']}] {a['application_to_case']}"
        for a in authorities
    )
    scen_inline = " ".join(
        f"{s['option_name']}: {s['decision_summary']} Fairness: {s['article_18_fairness']} "
        f"Delay/Timetable: {s['delay_timetable_impact']} Costs: {s['cost_allocation']} "
        f"Key Trade-offs: {s['suitability_assessment']}"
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
            f"Unexplained/Unverified: {delay.get('unexplained_days', 0)}d; Prior extensions: {delay.get('prior_extensions_days', 0)}d). "
            f"{tt_text} Evidence summary: {ev_sum} Timeline segments: {seg_text}. Conflicts: {conflict_text} Duplication: {dup_text}"
        ),
        "2_applicable_arbitration_rules": (
            f"Primary governing / seat authorities: {', '.join(primary_rules) or rules}. "
            f"Guidance (non-binding unless expressly adopted by the parties or procedural order as binding): "
            f"{', '.join(guidance_rules) or 'IBA Rules / UNCITRAL Notes'}. "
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
            "Illustrative draft procedural order elements for tribunal consideration (neutral, unranked): "
            "(A) Exclude the late exhibit with documented timetable reasoning; "
            f"(B) Admit subject to a defined rebuttal deadline (requested: {payload.get('rebuttal_days_needed', 7)} calendar days; "
            + (
                f"requires adjourning the {timetable_conflict['hearing_date']} hearing by at least {_day_word(timetable_conflict['rebuttal_overflow_days'])} (plus tribunal review buffer) or shortening the rebuttal window"
                if timetable_conflict.get('has_hearing_conflict') and timetable_conflict.get('hearing_date')
                else "confirm alignment with the scheduled hearing date"
            )
            + "); "
            "(C) Conditional admission limiting scope/issues, addressing cost allocation options (allocate, reserve to final award, or no order), "
            "and restricting further late filings without leave."
        ),
        "7_matters_requiring_human_consideration": (
            f"{CORE_PRINCIPLE} Manual verification items: verify exact rule/paragraph wording flagged as "
            "'Needs Manual Check', confirm primary record exhibits directly, and address tribunal questions: "
            + " ".join(questions[:3])
        ),
    }

    cleaned_sections = {}
    for k, default_v in defaults.items():
        val = _polish_prose_text(_usable(src.get(k)) or default_v)
        if k in ("5_comparison_of_procedural_options", "6_possible_procedural_measures", "3_four_factor_analysis"):
            val = _enforce_neutral_language(val, default_v)
        if k == "2_applicable_arbitration_rules":
            val = re.sub(
                r"non-binding\s+guidance\s+adopted\s+by\s+the\s+parties",
                "guidance (non-binding unless expressly adopted by the parties or procedural order as binding)",
                val,
                flags=re.IGNORECASE,
            )
        if k == "4_relevant_case_authorities":
            val = re.sub(r"\bRelevant\s+Case\s+Authorities\b", "Relevant Legal Authorities", val, flags=re.IGNORECASE)
        cleaned_sections[k] = val

    # Ensure timetable conflict alert is explicit in Section 1; keep Section 6 prose neutral without raw uppercase banner
    if timetable_conflict.get("has_hearing_conflict"):
        overflow_d = timetable_conflict.get("rebuttal_overflow_days")
        overflow_str = f"{overflow_d}"
        if overflow_str not in cleaned_sections["1_case_background"] or "conflict" not in cleaned_sections["1_case_background"].lower():
            cleaned_sections["1_case_background"] = f"{cleaned_sections['1_case_background']} {timetable_conflict['summary']}"
        if overflow_str not in cleaned_sections["6_possible_procedural_measures"]:
            h_date = timetable_conflict.get("hearing_date") or "scheduled hearing"
            cleaned_sections["6_possible_procedural_measures"] = (
                f"{cleaned_sections['6_possible_procedural_measures']} "
                f"Any order granting the full requested rebuttal window requires adjourning the {h_date} hearing "
                f"by at least {_day_word(overflow_d)} (plus tribunal review buffer) or shortening the rebuttal period."
            )

    # If delay breakdown dropped hallucinated sub-dates, replace stale LLM Section 1 segment narration with honest summary
    if delay.get("dropped_ungrounded_segments", 0) > 0:
        cleaned_sections["1_case_background"] = defaults["1_case_background"]

    return cleaned_sections


def _normalize_report(data: dict, model_name: str, payload: dict | None = None) -> dict:
    payload = payload or {}
    corpus = _build_input_corpus(payload)
    known_dates = _extract_all_dates_from_text(corpus)
    known_po_nums = _extract_po_numbers(corpus)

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
        allowed_dates=known_dates,
        allowed_po_nums=known_po_nums,
    )

    hearing_date = _extract_hearing_date(payload)
    timetable_conflict = compute_timetable_conflict(
        actual_submission_date=str(payload.get("actual_submission_date") or ""),
        rebuttal_days_needed=payload.get("rebuttal_days_needed", 7),
        hearing_date=hearing_date,
    )
    delay_breakdown["timetable_conflict"] = timetable_conflict

    raw_conflicts = [
        _clean_text(x)
        for x in (data.get("narrative_vs_record_conflicts") or payload.get("narrative_vs_record_conflicts") or [])
        if not _is_blank(x)
    ]
    conflicts, conflict_warnings = _filter_ungrounded_conflicts(raw_conflicts, corpus)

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
        "submitting_party_strongest_case": _enforce_neutral_language(_clean_text(
            positions.get("submitting_party_strongest_case"),
            f"{submitting_party} seeks admission based on its stated record ({late_reason}).",
        )),
        "opposing_party_strongest_case": _enforce_neutral_language(_clean_text(
            positions.get("opposing_party_strongest_case"),
            f"Opposing party objects on grounds including: {opposing_objection}.",
        )),
    }

    ffb_defaults = _build_fact_grounded_four_factors(payload, delay_breakdown, conflicts, duplicates, timetable_conflict)
    raw_ffb = data.get("four_factor_balance") if isinstance(data.get("four_factor_balance"), dict) else {}
    ffb: dict = {}
    for k, default_val in ffb_defaults.items():
        val = _clean_text(raw_ffb.get(k), "")
        if not val or "requires tribunal assessment based on the record" in val.lower():
            ffb[k] = default_val
        else:
            ffb[k] = _enforce_neutral_language(val, default_val)
    if timetable_conflict.get("has_hearing_conflict"):
        overflow_str = f"{timetable_conflict['rebuttal_overflow_days']}"
        for k in ("prejudice_and_right_to_be_heard", "procedural_efficiency"):
            if overflow_str not in ffb[k] and "conflict" not in ffb[k].lower():
                ffb[k] = f"{ffb[k]} {timetable_conflict['summary']}"

    ffb_details = _normalize_four_factor_details(
        data.get("four_factor_details"), ffb, delay_breakdown, duplicates, timetable_conflict
    )

    scenarios = _normalize_scenarios(
        data.get("scenarios"), payload, delay_breakdown, duplicates, conflicts, timetable_conflict
    )
    authorities = _normalize_authorities(
        data.get("authorities"), payload, delay_breakdown, conflicts, duplicates
    )

    raw_q = data.get("tribunal_questions") if isinstance(data.get("tribunal_questions"), list) else []
    merged_questions = [_clean_text(q) for q in raw_q if not _is_blank(q)]
    if timetable_conflict.get("has_hearing_conflict"):
        h_q = (
            f"Given the {_day_word(timetable_conflict['days_until_hearing'])} remaining before the "
            f"{timetable_conflict['hearing_date']} hearing versus the {timetable_conflict['rebuttal_days_requested']}-day "
            f"rebuttal requested (+{timetable_conflict['rebuttal_overflow_days']} day overflow), is the tribunal prepared "
            f"to adjourn the hearing or compress the rebuttal window if the evidence is admitted?"
        )
        if not any("adjourn" in q.lower() and "compress" in q.lower() for q in merged_questions):
            merged_questions.insert(0, h_q)

    required_q = (
        list(REQUIRED_TRIBUNAL_QUESTIONS.values())
        if isinstance(REQUIRED_TRIBUNAL_QUESTIONS, dict)
        else list(REQUIRED_TRIBUNAL_QUESTIONS or [])
    )
    _q_stopwords = {
        "the", "and", "for", "with", "that", "this", "from", "were", "was", "are",
        "did", "does", "can", "could", "would", "should", "will", "what", "which",
        "when", "where", "how", "why", "into", "about", "any", "has", "have", "had",
        "been", "being", "than", "then", "also", "its", "their", "party", "parties",
        "claimant", "respondent", "tribunal", "evidence", "record", "case", "filing",
        "submission", "applicable", "late", "before", "after", "prior",
    }

    def _q_tokens(text: str) -> set[str]:
        return {
            tok for tok in re.findall(r"[a-z]{3,}", text.lower())
            if tok not in _q_stopwords
        }

    def _q_topics(text: str) -> set[str]:
        low = text.lower()
        tags: set[str] = set()
        if any(k in low for k in (
            "unavailable", "prevented", "obstacle", "could not", "why was no",
            "why did", "retrieve", "obtain", "submit earlier", "before the",
            "prior to the", "advance notice", "deadline", "extension filed",
            "failure between", "verify", "maintenance record", "lab", "laboratory",
        )) and any(k in low for k in (
            "prevent", "unavail", "why", "notice", "obtain", "retrieve",
            "prior to", "before the", "failure", "written", "verif", "log",
        )):
            tags.add("unavailability_reason")
        if any(k in low for k in (
            "beyond", "reasonable control", "within", "force majeure",
            "subcontractor", "fault", "advance notice", "extension request",
            "maintenance", "written laboratory", "verify the",
        )):
            tags.add("control_verification")
        if any(k in low for k in (
            "prejudice", "incremental cost", "costs", "burden", "expense",
            "incur", "expert require", "cross-examination", "hearing start",
            "working days", "how many days", "prepare a responsive",
        )):
            tags.add("prejudice_or_cost")
        if any(k in low for k in (
            "rebuttal", "response time", "additional time", "how many days",
            "working days", "days does", "revised timetable", "minor adjustment",
            "hearing schedule", "compress", "adjourn", "cross-examination",
        )):
            tags.add("remedy_response_time")
        if any(k in low for k in (
            "disproportionate", "exclude", "exclusion", "material fact",
            "indispensable", "central issue", "core claim", "weight",
            "raw file", "primary test data", "fully attached", "complete review",
        )):
            tags.add("exclusion_materiality")
        return tags

    def _is_semantically_covered(candidate: str, existing: list[str]) -> bool:
        c_low = candidate.strip().lower()
        c_toks = _q_tokens(candidate)
        c_topics = _q_topics(candidate)
        # Canonical baseline mapping by exact phrase hints
        baseline_topic = None
        if "unavailable before" in c_low:
            baseline_topic = "unavailability_reason"
        elif "reasonable control" in c_low:
            baseline_topic = "control_verification"
        elif "materially prejudice" in c_low:
            baseline_topic = "prejudice_or_cost"
        elif "additional response time" in c_low:
            baseline_topic = "remedy_response_time"
        elif "exclusion disproportionately" in c_low:
            baseline_topic = "exclusion_materiality"

        for ex in existing:
            if ex.strip().lower() == c_low:
                return True
            if baseline_topic and baseline_topic in _q_topics(ex):
                return True
            ex_toks = _q_tokens(ex)
            if c_toks and ex_toks:
                overlap = len(c_toks & ex_toks) / min(len(c_toks), len(ex_toks))
                if overlap >= 0.65:
                    return True
        return False

    final_questions: list[str] = []
    for candidate in merged_questions:
        q_text = _clean_text(candidate, "")
        if q_text and not _is_semantically_covered(q_text, final_questions):
            final_questions.append(q_text)
    for candidate in required_q:
        q_text = _clean_text(candidate, "")
        if q_text and not _is_semantically_covered(q_text, final_questions):
            final_questions.append(q_text)

    report_sections = _build_self_contained_sections(
        data.get("report_sections"),
        payload,
        delay_breakdown,
        ffb,
        scenarios,
        authorities,
        conflicts,
        duplicates,
        final_questions,
        timetable_conflict,
    )

    calculated_delay_days = delay_breakdown.get("total_delay_days")
    if calculated_delay_days is None:
        calculated_delay_days = delay_breakdown.get("total_days")
    if calculated_delay_days is None:
        calculated_delay_days = compute_delay_days(
            str(payload.get("original_deadline") or ""),
            str(payload.get("actual_submission_date") or ""),
        )

    delay_warnings = (
        delay_breakdown.get("warnings")
        if isinstance(delay_breakdown.get("warnings"), list)
        else []
    )
    grounding_audit = {
        "conflict_warnings": conflict_warnings,
        "delay_warnings": delay_warnings,
        "known_dates_count": len(known_dates),
        "known_po_refs_count": len(known_po_nums),
        "unverified_conflicts_filtered": len(conflict_warnings),
        "dropped_ungrounded_segments": delay_breakdown.get("dropped_ungrounded_segments", 0),
        "dropped_ungrounded_extensions": delay_breakdown.get("dropped_ungrounded_extensions", 0),
    }

    return {
        "product_title": PRODUCT_TITLE,
        "core_principle": CORE_PRINCIPLE,
        "disclaimer": NEUTRAL_DISCLAIMER,
        "kb_version": KB_VERSION,
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        "model_used": model_name,
        "calculated_delay_days": calculated_delay_days,
        "delay_breakdown": delay_breakdown,
        "timetable_conflict": timetable_conflict,
        "grounding_audit": grounding_audit,
        "narrative_vs_record_conflicts": conflicts,
        "duplicate_evidence_flags": duplicates,
        "party_positions": positions,
        "four_factor_balance": ffb,
        "four_factor_details": ffb_details,
        "scenarios": scenarios,
        "authorities": authorities,
        "tribunal_questions": final_questions,
        "report_sections": report_sections,
    }


def analyze_late_evidence(payload: dict, api_key: str | None = None) -> dict:
    """Run full EviLens procedural assessment with model fallback and deterministic normalization."""
    payload = dict(payload or {})
    key = (api_key or os.getenv("GEMINI_API_KEY") or os.getenv(
        "GOOGLE_API_KEY"
    ) or "").strip()
    if not key:
        raise ValueError(
            "Gemini API key is missing. Please provide an API key in the configuration panel or set GEMINI_API_KEY."
        )

    baseline_delay_days = compute_delay_days(
        str(payload.get("original_deadline") or ""),
        str(payload.get("actual_submission_date") or ""),
    )
    hearing_date = _extract_hearing_date(payload)
    timetable_conflict = compute_timetable_conflict(
        actual_submission_date=str(payload.get("actual_submission_date") or ""),
        rebuttal_days_needed=payload.get("rebuttal_days_needed", 7),
        hearing_date=hearing_date,
    )

    raw_auths = (
        payload.get("authorities") or EVIDENCE_AUTHORITIES or VERIFIED_AUTHORITIES
    )
    prompt_authorities = list(raw_auths.values()) if isinstance(
        raw_auths,
        dict
    ) else list(raw_auths or [])

    prompt = _build_v2_assessment_prompt(
        payload=payload,
        authorities=prompt_authorities,
        baseline_delay_days=baseline_delay_days,
        timetable_conflict=timetable_conflict,
    )

    client = genai.Client(api_key=key)
    models = list(DEEP_ANALYSIS_MODELS or [])
    if not models:
        raise RuntimeError(
            "DEEP_ANALYSIS_MODELS is empty; no Gemini model is configured."
        )

    last_err: Exception | None = None
    for model_name in models:
        try:
            response = _generate_with_retry(
                client=client,
                model_name=model_name,
                prompt=prompt,
                retries_per_model=1,
                base_delay_sec=1.0,
            )
            raw_text = (getattr(response, "text", None) or "").strip()
            if not raw_text:
                raise ValueError(f"Empty response from model {model_name}.")
            parsed = _extract_json_object(raw_text)
            return _normalize_report(parsed, model_name=model_name, payload=payload)
        except Exception as exc:
            last_err = exc

    raise RuntimeError(f"All Gemini analysis models failed. Last error: {last_err}") from last_err