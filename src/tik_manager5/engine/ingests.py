"""Dependency tracking for everything ingested through Tik Manager (TM5-175).

Arda's rule: whatever comes into a work through Tik Manager must be reachable, in any
DCC or none. A DCC's input stamps are lost when nodes are merged, flattened or renamed,
some applications cannot stamp at all, and many ingests happen with no DCC (a file
copied in as a work, Work from Publish, a pipeline script). So the engine records every
ingest itself, at the moment it happens, and the stamps and file paths a DCC reports
become extra evidence instead of the only source.

**The ingest record.** An ingest into the open scene is an ``input.<record id>``
annotation on the work version that is open (the scene the ingest went into):
``{state: "in", route, mode?, role?}``. Taking it out through Scene Inventory > Remove
writes ``{state: "removed", ...}`` on the same field. Annotations are write-once records,
so the store contract is unchanged, and "latest change wins" (decided by each writer's
event sequence, never by wall clocks) makes the newest ingest or removal of one input the
one that counts. An ingest into a scene that is not a work version yet (untitled, or a
file from outside) is held by the DCC session and recorded on the work version that
scene becomes (``ingested`` of ``new_work_version``).

**At save** a new work version's ``inputs`` combine, in this order:

1. ``carried``: what the work version it derives from stands for (its ``inputs`` minus
   the removals recorded on it); for Work from Publish, the publish version's inputs;
2. ``ingest``: ingests recorded on that work version since it was saved, ingests the
   session held for an unsaved scene, and the publish version Work from Publish opened;
3. ``stamp`` and ``path``: what the DCC reports, as before.

``input_sources`` says, per input, which of these named it. A DCC that stamps
(``handler.stamps_inputs``) marks the work version ``stamps: true``; an input it carried
or recorded but did not find stamped (nor by path) is then *not found in scene*: it is
kept, never dropped silently, and shown so in the details and the Scene Inventory, where
Remove is the way to drop it.

A publish version takes its work version's inputs as they stand at publish (the
recorded ones, plus ingests recorded on it after its save, minus removals), and anything
its extractors read through Tik Manager (an element's ``meta["inputs"]``).

Out of scope, stated once: files a person brings into a scene outside Tik Manager (a
texture dragged in, a reference made by hand to a file that is no publish element) are
their responsibility. A path that is a publish version's element is still found by
``inputs_from_paths``.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

from tik_manager5.core.annotations import INPUT_FIELD_PREFIX, INPUT_STATES, input_field, input_of
from tik_manager5.core.records import Record
from tik_manager5.engine.auth import Principal
from tik_manager5.engine.context import EngineContext
from tik_manager5.engine.errors import WrongKind

__all__ = [
    "INPUT_KINDS",
    "SOURCES",
    "Ingests",
    "add_source",
    "ingest_states",
    "in_scene",
    "recorded_sources",
    "save_inputs",
    "tracked_inputs",
]

#: What can be an input: a publish version, or a work version brought in unprotected.
INPUT_KINDS = ("publish_version", "work_version")

#: Where an input of a version came from (``input_sources``), in the order they are added.
SOURCES = (
    "carried",  # the work version it derives from had it
    "ingest",  # brought in through Tik Manager (recorded by the engine)
    "stamp",  # the DCC's input stamp in the scene
    "path",  # a file the scene reads is that publish version's element
    "work_version",  # a publish version: its work version had it
    "extractor",  # a publish version: an extractor read it through Tik Manager
    "given",  # a publish version: the caller named it (an external seat, a script)
    "recorded",  # saved before TM5-175, which did not say
)


def add_source(sources: dict[str, list[str]], input_id: Any, source: str) -> None:
    if source not in SOURCES:
        raise ValueError(f"source must be one of {', '.join(SOURCES)}")
    if not isinstance(input_id, str) or not input_id:
        return
    found = sources.setdefault(input_id, [])
    if source not in found:
        found.append(source)


def recorded_sources(record: Record) -> dict[str, list[str]]:
    """``{input id: sources}`` as the record was written: its ``inputs`` in order, with
    their ``input_sources`` (``["recorded"]`` for a record saved before TM5-175)."""
    raw = record.body.get("input_sources")
    raw = raw if isinstance(raw, Mapping) else {}
    out: dict[str, list[str]] = {}
    for input_id in record.body.get("inputs") or ():
        if not isinstance(input_id, str) or not input_id:
            continue
        given = raw.get(input_id)
        out[input_id] = [str(s) for s in given] if isinstance(given, list) and given else []
        if not out[input_id]:
            out[input_id] = ["recorded"]
    return out


def ingest_states(index: Any, work_version_id: str) -> dict[str, dict[str, Any]]:
    """``{input id: value}`` of the ``input.<id>`` annotations on a work version: each
    input's latest ingest or removal. Index lookups only."""
    out: dict[str, dict[str, Any]] = {}
    for field in index.annotated_fields(work_version_id, INPUT_FIELD_PREFIX):
        input_id = input_of(field)
        value = index.value(work_version_id, field)
        if input_id and isinstance(value, Mapping) and value.get("state") in INPUT_STATES:
            out[input_id] = dict(value)
    return out


