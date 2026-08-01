"""Numerical LLM judge: pass A (entailment/clarity) and pass B (adversarial
whole-law conflict review) (WP-9, WP-10, WP-11)."""

from __future__ import annotations

import hashlib
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Callable

import anthropic

from uscode_qa.anthropic_client import BatchRequestSpec, call_structured
from uscode_qa.models import Candidate, DimensionScores, JudgePassResult, Judgment
from uscode_qa.provision_units import ProvisionUnit
from uscode_qa.review_context import ReviewContext
from uscode_qa.settings import PROMPTS_DIR, get_settings
from uscode_qa.statutory_nodes import StatutoryNode

JUDGE_ENTAILMENT_PROMPT_PATH = PROMPTS_DIR / "judge_entailment.md"
JUDGE_CONFLICT_PROMPT_PATH = PROMPTS_DIR / "judge_conflict.md"
RUBRIC_PROMPT_PATH = PROMPTS_DIR / "rubric.md"
_MAX_REVIEW_NODE_CHARS = 1200


def load_prompt(path: Path) -> tuple[str, str]:
    text = path.read_text()
    return text, hashlib.sha256(text.encode("utf-8")).hexdigest()


def load_judge_system_prompt(pass_prompt_path: Path) -> tuple[str, str]:
    """The judge's actual system prompt is the pass-specific instructions plus
    the shared numerical rubric and hard-failure code vocabulary — both prompt
    files reference "the supplied numerical rubric" and specific failure codes,
    so both must actually be transmitted, not just implied by JSON field names.
    The combined, rendered text is what gets hashed for provenance."""
    pass_text = pass_prompt_path.read_text()
    rubric_text = RUBRIC_PROMPT_PATH.read_text()
    combined = pass_text + "\n\n" + rubric_text
    return combined, hashlib.sha256(combined.encode("utf-8")).hexdigest()


def _allowed_hard_failure_codes() -> list[str]:
    raw = get_settings().load_yaml_config("judge_failure_codes.yaml")
    return list(raw.get("codes", []))


_SCORE_BOUNDS = {
    "single_provision_grounding": (0, 3),
    "whole_law_consistency": (0, 2),
    "question_clarity": (0, 2),
    "answer_directness": (0, 2),
    "usefulness": (0, 1),
}

_SCORE_DESCRIPTIONS = {
    "single_provision_grounding": "Full credit (3): one identifiable primary provision independently "
    "entails the answer, including actor, modality, trigger, object, condition, and result.",
    "whole_law_consistency": "Full credit (2): question states all necessary facts; no applicable "
    "definition, limitation, or exception contradicts or narrows the answer.",
    "question_clarity": "Full credit (2): unambiguous, fully identifies actors/referents, no law/"
    "citation/provision references, understandable without seeing the statute.",
    "answer_directness": "Full credit (2): binary or short, directly responsive, concise, preserves "
    "statutory modality and necessary qualifications.",
    "usefulness": "Full credit (1): tests a meaningful legal proposition; not trivial or duplicative.",
}


def _dimension_schema() -> dict:
    return {
        "type": "object",
        "properties": {
            dim: {"type": "integer", "minimum": lo, "maximum": hi, "description": _SCORE_DESCRIPTIONS[dim]}
            for dim, (lo, hi) in _SCORE_BOUNDS.items()
        },
        "required": list(_SCORE_BOUNDS),
    }


def _hard_failures_schema() -> dict:
    return {
        "type": "array",
        "items": {"type": "string", "enum": _allowed_hard_failure_codes()},
        "description": "Only codes from the rubric's hard-failure vocabulary; empty if none apply.",
    }


def _pass_a_schema() -> dict:
    return {
        "type": "object",
        "properties": {
            "scores": _dimension_schema(),
            "hard_failures": _hard_failures_schema(),
            "supporting_evidence_span_indexes": {"type": "array", "items": {"type": "integer"}},
            "additional_provision_needed": {"type": "boolean"},
            "needed_node_ids": {"type": "array", "items": {"type": "string"}},
            "rationale": {"type": "string"},
        },
        "required": ["scores", "hard_failures", "additional_provision_needed", "rationale"],
    }


def _pass_b_schema() -> dict:
    return {
        "type": "object",
        "properties": {
            "scores": _dimension_schema(),
            "hard_failures": _hard_failures_schema(),
            "conflicting_node_ids": {"type": "array", "items": {"type": "string"}},
            "additional_required_node_ids": {"type": "array", "items": {"type": "string"}},
            "reviewed_node_ids": {"type": "array", "items": {"type": "string"}},
            "rationale": {"type": "string"},
        },
        "required": ["scores", "hard_failures", "reviewed_node_ids", "rationale"],
    }


