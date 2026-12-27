"""Regression tests for the nine requested EviLens changes (no API key required)."""
from copy import deepcopy
from datetime import date
from io import BytesIO
import os
import pytest

from pypdf import PdfReader
from evidence_review import apply_human_review, highlighted_source, source_reference
from exporters import build_json_report, build_markdown_report, build_pdf_report
from sample_cases import SAMPLE_CASES, get_sample, get_sample_file
from services import _normalize_report, compute_timetable_conflict

# Isolated synthetic test fixtures. They are never presented as the author's sample filings.

def _case(title, reason, objection, evidence, records, segments, *, hearing="", requester="Claimant", submitter="Respondent", days=7):
    body = f"{title}\nSimulated filing (fictional).\nOperative deadline: 2026-11-01\nActual submission: 2026-12-01\nSubmitting party: {submitter}\nRebuttal requester: {requester} ({days} calendar days)\nStated reason: {reason}\nObjection: {objection}\nEvidence: {evidence}\n"
    if hearing:
        body += f"Scheduled hearing: {hearing}\n"
    support = "Supporting records\n" + "\n".join(records)
    payload = {
        "case_title": title, "stage": "Post-deadline evidence submission",
        "original_deadline": "2026-11-01", "actual_submission_date": "2026-12-01",
        "hearing_date": hearing, "applicable_rules": "UNCITRAL Arbitration Rules (2021)",
        "arbitration_seat": "Singapore", "issues_in_dispute": "Weight and admissibility of late evidence",
        "submitting_party": submitter, "rebuttal_requested_by": requester,
        "rebuttal_days_needed": days, "late_reason": reason, "opposing_objection": objection,
        "evidence_summary": evidence, "source_filename": title.split(" — ")[0] + ".txt",
        "source_document_text": body + support, "supporting_records_text": support,
        "assessment_mode": "simulation", "assessment_date": "2026-12-01",
    }
    return payload, {"delay_breakdown": {"segments": segments}}


def _seg(start, end, quote, basis, label, status="explained"):
    return {"start_date": start, "end_date": end, "status": status, "label": label,
            "evidence_quotes": [quote] if quote else [], "duration_quote": quote if basis == "continuous_constraint" else "",
            "duration_basis": basis, "assessment_note": "Review the cited record and causal connection."}

engineering_a = "Laboratory incident log: the only available test rig remained unavailable from 2026-11-01 until 2026-11-11 due to a documented equipment failure; testing could not proceed."
engineering_b = "Engineering manager email: report drafting began on 2026-11-11. Delivery receipt: final report received on 2026-12-01."
translation_a = "Independent translator service log: the certified translation remained in progress throughout the period from 2026-11-01 to 2026-11-10; the original-language exhibit could not be filed in certified translated form."
translation_b = "Delivery email: certified translation delivered to counsel on 2026-11-10. Filing receipt: translation filed on 2026-12-01. No subsequent cause of delay is recorded."
missing = "Filing receipt: exhibit submitted on 2026-12-01. No supporting explanation of the intervening period was supplied."

SYNTHETIC_TEST_CASES = {
    "Engineering Report": _case(
        "Engineering Report — Synthetic Case",
        "Testing was delayed by equipment failure and report drafting.", "Claimant requests seven days to review the new technical report.",
        "Late technical test findings relating to the disputed structural defects.",
        [engineering_a, engineering_b], [
            _seg("2026-11-01","2026-11-11",engineering_a,"continuous_constraint","Documented equipment failure"),
            _seg("2026-11-11","2026-12-01",engineering_b,"endpoints_only","Drafting and delivery milestones", "needs_review"),
        ], hearing="2026-12-05"),
    "Translation Report": _case(
        "Translation Report — Synthetic Case",
        "Certified translation was required.", "Claimant requested 7 days rebuttal time.",
        "Certified translation of a previously untranslated exhibit.",
        [translation_a, translation_b], [
            _seg("2026-11-01","2026-11-10",translation_a,"continuous_constraint","Documented translation work"),
            _seg("2026-11-10","2026-12-01",translation_b,"unsupported","No explanation after translation delivery","unexplained"),
        ], hearing="2026-12-12"),
    "Missing Hearing Date": _case(
        "Missing Hearing Date — Synthetic Case",
        "No supported explanation supplied.", "Claimant requests seven days for response.",
        "Late correspondence relevant to disputed performance.",
        [missing], [
            _seg("2026-11-01","2026-12-01",missing,"unsupported","No documented cause","unexplained"),
        ]),
}


