"""Generation stage: render the source packet and call the generator model (WP-7)."""

from __future__ import annotations

import hashlib
from pathlib import Path

import anthropic

from uscode_qa.anthropic_client import BatchRequestSpec, StructuredOutputError, call_structured
from uscode_qa.models import GeneratedCandidate
from uscode_qa.provision_units import ProvisionUnit
from uscode_qa.review_context import ReviewContext
from uscode_qa.settings import PROMPTS_DIR
from uscode_qa.statutory_nodes import StatutoryNode

GENERATE_PROMPT_PATH = PROMPTS_DIR / "generate.md"
_MAX_REVIEW_NODE_CHARS = 1200


def load_prompt(path: Path) -> tuple[str, str]:
    text = path.read_text()
    return text, hashlib.sha256(text.encode("utf-8")).hexdigest()


def _candidate_tool_schema() -> dict:
    schema = GeneratedCandidate.model_json_schema()
    defs = schema.pop("$defs", {})
    wrapper = {
        "type": "object",
        "properties": {"candidates": {"type": "array", "items": schema}},
        "required": ["candidates"],
    }
    if defs:
        wrapper["$defs"] = defs
    return wrapper


_MAX_PRIOR_ATTEMPTS_SHOWN = 8


def _render_prior_attempts(prior_attempts: list[dict]) -> list[str]:
    """Prior attempts for this same provision unit, most recent first, so the
    generator does not repeat a rejected question's defect or duplicate an
    already-accepted proposition."""
    if not prior_attempts:
        return []
    lines = [
        "PRIOR ATTEMPTS FOR THIS PROVISION UNIT — do not repeat these questions, "
        "do not repeat the defect that got a rejected attempt rejected, and do "
        "not duplicate the proposition tested by an accepted attempt:",
    ]
    for attempt in prior_attempts[-_MAX_PRIOR_ATTEMPTS_SHOWN:]:
        outcome = attempt["outcome"]
        question = attempt["question"]
        if outcome == "accepted":
            lines.append(f'- ACCEPTED (do not duplicate this proposition): "{question}"')
        else:
            reasons = ", ".join(attempt.get("reason_codes", []))
            lines.append(f'- REJECTED [{reasons}]: "{question}"')
    lines.append("")
    return lines


def render_packet(
    unit: ProvisionUnit,
    review_context: ReviewContext,
    nodes_by_id: dict[str, StatutoryNode],
    num_requested: int,
    prior_attempts: list[dict] | None = None,
) -> str:
    lines = [
        f"Requested number of candidates for this provision unit: {num_requested}",
        "",
        "PRIMARY PROVISION — may support the answer.",
        f"Source location: {unit.source_location}",
        f"provision_unit_id to echo exactly in every candidate: {unit.provision_unit_id}",
        f"primary_node_id to echo exactly in every candidate: {unit.primary_node_id}",
        "Permitted evidence node ids (every evidence_spans[].node_id must be one of these): "
        + ", ".join(unit.permitted_evidence_node_ids),
        "",
        "Text, broken out by node. Some provisions require inherited lead-in text",
        "from an ancestor node to read grammatically; each line below is a",
        "SEPARATE node with its own node_id. An evidence_spans[].quote must be an",
        "exact contiguous substring of the SINGLE node text on the line whose",
        "node_id you cite — never a span that crosses from one line into the next.",
    ]
    for node_id in unit.permitted_evidence_node_ids:
        node = nodes_by_id.get(node_id)
        node_text = node.text_exact if node is not None else ""
        lines.append(f"[{node_id}]: {node_text}")
    lines.append("")
    lines.extend(_render_prior_attempts(prior_attempts or []))

    reviewed_ids = review_context.all_reviewed_node_ids
    if reviewed_ids:
        lines.append("REVIEW-ONLY CONTEXT — may reveal a reason to reject, but may not support the answer.")
        for node_id in reviewed_ids:
            node = nodes_by_id.get(node_id)
            if node is None or not node.text_exact.strip():
                continue
            text = node.text_exact.strip()
            if len(text) > _MAX_REVIEW_NODE_CHARS:
                text = text[:_MAX_REVIEW_NODE_CHARS] + "…"
            lines.append(f"[{node_id}] ({node.title} U.S.C. related node): {text}")
        lines.append("")

    lines.append(
        "Return up to the requested number of candidates. Each must satisfy every "
        "requirement in the system prompt. Return fewer (including zero) if a "
        "compliant candidate cannot be produced."
    )
    return "\n".join(lines)


def generate_candidates_sync(
    client: anthropic.Anthropic,
    model: str,
    unit: ProvisionUnit,
    review_context: ReviewContext,
    nodes_by_id: dict[str, StatutoryNode],
    num_requested: int,
    temperature: float | None = None,
    prior_attempts: list[dict] | None = None,
    use_cache: bool = True,
) -> tuple[list[GeneratedCandidate], str, str, int, int]:
    system_prompt, prompt_hash = load_prompt(GENERATE_PROMPT_PATH)
    packet = render_packet(unit, review_context, nodes_by_id, num_requested, prior_attempts)
    schema = _candidate_tool_schema()

    result = call_structured(
        client,
        model=model,
        system=system_prompt,
        user_content=packet,
        tool_name="submit_candidates",
        tool_description="Submit generated single-provision question-answer candidates.",
        input_schema=schema,
        temperature=temperature,
        use_cache=use_cache,
    )

    raw_candidates = result.data.get("candidates", [])
    candidates = [GeneratedCandidate.model_validate(c) for c in raw_candidates]
    return candidates, result.request_id, prompt_hash, result.input_tokens, result.output_tokens


def build_batch_request(
    custom_id: str,
    model: str,
    unit: ProvisionUnit,
    review_context: ReviewContext,
    nodes_by_id: dict[str, StatutoryNode],
    num_requested: int,
    temperature: float | None = None,
    prior_attempts: list[dict] | None = None,
) -> tuple[BatchRequestSpec, str]:
    system_prompt, prompt_hash = load_prompt(GENERATE_PROMPT_PATH)
    packet = render_packet(unit, review_context, nodes_by_id, num_requested, prior_attempts)
    schema = _candidate_tool_schema()
    spec = BatchRequestSpec(
        custom_id=custom_id,
        model=model,
        system=system_prompt,
        user_content=packet,
        tool_name="submit_candidates",
        tool_description="Submit generated single-provision question-answer candidates.",
        input_schema=schema,
        temperature=temperature,
    )
    return spec, prompt_hash


def parse_batch_generation_result(data: dict) -> list[GeneratedCandidate]:
    raw_candidates = data.get("candidates", [])
    return [GeneratedCandidate.model_validate(c) for c in raw_candidates]
