"""Duplicate detection (WP-8.8): exact, lexical, and TF-IDF similarity checks
applied incrementally as candidates are added to a law's pool."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from rapidfuzz import fuzz
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity

from uscode_qa.models import Candidate

_TOKEN_OVERLAP_THRESHOLD = 92.0  # rapidfuzz token_sort_ratio
_TFIDF_SIMILARITY_THRESHOLD = 0.88


def _normalize(text: str) -> str:
    text = text.lower().strip()
    text = re.sub(r"[^\w\s]", "", text)
    text = re.sub(r"\s+", " ", text)
    return text


@dataclass
class DuplicateIndex:
    questions_normalized: list[str] = field(default_factory=list)
    qa_pairs_normalized: set[str] = field(default_factory=set)
    provision_unit_counts: dict[str, int] = field(default_factory=dict)

    def is_duplicate(self, candidate: Candidate) -> tuple[bool, str | None]:
        q_norm = _normalize(candidate.question)
        qa_norm = q_norm + "||" + _normalize(candidate.answer)

        if qa_norm in self.qa_pairs_normalized:
            return True, "EXACT_QA_DUPLICATE"
        if q_norm in self.questions_normalized:
            return True, "EXACT_QUESTION_DUPLICATE"

        for existing in self.questions_normalized:
            if fuzz.token_sort_ratio(q_norm, existing) >= _TOKEN_OVERLAP_THRESHOLD:
                return True, "SUBSTANTIAL_DUPLICATE"

        if len(self.questions_normalized) >= 2:
            corpus = [*self.questions_normalized, q_norm]
            vectorizer = TfidfVectorizer(stop_words="english")
            matrix = vectorizer.fit_transform(corpus)
            sims = cosine_similarity(matrix[-1], matrix[:-1]).flatten()
            if sims.size and sims.max() >= _TFIDF_SIMILARITY_THRESHOLD:
                return True, "SUBSTANTIAL_DUPLICATE"

        return False, None

    def add(self, candidate: Candidate) -> None:
        q_norm = _normalize(candidate.question)
        qa_norm = q_norm + "||" + _normalize(candidate.answer)
        self.questions_normalized.append(q_norm)
        self.qa_pairs_normalized.add(qa_norm)
        self.provision_unit_counts[candidate.provision_unit_id] = (
            self.provision_unit_counts.get(candidate.provision_unit_id, 0) + 1
        )
