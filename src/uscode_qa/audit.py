"""Quality reports and dataset card generation (WP-14, section 11)."""

from __future__ import annotations

from collections import Counter
from datetime import datetime, timezone

from uscode_qa.models import Candidate, Judgment, RejectionRecord
from uscode_qa.selection import PoolGateReport, RankedCandidate


def compute_law_quality_stats(
    law_id: str,
    raw_attempt_count: int,
    rejections: list[RejectionRecord],
    ranked: list[RankedCandidate],
    gate_report: PoolGateReport,
) -> dict:
    rejection_reason_counts: Counter = Counter()
    for r in rejections:
        for code in r.reason_codes:
            rejection_reason_counts[code] += 1

    scores = [rc.judgment.final_score for rc in ranked]
    answer_types = Counter(rc.candidate.answer_type.value for rc in ranked)
    provisions = Counter(rc.candidate.source_location for rc in ranked)
    topics = Counter(rc.candidate.topic for rc in ranked)
    pass_disagreement = sum(
        1 for rc in ranked if rc.judgment.pass_a.total != rc.judgment.pass_b.total
    )

    selected = [rc for rc in ranked if rc.selected]

    return {
        "law_id": law_id,
        "raw_generation_attempts": raw_attempt_count,
        "deterministic_rejections": len(rejections),
        "rejection_reason_counts": dict(rejection_reason_counts),
        "frozen_pool_size": len(ranked),
        "selected_count": len(selected),
        "score_distribution": {
            "min": min(scores) if scores else None,
            "max": max(scores) if scores else None,
            "mean": round(sum(scores) / len(scores), 2) if scores else None,
        },
        "answer_type_distribution": dict(answer_types),
        "distinct_source_provisions": len(provisions),
        "questions_per_provision_max": max(provisions.values()) if provisions else 0,
        "topic_distribution": dict(topics.most_common(20)),
        "pass_a_pass_b_disagreement_count": pass_disagreement,
        "cutoff_score": gate_report.cutoff_score,
        "score_floor": gate_report.score_floor,
        "gates_ok": gate_report.ok,
        "hard_failure_candidate_ids_in_top": gate_report.hard_failure_candidate_ids,
    }


def compute_quality_report(per_law_stats: list[dict]) -> dict:
    total_selected = sum(s["selected_count"] for s in per_law_stats)
    total_pool = sum(s["frozen_pool_size"] for s in per_law_stats)
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "total_frozen_pool": total_pool,
        "total_selected": total_selected,
        "per_law": per_law_stats,
    }


DATASET_CARD_TEMPLATE = """# Synthetic Single-Provision QA Dataset — FERPA, CIPA, COPPA, PPRA, IDEA

## Scope

This dataset covers five federal education-privacy and student-rights statutes,
as codified in the U.S. Code release point `{release_point}` (retrieved
{retrieved_at}):

- **FERPA** — Family Educational Rights and Privacy Act — 20 U.S.C. § 1232g
- **PPRA** — Protection of Pupil Rights Amendment — 20 U.S.C. § 1232h
- **COPPA** — Children's Online Privacy Protection Act — 15 U.S.C. §§ 6501-6506
- **CIPA** — Children's Internet Protection Act — 20 U.S.C. § 7131; 20 U.S.C. §
  9134(f); 47 U.S.C. § 254(h)(5)-(6), (l)
- **IDEA** — Individuals with Disabilities Education Act — 20 U.S.C. ch. 33

## Methodology

Every question-answer pair is grounded in exactly one identifiable,
citation-ready U.S. Code provision (a "provision unit"): the cited provision
plus, where grammatically necessary, the minimum inherited ancestor lead-in
text. No pair may combine a rule, definition, exception, condition, deadline,
remedy, or coverage rule drawn from a second, separately identifiable
provision. Other statutory text from the same law may be supplied to the
generator and judge only as **review-only context** — it can disqualify a
candidate (e.g. by revealing a contradiction or an essential external
definition) but can never itself supply the affirmative basis for an answer.

Candidates are produced by {generator_model}, deterministically validated
(schema, forbidden law/citation references, ambiguous-referent checks,
question/answer form, evidence-quote exactness, single-provision structural
checks, and duplicate detection), then scored by {judge_model} across two
independent judge passes: Pass A (single-provision entailment and clarity) and
Pass B (adversarial whole-law conflict review). A candidate's final score is
the **minimum** of the two pass totals, and any hard failure from either pass
makes it ineligible, so neither pass alone can rescue a weak candidate.

## Rubric

| Dimension | Points |
|---|---:|
| Single-provision grounding and legal correctness | 0-3 |
| Completeness and whole-law consistency | 0-2 |
| Question clarity and self-containment | 0-2 |
| Answer form and directness | 0-2 |
| Substantive usefulness and distinctness | 0-1 |

## Counts

- 1,000 frozen judged candidates (200 per law)
- 500 selected final pairs (100 per law) — the literal top 50% of each law's
  frozen, ranked pool

## Limitations

- Grounded exclusively in U.S. Code text; excludes implementing regulations
  (e.g. 34 C.F.R. Part 99), case law, agency guidance, and state law.
- Synthetic: generated and judged by large language models, then subjected to
  automated validation and manual spot audits (see `quality_report.json` and
  the manual audit notes for ranks near each law's selection cutoff).
- Deliberately excludes any question that requires statutory synthesis across
  multiple provisions, even when such synthesis would be a natural real-world
  legal question.
- Not legal advice and not a substitute for complete legal research.

## Files

- `qa.jsonl` — minimal consumer-facing pairs.
- `qa_with_provenance.jsonl` — full source, evidence, generation, judgment, and
  selection metadata.
- `quality_report.json` — per-law and aggregate statistics.
"""


def render_dataset_card(
    release_point: str,
    retrieved_at: str,
    generator_model: str,
    judge_model: str,
) -> str:
    return DATASET_CARD_TEMPLATE.format(
        release_point=release_point,
        retrieved_at=retrieved_at,
        generator_model=generator_model,
        judge_model=judge_model,
    )
