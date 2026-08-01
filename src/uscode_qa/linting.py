"""Deterministic pre-judge validation (WP-8): schema/source checks, forbidden
law/citation references, ambiguous-reference checks, and question/answer form.

LLM judging is reserved for conditions that cannot be tested exactly; every
rule implemented here is a hard, code-checkable predicate.
"""

from __future__ import annotations

import re

from uscode_qa.evidence import validate_evidence_spans
from uscode_qa.models import GeneratedCandidate
from uscode_qa.provision_units import ProvisionUnit
from uscode_qa.settings import get_settings
from uscode_qa.single_provision import validate_single_provision_support
from uscode_qa.statutory_nodes import StatutoryNode

_MAX_ANSWER_SENTENCES = 2
_MAX_ANSWER_WORDS = 80

_REJECTED_QUESTION_START_RE = re.compile(
    r"^(Explain|Describe|Discuss|Why|Summarize|How does)\b", re.IGNORECASE
)
_GENERAL_RULE_RE = re.compile(r"\bgeneral rule\b|\ball the requirements\b|\ball requirements\b", re.IGNORECASE)


def _word_boundary_search(term: str, text: str) -> bool:
    pattern = r"(?<!\w)" + re.escape(term) + r"(?!\w)"
    return re.search(pattern, text, re.IGNORECASE) is not None


class ForbiddenTermConfig:
    def __init__(self, raw: dict):
        self.law_names: list[str] = raw.get("law_names", [])
        self.citation_markers: list[str] = raw.get("citation_markers", [])
        self.source_dependent_phrases: list[str] = raw.get("source_dependent_phrases", [])
        self.bare_actor_terms: list[str] = raw.get("bare_actor_terms", [])
        self.unresolved_referents: list[str] = raw.get("unresolved_referents", [])

    @classmethod
    def load(cls) -> "ForbiddenTermConfig":
        return cls(get_settings().load_yaml_config("forbidden_question_terms.yaml"))


def check_forbidden_references(text: str, cfg: ForbiddenTermConfig) -> list[str]:
    reasons: list[str] = []
    for name in cfg.law_names:
        if _word_boundary_search(name, text):
            reasons.append("QUESTION_NAMES_LAW")
            break
    for marker in cfg.citation_markers:
        if marker in text:
            reasons.append("QUESTION_CONTAINS_CITATION")
            break
    if re.search(r"§|\bsection\s+\d|\bsubsection\s*\(|\bparagraph\s*\(|\bsubparagraph\s*\(", text, re.IGNORECASE):
        reasons.append("QUESTION_CONTAINS_CITATION")
    for phrase in cfg.source_dependent_phrases:
        if phrase.lower() in text.lower():
            reasons.append("QUESTION_REFERS_TO_SECTION_OR_PROVISION")
            break
    return sorted(set(reasons))


def check_ambiguous_actor_or_referent(text: str, cfg: ForbiddenTermConfig) -> list[str]:
    """Deliberately narrow: only patterns with near-zero false-positive risk.

    A blanket "flag any it/they/them/this/that followed by a verb" rule was
    tried and removed — on real FERPA pilot output it fired on ordinary
    relative clauses ("agency that has...") and single-clear-antecedent
    anaphora ("students... available to them") with a 100% false-positive
    rate in manual review, silently discarding compliant candidates before
    they ever reached the judge. Genuine multiple-plausible-antecedent
    ambiguity requires real language understanding to detect, not regex, so
    it is left to the judge (AMBIGUOUS_ACTOR_OR_REFERENT is also a judge hard-
    failure code) rather than gated here.
    """
    for term in cfg.bare_actor_terms:
        if _word_boundary_search(term, text):
            # A bare actor term is only ambiguous if not immediately followed by
            # a qualifying phrase (e.g. "Secretary of Education").
            pattern = re.escape(term) + r"(?!\s+of\s+\w)"
            if re.search(r"(?<!\w)" + pattern, text):
                return ["AMBIGUOUS_ACTOR_OR_REFERENT"]
    for referent in ("such entity", "such agency"):
        if referent.lower() in text.lower():
            return ["AMBIGUOUS_ACTOR_OR_REFERENT"]
    return []


