"""Human validation packet construction (downstream expert review).

Builds the data for a hosted static review site that shows a domain expert each
QA pair alongside the exact statutory text it was generated from, and collects
answers to the exclusion questions in ``prompts/annotator_validation.md``.

The site is a fixed shell (``templates/site``) plus one JSON packet per law, so
adding a statute is writing a file and rebuilding the manifest — no rebuild of
the application itself.

Two hard rules shape this module:

1. **The packet is blinded.** No judge score, eligibility flag, failure code, or
   selection rank ever reaches the published data. The whole point of the
   exercise is to measure LLM-judge recall — whether the expert surfaces
   problems on items the judges passed — and that measurement is worthless if
   the expert can see what the judges decided. The unblinding key is written
   separately and stays out of the published directory.

2. **The packet is self-sufficient.** It carries the provision text and the full
   section text, so review never depends on the annotator navigating a citation
   correctly. External links are a convenience, not the primary source.
"""

from __future__ import annotations

import hashlib
import json
import random
import re
from dataclasses import dataclass, field
from pathlib import Path

from uscode_qa.provision_units import ProvisionUnit
from uscode_qa.settings import PROMPTS_DIR, REPO_ROOT
from uscode_qa.statutory_nodes import StatutoryNode

SITE_TEMPLATE_DIR = Path(__file__).resolve().parent / "templates" / "site"
SITE_ASSETS = ("index.html", "app.js", "styles.css")
ANNOTATOR_PROMPT_PATH = PROMPTS_DIR / "annotator_validation.md"

_QUESTION_HEADER_RE = re.compile(r"^Q(?P<num>\d+)\s*[—-]\s*(?P<title>.+)$")


class ValidationPacketError(Exception):
    pass


@dataclass
class ValidationQuestion:
    id: str
    title: str
    text: str
    codes: list[str] = field(default_factory=list)


def parse_annotator_questions(path: Path = ANNOTATOR_PROMPT_PATH) -> list[ValidationQuestion]:
    """Parse the annotator prompt so the UI and the scorer share one source of truth.

    The ``Codes:`` lines are captured for the scoring join but are deliberately
    not surfaced to the annotator — showing the machine taxonomy would prime the
    very judgments we are trying to collect independently.
    """
    questions: list[ValidationQuestion] = []
    current: ValidationQuestion | None = None
    mode = "body"

    for raw_line in path.read_text().splitlines():
        line = raw_line.strip()
        header = _QUESTION_HEADER_RE.match(line)
        if header:
            current = ValidationQuestion(
                id=f"Q{header.group('num')}",
                title=header.group("title").strip(),
                text="",
            )
            questions.append(current)
            mode = "body"
            continue
        if current is None:
            continue
        if line.startswith("Codes:"):
            mode = "codes"
            line = line[len("Codes:") :]
        if not line:
            mode = "body" if mode == "body" else mode
            continue
        if mode == "codes":
            current.codes.extend(code.strip() for code in line.split(",") if code.strip())
        else:
            current.text = f"{current.text} {line}".strip()

    if not questions:
        raise ValidationPacketError(f"No questions parsed from {path}")
    return questions


def _display_label(node: StatutoryNode) -> str:
    return "".join(f"({label})" for label in node.labels)


def _highlight_ranges(text: str, quotes: list[str]) -> list[list[int]]:
    """Character ranges in `text` covered by an evidence quote, merged and sorted.

    Matching is exact-substring only. A quote that does not match (e.g. it spans
    a lead-in boundary) simply produces no highlight rather than a fuzzy one —
    a wrong highlight would misdirect the annotator's reading of the provision.
    """
    ranges: list[list[int]] = []
    for quote in quotes:
        needle = quote.strip()
        if len(needle) < 8:
            continue
        start = text.find(needle)
        if start == -1:
            continue
        ranges.append([start, start + len(needle)])

    ranges.sort()
    merged: list[list[int]] = []
    for start, end in ranges:
        if merged and start <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    return merged


