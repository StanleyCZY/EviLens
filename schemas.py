from dataclasses import dataclass, field
from typing import List


@dataclass
class EvidenceCaseInput:
    case_title: str
    stage: str
    submitting_party: str
    late_reason: str
    opposing_objection: str
    evidence_summary: str
    rebuttal_days_needed: int = 7


@dataclass
class AuthorityRecord:
    authority: str
    relevant_provision: str
    legal_principle: str
    application: str
    verification_status: str
    source: str


@dataclass
class ScenarioOutcome:
    option_name: str
    fairness_impact: str
    efficiency_impact: str
    procedural_steps_added: str
    key_risks: List[str] = field(default_factory=list)
    supporting_anchors: List[str] = field(default_factory=list)


@dataclass
class TribunalAssessmentReport:
    generated_at: str
    model_used: str
    core_principle: str
    disclaimer: str
    party_positions: dict
    four_factor_balance: dict
    scenarios: List[ScenarioOutcome]
    authorities: List[AuthorityRecord]
    tribunal_questions: List[str]