def render_judge_packet(
    candidate: Candidate,
    unit: ProvisionUnit,
    review_context: ReviewContext,
    nodes_by_id: dict[str, StatutoryNode],
) -> str:
    lines = [
        f"QUESTION: {candidate.question}",
        f"ANSWER: {candidate.answer}",
        f"ANSWER_TYPE: {candidate.answer_type.value}",
        "",
        "PRIMARY PROVISION — may support the answer.",
        f"Source location: {unit.source_location}",
        f"Primary node id: {unit.primary_node_id}",
        "Text, broken out by node (some provisions require inherited lead-in text",
        "from an ancestor node; each line is a separate node with its own node_id):",
    ]
    for node_id in unit.permitted_evidence_node_ids:
        node = nodes_by_id.get(node_id)
        node_text = node.text_exact if node is not None else ""
        lines.append(f"[{node_id}]: {node_text}")
    lines.extend(
        [
            "",
            "EVIDENCE QUOTES SELECTED BY THE GENERATOR (verify each quote is an exact",
            "contiguous substring of the single cited node's text above — a quote",
            "spanning two node lines, or attributed to the wrong node_id, must be",
            "treated as EVIDENCE_QUOTE_INVALID):",
        ]
    )
    for i, span in enumerate(candidate.evidence_spans):
        lines.append(f"[{i}] ({span.node_id}) {span.quote}")

    reviewed_ids = review_context.all_reviewed_node_ids
    if reviewed_ids:
        lines.append("")
        lines.append("REVIEW-ONLY CONTEXT — may reveal a reason to reject, but may not support the answer.")
        for node_id in reviewed_ids:
            node = nodes_by_id.get(node_id)
            if node is None or not node.text_exact.strip():
                continue
            text = node.text_exact.strip()
            if len(text) > _MAX_REVIEW_NODE_CHARS:
                text = text[:_MAX_REVIEW_NODE_CHARS] + "…"
            lines.append(f"[{node_id}]: {text}")

    return "\n".join(lines)


def _clamp_and_recompute(raw_scores: dict) -> DimensionScores:
    clamped = {}
    for dim, (lo, hi) in _SCORE_BOUNDS.items():
        val = int(raw_scores.get(dim, 0))
        clamped[dim] = max(lo, min(hi, val))
    return DimensionScores.model_validate(clamped)


def _sanitize_hard_failures(codes: list[str], allowed: set[str]) -> list[str]:
    return sorted({c for c in codes if c in allowed})


def run_judge_pass_a(
    client: anthropic.Anthropic,
    model: str,
    candidate: Candidate,
    unit: ProvisionUnit,
    review_context: ReviewContext,
    nodes_by_id: dict[str, StatutoryNode],
    use_cache: bool = True,
) -> JudgePassResult:
    system_prompt, prompt_hash = load_judge_system_prompt(JUDGE_ENTAILMENT_PROMPT_PATH)
    packet = render_judge_packet(candidate, unit, review_context, nodes_by_id)
    result = call_structured(
        client,
        model=model,
        system=system_prompt,
        user_content=packet,
        tool_name="submit_judgment",
        tool_description="Submit the single-provision entailment and clarity judgment.",
        input_schema=_pass_a_schema(),
        use_cache=use_cache,
    )
    allowed = set(_allowed_hard_failure_codes())
    scores = _clamp_and_recompute(result.data.get("scores", {}))
    return JudgePassResult(
        pass_name="A",
        scores=scores,
        total=scores.total,
        hard_failures=_sanitize_hard_failures(result.data.get("hard_failures", []), allowed),
        additional_provision_needed=bool(result.data.get("additional_provision_needed", False)),
        needed_node_ids=result.data.get("needed_node_ids", []),
        rationale=result.data.get("rationale", ""),
        judge_model=model,
        judge_prompt_sha256=prompt_hash,
        judge_request_id=result.request_id,
    )


def run_judge_pass_b(
    client: anthropic.Anthropic,
    model: str,
    candidate: Candidate,
    unit: ProvisionUnit,
    review_context: ReviewContext,
    nodes_by_id: dict[str, StatutoryNode],
    use_cache: bool = True,
) -> JudgePassResult:
    system_prompt, prompt_hash = load_judge_system_prompt(JUDGE_CONFLICT_PROMPT_PATH)
    packet = render_judge_packet(candidate, unit, review_context, nodes_by_id)
    result = call_structured(
        client,
        model=model,
        system=system_prompt,
        user_content=packet,
        tool_name="submit_judgment",
        tool_description="Submit the adversarial whole-law conflict review judgment.",
        input_schema=_pass_b_schema(),
        use_cache=use_cache,
    )
    allowed = set(_allowed_hard_failure_codes())
    scores = _clamp_and_recompute(result.data.get("scores", {}))
    return JudgePassResult(
        pass_name="B",
        scores=scores,
        total=scores.total,
        hard_failures=_sanitize_hard_failures(result.data.get("hard_failures", []), allowed),
        conflicting_node_ids=result.data.get("conflicting_node_ids", []),
        needed_node_ids=result.data.get("additional_required_node_ids", []),
        reviewed_node_ids=result.data.get("reviewed_node_ids", []),
        rationale=result.data.get("rationale", ""),
        judge_model=model,
        judge_prompt_sha256=prompt_hash,
        judge_request_id=result.request_id,
    )