def build_provision_view(
    unit: ProvisionUnit,
    nodes_by_id: dict[str, StatutoryNode],
    evidence_quotes: list[str],
) -> dict:
    """Render the provision unit as ordered segments: inherited lead-ins, then the primary node."""
    segments = []
    for node_id in unit.grammatical_lead_in_node_ids:
        node = nodes_by_id[node_id]
        text = node.text_exact.strip()
        segments.append(
            {
                "role": "lead_in",
                "label": _display_label(node),
                "heading": node.heading,
                "text": text,
                "highlights": _highlight_ranges(text, evidence_quotes),
            }
        )

    primary = nodes_by_id[unit.primary_node_id]
    primary_text = primary.text_exact.strip()
    segments.append(
        {
            "role": "primary",
            "label": _display_label(primary),
            "heading": primary.heading,
            "text": primary_text,
            "highlights": _highlight_ranges(primary_text, evidence_quotes),
        }
    )
    return {
        "citation": unit.source_location,
        "segments": segments,
        "word_count": len(unit.text_exact.split()),
    }


def build_section_view(title: str, section: str, nodes: list[StatutoryNode]) -> dict:
    """The complete text of the section a provision lives in, in document order.

    Section views are shared by every item citing that section, so nothing here
    may depend on which provision was cited — the UI marks the cited node at
    render time from the item's own ``primary_node_id``.
    """
    in_section = sorted(
        (n for n in nodes if n.title == title and n.section == section),
        key=lambda n: n.document_order,
    )
    body = [
        {
            "node_id": n.node_id,
            "label": _display_label(n),
            "heading": n.heading,
            "text": n.text_exact.strip(),
            "depth": len(n.labels),
            "status": n.status.value,
        }
        for n in in_section
        # The section root's heading is rendered as the view's title; re-listing
        # it in the body would print the section name twice.
        if n.text_exact.strip() or (n.heading and n.labels)
    ]
    root = next((n for n in in_section if not n.labels), None)
    return {
        "key": f"{title}-{section}",
        "citation": f"{title} U.S.C. § {section}",
        "heading": root.heading if root else None,
        "body": body,
    }


def external_links(title: str, section: str, labels: list[str]) -> dict:
    """Deep links to the same provision on the two canonical public readers."""
    anchor = "_".join(labels)
    return {
        "house": (
            "https://uscode.house.gov/view.xhtml?req=granuleid:"
            f"USC-prelim-title{title}-section{section}&num=0&edition=prelim"
        ),
        "cornell": f"https://www.law.cornell.edu/uscode/text/{title}/{section}"
        + (f"#{anchor}" if anchor else ""),
    }


def build_packet(
    law_id: str,
    law_full_name: str,
    qa_records: list[dict],
    units_by_id: dict[str, ProvisionUnit],
    nodes_by_id: dict[str, StatutoryNode],
    all_nodes: list[StatutoryNode],
    release_point: str,
    shuffle_seed: int | None = 20260803,
) -> tuple[dict, dict]:
    """Return ``(packet, key)``.

    ``packet`` is blinded and safe to hand to the annotator. ``key`` maps item
    ids back to judge verdicts and is for the analyst only.
    """
    items = []
    sections: dict[str, dict] = {}
    unmatched_evidence: list[str] = []

    for record in qa_records:
        item_id = record["id"]
        source = record.get("source") or {}
        unit_id = source.get("provision_unit_id")
        location = source.get("location") or record.get("source_location")

        if unit_id is None:
            raise ValidationPacketError(
                f"{item_id}: needs the provenance JSONL (provision_unit_id missing). "
                "Point --qa at qa_with_provenance_<law>.jsonl."
            )
        unit = units_by_id.get(unit_id)
        if unit is None:
            raise ValidationPacketError(f"{item_id}: provision unit {unit_id} not found in parsed corpus")

        quotes = [span["quote"] for span in record.get("evidence_spans", [])]
        provision = build_provision_view(unit, nodes_by_id, quotes)
        if quotes and not any(seg["highlights"] for seg in provision["segments"]):
            unmatched_evidence.append(item_id)

        primary = nodes_by_id[unit.primary_node_id]
        if primary.section is None:  # unreachable: unit construction rejects section-less nodes
            raise ValidationPacketError(f"{item_id}: primary node {primary.node_id} has no section")
        section_view = build_section_view(primary.title, primary.section, all_nodes)
        sections.setdefault(section_view["key"], section_view)

        items.append(
            {
                "id": item_id,
                "question": record["question"],
                "answer": record["answer"],
                "answer_type": record.get("answer_type"),
                "citation": location,
                "provision": provision,
                "section_key": section_view["key"],
                "primary_node_id": primary.node_id,
                "links": external_links(primary.title, primary.section, primary.labels),
            }
        )

    if shuffle_seed is not None:
        random.Random(shuffle_seed).shuffle(items)

    packet = {
        "law_id": law_id,
        "law_full_name": law_full_name,
        "release_point": release_point,
        "questions": [q.__dict__ | {"codes": []} for q in parse_annotator_questions()],
        "items": items,
        "sections": sections,
        "packet_sha256": "",
    }
    packet["packet_sha256"] = hashlib.sha256(
        json.dumps([i["id"] for i in items], sort_keys=True).encode()
    ).hexdigest()[:16]

    key = {
        "law_id": law_id,
        "packet_sha256": packet["packet_sha256"],
        "shuffle_seed": shuffle_seed,
        "unmatched_evidence_item_ids": unmatched_evidence,
        "question_codes": {q.id: q.codes for q in parse_annotator_questions()},
        "items": {},
    }
    for position, item in enumerate(items, start=1):
        record = next(r for r in qa_records if r["id"] == item["id"])
        judgment = record.get("judgment") or {}
        selection = record.get("selection") or {}
        key["items"][item["id"]] = {
            "display_position": position,
            "citation": item["citation"],
            "final_score": judgment.get("final_score"),
            "eligible": judgment.get("eligible"),
            "hard_failures": judgment.get("hard_failures", []),
            "selected": selection.get("selected"),
        }
    return packet, key


