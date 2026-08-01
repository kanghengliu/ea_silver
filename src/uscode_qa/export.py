"""Export and dataset documentation (WP-14)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from uscode_qa.models import Candidate, Judgment
from uscode_qa.selection import RankedCandidate


class JsonlWriter:
    """Appends one JSON record per line, flushing after every write.

    Used to stream attempts/candidates/judgments to disk the moment they are
    produced, rather than holding a run's results in memory and writing only
    at the end — a crash anywhere downstream (e.g. a bug in ranking) must not
    be able to lose already-completed, already-paid-for API work.
    """

    def __init__(self, path: Path, mode: str = "w"):
        path.parent.mkdir(parents=True, exist_ok=True)
        self._path = path
        self._f = open(path, mode, buffering=1)  # line-buffered

    def write(self, obj: Any) -> None:
        if hasattr(obj, "model_dump"):
            obj = obj.model_dump(mode="json")
        self._f.write(json.dumps(obj) + "\n")
        self._f.flush()

    def close(self) -> None:
        self._f.close()

    def __enter__(self) -> "JsonlWriter":
        return self

    def __exit__(self, *exc_info) -> None:
        self.close()


def build_final_record(
    ranked: RankedCandidate,
    pool_version: int,
    uscode_release_point: str,
    uscode_release_date: str | None,
    source_file_sha256: str,
    text_sha256: str,
    xml_locator: str,
) -> dict:
    c: Candidate = ranked.candidate
    j: Judgment = ranked.judgment
    record_id = f"{c.law_id.lower()}-{c.candidate_id.split('-')[-1]}"
    return {
        "id": record_id,
        "law_id": c.law_id,
        "question": c.question,
        "answer": c.answer,
        "answer_type": c.answer_type.value,
        "topic": c.topic,
        "source": {
            "location": c.source_location,
            "provision_unit_id": c.provision_unit_id,
            "primary_node_id": c.primary_node_id,
            "xml_locator": xml_locator,
            "text_sha256": text_sha256,
        },
        "evidence_spans": [span.model_dump() for span in c.evidence_spans],
        "review_context": {
            "reviewed_node_ids": c.review_context_node_ids,
            "conflicting_node_ids": j.pass_b.conflicting_node_ids,
        },
        "provenance": {
            "uscode_release_point": uscode_release_point,
            "uscode_release_date": uscode_release_date,
            "source_file_sha256": source_file_sha256,
            "generator_model": c.provenance.generator_model,
            "generator_prompt_sha256": c.provenance.generator_prompt_sha256,
            "generation_request_id": c.provenance.generation_request_id,
        },
        "judgment": {
            "judge_model": j.pass_a.judge_model,
            "judge_prompt_sha256_pass_a": j.pass_a.judge_prompt_sha256,
            "judge_prompt_sha256_pass_b": j.pass_b.judge_prompt_sha256,
            "pass_a_total": j.pass_a.total,
            "pass_b_total": j.pass_b.total,
            "final_score": j.final_score,
            "hard_failures": j.combined_hard_failures,
            "eligible": j.eligible,
        },
        "selection": {
            "pool_version": pool_version,
            "rank_within_law": ranked.rank_within_law,
            "selected": ranked.selected,
        },
    }


def write_minimal_jsonl(records: list[dict], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w") as f:
        for r in records:
            minimal = {
                "id": r["id"],
                "law": r["law_id"],
                "question": r["question"],
                "answer": r["answer"],
                "answer_type": r["answer_type"],
                "source_location": r["source"]["location"],
            }
            f.write(json.dumps(minimal) + "\n")


def write_provenance_jsonl(records: list[dict], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w") as f:
        for r in records:
            f.write(json.dumps(r) + "\n")


def write_candidate_pool_jsonl(candidates: list[Candidate], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w") as f:
        for c in candidates:
            f.write(json.dumps(c.model_dump(mode="json")) + "\n")


def write_judgments_jsonl(judgments: list[Judgment], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w") as f:
        for j in judgments:
            f.write(json.dumps(j.model_dump(mode="json")) + "\n")


def write_rejections_jsonl(rejections: list[dict], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w") as f:
        for r in rejections:
            f.write(json.dumps(r) + "\n")


def write_attempts_jsonl(attempts: list[dict], path: Path) -> None:
    """Every raw generation attempt (accepted, deterministically rejected, or
    deduplicated), regardless of outcome — the full audit superset that
    `rejections.jsonl` is filtered from. Kept so low-scored and auto-rejected
    items remain available for human-annotator agreement studies."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w") as f:
        for a in attempts:
            f.write(json.dumps(a) + "\n")
