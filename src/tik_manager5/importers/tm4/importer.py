"""TM4 -> TM5 importer: plan (dry run) and apply through the StorePort.

TM4's hierarchy maps one to one: subprojects, tasks, categories, works, work
versions, publishes (one per work that has publish versions) and publish
versions each become a record of the same kind.

Every TM5 record the importer writes carries ``meta.tm4`` with the TM4 numeric
``id`` (when TM4 had one), the source JSON ``path`` and an import ``key``. The key
is what makes re-imports idempotent: records whose key is already in the store
are skipped and their existing ids are reused as parents, so a studio can keep
using TM4 for a while and import again to bring over only what is new.

Import keys (paths relative to the TM4 project root, POSIX):

===============  ============================================================
project          ``project``
subproject       ``subproject:<subproject path>``
task             ``task:<subproject path>/<task name>``
category         ``category:<subproject path>/<task name>/<category>``
work             ``work:<.twork path>``
work_version     ``work_version:<.twork path>#<index in TM4 versions>``
publish          ``publish:<.twork path>``
publish_version  ``publish_version:<.tpub path>``
principal        ``principal:<user name>``
annotation       ``annotation:<field>=<value>:<target key>``
===============  ============================================================

TM4's metadata (``fps``, ``resolution``, ``mode``... set on the project root and the
subprojects in ``project_structure.json``, and a task's ``metadata_overrides``) becomes
one ``metadata.<key>`` annotation per key on the same record, so it is inherited the
same way (``tik_manager5.engine.metadata``).

A publish gets the id the engine would give it (``publish_id_for(work id)``), so an
import and a TM5 publish of the same work never make two publishes.
"""

from __future__ import annotations

import hashlib
import os
import socket
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from tik_manager5.core import metadata as md
from tik_manager5.core.errors import ClaimCollision, PointerConflict, RecordExists, RecordNotFound
from tik_manager5.core.ids import new_id
from tik_manager5.core.records import Record
from tik_manager5.engine.publishing import live_pointer, promoted_pointer, publish_id_for
from tik_manager5.engine.work_versions import latest_pointer
from tik_manager5.importers.tm4.checks import run_checks
from tik_manager5.importers.tm4.reader import (
    PublishVersion,
    TM4Project,
    Work,
    WorkVersion,
    read_project,
)
from tik_manager5.importers.tm4.report import Code, ImportResult, PlanReport, Problem, Severity
from tik_manager5.store.port import StorePort

__all__ = ["TM4Importer"]

Ids = dict[str, str]

#: Keys TM4 keeps beside the metadata on a subproject that are not metadata: deletion is
#: a ``deleted`` annotation of its own.
_NOT_METADATA = frozenset({"deleted"})


@dataclass
class _Op:
    """One TM5 record the import would write."""

    key: str
    kind: str
    parent_key: str | None
    body: Callable[[Ids], dict[str, Any]]
    tm4: dict[str, Any]
    created_by: str | None = None  # None: the importing principal
    host: str | None = None
    claim: tuple[str, int] | None = None  # (stream owner key, number)
    #: Only write when this returns True for the set of already-imported keys.
    condition: Callable[[set[str]], bool] | None = None


def _sha256(path: Path) -> tuple[str, int]:
    digest = hashlib.sha256()
    size = 0
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            digest.update(chunk)
            size += len(chunk)
    return digest.hexdigest(), size


def _dir_size(path: Path) -> int:
    return sum(f.stat().st_size for f in path.rglob("*") if f.is_file())


def _token(key: str) -> str:
    """Deterministic claim owner token, so a crashed import can replay its own claims."""
    return "tm4-import-" + hashlib.sha1(key.encode("utf-8")).hexdigest()[:20]


def _existing_index(store: StorePort) -> dict[str, Record]:
    index: dict[str, Record] = {}
    for record in store.iter_records():
        key = (record.meta.get("tm4") or {}).get("key")
        if isinstance(key, str):
            index.setdefault(key, record)
    return index