def assert_blinded(published_text: str, key: dict) -> None:
    """Fail loudly if any judge signal leaked into annotator-facing data."""
    leaks: list[str] = []
    for token in ("final_score", "hard_failures", "combined_hard_failures", "judge_model", "rank_within_law"):
        if token in published_text:
            leaks.append(token)
    for codes in key["question_codes"].values():
        for code in codes:
            if code in published_text:
                leaks.append(code)
    if leaks:
        raise ValidationPacketError(f"Judge signal leaked into published data: {sorted(set(leaks))}")


def sync_site_assets(site_dir: Path) -> list[Path]:
    """Copy the application shell into the publishable site directory."""
    site_dir.mkdir(parents=True, exist_ok=True)
    written = []
    for name in SITE_ASSETS:
        source = SITE_TEMPLATE_DIR / name
        if not source.exists():
            raise ValidationPacketError(f"Missing site asset {source}")
        target = site_dir / name
        target.write_text(source.read_text(), encoding="utf-8")
        written.append(target)
    return written


def write_packet(site_dir: Path, packet: dict, key: dict) -> Path:
    """Write one law's packet into the site's data directory, blinding-checked."""
    data_dir = site_dir / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(packet, ensure_ascii=False, indent=1)
    assert_blinded(payload, key)
    path = data_dir / f"packet_{packet['law_id'].lower()}.json"
    path.write_text(payload, encoding="utf-8")
    return path


def rebuild_manifest(site_dir: Path) -> dict:
    """Regenerate data/manifest.json from whatever packets are present.

    Derived from the directory rather than accumulated, so a deleted packet
    disappears from the site instead of lingering as a broken entry.
    """
    data_dir = site_dir / "data"
    datasets = []
    for path in sorted(data_dir.glob("packet_*.json")):
        packet = json.loads(path.read_text())
        datasets.append(
            {
                "law_id": packet["law_id"],
                "full_name": packet["law_full_name"],
                "file": f"data/{path.name}",
                "packet_sha256": packet["packet_sha256"],
                "item_count": len(packet["items"]),
                "question_ids": [q["id"] for q in packet["questions"]],
                "release_point": packet["release_point"],
            }
        )
    manifest = {"schema": "validation-site-manifest/1", "datasets": datasets}
    (data_dir / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return manifest


def load_jsonl(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def repo_relative(path: Path) -> str:
    try:
        return str(path.resolve().relative_to(REPO_ROOT))
    except ValueError:
        return str(path)
