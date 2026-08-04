"""Join an annotator's responses to the LLM judge verdicts and report judge recall.

    python scripts/score_validation.py \
        --responses responses_ferpa_2026-08-10.json \
        --key data/validation/ferpa/key_ferpa.json \
        --judgments data/ferpa_pilot/judgments_ferpa.jsonl \
        --disagreements data/validation/ferpa/disagreements_ferpa.csv

The question this answers is deliberately asymmetric. A false positive from the
judges (an exclusion code on a fine item) costs a usable item. A false negative
(no code on a bad item) puts a bad item in the eval set. So the headline number
is the miss rate: of the items the judges passed, how many did the human flag.
"""

from __future__ import annotations

import argparse
import csv
import json
import math
from collections import Counter
from pathlib import Path

from uscode_qa.human_validation import load_jsonl
from uscode_qa.settings import CONFIG_DIR

import yaml

YES, NO, UNSURE = "yes", "no", "unsure"


def wilson(successes: int, total: int, z: float = 1.96) -> tuple[float, float]:
    """Wilson score interval — behaves sensibly at 0/n and n/n, unlike the normal approximation."""
    if total == 0:
        return (0.0, 0.0)
    p = successes / total
    denom = 1 + z**2 / total
    center = (p + z**2 / (2 * total)) / denom
    margin = z * math.sqrt(p * (1 - p) / total + z**2 / (4 * total**2)) / denom
    return (max(0.0, center - margin), min(1.0, center + margin))


def pct(part: int, whole: int) -> str:
    return f"{100 * part / whole:5.1f}%" if whole else "    — "


def stratum_of(entry: dict) -> str:
    if entry.get("selected"):
        return "passed + selected (top 50%)"
    if entry.get("eligible"):
        return "passed, below the score cutoff"
    return "excluded by a judge code"


def parse_args() -> argparse.Namespace:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--responses", required=True, type=Path, help="responses_<law>_<date>.json from the UI")
    ap.add_argument("--key", required=True, type=Path, help="key_<law>.json written alongside the packet")
    ap.add_argument("--judgments", required=True, type=Path, help="judgments_<law>.jsonl")
    ap.add_argument("--disagreements", type=Path, default=None, help="Write a CSV of every disagreement here")
    ap.add_argument("--json-out", type=Path, default=None, help="Write the computed metrics as JSON")
    ap.add_argument(
        "--unsure",
        choices=["exclude", "flag", "clean"],
        default="exclude",
        help="How to treat an 'unsure' answer in the binary rates (default: leave it out and report it separately)",
    )
    return ap.parse_args()


