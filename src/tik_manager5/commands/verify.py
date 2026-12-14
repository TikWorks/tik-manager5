"""``tik verify <project_root> [--against SNAPSHOT]``: check the store and every publish
version.

Problems (exit status 1):

- record files that are unreadable, half-written, too new or misnamed;
- ``record.created`` events naming records that do not exist, records whose parent is missing;
- publish versions whose ``manifest.json`` is missing or disagrees, or whose element files are
  missing or do not match their SHA-256;
- published work versions whose scene file or folder no longer matches what the publish
  recorded (``work_version_sha256``), with the changed files of a folder work named;
- ``latest/<work>``, ``live/<publish>`` and ``promoted/<publish>`` pointers that name a
  missing record, a record of
  the wrong kind or a record of another parent;
- ``live/`` and ``promoted/`` pointers that disagree with the attributed ``live_set`` and
  ``promoted`` annotations (a pointer a sync folder lost or reverted); ``--repair-pointers``
  moves them back;
- claims marked recorded whose record is missing, and sync-tool conflict copies of claims;
- with ``--against``: anything the snapshot lists that the store no longer has.

Publish versions whose files became writable again (``publish.write_protect``) are notes.
Abandoned claims are reported as notes; they are normal after a crash. So are unpublished
work versions whose file changed since its save (a DCC's own Save over it).
"""

from __future__ import annotations

import argparse
from pathlib import Path

from tik_manager5.commands._common import (
    Inventory,
    add_project_arguments,
    claim_label,
    cli_principal,
    metadata_root,
    open_store,
    take_inventory,
)
from tik_manager5.commands.snapshot import claim_key, load_snapshot
from tik_manager5.core.errors import TikError
from tik_manager5.engine.auth import AllowAllPolicy
from tik_manager5.engine.context import EngineContext
from tik_manager5.engine.index import ProjectIndex
from tik_manager5.engine.publishing import (
    Publishing,
    current_scene_sha256,
    hash_tree,
    recorded_scene_sha256,
)
from tik_manager5.store.port import ClaimState

_POINTER_KINDS = {
    "latest": ("work_version", "work"),
    "live": ("publish_version", "publish"),
    "promoted": ("publish_version", "publish"),
}


