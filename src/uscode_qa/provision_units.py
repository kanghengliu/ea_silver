"""Single-provision unit construction (WP-3).

A provision unit is the authoritative source object a question must be
answerable from: the identified primary node plus only the minimum ancestor
lead-in text required to make it grammatically readable. Because the builder
only ever walks direct ancestors (never siblings or cross-references), a unit
can never absorb a separately identifiable provision by construction.
"""

from __future__ import annotations

import hashlib
import re

from pydantic import BaseModel

from uscode_qa.citations import build_citation
from uscode_qa.statutory_nodes import NodeKind, NodeStatus, StatutoryNode

_MODALITY_RE = re.compile(
    r"\b(must|shall|may not|may|is entitled to|is required to|is prohibited from|"
    r"shall not|is not required to)\b",
    re.IGNORECASE,
)
_MIN_WORDS = 4
_MAX_UNIT_WORDS = 400


class ProvisionUnit(BaseModel):
    provision_unit_id: str
    primary_node_id: str
    source_location: str
    grammatical_lead_in_node_ids: list[str]
    permitted_evidence_node_ids: list[str]
    text_exact: str
    text_sha256: str
    separately_identifiable_support_required: bool = False
    generation_eligible: bool
    ineligibility_reason: str | None = None


def _starts_complete(text: str) -> bool:
    text = text.strip()
    if not text:
        return False
    return text[0].isupper() or text[0].isdigit() or text[0] in "\"'“"


def _has_children(node: StatutoryNode, children_by_parent: dict[str, list[StatutoryNode]]) -> bool:
    return bool(children_by_parent.get(node.node_id))


def build_lead_in_chain(node: StatutoryNode, nodes_by_id: dict[str, StatutoryNode]) -> list[str]:
    """Walk ancestors upward, collecting only the minimum non-empty lead-in text
    needed to make the primary node's own text grammatically readable."""
    if _starts_complete(node.text_exact):
        return []

    lead_in_ids: list[str] = []
    current = node
    while current.parent_id is not None:
        parent = nodes_by_id.get(current.parent_id)
        if parent is None:
            break
        if parent.text_exact.strip():
            lead_in_ids.append(parent.node_id)
            if _starts_complete(parent.text_exact):
                break
        current = parent
    return list(reversed(lead_in_ids))


def _modality_present(text: str) -> bool:
    return bool(_MODALITY_RE.search(text))


def build_provision_unit(
    node: StatutoryNode,
    nodes_by_id: dict[str, StatutoryNode],
    children_by_parent: dict[str, list[StatutoryNode]],
) -> ProvisionUnit | None:
    """Returns None for nodes that are structurally unaddressable (no section)."""
    if node.section is None:
        return None

    ineligibility_reason: str | None = None

    if node.status != NodeStatus.OPERATIVE:
        ineligibility_reason = "NON_OPERATIVE_STATUS"
    elif node.node_kind == NodeKind.OTHER:
        ineligibility_reason = "UNCLASSIFIED_NODE_KIND"
    elif not node.text_exact.strip() and _has_children(node, children_by_parent):
        ineligibility_reason = "STRUCTURAL_CONTAINER_NOT_ADDRESSABLE"
    elif not node.text_exact.strip():
        ineligibility_reason = "EMPTY_TEXT"

    lead_in_ids = build_lead_in_chain(node, nodes_by_id) if ineligibility_reason is None else []
    lead_in_texts = [nodes_by_id[nid].text_exact.strip() for nid in lead_in_ids]
    combined_text = " ".join([*lead_in_texts, node.text_exact.strip()]).strip()

    if ineligibility_reason is None:
        word_count = len(combined_text.split())
        if word_count < _MIN_WORDS:
            ineligibility_reason = "TEXT_TOO_SHORT"
        elif word_count > _MAX_UNIT_WORDS:
            ineligibility_reason = "TEXT_TOO_LONG_FOR_SINGLE_UNIT"
        elif not _modality_present(combined_text):
            ineligibility_reason = "NO_LEGAL_MODALITY_FOUND"

    source_location = build_citation(node.title, node.section, node.labels)
    permitted_evidence_node_ids = [*lead_in_ids, node.node_id]
    text_sha256 = hashlib.sha256(combined_text.encode("utf-8")).hexdigest()

    return ProvisionUnit(
        provision_unit_id=f"pu-{node.node_id}",
        primary_node_id=node.node_id,
        source_location=source_location,
        grammatical_lead_in_node_ids=lead_in_ids,
        permitted_evidence_node_ids=permitted_evidence_node_ids,
        text_exact=combined_text,
        text_sha256=text_sha256,
        separately_identifiable_support_required=False,
        generation_eligible=ineligibility_reason is None,
        ineligibility_reason=ineligibility_reason,
    )


def build_all_provision_units(
    candidate_nodes: list[StatutoryNode],
    full_nodes_by_id: dict[str, StatutoryNode] | None = None,
) -> list[ProvisionUnit]:
    """Build provision units for each candidate primary node.

    `full_nodes_by_id` should cover the *entire* parsed title(s), not just the
    scope-filtered candidate set, so that ancestor lead-in climbing works
    correctly even when a law's selector restricts generation to a subtree
    (e.g. CIPA's `20 U.S.C. § 9134(f)`) nested inside a much larger section.
    """
    nodes_by_id = full_nodes_by_id if full_nodes_by_id is not None else {n.node_id: n for n in candidate_nodes}
    children_by_parent: dict[str, list[StatutoryNode]] = {}
    for n in nodes_by_id.values():
        if n.parent_id is not None:
            children_by_parent.setdefault(n.parent_id, []).append(n)

    units: list[ProvisionUnit] = []
    for node in candidate_nodes:
        unit = build_provision_unit(node, nodes_by_id, children_by_parent)
        if unit is not None:
            units.append(unit)
    return units