def get_synthetic_sample(name):
    return deepcopy(SYNTHETIC_TEST_CASES[name])


def sample(name):
    p, raw = get_synthetic_sample(name)
    return p, raw, _normalize_report(raw, "Offline synthetic fixture — not live AI", p)

def counts(r):
    d = r["delay_breakdown"]
    return d["total_delay_days"], d["explained_days"], d["needs_review_days"], d["unexplained_days"]

def test_endpoint_only_not_explained():
    p, raw, r = sample("Engineering Report")
    assert counts(r) == (30, 10, 20, 0)
    raw["delay_breakdown"]["segments"][1]["status"] = "explained"
    raw["delay_breakdown"]["segments"][1]["duration_basis"] = "continuous_constraint"
    raw["delay_breakdown"]["segments"][1]["duration_quote"] = raw["delay_breakdown"]["segments"][1]["evidence_quotes"][0]
    assert counts(_normalize_report(raw,"test",p)) == (30,10,20,0)

def test_translation_and_tampered_quote():
    p, raw, r = sample("Translation Report")
    assert counts(r) == (30,9,0,21)
    raw["delay_breakdown"]["segments"][0]["duration_quote"] += " Fabricated continuation."
    r2 = _normalize_report(raw,"test",p)
    assert counts(r2) == (30,0,9,21)
    assert sum(s["days"] for s in r2["delay_breakdown"]["segments"]) == 30

def test_missing_hearing_and_past_hearing():
    p,raw,r = sample("Missing Hearing Date")
    assert r["timetable_conflict"]["has_hearing_conflict"] is None
    assert r["executive_summary"]["hearing_conflict"] == "Insufficient Information"
    assert compute_timetable_conflict("2026-12-01",7,None)["status"] == "unknown"
    p,raw,r = sample("Engineering Report")
    p["assessment_date"] = "2026-12-24"
    r = _normalize_report(raw,"test",p)
    assert r["timetable_conflict"]["status"] == "elapsed"
    assert r["timetable_conflict"]["has_hearing_conflict"] is None
    assert "update" in r["timetable_conflict"]["summary"].lower()
    p["assessment_date"] = "2026-12-03"
    r = _normalize_report(raw,"test",p)
    assert r["timetable_conflict"]["days_until_hearing"] == 2
    assert r["timetable_conflict"]["rebuttal_overflow_days"] == 5

def test_party_attribution_and_stale_model_proposal():
    p,raw,r = sample("Translation Report")
    raw["party_positions"] = {"opposing_party_strongest_case":"Respondent requested 7 days rebuttal. Respondent should submit its response by 2026-11-15."}
    raw["scenarios"] = [{"recommended_measures":"The respondent must submit by 2026-11-15."}]
    r = _normalize_report(raw,"test",p)
    assert r["rebuttal_requested_by"] == "Claimant"
    assert "Respondent requested 7 days rebuttal" not in r["party_positions"]["opposing_party_strongest_case"]
    assert "2026-11-15" not in r["party_positions"]["opposing_party_strongest_case"]
    assert "2026-11-15" not in r["scenarios"][0]["recommended_measures"]

def test_traceability_and_source_integrity():
    p,raw,r = sample("Engineering Report")
    refs = r["evidence_references"]
    assert len(refs) >= 2
    for rid, ref in refs.items():
        source = p["supporting_records_text"] if ref["source"] == "supporting_records" else p["source_document_text"]
        assert source[ref["start"]:ref["end"]] == ref["quote"]
        assert "<mark>" in highlighted_source(p,ref)
        assert rid in build_markdown_report(r,p)
    assert source_reference(p,"This quote does not exist.") is None

def test_record_conflict_requires_both_sources():
    p,raw,r = sample("Engineering Report")
    raw["narrative_vs_record_conflicts"] = ["Invented conflict from PO 99."]
    r = _normalize_report(raw,"test",p)
    assert not r["narrative_vs_record_conflicts"]
    assert r["grounding_audit"]["conflict_warnings"]