def combine_judgment(candidate_id: str, pass_a: JudgePassResult, pass_b: JudgePassResult) -> Judgment:
    """Conservative two-pass combination (WP-11): either pass's hard failures or
    additional-provision findings make the candidate ineligible with score 0;
    otherwise the final score is the minimum of the two pass totals."""
    combined_hard_failures = sorted(set(pass_a.hard_failures) | set(pass_b.hard_failures))
    eligible = (
        not pass_a.hard_failures
        and not pass_b.hard_failures
        and not pass_a.additional_provision_needed
        and not pass_b.needed_node_ids
    )
    final_score = min(pass_a.total, pass_b.total) if eligible else 0
    return Judgment(
        candidate_id=candidate_id,
        pass_a=pass_a,
        pass_b=pass_b,
        eligible=eligible,
        final_score=final_score,
        combined_hard_failures=combined_hard_failures,
    )


def judge_pool_concurrently(
    client: anthropic.Anthropic,
    judge_model: str,
    candidates: list[Candidate],
    unit_and_context_fn: Callable[[Candidate], tuple[ProvisionUnit, ReviewContext]],
    nodes_by_id: dict[str, StatutoryNode],
    max_workers: int = 8,
    progress_callback: Callable[[str], None] | None = None,
    on_judgment: Callable[[Judgment], None] | None = None,
) -> dict[str, Judgment]:
    """Judge every candidate's pass A + pass B concurrently.

    Each candidate is judged in its own worker thread (pass A then pass B,
    sequentially within that thread, since B doesn't depend on A's result but
    combining them needs both); different candidates run in parallel. This is
    safe because: the Anthropic SDK client is safe for concurrent use across
    threads, the disk response cache writes atomically (tmp file + rename), and
    each thread only ever touches its own candidate's data — results are
    collected back on the main thread via `as_completed`, so no shared mutable
    state is written concurrently.

    A single candidate's failure (e.g. a persistent refusal) is caught and
    logged rather than aborting the whole batch — which means the returned
    dict can have fewer entries than `candidates`. Callers MUST NOT assume
    every candidate got judged; filter against this dict's keys before doing
    anything (like ranking) that indexes it by candidate_id.

    `on_judgment`, if given, fires immediately as each judgment completes (not
    batched at the end) so callers can stream results to disk as they land.
    """

    def emit(msg: str) -> None:
        if progress_callback:
            progress_callback(msg)

    def judge_one(candidate: Candidate) -> tuple[str, Judgment | None, Exception | None]:
        try:
            unit, review_context = unit_and_context_fn(candidate)
            pass_a = run_judge_pass_a(client, judge_model, candidate, unit, review_context, nodes_by_id)
            pass_b = run_judge_pass_b(client, judge_model, candidate, unit, review_context, nodes_by_id)
            return candidate.candidate_id, combine_judgment(candidate.candidate_id, pass_a, pass_b), None
        except Exception as exc:  # noqa: BLE001 - isolate one candidate's failure from the batch
            return candidate.candidate_id, None, exc

    judgments: dict[str, Judgment] = {}
    total = len(candidates)
    completed = 0
    with ThreadPoolExecutor(max_workers=max_workers) as executor:
        futures = {executor.submit(judge_one, c): c for c in candidates}
        for future in as_completed(futures):
            candidate_id, judgment, exc = future.result()
            completed += 1
            if exc is not None:
                emit(f"  [{completed}/{total}] {candidate_id} FAILED: {exc!r}")
                continue
            judgments[candidate_id] = judgment
            if on_judgment:
                on_judgment(judgment)
            emit(
                f"  [{completed}/{total}] {candidate_id} final_score={judgment.final_score} "
                f"eligible={judgment.eligible}"
            )

    return judgments


def build_batch_request_pass_a(custom_id: str, model: str, candidate: Candidate, unit: ProvisionUnit, review_context: ReviewContext, nodes_by_id: dict[str, StatutoryNode]) -> tuple[BatchRequestSpec, str]:
    system_prompt, prompt_hash = load_judge_system_prompt(JUDGE_ENTAILMENT_PROMPT_PATH)
    packet = render_judge_packet(candidate, unit, review_context, nodes_by_id)
    spec = BatchRequestSpec(
        custom_id=custom_id,
        model=model,
        system=system_prompt,
        user_content=packet,
        tool_name="submit_judgment",
        tool_description="Submit the single-provision entailment and clarity judgment.",
        input_schema=_pass_a_schema(),
    )
    return spec, prompt_hash


def build_batch_request_pass_b(custom_id: str, model: str, candidate: Candidate, unit: ProvisionUnit, review_context: ReviewContext, nodes_by_id: dict[str, StatutoryNode]) -> tuple[BatchRequestSpec, str]:
    system_prompt, prompt_hash = load_judge_system_prompt(JUDGE_CONFLICT_PROMPT_PATH)
    packet = render_judge_packet(candidate, unit, review_context, nodes_by_id)
    spec = BatchRequestSpec(
        custom_id=custom_id,
        model=model,
        system=system_prompt,
        user_content=packet,
        tool_name="submit_judgment",
        tool_description="Submit the adversarial whole-law conflict review judgment.",
        input_schema=_pass_b_schema(),
    )
    return spec, prompt_hash
