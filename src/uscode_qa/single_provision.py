"""Deterministic single-provision structural validator (WP-8.7)."""

from __future__ import annotations

from uscode_qa.models import GeneratedCandidate
from uscode_qa.provision_units import ProvisionUnit


def validate_single_provision_support(candidate: GeneratedCandidate, provision_unit: ProvisionUnit) -> list[str]:
    reasons: list[str] = []
    permitted_nodes = set(provision_unit.permitted_evidence_node_ids)
    evidence_nodes = {span.node_id for span in candidate.evidence_spans}

    if not evidence_nodes:
        reasons.append("EVIDENCE_QUOTE_INVALID")
    elif not evidence_nodes.issubset(permitted_nodes):
        reasons.append("EVIDENCE_SPANS_MULTIPLE_PROVISIONS")

    if candidate.primary_node_id != provision_unit.primary_node_id:
        reasons.append("PRIMARY_SOURCE_MISMATCH")

    if candidate.provision_unit_id != provision_unit.provision_unit_id:
        reasons.append("PRIMARY_SOURCE_MISMATCH")

    if candidate.single_provision_answerable is not True:
        reasons.append("REQUIRES_MULTIPLE_PROVISIONS")

    if candidate.additional_supporting_provisions_required:
        reasons.append("REQUIRES_MULTIPLE_PROVISIONS")

    return reasons