def test_human_review_keeps_ai_immutable():
    p,raw,r = sample("Translation Report")
    original = deepcopy(r)
    try:
        apply_human_review(r,[{"index":1,"status":"needs_review","remark":""}],"AR")
    except ValueError:
        pass
    else:
        raise AssertionError("Classification change must require remarks")
    reviewed = apply_human_review(r,[{"index":1,"status":"needs_review","remark":"Request counsel's filing log."}],"AR")
    assert r == original
    assert counts(reviewed) == (30,9,0,21)
    assert reviewed["human_review"]["reviewed_totals"] == {"explained":9,"needs_review":21,"unexplained":0}
    assert "Human Review" in build_markdown_report(reviewed,p)
    assert "reviewed_totals" in build_json_report(reviewed,p)

def test_exports_and_samples():
    assert len(SAMPLE_CASES) == 3
    for name in SYNTHETIC_TEST_CASES:
        p, raw, r = sample(name)
        md = build_markdown_report(r,p)
        assert md.index("Executive Summary") < md.index("Case Background")
        assert "Assessment Date" in md and "Evidence Reference Appendix" in md
        pdf = PdfReader(BytesIO(build_pdf_report(r,p)))
        first = pdf.pages[0].extract_text()
        assert "Executive Summary" in first
        assert "Assessment Date" in first
        pages = "\n".join(page.extract_text() for page in pdf.pages)
        assert "Evidence Reference Appendix" in pages
        assert not any(t in pages for t in ("has_hearing_conflict", "needs_review_days", ": null", ": false"))
        assert any(page.get("/Annots") for page in pdf.pages), "Evidence reference links absent"

def test_actual_sample_sources_and_offline_results():
    from services import extract_text_from_bytes, extract_supporting_records_section
    expected = {
        "Engineering Report": (30, 0, 30, 0),
        "Payment Receipts": (30, 0, 0, 30),
        "Translation Report": (30, 9, 0, 21),
    }
    assert set(SAMPLE_CASES) == set(expected)
    for name, result in expected.items():
        p, raw = get_sample(name)
        filename, data = get_sample_file(name)
        extracted = extract_text_from_bytes(data, filename)
        assert p["source_document_text"] == extracted
        assert p["supporting_records_text"] == extract_supporting_records_section(extracted)
        assert p["submitting_party"] == "Claimant"
        assert p["hearing_date"] == p["rebuttal_requested_by"] == ""
        assert p["assessment_date"] == "2027-03-31"
        report = _normalize_report(raw, "Prepared demonstration", p)
        assert counts(report) == result
        assert report["executive_summary"]["hearing_conflict"] == "Insufficient Information"
        if name == "Payment Receipts":
            assert report["narrative_vs_record_conflicts"]
            assert report["delay_breakdown"]["prior_extensions_days"] == 45
            assert [ext["days"] for ext in report["delay_breakdown"]["prior_extensions"]] == [20, 25]
        if name == "Translation Report":
            assert report["delay_breakdown"]["segments"][0]["duration_basis"] == "documented_dependency"


def test_streamlit_samples_and_human_review():
    from streamlit.testing.v1 import AppTest
    app = AppTest.from_file("app.py", default_timeout=60).run()
    assert not app.exception
    def load(name):
        next(w for w in app.selectbox if w.label == "Sample case").select(name)
        next(b for b in app.button if b.label == "Load Sample").click()
        app.run()
        assert not app.exception and not app.error
    for name, expected in (("Engineering Report", "30 d"), ("Payment Receipts", "0 d"), ("Translation Report", "0 d")):
        load(name)
        next(b for b in app.button if b.label == "Run Offline Demo").click()
        app.run()
        assert not app.exception and not app.error
        metrics = {m.label:m.value for m in app.metric}
        assert metrics["Total delay"] == "30 d"
        assert metrics["Needs review"] == expected
        assert metrics["Hearing conflict"] == "Insufficient Information"
        fn, data = get_sample_file(name)
        assert app.session_state["ev_report_original_file"] == (fn, data)
    next(w for w in app.text_input if w.label == "Reviewer name / initials").set_value("AR")
    next(w for w in app.selectbox if w.key and w.key.startswith("ev_review_") and w.key.endswith("_1")).select("needs_review")
    next(w for w in app.text_area if w.key and w.key.endswith("_1") and w.label == "Review remarks").set_value("Check filing log.")
    next(b for b in app.button if b.label == "Save Human Review").click()
    app.run()
    assert not app.exception and not app.error
    assert app.session_state["ev_report"]["human_review"]["reviewed_totals"]["needs_review"] == 21
    next(b for b in app.button if b.label == "Reset Form").click()
    app.run()
    assert not app.exception
    assert not app.session_state.get("ev_sample_payload")
    assert not app.session_state.get("ev_report")

