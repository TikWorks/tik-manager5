"""``tik snapshot <project_root> [--out FILE]``: a dated JSON manifest of the whole store.

It lists every record's id and revision, every claim, every pointer and each
actor's last event seq. Keep it next to a backup; after a restore,
``tik verify --against SNAPSHOT`` reports what the restore is missing.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from tik_manager5.commands._common import (
    CommandError,
    Inventory,
    add_project_arguments,
    metadata_root,
    open_store,
    take_inventory,
)
from tik_manager5.core.records import utc_now

__all__ = ["SNAPSHOT_FORMAT", "SNAPSHOT_VERSION", "build_snapshot", "load_snapshot", "claim_key"]

SNAPSHOT_FORMAT = "tik.snapshot"
SNAPSHOT_VERSION = 1


def register(subparsers) -> None:
    parser = subparsers.add_parser(
        "snapshot",
        help="write a JSON manifest of the store",
        description="Write a dated JSON manifest of every record, claim, pointer and event mark.",
    )
    add_project_arguments(parser)
    parser.add_argument(
        "--out",
        metavar="FILE",
        help="where to write it (default: ./tik-snapshot-<UTC time>.json; '-' for stdout)",
    )
    parser.set_defaults(func=run)


def claim_key(stream_id: str, number: int, conflicted: bool) -> str:
    return f"{stream_id}/v{number:05d}" + ("/conflicted" if conflicted else "")


def build_snapshot(inv: Inventory, project_root: str, meta: str) -> dict[str, Any]:
    claims = {}
    for claim in inv.all_claims():
        key = claim_key(claim.stream_id, claim.number, claim.conflicted)
        claims[key] = {
            "stream_id": claim.stream_id,
            "number": claim.number,
            "state": str(claim.state),
            "record_id": claim.record_id,
            "conflicted": claim.conflicted,
        }
    return {
        "format": SNAPSHOT_FORMAT,
        "version": SNAPSHOT_VERSION,
        "created_at": utc_now(),
        "project_root": project_root,
        "metadata_root": meta,
        "counts": {
            "records": len(inv.records),
            "unreadable": len(inv.unreadable),
            "claims": len(claims),
            "pointers": len(inv.pointers),
            "events": sum(inv.event_marks().values()),
        },
        "records": {
            rid: {"kind": r.kind, "parent_id": r.parent_id, "revision": r.revision}
            for rid, r in sorted(inv.records.items())
        },
        "unreadable": dict(sorted(inv.unreadable.items())),
        "claims": dict(sorted(claims.items())),
        "pointers": {
            name: {"value": p.value, "revision": p.revision}
            for name, p in sorted(inv.pointers.items())
        },
        "event_marks": inv.event_marks(),
    }


def load_snapshot(path: str | Path) -> dict[str, Any]:
    try:
        doc = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise CommandError(f"cannot read snapshot {path}: {exc}") from None
    if not isinstance(doc, dict) or doc.get("format") != SNAPSHOT_FORMAT:
        raise CommandError(f"{path} is not a tik snapshot")
    if int(doc.get("version", 0)) > SNAPSHOT_VERSION:
        raise CommandError(f"{path} was written by a newer tik (version {doc.get('version')})")
    return doc


def run(args: argparse.Namespace) -> int:
    store = open_store(args)
    inv = take_inventory(store)
    doc = build_snapshot(inv, str(args.project_root), str(metadata_root(args)))
    text = json.dumps(doc, indent=1, sort_keys=True, ensure_ascii=False) + "\n"
    if args.out == "-":
        sys.stdout.write(text)
        return 0
    out = Path(args.out or f"tik-snapshot-{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}.json")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text, encoding="utf-8")
    counts = doc["counts"]
    print(
        f"Wrote {out}: {counts['records']} records, {counts['claims']} claims, "
        f"{counts['pointers']} pointers, {len(doc['event_marks'])} event logs"
    )
    return 0