class TM4Importer:
    """Import one TM4 project.

    ``database`` is TM4's ``tikDatabase`` folder when it is not
    ``<project>/tikDatabase``. ``commons`` is the TM4 commons folder holding
    ``users.json``, ``structures.json`` and ``metadata.json``. As a convenience, a
    ``database`` folder that holds ``users.json`` and no ``project_structure.json``
    is taken to be the commons folder.
    """

    def __init__(
        self,
        tm4_project_path: str | os.PathLike[str],
        tm4_database_path: str | os.PathLike[str] | None = None,
        *,
        commons: str | os.PathLike[str] | None = None,
    ):
        self.root = Path(tm4_project_path)
        database = Path(tm4_database_path) if tm4_database_path else None
        if (
            database is not None
            and commons is None
            and (database / "users.json").is_file()
            and not (database / "project_structure.json").is_file()
        ):
            commons, database = database, None
        self.database = database
        self.commons = Path(commons) if commons else None
        self._model: TM4Project | None = None
        self._ops: list[_Op] | None = None
        self._problems: list[Problem] = []

    # ------------------------------------------------------------------ reading
    @property
    def model(self) -> TM4Project:
        if self._model is None:
            self._model = read_project(self.root, self.database, self.commons)
            run_checks(self._model)
        return self._model

    def _build(self) -> list[_Op]:
        if self._ops is None:
            self._problems = []
            self._ops = _Builder(self.model, self._problems).build()
        return self._ops

    @property
    def problems(self) -> list[Problem]:
        self._build()
        return self.model.problems + self._problems

    # ------------------------------------------------------------------ plan
    def plan(self, store: StorePort | None = None) -> PlanReport:
        """Report what ``apply`` would do. Writes nothing, to the store or to disk.

        With ``store``, records already imported into it are left out of ``counts``.
        """
        ops = self._build()
        existing = set(_existing_index(store)) if store is not None else set()
        counts: Counter[str] = Counter()
        skipped = 0
        for op in ops:
            if op.key in existing:
                skipped += 1
                continue
            if op.condition is not None and not op.condition(existing):
                continue
            counts[op.kind] += 1
        return PlanReport(
            counts=dict(counts),
            tm4_counts=self.model.tm4_counts(),
            problems=list(self.problems),
            skipped_existing=skipped,
        )

    # ------------------------------------------------------------------ apply
    def apply(
        self,
        store: StorePort,
        principal_name: str,
        progress: Callable[[int, int], None] | None = None,
    ) -> ImportResult:
        """Write the TM5 records, claims, pointers and ``record.created`` events.

        Returns the id map (TM4 import key -> TM5 id) as an ``ImportResult``.
        ``progress(done, total)`` is called after each planned record (written or skipped).
        """
        ops = self._build()
        total = len(ops)
        result = ImportResult()
        result.problems.extend(self.problems)
        index = _existing_index(store)
        existing_keys = set(index)
        host = socket.gethostname()
        claims_cache: dict[str, dict[int, Any]] = {}

        def claims_of(stream: str) -> dict[int, Any]:
            if stream not in claims_cache:
                claims_cache[stream] = {c.number: c for c in store.list_claims(stream)}
            return claims_cache[stream]

        for done, op in enumerate(ops):
            if progress is not None and done:
                progress(done, total)
            if op.key in index:
                record = index[op.key]
                result.id_map[op.key] = record.id
                result.skipped[op.kind] += 1
                if op.claim is not None:
                    self._ensure_claim(store, op, record.id, result, claims_of)
                continue
            if op.condition is not None and not op.condition(existing_keys):
                continue
            parent_id = None
            if op.parent_key is not None:
                parent_id = result.id_map.get(op.parent_key)
                if parent_id is None:
                    result.skipped[op.kind] += 1
                    continue  # the parent was not imported; already reported
            record_id = publish_id_for(parent_id) if op.kind == "publish" else new_id()
            stream_id = None
            if op.claim is not None:
                stream_id = result.id_map[op.claim[0]]
                try:
                    store.claim(
                        stream_id,
                        op.claim[1],
                        _token(op.key),
                        {"user": op.created_by or principal_name, "host": host, "pid": os.getpid()},
                    )
                except ClaimCollision as exc:
                    result.problems.append(
                        Problem(
                            Code.CLAIM_COLLISION,
                            Severity.ERROR,
                            f"v{op.claim[1]:03d} is already taken in TM5 by "
                            f"{exc.owner.get('user') or 'someone else'}; not imported",
                            op.tm4.get("path"),
                        )
                    )
                    result.skipped[op.kind] += 1
                    continue
            body = op.body(result.id_map)
            record = Record.new(
                op.kind,
                parent_id,
                op.created_by or principal_name,
                body,
                {"tm4": {k: v for k, v in op.tm4.items() if v is not None} | {"key": op.key}},
                id=record_id,
                host=op.host or host,
            )
            try:
                store.put_record(record)
            except RecordExists:
                if op.kind != "publish":
                    raise
                # TM5 published this work already: its publish is the one to use.
                result.id_map[op.key] = record_id
                result.skipped[op.kind] += 1
                continue
            if op.claim is not None and stream_id is not None:
                store.promote_claim(stream_id, op.claim[1], _token(op.key), record_id)
            store.append_event(
                "record.created", record_id, {"kind": op.kind, "parent_id": parent_id}
            )
            result.id_map[op.key] = record_id
            result.created[op.kind] += 1
            existing_keys.add(op.key)
            index[op.key] = record
        self._set_pointers(store, result)
        if progress is not None:
            progress(total, total)
        return result

    def _ensure_claim(self, store, op: _Op, record_id: str, result, claims_of) -> None:
        """A record from an earlier, maybe interrupted, import: make sure its claim is recorded."""
        stream = result.id_map.get(op.claim[0])
        if stream is None:
            return
        number, token = op.claim[1], _token(op.key)
        claim = claims_of(stream).get(number)
        if claim is not None and (claim.owner_token != token or claim.record_id == record_id):
            return  # recorded already, or someone else's number
        if claim is None:
            try:
                store.claim(stream, number, token, {"user": op.created_by or "tm4-import"})
            except ClaimCollision:
                return
        claims_of(stream)[number] = store.promote_claim(stream, number, token, record_id)

    # ------------------------------------------------------------------ pointers
    def _set_pointers(self, store: StorePort, result: ImportResult) -> None:
        m = self.model
        by_work: dict[str, list[PublishVersion]] = {}
        for pv in m.publish_versions.values():
            if pv.key in result.id_map:
                by_work.setdefault(pv.work_key, []).append(pv)
        for work in m.works.values():
            work_id = result.id_map.get(work.key)
            if work_id is None:
                continue
            candidates = [v for v in work.work_versions if v.key in result.id_map]
            live = [v for v in candidates if not v.deleted] or candidates
            if live:
                best = max(live, key=lambda v: v.number)
                self._swap_up(store, latest_pointer(work_id), result.id_map[best.key], result, True)

            publish_id = result.id_map.get(f"publish:{work.source}")
            if publish_id is None:
                continue
            # A publish version only in a TM4 local cache is never live or promoted here.
            active = [
                pv for pv in by_work.get(work.key, []) if not pv.deleted and not pv.local_only
            ]
            flagged = [pv for pv in active if pv.live]
            choice = flagged[-1] if flagged else max(active, key=lambda pv: pv.number, default=None)
            if choice is not None:
                name = live_pointer(publish_id)
                self._swap_up(store, name, result.id_map[choice.key], result, False)
            promoted = [pv for pv in active if pv.promoted]
            if promoted:
                name = promoted_pointer(publish_id)
                self._swap_up(store, name, result.id_map[promoted[-1].key], result, False)

    @staticmethod
    def _swap_up(
        store: StorePort, name: str, value: str, result: ImportResult, by_number: bool
    ) -> None:
        """Point ``name`` at ``value`` unless TM5 already points somewhere it should keep.

        ``latest`` never moves to a lower number (TM5 may have saved newer work versions).
        ``live`` and ``promoted`` follow TM4 only while they still point at an imported
        publish version.
        """
        for _ in range(3):
            current = store.read_pointer(name)
            if current is not None:
                if current.value == value:
                    result.pointers[name] = value
                    return
                try:
                    held = store.get_record(current.value)
                    new = store.get_record(value)
                except RecordNotFound:
                    held = new = None
                if held is not None and new is not None:
                    if by_number and held.body.get("number", 0) >= new.body.get("number", 0):
                        result.pointers[name] = current.value
                        return
                    if not by_number and "tm4" not in held.meta:
                        result.pointers[name] = current.value
                        return
            try:
                store.swap_pointer(name, value, current.revision if current else None)
                result.pointers[name] = value
                return
            except PointerConflict:
                continue


