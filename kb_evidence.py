"""Knowledge base of procedural authorities for EviLens v2.0."""

KB_VERSION = "2.0.0"

VERIFIED_AUTHORITIES = [
    {
        "id": "uncitral_2021_art_17_1",
        "short_title": "UNCITRAL Rules (2021) — Art. 17(1)",
        "authority": "UNCITRAL Arbitration Rules (2021)",
        "relevant_provision": "Article 17(1) (Conduct of Proceedings, Equality & Efficiency)",
        "legal_principle": (
            "Subject to the Rules, the arbitral tribunal may conduct the arbitration in "
            "such manner as it considers appropriate, provided that the parties are "
            "treated with equality and that at an appropriate stage of the proceedings "
            "each party is given a reasonable opportunity of presenting its case. The "
            "tribunal shall exercise its discretion to avoid unnecessary delay and "
            "expense and provide a fair and efficient process."
        ),
        "application": (
            "Baseline procedural discretion rule for balancing party equality, "
            "reasonable opportunity to respond, delay avoidance, and cost control."
        ),
        "verification_status": "Verified (Rule text)",
        "source": "https://uncitral.un.org/sites/default/files/media-documents/uncitral/en/21-07996_expedited-arbitration-e-ebook.pdf",
        "scope_type": "governing_rule",
        "applicable_rules": ["UNCITRAL"],
        "applicable_seats": ["ALL"],
        "binding_status": "Binding when UNCITRAL Rules apply",
    },
    {
        "id": "uncitral_2021_art_17_2_27_4",
        "short_title": "UNCITRAL Rules (2021) — Art. 17(2) & 27(4)",
        "authority": "UNCITRAL Arbitration Rules (2021)",
        "relevant_provision": "Article 17(2) (Timetable & Time Periods) and Article 27(4) (Evidence Assessment)",
        "legal_principle": (
            "Under Article 17(2), the tribunal establishes the provisional timetable "
            "and may, at any time after inviting the parties to express their views, "
            "extend or abridge any period of time prescribed under the Rules or agreed "
            "by the parties. Under Article 27(4), the tribunal shall determine the "
            "admissibility, relevance, materiality and weight of the evidence offered."
        ),
        "application": (
            "Core framework for evaluating deadline modifications (with tribunal-set "
            "procedural-order deadlines also engaging Art. 17(1) case-management "
            "discretion), unrequested late filings, and evidentiary admissibility, "
            "materiality, and weight."
        ),
        "verification_status": "Verified (Rule text)",
        "source": "https://uncitral.un.org/sites/default/files/media-documents/uncitral/en/21-07996_expedited-arbitration-e-ebook.pdf",
        "scope_type": "governing_rule",
        "applicable_rules": ["UNCITRAL"],
        "applicable_seats": ["ALL"],
        "binding_status": "Binding when UNCITRAL Rules apply",
    },
    {
        "id": "sg_iaa_1994_sch1_art_18_19_2",
        "short_title": "Singapore IAA (1994) — Art. 18 & 19(2)",
        "authority": "Singapore International Arbitration Act 1994",
        "relevant_provision": "First Schedule (UNCITRAL Model Law), Article 18 & Article 19(2)",
        "legal_principle": (
            "Under Article 18, the parties shall be treated with equality and each "
            "party shall be given a full opportunity of presenting its case (mandatory "
            "norm of natural justice). Under Article 19(2), failing party agreement, "
            "the tribunal may conduct the arbitration as it considers appropriate, "
            "including the power to determine the admissibility, relevance, materiality "
            "and weight of any evidence."
        ),
        "application": (
            "Seat-level statutory framework for Singapore-seated arbitrations governing "
            "equality/opportunity to present a case and evidentiary discretion."
        ),
        "verification_status": "Verified (Statute — First Schedule)",
        "source": "https://sso.agc.gov.sg/act/iaa1994?ProvIds=Sc1-",
        "scope_type": "seat_statute",
        "applicable_rules": ["ALL"],
        "applicable_seats": ["Singapore"],
        "binding_status": "Mandatory / governing lex arbitri when seated in Singapore",
    },
    {
        "id": "lcia_2020_art_14_22",
        "short_title": "LCIA Rules (2020) — Art. 14.1, 14.4, 22.1(ii) & (vi)",
        "authority": "LCIA Arbitration Rules (2020)",
        "relevant_provision": "Article 14.1(i)–(ii), Article 14.4, Article 22.1(ii) & Article 22.1(vi)",
        "legal_principle": (
            "In the 2020 LCIA Rules (effective 1 October 2020), Article 14.1(i)–(ii) "
            "sets the tribunal's general duties to act fairly and impartially and to "
            "adopt procedures avoiding unnecessary delay and expense (these moved from "
            "Art. 14.4 in the 2014 Rules). Article 14.4 (2020) encourages joint party "
            "proposals on procedure. Article 22.1(ii) empowers the tribunal to abridge "
            "or extend time periods (even after expiry), and Article 22.1(vi) permits "
            "deciding whether to apply strict rules of evidence as to admissibility, "
            "relevance or weight."
        ),
        "application": (
            "Institutional benchmark for fair/expeditious case management, retroactive "
            "time extensions, and flexible evidence rules. Comparative only unless the "
            "parties agreed to LCIA Rules."
        ),
        "verification_status": "Needs Manual Check (Cross-check exact wording on official LCIA 2020 page)",
        "source": "https://www.lcia.org/Dispute_Resolution_Services/lcia-arbitration-rules-2020.aspx",
        "scope_type": "comparative_rule",
        "applicable_rules": ["LCIA"],
        "applicable_seats": ["ALL"],
        "binding_status": "Binding only when LCIA Rules apply; comparative otherwise",
    },
    {
        "id": "iba_2020_art_9",
        "short_title": "IBA Rules on Evidence (2020) — Art. 9",
        "authority": "IBA Rules on the Taking of Evidence in International Arbitration (2020)",
        "relevant_provision": "Article 9.1 & Article 9.2 (Admissibility and Assessment of Evidence)",
        "legal_principle": (
            "Under Article 9.1, the tribunal determines the admissibility, relevance, "
            "materiality and weight of evidence. Under Article 9.2, the tribunal shall "
            "exclude evidence on grounds including lack of sufficient relevance or "
            "materiality, legal impediment or privilege, unreasonable burden, or "
            "compelling considerations of procedural economy, proportionality, fairness "
            "or equality (Art. 9.2(g))."
        ),
        "application": (
            "Widely used soft-law framework for weighing materiality, burden, "
            "duplication, proportionality, and procedural economy on late exhibits."
        ),
        "verification_status": "Verified (Rule text)",
        "source": "https://www.ibanet.org/MediaHandler?id=def0807b-9fec-43ef-b624-f2cb2af7cf7b",
        "scope_type": "guidance",
        "applicable_rules": ["ALL"],
        "applicable_seats": ["ALL"],
        "binding_status": "Non-binding guidance (unless adopted by parties/PO1)",
    },
    {
        "id": "uncitral_notes_2016_2023_p74",
        "short_title": "UNCITRAL Notes (2016/2023) — para. 74",
        "authority": "UNCITRAL Notes on Organizing Arbitral Proceedings (2016, supplemented in 2023)",
        "relevant_provision": "Note on Documentary Evidence — Time-limits & Late Submission (para. 74)",
        "legal_principle": (
            "Non-binding procedural checklist (2nd edition adopted 2016; subsequently "
            "supplemented by additional notes in 2023 and 2026). Paragraph 74 (2016 text) "
            "provides that the arbitral tribunal may clarify the consequences of late "
            "submissions of evidence and how it intends to deal with requests to accept "
            "late submissions."
        ),
        "application": (
            "Non-binding practical checklist for structuring deadlines, rebuttal "
            "windows, and hearing schedule controls. Does not create mandatory law."
        ),
        "verification_status": "Verified (2016 Notes para. 74; check 2023/2026 supplement)",
        "source": "https://uncitral.un.org/sites/default/files/media-documents/uncitral/en/arb-notes-2016-e.pdf",
        "scope_type": "guidance",
        "applicable_rules": ["ALL"],
        "applicable_seats": ["ALL"],
        "binding_status": "Non-binding practical guidance",
    },
    {
        "id": "sgca_2020_12_china_machine",
        "short_title": "China Machine v Jaguar [2020] SGCA 12",
        "authority": "China Machine New Energy Corp v Jaguar Energy Guatemala LLC [2020] SGCA 12",
        "relevant_provision": "Due process, fair opportunity & procedural discretion",
        "legal_principle": (
            "Requirements of natural justice are context-sensitive; courts review "
            "whether a fair-minded tribunal could reasonably adopt the procedural "
            "measure in the circumstances, balancing fairness with efficiency."
        ),
        "application": (
            "Contextual case-law benchmark (especially relevant to Singapore-seated "
            "arbitrations) for assessing prejudice, prior extensions, and proportionality."
        ),
        "verification_status": "Verified (Case citation)",
        "source": "https://www.elitigation.sg/gd/s/2020_SGCA_12",
        "scope_type": "case_law",
        "applicable_rules": ["ALL"],
        "applicable_seats": ["Singapore"],
        "binding_status": "Binding precedent in Singapore courts (supervisory review context)",
    },
    {
        "id": "nyc_1958_art_v_1_b",
        "short_title": "New York Convention (1958) — Art. V(1)(b)",
        "authority": "New York Convention (1958)",
        "relevant_provision": "Article V(1)(b) (Recognition & Enforcement Stage)",
        "legal_principle": (
            "Post-award ground under which recognition or enforcement of an award "
            "may be refused if the party against whom the award is invoked was unable "
            "to present its case. This is a downstream enforcement risk standard, not "
            "an admissibility rule inside the tribunal."
        ),
        "application": (
            "Enforcement-stage risk warning only; flags whether exclusion or lack of "
            "rebuttal opportunity could expose the eventual award to challenge."
        ),
        "verification_status": "Verified (Treaty text — enforcement-stage reference only)",
        "source": "https://uncitral.un.org/en/texts/arbitration/conventions/foreign_arbitral_awards",
        "scope_type": "enforcement",
        "applicable_rules": ["ALL"],
        "applicable_seats": ["ALL"],
        "binding_status": "Downstream enforcement-stage risk warning only",
    },
]