def register(subparsers) -> None:
    parser = subparsers.add_parser(
        "verify",
        help="check records, publish versions, pointers and claims",
        description=__doc__.split("\n\n", 1)[1] if __doc__ else None,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    add_project_arguments(parser)
    parser.add_argument(
        "--against", metavar="SNAPSHOT", help="also report what this snapshot lists but is gone"
    )
    parser.add_argument(
        "--repair-pointers",
        action="store_true",
        help="move live and promoted pointers back to what their annotations say",
    )
    parser.set_defaults(func=run)


def run(args: argparse.Namespace) -> int:
    store = open_store(args)
    inv = take_inventory(store)
    problems: list[str] = []
    notes: list[str] = []

    _check_records(inv, problems)
    ctx = _context(inv, store, Path(args.project_root))
    publish_versions = _check_publish_versions(inv, ctx, problems)
    _check_work_versions(inv, ctx, problems, notes)
    _check_pointers(inv, problems, notes)
    _check_attributed_pointers(inv, ctx, problems, notes, getattr(args, "repair_pointers", False))
    _check_protection(inv, ctx, notes)
    _check_claims(inv, problems, notes)
    if args.against:
        _check_snapshot(inv, args.against, problems, notes)

    print(f"tik verify {args.project_root} ({metadata_root(args)})")
    print(
        f"  checked {len(inv.records)} records, {publish_versions} publish versions, "
        f"{len(inv.pointers)} pointers, {sum(len(c) for c in inv.claims.values())} claims, "
        f"{len(inv.event_marks())} event logs"
        + (f", against {args.against}" if args.against else "")
    )
    if notes:
        print(f"Notes ({len(notes)}):")
        for line in notes:
            print(f"  - {line}")
    if problems:
        print(f"PROBLEMS ({len(problems)}):")
        for line in problems:
            print(f"  - {line}")
        print("FAILED")
        return 1
    print("OK")
    return 0


def _term(kind: str) -> str:
    """A record kind as the UI says it: ``work_version`` -> ``work version``."""
    return kind.replace("_", " ")


def _name(inv: Inventory, record_id: str | None) -> str:
    record = inv.records.get(record_id or "")
    if record is None:
        return str(record_id)
    name = record.body.get("name")
    term = _term(record.kind)
    if record.kind in ("work_version", "publish_version"):
        return f"{term} v{record.body.get('number', 0):03d} ({record.id})"
    return f"{term} {name!r} ({record.id})" if name else f"{term} ({record.id})"


def _check_records(inv: Inventory, problems: list[str]) -> None:
    for rid, why in sorted(inv.unreadable.items()):
        problems.append(f"record {rid} is unreadable: {why}")
    for event in inv.events:
        if event.type != "record.created" or not event.record_id:
            continue
        if event.record_id not in inv.records and event.record_id not in inv.unreadable:
            problems.append(
                f"event {event.actor}#{event.seq} names record {event.record_id}, which is missing"
            )
    for record in sorted(inv.records.values(), key=lambda r: r.id):
        if record.parent_id and record.parent_id not in inv.records:
            if record.parent_id in inv.unreadable:
                continue  # already reported
            problems.append(f"{_name(inv, record.id)} has a missing parent {record.parent_id}")


def _context(inv: Inventory, store, project_root: Path) -> EngineContext:
    index = ProjectIndex(store, load=False)
    for record in inv.records.values():
        index.add(record)
    return EngineContext(
        store=store, project_root=project_root, policy=AllowAllPolicy(), index=index
    )


def _check_work_versions(
    inv: Inventory, ctx: EngineContext, problems: list[str], notes: list[str]
) -> None:
    """A published work version must still be what its publish versions recorded (TM5-106),
    or what Tik Manager's own Save over it recorded since (decision 0018); an unpublished
    one that changed since its save is only a note."""
    published: dict[str, set[str]] = {}
    for record in inv.records.values():
        if record.kind == "publish_version" and record.body.get("work_version_sha256"):
            wv_id = str(record.body.get("work_version_id") or "")
            published.setdefault(wv_id, set()).add(str(record.body["work_version_sha256"]))
    for record in sorted(inv.records.values(), key=lambda r: r.id):
        if record.kind != "work_version" or not record.body.get("scene_path"):
            continue
        recorded = published.get(record.id) or set()
        sealed = recorded_scene_sha256(ctx, record)
        if not recorded and not sealed:
            continue
        current = current_scene_sha256(ctx, record)
        if current is None:
            if recorded:
                problems.append(f"{_name(inv, record.id)}: its file is missing")
            continue
        if recorded and current not in recorded and current != sealed:
            problems.append(
                f"{_name(inv, record.id)}: changed after it was published"
                + _changed_files(ctx, record)
            )
        elif not recorded and current != sealed:
            notes.append(f"{_name(inv, record.id)}: changed after it was saved")


def _changed_files(ctx: EngineContext, work_version) -> str:
    """``: a.exr, b.exr`` for a folder work version (its recorded per-file hashes)."""
    files = work_version.body.get("scene_files") or {}
    path = ctx.file_path(work_version)
    if not files or not path.is_dir():
        return ""
    _sha, _size, now = hash_tree(path)
    changed = sorted(r for r in set(files) | set(now) if list(files.get(r) or []) != now.get(r))
    return ": " + ", ".join(changed[:10]) + (" ..." if len(changed) > 10 else "")


def _check_publish_versions(inv: Inventory, ctx: EngineContext, problems: list[str]) -> int:
    publishing = Publishing(ctx, None)
    principal = cli_principal()
    count = 0
    for record in sorted(inv.records.values(), key=lambda r: r.id):
        if record.kind != "publish_version":
            continue
        count += 1
        label = _publish_version_label(inv, record)
        try:
            found = publishing.verify(record.id, principal)
        except (TikError, KeyError, ValueError, TypeError) as exc:
            problems.append(f"{label}: cannot verify: {exc}")
            continue
        problems.extend(f"{label}: {line}" for line in found)
    return count


def _publish_version_label(inv: Inventory, publish_version) -> str:
    publish = inv.records.get(publish_version.parent_id or "")
    publish_name = publish.body.get("name", "") if publish else publish_version.parent_id
    number = publish_version.body.get("number", 0)
    return f"publish version {publish_name} v{number:03d} ({publish_version.id})"


def _check_pointers(inv: Inventory, problems: list[str], notes: list[str]) -> None:
    for name, why in sorted(inv.unreadable_pointers.items()):
        problems.append(f"pointer {name} is unreadable: {why}")
    for name, pointer in sorted(inv.pointers.items()):
        prefix, _, stream_id = name.partition("/")
        if prefix not in _POINTER_KINDS:
            notes.append(f"pointer {name} is of an unknown family")
            continue
        kind, parent_kind = _POINTER_KINDS[prefix]
        parent = inv.records.get(stream_id)
        if parent is None:
            problems.append(f"pointer {name}: its {_term(parent_kind)} {stream_id} is missing")
        elif parent.kind != parent_kind:
            problems.append(
                f"pointer {name}: {stream_id} is a {_term(parent.kind)}, not a {_term(parent_kind)}"
            )
        target = inv.records.get(pointer.value)
        if target is None:
            problems.append(f"pointer {name} points at {pointer.value}, which is missing")
        elif target.kind != kind:
            problems.append(f"pointer {name} points at a {_term(target.kind)}, not a {_term(kind)}")
        elif target.parent_id != stream_id:
            problems.append(
                f"pointer {name} points at {_name(inv, target.id)} of another parent "
                f"({target.parent_id})"
            )


def _check_attributed_pointers(
    inv: Inventory, ctx: EngineContext, problems: list[str], notes: list[str], repair: bool
) -> None:
    """Pointers are a cache of the ``live_set`` and ``promoted`` annotations (TM5-125)."""
    publishing = Publishing(ctx, None)
    for publish in sorted(inv.records.values(), key=lambda r: r.id):
        if publish.kind != "publish":
            continue
        try:
            expected = publishing.expected_pointers(publish.id)
        except (TikError, KeyError, ValueError, TypeError) as exc:
            problems.append(f"publish {publish.id}: cannot read its pointers' history: {exc}")
            continue
        wrong: dict[str, str] = {}
        for branch, field in (("live", "live_set"), ("promoted", "promoted")):
            want = expected[branch]
            pointer = inv.pointers.get(f"{branch}/{publish.id}")
            if want is None or (pointer is not None and pointer.value == want):
                continue
            has_history = ctx.index.current(publish.id, field) is not None
            if pointer is not None and not has_history and pointer.value in inv.records:
                continue  # an imported or older pointer: nothing says otherwise
            wrong[branch] = (
                f"pointer {branch}/{publish.id} names "
                f"{pointer.value if pointer else 'nothing'}, its history says {_name(inv, want)}"
            )
        if not wrong:
            continue
        if repair:
            for line in publishing.repair_pointers(publish.id, branches=list(wrong)):
                notes.append(f"repaired {line}")
        else:
            problems.extend(f"{line} (tik verify --repair-pointers)" for line in wrong.values())


def _check_protection(inv: Inventory, ctx: EngineContext, notes: list[str]) -> None:
    from tik_manager5.engine.protect import writable_files

    try:
        wanted = bool(ctx.shared_setting("publish", "write_protect"))
    except Exception:  # noqa: BLE001
        wanted = True
    if not wanted:
        return
    publishing = Publishing(ctx, None)
    for record in sorted(inv.records.values(), key=lambda r: r.id):
        if record.kind != "publish_version":
            continue
        try:
            found = writable_files(publishing.package_dir(record))
        except (TikError, KeyError, ValueError, TypeError):
            continue
        if found:
            notes.append(
                f"{_publish_version_label(inv, record)}: {len(found)} file(s) are writable "
                f"again, such as {found[0].name}"
            )


def _check_claims(inv: Inventory, problems: list[str], notes: list[str]) -> None:
    for claim in inv.all_claims():
        if claim.conflicted:
            problems.append(f"conflicted claim (sync conflict copy): {claim_label(inv, claim)}")
        if claim.state == ClaimState.RECORDED:
            record = inv.records.get(claim.record_id or "")
            if record is None and claim.record_id not in inv.unreadable:
                problems.append(
                    f"claim {claim_label(inv, claim)} is recorded as {claim.record_id}, "
                    "which is missing"
                )
            elif record is not None and record.body.get("number") != claim.number:
                problems.append(
                    f"claim {claim_label(inv, claim)} is recorded as {_name(inv, record.id)}"
                )
    for claim in inv.abandoned:
        notes.append(f"abandoned claim: {claim_label(inv, claim)}")


def _check_snapshot(inv: Inventory, path: str, problems: list[str], notes: list[str]) -> None:
    snap = load_snapshot(path)
    for rid, entry in sorted(snap.get("records", {}).items()):
        record = inv.records.get(rid)
        if record is None:
            why = "unreadable" if rid in inv.unreadable else "missing"
            problems.append(
                f"since snapshot: {_term(str(entry.get('kind')))} record {rid} is {why}"
            )
        elif record.revision != entry.get("revision"):
            problems.append(f"since snapshot: record {rid} changed (records are write-once)")
    added = len(set(inv.records) - set(snap.get("records", {})))
    if added:
        notes.append(f"{added} records were added after the snapshot")

    claims = {claim_key(c.stream_id, c.number, c.conflicted): c for c in inv.all_claims()}
    for key, entry in sorted(snap.get("claims", {}).items()):
        claim = claims.get(key)
        if claim is None:
            problems.append(f"since snapshot: claim {key} is missing")
        elif entry.get("state") == ClaimState.RECORDED and claim.state != ClaimState.RECORDED:
            problems.append(f"since snapshot: claim {key} went back to {claim.state}")

    for name, entry in sorted(snap.get("pointers", {}).items()):
        pointer = inv.pointers.get(name)
        if pointer is None:
            problems.append(f"since snapshot: pointer {name} is missing")
        elif pointer.value != entry.get("value"):
            notes.append(f"pointer {name} moved since the snapshot")

    marks = inv.event_marks()
    for actor, seq in sorted(snap.get("event_marks", {}).items()):
        have = marks.get(actor, 0)
        if have < seq:
            problems.append(
                f"since snapshot: event log {actor} ends at seq {have}, the snapshot saw {seq}"
            )
