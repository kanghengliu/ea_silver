"""Add (or refresh) one law's packet in the hosted human-validation site.

    python scripts/build_validation_ui.py FERPA \
        --qa data/ferpa_pilot/qa_with_provenance_ferpa.jsonl

Writes into two places:

  site/data/packet_<law>.json    published — blinded, no judge scores or codes
  site/data/manifest.json        published — regenerated from the packets present
  site/{index,app.js,styles.css} published — the application shell
  data/validation/<law>/key_<law>.json   NOT published — the unblinding key

Publish the `site/` directory to any static host. Every law lives behind one
URL with a statute picker, so the reviewer's link never changes as statutes are
added.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

from uscode_qa.human_validation import (
    build_packet,
    load_jsonl,
    rebuild_manifest,
    repo_relative,
    sync_site_assets,
    write_packet,
)
from uscode_qa.provision_units import build_all_provision_units
from uscode_qa.scope import resolve_law_scope
from uscode_qa.settings import DATA_DIR, REPO_ROOT, get_settings
from uscode_qa.xml_parser import parse_title_sections

RAW_DIR = DATA_DIR / "raw"


def parse_args() -> argparse.Namespace:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("law", help="Law id as configured in config/laws.yaml (FERPA, PPRA, COPPA, CIPA, IDEA)")
    ap.add_argument("--qa", required=True, type=Path, help="qa_with_provenance_<law>.jsonl")
    ap.add_argument("--site", type=Path, default=REPO_ROOT / "site", help="Publishable site directory")
    ap.add_argument("--keys", type=Path, default=DATA_DIR / "validation", help="Where to keep unblinding keys")
    ap.add_argument("--release-point", default="119-102")
    ap.add_argument(
        "--only",
        choices=["all", "selected", "unselected"],
        default="all",
        help="Which items to include. Default 'all' — reviewing the items the judges "
        "rejected alongside the ones they passed is what makes judge recall measurable.",
    )
    ap.add_argument("--limit", type=int, default=None, help="Cap the packet size (applied after shuffling)")
    ap.add_argument("--seed", type=int, default=20260803, help="Shuffle seed; use --seed 0 to keep file order")
    return ap.parse_args()


def main() -> None:
    args = parse_args()
    settings = get_settings()
    laws = settings.load_laws()
    if args.law not in laws.laws:
        raise SystemExit(f"Unknown law {args.law!r}. Configured: {sorted(laws.laws)}")
    law_config = laws.laws[args.law]

    titles = sorted({selector.title for selector in law_config.selectors})
    nodes = []
    for title in titles:
        path = RAW_DIR / args.release_point / f"usc{title}" / f"usc{title}.xml"
        if not path.exists():
            raise SystemExit(
                f"Missing {path}. Restore the pinned release first "
                f"(see data/manifests/release_manifest_{args.release_point}.json)."
            )
        sha = hashlib.sha256(path.read_bytes()).hexdigest()
        title_nodes, stats = parse_title_sections(path, sha)
        print(f"parsed title {title}: {stats.sections_parsed} sections, {len(title_nodes)} nodes")
        nodes.extend(title_nodes)

    nodes_by_id = {n.node_id: n for n in nodes}
    scoped, scope_report = resolve_law_scope(args.law, law_config, nodes)
    if not scope_report.ok:
        raise SystemExit(f"Scope resolution failed for {args.law}: {scope_report.missing_selectors}")
    units = build_all_provision_units(scoped, full_nodes_by_id=nodes_by_id)
    units_by_id = {u.provision_unit_id: u for u in units}
    print(f"{args.law}: {len(scoped)} scoped nodes, {len(units)} provision units")

    records = load_jsonl(args.qa)
    if args.only == "selected":
        records = [r for r in records if (r.get("selection") or {}).get("selected")]
    elif args.only == "unselected":
        records = [r for r in records if not (r.get("selection") or {}).get("selected")]
    if not records:
        raise SystemExit(f"No records left after --only {args.only}")

    packet, key = build_packet(
        law_id=args.law,
        law_full_name=law_config.full_name,
        qa_records=records,
        units_by_id=units_by_id,
        nodes_by_id=nodes_by_id,
        all_nodes=nodes,
        release_point=args.release_point,
        shuffle_seed=None if args.seed == 0 else args.seed,
    )

    if args.limit is not None and args.limit < len(packet["items"]):
        packet["items"] = packet["items"][: args.limit]
        kept = {item["id"] for item in packet["items"]}
        used_sections = {item["section_key"] for item in packet["items"]}
        packet["sections"] = {k: v for k, v in packet["sections"].items() if k in used_sections}
        key["items"] = {k: v for k, v in key["items"].items() if k in kept}

    sync_site_assets(args.site)
    packet_path = write_packet(args.site, packet, key)
    manifest = rebuild_manifest(args.site)

    key_dir = args.keys / args.law.lower()
    key_dir.mkdir(parents=True, exist_ok=True)
    key_path = key_dir / f"key_{args.law.lower()}.json"
    key_path.write_text(json.dumps(key, indent=2), encoding="utf-8")

    strata: dict[str, int] = {}
    for entry in key["items"].values():
        label = (
            "judge-clean (selected)" if entry["selected"]
            else "judge-clean (below cutoff)" if entry["eligible"]
            else "judge-excluded (hard failure)"
        )
        strata[label] = strata.get(label, 0) + 1

    print(f"\npacket {packet['packet_sha256']} — {len(packet['items'])} items, {len(packet['sections'])} section(s)")
    for label, count in sorted(strata.items()):
        print(f"  {count:>3}  {label}")
    if key["unmatched_evidence_item_ids"]:
        print(
            f"  note: {len(key['unmatched_evidence_item_ids'])} item(s) had an evidence quote that did not "
            "match the provision text exactly, so nothing is underlined for them"
        )

    print(f"\n  published: {repo_relative(packet_path)}  ({packet_path.stat().st_size // 1024} KB)")
    print(f"  site now serves: {', '.join(d['law_id'] for d in manifest['datasets']) or '(nothing)'}")
    print(f"  kept private:  {repo_relative(key_path)}  (unblinding key — never publish)")
    print(f"\n  preview with:  python -m http.server -d {repo_relative(args.site)} 8000")


if __name__ == "__main__":
    main()