# Backward-compatibility alias for older modules/imports
EVIDENCE_AUTHORITIES = VERIFIED_AUTHORITIES


def get_authority_applicability(
    entry: dict,
    applicable_rules: str = "",
    seat: str = "",
) -> dict:
    """Classify how an authority applies to a specific case's rules and seat."""
    rules_upper = (applicable_rules or "").upper()
    seat_lower = (seat or "").strip().lower()
    scope_type = entry.get("scope_type", "guidance")

    rule_targets = [r.upper() for r in entry.get("applicable_rules", ["ALL"])]
    seat_targets = [s.lower() for s in entry.get("applicable_seats", ["ALL"])]

    rule_match = "ALL" in rule_targets or any(t in rules_upper for t in rule_targets)
    seat_match = "ALL" in seat_targets or any(t in seat_lower for t in seat_targets)

    if scope_type == "governing_rule":
        if rule_match:
            return {"tier": "Direct / Core Applicable", "is_primary": True}
        return {"tier": "Comparative Reference Only", "is_primary": False}

    if scope_type == "seat_statute":
        if seat_match:
            return {"tier": "Direct / Seat Law (Lex Arbitri)", "is_primary": True}
        return {"tier": "Comparative Reference Only", "is_primary": False}

    if scope_type == "comparative_rule":
        if rule_match:
            return {"tier": "Direct / Core Applicable", "is_primary": True}
        return {"tier": "Comparative Reference Only", "is_primary": False}

    if scope_type == "case_law":
        if seat_match:
            return {"tier": "Supporting Case Law (Seat)", "is_primary": True}
        return {"tier": "Persuasive / Comparative Case Law", "is_primary": False}

    if scope_type == "enforcement":
        return {"tier": "Downstream Enforcement Warning Only", "is_primary": False}

    return {"tier": "Non-Binding Guidance", "is_primary": True}