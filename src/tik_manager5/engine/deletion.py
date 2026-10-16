"""Who deleted what, what a delete hides, and who may delete (TM5-148).

TM4 moved deleted items to a purgatory folder (a move that could half-fail) and its
Resurrect revived the whole chain. TM5 deletes with one ``deleted`` annotation, so a
delete is atomic and attributed; the reason is a note written with it ("Deleted: ...").
``impact`` says what a delete hides before anyone confirms it, and the rule table here
lets an artist delete their own unpublished work while published work needs a lead.
"""

from __future__ import annotations

from typing import Any

from tik_manager5.engine.auth import is_me

__all__ = ["DELETE_PREFIX", "IMPACT_KINDS", "deleted_info", "impact", "delete_action"]

DELETE_PREFIX = "Deleted: "
#: What ``impact`` counts, from the top of the tree down.
IMPACT_KINDS = ("subproject", "task", "category", "work", "work_version", "publish_version")


def deleted_info(index, record_id: str) -> dict[str, Any] | None:
    """``{by, at, reason}`` when ``record_id`` itself is deleted now, else None."""
    current = index.current(record_id, "deleted")
    if current is None or current.body.get("value") is not True:
        return None
    reason = ""
    after = [
        note
        for note in index.notes(record_id)
        if note.created_by == current.created_by and note.id > current.id
    ]
    for note in sorted(after, key=lambda r: r.id):
        text = note.body.get("value")
        if isinstance(text, str) and text.startswith(DELETE_PREFIX):
            reason = text[len(DELETE_PREFIX) :]
        break
    info = {"by": current.created_by, "at": current.created_at, "reason": reason}
    purged = index.value(record_id, "purged")
    if isinstance(purged, dict):
        info["purged"] = {"at": purged.get("at"), "by": purged.get("by")}
    return info


def impact(index, record_id: str) -> dict[str, int]:
    """How many live records of each kind sit under ``record_id`` (it excluded): what
    deleting it hides."""
    counts = dict.fromkeys(IMPACT_KINDS, 0)
    stack = [record_id]
    while stack:
        parent = stack.pop()
        for child in index.children(parent):
            if child.kind == "annotation":
                continue
            if child.kind in counts:
                counts[child.kind] += 1
            stack.append(child.id)
    return counts


def _has_publish_versions(index, work_id: str) -> bool:
    from tik_manager5.engine.publishing import publish_id_for

    publish = index.find(publish_id_for(work_id))
    return publish is not None and bool(index.publish_versions(publish.id, include_deleted=True))


def delete_action(index, principal_id, target) -> str | None:
    """The action deleting (or restoring) ``target`` needs, or None for the field's own
    (``annotate.deleted``: configure, as for the structure).

    The author deletes their own work, or work version, while nothing was published from
    it (``write_work_versions``); a publish version, published work and other people's
    work need ``publish`` (a lead)."""
    if target.kind == "work_version":
        published = bool(index.publish_versions_of_work_version(target.id))
        mine = is_me(principal_id, target.body.get("author"))
        return "delete_own" if mine and not published else "delete_any"
    if target.kind == "work":
        mine = is_me(principal_id, target.created_by)
        return (
            "delete_own" if mine and not _has_publish_versions(index, target.id) else "delete_any"
        )
    if target.kind in ("publish", "publish_version"):
        return "delete_any"
    return None