def main() -> None:
    args = parse_args()
    responses_doc = json.loads(args.responses.read_text())
    key = json.loads(args.key.read_text())

    if responses_doc.get("packet_sha256") != key.get("packet_sha256"):
        raise SystemExit(
            f"Packet mismatch: responses are for {responses_doc.get('packet_sha256')} "
            f"but the key is for {key.get('packet_sha256')}. These cannot be joined."
        )

    judgments = {j["candidate_id"]: j for j in load_jsonl(args.judgments)}
    question_codes: dict[str, list[str]] = key["question_codes"]
    all_mapped_codes = {code for codes in question_codes.values() for code in codes}
    configured_codes = set(yaml.safe_load((CONFIG_DIR / "judge_failure_codes.yaml").read_text())["codes"])

    rows = []
    incomplete = 0
    for response in responses_doc["responses"]:
        if not response.get("complete"):
            incomplete += 1
            continue
        item_id = response["id"]
        entry = key["items"][item_id]
        llm_codes = set(judgments[item_id]["combined_hard_failures"])

        human = {}
        for question_id in question_codes:
            answer = response["answers"].get(question_id)
            if answer == UNSURE:
                answer = {"flag": YES, "clean": NO, "exclude": UNSURE}[args.unsure]
            human[question_id] = answer

        rows.append(
            {
                "id": item_id,
                "citation": entry["citation"],
                "stratum": stratum_of(entry),
                "final_score": entry["final_score"],
                "llm_codes": llm_codes,
                "llm_flags": {q: bool(llm_codes & set(codes)) for q, codes in question_codes.items()},
                "human": human,
                "human_any": any(v == YES for v in human.values()),
                "llm_any": bool(llm_codes),
                "notes": response.get("notes", {}),
                "comment": response.get("comment", ""),
                "seconds": response.get("seconds_on_item", 0),
            }
        )

    if not rows:
        raise SystemExit("No completed responses to score.")

    law = responses_doc.get("law_id", key.get("law_id", "?"))
    out = [
        "",
        f"  {law} — human validation vs. LLM judge",
        f"  {len(rows)} items scored" + (f", {incomplete} left incomplete" if incomplete else ""),
        f"  'unsure' answers are treated as: {args.unsure}",
        "",
    ]

    # ---- headline: what the judges let through ----
    passed = [r for r in rows if not r["llm_any"]]
    missed = [r for r in passed if r["human_any"]]
    selected = [r for r in rows if r["stratum"].startswith("passed + selected")]
    selected_missed = [r for r in selected if r["human_any"]]

    out += ["  JUDGE MISSES — items with no judge code that the expert flagged", "  " + "-" * 62]
    for label, group, flagged in [
        ("every item the judges passed", passed, missed),
        ("the top-50% selection only", selected, selected_missed),
    ]:
        low, high = wilson(len(flagged), len(group))
        out.append(
            f"  {len(flagged):>3} of {len(group):<3} {label:<32} {pct(len(flagged), len(group))}"
            f"   95% CI [{100*low:.0f}%, {100*high:.0f}%]"
        )
    out.append("")

    # ---- agreement by stratum ----
    out += ["  BY STRATUM", "  " + "-" * 62]
    by_stratum: dict[str, list[dict]] = {}
    for row in rows:
        by_stratum.setdefault(row["stratum"], []).append(row)
    for stratum, group in sorted(by_stratum.items()):
        flagged = [r for r in group if r["human_any"]]
        out.append(f"  {len(flagged):>3} of {len(group):<3} flagged by the expert   {pct(len(flagged), len(group))}   {stratum}")
    out.append("")

    # ---- per-question confusion ----
    out += [
        "  PER CHECK — expert flag vs. matching judge code",
        "  " + "-" * 62,
        f"  {'':<4} {'both':>5} {'expert':>7} {'judge':>6} {'neither':>8}   {'recall':>7} {'precision':>10}",
        f"  {'':<4} {'':>5} {'only':>7} {'only':>6} {'':>8}",
    ]
    per_question = {}
    for question_id in question_codes:
        both = sum(1 for r in rows if r["human"][question_id] == YES and r["llm_flags"][question_id])
        human_only = sum(1 for r in rows if r["human"][question_id] == YES and not r["llm_flags"][question_id])
        llm_only = sum(1 for r in rows if r["human"][question_id] != YES and r["llm_flags"][question_id])
        neither = len(rows) - both - human_only - llm_only
        recall = both / (both + human_only) if (both + human_only) else None
        precision = both / (both + llm_only) if (both + llm_only) else None
        per_question[question_id] = {
            "both": both, "expert_only": human_only, "judge_only": llm_only, "neither": neither,
            "recall": recall, "precision": precision,
        }
        out.append(
            f"  {question_id:<4} {both:>5} {human_only:>7} {llm_only:>6} {neither:>8}   "
            f"{(f'{100*recall:.0f}%' if recall is not None else '   —'):>7} "
            f"{(f'{100*precision:.0f}%' if precision is not None else '   —'):>10}"
        )
    out += [
        "",
        "  recall    = of the items the expert flagged on this check, the share the judges also coded",
        "  precision = of the items the judges coded on this check, the share the expert also flagged",
        "",
    ]

    # ---- unsure and coverage bookkeeping ----
    unsure_counts = Counter()
    for response in responses_doc["responses"]:
        for question_id, answer in (response.get("answers") or {}).items():
            if answer == UNSURE:
                unsure_counts[question_id] += 1
    if unsure_counts:
        detail = ", ".join(f"{q} {n}" for q, n in sorted(unsure_counts.items()))
        out += [f"  'unsure' answers: {detail}", ""]

    uncovered = sorted(configured_codes - all_mapped_codes)
    if uncovered:
        out += [
            "  Judge codes with no counterpart question in the annotator instrument",
            "  (a judge-only check — the expert was never asked about these):",
            "    " + ", ".join(uncovered),
            "",
        ]

    # ---- the actual disagreements ----
    misses = sorted(missed, key=lambda r: (r["stratum"], r["id"]))
    if misses:
        out += ["  ITEMS TO READ YOURSELF — judges passed, expert flagged", "  " + "-" * 62]
        for row in misses:
            flags = ", ".join(q for q, v in row["human"].items() if v == YES)
            out.append(f"  {row['id']}  {row['citation']:<32} score={row['final_score']}  {flags}")
            for question_id, note in (row["notes"] or {}).items():
                if note.strip():
                    out.append(f"      {question_id}: {note.strip()}")
            if row["comment"].strip():
                out.append(f"      note: {row['comment'].strip()}")
        out.append("")

    print("\n".join(out))

    if args.disagreements:
        args.disagreements.parent.mkdir(parents=True, exist_ok=True)
        with open(args.disagreements, "w", newline="", encoding="utf-8") as fh:
            writer = csv.writer(fh)
            writer.writerow(
                ["id", "citation", "stratum", "final_score", "disagreement",
                 "expert_flags", "judge_codes", "expert_notes", "expert_comment", "seconds_on_item"]
            )
            for row in rows:
                expert_flags = [q for q, v in row["human"].items() if v == YES]
                judge_questions = [q for q, v in row["llm_flags"].items() if v]
                if set(expert_flags) == set(judge_questions):
                    continue
                kind = (
                    "judge missed it" if expert_flags and not row["llm_any"]
                    else "judge only" if not expert_flags
                    else "different checks"
                )
                writer.writerow([
                    row["id"], row["citation"], row["stratum"], row["final_score"], kind,
                    "|".join(expert_flags), "|".join(sorted(row["llm_codes"])),
                    " | ".join(f"{q}: {n.strip()}" for q, n in (row["notes"] or {}).items() if n.strip()),
                    row["comment"].strip(), row["seconds"],
                ])
        print(f"  wrote {args.disagreements}")

    if args.json_out:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(json.dumps({
            "law_id": law,
            "packet_sha256": key["packet_sha256"],
            "scored_items": len(rows),
            "incomplete_items": incomplete,
            "unsure_policy": args.unsure,
            "judge_misses": {
                "all_passed": {"flagged": len(missed), "total": len(passed)},
                "selected_only": {"flagged": len(selected_missed), "total": len(selected)},
            },
            "per_question": per_question,
            "uncovered_judge_codes": uncovered,
        }, indent=2))
        print(f"  wrote {args.json_out}")


if __name__ == "__main__":
    main()
