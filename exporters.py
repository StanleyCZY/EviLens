"""Self-contained Markdown, JSON, and ReportLab PDF exporters for EviLens."""

from __future__ import annotations

import io
import json
import os
import re
from xml.sax.saxutils import escape as xml_escape
from evidence_review import executive_summary

from reportlab.graphics.shapes import Drawing, Rect, String
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_LEFT, TA_RIGHT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.lib.utils import ImageReader
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas as pdf_canvas
from reportlab.platypus import (
    Image,
    KeepTogether,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

# ---------------------------------------------------------------------------
# Color palette (Executive Legal Navy / Slate / Gold)
# ---------------------------------------------------------------------------
NAVY = colors.HexColor("#0F2342")
NAVY_MID = colors.HexColor("#1E3A5F")
ACCENT_BLUE = colors.HexColor("#1D4ED8")
GOLD = colors.HexColor("#B5944E")
SLATE_TEXT = colors.HexColor("#1F2937")
MUTED_TEXT = colors.HexColor("#4B5563")
BORDER_COLOR = colors.HexColor("#CBD5E1")
LIGHT_BG = colors.HexColor("#F8FAFC")
TINT_BLUE = colors.HexColor("#EFF6FF")
TINT_GREEN = colors.HexColor("#ECFDF5")
GREEN = colors.HexColor("#15803D")
TINT_AMBER = colors.HexColor("#FFFBEB")
AMBER = colors.HexColor("#B45309")
TINT_RED = colors.HexColor("#FEF2F2")
RED = colors.HexColor("#B91C1C")
SLATE_BAR = colors.HexColor("#94A3B8")
WHITE = colors.white

_CROSS_REF_RE = re.compile(r"\bsee\s+section\s+0?\d\b", flags=re.IGNORECASE)
_UTC_RE = re.compile(r"(?:\bUTC\b|\bGMT\b|Z\s*$|[+-]00:?00\s*$)", flags=re.IGNORECASE)
_BLANK_TOKENS = {"", "n/a", "na", "none", "null", "tbd", "-", "—", "--"}

_FONT_CACHE: dict[str, str | bool] | None = None

_WINANSI_REPLACEMENTS = {
    "\u2192": "->",    # →
    "\u2190": "<-",    # ←
    "\u2194": "<->",   # ↔
    "\u2265": ">=",    # ≥
    "\u2264": "<=",    # ≤
    "\u2260": "!=",    # ≠
    "\u2713": "[OK]",  # ✓
    "\u2714": "[OK]",  # ✔
    "\u2717": "[X]",   # ✗
    "\u2718": "[X]",   # ✘
    "\u2022": "*",     # •
    "\u00a0": " ",     # non-breaking space
    "\u200b": "",      # zero-width space
}

_LATEX_LEGAL_PATTERNS = (
    re.compile(r"\$((?:Art(?:icle)?\.?|Rule|Sec(?:tion)?\.?|Para\.?|Clause|Sch\.?)\s*[^$\n]{1,28}[;:,]?)\$", re.IGNORECASE),
    re.compile(r"\$([IVX]+\(\d+\)(?:\([a-z0-9]+\))+[;:,]?)\$"),
    re.compile(r"\$(\d+(?:\.\d+)?(?:\([a-z0-9]+\))+[;:,]?)\$", re.IGNORECASE),
    re.compile(r"\$([0-9]+(?:\.[0-9]+)?\([a-z0-9]+\)(?:\s*(?:&|and|,|-)\s*[0-9]+(?:\.[0-9]+)?\([a-z0-9]+\))+[;:,]?)\$", re.IGNORECASE),
)

_NEUTRAL_REPLACEMENTS = (
    (re.compile(r"\brecommended\s+concrete\s+procedural\s+measures\b", re.IGNORECASE), "illustrative procedural measures"),
    (re.compile(r"\brecommended\s+measures\b", re.IGNORECASE), "illustrative measures"),
    (re.compile(r"\bhighly\s+suitable\b", re.IGNORECASE), "one option tribunals may consider"),
    (re.compile(r"\b(?:is|are)\s+strongly\s+recommended\b", re.IGNORECASE), "may be considered"),
    (re.compile(r"\b(?:is|are)\s+recommended\b", re.IGNORECASE), "may be considered"),
    (re.compile(r"\brecommended\b", re.IGNORECASE), "illustrative"),
    (re.compile(r"\bpreferred\s+option\b", re.IGNORECASE), "option for tribunal consideration"),
    (re.compile(r"\boptimal\s+option\b", re.IGNORECASE), "option for tribunal consideration"),
    (re.compile(r"\bbest\s+option\b", re.IGNORECASE), "option for tribunal consideration"),
    (re.compile(r"\bstrongest\s+fit\b", re.IGNORECASE), "commonly considered"),
    (re.compile(r"\bwell-suited\b", re.IGNORECASE), "frequently examined"),
    (re.compile(r"\bregardless\s+of\s+the\s+final\s+award\s+outcome\b", re.IGNORECASE), "subject to the tribunal's cost discretion (including reserving costs to the final award)"),
    (re.compile(r"\bsingle\s+unexcused\s+segment\b", re.IGNORECASE), "single unexplained / unverified segment"),
    (re.compile(r"\bunexcused\s+nature\s+of\b", re.IGNORECASE), "unexplained / unverified status of"),
    (re.compile(r"\bunexcused\b", re.IGNORECASE), "unexplained/unverified"),
)


def _strip_stray_latex(text: str) -> str:
    """Remove accidental LaTeX $...$ around legal citations while preserving currency amounts."""
    out = str(text or "")
    for pat in _LATEX_LEGAL_PATTERNS:
        out = pat.sub(r"\1", out)
    out = re.sub(r"\bArt\.?\s*\$(\d+(?:\(\d+\))*[a-z]?)\$", r"Art. \1", out, flags=re.IGNORECASE)
    out = re.sub(r"\bArticle\s+\$([IVX\d]+(?:\([a-z0-9]+\))*)\$", r"Article \1", out, flags=re.IGNORECASE)
    return out


def _normalize_citation(text: str) -> str:
    out = _strip_stray_latex(text)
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


def _polish_prose(text: str) -> str:
    """Normalize operators, singular/plural day(s), duplicate (illustrative), and ambiguous clauses."""
    out = str(text or "")
    if not out:
        return out
    out = re.sub(r"(?:>=|≥)\s*(\d+)", r"at least \1", out)
    out = re.sub(r"(?:<=|≤)\s*(\d+)", r"at most \1", out)
    out = re.sub(
        r"\b(\d+)\s+calendar\s+day\(s\)",
        lambda m: f"{m.group(1)} calendar day" if int(m.group(1)) == 1 else f"{m.group(1)} calendar days",
        out,
        flags=re.IGNORECASE,
    )
    out = re.sub(
        r"\b(\d+)\s+day\(s\)",
        lambda m: f"{m.group(1)} day" if int(m.group(1)) == 1 else f"{m.group(1)} days",
        out,
        flags=re.IGNORECASE,
    )
    out = re.sub(
        r"\b(\d+)\s+calendar\s+day\s+(delay|period|window|extension|overflow|adjournment)\b",
        r"\1-calendar-day \2",
        out,
        flags=re.IGNORECASE,
    )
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
    out = re.sub(r"[ \t]{2,}", " ", out)
    out = re.sub(r"\s+([.,;:])", r"\1", out)
    return out.strip()


def _scrub_neutral(text: str) -> str:
    s = _normalize_citation(text)
    for pat, repl in _NEUTRAL_REPLACEMENTS:
        s = pat.sub(repl, s)
    return _polish_prose(s)


# ---------------------------------------------------------------------------
# Font discovery (Unicode TTF first, safe Helvetica fallback)
# ---------------------------------------------------------------------------
def _register_pdf_fonts() -> dict[str, str | bool]:
    global _FONT_CACHE
    if _FONT_CACHE is not None:
        return _FONT_CACHE

    base_dir = os.path.dirname(os.path.abspath(__file__)) if "__file__" in globals() else os.getcwd()
    candidates = [
        (
            "EviLensSans",
            os.path.join(base_dir, "fonts", "DejaVuSans.ttf"),
            os.path.join(base_dir, "fonts", "DejaVuSans-Bold.ttf"),
            os.path.join(base_dir, "fonts", "DejaVuSans-Oblique.ttf"),
            os.path.join(base_dir, "fonts", "DejaVuSans-BoldOblique.ttf"),
        ),
        (
            "EviLensDejaVu",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Oblique.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-BoldOblique.ttf",
        ),
        (
            "EviLensArial",
            r"C:\Windows\Fonts\arial.ttf",
            r"C:\Windows\Fonts\arialbd.ttf",
            r"C:\Windows\Fonts\ariali.ttf",
            r"C:\Windows\Fonts\arialbi.ttf",
        ),
    ]

    for fam, reg, bold, ital, bi in candidates:
        if os.path.isfile(reg) and os.path.isfile(bold):
            try:
                pdfmetrics.registerFont(TTFont(fam, reg))
                pdfmetrics.registerFont(TTFont(f"{fam}-Bold", bold))
                ital_name = f"{fam}-Italic" if os.path.isfile(ital) else fam
                if os.path.isfile(ital):
                    pdfmetrics.registerFont(TTFont(ital_name, ital))
                bi_name = f"{fam}-BoldItalic" if os.path.isfile(bi) else f"{fam}-Bold"
                if os.path.isfile(bi):
                    pdfmetrics.registerFont(TTFont(bi_name, bi))
                pdfmetrics.registerFontFamily(
                    fam,
                    normal=fam,
                    bold=f"{fam}-Bold",
                    italic=ital_name,
                    boldItalic=bi_name,
                )
                _FONT_CACHE = {
                    "normal": fam,
                    "bold": f"{fam}-Bold",
                    "italic": ital_name,
                    "bold_italic": bi_name,
                    "unicode": True,
                }
                return _FONT_CACHE
            except Exception:
                continue

    _FONT_CACHE = {
        "normal": "Helvetica",
        "bold": "Helvetica-Bold",
        "italic": "Helvetica-Oblique",
        "bold_italic": "Helvetica-BoldOblique",
        "unicode": False,
    }
    return _FONT_CACHE


def _sanitize_for_font(text: str, is_unicode: bool) -> str:
    s = _strip_stray_latex(str(text or ""))
    s = s.replace("\u200b", "")
    if not is_unicode:
        s = s.replace("\u00a0", " ")
        for src, dst in _WINANSI_REPLACEMENTS.items():
            s = s.replace(src, dst)
        s = s.encode("cp1252", errors="replace").decode("cp1252")
    return s


def _p_esc(value: object, is_unicode: bool = True) -> str:
    """Escape dynamic text for ReportLab Paragraph XML markup."""
    cleaned = _sanitize_for_font("" if value is None else str(value), is_unicode)
    cleaned = xml_escape(cleaned, {'"': "&quot;", "'": "&#x27;"})
    if is_unicode:
        cleaned = cleaned.replace("\u00a0", "&nbsp;")
    return cleaned.replace("\r\n", "\n").replace("\n", "<br/>")


def _md_cell(value: object, fallback: str = "Record review required.") -> str:
    text = _non_blank(value, fallback)
    return text.replace("|", "\\|").replace("\r\n", " ").replace("\n", " ")


def _is_blank(value: object) -> bool:
    if value is None:
        return True
    if isinstance(value, (list, tuple, dict, set)):
        return len(value) == 0
    return str(value).strip().lower() in _BLANK_TOKENS


def _non_blank(value: object, fallback: str) -> str:
    if isinstance(value, (bool, dict, list, tuple, set)) or _is_blank(value):
        return fallback
    return _normalize_citation(re.sub(r"\s+", " ", str(value)).strip())


def _end_period(text: str) -> str:
    return text.rstrip().rstrip(".") + "." if text.strip() else ""


def _scrub_cross_ref(value: object, fallback: str) -> str:
    text = _non_blank(value, "")
    if not text or _CROSS_REF_RE.search(text):
        return fallback
    return text


def _safe_url(value: object) -> str:
    s = str(value or "").strip()
    m = re.match(r"^\[[^\]]+\]\((https?://[^)\s]+)\)$", s)
    if m:
        s = m.group(1)
    if s.startswith(("http://", "https://")) and "](" not in s:
        return s.replace(" ", "%20")
    return ""


def _safe_int(value: object, default: int | None = 0) -> int | None:
    """Safely convert strings/floats/ints to int without crashing on blanks or invalid values."""
    if value is None or isinstance(value, bool):
        return default
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(round(value))
    s = str(value).strip()
    if s.lower() in _BLANK_TOKENS:
        return default
    try:
        return int(round(float(s)))
    except ValueError:
        return default


def _generated_label(generated_at: str) -> str:
    """Label the timestamp as UTC only when the value explicitly indicates UTC/GMT/Z/+00:00."""
    return "Generated (UTC)" if _UTC_RE.search(str(generated_at or "").strip()) else "Generated"


_AUDIT_KEY_LABELS = {
    "conflict_warnings": "Conflict Warnings",
    "delay_warnings": "Delay Warnings",
    "known_dates_count": "Known Record Dates",
    "known_po_refs_count": "Known Procedural Order Refs",
    "unverified_conflicts_filtered": "Unverified Conflicts Filtered",
    "dropped_ungrounded_segments": "Dropped Ungrounded Segments",
    "dropped_ungrounded_extensions": "Dropped Ungrounded Extensions",
}


def _humanize_key(key: object) -> str:
    raw = str(key or "").strip()
    if raw in _AUDIT_KEY_LABELS:
        return _AUDIT_KEY_LABELS[raw]
    return raw.replace("_", " ").strip().title() or "Audit Item"


def _format_audit_value(val: object) -> str:
    if isinstance(val, bool):
        return "Yes" if val else "No"
    if isinstance(val, (int, float)):
        return str(val)
    if isinstance(val, (list, tuple)):
        items = [_format_audit_value(x) for x in val if not _is_blank(x)]
        return "; ".join(items) if items else "None"
    if isinstance(val, dict):
        pairs = [
            f"{_humanize_key(k)}: {_format_audit_value(v)}"
            for k, v in val.items()
            if not _is_blank(v)
        ]
        return "; ".join(pairs) if pairs else "None"
    return _non_blank(val, "")


def _normalize_grounding_audit(audit: object) -> list[tuple[str, str]]:
    """Normalize grounding_audit (dict, list, or string) into ordered (label, value) rows."""
    if _is_blank(audit):
        return []
    rows: list[tuple[str, str]] = []
    if isinstance(audit, dict):
        for k, v in audit.items():
            if k not in ("conflict_warnings", "delay_warnings"):
                continue
            if v is None or (isinstance(v, (list, tuple, dict, set)) and len(v) == 0):
                continue
            formatted = _format_audit_value(v)
            if str(k) == "known_po_refs_count" and (v == 0 or str(v).strip() == "0"):
                formatted = "0 (no procedural order supplied in record)"
            if formatted:
                rows.append((_humanize_key(k), formatted))
    elif isinstance(audit, (list, tuple)):
        for idx, item in enumerate(audit, 1):
            if _is_blank(item):
                continue
            formatted = _format_audit_value(item)
            if formatted:
                rows.append((f"Check {idx}", formatted))
    else:
        text = _non_blank(audit, "")
        if text:
            rows.append(("Audit Summary", text))
    return rows


def _default_option_name(idx: int) -> str:
    if idx < len(_SCENARIO_DEFAULTS):
        return _SCENARIO_DEFAULTS[idx]
    if idx < 26:
        return f"Option {chr(65 + idx)}: Additional Option"
    return f"Option {idx + 1}: Additional Option"


def _chunk_scenarios(scenarios: list[dict], max_per_table: int = 3) -> list[tuple[int, list[dict]]]:
    """Keep up to 4 options side-by-side; split 5+ options into readable table chunks."""
    n = len(scenarios)
    if n <= 4:
        return [(0, scenarios)] if n else []
    return [(i, scenarios[i : i + max_per_table]) for i in range(0, n, max_per_table)]


# ---------------------------------------------------------------------------
# Shared data extraction & normalization (works on minimal or rich dicts)
# ---------------------------------------------------------------------------
_FACTOR_META = (
    ("reason_for_delay", "1. Reason for Delay"),
    ("relevance_and_materiality", "2. Relevance & Materiality"),
    ("prejudice_and_right_to_be_heard", "3. Prejudice & Right to Be Heard"),
    ("procedural_efficiency", "4. Procedural Efficiency"),
)

_SCENARIO_DEFAULTS = (
    "Option A: Exclude Evidence",
    "Option B: Admit with Rebuttal Window",
    "Option C: Conditional Admission",
)

_SCENARIO_ROWS = (
    ("decision_summary", "Decision Summary", "Procedural ruling option for tribunal consideration."),
    ("article_18_fairness", "Fairness & Opportunity to Be Heard", "Balance equality and opportunity to present case (Art. 17(1) UNCITRAL 'reasonable' / Art. 18 SG IAA & Model Law 'full')."),
    ("delay_timetable_impact", "Delay & Timetable Impact", "Assess hearing proximity, rebuttal overflow, and schedule adjustment."),
    ("cost_allocation", "Cost Allocation Options", "Consider allocating incremental costs, reserving to final award, or making no order."),
    ("prejudice_mitigation", "Prejudice Mitigation", "Measures addressing procedural surprise or burden."),
    ("procedural_safeguards", "Procedural Safeguards", "Fixed scope limits, firm deadlines, adjournment checks, and leave requirements."),
    ("key_risk_summary", "Key Risks", "Monitor due-process exposure vs. timetable integrity."),
    ("suitability_assessment", "Key Trade-offs / When Considered", "Neutral factors tribunals weigh against delay breakdown, materiality, and record overlaps."),
)


def _extract_bundle(report: dict, payload: dict) -> dict:
    report = report or {}
    payload = payload or {}
    sections = report.get("report_sections") or {}

    delay = report.get("delay_breakdown") or {}
    has_delay = bool(delay) or report.get("calculated_delay_days") is not None
    raw_total_d = delay.get("total_delay_days")
    if raw_total_d is None:
        raw_total_d = report.get("calculated_delay_days")
    total_d = _safe_int(raw_total_d, default=None)
    exp_d = max(0, _safe_int(delay.get("explained_days"), default=0) or 0)
    rev_d = max(0, _safe_int(delay.get("needs_review_days"), default=0) or 0)
    unexp_d = max(0, _safe_int(delay.get("unexplained_days"), default=0) or 0)
    ext_d = max(0, _safe_int(delay.get("prior_extensions_days"), default=0) or 0)
    segments = [s for s in (delay.get("segments") or []) if isinstance(s, dict)]
    prior_exts = [e for e in (delay.get("prior_extensions") or []) if isinstance(e, dict)]
    early_ext = delay.get("early_extension_sought")

    timetable_conflict = report.get("timetable_conflict") or delay.get("timetable_conflict") or {}
    grounding_audit = report.get("grounding_audit") or {}
    grounding_audit_rows = _normalize_grounding_audit(grounding_audit)

    conflicts = [
        _non_blank(c, "") for c in (report.get("narrative_vs_record_conflicts") or []) if not _is_blank(c)
    ]
    duplicates = [
        _non_blank(d, "") for d in (report.get("duplicate_evidence_flags") or []) if not _is_blank(d)
    ]

    pos = report.get("party_positions") or {}
    submitting_party = _non_blank(payload.get("submitting_party"), "Submitting party")
    opposing_party = _non_blank(payload.get("opposing_party"), "")
    if not opposing_party:
        _sub_low = submitting_party.strip().lower()
        _sub_core = re.sub(r"\s*\((?:claimant|respondent)\)\s*", "", _sub_low, flags=re.IGNORECASE).strip()
        _opp_role = "Respondent" if "claimant" in _sub_low else ("Claimant" if "respondent" in _sub_low else "")
        _ct_raw = _non_blank(payload.get("case_title"), "")
        _ct_head = re.split(r"\s+[—–-]\s+", _ct_raw, maxsplit=1)[0]
        _m_vs = re.split(r"\s+(?:v\.?|vs\.?)\s+", _ct_head, maxsplit=1, flags=re.IGNORECASE)
        if len(_m_vs) == 2:
            _p1, _p2 = _m_vs[0].strip(), _m_vs[1].strip()
            if _sub_core and _sub_core in _p1.lower():
                opposing_party = f"{_p2} ({_opp_role})" if _opp_role and _opp_role.lower() not in _p2.lower() else _p2
            elif _sub_core and _sub_core in _p2.lower():
                opposing_party = f"{_p1} ({_opp_role})" if _opp_role and _opp_role.lower() not in _p1.lower() else _p1
        if not opposing_party and _opp_role:
            opposing_party = _opp_role
    has_positions = bool(pos) or (not _is_blank(payload.get("late_reason")) or not _is_blank(payload.get("opposing_objection")))
    sub_case = _non_blank(
        pos.get("submitting_party_strongest_case"),
        _end_period(f"{submitting_party} requests admission based on: {_non_blank(payload.get('late_reason'), 'its filed explanation')}"),
    )
    opp_case = _non_blank(
        pos.get("opposing_party_strongest_case"),
        _end_period(f"Opposing party objects on grounds including: {_non_blank(payload.get('opposing_objection'), 'timetable prejudice and review costs')}"),
    )

    ffb = report.get("four_factor_balance") or {}
    ffb_details = report.get("four_factor_details") or {}
    has_factors = bool(ffb) or bool(ffb_details)
    factors = []
    if has_factors:
        for key, label in _FACTOR_META:
            det = ffb_details.get(key) if isinstance(ffb_details.get(key), dict) else {}
            finding = _scrub_neutral(_non_blank(det.get("finding") or ffb.get(key), f"Tribunal evaluation required for {label}."))
            rating = _non_blank(det.get("rating"), "Needs Tribunal Weighting")
            _ev_ref_labels = {
                "operative_deadline": "Operative deadline",
                "actual_submission_date": "Actual filing date",
                "party_stated_late_reason": "Stated reason for delay",
                "late_reason": "Stated reason for delay",
                "evidence_summary": "Evidence summary",
                "issues_in_dispute": "Issues in dispute",
                "timetable_conflict_check": "Timetable conflict check",
                "opposing_objection": "Opposing party objection",
                "hearing_date": "Hearing date",
                "rebuttal_end_date": "Rebuttal end date",
                "prior_extensions": "Prior extensions",
            }
            def _humanize_ev_ref(item: str) -> str:
                if ":" in item:
                    k_raw, rest = item.split(":", 1)
                    k_clean = k_raw.strip().lower()
                    if k_clean in _ev_ref_labels:
                        return f"{_ev_ref_labels[k_clean]}: {rest.strip()}"
                item_clean = item.strip().lower()
                if item_clean in _ev_ref_labels:
                    return _ev_ref_labels[item_clean]
                return re.sub(r"\b(" + "|".join(_ev_ref_labels.keys()) + r")\b", lambda m: _ev_ref_labels[m.group(1).lower()], item, flags=re.IGNORECASE)

            refs = det.get("evidence_refs") if isinstance(det.get("evidence_refs"), list) else []
            refs_clean = [_humanize_ev_ref(_non_blank(r, "")) for r in refs if not _is_blank(r)]
            refs_text = "; ".join(refs_clean) if refs_clean else "Primary filing record & supporting exhibits"
            risk_gap = _non_blank(det.get("risk_gap"), "Verify underlying exhibit timestamps directly.")
            factors.append({
                "key": key,
                "label": label,
                "rating": rating,
                "finding": finding,
                "evidence_refs": refs_text,
                "evidence_reference_ids": det.get("evidence_reference_ids") or [],
                "risk_gap": risk_gap,
            })

    authorities = []
    for a in (report.get("authorities") or []):
        if not isinstance(a, dict):
            continue
        title = _non_blank(a.get("short_title") or a.get("authority"), "Legal Authority")
        app_case = _scrub_neutral(_non_blank(
            a.get("application_to_case") or a.get("application"),
            "Apply to the filing chronology, evidentiary materiality, and procedural economy.",
        ))
        direction = _scrub_neutral(_non_blank(
            a.get("procedural_direction"),
            "Consider neutrally alongside competing party rights and timetable constraints.",
        ))
        if "uncitral" in title.lower() and "17(1)" in str(a.get("relevant_provision", "")):
            app_case = re.sub(r"\bfull\s+opportunity\b", "reasonable opportunity", app_case, flags=re.IGNORECASE)
            direction = re.sub(r"\bfull\s+opportunity\b", "reasonable opportunity", direction, flags=re.IGNORECASE)
        authorities.append({
            "short_title": title,
            "authority": _non_blank(a.get("authority"), title),
            "relevant_provision": _non_blank(a.get("relevant_provision"), "Relevant procedural provision"),
            "applicability_tier": _non_blank(a.get("applicability_tier"), "Procedural Reference"),
            "binding_status": _non_blank(a.get("binding_status"), "Check applicability to rules and seat"),
            "verification_status": _non_blank(a.get("verification_status"), "Needs Manual Check"),
            "legal_principle": _non_blank(a.get("legal_principle"), "Governing or contextual procedural principle."),
            "authority_excerpt": str(a.get("authority_excerpt") or ""),
            "excerpt_locator": str(a.get("excerpt_locator") or ""),
            "source_verified_on": str(a.get("source_verified_on") or ""),
            "application_to_case": app_case,
            "procedural_direction": direction,
            "source": _safe_url(a.get("source")),
            "scope_type": _non_blank(a.get("scope_type"), "guidance"),
            "is_primary": bool(a.get("is_primary", True)),
        })

    raw_scenarios = report.get("scenarios") if isinstance(report.get("scenarios"), list) else []
    valid_raw_scenarios = [s for s in raw_scenarios if isinstance(s, dict)]
    has_scenarios = len(valid_raw_scenarios) > 0
    scenarios = []
    if has_scenarios:
        scenario_count = max(len(_SCENARIO_DEFAULTS), len(valid_raw_scenarios)) if len(valid_raw_scenarios) <= 3 else len(valid_raw_scenarios)
        for idx in range(scenario_count):
            default_name = _default_option_name(idx)
            src = valid_raw_scenarios[idx] if idx < len(valid_raw_scenarios) else {}
            mapping = src.get("exact_authority_mapping") if isinstance(src.get("exact_authority_mapping"), dict) else {}
            risks_raw = src.get("key_risks") if isinstance(src.get("key_risks"), list) else []
            risks_clean = [_scrub_neutral(_non_blank(r, "")) for r in risks_raw if not _is_blank(r)]
            anchors_raw = src.get("supporting_anchors") if isinstance(src.get("supporting_anchors"), list) else []
            anchors_clean = [_non_blank(r, "") for r in anchors_raw if not _is_blank(r)]
            scenarios.append({
                "option_name": _non_blank(src.get("option_name"), default_name),
                "decision_summary": _scrub_neutral(_non_blank(
                    src.get("decision_summary") or src.get("recommended_measures"),
                    f"Procedural option under {default_name}.",
                )),
                "recommended_measures": _scrub_neutral(_non_blank(
                    src.get("recommended_measures") or src.get("decision_summary"),
                    f"Illustrative draft order elements implementing {default_name}.",
                )),
                "article_18_fairness": _scrub_neutral(_non_blank(
                    src.get("article_18_fairness") or src.get("fairness_impact"),
                    "Balance equality and opportunity to present and respond.",
                )),
                "delay_timetable_impact": _scrub_neutral(_non_blank(
                    src.get("delay_timetable_impact") or src.get("efficiency_impact"),
                    "Assess hearing schedule impact and response time requirements.",
                )),
                "cost_allocation": _scrub_neutral(_non_blank(
                    src.get("cost_allocation"),
                    "Consider allocating incremental costs, reserving to the final award, or making no order.",
                )),
                "prejudice_mitigation": _scrub_neutral(_non_blank(
                    src.get("prejudice_mitigation"),
                    "Apply structured rebuttal deadline or scope limits to contain surprise.",
                )),
                "procedural_safeguards": _scrub_neutral(_non_blank(
                    src.get("procedural_safeguards") or src.get("additional_procedural_steps"),
                    "Record ruling basis, firm deadlines, and leave requirements for future filings.",
                )),
                "additional_procedural_steps": _scrub_neutral(_non_blank(
                    src.get("additional_procedural_steps") or src.get("procedural_safeguards"),
                    "Issue procedural order detailing timetable and cost directions.",
                )),
                "key_risk_summary": (lambda _s, _rs: (
                    _end_period(
                        _scrub_neutral(
                            _s + (
                                (lambda _uniq: (" Key specifics: " + "; ".join(_uniq) if _uniq else ""))(
                                    [
                                        r for r in _rs
                                        if (
                                            len(set(re.findall(r"[a-z0-9]+", r.lower())) & set(re.findall(r"[a-z0-9]+", _s.lower())))
                                            / max(1, len(set(re.findall(r"[a-z0-9]+", r.lower()))))
                                        ) < 0.45
                                    ]
                                )
                            )
                        )
                    )
                ))(
                    _end_period(
                        _non_blank(
                            src.get("key_risk_summary"),
                            "; ".join(risks_clean) if risks_clean else "Review due-process exposure against timetable discipline.",
                        )
                    ),
                    risks_clean if src.get("key_risk_summary") else [],
                ),
                "key_risks": risks_clean or ["Confirm due-process and schedule risk prior to issuing order."],
                "suitability_assessment": _scrub_neutral(_non_blank(
                    src.get("suitability_assessment"),
                    "Key trade-offs evaluated neutrally against total delay, explanation quality, and materiality.",
                )),
                "supporting_anchors": anchors_clean or ["Applicable rules & seat law"],
                "mapping": {
                    "legal_finding": _scrub_neutral(_non_blank(mapping.get("legal_finding"), "Weigh admissibility, fairness, and efficiency.")),
                    "supporting_authority": _normalize_citation(_non_blank(mapping.get("supporting_authority"), "Applicable rules & seat statute")),
                    "ai_explanation": _scrub_neutral(_non_blank(mapping.get("ai_explanation"), "Links procedural discretion to case chronology.")),
                    "verification_note": _scrub_neutral(_non_blank(mapping.get("verification_note"), "Verify primary rule wording before order.")),
                },
            })

    questions = [_non_blank(q, "") for q in (report.get("tribunal_questions") or []) if not _is_blank(q)]

    case_title = _non_blank(payload.get("case_title"), "Late Evidence Procedural Assessment")
    op_deadline = _non_blank(delay.get("operative_deadline") or payload.get("original_deadline"), "Not specified")
    actual_sub = _non_blank(delay.get("actual_submission_date") or payload.get("actual_submission_date"), "Not specified")
    rules = _non_blank(payload.get("applicable_rules"), "Not specified")
    seat = _non_blank(payload.get("arbitration_seat"), "Not specified")
    stage = _non_blank(payload.get("stage"), "Documentary evidence submission")
    rebuttal_req = payload.get("rebuttal_days_needed")
    rebuttal_label = (
        f"{rebuttal_req} calendar days"
        if rebuttal_req is not None and str(rebuttal_req).strip() != ""
        else "Not specified"
    )
    d_label = f"{total_d} calendar days" if total_d is not None else "Not calculated"

    sec1_default = (
        f"{case_title} involves a late {stage.lower()} filed by {submitting_party} under {rules} "
        f"(seat: {seat}). Operative deadline: {op_deadline}; actual filing: {actual_sub}."
    )
    if has_delay:
        sec1_default += (
            f" Total delay: {d_label} (explained: {exp_d}d, needs review: {rev_d}d, "
            f"unexplained/unverified: {unexp_d}d, prior extensions: {ext_d}d)."
        )
    sec2_default = (
        f"Governing rules recorded: {rules}. Seat of arbitration: {seat}. "
        "Separating binding rules and seat statutes from guidance (non-binding unless adopted as binding), "
        "comparative rules, and post-award enforcement warnings preserves legal accuracy."
    )
    sec3_default = (
        " ".join(f"{f['label']} ({f['rating']}): {f['finding']}" for f in factors)
        if factors
        else "Four-factor balancing details were not separately populated in this report payload."
    )
    sec4_default = (
        "All referenced procedural rules, statutes, soft-law guidance, case law, and enforcement "
        "warnings are mapped directly to this filing in the legal authority analysis cards below."
        if authorities
        else "No structured authority cards were provided in this report payload; verify cited rules manually."
    )
    sec5_default = (
        "Procedural options ("
        + ", ".join(s["option_name"] for s in scenarios)
        + ") are presented neutrally without ranking for tribunal deliberation."
        if scenarios
        else "No structured option-comparison matrix was provided in this report payload."
    )
    sec6_default = (
        "If issuing a procedural order, illustrative elements include documenting the delay chronology, "
        f"defining the scope of admitted or excluded exhibits, setting any rebuttal period (requested: {rebuttal_label}), "
        "and addressing cost allocation options."
    )
    sec7_default = (
        "Human tribunal members retain sole authority to verify primary exhibits, confirm rule citations "
        "marked 'Needs Manual Check', and determine the final procedural order."
    )

    _sec6_raw = _scrub_neutral(_scrub_cross_ref(sections.get("6_possible_procedural_measures"), sec6_default))
    _sec6_raw = re.sub(r"\s*TIMETABLE CONFLICT:[^\n]*$", "", _sec6_raw, flags=re.IGNORECASE).strip()
    clean_sections = {
        "1_case_background": _polish_prose(_scrub_cross_ref(sections.get("1_case_background"), sec1_default)),
        "2_applicable_arbitration_rules": _polish_prose(_scrub_cross_ref(sections.get("2_applicable_arbitration_rules"), sec2_default)),
        "3_four_factor_analysis": _scrub_neutral(_scrub_cross_ref(sections.get("3_four_factor_analysis"), sec3_default)),
        "4_relevant_case_authorities": _polish_prose(_scrub_cross_ref(sections.get("4_relevant_case_authorities"), sec4_default)),
        "5_comparison_of_procedural_options": _scrub_neutral(_scrub_cross_ref(sections.get("5_comparison_of_procedural_options"), sec5_default)),
        "6_possible_procedural_measures": _end_period(_sec6_raw),
        "7_matters_requiring_human_consideration": _polish_prose(_scrub_cross_ref(sections.get("7_matters_requiring_human_consideration"), sec7_default)),
    }

    early_ext_label = (
        "Yes (requested before deadline)"
        if early_ext is True
        else ("No (not requested before deadline)" if early_ext is False else "Not specified in record")
    )

    return {
        "executive_summary": report.get("executive_summary") or executive_summary(report),
        "assessment_date": _non_blank(report.get("assessment_date"), "Not specified"),
        "assessment_mode": _non_blank(report.get("assessment_mode"), "Not specified"),
        "rebuttal_requested_by": _non_blank(report.get("rebuttal_requested_by"), "Requester not confirmed"),
        "evidence_reference_index": report.get("evidence_references") or {},
        "human_review": report.get("human_review") or {},
        "product_title": _non_blank(report.get("product_title"), "EviLens — Arbitral Procedural Decision-Support"),
        "core_principle": _non_blank(
            report.get("core_principle"),
            "EviLens is not an AI Arbitrator. It is an AI Procedural Decision-Support Assistant; the final decision rests with the tribunal.",
        ),
        "disclaimer": _non_blank(
            report.get("disclaimer"),
            "Neutral decision-support only. Verify cited legal texts and primary exhibits independently before issuing any procedural order.",
        ),
        "generated_at": _non_blank(report.get("generated_at"), "Timestamp unavailable"),
        "generated_label": _generated_label(_non_blank(report.get("generated_at"), "Timestamp unavailable")),
        "model_used": _non_blank(report.get("model_used"), "Unspecified"),
        "kb_version": _non_blank(report.get("kb_version"), "—"),
        "case_title": case_title,
        "stage": stage,
        "submitting_party": submitting_party,
        "opposing_party": opposing_party,
        "operative_deadline": op_deadline,
        "actual_submission_date": actual_sub,
        "has_delay": has_delay,
        "total_delay_days": total_d,
        "total_delay_label": d_label,
        "explained_days": exp_d,
        "needs_review_days": rev_d,
        "unexplained_days": unexp_d,
        "prior_extensions_days": ext_d,
        "prior_extensions": prior_exts,
        "early_extension_label": early_ext_label,
        "segments": segments,
        "timetable_conflict": timetable_conflict,
        "grounding_audit": grounding_audit,
        "grounding_audit_rows": grounding_audit_rows,
        "rules": rules,
        "seat": seat,
        "rebuttal_label": rebuttal_label,
        "issues_in_dispute": _non_blank(payload.get("issues_in_dispute"), ""),
        "evidence_summary": _non_blank(payload.get("evidence_summary"), ""),
        "conflicts": conflicts,
        "duplicates": duplicates,
        "has_positions": has_positions,
        "sub_case": sub_case,
        "opp_case": opp_case,
        "factors": factors,
        "authorities": authorities,
        "scenarios": scenarios,
        "questions": questions,
        "sections": clean_sections,
    }


def _group_rules_tiers(authorities: list[dict]) -> list[tuple[str, str, str]]:
    """Group Section 2 summary table rows by applicability tier."""
    buckets: dict[str, list[dict]] = {}
    for a in authorities:
        buckets.setdefault(a["applicability_tier"], []).append(a)
    order = [
        "Direct / Core Applicable",
        "Direct / Seat Law (Lex Arbitri)",
        "Supporting Case Law (Seat)",
        "Non-Binding Guidance",
        "Persuasive / Comparative Case Law",
        "Comparative Reference Only",
        "Downstream Enforcement Warning Only",
    ]
    rows: list[tuple[str, str, str]] = []
    seen = set()
    for tier in order + list(buckets.keys()):
        if tier in seen or tier not in buckets:
            continue
        seen.add(tier)
        items = buckets[tier]
        names = "; ".join(i["short_title"] for i in items)
        distinct_bindings = list(dict.fromkeys(i["binding_status"] for i in items))
        if len(distinct_bindings) > 1:
            binding = "; ".join(f"{i['short_title'].split(' — ')[0]}: {i['binding_status']}" for i in items)
        else:
            binding = distinct_bindings[0] if distinct_bindings else ""
        rows.append((tier, names, binding))
    return rows


# ---------------------------------------------------------------------------
# 1. Self-contained Markdown exporter
# ---------------------------------------------------------------------------
def build_markdown_report(report: dict, payload: dict) -> str:
    b = _extract_bundle(report, payload)
    tt = b["timetable_conflict"]
    delay_line = (
        f"- **Total Delay:** {b['total_delay_label']} "
        f"(Explained: {b['explained_days']}d | Needs Review: {b['needs_review_days']}d | "
        f"Unexplained/Unverified: {b['unexplained_days']}d | Prior Extensions: {b['prior_extensions_days']}d)"
        if b["has_delay"]
        else f"- **Total Delay:** {b['total_delay_label']}"
    )
    lines = [
        f"# {b['product_title']} — Procedural Assessment Report",
        "",
        f"> {b['core_principle']}",
        "",
        "## Executive Summary",
        f"- **Assessment Date:** {b['assessment_date']} | **Mode:** {b['assessment_mode']}",
        delay_line,
        f"- **Record Conflict:** {b['executive_summary']['record_conflict']}",
        f"- **Hearing Conflict:** {b['executive_summary']['hearing_conflict']}",
        f"- **Rebuttal Requested By:** {b['rebuttal_requested_by']}",
        *["- " + f for f in b["executive_summary"]["key_findings"]],
        "",
        f"- **Case Title:** {b['case_title']}",
        f"- **Stage / Submitting Party:** {b['stage']} / {b['submitting_party']}",
        f"- **Operative Deadline / Actual Filing:** {b['operative_deadline']} / {b['actual_submission_date']}",
        f"- **Rules / Seat:** {b['rules']} / {b['seat']}",
        f"- **Rebuttal Window Requested:** {b['rebuttal_label']}",
        f"- **Early Extension Sought:** {b['early_extension_label']}",
        f"- **{b['generated_label']}:** {b['generated_at']} | **Model:** {b['model_used']} | **KB:** {b['kb_version']}",
        "",
        "---",
        "",
        "## 1. Case Background, Delay Breakdown & Record Conflicts",
        b["sections"]["1_case_background"],
    ]

    if b["issues_in_dispute"]:
        lines.extend(["", f"**Issues in Dispute:** {b['issues_in_dispute']}"])
    if b["evidence_summary"]:
        lines.extend(["", f"**Evidence Summary:** {b['evidence_summary']}"])

    if tt:
        lines.extend(["", f"**Hearing Timetable Check:** {tt.get('summary', '')}"])

    def _md_refs(ids, fallback):
        return ", ".join(f"[{rid}](#{rid.lower()})" for rid in ids if rid in b["evidence_reference_index"]) or _md_cell(fallback)

    if b["segments"]:
        lines.extend([
            "",
            "### Delay Breakdown Timeline",
            "| Date Range | Days | Status | Label | Objective Evidence Reference | Assessment Note |",
            "| :--- | :---: | :---: | :--- | :--- | :--- |",
        ])
        for seg in b["segments"]:
            lines.append(
                f"| {_md_cell(seg.get('start_date'))} to {_md_cell(seg.get('end_date'))} "
                f"| {_md_cell(seg.get('days', 0), '0')} "
                f"| {_md_cell(str(seg.get('status', '')).replace('_', ' ').title())} "
                f"| {_md_cell(seg.get('label'))} "
                f"| {_md_refs([r['id'] for r in seg.get('evidence_references', [])], seg.get('evidence_ref'))} "
                f"| {_md_cell(seg.get('assessment_note'), 'Review record.')} |"
            )

    if b["prior_extensions"]:
        lines.extend([
            "",
            "### Recorded Prior Extensions (Separate from Current Delay)",
            "| Order | From | To | Days | Note |",
            "| :--- | :---: | :---: | :---: | :--- |",
        ])
        for ext in b["prior_extensions"]:
            lines.append(
                f"| {_md_cell(ext.get('order'))} | {_md_cell(ext.get('from_date'))} "
                f"| {_md_cell(ext.get('to_date'))} | {_md_cell(ext.get('days', 0), '0')} | {_md_cell(ext.get('note'), 'Prior extension recorded.')} |"
            )

    if b["conflicts"] or b["duplicates"]:
        lines.extend(["", "### Narrative vs. Objective Record Conflicts"])
        if b["conflicts"]:
            lines.extend(f"- {c}" for c in b["conflicts"])
        else:
            lines.append("- No direct conflict flagged between party narrative and objective supporting records.")
        lines.extend(["", "### Duplicate / Overlapping Evidence Check"])
        if b["duplicates"]:
            lines.extend(f"- {d}" for d in b["duplicates"])
        else:
            lines.append("- No duplicate or overlapping prior exhibit flagged.")

    if b["has_positions"]:
        lines.extend([
            "",
            "### Strongest Party Positions",
            f"| Submitting Party: {_md_cell(b['submitting_party'])} | "
            + (f"Opposing Party: {_md_cell(b['opposing_party'])}" if b.get("opposing_party") else "Opposing Party")
            + " |",
            "| :--- | :--- |",
            f"| {_md_cell(b['sub_case'])} | {_md_cell(b['opp_case'])} |",
        ])

    lines.extend([
        "",
        "---",
        "",
        "## 2. Applicable Arbitration Rules & Legal Framework",
        b["sections"]["2_applicable_arbitration_rules"],
    ])
    tier_rows = _group_rules_tiers(b["authorities"])
    if tier_rows:
        lines.extend([
            "",
            "| Applicability Tier | Authorities | Binding Status |",
            "| :--- | :--- | :--- |",
        ])
        for tier, names, binding in tier_rows:
            lines.append(f"| {_md_cell(tier)} | {_md_cell(names)} | {_md_cell(binding)} |")

    lines.extend([
        "",
        "---",
        "",
        "## 3. Four-Factor Balancing Analysis",
        "The four findings below distinguish recorded facts, evidence references and matters requiring tribunal consideration." if b["factors"] else b["sections"]["3_four_factor_analysis"],
    ])
    if b["factors"]:
        lines.extend([
            "",
            "| Factor | Rating | Case-Specific Finding | Supporting Evidence Refs | Risk / Record Gap |",
            "| :--- | :---: | :--- | :--- | :--- |",
        ])
        for f in b["factors"]:
            lines.append(
                f"| {_md_cell(f['label'])} | {_md_cell(f['rating'])} "
                f"| {_md_cell(f['finding'])} | {_md_refs(f['evidence_reference_ids'], f['evidence_refs'])} | {_md_cell(f['risk_gap'])} |"
            )

    lines.extend([
        "",
        "---",
        "",
        "## 4. Relevant Legal Authorities & Case-Specific Application",
        "The case-specific applications below distinguish governing law, contextual guidance and downstream enforcement risk." if b["authorities"] else b["sections"]["4_relevant_case_authorities"],
    ])
    for idx, a in enumerate(b["authorities"], 1):
        lines.extend([
            "",
            f"### 4.{idx} {a['short_title']}",
            f"- **Authority & Provision:** {a['authority']} — {a['relevant_provision']}",
            f"- **Applicability Tier:** {a['applicability_tier']} ({a['binding_status']})",
            f"- **Verification Status:** {a['verification_status']}",
            f"- **Legal Principle (summary):** {a['legal_principle']}",
            f"- **Source excerpt ({a['excerpt_locator']}):** {a['authority_excerpt']}" if a['authority_excerpt'] else "- **Source excerpt:** Consult full official text.",
            f"- **Source verification date:** {a['source_verified_on'] or 'Not separately recorded'} (source and provision, not a legal decision)",
            f"- **Application to This Case:** {a['application_to_case']}",
            f"- **Procedural Direction:** {a['procedural_direction']}",
        ])
        if a["source"]:
            lines.append(f"- **Official Source:** {a['source']}")

    lines.extend([
        "",
        "---",
        "",
        "## 5. Comparison of Procedural Options (Neutral, Unranked)",
        "The following unranked comparison sets out competing party rights, potential schedule impacts and concrete procedural steps." if b["scenarios"] else b["sections"]["5_comparison_of_procedural_options"],
    ])
    if b["scenarios"]:
        sep_cols = "| :--- | " + " | ".join(":---" for _ in b["scenarios"]) + " |"
        lines.extend([
            "",
            "| Dimension | " + " | ".join(_md_cell(s["option_name"]) for s in b["scenarios"]) + " |",
            sep_cols,
        ])
        for key, label, fallback in _SCENARIO_ROWS:
            lines.append(
                f"| **{label}** | " + " | ".join(_md_cell(s.get(key), fallback) for s in b["scenarios"]) + " |"
            )
        lines.extend([
            "",
            "### Authority Mapping by Option",
            "| Mapping Field | " + " | ".join(_md_cell(s["option_name"]) for s in b["scenarios"]) + " |",
            sep_cols,
            "| **Legal Finding** | " + " | ".join(_md_cell(s["mapping"]["legal_finding"]) for s in b["scenarios"]) + " |",
            "| **Supporting Authority** | " + " | ".join(_md_cell(s["mapping"]["supporting_authority"]) for s in b["scenarios"]) + " |",
            "| **Explanation** | " + " | ".join(_md_cell(s["mapping"]["ai_explanation"]) for s in b["scenarios"]) + " |",
            "| **Verification Note** | " + " | ".join(_md_cell(s["mapping"]["verification_note"]) for s in b["scenarios"]) + " |",
        ])

    lines.extend([
        "",
        "---",
        "",
        "## 6. Possible Procedural Measures & Draft Order Elements",
        b["sections"]["6_possible_procedural_measures"],
    ])
    if b["scenarios"]:
        lines.append("")
        for s in b["scenarios"]:
            lines.append(
                f"- **{s['option_name']}:** {s['recommended_measures']} "
                f"*Implementation step:* {s['additional_procedural_steps']}"
            )

    lines.extend([
        "",
        "---",
        "",
        "## 7. Matters Requiring Human Consideration & Tribunal Questions",
        b["sections"]["7_matters_requiring_human_consideration"],
    ])
    if b["grounding_audit_rows"]:
        lines.extend([
            "",
            "### Grounding & Citation Audit",
            "| Check | Details |",
            "| :--- | :--- |",
        ])
        for lbl, val in b["grounding_audit_rows"]:
            lines.append(f"| **{_md_cell(lbl)}** | {_md_cell(val)} |")
    if b["questions"]:
        lines.extend(["", "### Questions for Tribunal Deliberation"])
        for idx, q in enumerate(b["questions"], 1):
            lines.append(f"{idx}. {q}")

    if b["human_review"]:
        r = b["human_review"]
        lines.extend(["", "## Human Review — separate from AI baseline", f"Reviewer: {r['reviewer']} | {r['reviewed_at']}", r["note"],
                      "Reviewed totals: " + ", ".join(f"{k.replace('_', ' ').title()}: {v} days" for k, v in r["reviewed_totals"].items())])
        for d in r["decisions"]:
            lines.append(f"- {d['start_date']} to {d['end_date']}: {d['original_status']} → {d['reviewed_status']} — {d['remark']}")
    if b["evidence_reference_index"]:
        lines.extend(["", "## Evidence Reference Appendix", "Exact extracted quotations; verify the original documents independently."])
        for ref_id, ref in b["evidence_reference_index"].items():
            lines.extend(["", f"### {ref_id}", f"Source: {ref['filename']} — {ref['source'].replace('_', ' ')}", *["> " + line for line in ref["quote"].splitlines()]])
    lines.extend(["", f"> *{b['disclaimer']}*"])
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# 2. JSON exporter
# ---------------------------------------------------------------------------
def build_json_report(report: dict, payload: dict) -> str:
    return json.dumps({"input": payload, "report": report}, indent=2, ensure_ascii=False)


# ---------------------------------------------------------------------------
# 3. Executive ReportLab PDF exporter (self-contained, pure Python)
# ---------------------------------------------------------------------------
class _NumberedCanvas(pdf_canvas.Canvas):
    """Add running headers (pages 2+) and 'Page X of Y' footers on every page."""

    def __init__(self, *args, **kwargs):
        self._header_case = kwargs.pop("header_case", "EviLens Assessment")
        self._font_normal = kwargs.pop("font_normal", "Helvetica")
        self._font_bold = kwargs.pop("font_bold", "Helvetica-Bold")
        self._is_unicode = kwargs.pop("is_unicode", False)
        super().__init__(*args, **kwargs)
        self._saved_page_states: list[dict] = []

    def showPage(self):
        self._saved_page_states.append(dict(self.__dict__))
        self._startPage()

    def save(self):
        total_pages = len(self._saved_page_states)
        for state in self._saved_page_states:
            self.__dict__.update(state)
            self._draw_chrome(total_pages)
            super().showPage()
        super().save()

    def _draw_chrome(self, total_pages: int) -> None:
        w, h = A4
        page_num = self._pageNumber
        margin = 13.4 * mm  # ~38 pt

        self.saveState()
        if page_num > 1:
            hdr_text = _sanitize_for_font(f"EviLens Procedural Assessment  |  {self._header_case}", self._is_unicode)
            self.setFont(self._font_bold, 7.5)
            max_hdr_w = w - 2 * margin
            if pdfmetrics.stringWidth(hdr_text, self._font_bold, 7.5) > max_hdr_w:
                words = hdr_text.split()
                while len(words) > 1 and pdfmetrics.stringWidth(" ".join(words) + "...", self._font_bold, 7.5) > max_hdr_w:
                    words.pop()
                hdr_text = " ".join(words) + "..."
            self.setFillColor(NAVY)
            self.drawString(margin, h - 22, hdr_text)
            self.setStrokeColor(GOLD)
            self.setLineWidth(0.75)
            self.line(margin, h - 26, w - margin, h - 26)

        self.setStrokeColor(BORDER_COLOR)
        self.setLineWidth(0.5)
        self.line(margin, 28, w - margin, 28)

        self.setFont(self._font_normal, 7.0)
        self.setFillColor(MUTED_TEXT)
        self.drawString(
            margin,
            17,
            _sanitize_for_font(
                "EviLens Decision-Support Report — Neutral aid only; final decision rests with the arbitral tribunal.",
                self._is_unicode,
            ),
        )
        self.setFont(self._font_bold, 7.2)
        self.setFillColor(NAVY_MID)
        self.drawRightString(w - margin, 17, f"Page {page_num} of {total_pages}")
        self.restoreState()


def _build_delay_bar(b: dict, width: float, font_normal: str, font_bold: str, is_unicode: bool) -> Drawing:
    """Render a horizontal stacked bar illustrating explained / review / unexplained delay."""
    total = _safe_int(b.get("total_delay_days"), default=None)
    bar_h = 20
    top_y = 24

    if not total or total <= 0:
        d = Drawing(width, 46)
        d.add(Rect(0, top_y, width, bar_h, fillColor=LIGHT_BG, strokeColor=BORDER_COLOR, strokeWidth=0.6))
        d.add(String(
            width / 2, top_y + 6.5,
            _sanitize_for_font("No post-deadline delay recorded", is_unicode),
            fontName=font_normal, fontSize=7.8, fillColor=MUTED_TEXT, textAnchor="middle",
        ))
        return d

    parts = [
        ("Explained", max(0, _safe_int(b.get("explained_days"), default=0) or 0), GREEN),
        ("Needs Review", max(0, _safe_int(b.get("needs_review_days"), default=0) or 0), AMBER),
        ("Unexplained / Unverified", max(0, _safe_int(b.get("unexplained_days"), default=0) or 0), RED),
    ]
    parts_sum = sum(days for _, days, _ in parts)
    has_overflow = parts_sum > total
    has_gap = 0 < parts_sum < total

    if has_gap:
        bar_parts = parts + [("Unallocated", total - parts_sum, SLATE_BAR)]
    else:
        bar_parts = parts

    scale_total = float(parts_sum) if has_overflow else float(total)
    active = [(lbl, days, clr) for lbl, days, clr in bar_parts if days > 0]
    if not active:
        active = [("Unexplained / Unverified", total, RED)]
        scale_total = float(total)

    height = 56 if has_overflow else 46
    y_shift = 10 if has_overflow else 0
    d = Drawing(width, height)

    x = 0.0
    for idx, (_lbl, days, clr) in enumerate(active):
        raw_w = width * (days / scale_total) if scale_total > 0 else 0.0
        seg_w = max(0.0, (width - x) if idx == len(active) - 1 else min(raw_w, width - x))
        if seg_w <= 0.0:
            continue
        d.add(Rect(x, top_y + y_shift, seg_w, bar_h, fillColor=clr, strokeColor=WHITE, strokeWidth=1))
        pct = round(days / scale_total * 100) if scale_total > 0 else 0
        if seg_w >= 48:
            label_str = f"{days}d ({pct}%)"
        elif seg_w >= 20:
            label_str = f"{days}d"
        else:
            label_str = ""
        if label_str:
            d.add(String(
                x + seg_w / 2,
                top_y + y_shift + 6.8,
                _sanitize_for_font(label_str, is_unicode),
                fontName=font_bold,
                fontSize=7.2,
                fillColor=WHITE,
                textAnchor="middle",
            ))
        x += seg_w

    col_step = width / max(1, len(bar_parts))
    for idx, (lbl, days, clr) in enumerate(bar_parts):
        lx = idx * col_step
        pct = round(days / scale_total * 100) if scale_total > 0 else 0
        d.add(Rect(lx, 7.5 + y_shift, 7.5, 7.5, fillColor=clr, strokeColor=None))
        txt = _sanitize_for_font(f"{lbl}: {days}d ({pct}%)", is_unicode)
        d.add(String(lx + 11, 8.5 + y_shift, txt, fontName=font_normal, fontSize=6.8, fillColor=SLATE_TEXT))

    if has_overflow:
        note = _sanitize_for_font(
            f"Note: Breakdown segments sum to {parts_sum}d, exceeding reported total delay ({total}d); bar scaled proportionally to {parts_sum}d.",
            is_unicode,
        )
        d.add(String(0, 3.0, note, fontName=font_normal, fontSize=6.3, fillColor=AMBER))
    return d


def build_pdf_report(report: dict, payload: dict) -> bytes:
    """Generate a polished, self-contained A4 PDF procedural assessment report using ReportLab."""
    b = _extract_bundle(report, payload)
    fonts = _register_pdf_fonts()
    fn = str(fonts["normal"])
    fb = str(fonts["bold"])
    fi = str(fonts["italic"])
    uni = bool(fonts["unicode"])

    page_w, _ = A4
    margin = 38.0
    content_w = page_w - 2 * margin  # ~519.27 pt

    buf = io.BytesIO()
    doc = SimpleDocTemplate(
        buf,
        pagesize=A4,
        leftMargin=margin,
        rightMargin=margin,
        topMargin=36,
        bottomMargin=38,
        title=_sanitize_for_font(f"EviLens Report — {b['case_title']}", uni),
        author="EviLens",
        subject="Arbitral Procedural Decision-Support Report",
    )

    s_eyebrow = ParagraphStyle("eyebrow", fontName=fb, fontSize=7.2, leading=9.5, textColor=GOLD)
    s_title = ParagraphStyle("title", fontName=fb, fontSize=16.5, leading=20, textColor=WHITE)
    s_subtitle = ParagraphStyle("subtitle", fontName=fn, fontSize=8.3, leading=11.5, textColor=colors.HexColor("#DBEAFE"))
    s_h1 = ParagraphStyle("h1", fontName=fb, fontSize=11.2, leading=14.0, textColor=NAVY, spaceBefore=0, spaceAfter=0)
    s_h2 = ParagraphStyle("h2", fontName=fb, fontSize=9.0, leading=11.5, textColor=NAVY_MID, spaceBefore=7, spaceAfter=3, keepWithNext=True)
    s_body = ParagraphStyle("body", fontName=fn, fontSize=8.0, leading=11.3, textColor=SLATE_TEXT, spaceAfter=4)
    s_small = ParagraphStyle("small", fontName=fn, fontSize=7.2, leading=9.7, textColor=SLATE_TEXT, splitLongWords=1)
    s_small_c = ParagraphStyle("small_c", parent=s_small, alignment=TA_CENTER)
    s_small_b = ParagraphStyle("small_b", fontName=fb, fontSize=7.2, leading=9.7, textColor=NAVY)
    s_small_muted = ParagraphStyle("small_m", fontName=fn, fontSize=7.0, leading=9.4, textColor=MUTED_TEXT)
    s_th = ParagraphStyle("th", fontName=fb, fontSize=7.2, leading=9.5, textColor=WHITE, alignment=TA_LEFT)
    s_th_c = ParagraphStyle("th_c", fontName=fb, fontSize=7.2, leading=9.5, textColor=WHITE, alignment=TA_CENTER)
    s_callout = ParagraphStyle("callout", fontName=fi, fontSize=7.7, leading=10.8, textColor=NAVY)
    s_kpi_cell = ParagraphStyle("kpicell", fontName=fb, fontSize=6.5, leading=11.0, textColor=MUTED_TEXT, alignment=TA_CENTER)
    s_card_title = ParagraphStyle("ctitle", fontName=fb, fontSize=8.0, leading=10.5, textColor=WHITE)
    s_card_badge = ParagraphStyle("cbadge", fontName=fb, fontSize=6.3, leading=8.4, textColor=colors.HexColor("#FEF3C7"), alignment=TA_RIGHT)

    def _p(text: object, style: ParagraphStyle = s_body) -> Paragraph:
        return Paragraph(_p_esc(text, uni), style)

    def _pr(html_text: str, style: ParagraphStyle = s_small) -> Paragraph:
        return Paragraph(html_text, style)

    def _sec_heading(text: str) -> list:
        ht = Table(
            [[Paragraph(_p_esc(text, uni), s_h1)]],
            colWidths=[content_w],
            spaceBefore=9,
            spaceAfter=5,
        )
        ht.setStyle(TableStyle([
            ("LEFTPADDING", (0, 0), (-1, -1), 0),
            ("RIGHTPADDING", (0, 0), (-1, -1), 0),
            ("TOPPADDING", (0, 0), (-1, -1), 0),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
            ("LINEBELOW", (0, 0), (-1, -1), 1.15, GOLD),
        ]))
        ht.keepWithNext = True
        return [ht]

    def _bullet_box(items: list[str], title: str, bg_color, accent_color) -> Table:
        body_lines = [f"<b>{_p_esc(title, uni)}</b>"]
        if items:
            for item in items:
                body_lines.append(f"&bull;&nbsp;{_p_esc(item, uni)}")
        else:
            body_lines.append("None identified in the submitted record.")
        t = Table([[Paragraph("<br/>".join(body_lines), s_small)]], colWidths=[content_w])
        t.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, -1), bg_color),
            ("LINEBEFORE", (0, 0), (0, -1), 3, accent_color),
            ("BOX", (0, 0), (-1, -1), 0.4, BORDER_COLOR),
            ("LEFTPADDING", (0, 0), (-1, -1), 9),
            ("RIGHTPADDING", (0, 0), (-1, -1), 9),
            ("TOPPADDING", (0, 0), (-1, -1), 6),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
        ]))
        return t

    story: list = []

    # ---- Executive header banner (preserve logo aspect ratio safely) ----
    logo_cell = None
    base_dir = os.path.dirname(os.path.abspath(__file__)) if "__file__" in globals() else os.getcwd()
    logo_path = os.path.join(base_dir, "evilens_logo.png")
    if os.path.isfile(logo_path):
        try:
            reader = ImageReader(logo_path)
            iw, ih = reader.getSize()
            max_dim = 42.0
            scale = min(max_dim / max(iw, 1), max_dim / max(ih, 1))
            logo_cell = Image(logo_path, width=iw * scale, height=ih * scale)
        except Exception:
            logo_cell = None

    title_block = [
        Paragraph("ARBITRAL PROCEDURAL DECISION-SUPPORT REPORT", s_eyebrow),
        Spacer(1, 2),
        Paragraph("EviLens Assessment Report", s_title),
        Spacer(1, 2),
        Paragraph(_p_esc(b["case_title"], uni), s_subtitle),
    ]
    if logo_cell is not None:
        banner = Table([[logo_cell, title_block]], colWidths=[54, content_w - 54])
    else:
        banner = Table([[title_block]], colWidths=[content_w])
    banner.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), NAVY),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("LEFTPADDING", (0, 0), (-1, -1), 12),
        ("RIGHTPADDING", (0, 0), (-1, -1), 12),
        ("TOPPADDING", (0, 0), (-1, -1), 11),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 11),
        ("LINEBELOW", (0, -1), (-1, -1), 2.5, GOLD),
    ]))
    story.append(banner)
    story.append(Spacer(1, 7))

    # Core principle notice strip
    principle_tbl = Table([[Paragraph(_p_esc(b["core_principle"], uni), s_callout)]], colWidths=[content_w])
    principle_tbl.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), TINT_BLUE),
        ("LINEBEFORE", (0, 0), (0, -1), 3, ACCENT_BLUE),
        ("BOX", (0, 0), (-1, -1), 0.4, BORDER_COLOR),
        ("LEFTPADDING", (0, 0), (-1, -1), 9),
        ("RIGHTPADDING", (0, 0), (-1, -1), 9),
        ("TOPPADDING", (0, 0), (-1, -1), 5),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
    ]))
    story.append(principle_tbl)
    story.append(Spacer(1, 7))

    summary = b["executive_summary"]
    story.extend(_sec_heading("Executive Summary"))
    def _d(v):
        return "Unknown" if v is None else f"{max(0, v)} days"
    summary_rows = [
        [_p("Assessment Date / Mode", s_small_b), _p(f"{b['assessment_date']} / {b['assessment_mode'].title()}", s_small)],
        [_p("Delay classification (AI baseline)", s_small_b), _p(f"Total: {_d(summary.get('total_delay_days'))} | Explained: {_d(summary.get('explained_days'))} | Needs review: {_d(summary.get('needs_review_days'))} | Unexplained: {_d(summary.get('unexplained_days'))}", s_small)],
        [_p("Record Conflict", s_small_b), _p(summary["record_conflict"], s_small)],
        [_p("Hearing Conflict", s_small_b), _p(summary["hearing_conflict"], s_small)],
        [_p("Rebuttal Requested By", s_small_b), _p(b["rebuttal_requested_by"], s_small)],
    ]
    summary_tbl = Table(summary_rows, colWidths=[145, content_w-145])
    summary_tbl.setStyle(TableStyle([
        ("BACKGROUND",(0,0),(0,-1),LIGHT_BG), ("GRID",(0,0),(-1,-1),0.4,BORDER_COLOR),
        ("VALIGN",(0,0),(-1,-1),"TOP"), ("TOPPADDING",(0,0),(-1,-1),5),
        ("BOTTOMPADDING",(0,0),(-1,-1),5),
    ]))
    story.append(summary_tbl)
    story.append(Spacer(1, 4))
    story.append(_bullet_box(summary["key_findings"], "Key Findings", TINT_BLUE, ACCENT_BLUE))
    story.append(Spacer(1, 6))

    def _pdf_refs(ids, fallback):
        links = [f'<link href="#{rid}" color="#2453A6"><u>{_p_esc(rid, uni)}</u></link>' for rid in ids if rid in b["evidence_reference_index"]]
        return "; ".join(links) if links else _p_esc(fallback, uni)

    # Case metadata grid
    meta_rows = [
        [_p("Procedural Stage", s_small_b), _p(b["stage"], s_small), _p("Submitting Party", s_small_b), _p(b["submitting_party"], s_small)],
        [_p("Applicable Rules", s_small_b), _p(b["rules"], s_small), _p("Seat of Arbitration", s_small_b), _p(b["seat"], s_small)],
        [_p("Operative Deadline", s_small_b), _p(b["operative_deadline"], s_small), _p("Actual Filing Date", s_small_b), _p(b["actual_submission_date"], s_small)],
        [_p("Rebuttal Requested", s_small_b), _p(b["rebuttal_label"], s_small), _p("Early Extension Sought", s_small_b), _p(b["early_extension_label"], s_small)],
        [_p(b["generated_label"], s_small_b), _p(b["generated_at"], s_small), _p("Model / KB Version", s_small_b), _p(f"{b['model_used']}  |  KB {b['kb_version']}", s_small)],
    ]
    meta_tbl = Table(meta_rows, colWidths=[96, 163.6, 106, 153.6])
    meta_tbl.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (0, -1), LIGHT_BG),
        ("BACKGROUND", (2, 0), (2, -1), LIGHT_BG),
        ("GRID", (0, 0), (-1, -1), 0.4, BORDER_COLOR),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("LEFTPADDING", (0, 0), (-1, -1), 6),
        ("RIGHTPADDING", (0, 0), (-1, -1), 6),
        ("TOPPADDING", (0, 0), (-1, -1), 3.8),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 3.8),
    ]))
    story.append(meta_tbl)
    story.append(Spacer(1, 4))

    # =======================================================================
    # SECTION 1: Case Background, Delay Breakdown & Record Conflicts
    # =======================================================================
    story.extend(_sec_heading("1. Case Background, Delay Breakdown & Record Conflicts"))
    story.append(_p(b["sections"]["1_case_background"]))
    if b["issues_in_dispute"]:
        story.append(_pr(f"<b>Issues in Dispute:</b> {_p_esc(_end_period(b['issues_in_dispute']), uni)}", s_body))
    if b["evidence_summary"]:
        story.append(_pr(f"<b>Evidence Summary:</b> {_p_esc(_end_period(b['evidence_summary']), uni)}", s_body))

    if b["has_delay"]:
        story.append(Paragraph("Delay Breakdown Summary", s_h2))
        cw = content_w / 5.0
        m_vals = [
            ("TOTAL DELAY", f"{b['total_delay_days']}d" if b["total_delay_days"] is not None else "N/A", LIGHT_BG, NAVY),
            ("EXPLAINED", f"{b['explained_days']}d", TINT_GREEN, GREEN),
            ("NEEDS REVIEW", f"{b['needs_review_days']}d", TINT_AMBER, AMBER),
            ("UNEXPLAINED", f"{b['unexplained_days']}d", TINT_RED, RED),
            ("PRIOR EXT.", f"{b['prior_extensions_days']}d", TINT_AMBER if b["prior_extensions_days"] > 0 else LIGHT_BG, AMBER if b["prior_extensions_days"] > 0 else NAVY_MID),
        ]
        # Single-row combined cells keep each label strictly paired with its value in PDF text order
        kpi_cells = [
            Paragraph(
                f"<font color='{MUTED_TEXT.hexval()}' size='6.2'><b>{_p_esc(lbl, uni)}</b></font><br/>"
                f"<font color='{clr.hexval()}' size='13'><b>{_p_esc(val, uni)}</b></font>",
                s_kpi_cell,
            )
            for lbl, val, _, clr in m_vals
        ]
        kpi_tbl = Table([kpi_cells], colWidths=[cw] * 5)
        kpi_style = [
            ("GRID", (0, 0), (-1, -1), 0.5, BORDER_COLOR),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ("TOPPADDING", (0, 0), (-1, -1), 6),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 7),
        ]
        for idx, (_, _, bg, _) in enumerate(m_vals):
            kpi_style.append(("BACKGROUND", (idx, 0), (idx, 0), bg))
        kpi_tbl.setStyle(TableStyle(kpi_style))
        story.append(kpi_tbl)
        story.append(Spacer(1, 5))

        story.append(_build_delay_bar(b, content_w, fn, fb, uni))
        story.append(Spacer(1, 4))

    tt = b["timetable_conflict"]
    if tt:
        is_conflict = bool(tt.get("has_hearing_conflict"))
        is_tight = tt.get("status") == "tight"
        tt_bg = TINT_RED if is_conflict else (TINT_AMBER if is_tight or tt.get("status") in ("unknown", "elapsed") else TINT_GREEN)
        tt_accent = RED if is_conflict else (AMBER if is_tight or tt.get("status") in ("unknown", "elapsed") else GREEN)
        tt_title = (
            "Hearing Timetable Conflict Check — Alert"
            if is_conflict
            else ("Hearing Timetable Check — Tight Window" if is_tight else "Hearing Timetable Check")
        )
        story.append(_bullet_box([tt.get("summary", "")], tt_title, tt_bg, tt_accent))
        story.append(Spacer(1, 4))

    if b["segments"]:
        seg_rows = [[
            Paragraph("Date Range", s_th),
            Paragraph("Days", s_th_c),
            Paragraph("Status", s_th_c),
            Paragraph("Reason / Label", s_th),
            Paragraph("Objective Record & Assessment", s_th),
        ]]
        seg_style = [
            ("BACKGROUND", (0, 0), (-1, 0), NAVY_MID),
            ("GRID", (0, 0), (-1, -1), 0.4, BORDER_COLOR),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("LEFTPADDING", (0, 0), (-1, -1), 5),
            ("RIGHTPADDING", (0, 0), (-1, -1), 5),
            ("TOPPADDING", (0, 0), (-1, -1), 4),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
        ]
        for r_idx, seg in enumerate(b["segments"], 1):
            st_raw = str(seg.get("status") or "needs_review").lower()
            st_clr = GREEN if st_raw == "explained" else (RED if st_raw == "unexplained" else AMBER)
            st_bg = TINT_GREEN if st_raw == "explained" else (TINT_RED if st_raw == "unexplained" else TINT_AMBER)
            st_lbl = st_raw.replace("_", " ").title()
            rec_note = _pdf_refs([r["id"] for r in seg.get("evidence_references", [])], seg.get("evidence_ref", ""))
            anote = _non_blank(seg.get("assessment_note"), "")
            if anote:
                rec_note += f"<br/>{_p_esc(anote, uni)}"
            seg_rows.append([
                _p(f"{seg.get('start_date', '')}\nto {seg.get('end_date', '')}", s_small),
                Paragraph(f"<b>{_p_esc(seg.get('days', 0), uni)}</b>", s_small_c),
                Paragraph(f"<font color='{st_clr.hexval()}'><b>{_p_esc(st_lbl, uni)}</b></font>", s_small_c),
                _p(seg.get("label", ""), s_small),
                _pr(rec_note, s_small),
            ])
            seg_style.append(("BACKGROUND", (2, r_idx), (2, r_idx), st_bg))
            if r_idx % 2 == 0:
                seg_style.append(("BACKGROUND", (0, r_idx), (1, r_idx), LIGHT_BG))
                seg_style.append(("BACKGROUND", (3, r_idx), (4, r_idx), LIGHT_BG))
        seg_tbl = Table(seg_rows, colWidths=[76, 32, 68, 122, content_w - 298], repeatRows=1, splitInRow=0)
        seg_tbl.setStyle(TableStyle(seg_style))
        story.append(seg_tbl)
        story.append(Spacer(1, 5))

    if b["prior_extensions"]:
        story.append(Paragraph("Recorded Prior Extensions (Separate from Current Delay)", s_h2))
        ext_rows = [[
            Paragraph("Order", s_th),
            Paragraph("Extended Window", s_th),
            Paragraph("Days", s_th_c),
            Paragraph("Record Notes", s_th),
        ]]
        for ext in b["prior_extensions"]:
            ext_rows.append([
                _p(ext.get("order", "Prior Order"), s_small_b),
                _p(f"{ext.get('from_date', '')} -> {ext.get('to_date', '')}", s_small),
                Paragraph(f"<b>{_p_esc(ext.get('days', 0), uni)}</b>", s_small_c),
                Paragraph(_pdf_refs([r["id"] for r in ext.get("evidence_references", [])], ext.get("note") or "Confirm original order.") + " — confirm underlying order and scope.", s_small),
            ])
        ext_tbl = Table(ext_rows, colWidths=[100, 130, 42, content_w - 272], repeatRows=1, splitInRow=0)
        ext_tbl.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), AMBER),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [WHITE, TINT_AMBER]),
            ("GRID", (0, 0), (-1, -1), 0.4, BORDER_COLOR),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("LEFTPADDING", (0, 0), (-1, -1), 5),
            ("RIGHTPADDING", (0, 0), (-1, -1), 5),
            ("TOPPADDING", (0, 0), (-1, -1), 3.8),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 3.8),
        ]))
        story.append(ext_tbl)
        story.append(Spacer(1, 5))

    if b["conflicts"] or b["duplicates"]:
        story.append(_bullet_box(b["conflicts"], "Narrative vs. Objective Record Conflicts", TINT_RED if b["conflicts"] else LIGHT_BG, RED if b["conflicts"] else NAVY_MID))
        story.append(Spacer(1, 4))
        story.append(_bullet_box(b["duplicates"], "Duplicate / Overlapping Evidence Check", TINT_AMBER if b["duplicates"] else LIGHT_BG, AMBER if b["duplicates"] else NAVY_MID))
        story.append(Spacer(1, 5))

    if b["has_positions"]:
        story.append(Paragraph("Strongest Party Positions", s_h2))
        pos_tbl = Table(
            [
                [
                    Paragraph(f"Submitting Party: {_p_esc(b['submitting_party'], uni)}", s_th),
                    Paragraph(
                        f"Opposing Party: {_p_esc(b['opposing_party'], uni)}"
                        if b.get("opposing_party") else "Opposing Party",
                        s_th,
                    ),
                ],
                [_p(b["sub_case"], s_small), _p(b["opp_case"], s_small)],
            ],
            colWidths=[content_w / 2.0, content_w / 2.0],
            repeatRows=1,
            splitInRow=0,
        )
        pos_tbl.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), NAVY_MID),
            ("BACKGROUND", (0, 1), (-1, 1), LIGHT_BG),
            ("GRID", (0, 0), (-1, -1), 0.4, BORDER_COLOR),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("LEFTPADDING", (0, 0), (-1, -1), 6),
            ("RIGHTPADDING", (0, 0), (-1, -1), 6),
            ("TOPPADDING", (0, 0), (-1, -1), 5),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
        ]))
        story.append(pos_tbl)

    # =======================================================================
    # SECTION 2: Applicable Arbitration Rules & Legal Framework
    # =======================================================================
    story.extend(_sec_heading("2. Applicable Arbitration Rules & Legal Framework"))
    story.append(_p(b["sections"]["2_applicable_arbitration_rules"]))
    tier_rows = _group_rules_tiers(b["authorities"])
    if tier_rows:
        t_data = [[
            Paragraph("Applicability Tier", s_th),
            Paragraph("Authorities Mapped", s_th),
            Paragraph("Binding Effect", s_th),
        ]]
        for tier, names, binding in tier_rows:
            t_data.append([_p(tier, s_small_b), _p(names, s_small), _p(binding, s_small)])
        tier_tbl = Table(t_data, colWidths=[132, 265, content_w - 397], repeatRows=1, splitInRow=0)
        tier_tbl.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), NAVY_MID),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [WHITE, LIGHT_BG]),
            ("GRID", (0, 0), (-1, -1), 0.4, BORDER_COLOR),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("LEFTPADDING", (0, 0), (-1, -1), 5),
            ("RIGHTPADDING", (0, 0), (-1, -1), 5),
            ("TOPPADDING", (0, 0), (-1, -1), 4),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
        ]))
        story.append(tier_tbl)

    # =======================================================================
    # SECTION 3: Four-Factor Balancing Analysis
    # =======================================================================
    story.extend(_sec_heading("3. Four-Factor Balancing Analysis"))
    story.append(_p("The four findings below distinguish recorded facts, evidence references and matters requiring tribunal consideration." if b["factors"] else b["sections"]["3_four_factor_analysis"]))
    if b["factors"]:
        ff_rows = [[
            Paragraph("Factor & Rating", s_th),
            Paragraph("Case-Specific Finding", s_th),
            Paragraph("Evidence References", s_th),
            Paragraph("Risk / Record Gap", s_th),
        ]]
        for f in b["factors"]:
            r_low = f["rating"].lower()
            if any(w in r_low for w in ("strong", "low disruption", "low schedule impact", "low impact", "manageable")):
                r_clr = GREEN.hexval()
            elif any(w in r_low for w in ("weak", "duplicative", "high risk", "high disruption", "high schedule impact", "high impact")):
                r_clr = RED.hexval()
            else:
                r_clr = AMBER.hexval()
            ff_rows.append([
                _pr(f"<b>{_p_esc(f['label'], uni)}</b><br/><font color='{r_clr}'><b>[{_p_esc(f['rating'], uni)}]</b></font>", s_small),
                _p(f["finding"], s_small),
                _pr(_pdf_refs(f["evidence_reference_ids"], f["evidence_refs"]), s_small),
                _p(f["risk_gap"], s_small),
            ])
        ff_tbl = Table(ff_rows, colWidths=[106, 224, 102, content_w - 432], repeatRows=1, splitInRow=0)
        ff_tbl.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), NAVY_MID),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [WHITE, LIGHT_BG]),
            ("GRID", (0, 0), (-1, -1), 0.4, BORDER_COLOR),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("LEFTPADDING", (0, 0), (-1, -1), 5),
            ("RIGHTPADDING", (0, 0), (-1, -1), 5),
            ("TOPPADDING", (0, 0), (-1, -1), 4.5),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 4.5),
        ]))
        story.append(KeepTogether([ff_tbl]))

    # =======================================================================
    # SECTION 4: Relevant Legal Authorities & Case-Specific Application
    # =======================================================================
    s4_lead = _sec_heading("4. Relevant Legal Authorities & Case-Specific Application") + [_p("The case-specific applications below distinguish governing law, contextual guidance and downstream enforcement risk." if b["authorities"] else b["sections"]["4_relevant_case_authorities"])]
    if not b["authorities"]:
        story.extend(s4_lead)
    for idx, a in enumerate(b["authorities"], 1):
        hdr_tbl = Table(
            [[
                Paragraph(f"{idx}. {_p_esc(a['short_title'], uni)}", s_card_title),
                Paragraph(_p_esc(a["applicability_tier"].upper(), uni), s_card_badge),
            ]],
            colWidths=[content_w * 0.66, content_w * 0.34],
        )
        hdr_bg = NAVY_MID if a["is_primary"] else colors.HexColor("#475569")
        hdr_tbl.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, -1), hdr_bg),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ("LEFTPADDING", (0, 0), (-1, -1), 7),
            ("RIGHTPADDING", (0, 0), (-1, -1), 7),
            ("TOPPADDING", (0, 0), (-1, -1), 4),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
        ]))

        if a["source"]:
            safe_href = xml_escape(a["source"], {'"': "&quot;", "'": "&#x27;"})
            src_note = (
                " <font color='#64748B'>(First Schedule — UNCITRAL Model Law)</font>"
                if "provids=sc1-" in a["source"].lower()
                else ""
            )
            src_html = f"<a href='{safe_href}' color='#1D4ED8'><u>Open official source and provision context</u></a>{src_note}"
        else:
            src_html = "Verify official text manually."

        body_html = (
            f"<b>Authority / Provision:</b> {_p_esc(a['authority'], uni)} — {_p_esc(a['relevant_provision'], uni)}<br/>"
            f"<b>Binding Status:</b> {_p_esc(a['binding_status'], uni)} &nbsp;|&nbsp; "
            f"<b>Verification:</b> {_p_esc(a['verification_status'], uni)}<br/>"
            f"<b>Legal Principle (summary):</b> {_p_esc(a['legal_principle'], uni)}<br/>"
            f"<b>Source excerpt:</b> {_p_esc(a['excerpt_locator'], uni)} — {_p_esc(a['authority_excerpt'] or 'Consult official source', uni)}<br/>"
            f"<b>Source verification date:</b> {_p_esc(a['source_verified_on'] or 'Not separately recorded', uni)} (source and provision)<br/>"
            f"<b>Application to This Case:</b> {_p_esc(a['application_to_case'], uni)}<br/>"
            f"<b>Procedural Direction:</b> {_p_esc(a['procedural_direction'], uni)}<br/>"
            f"<b>Source:</b> {src_html}"
        )
        card = Table(
            [[hdr_tbl], [Paragraph(body_html, s_small)]],
            colWidths=[content_w],
        )
        card.setStyle(TableStyle([
            ("BOX", (0, 0), (-1, -1), 0.5, BORDER_COLOR),
            ("BACKGROUND", (0, 1), (-1, 1), WHITE if idx % 2 == 1 else LIGHT_BG),
            ("LEFTPADDING", (0, 0), (-1, 0), 0),
            ("RIGHTPADDING", (0, 0), (-1, 0), 0),
            ("TOPPADDING", (0, 0), (-1, 0), 0),
            ("BOTTOMPADDING", (0, 0), (-1, 0), 0),
            ("LEFTPADDING", (0, 1), (-1, 1), 7),
            ("RIGHTPADDING", (0, 1), (-1, 1), 7),
            ("TOPPADDING", (0, 1), (-1, 1), 5),
            ("BOTTOMPADDING", (0, 1), (-1, 1), 5),
        ]))
        if idx == 1:
            story.append(KeepTogether(s4_lead + [card, Spacer(1, 4.5)]))
        else:
            story.append(KeepTogether([card, Spacer(1, 4.5)]))

    # =======================================================================
    # SECTION 5: Comparison of Procedural Options (Neutral, Unranked)
    # =======================================================================
    story.extend(_sec_heading("5. Comparison of Procedural Options (Neutral, Unranked)"))
    story.append(_p("The following unranked comparison sets out competing party rights, potential schedule impacts and concrete procedural steps." if b["scenarios"] else b["sections"]["5_comparison_of_procedural_options"]))

    if b["scenarios"]:
        total_sc = len(b["scenarios"])
        chunks = _chunk_scenarios(b["scenarios"], max_per_table=3)
        for chunk_idx, (start_idx, chunk) in enumerate(chunks):
            dim_w = 80.0 if len(chunk) == 4 else 88.0
            opt_w = (content_w - dim_w) / len(chunk)
            pad_lr = 4.0 if len(chunk) == 4 else 4.2
            if len(chunks) > 1:
                story.append(Paragraph(
                    f"Option Comparison Matrix (Options {start_idx + 1}–{start_idx + len(chunk)} of {total_sc})",
                    s_h2,
                ))
            sc_rows = [[Paragraph("Dimension", s_th)] + [Paragraph(_p_esc(s["option_name"], uni), s_th) for s in chunk]]
            for key, label, fallback in _SCENARIO_ROWS:
                sc_rows.append([_p(label, s_small_b)] + [_p(_non_blank(s.get(key), fallback), s_small) for s in chunk])

            sc_tbl = Table(sc_rows, colWidths=[dim_w] + [opt_w] * len(chunk), repeatRows=1, splitByRow=1, splitInRow=0)
            sc_tbl.setStyle(TableStyle([
                ("BACKGROUND", (0, 0), (-1, 0), NAVY),
                ("BACKGROUND", (0, 1), (0, -1), LIGHT_BG),
                ("ROWBACKGROUNDS", (1, 1), (-1, -1), [WHITE, LIGHT_BG]),
                ("GRID", (0, 0), (-1, -1), 0.4, BORDER_COLOR),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LEFTPADDING", (0, 0), (-1, -1), pad_lr),
                ("RIGHTPADDING", (0, 0), (-1, -1), pad_lr),
                ("TOPPADDING", (0, 0), (-1, -1), 3.6),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 3.6),
            ]))
            story.append(sc_tbl)
            story.append(Spacer(1, 5))

            map_label = (
                "Authority Mapping by Procedural Option"
                if len(chunks) == 1
                else f"Authority Mapping (Options {start_idx + 1}–{start_idx + len(chunk)} of {total_sc})"
            )
            map_heading = Paragraph(map_label, s_h2)
            map_rows = [[Paragraph("Mapping Field", s_th)] + [Paragraph(_p_esc(s["option_name"], uni), s_th) for s in chunk]]
            for mk, ml in (
                ("legal_finding", "Legal Finding"),
                ("supporting_authority", "Supporting Authority"),
                ("ai_explanation", "Explanation"),
                ("verification_note", "Verification Note"),
            ):
                map_rows.append([_p(ml, s_small_b)] + [_p(s["mapping"][mk], s_small) for s in chunk])
            map_tbl = Table(map_rows, colWidths=[dim_w] + [opt_w] * len(chunk), repeatRows=1, splitByRow=1, splitInRow=0)
            map_tbl.setStyle(TableStyle([
                ("BACKGROUND", (0, 0), (-1, 0), NAVY_MID),
                ("BACKGROUND", (0, 1), (0, -1), LIGHT_BG),
                ("ROWBACKGROUNDS", (1, 1), (-1, -1), [WHITE, LIGHT_BG]),
                ("GRID", (0, 0), (-1, -1), 0.4, BORDER_COLOR),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LEFTPADDING", (0, 0), (-1, -1), pad_lr),
                ("RIGHTPADDING", (0, 0), (-1, -1), pad_lr),
                ("TOPPADDING", (0, 0), (-1, -1), 3.6),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 3.6),
            ]))
            story.append(KeepTogether([map_heading, map_tbl]))
            if chunk_idx < len(chunks) - 1:
                story.append(Spacer(1, 5))

    # =======================================================================
    # SECTION 6: Possible Procedural Measures
    # =======================================================================
    s6_flow = _sec_heading("6. Possible Procedural Measures & Draft Order Elements") + [
        _p(b["sections"]["6_possible_procedural_measures"])
    ]
    if b["scenarios"]:
        meas_items = [
            f"{s['option_name']}: {s['recommended_measures']} (Implementation step: {s['additional_procedural_steps']})"
            for s in b["scenarios"]
        ]
        s6_flow.append(_bullet_box(meas_items, "Illustrative Draft Order Elements by Option", LIGHT_BG, GOLD))
    story.append(KeepTogether(s6_flow))

    # =======================================================================
    # SECTION 7: Matters Requiring Human Consideration & Tribunal Questions
    # =======================================================================
    story.extend(_sec_heading("7. Matters Requiring Human Consideration & Tribunal Questions"))
    story.append(_p(b["sections"]["7_matters_requiring_human_consideration"]))
    if b["grounding_audit_rows"]:
        story.append(Paragraph("Grounding & Citation Audit", s_h2))
        audit_rows = [[Paragraph("Audit Check", s_th), Paragraph("Details", s_th)]]
        for lbl, val in b["grounding_audit_rows"]:
            audit_rows.append([_p(lbl, s_small_b), _p(val, s_small)])
        audit_tbl = Table(audit_rows, colWidths=[140, content_w - 140], repeatRows=1, splitInRow=0)
        audit_tbl.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), NAVY_MID),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [WHITE, LIGHT_BG]),
            ("GRID", (0, 0), (-1, -1), 0.4, BORDER_COLOR),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("LEFTPADDING", (0, 0), (-1, -1), 5),
            ("RIGHTPADDING", (0, 0), (-1, -1), 5),
            ("TOPPADDING", (0, 0), (-1, -1), 4),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
        ]))
        story.append(audit_tbl)
        story.append(Spacer(1, 5))
    if b["questions"]:
        story.append(Paragraph("Questions for Tribunal Deliberation", s_h2))
        q_lines = [f"<b>{idx}.</b> {_p_esc(q, uni)}" for idx, q in enumerate(b["questions"], 1)]
        q_tbl = Table([[Paragraph("<br/>".join(q_lines), s_small)]], colWidths=[content_w])
        q_tbl.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, -1), TINT_BLUE),
            ("LINEBEFORE", (0, 0), (0, -1), 3, NAVY_MID),
            ("BOX", (0, 0), (-1, -1), 0.4, BORDER_COLOR),
            ("LEFTPADDING", (0, 0), (-1, -1), 9),
            ("RIGHTPADDING", (0, 0), (-1, -1), 9),
            ("TOPPADDING", (0, 0), (-1, -1), 6),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
        ]))
        story.append(q_tbl)
    story.append(Spacer(1, 6))

    if b["human_review"]:
        r = b["human_review"]
        story.extend(_sec_heading("Human Review — separate from AI baseline"))
        story.append(_p(f"Reviewer: {r['reviewer']} | {r['reviewed_at']}"))
        story.append(_p(r["note"]))
        story.append(_p("Reviewed totals: " + ", ".join(f"{k.replace('_',' ').title()}: {v} days" for k,v in r["reviewed_totals"].items())))
        for d in r["decisions"]:
            story.append(_p(f"{d['start_date']} to {d['end_date']}: {d['original_status']} → {d['reviewed_status']} — {d['remark']}"))
    if b["evidence_reference_index"]:
        story.extend(_sec_heading("Evidence Reference Appendix"))
        story.append(_p("Exact extracted source quotations; verify primary documents independently."))
        for rid, ref in b["evidence_reference_index"].items():
            story.append(_pr(f'<a name="{rid}"/><b>{_p_esc(rid, uni)}</b> — {_p_esc(ref["filename"], uni)}', s_small_b))
            story.append(_pr(f'<font backColor="#FFF2B3">{_p_esc(ref["quote"], uni)}</font>', s_body))
    disc_tbl = Table([[Paragraph(f"<b>Disclaimer:</b> {_p_esc(b['disclaimer'], uni)}", s_small_muted)]], colWidths=[content_w])
    disc_tbl.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), LIGHT_BG),
        ("BOX", (0, 0), (-1, -1), 0.5, BORDER_COLOR),
        ("LEFTPADDING", (0, 0), (-1, -1), 8),
        ("RIGHTPADDING", (0, 0), (-1, -1), 8),
        ("TOPPADDING", (0, 0), (-1, -1), 5),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
    ]))
    story.append(disc_tbl)

    def _make_canvas(*args, **kwargs):
        return _NumberedCanvas(
            *args,
            header_case=b["case_title"],
            font_normal=fn,
            font_bold=fb,
            is_unicode=uni,
            **kwargs,
        )

    doc.build(story, canvasmaker=_make_canvas)
    return buf.getvalue()


# Backward-compatibility aliases (reversed arg order for older callers)
def to_markdown_report(payload: dict, report: dict) -> str:
    return build_markdown_report(report, payload)


def to_json_report(payload: dict, report: dict) -> str:
    return build_json_report(report, payload)