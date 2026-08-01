"""Resolve explicit USLM <ref> cross-references to internal node IDs (WP-4)."""

from __future__ import annotations

import re

from uscode_qa.citations import node_id_for
from uscode_qa.statutory_nodes import StatutoryNode

_HREF_RE = re.compile(r"^/us/usc/t(?P<title>[0-9A-Za-z]+)/s(?P<section>[0-9A-Za-z.\-]+)(?P<rest>(?:/[0-9A-Za-z]+)*)$")


def href_to_node_id(href: str) -> str | None:
    match = _HREF_RE.match(href)
    if not match:
        return None
    title = match.group("title")
    section = match.group("section")
    rest = match.group("rest")
    labels = [p for p in rest.split("/") if p]
    return node_id_for(title, section, labels)


def resolve_cross_references(
    node: StatutoryNode,
    nodes_by_id: dict[str, StatutoryNode],
) -> list[str]:
    """Resolve a node's raw <ref> hrefs to node IDs that exist in the parsed corpus.

    Unresolvable or out-of-corpus refs (e.g. to a title we did not parse) are
    dropped rather than raising, since cross-reference discovery is best-effort
    review-context enrichment, not a correctness-critical path.
    """
    resolved: list[str] = []
    for href in node.cross_reference_targets:
        node_id = href_to_node_id(href)
        if node_id and node_id in nodes_by_id and node_id != node.node_id:
            resolved.append(node_id)
    return resolved


def closure(
    node_ids: list[str],
    nodes_by_id: dict[str, StatutoryNode],
    depth: int = 1,
) -> set[str]:
    """Explicit cross-reference closure up to a bounded depth."""
    frontier = set(node_ids)
    seen: set[str] = set()
    for _ in range(max(depth, 0)):
        next_frontier: set[str] = set()
        for nid in frontier:
            node = nodes_by_id.get(nid)
            if node is None:
                continue
            for target in resolve_cross_references(node, nodes_by_id):
                if target not in seen:
                    next_frontier.add(target)
        seen |= frontier
        frontier = next_frontier
        if not frontier:
            break
    seen |= frontier
    return seen
