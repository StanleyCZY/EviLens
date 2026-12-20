import re

MAX_UPLOAD_CHARS = 4000


def clean_text(text: str, max_chars: int | None = None) -> str:
    if not text:
        return ""
    normalized = re.sub(r"\r\n?", "\n", text)
    normalized = re.sub(r"[ \t]+", " ", normalized)
    normalized = re.sub(r"\n{3,}", "\n\n", normalized).strip()
    if max_chars is not None and len(normalized) > max_chars:
        return normalized[:max_chars]
    return normalized


def validate_case_payload(payload: dict) -> list[str]:
    errors = []
    if not clean_text(payload.get("evidence_summary", "")):
        errors.append("Evidence summary is required before running a procedural assessment.")
    if not clean_text(payload.get("case_title", "")):
        errors.append("Case title is recommended for traceability in the tribunal report.")
    return errors