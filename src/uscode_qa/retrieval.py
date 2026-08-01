"""Whole-law review-context retrieval index (WP-4).

For compact law scopes (FERPA, PPRA, COPPA, CIPA) the entire scoped corpus is
small enough to hand to the generator/judge in full, so retrieval simply
returns everything else in scope. IDEA's chapter is far larger, so retrieval
there is bounded: explicit cross-reference closure, same-subchapter signal-word
matches, and top lexical matches only.
"""

from __future__ import annotations

from dataclasses import dataclass

from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity

from uscode_qa.cross_references import closure
from uscode_qa.provision_units import ProvisionUnit
from uscode_qa.review_context import ReviewContext, classify_node
from uscode_qa.statutory_nodes import StatutoryNode

_COMPACT_LAW_NODE_LIMIT = 400
_IDEA_TOP_LEXICAL_MATCHES = 15
_IDEA_MAX_REVIEW_NODES = 40
_CROSS_REF_DEPTH = 1


@dataclass
class ReviewIndex:
    law_id: str
    nodes_by_id: dict[str, StatutoryNode]
    scoped_node_ids: list[str]
    vectorizer: TfidfVectorizer | None
    tfidf_matrix: object | None
    doc_order: list[str]

    @property
    def is_compact(self) -> bool:
        return len(self.scoped_node_ids) <= _COMPACT_LAW_NODE_LIMIT


def build_review_index(
    law_id: str,
    scoped_nodes: list[StatutoryNode],
    full_nodes_by_id: dict[str, StatutoryNode],
) -> ReviewIndex:
    eligible_texts = [n for n in scoped_nodes if n.text_exact.strip()]
    doc_order = [n.node_id for n in eligible_texts]
    vectorizer = None
    matrix = None
    if len(doc_order) >= 2:
        vectorizer = TfidfVectorizer(stop_words="english", max_features=20000)
        matrix = vectorizer.fit_transform([n.text_normalized for n in eligible_texts])
    return ReviewIndex(
        law_id=law_id,
        nodes_by_id=full_nodes_by_id,
        scoped_node_ids=[n.node_id for n in scoped_nodes],
        vectorizer=vectorizer,
        tfidf_matrix=matrix,
        doc_order=doc_order,
    )


def _top_lexical_matches(index: ReviewIndex, unit: ProvisionUnit, k: int) -> list[str]:
    if index.vectorizer is None or unit.primary_node_id not in index.doc_order:
        return []
    query_idx = index.doc_order.index(unit.primary_node_id)
    similarities = cosine_similarity(index.tfidf_matrix[query_idx], index.tfidf_matrix).flatten()
    ranked = sorted(
        ((score, node_id) for score, node_id in zip(similarities, index.doc_order) if node_id != unit.primary_node_id),
        reverse=True,
    )
    return [node_id for _score, node_id in ranked[:k]]


def retrieve_review_context(index: ReviewIndex, unit: ProvisionUnit) -> ReviewContext:
    permitted = set(unit.permitted_evidence_node_ids)
    scope_node_ids = [nid for nid in index.scoped_node_ids if nid not in permitted]
    scope_nodes = [index.nodes_by_id[nid] for nid in scope_node_ids if nid in index.nodes_by_id]

    definitions, exceptions, coverage, enforcement = [], [], [], []
    for n in scope_nodes:
        labels = classify_node(n)
        if "definition" in labels:
            definitions.append(n.node_id)
        if "exception" in labels:
            exceptions.append(n.node_id)
        if "coverage" in labels:
            coverage.append(n.node_id)
        if "enforcement" in labels:
            enforcement.append(n.node_id)

    primary_node = index.nodes_by_id.get(unit.primary_node_id)
    cross_ref_ids = sorted(closure([unit.primary_node_id], index.nodes_by_id, depth=_CROSS_REF_DEPTH) - permitted) if primary_node else []

    if index.is_compact:
        same_topic = [nid for nid in scope_node_ids if nid not in cross_ref_ids]
    else:
        same_subchapter = [
            n.node_id
            for n in scope_nodes
            if primary_node is not None and n.subchapter == primary_node.subchapter and n.node_id not in cross_ref_ids
        ]
        lexical = _top_lexical_matches(index, unit, _IDEA_TOP_LEXICAL_MATCHES)
        combined: list[str] = []
        for nid in [*definitions, *exceptions, *coverage, *enforcement, *same_subchapter, *lexical]:
            if nid not in combined:
                combined.append(nid)
        same_topic = combined[:_IDEA_MAX_REVIEW_NODES]

    return ReviewContext(
        provision_unit_id=unit.provision_unit_id,
        definition_node_ids=[nid for nid in definitions if index.is_compact or nid in same_topic],
        exception_node_ids=[nid for nid in exceptions if index.is_compact or nid in same_topic],
        coverage_node_ids=[nid for nid in coverage if index.is_compact or nid in same_topic],
        enforcement_node_ids=[nid for nid in enforcement if index.is_compact or nid in same_topic],
        cross_reference_node_ids=cross_ref_ids,
        same_actor_node_ids=[],
        same_topic_node_ids=same_topic,
        retrieved_potential_conflict_node_ids=[],
    )
