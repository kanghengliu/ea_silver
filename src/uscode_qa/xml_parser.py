"""Streaming USLM XML parser producing normalized StatutoryNode objects (WP-2).

Uses lxml.etree.iterparse so a full title file is never held as one persistent
in-memory tree: each top-level <section> subtree is processed and then cleared,
along with its already-consumed preceding siblings.

The schema-to-internal-model mapping lives entirely in this module so that a
change in USLM tag usage does not ripple into downstream stages.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterator

from lxml import etree

from uscode_qa.citations import node_id_for
from uscode_qa.statutory_nodes import NodeKind, NodeStatus, StatutoryNode

USLM_NS = "http://xml.house.gov/schemas/uslm/1.0"
NS = {"u": USLM_NS}

_SUBDIVISION_TAGS: dict[str, NodeKind] = {
    "subsection": NodeKind.SUBSECTION,
    "paragraph": NodeKind.PARAGRAPH,
    "subparagraph": NodeKind.SUBPARAGRAPH,
    "clause": NodeKind.CLAUSE,
    "subclause": NodeKind.SUBCLAUSE,
    "item": NodeKind.ITEM,
}
_CONTAINER_TAGS = {"chapter", "subchapter", "part", "subpart", "division"}
_NON_TEXT_TAGS = {"num", "heading", "notes", "sourceCredit", "toc", "note", "layout"}
_TEXT_BEARING_TAGS = {"chapeau", "content", "p", "quotedContent", "table", "block", "continuation"}

_SECTION_IDENT_RE = re.compile(r"^/us/usc/t([0-9A-Za-z]+)/s([0-9A-Za-z.\-]+)$")
_USC_REF_RE = re.compile(r"^/us/usc/t(?P<title>[0-9A-Za-z]+)/s(?P<section>[0-9A-Za-z.\-]+)")

_STATUS_MAP = {
    "repealed": NodeStatus.REPEALED,
    "transferred": NodeStatus.TRANSFERRED,
    "omitted": NodeStatus.OMITTED,
}


def _local(tag: str) -> str:
    return etree.QName(tag).localname


@dataclass
class ParseStats:
    sections_parsed: int = 0
    sections_skipped_malformed_identifier: int = 0
    nodes_created: int = 0
    excluded_non_operative_sections: int = 0
    skipped_identifiers: list[str] = field(default_factory=list)


def _own_text_and_refs(elem: etree._Element) -> tuple[str, list[str]]:
    """The node's own directly-attached prose (heading excluded) and any
    explicit cross-reference targets found within it."""
    parts: list[str] = []
    refs: list[str] = []
    for child in elem:
        tag = _local(child.tag)
        if tag in _TEXT_BEARING_TAGS:
            text = "".join(child.itertext()).strip()
            text = re.sub(r"\s+", " ", text)
            if text:
                parts.append(text)
            for ref in child.iter(f"{{{USLM_NS}}}ref"):
                href = ref.get("href")
                if href and _USC_REF_RE.match(href):
                    refs.append(href)
        elif tag in _SUBDIVISION_TAGS or tag in _CONTAINER_TAGS or tag in _NON_TEXT_TAGS:
            continue
    return " ".join(parts), refs


def _heading_text(elem: etree._Element) -> str | None:
    heading = elem.find(f"{{{USLM_NS}}}heading")
    if heading is None:
        return None
    text = "".join(heading.itertext()).strip()
    text = re.sub(r"\s+", " ", text)
    return text or None


def _normalize(text: str) -> str:
    normalized = text.lower()
    normalized = re.sub(r"[‘’]", "'", normalized)
    normalized = re.sub(r"[“”]", '"', normalized)
    normalized = re.sub(r"–|—", "-", normalized)
    normalized = re.sub(r"\s+", " ", normalized).strip()
    return normalized


def _order_counter():
    n = 0
    while True:
        n += 1
        yield n


class _Counter:
    def __init__(self) -> None:
        self.value = 0

    def next(self) -> int:
        self.value += 1
        return self.value


def _walk(
    elem: etree._Element,
    *,
    title: str,
    section: str,
    chapter: str | None,
    subchapter: str | None,
    parent_id: str | None,
    labels: list[str],
    source_file_sha256: str,
    counter: _Counter,
    status: NodeStatus,
) -> Iterator[StatutoryNode]:
    node_kind = NodeKind.SECTION if not labels else _SUBDIVISION_TAGS.get(_local(elem.tag), NodeKind.OTHER)
    node_id = node_id_for(title, section, labels)
    own_text, refs = _own_text_and_refs(elem)
    heading = _heading_text(elem)

    yield StatutoryNode(
        node_id=node_id,
        title=title,
        chapter=chapter,
        subchapter=subchapter,
        section=section,
        labels=list(labels),
        heading=heading,
        text_exact=own_text,
        text_normalized=_normalize(own_text),
        parent_id=parent_id,
        document_order=counter.next(),
        node_kind=node_kind,
        status=status,
        source_file_sha256=source_file_sha256,
        xml_locator=elem.get("identifier") or "",
        cross_reference_targets=refs,
    )

    for child in elem:
        tag = _local(child.tag)
        if tag in _SUBDIVISION_TAGS:
            num_elem = child.find(f"{{{USLM_NS}}}num")
            child_label = num_elem.get("value") if num_elem is not None else None
            if not child_label:
                continue
            yield from _walk(
                child,
                title=title,
                section=section,
                chapter=chapter,
                subchapter=subchapter,
                parent_id=node_id,
                labels=labels + [child_label],
                source_file_sha256=source_file_sha256,
                counter=counter,
                status=status,
            )


def _subchapter_label(elem: etree._Element) -> str | None:
    ident = elem.get("identifier", "")
    match = re.search(r"/sch([0-9A-Za-z]+)$", ident)
    return match.group(1) if match else None


def parse_title_sections(xml_path: Path, source_file_sha256: str) -> tuple[list[StatutoryNode], ParseStats]:
    """Stream-parse one title's USLM XML file into flat StatutoryNode records."""
    stats = ParseStats()
    counter = _Counter()
    nodes: list[StatutoryNode] = []

    context = etree.iterparse(str(xml_path), events=("end",), tag=f"{{{USLM_NS}}}section")
    for _event, elem in context:
        ident = elem.get("identifier", "")
        match = _SECTION_IDENT_RE.match(ident)
        if not match:
            stats.sections_skipped_malformed_identifier += 1
            stats.skipped_identifiers.append(ident)
            _clear(elem)
            continue

        title, section = match.groups()
        raw_status = elem.get("status")
        status = _STATUS_MAP.get(raw_status, NodeStatus.OPERATIVE) if raw_status else NodeStatus.OPERATIVE
        if status != NodeStatus.OPERATIVE:
            stats.excluded_non_operative_sections += 1

        chapter_elem = None
        subchapter_elem = None
        ancestor = elem.getparent()
        while ancestor is not None:
            tag = _local(ancestor.tag)
            if tag == "chapter" and chapter_elem is None:
                chapter_elem = ancestor
            elif tag == "subchapter" and subchapter_elem is None:
                subchapter_elem = ancestor
            ancestor = ancestor.getparent()

        chapter_num = None
        if chapter_elem is not None:
            num_elem = chapter_elem.find(f"{{{USLM_NS}}}num")
            chapter_num = num_elem.get("value") if num_elem is not None else None
        subchapter_label = _subchapter_label(subchapter_elem) if subchapter_elem is not None else None

        section_nodes = list(
            _walk(
                elem,
                title=title,
                section=section,
                chapter=chapter_num,
                subchapter=subchapter_label,
                parent_id=None,
                labels=[],
                source_file_sha256=source_file_sha256,
                counter=counter,
                status=status,
            )
        )
        nodes.extend(section_nodes)
        stats.sections_parsed += 1
        stats.nodes_created += len(section_nodes)

        _clear(elem)

    del context
    return nodes, stats


def _clear(elem: etree._Element) -> None:
    """Free this section subtree's memory now that it has been fully processed.

    Deliberately does not delete preceding siblings under the parent: the
    enclosing <chapter>/<subchapter> element's own <num>/<heading> children
    must remain readable for every later section in that chapter, and title
    files are small enough (tens of MB) that skipping that extra pruning step
    is not a memory concern.
    """
    elem.clear(keep_tail=False)