def check_question_form(question: str) -> list[str]:
    """Rejects only unambiguous open-ended forms. A conditional/fact-pattern
    clause preceding the interrogative core (e.g. "If X occurs, may Y?") is
    valid and common, so no leading-word whitelist is enforced here — the
    judge supplements this heuristic per WP-8.4."""
    stripped = question.strip()
    if _REJECTED_QUESTION_START_RE.match(stripped):
        return ["OPEN_ENDED_QUESTION"]
    if _GENERAL_RULE_RE.search(stripped):
        return ["OPEN_ENDED_QUESTION"]
    if not stripped.endswith("?"):
        return ["NOT_BINARY_OR_SHORT_ANSWER"]
    return []


def check_answer_form(answer: str, answer_type: str, cfg: ForbiddenTermConfig) -> list[str]:
    reasons: list[str] = []
    stripped = answer.strip()

    if answer_type == "yes_no" and not (stripped.startswith("Yes.") or stripped.startswith("No.")):
        reasons.append("ANSWER_NOT_ENTAILED")

    sentence_count = len([s for s in re.split(r"(?<=[.!?])\s+", stripped) if s.strip()])
    if sentence_count > _MAX_ANSWER_SENTENCES:
        reasons.append("NOT_BINARY_OR_SHORT_ANSWER")

    word_count = len(stripped.split())
    if word_count > _MAX_ANSWER_WORDS:
        reasons.append("NOT_BINARY_OR_SHORT_ANSWER")

    for marker in cfg.citation_markers:
        if marker in stripped:
            reasons.append("QUESTION_CONTAINS_CITATION")
            break
    for name in cfg.law_names:
        if _word_boundary_search(name, stripped):
            reasons.append("QUESTION_NAMES_LAW")
            break

    return sorted(set(reasons))


def check_schema_and_source(
    candidate: GeneratedCandidate,
    provision_unit: ProvisionUnit,
    law_id: str,
    eligible_provision_unit_ids: set[str],
) -> list[str]:
    reasons: list[str] = []
    if not candidate.question.strip() or not candidate.answer.strip():
        reasons.append("SCHEMA_INVALID")
    if candidate.answer_type not in ("yes_no", "short_answer"):
        reasons.append("SCHEMA_INVALID")
    if candidate.provision_unit_id not in eligible_provision_unit_ids:
        reasons.append("PRIMARY_SOURCE_MISMATCH")
    if candidate.single_provision_answerable is not True:
        reasons.append("REQUIRES_MULTIPLE_PROVISIONS")
    if candidate.additional_supporting_provisions_required:
        reasons.append("REQUIRES_MULTIPLE_PROVISIONS")
    return sorted(set(reasons))


def validate_candidate(
    candidate: GeneratedCandidate,
    provision_unit: ProvisionUnit,
    nodes_by_id: dict[str, StatutoryNode],
    law_id: str,
    eligible_provision_unit_ids: set[str],
    cfg: ForbiddenTermConfig | None = None,
) -> list[str]:
    """Runs every deterministic WP-8 check. Empty return means the candidate
    survives deterministic validation and is eligible for judging."""
    cfg = cfg or ForbiddenTermConfig.load()
    reasons: list[str] = []

    reasons += check_schema_and_source(candidate, provision_unit, law_id, eligible_provision_unit_ids)
    reasons += check_forbidden_references(candidate.question, cfg)
    reasons += check_ambiguous_actor_or_referent(candidate.question, cfg)
    reasons += check_question_form(candidate.question)
    reasons += check_answer_form(candidate.answer, candidate.answer_type.value, cfg)
    reasons += validate_evidence_spans(candidate, provision_unit, nodes_by_id)
    reasons += validate_single_provision_support(candidate, provision_unit)

    return sorted(set(reasons))
