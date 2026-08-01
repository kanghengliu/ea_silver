"""Citation construction and round-trip resolution (WP-2).

Citations are built exclusively from parsed hierarchy (title, section, and the
ordered chain of subdivision labels). The generator model is never permitted
to invent a source location.
"""

from __future__ import annotations

import re

from uscode_qa.statutory_nodes import StatutoryNode

_TITLE_LABEL_KIND_ORDER = ("subsection", "paragraph", "subparagraph", "clause", "subclause", "item")


def node_id_for(title: str, section: str, labels: list[str]) -> str:
    """Deterministic, citation-derived node identifier."""
    slug_labels = "-".join(labels)
    core = f"usc{title}-{section}"
    return f"{core}-{slug_labels}" if slug_labels else core


def build_citation(title: str, section: str, labels: list[str]) -> str:
    """Build a human-readable U.S. Code citation, e.g. '20 U.S.C. § 1232g(b)(1)(J)'."""
    base = f"{title} U.S.C. § {section}"
    if not labels:
        return base
    return base + "".join(f"({label})" for label in labels)


_CITATION_RE = re.compile(
    r"^(?P<title>\d+[A-Za-z]?)\s+U\.S\.C\.\s+§\s*(?P<section>[0-9A-Za-z\-]+)"
    r"(?P<labels>(?:\([0-9A-Za-z]+\))*)$"
)
_LABEL_RE = re.compile(r"\(([0-9A-Za-z]+)\)")


def parse_citation(citation: str) -> tuple[str, str, list[str]]:
    """Inverse of build_citation. Raises ValueError on malformed input."""
    match = _CITATION_RE.match(citation.strip())
    if not match:
        raise ValueError(f"Malformed U.S. Code citation: {citation!r}")
    title = match.group("title")
    section = match.group("section")
    labels = _LABEL_RE.findall(match.group("labels"))
    return title, section, labels


def citation_for_node(node: StatutoryNode) -> str:
    if node.section is None:
        raise ValueError(f"Node {node.node_id} has no section; not citation-addressable")
    return build_citation(node.title, node.section, node.labels)


def round_trip_ok(node: StatutoryNode, nodes_by_id: dict[str, StatutoryNode]) -> bool:
    """Citation -> (title, section, labels) -> node_id -> same citation."""
    citation = citation_for_node(node)
    title, section, labels = parse_citation(citation)
    candidate_id = node_id_for(title, section, labels)
    resolved = nodes_by_id.get(candidate_id)
    if resolved is None:
        return False
    return citation_for_node(resolved) == citation
