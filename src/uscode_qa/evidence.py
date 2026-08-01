"""Evidence-span validation (WP-8.6): resolution, permitted-node membership,
and exact contiguous substring matching against the pinned source text."""

from __future__ import annotations

import re

from uscode_qa.models import GeneratedCandidate
from uscode_qa.provision_units import ProvisionUnit
from uscode_qa.statutory_nodes import StatutoryNode


def _normalize_for_matching(text: str) -> str:
    text = text.replace("’", "'").replace("‘", "'")
    text = text.replace("“", '"').replace("”", '"')
    text = text.replace("–", "-").replace("—", "-")
    text = re.sub(r"\s+", " ", text).strip()
    return text


def validate_evidence_spans(
    candidate: GeneratedCandidate,
    provision_unit: ProvisionUnit,
    nodes_by_id: dict[str, StatutoryNode],
) -> list[str]:
    """Deterministic checks 1-4 of WP-8.6. Step 5 (sufficiency) is judge-only."""
    reasons: list[str] = []
    permitted = set(provision_unit.permitted_evidence_node_ids)

    if not candidate.evidence_spans:
        return ["EVIDENCE_QUOTE_INVALID"]

    for span in candidate.evidence_spans:
        node = nodes_by_id.get(span.node_id)
        if node is None:
            reasons.append("EVIDENCE_QUOTE_INVALID")
            continue
        if span.node_id not in permitted:
            reasons.append("EVIDENCE_SPANS_MULTIPLE_PROVISIONS")
            continue
        haystack = _normalize_for_matching(node.text_exact)
        needle = _normalize_for_matching(span.quote)
        if not needle or needle not in haystack:
            reasons.append("EVIDENCE_QUOTE_INVALID")

    return sorted(set(reasons))
