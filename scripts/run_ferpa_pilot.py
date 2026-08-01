"""One-off pilot driver: FERPA only, small pool, to sanity-check output quality
before committing to the full 5-law production run.

Run with `python -u` (or PYTHONUNBUFFERED=1) and without piping through a
buffering command like `tail` if you want to watch progress live."""

import functools
import hashlib
from collections import Counter
from pathlib import Path

print = functools.partial(print, flush=True)

import anthropic

from uscode_qa.xml_parser import parse_title_sections
from uscode_qa.scope import resolve_law_scope
from uscode_qa.provision_units import build_all_provision_units
from uscode_qa.retrieval import build_review_index, retrieve_review_context
from uscode_qa.generation import generate_candidates_sync
from uscode_qa.judging import judge_pool_concurrently
from uscode_qa.anthropic_client import resolve_model
from uscode_qa.pool_builder import build_candidate_pool
from uscode_qa.selection import rank_candidates, evaluate_pool_gates, select_top_fraction
from uscode_qa.export import (
    JsonlWriter,
    build_final_record,
    write_minimal_jsonl,
    write_provenance_jsonl,
)
from uscode_qa.settings import get_settings, DATA_DIR

PILOT_DIR = DATA_DIR / "ferpa_pilot"
TARGET_POOL_SIZE = 40
SCORE_FLOOR = 7.0
# generate.md and the sampling plan are both unchanged since pilot1, so round-1
# requests would be byte-identical and served entirely from data/api_cache/.
# Force fresh generation calls here to actually re-exercise the pipeline
# (judge calls are already guaranteed fresh since rubric.md is now folded
# into the judge system prompt, changing its cache key).
USE_GENERATION_CACHE = False

settings = get_settings()
laws = settings.load_laws()

p = Path("data/raw/119-102/usc20/usc20.xml")
sha = hashlib.sha256(p.read_bytes()).hexdigest()
nodes, stats = parse_title_sections(p, sha)
full_by_id = {n.node_id: n for n in nodes}
print(f"parsed title 20: {stats.sections_parsed} sections, {len(nodes)} nodes")

scoped, scope_report = resolve_law_scope("FERPA", laws.laws["FERPA"], nodes)
units = build_all_provision_units(scoped, full_nodes_by_id=full_by_id)
eligible = [u for u in units if u.generation_eligible]
print(f"FERPA: {len(scoped)} scoped nodes, {len(units)} provision units, {len(eligible)} eligible")

review_index = build_review_index("FERPA", scoped, full_by_id)

client = anthropic.Anthropic(api_key=settings.anthropic_api_key)
gen_model = resolve_model(client, "claude-sonnet-5")
judge_model = resolve_model(client, "claude-opus-5")
print(f"generator={gen_model} judge={judge_model}")


def generate_fn(unit, num_requested, prior_attempts):
    return generate_candidates_sync(
        client,
        gen_model,
        unit,
        retrieve_review_context(review_index, unit),
        full_by_id,
        num_requested,
        prior_attempts=prior_attempts,
        use_cache=USE_GENERATION_CACHE,
    )


# Open all incremental writers BEFORE any API calls happen, so every attempt,
# accepted candidate, and judgment is on disk the instant it's produced — a
# crash anywhere downstream (ranking, export, a typo) can never lose
# already-completed, already-paid-for API work.
PILOT_DIR.mkdir(parents=True, exist_ok=True)
attempts_writer = JsonlWriter(PILOT_DIR / "attempts_ferpa.jsonl")
rejections_writer = JsonlWriter(PILOT_DIR / "rejections_ferpa.jsonl")
candidate_pool_writer = JsonlWriter(PILOT_DIR / "candidate_pool_ferpa.jsonl")
judgments_writer = JsonlWriter(PILOT_DIR / "judgments_ferpa.jsonl")


def on_attempt(record):
    attempts_writer.write(record)
    if record.outcome != "accepted":
        rejections_writer.write(record)


def on_accepted(candidate):
    candidate_pool_writer.write(candidate)


print("\n--- building candidate pool ---")
pool_result = build_candidate_pool(
    "FERPA",
    eligible,
    review_index,
    full_by_id,
    generate_fn,
    release_point="119-102",
    generator_model=gen_model,
    target_pool_size=TARGET_POOL_SIZE,
    oversample_factor=1.6,
    configured_max_per_unit=3,
    progress_callback=print,
    on_attempt=on_attempt,
    on_accepted=on_accepted,
)
print(
    f"raw attempts={pool_result.raw_attempt_count} accepted={len(pool_result.accepted)} "
    f"rejected={len(pool_result.rejections)} rounds={pool_result.rounds_used}"
)
print("attempt outcomes:", Counter(a.outcome for a in pool_result.attempts))
print("rejection stages:", Counter(a.stage for a in pool_result.rejections))

print("\n--- judging (concurrent) ---")
units_by_id = {u.provision_unit_id: u for u in eligible}


def unit_and_context_fn(candidate):
    unit = units_by_id[candidate.provision_unit_id]
    return unit, retrieve_review_context(review_index, unit)


judgments = judge_pool_concurrently(
    client,
    judge_model,
    pool_result.accepted,
    unit_and_context_fn,
    full_by_id,
    max_workers=8,
    progress_callback=print,
    on_judgment=judgments_writer.write,
)

attempts_writer.close()
rejections_writer.close()
candidate_pool_writer.close()
judgments_writer.close()
print(f"\nincremental artifacts flushed to {PILOT_DIR} (safe even if anything below now fails)")

missing_judgments = []
ranked = rank_candidates(pool_result.accepted, judgments, on_missing_judgment=missing_judgments.append)
if missing_judgments:
    print(f"WARNING: {len(missing_judgments)} accepted candidate(s) never got a judgment and were excluded from ranking:")
    for c in missing_judgments:
        print(f"  {c.candidate_id}: {c.question[:80]!r}")

gate_report = evaluate_pool_gates(ranked, top_n=int(len(ranked) * 0.5), score_floor=SCORE_FLOOR)
print(f"\ngate report: ok={gate_report.ok} cutoff={gate_report.cutoff_score} hard_failures_in_top={gate_report.hard_failure_candidate_ids}")

selection = select_top_fraction(ranked, pool_version=1, fraction=0.5)
selected = [s for s in selection if s.selected]
print(f"selected {len(selected)} of {len(ranked)}")

records = []
for rc_sel in selection:
    unit = units_by_id[rc_sel.candidate.provision_unit_id]
    rec = build_final_record(
        rc_sel,
        pool_version=1,
        uscode_release_point="119-102",
        uscode_release_date=None,
        source_file_sha256=sha,
        text_sha256=unit.text_sha256,
        xml_locator=full_by_id[unit.primary_node_id].xml_locator,
    )
    records.append(rec)

write_provenance_jsonl(records, PILOT_DIR / "qa_with_provenance_ferpa.jsonl")
write_minimal_jsonl(records, PILOT_DIR / "qa_ferpa.jsonl")

print(f"\nwrote final selection outputs to {PILOT_DIR}")
print("\n=== SAMPLE SELECTED PAIRS ===")
for r in records[:8]:
    if r["selection"]["selected"]:
        print(f"\nQ: {r['question']}")
        print(f"A: {r['answer']}")
        print(f"Source: {r['source']['location']}  score={r['judgment']['final_score']}")
