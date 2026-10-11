"""``tik info <project_root>``: record counts per kind, event logs and claims needing attention."""

from __future__ import annotations

import argparse
import json

from tik_manager5.commands._common import (
    add_project_arguments,
    claim_label,
    metadata_root,
    open_store,
    take_inventory,
)


def register(subparsers) -> None:
    parser = subparsers.add_parser(
        "info",
        help="summarize a project",
        description="Counts per record kind, event logs, abandoned and conflicted claims.",
    )
    add_project_arguments(parser)
    parser.add_argument("--json", action="store_true", help="print JSON instead of text")
    parser.set_defaults(func=run)


def run(args: argparse.Namespace) -> int:
    store = open_store(args)
    inv = take_inventory(store)
    projects = [r for r in inv.records.values() if r.kind == "project"]
    counts = inv.by_kind()
    marks = inv.event_marks()
    abandoned = inv.abandoned
    conflicted = inv.conflicted()
    if args.json:
        doc = {
            "project_root": str(args.project_root),
            "metadata_root": str(metadata_root(args)),
            "projects": [{"id": p.id, "name": p.body.get("name", "")} for p in projects],
            "records": counts,
            "total_records": len(inv.records),
            "unreadable_records": sorted(inv.unreadable),
            "event_logs": marks,
            "claims": sum(len(c) for c in inv.claims.values()),
            "streams": len(inv.claims),
            "pointers": len(inv.pointers),
            "abandoned_claims": [_claim_doc(c) for c in abandoned],
            "conflicted_claims": [_claim_doc(c) for c in conflicted],
        }
        print(json.dumps(doc, indent=2, sort_keys=True))
        return 0

    print(f"Project root: {args.project_root}")
    print(f"Metadata:     {metadata_root(args)}")
    for p in projects:
        print(f"Project:      {p.body.get('name', '')} ({p.id})")
    print(f"Records:      {len(inv.records)}")
    width = max((len(k) for k in counts), default=0)
    for kind, n in counts.items():
        print(f"  {kind:<{width}}  {n}")
    if inv.unreadable:
        print(f"Unreadable records: {len(inv.unreadable)} (run `tik verify`)")
    print(f"Event logs:   {len(marks)} actors, {sum(marks.values())} events")
    for actor, seq in marks.items():
        print(f"  {actor}  {seq}")
    total_claims = sum(len(c) for c in inv.claims.values())
    print(f"Claims:       {total_claims} in {len(inv.claims)} streams")
    print(f"Pointers:     {len(inv.pointers)}")
    print(f"Abandoned claims: {len(abandoned)}")
    for claim in abandoned:
        print(f"  {claim_label(inv, claim)}")
    print(f"Conflicted claims: {len(conflicted)}")
    for claim in conflicted:
        print(f"  {claim_label(inv, claim)}")
    return 0


def _claim_doc(claim) -> dict:
    return {
        "stream_id": claim.stream_id,
        "number": claim.number,
        "state": str(claim.state),
        "user": claim.user,
        "host": claim.host,
        "claimed_at": claim.claimed_at,
        "record_id": claim.record_id,
        "conflicted": claim.conflicted,
    }
