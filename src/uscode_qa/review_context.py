"""Review-only context data contract (WP-4, work plan section 7.3).

Nodes referenced here may disqualify a candidate but must never be treated as
affirmative answer support.
"""

from __future__ import annotations

import re

from pydantic import BaseModel

from uscode_qa.statutory_nodes import StatutoryNode

_DEFINITION_HEADING_RE = re.compile(r"\bdefinition", re.IGNORECASE)
_DEFINITION_TEXT_RE = re.compile(r"\bmeans\b|\bhas the meaning\b|\bmean(s)? that\b", re.IGNORECASE)
_EXCEPTION_RE = re.compile(r"\bexcept\b|\bunless\b|\bnotwithstanding\b|\bprovided that\b|\bsubject to\b", re.IGNORECASE)
_COVERAGE_RE = re.compile(r"\bapplies to\b|\bshall not apply\b|\bcoverage\b|\bapplicability\b", re.IGNORECASE)
_ENFORCEMENT_RE = re.compile(r"\benforc|\bremed|\bpenalt|\bcivil action\b", re.IGNORECASE)


class ReviewContext(BaseModel):
    provision_unit_id: str
    definition_node_ids: list[str] = []
    exception_node_ids: list[str] = []
    coverage_node_ids: list[str] = []
    enforcement_node_ids: list[str] = []
    cross_reference_node_ids: list[str] = []
    same_actor_node_ids: list[str] = []
    same_topic_node_ids: list[str] = []
    retrieved_potential_conflict_node_ids: list[str] = []

    @property
    def all_reviewed_node_ids(self) -> list[str]:
        seen: list[str] = []
        for group in (
            self.definition_node_ids,
            self.exception_node_ids,
            self.coverage_node_ids,
            self.enforcement_node_ids,
            self.cross_reference_node_ids,
            self.same_actor_node_ids,
            self.same_topic_node_ids,
            self.retrieved_potential_conflict_node_ids,
        ):
            for nid in group:
                if nid not in seen:
                    seen.append(nid)
        return seen


def classify_node(node: StatutoryNode) -> set[str]:
    """Best-effort signal-word classification used to bucket review candidates."""
    labels: set[str] = set()
    text = node.text_exact
    heading = node.heading or ""
    if _DEFINITION_HEADING_RE.search(heading) or _DEFINITION_TEXT_RE.search(text):
        labels.add("definition")
    if _EXCEPTION_RE.search(text):
        labels.add("exception")
    if _COVERAGE_RE.search(text):
        labels.add("coverage")
    if _ENFORCEMENT_RE.search(text):
        labels.add("enforcement")
    return labels