class _Builder:
    """Turns the TM4 model into an ordered list of record operations."""

    def __init__(self, model: TM4Project, problems: list[Problem]):
        self.m = model
        self.problems = problems
        self.ops: list[_Op] = []
        self.definitions = md.definitions_from_tm4({"tm4": model.settings})

    def build(self) -> list[_Op]:
        m = self.m
        if m.tm4_id is None and not m.structure_source:
            return []
        self.project()
        for user in m.users.values():
            self.op(
                user.key,
                "principal",
                m.key,
                {"name": user.name, "principal_type": "user", "email": user.email},
                {
                    "id": None,
                    "path": user.source,
                    "initials": user.initials,
                    "permission_level": user.permission_level,
                },
            )
        self.subprojects()
        self.tasks()
        for work in m.works.values():
            self.work(work)
        return self.ops

    # -- helpers
    def op(self, key, kind, parent_key, body, tm4, **kw) -> _Op:
        body_fn = body if callable(body) else (lambda ids, b=body: b)
        op = _Op(key, kind, parent_key, body_fn, tm4, **kw)
        self.ops.append(op)
        return op

    def annotate(self, target_key: str, fld: str, value: Any, source: str | None) -> None:
        key = f"annotation:{fld}={str(value).lower()}:{target_key}"
        self.op(key, "annotation", target_key, {"field": fld, "value": value}, {"path": source})

    def metadata(self, target_key: str, values: dict[str, Any], source: str | None) -> None:
        """One ``metadata.<key>`` annotation per TM4 metadata value set on the target."""
        for key, value in values.items():
            if key in _NOT_METADATA or value is None:
                continue
            try:
                value = md.check_value(key, value, self.definitions)
            except md.InvalidMetadata as exc:
                self.problems.append(
                    Problem(Code.INVALID_METADATA, Severity.WARNING, f"not imported: {exc}", source)
                )
                continue
            self.annotate(target_key, md.field_for(key), value, source)

    def deletion(self, target_key: str, deleted: bool, source: str | None) -> None:
        if deleted:
            self.annotate(target_key, "deleted", True, source)
            return
        # Revive only what an earlier import marked deleted.
        was = f"annotation:deleted=true:{target_key}"
        revived = f"annotation:deleted=false:{target_key}"
        key = revived
        self.op(
            key,
            "annotation",
            target_key,
            {"field": "deleted", "value": False},
            {"path": source},
            condition=lambda existing: was in existing and revived not in existing,
        )

    # -- kinds
    def project(self) -> None:
        m = self.m
        self.op(
            m.key,
            "project",
            None,
            {"name": m.name, "settings": {"tm4": m.settings}},
            {"id": m.tm4_id, "path": m.structure_source},
        )
        self.metadata(m.key, m.root_overrides, m.structure_source)

    def subprojects(self) -> None:
        for sub in self.m.subs.values():  # breadth-first: parents come first
            self.op(
                sub.key,
                "subproject",
                sub.parent_key or self.m.key,
                {"name": sub.name, "subproject_type": sub.subproject_type},
                {"id": sub.tm4_id, "path": sub.source, "subproject": sub.path},
            )
            self.deletion(sub.key, sub.deleted, sub.source)
            self.metadata(sub.key, sub.overrides, sub.source)

    def tasks(self) -> None:
        for task in self.m.tasks.values():
            self.op(
                task.key,
                "task",
                task.sub_key or self.m.key,
                {"name": task.name},
                {"id": task.tm4_id, "path": task.source},
                created_by=task.creator,
            )
            self.deletion(task.key, task.deleted, task.source)
            if task.state == "omitted":
                self.annotate(task.key, "status", "omitted", task.source)
            if task.nice_name != task.name:
                self.annotate(task.key, "label", task.nice_name, task.source)
            self.metadata(task.key, task.metadata_overrides, task.source)
        for category in self.m.categories.values():
            task = self.m.tasks[category.task_key]
            self.op(
                category.key,
                "category",
                task.key,
                {"name": category.name},
                {"id": None, "path": task.source, "category": category.name},
                created_by=task.creator,
            )
            # A category with works that the task no longer lists was removed in TM4.
            self.deletion(category.key, not category.listed, task.source)

    def work(self, work: Work) -> None:
        self.op(
            work.key,
            "work",
            work.category_key,
            {"name": work.name, "dcc": work.dcc},
            {"id": work.tm4_id, "path": work.source, "dcc_version": work.dcc_version},
            created_by=work.creator,
        )
        for v in sorted(work.work_versions, key=lambda v: v.number):
            self.work_version(work, v)
        all_deleted = bool(work.work_versions) and all(v.deleted for v in work.work_versions)
        self.deletion(work.key, all_deleted, work.source)
        if work.state == "omitted":
            self.annotate(work.key, "status", "omitted", work.source)

        pvs = sorted(
            (pv for pv in self.m.publish_versions.values() if pv.work_key == work.key),
            key=lambda pv: pv.number,
        )
        if not pvs:
            return
        publish_key = f"publish:{work.source}"
        self.op(
            publish_key,
            "publish",
            work.key,
            {"name": work.name},
            {"id": work.tm4_id, "path": work.source},
            created_by=work.creator,
        )
        for pv in pvs:
            self.publish_version(work, publish_key, pv)
        self.deletion(publish_key, all(pv.deleted for pv in pvs), work.source)

    def work_version(self, work: Work, v: WorkVersion) -> None:
        body = {
            "number": v.number,
            "author": v.user,
            "derived_from": None,
            "scene_path": v.scene_path,
            "file_format": v.file_format,
            "dcc_version": v.dcc_version,
            "thumbnail": v.thumbnail,
            "notes": v.notes,
            "inputs": [],
            "workstation": v.workstation,
        }
        if v.localized and not v.file_exists:
            # TM4's Localization, never synced (decision 0014): only on its workstation.
            # The record keeps the project-relative path, never TM4's absolute one.
            body["storage"] = "local"
        tm4 = {
            "id": work.tm4_id,
            "path": work.source,
            "index": v.index,
            "original_number": v.original_number if v.original_number != v.number else None,
            "localized": True if v.localized else None,
            "previews": v.previews or None,
            "purgatory_path": v.purgatory_path,
        }
        self.op(
            v.key,
            "work_version",
            work.key,
            body,
            tm4,
            created_by=v.user,
            host=v.workstation or None,
            claim=(work.key, v.number),
        )
        self.deletion(v.key, v.deleted, work.source)

    def publish_version(self, work: Work, publish_key: str, pub: PublishVersion) -> None:
        wv = pub.work_version
        matches = [v for v in work.work_versions if v.original_number == wv and v.number == wv]
        work_version_key = matches[0].key if matches else None
        if work_version_key is None and wv not in (None, 0):
            self.problems.append(
                Problem(
                    Code.UNMAPPED_WORK_VERSION,
                    Severity.WARNING,
                    f"publish version v{pub.number:03d} of {work.name} names work version {wv!r}, "
                    "which was not found; work_version_id left null",
                    pub.source,
                )
            )

        def body(ids: Ids, pub=pub, work_version_key=work_version_key) -> dict[str, Any]:
            elements = []
            for el in pub.elements:
                sha, size = None, None
                source = el.abs_path
                if not el.exists and el.purgatory_path:
                    source = self.m.root.joinpath(*el.purgatory_path.split("/"))
                if source.is_file():
                    sha, size = _sha256(source)
                elif source.is_dir():
                    size = _dir_size(source)
                elements.append({"role": el.role, "path": el.path, "sha256": sha, "size": size})
            roles = [el.role for el in pub.elements]
            local = {"storage": "local"} if pub.local_only else {}
            return {
                **local,
                "number": pub.number,
                "author": pub.creator,
                "work_version_id": ids.get(work_version_key) if work_version_key else None,
                "entry": "source" if "source" in roles else (roles[0] if roles else None),
                "elements": elements,
                "inputs": [],
                "notes": pub.notes,
                "dcc": pub.dcc,
                "dcc_version": pub.dcc_version,
            }

        tm4 = {
            "id": pub.tm4_id,
            "path": pub.source,
            "work_version": wv,
            "original_number": pub.original_number if pub.original_number != pub.number else None,
            "thumbnail": pub.thumbnail,
            "live": pub.live or None,
            "promoted": pub.promoted or None,
            "localized": True if pub.localized else None,
            "elements": {
                el.role: {"name": el.name, "bundled": el.bundled, **el.extra} for el in pub.elements
            }
            or None,
        }
        self.op(
            pub.key,
            "publish_version",
            publish_key,
            body,
            tm4,
            created_by=pub.creator,
            claim=(publish_key, pub.number),
        )
        self.deletion(pub.key, pub.deleted, pub.source)
