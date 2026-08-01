"""Law-scope selector resolution and scope reporting (work plan section 4)."""

from __future__ import annotations

from dataclasses import dataclass, field

from uscode_qa.settings import LawConfig, LawSelector
from uscode_qa.statutory_nodes import StatutoryNode


class ScopeResolutionError(Exception):
    pass


@dataclass
class ScopeReport:
    law_id: str
    included_node_ids: list[str] = field(default_factory=list)
    included_section_ids: list[str] = field(default_factory=list)
    excluded_non_operative_section_ids: list[str] = field(default_factory=list)
    missing_selectors: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.missing_selectors


def _under_subtree(node: StatutoryNode, subtree_labels: list[str]) -> bool:
    return node.labels[: len(subtree_labels)] == subtree_labels


def resolve_selector(
    selector: LawSelector,
    nodes_by_title: dict[str, list[StatutoryNode]],
) -> tuple[list[StatutoryNode], list[str]]:
    """Resolve one selector against parsed nodes. Returns (matched_nodes, missing_descriptions)."""
    title_nodes = nodes_by_title.get(selector.title, [])
    if not title_nodes:
        return [], [f"title {selector.title} not present in parsed corpus"]

    missing: list[str] = []
    matched: list[StatutoryNode] = []

    if selector.chapter and not selector.sections:
        chapter_nodes = [n for n in title_nodes if n.chapter == selector.chapter]
        if not chapter_nodes:
            missing.append(f"title {selector.title} chapter {selector.chapter} not found")
        matched.extend(chapter_nodes)
        return matched, missing

    section_ids = selector.sections or ([selector.section] if selector.section else [])
    if not section_ids:
        missing.append(f"selector for title {selector.title} specifies no section, sections, or chapter")
        return matched, missing

    for section_id in section_ids:
        section_nodes = [n for n in title_nodes if n.section == section_id]
        if not section_nodes:
            missing.append(f"title {selector.title} section {section_id} not found")
            continue
        if selector.chapter:
            section_nodes = [n for n in section_nodes if n.chapter == selector.chapter]
            if not section_nodes:
                missing.append(
                    f"title {selector.title} section {section_id} not found under chapter {selector.chapter}"
                )
                continue
        if selector.subtrees:
            subtree_nodes = [
                n for n in section_nodes if any(_under_subtree(n, subtree) for subtree in selector.subtrees)
            ]
            matched.extend(subtree_nodes)
            for subtree in selector.subtrees:
                if not any(_under_subtree(n, subtree) for n in section_nodes):
                    missing.append(
                        f"title {selector.title} section {section_id} subtree {subtree} not found"
                    )
        else:
            matched.extend(section_nodes)

    return matched, missing


def resolve_law_scope(
    law_id: str,
    law_config: LawConfig,
    all_nodes: list[StatutoryNode],
) -> tuple[list[StatutoryNode], ScopeReport]:
    nodes_by_title: dict[str, list[StatutoryNode]] = {}
    for n in all_nodes:
        nodes_by_title.setdefault(n.title, []).append(n)

    report = ScopeReport(law_id=law_id)
    matched_all: dict[str, StatutoryNode] = {}

    for selector in law_config.selectors:
        matched, missing = resolve_selector(selector, nodes_by_title)
        report.missing_selectors.extend(missing)
        for n in matched:
            matched_all[n.node_id] = n

    scoped_nodes = list(matched_all.values())
    report.included_node_ids = [n.node_id for n in scoped_nodes]
    report.included_section_ids = sorted({n.section for n in scoped_nodes if n.section})
    report.excluded_non_operative_section_ids = sorted(
        {n.section for n in scoped_nodes if n.section and n.status.value != "operative"}
    )

    if report.missing_selectors:
        raise ScopeResolutionError(
            f"Scope resolution failed for {law_id}: {report.missing_selectors}"
        )

    return scoped_nodes, report
