"""Cross-stage data contracts (work plan section 7): generated candidates,
pool candidates, judgments, and final records."""

from __future__ import annotations

from enum import Enum
from typing import Optional

from pydantic import BaseModel, Field


class AnswerType(str, Enum):
    YES_NO = "yes_no"
    SHORT_ANSWER = "short_answer"


class EvidenceSpan(BaseModel):
    node_id: str
    quote: str


class GeneratedCandidate(BaseModel):
    """Raw structured output from the generator model (WP-7)."""

    question: str
    answer: str
    answer_type: AnswerType
    provision_unit_id: str
    primary_node_id: str
    single_provision_answerable: bool
    additional_supporting_provisions_required: list[str] = Field(default_factory=list)
    evidence_spans: list[EvidenceSpan]
    topic: str
    actor: str


class AttemptRecord(BaseModel):
    """Complete record of one raw generation attempt, regardless of outcome.

    Written for every candidate the generator returns — accepted, rejected by
    deterministic validation, or rejected as a duplicate — so the full
    generation history (including low-scored and auto-rejected items) is
    available for later human-annotator agreement studies, not just the
    frozen pool. `rejections.jsonl` is a filtered view of this same data
    (outcome != "accepted").
    """

    candidate_id: str
    law_id: str
    outcome: str  # "accepted" | "rejected_deterministic" | "rejected_duplicate"
    stage: str
    reason_codes: list[str] = Field(default_factory=list)
    detail: str = ""

    question: str
    answer: str
    answer_type: Optional[str] = None
    topic: Optional[str] = None
    actor: Optional[str] = None
    evidence_spans: list[EvidenceSpan] = Field(default_factory=list)
    single_provision_answerable: Optional[bool] = None
    additional_supporting_provisions_required: list[str] = Field(default_factory=list)

    provision_unit_id: Optional[str] = None
    primary_node_id: Optional[str] = None
    pool_version: Optional[int] = None

    generator_model: Optional[str] = None
    generator_prompt_sha256: Optional[str] = None
    generation_request_id: Optional[str] = None
    input_tokens: Optional[int] = None
    output_tokens: Optional[int] = None


# Backwards-compatible alias: every rejection is an AttemptRecord with
# outcome != "accepted".
RejectionRecord = AttemptRecord


class GenerationProvenance(BaseModel):
    uscode_release_point: str
    generator_model: str
    generator_prompt_sha256: str
    generation_request_id: str
    input_tokens: Optional[int] = None
    output_tokens: Optional[int] = None


class Candidate(BaseModel):
    """A deterministically-validated candidate eligible for judging (WP-8/schemas/candidate.schema.json)."""

    candidate_id: str
    law_id: str
    question: str
    answer: str
    answer_type: AnswerType
    topic: str
    actor: str
    source_location: str
    provision_unit_id: str
    primary_node_id: str
    evidence_spans: list[EvidenceSpan]
    review_context_node_ids: list[str] = Field(default_factory=list)
    provenance: GenerationProvenance
    pool_version: int = 1
    attempt_generation: int = 1


class DimensionScores(BaseModel):
    single_provision_grounding: int
    whole_law_consistency: int
    question_clarity: int
    answer_directness: int
    usefulness: int

    @property
    def total(self) -> int:
        return (
            self.single_provision_grounding
            + self.whole_law_consistency
            + self.question_clarity
            + self.answer_directness
            + self.usefulness
        )


class JudgePassResult(BaseModel):
    pass_name: str  # "A" or "B"
    scores: DimensionScores
    total: int
    hard_failures: list[str] = Field(default_factory=list)
    additional_provision_needed: bool = False
    needed_node_ids: list[str] = Field(default_factory=list)
    conflicting_node_ids: list[str] = Field(default_factory=list)
    reviewed_node_ids: list[str] = Field(default_factory=list)
    rationale: str
    judge_model: str
    judge_prompt_sha256: str
    judge_request_id: str


class Judgment(BaseModel):
    candidate_id: str
    pass_a: JudgePassResult
    pass_b: JudgePassResult
    eligible: bool
    final_score: int
    combined_hard_failures: list[str]


class SelectionInfo(BaseModel):
    pool_version: int
    rank_within_law: int
    selected: bool


class FinalRecord(BaseModel):
    id: str
    law_id: str
    question: str
    answer: str
    answer_type: AnswerType
    topic: str
    source: dict
    evidence_spans: list[EvidenceSpan]
    review_context: dict
    provenance: dict
    judgment: dict
    selection: SelectionInfo