def test_delivery_dependency_requires_every_link():
    p, raw = get_sample("Translation Report")
    assert counts(_normalize_report(raw, "test", p)) == (30, 9, 0, 21)
    for field in ("requirement_quote", "acceptance_quote", "assignment_quote", "delivery_quote", "receipt_quote"):
        tampered = deepcopy(raw)
        tampered["delay_breakdown"]["segments"][0]["dependency_evidence"][field] += " Added invented text."
        assert counts(_normalize_report(tampered, "test", p)) == (30, 0, 9, 21)
    disputed = deepcopy(p)
    disputed["opposing_objection"] = "The need for the translation is disputed."
    assert counts(_normalize_report(raw, "test", disputed)) == (30, 0, 9, 21)
    earlier = deepcopy(p)
    earlier["supporting_records_text"] += "\n1 Mar 2027   /   Earlier delivery record\nThe complete certified translation was already delivered."
    assert counts(_normalize_report(raw, "test", earlier)) == (30, 0, 9, 21)


def test_extension_chain_independent_of_model_and_no_double_counting():
    p, raw = get_sample("Payment Receipts")
    # A model that omits orders cannot hide the two explicit recorded extensions.
    r = _normalize_report(raw, "test", p)
    assert r["delay_breakdown"]["prior_extensions_days"] == 45
    assert counts(r) == (30, 0, 0, 30)
    assert len(r["delay_breakdown"]["prior_extensions"]) == 2
    for ext in r["delay_breakdown"]["prior_extensions"]:
        ref = ext["evidence_references"][0]
        assert ref["id"] in r["evidence_references"]
        assert ref["quote"] in p["supporting_records_text"]
    fabricated = deepcopy(raw)
    fabricated["delay_breakdown"]["prior_extensions"] = [
        {"order": "Order 2", "from_date": "2027-01-15", "to_date": "2027-02-04"},
        {"order": "Order 2", "from_date": "2027-01-15", "to_date": "2027-02-04"},
        {"order": "Order 99", "from_date": "2027-02-04", "to_date": "2027-03-01"},
    ]
    r = _normalize_report(fabricated, "test", p)
    assert r["delay_breakdown"]["prior_extensions_days"] == 45
    assert r["grounding_audit"]["dropped_ungrounded_extensions"] == 1
    ambiguous = deepcopy(p)
    ambiguous["supporting_records_text"] += "\nOrder 4 moved the deadline from 7 February to 1 March 2027."
    r = _normalize_report(raw, "test", ambiguous)
    assert r["delay_breakdown"]["prior_extensions_days"] == 0
    assert r["grounding_audit"]["dropped_ungrounded_extensions"] >= 1
    # Requested periods are not evidence of granted extensions.
    requested = deepcopy(p)
    requested["supporting_records_text"] = "Counsel requested an extension from 4 February to 1 March 2027."
    assert _normalize_report(fabricated, "test", requested)["delay_breakdown"]["prior_extensions_days"] == 0


