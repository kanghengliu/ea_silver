"""Candidate-pool assembly (WP-5 pool-building loop, WP-8 validation, WP-8.8 dedup)."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Callable

from uscode_qa.deduplication import DuplicateIndex
from uscode_qa.linting import ForbiddenTermConfig, validate_candidate
from uscode_qa.models import AttemptRecord, Candidate, GeneratedCandidate, GenerationProvenance
from uscode_qa.provision_units import ProvisionUnit
from uscode_qa.retrieval import ReviewIndex, retrieve_review_context
from uscode_qa.sampling import SamplingPlanItem, build_sampling_plan
from uscode_qa.statutory_nodes import StatutoryNode

GenerateFn = Callable[[ProvisionUnit, int, list[dict]], tuple[list[GeneratedCandidate], str, str, int, int]]


@dataclass
class PoolBuildResult:
    accepted: list[Candidate] = field(default_factory=list)
    attempts: list[AttemptRecord] = field(default_factory=list)
    rejections: list[AttemptRecord] = field(default_factory=list)
    raw_attempt_count: int = 0
    rounds_used: int = 0


def _attempt_record(
    outcome: str,
    stage: str,
    reason_codes: list[str],
    candidate_id: str,
    law_id: str,
    unit: ProvisionUnit,
    generated: GeneratedCandidate,
    generator_model: str,
    prompt_hash: str,
    request_id: str,
    input_tokens: int,
    output_tokens: int,
) -> AttemptRecord:
    return AttemptRecord(
        candidate_id=candidate_id,
        law_id=law_id,
        outcome=outcome,
        stage=stage,
        reason_codes=reason_codes,
        question=generated.question,
        answer=generated.answer,
        answer_type=generated.answer_type.value,
        topic=generated.topic,
        actor=generated.actor,
        evidence_spans=generated.evidence_spans,
        single_provision_answerable=generated.single_provision_answerable,
        additional_supporting_provisions_required=generated.additional_supporting_provisions_required,
        provision_unit_id=unit.provision_unit_id,
        primary_node_id=unit.primary_node_id,
        generator_model=generator_model,
        generator_prompt_sha256=prompt_hash,
        generation_request_id=request_id,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
    )


def _to_candidate(
    generated: GeneratedCandidate,
    unit: ProvisionUnit,
    law_id: str,
    release_point: str,
    generator_model: str,
    prompt_hash: str,
    request_id: str,
    input_tokens: int,
    output_tokens: int,
    review_node_ids: list[str],
) -> Candidate:
    return Candidate(
        candidate_id=f"{law_id.lower()}-{uuid.uuid4().hex[:12]}",
        law_id=law_id,
        question=generated.question,
        answer=generated.answer,
        answer_type=generated.answer_type,
        topic=generated.topic,
        actor=generated.actor,
        source_location=unit.source_location,
        provision_unit_id=unit.provision_unit_id,
        primary_node_id=unit.primary_node_id,
        evidence_spans=generated.evidence_spans,
        review_context_node_ids=review_node_ids,
        provenance=GenerationProvenance(
            uscode_release_point=release_point,
            generator_model=generator_model,
            generator_prompt_sha256=prompt_hash,
            generation_request_id=request_id,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
        ),
    )


def build_candidate_pool(
    law_id: str,
    eligible_units: list[ProvisionUnit],
    review_index: ReviewIndex,
    nodes_by_id: dict[str, StatutoryNode],
    generate_fn: GenerateFn,
    release_point: str,
    generator_model: str,
    target_pool_size: int = 200,
    oversample_factor: float = 1.6,
    configured_max_per_unit: int = 3,
    max_rounds: int = 6,
    max_attempts_per_unit: int = 4,
    progress_callback: Callable[[str], None] | None = None,
    on_attempt: Callable[[AttemptRecord], None] | None = None,
    on_accepted: Callable[[Candidate], None] | None = None,
) -> PoolBuildResult:
    """Per-unit quotas are pursued with a stick-with-it retry loop: each unit is
    generated against repeatedly (feeding back every prior attempt for that
    same unit, accepted or rejected) until its quota of accepted candidates is
    met or `max_attempts_per_unit` is exhausted, before moving to the next
    unit. This is what actually gives the generator a chance to learn from a
    rejection — requesting a unit once per round and never returning to it
    (the previous behavior) meant `prior_attempts` was almost always empty.

    `on_attempt`/`on_accepted`, if given, fire the moment each record exists —
    callers should use these to stream results to disk immediately rather than
    only persisting the returned PoolBuildResult after this function returns,
    so a downstream bug (e.g. in ranking) can never lose already-paid-for API
    work that already happened here.
    """

    def emit(msg: str) -> None:
        if progress_callback:
            progress_callback(msg)

    def emit_attempt(record: AttemptRecord) -> None:
        if on_attempt:
            on_attempt(record)

    def emit_accepted(candidate: Candidate) -> None:
        if on_accepted:
            on_accepted(candidate)

    result = PoolBuildResult()
    dup_index = DuplicateIndex()
    cfg = ForbiddenTermConfig.load()
    units_by_id = {u.provision_unit_id: u for u in eligible_units}
    eligible_ids = set(units_by_id)
    unit_history: dict[str, list[dict]] = {}

    def record_history(unit: ProvisionUnit, question: str, outcome: str, reason_codes: list[str]) -> None:
        unit_history.setdefault(unit.provision_unit_id, []).append(
            {"outcome": outcome, "question": question, "reason_codes": reason_codes}
        )

    def pursue_unit(unit: ProvisionUnit, quota: int) -> int:
        """Retry loop for one provision unit. Returns the number accepted."""
        review_context = retrieve_review_context(review_index, unit)
        obtained = 0
        attempt_num = 0
        while obtained < quota and attempt_num < max_attempts_per_unit and len(result.accepted) < target_pool_size:
            attempt_num += 1
            history = unit_history.get(unit.provision_unit_id, [])
            request_count = quota - obtained
            emit(
                f"  [{unit.source_location}] attempt {attempt_num}/{max_attempts_per_unit}: "
                f"requesting {request_count} candidate(s) ({len(history)} prior attempt(s) known) ..."
            )
            generated, request_id, prompt_hash, in_tok, out_tok = generate_fn(unit, request_count, history)
            result.raw_attempt_count += len(generated)
            emit(f"    -> got {len(generated)} candidate(s) (in={in_tok} out={out_tok} tokens)")

            for gen_candidate in generated:
                if obtained >= quota or len(result.accepted) >= target_pool_size:
                    break
                attempt_id = f"attempt-{uuid.uuid4().hex[:12]}"

                reasons = validate_candidate(gen_candidate, unit, nodes_by_id, law_id, eligible_ids, cfg)
                if reasons:
                    record = _attempt_record(
                        "rejected_deterministic", "deterministic_validation", reasons,
                        attempt_id, law_id, unit, gen_candidate,
                        generator_model, prompt_hash, request_id, in_tok, out_tok,
                    )
                    result.attempts.append(record)
                    result.rejections.append(record)
                    emit_attempt(record)
                    record_history(unit, gen_candidate.question, "rejected_deterministic", reasons)
                    emit(f"       REJECTED ({','.join(reasons)}): {gen_candidate.question[:90]!r}")
                    continue

                candidate = _to_candidate(
                    gen_candidate, unit, law_id, release_point, generator_model,
                    prompt_hash, request_id, in_tok, out_tok, review_context.all_reviewed_node_ids,
                )

                is_dup, dup_reason = dup_index.is_duplicate(candidate)
                if is_dup:
                    record = _attempt_record(
                        "rejected_duplicate", "deduplication", [dup_reason or "SUBSTANTIAL_DUPLICATE"],
                        candidate.candidate_id, law_id, unit, gen_candidate,
                        generator_model, prompt_hash, request_id, in_tok, out_tok,
                    )
                    result.attempts.append(record)
                    result.rejections.append(record)
                    emit_attempt(record)
                    record_history(unit, gen_candidate.question, "rejected_duplicate", [dup_reason or "SUBSTANTIAL_DUPLICATE"])
                    emit(f"       DUPLICATE ({dup_reason}): {gen_candidate.question[:90]!r}")
                    continue

                dup_index.add(candidate)
                result.accepted.append(candidate)
                accepted_record = _attempt_record(
                    "accepted", "accepted", [],
                    candidate.candidate_id, law_id, unit, gen_candidate,
                    generator_model, prompt_hash, request_id, in_tok, out_tok,
                )
                result.attempts.append(accepted_record)
                emit_attempt(accepted_record)
                emit_accepted(candidate)
                record_history(unit, gen_candidate.question, "accepted", [])
                obtained += 1
                emit(f"       ACCEPTED {candidate.candidate_id}: {gen_candidate.question[:90]!r}")

        if obtained < quota:
            emit(
                f"  [{unit.source_location}] gave up after {attempt_num} attempt(s): "
                f"only {obtained}/{quota} accepted"
            )
        return obtained

    round_num = 0
    remaining_units = list(eligible_units)
    while len(result.accepted) < target_pool_size and round_num < max_rounds and remaining_units:
        round_num += 1
        result.rounds_used = round_num
        still_needed = target_pool_size - len(result.accepted)
        plan = build_sampling_plan(
            remaining_units,
            target_pool_size=still_needed,
            oversample_factor=oversample_factor if round_num == 1 else 2.5,
            configured_max_per_unit=configured_max_per_unit,
        )
        emit(f"[round {round_num}] plan covers {len(plan)} provision units, still need {still_needed}")

        for item in plan:
            if len(result.accepted) >= target_pool_size:
                break
            unit = units_by_id[item.provision_unit_id]
            pursue_unit(unit, item.num_requested)
            emit(f"  [pool {len(result.accepted)}/{target_pool_size}]")

        remaining_units = [u for u in eligible_units if dup_index.provision_unit_counts.get(u.provision_unit_id, 0) < configured_max_per_unit * 3]

    return result
