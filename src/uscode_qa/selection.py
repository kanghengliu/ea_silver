"""Pool stabilization, ranking, and top-fraction selection (WP-13)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from uscode_qa.models import Candidate, Judgment


@dataclass
class RankedCandidate:
    candidate: Candidate
    judgment: Judgment
    rank_within_law: int
    selected: bool


@dataclass
class PoolGateReport:
    pool_size: int
    top_n: int
    top_has_hard_failures: bool
    hard_failure_candidate_ids: list[str]
    floor_met: bool
    cutoff_score: int
    score_floor: float

    @property
    def ok(self) -> bool:
        return not self.top_has_hard_failures and self.floor_met and self.pool_size >= self.top_n


def _dimension_min(judgment: Judgment, dim: str) -> int:
    return min(getattr(judgment.pass_a.scores, dim), getattr(judgment.pass_b.scores, dim))


def rank_candidates(
    candidates: list[Candidate],
    judgments: dict[str, Judgment],
    on_missing_judgment: Callable[[Candidate], None] | None = None,
) -> list[tuple[Candidate, Judgment]]:
    """Ranks only candidates that actually have a judgment.

    A candidate can legitimately lack one — `judge_pool_concurrently` logs and
    skips a candidate whose judge call failed rather than raising, so the
    judgments dict is not guaranteed to cover every candidate passed in. A
    missing judgment must never be silently scored as ineligible (that would
    misrepresent "we don't know" as "the judge said no") nor crash ranking
    for the whole pool; `on_missing_judgment` lets the caller surface it
    (e.g. to retry) instead.
    """
    judged = []
    for c in candidates:
        if c.candidate_id in judgments:
            judged.append(c)
        elif on_missing_judgment:
            on_missing_judgment(c)

    def sort_key(c: Candidate):
        j = judgments[c.candidate_id]
        return (
            0 if j.eligible else 1,
            -j.final_score,
            -_dimension_min(j, "single_provision_grounding"),
            -_dimension_min(j, "whole_law_consistency"),
            -_dimension_min(j, "question_clarity"),
            -_dimension_min(j, "usefulness"),
            c.candidate_id,
        )

    ordered = sorted(judged, key=sort_key)
    return [(c, judgments[c.candidate_id]) for c in ordered]


def evaluate_pool_gates(
    ranked: list[tuple[Candidate, Judgment]],
    top_n: int,
    score_floor: float,
) -> PoolGateReport:
    top = ranked[:top_n]
    hard_failure_ids = [c.candidate_id for c, j in top if j.combined_hard_failures or not j.eligible]
    cutoff_score = top[-1][1].final_score if top else 0
    return PoolGateReport(
        pool_size=len(ranked),
        top_n=top_n,
        top_has_hard_failures=bool(hard_failure_ids),
        hard_failure_candidate_ids=hard_failure_ids,
        floor_met=cutoff_score >= score_floor,
        cutoff_score=cutoff_score,
        score_floor=score_floor,
    )


def select_top_fraction(
    ranked: list[tuple[Candidate, Judgment]],
    pool_version: int,
    fraction: float = 0.5,
) -> list[RankedCandidate]:
    top_n = int(len(ranked) * fraction)
    results: list[RankedCandidate] = []
    for i, (candidate, judgment) in enumerate(ranked, start=1):
        results.append(
            RankedCandidate(
                candidate=candidate,
                judgment=judgment,
                rank_within_law=i,
                selected=i <= top_n,
            )
        )
    return results