def tracked_inputs(index: Any, record: Record) -> dict[str, list[str]]:
    """What a work version or publish version stands for now: ``{input id: sources}``.

    A publish version's are its recorded ones. A work version's are its recorded ones,
    plus the ingests recorded on it since its save (source ``ingest``), minus the inputs
    removed from it through Scene Inventory."""
    sources = recorded_sources(record)
    if record.kind != "work_version":
        return sources
    for input_id, value in ingest_states(index, record.id).items():
        if value["state"] == "removed":
            sources.pop(input_id, None)
        else:
            add_source(sources, input_id, "ingest")
    return sources


def in_scene(record: Record, input_id: str) -> bool | None:
    """Whether the scene had ``input_id`` when the work version was saved: None when the
    DCC does not stamp (nothing to say), else whether a stamp or a path showed it. An
    input that was carried or recorded but not found is kept and marked, never dropped."""
    if record.kind != "work_version" or not record.body.get("stamps"):
        return None
    recorded = recorded_sources(record).get(input_id)
    if recorded is None:
        return None  # ingested after the save: the scene has not been saved with it yet
    return bool({"stamp", "path"} & set(recorded))


def save_inputs(
    index: Any,
    *,
    carried_from: Record | None = None,
    source: Record | None = None,
    ingested: Iterable[str] = (),
    stamps: Iterable[str] = (),
    paths: Iterable[str] = (),
) -> dict[str, list[str]]:
    """The inputs of a new work version (module docstring, "At save"): ``carried_from``
    is the work version it derives from, ``source`` the publish version Work from Publish
    opened, ``ingested`` what the session brought into an unsaved scene, ``stamps`` and
    ``paths`` what the DCC reports."""
    out: dict[str, list[str]] = {}
    if source is not None:
        add_source(out, source.id, "ingest")
        for input_id in tracked_inputs(index, source):
            add_source(out, input_id, "carried")
    elif carried_from is not None:
        states = ingest_states(index, carried_from.id)
        for input_id in recorded_sources(carried_from):
            if states.get(input_id, {}).get("state") != "removed":
                add_source(out, input_id, "carried")
        for input_id, value in states.items():
            if value["state"] == "in":
                add_source(out, input_id, "ingest")
    for input_id in ingested:
        add_source(out, input_id, "ingest")
    for input_id in stamps:
        add_source(out, input_id, "stamp")
    for input_id in paths:
        add_source(out, input_id, "path")
    return out


class Ingests:
    """The one engine entry point that records an ingest into a work version, or its
    removal (``Engine.record_ingest`` and ``Engine.record_removal`` call it)."""

    def __init__(self, ctx: EngineContext, projects: Any):
        self.ctx = ctx
        self.projects = projects

    def record(
        self,
        principal: Principal,
        into_id: str,
        input_id: str,
        *,
        route: str,
        mode: str = "",
        role: str = "",
        removed: bool = False,
    ) -> Record | None:
        """Write ``input.<input_id>`` on the work version ``into_id``. Returns the
        annotation, or None when nothing changes (already recorded so, or removing an
        input the work version does not have)."""
        self.ctx.index.refresh()
        into = self.ctx.get(into_id, "work_version")
        found = self.ctx.index.find(input_id)
        if found is None or found.kind not in INPUT_KINDS:
            raise WrongKind(f"{input_id} is not a publish version or work version of this project")
        if found.id == into.id:
            raise ValueError("a work version cannot be its own input")
        if not removed:
            self.ctx.authorize(principal, "read", found.id)
        field = input_field(found.id)
        state = "removed" if removed else "in"
        value = {"state": state, "route": route}
        if mode:
            value["mode"] = mode
        if role:
            value["role"] = role
        current = self.ctx.index.value(into.id, field)
        if isinstance(current, Mapping) and current.get("state") == state:
            return None  # brought in again the same way (or removed twice): nothing new
        if removed and found.id not in tracked_inputs(self.ctx.index, into):
            return None
        return self.projects.annotate(principal, into.id, field, value, reserved=True)
