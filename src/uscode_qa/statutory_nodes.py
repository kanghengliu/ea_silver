"""Parsed statutory node data contract (work plan section 7.1)."""

from __future__ import annotations

from enum import Enum
from typing import Optional

from pydantic import BaseModel, ConfigDict


class NodeStatus(str, Enum):
    OPERATIVE = "operative"
    REPEALED = "repealed"
    TRANSFERRED = "transferred"
    OMITTED = "omitted"
    EDITORIAL = "editorial"
    SOURCE_CREDIT = "source_credit"
    SHORT_TITLE = "short_title"


class NodeKind(str, Enum):
    TITLE = "title"
    CHAPTER = "chapter"
    SECTION = "section"
    SUBSECTION = "subsection"
    PARAGRAPH = "paragraph"
    SUBPARAGRAPH = "subparagraph"
    CLAUSE = "clause"
    SUBCLAUSE = "subclause"
    ITEM = "item"
    OTHER = "other"


class StatutoryNode(BaseModel):
    """A single normalized node in the parsed U.S. Code hierarchy tree."""

    model_config = ConfigDict(frozen=True)

    node_id: str
    title: str
    chapter: Optional[str] = None
    subchapter: Optional[str] = None
    section: Optional[str] = None
    labels: list[str] = []
    heading: Optional[str] = None
    text_exact: str
    text_normalized: str
    parent_id: Optional[str] = None
    document_order: int
    node_kind: NodeKind
    status: NodeStatus
    source_file_sha256: str
    xml_locator: str
    cross_reference_targets: list[str] = []

    @property
    def is_operative(self) -> bool:
        return self.status == NodeStatus.OPERATIVE