def test_authority_applications_and_pdf_use_same_verified_catalog():
    from kb_evidence import VERIFIED_AUTHORITIES
    from itertools import combinations
    results = []
    for name in SAMPLE_CASES:
        p, raw = get_sample(name)
        raw["authorities"] = [{"id": row["id"], "application_to_case": "Invented generic legal conclusion.", "source": "https://example.invalid"} for row in VERIFIED_AUTHORITIES]
        r = _normalize_report(raw, "test", p)
        results.append({a["id"]: a["application_to_case"] for a in r["authorities"]})
        assert len(r["authorities"]) == len(VERIFIED_AUTHORITIES) == 8
        assert all(a["source"].startswith("https://") and "example.invalid" not in a["source"] and a["authority_excerpt"] for a in r["authorities"])
        assert all("Invented generic legal conclusion" not in a["application_to_case"] for a in r["authorities"])
        assert "Comparative reference only" in next(a["application_to_case"] for a in r["authorities"] if a["id"] == "lcia_2020_art_14_22")
        assert "104" in next(a["relevant_provision"] for a in r["authorities"] if "china_machine" in a["id"])
        for option in r["scenarios"]:
            assert all(option[k] for k in ("fairness_impact", "efficiency_impact", "party_rights_impact", "additional_procedural_steps", "recommended_measures"))
            assert "Insufficient" in option["delay_timetable_impact"] or "unconfirmed" in option["delay_timetable_impact"] or "cannot" in option["delay_timetable_impact"]
        md = build_markdown_report(r,p)
        pdf = PdfReader(BytesIO(build_pdf_report(r,p)))
        pdf_text = "\n".join(page.extract_text() for page in pdf.pages)
        assert "Source excerpt" in md and "Source excerpt" in pdf_text
        assert "Executive Summary" in pdf.pages[0].extract_text()
        if name == "Payment Receipts":
            assert "45 calendar days" in md and "45 calendar days" in pdf_text
    for left, right in combinations(results, 2):
        assert all(left[k] != right[k] for k in left)


def test_unknown_rules_and_missing_response_window():
    p, raw = get_sample("Translation Report")
    p["applicable_rules"] = p["arbitration_seat"] = ""
    p["rebuttal_days_needed"] = None
    r = _normalize_report(raw, "test", p)
    direct = [a for a in r["authorities"] if a["scope_type"] in ("governing_rule", "seat_statute", "comparative_rule", "case_law")]
    assert all("Unconfirmed" in a["applicability_tier"] for a in direct)
    report = build_markdown_report(r,p)
    assert "None calendar days" not in report and "0-day (or adjusted)" not in report
    assert r["executive_summary"]["hearing_conflict"] == "Insufficient Information"


def test_source_only_fallback_without_sample_fixture_or_model_citations():
    # Same normalization as an ordinary uploaded filing; no prepared JSON or
    # sample title used by the classification rule.
    p, _ = get_sample("Translation Report")
    p["case_title"] = "Unrelated title for regression test"
    r = _normalize_report({}, "test unstructured response", p)
    assert counts(r) == (30, 9, 0, 21)
    changed = deepcopy(p)
    changed["supporting_records_text"] = changed["supporting_records_text"].replace("All 100 pages are included", "All 50 pages are included")
    assert counts(_normalize_report({}, "test", changed)) != (30, 9, 0, 21)
    p, _ = get_sample("Payment Receipts")
    p["case_title"] = "A different filing title"
    r = _normalize_report({}, "test", p)
    assert counts(r) == (30, 0, 0, 30)
    assert r["delay_breakdown"]["prior_extensions_days"] == 45
    assert r["narrative_vs_record_conflicts"]
    assert r["duplicate_evidence_flags"] and "same five payees" in r["duplicate_evidence_flags"][0]
    assert any("same five payees" in ref["quote"] for ref in r["evidence_references"].values())


def test_live_original_cases_if_enabled():
    """Explicit opt-in: calls Gemini, consumes API quota, never substitutes fixtures."""
    from dotenv import load_dotenv
    load_dotenv()
    if os.getenv("EVILENS_RUN_LIVE_TESTS") != "1":
        pytest.skip("Set EVILENS_RUN_LIVE_TESTS=1 to run the three real Gemini assessments.")
    from services import analyze_late_evidence
    if not (os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY")):
        pytest.fail("Live assessment requested but no API key is configured.")
    expected = {"Engineering Report": (30, 0, 30, 0),
                "Payment Receipts": (30, 0, 0, 30),
                "Translation Report": (30, 9, 0, 21)}
    for name, target in expected.items():
        p, _ = get_sample(name)
        result = analyze_late_evidence(p)
        assert counts(result) == target, f"{name}: {counts(result)}; expected {target}"
        assert result["executive_summary"]["hearing_conflict"] == "Insufficient Information"
        if name == "Payment Receipts":
            assert result["delay_breakdown"]["prior_extensions_days"] == 45
            assert result["narrative_vs_record_conflicts"]
        assert build_pdf_report(result,p).startswith(b"%PDF")


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_") and name != "test_live_original_cases_if_enabled" and callable(fn):
            fn()
            print("[PASS]", name)
