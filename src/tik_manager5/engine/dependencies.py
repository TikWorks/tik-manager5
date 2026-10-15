"""The dependency tree (TM5-30): what a work or publish used, and who uses it.

Upstream follows ``inputs``: the publish versions a work version or publish version
consumed, then theirs, and so on. Each one says whether it is still its publish's live
publish version.

Downstream answers the question a lead asks before changing an asset: which works use
this publish, and which of them are on an older publish version. It starts from the
whole publish (every one of its publish versions), groups the consumers by the work they
belong to, and keeps each work's newest consumer: an animation work that used model v001
in work version v003 and v002 in v007 reads as "uses v002". It then goes on from that
work's own publish, so a model change can be followed through the rig to every shot.

Work versions brought in unprotected (Import or Reference of a work version, TM5-166)
show as ``unsafe`` inputs, behind when their work has a newer work version.

Better than TM4: TM4 kept no record of what a scene used, so it had nothing to show.
Here inputs are recorded on every work version and publish version (input stamps), so
the tree costs index lookups only, and no file is read. Cycles and works reached twice
are marked, not expanded again; records the user cannot read are left out and counted.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from tik_manager5.core.errors import PermissionDenied
from tik_manager5.core.records import Record
from tik_manager5.engine.errors import WrongKind

if TYPE_CHECKING:
    from tik_manager5.engine import Engine

__all__ = ["DIRECTIONS", "MAX_DEPTH", "dependency_tree"]

DIRECTIONS = ("up", "down")
MAX_DEPTH = 20


class _Walk:
    def __init__(self, engine: Engine, depth: int):
        self.engine = engine
        self.index = engine.index
        self.depth = depth
        self.hidden = 0
        self.out_of_date = 0
        self._live: dict[str, Record | None] = {}

    # -- small lookups -----------------------------------------------------------------

    def readable(self, record_id: str) -> bool:
        try:
            self.engine.authorize("read", record_id)
        except PermissionDenied:
            self.hidden += 1
            return False
        return True

    def live(self, publish_id: str) -> Record | None:
        if publish_id not in self._live:
            self._live[publish_id] = self.engine.resolve(publish_id)
        return self._live[publish_id]

    def work_of(self, record: Record) -> Record | None:
        for ancestor in [record, *self.index.ancestors(record.id)]:
            if ancestor.kind == "work":
                return ancestor
        return None

    def place(self, work: Record | None) -> dict[str, Any]:
        """Where a work sits: its name, category and the path of tasks above it."""
        if work is None:
            return {
                "work_id": None,
                "work_name": "",
                "category": "",
                "category_id": None,
                "path": "",
            }
        above = [r for r in self.index.ancestors(work.id) if r.kind != "project"]
        category = next((r for r in above if r.kind == "category"), None)
        names = [self.index.label(r.id) for r in reversed(above) if r.kind != "category"]
        return {
            "work_id": work.id,
            "work_name": self.index.label(work.id),
            "category": self.index.label(category.id) if category is not None else "",
            "category_id": category.id if category is not None else None,
            "path": " / ".join(names),
        }

    @staticmethod
    def number(record: Record | None) -> int | None:
        return None if record is None else int(record.body.get("number", 0))

    # -- upstream ----------------------------------------------------------------------

    def up(self, record: Record, depth: int, seen: frozenset[str]) -> list[dict[str, Any]]:
        out = []
        for input_id in record.body.get("inputs") or ():
            found = self.index.find(str(input_id))
            if found is not None and found.kind == "work_version":
                if self.readable(found.id):
                    out.append(self.unsafe(found))
                continue
            if found is None or found.kind != "publish_version":
                out.append(
                    {
                        "id": str(input_id),
                        "kind": "unknown",
                        "known": False,
                        **self.place(None),
                        "children": [],
                    }
                )
                continue
            if not self.readable(found.id):
                continue
            live = self.live(found.parent_id or "")
            stale = live is not None and live.id != found.id
            self.out_of_date += stale
            node = {
                "id": found.id,
                "kind": "publish_version",
                "known": True,
                "number": self.number(found),
                "publish_id": found.parent_id,
                "live_id": live.id if live is not None else None,
                "live_number": self.number(live),
                "out_of_date": stale,
                "deleted": self.index.is_deleted(found.id),
                **self.place(self.work_of(found)),
                "repeated": found.id in seen,
                "children": [],
            }
            if not node["repeated"] and depth < self.depth:
                node["children"] = self.up(found, depth + 1, seen | {found.id})
            out.append(node)
        return out

    def unsafe(self, record: Record) -> dict[str, Any]:
        """A work version brought in unprotected (TM5-166): behind when its work moved on."""
        latest = self.index.latest_work_version(record.parent_id or "")
        stale = latest is not None and latest.id != record.id
        self.out_of_date += stale
        return {
            "id": record.id,
            "kind": "work_version",
            "known": True,
            "unsafe": True,
            "number": self.number(record),
            "live_id": latest.id if latest is not None else None,
            "live_number": self.number(latest),
            "out_of_date": stale,
            "deleted": self.index.is_deleted(record.id),
            **self.place(self.work_of(record)),
            "repeated": False,
            "children": [],
        }

    # -- downstream --------------------------------------------------------------------

    def down(
        self, work: Record, publish: Record | None, depth: int, seen: frozenset[str]
    ) -> list[dict[str, Any]]:
        live = self.live(publish.id) if publish is not None else None
        sources = (
            list(self.index.publish_versions(publish.id, include_deleted=True)) if publish else []
        )
        # Its work versions too: brought in unprotected, they are inputs as well (TM5-166).
        sources += self.index.work_versions(work.id, include_deleted=True)
        newest_work_version = self.index.latest_work_version(work.id)
        newest: dict[str, dict[str, tuple[Record, Record]]] = {}
        for used in sources:
            for consumer in self.index.consumers_of(used.id):
                consumer_work = self.work_of(consumer)
                if consumer_work is None or consumer_work.id == work.id:
                    continue
                if not self.readable(consumer.id):
                    continue
                slot = newest.setdefault(consumer_work.id, {})
                held = slot.get(consumer.kind)
                if held is None or self.number(consumer) > self.number(held[0]):
                    slot[consumer.kind] = (consumer, used)
        out = []
        for work_id, slot in newest.items():
            node = {
                "id": work_id,
                "kind": "work",
                **self.place(self.index.get(work_id)),
                "live_number": self.number(live),
                "unsafe": False,
                "repeated": work_id in seen,
                "children": [],
            }
            stale = False
            for kind in ("work_version", "publish_version"):
                if kind not in slot:
                    node[kind] = None
                    continue
                consumer, used = slot[kind]
                if used.kind == "work_version":
                    node["unsafe"] = True
                    current = newest_work_version
                else:
                    current = live
                behind = current is not None and current.id != used.id
                stale = stale or behind
                node[kind] = {
                    "id": consumer.id,
                    "number": self.number(consumer),
                    "uses_id": used.id,
                    "uses_kind": used.kind,
                    "uses_number": self.number(used),
                    "out_of_date": behind,
                }
            versions = self.index.work_versions(work_id)
            latest = versions[-1] if versions else None
            # The work's newest work version still lists it (or only an older one did).
            node["current"] = bool(
                latest is not None
                and node["work_version"] is not None
                and node["work_version"]["id"] == latest.id
            )
            node["latest_work_version_number"] = self.number(latest)
            node["out_of_date"] = stale
            self.out_of_date += stale
            if not node["repeated"] and depth < self.depth:
                own = self.engine.publishing.publish_of(work_id)
                node["children"] = self.down(
                    self.index.get(work_id), own, depth + 1, seen | {work_id}
                )
            out.append(node)
        out.sort(key=lambda n: (n["path"], n["work_name"]))
        return out


def dependency_tree(
    engine: Engine, record_id: str, direction: str = "up", depth: int = 6
) -> dict[str, Any]:
    """The tree of ``record_id`` (a work version or publish version for ``up``; a work,
    publish, work version or publish version for ``down``, which then means the whole
    publish of that work).

    Returns ``{root, hidden, out_of_date}``: ``root`` is a node with ``children``;
    ``hidden`` counts records left out because the user cannot read them;
    ``out_of_date`` counts nodes that are behind their publish's live publish version.
    """
    if direction not in DIRECTIONS:
        raise ValueError(f"direction must be one of {DIRECTIONS}")
    depth = max(1, min(int(depth), MAX_DEPTH))
    engine.authorize("read", record_id)
    engine.index.refresh()
    record = engine.ctx.get(record_id)
    walk = _Walk(engine, depth)
    if direction == "up":
        if record.kind not in ("work_version", "publish_version"):
            raise WrongKind(f"{record.kind} records have no inputs")
        root = {
            "id": record.id,
            "kind": record.kind,
            "number": walk.number(record),
            **walk.place(walk.work_of(record)),
            "children": walk.up(record, 1, frozenset({record.id})),
        }
    else:
        work = walk.work_of(record)
        if work is None:
            raise WrongKind(f"{record.kind} records have no publish")
        publish = engine.publishing.publish_of(work.id)
        live = walk.live(publish.id) if publish is not None else None
        root = {
            "id": publish.id if publish is not None else None,
            "kind": "publish",
            **walk.place(work),
            "live_id": live.id if live is not None else None,
            "live_number": walk.number(live),
            "children": walk.down(work, publish, 1, frozenset({work.id})),
        }
    return {"root": root, "hidden": walk.hidden, "out_of_date": walk.out_of_date}
