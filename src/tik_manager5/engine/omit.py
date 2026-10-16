"""Omitting tasks, works and publishes (TM5-147).

TM4 had a soft hide beside delete: an omitted item was struck through or hidden, and could
be revived. Its revive also undeleted, and nothing said who omitted it or why. In TM5 omit
is a ``status`` annotation (``"omitted"``, or null when revived), separate from
``deleted``, so it is attributed, keeps its history, and reports a concurrent change as a
conflict. The reason is a note written with it ("Omitted: ..."). A project can make
omitted items closed (``publish.omitted_closes``): the engine then refuses new works, work
versions and publishes there with a sentence, not just a mark in the hub.
"""

from __future__ import annotations

from typing import Any

from tik_manager5.engine.errors import Omitted

__all__ = ["OMITTED", "OMIT_KINDS", "REASON_PREFIX", "omitted_info", "check_open"]

OMITTED = "omitted"
OMIT_KINDS = ("task", "work", "publish")
REASON_PREFIX = "Omitted: "

#: What each refused action was trying to do, for the sentence.
_DOING = {
    "create_work": "add works",
    "new_work_version": "save new work versions",
    "save": "save",
    "publish": "publish",
}


def omitted_info(index, record_id: str) -> dict[str, Any] | None:
    """``{by, at, reason}`` when ``record_id`` is omitted now, else None."""
    current = index.current(record_id, "status")
    if current is None or current.body.get("value") != OMITTED:
        return None
    reason = ""
    after = [
        note
        for note in index.notes(record_id)
        if note.created_by == current.created_by and note.id > current.id
    ]
    for note in sorted(after, key=lambda r: r.id):
        text = note.body.get("value")
        if isinstance(text, str) and text.startswith(REASON_PREFIX):
            reason = text[len(REASON_PREFIX) :]
        break
    return {"by": current.created_by, "at": current.created_at, "reason": reason}


def describe(index, record_id: str, info: dict[str, Any]) -> str:
    record = index.find(record_id)
    kind = record.kind if record is not None else "item"
    when = str(info.get("at") or "")[:10]
    said = f" ({info['reason']})" if info.get("reason") else ""
    return f"The {kind} {index.label(record_id)} was omitted by {info['by']} on {when}{said}"


def check_open(ctx, action: str, target_id: str | None) -> None:
    """Raise ``Omitted`` when ``action`` would add to an omitted task, work or publish and
    the project closes omitted items."""
    if action not in _DOING or not target_id:
        return
    index = ctx.index
    if index.find(target_id) is None:
        return
    chain = index.lineage(target_id)
    candidates = list(chain)
    if action == "publish":
        from tik_manager5.engine.publishing import publish_id_for

        works = [i for i in chain if (index.find(i) or _NONE).kind == "work"]
        candidates += [publish_id_for(w) for w in works]
    omitted = [
        (i, info)
        for i in candidates
        if index.find(i) is not None and (info := omitted_info(index, i)) is not None
    ]
    if not omitted or not ctx.shared_setting("publish", "omitted_closes"):
        return
    record_id, info = omitted[0]
    raise Omitted(f"{describe(index, record_id, info)}: revive it to {_DOING[action]}.", record_id)


class _NoRecord:
    kind = ""


_NONE = _NoRecord()
