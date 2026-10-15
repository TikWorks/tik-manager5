"""Publishes and publish versions.

Every work has at most one publish (TM4's model): named after the work, created
on its first publish, and holding the work's publish versions. A publish
version is a package: a directory of element files plus a ``manifest.json``
listing every file's role, path, size and SHA-256. The flow is two-phase so the
DCC's extractors write straight into the package directory:

1. ``prepare_publish`` finds or creates the work's publish, claims the next
   publish version number in its stream and hands back the target directory;
2. the extractors write their files there;
3. ``commit_publish`` hashes every file, writes ``manifest.json``, writes the
   publish version record, promotes the claim and moves ``live/<publish_id>``
   forward.

The publish record's id is derived from the work id (``derived_id``), so two
first publishes of one work at once write the same id: the store's exclusive
create lets one win and the other reads the winner's record.

A prepared publish whose extraction fails is released with ``abandon_publish``:
its claim is marked ``abandoned`` by its owner. One that is never committed nor
released is derived abandoned by readers later. Either way its number is never
reused. A work version referenced by a publish version is frozen.

``promoted/<publish_id>`` is TM4's promoted publish version: set by
``promote_publish_version``, to any publish version of the publish, forward or back.
``set_live`` does the same for ``live/<publish_id>`` (TM4's Set Live); the next commit
moves ``live`` forward again.
"""

from __future__ import annotations

import hashlib
import logging
import os
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any

from tik_manager5.core import canonical
from tik_manager5.core.errors import PointerConflict, RecordExists, RecordNotFound, TikError
from tik_manager5.core.ids import derived_id, new_id
from tik_manager5.core.records import Record
from tik_manager5.engine import naming, streams
from tik_manager5.engine.auth import Principal
from tik_manager5.engine.context import EngineContext
from tik_manager5.engine.errors import PublishError, WrongKind
from tik_manager5.engine.gates import check_validations
from tik_manager5.engine.sequences import describe_folder
from tik_manager5.store.port import Claim

__all__ = [
    "MANIFEST_NAME",
    "RESOLVE_VIA",
    "PublishTicket",
    "OutOfDate",
    "Publishing",
    "hash_file",
    "inputs_from_paths",
    "live_pointer",
    "promoted_pointer",
    "publish_id_for",
]

LOG = logging.getLogger(__name__)

MANIFEST_NAME = "manifest.json"
_CHUNK = 1024 * 1024
_MAX_PROMOTE_ATTEMPTS = 16

#: How ``resolve`` picks a publish version when no number is pinned.
RESOLVE_VIA = ("live", "promoted")

ElementSpec = Sequence[tuple[str, "str | os.PathLike[str]"]]


def live_pointer(publish_id: str) -> str:
    return f"live/{publish_id}"


def promoted_pointer(publish_id: str) -> str:
    return f"promoted/{publish_id}"


def publish_id_for(work_id: str) -> str:
    """The id the publish of ``work_id`` has, wherever and whoever creates it."""
    return derived_id(work_id, "publish")


def _workflow_provenance(workflow: Mapping[str, Any]) -> dict[str, Any]:
    """A JSON copy of a workflow provenance mapping; it must name the workflow and its hash."""
    data = canonical.loads(canonical.dumps(dict(workflow)))
    if not isinstance(data.get("name"), str) or not isinstance(data.get("hash"), str):
        raise PublishError("workflow provenance needs a name and a hash")
    return data


def _submission_provenance(submission: Mapping[str, Any]) -> dict[str, Any]:
    """A JSON copy of an accepted submission's provenance: it names the submission and
    the principal that submitted it."""
    data = canonical.loads(canonical.dumps(dict(submission)))
    if not isinstance(data.get("id"), str) or not isinstance(data.get("submitted_by"), str):
        raise PublishError("submission provenance needs an id and submitted_by")
    return data


def inputs_from_paths(ctx: EngineContext, paths: Iterable[str]) -> list[str]:
    """The publish versions whose elements are at ``paths`` (files the scene reads that
    carry no input stamp: a reference made by hand, a cache path typed in), in the order
    given. Paths outside the project, or not an element of any publish version, are
    skipped. One pass over the publish versions in the index; no file system calls."""
    wanted = []
    for path in paths:
        try:
            wanted.append(ctx.rel_path(path))
        except (ValueError, TypeError, OSError):
            continue
    if not wanted:
        return []
    owners: dict[str, str] = {}
    for record in ctx.index.records("publish_version"):
        for element in record.body.get("elements") or ():
            if isinstance(element, Mapping) and isinstance(element.get("path"), str):
                owners.setdefault(element["path"], record.id)
    found = []
    for rel in wanted:
        # A file inside a bundle (one image of a sequence) belongs to the bundle's folder.
        candidates = [rel] + [p.as_posix() for p in PurePosixPath(rel).parents][:-1]
        owner = next((owners[c] for c in candidates if c in owners), None)
        if owner is not None:
            found.append(owner)
    return list(dict.fromkeys(found))


def _piece_sequences(pieces: dict, entry: Mapping[str, Any]) -> dict:
    """Each sequential piece of a bundle with the sequence it is (matched by name)."""
    found = [entry["sequence"]] if entry.get("sequence") else list(entry.get("sequences") or ())
    out = {}
    for name, piece in pieces.items():
        piece = dict(piece)
        for sequence in found:
            pattern = str(sequence["pattern"]).rsplit("/", 1)[-1]
            if piece.get("sequential") and pattern.startswith((f"{name}.", f"{name}_")):
                piece["sequence"] = sequence
                break
        out[name] = piece
    return out


def _pieces(meta: Any) -> dict[str, dict[str, Any]] | None:
    """A bundle's pieces from an extractor's element meta (``pieces``, or TM4's
    ``bundle_info``): ``{name: {path, ...}}`` with each ``path`` relative to the bundle
    folder. Only plain values are kept; a piece path that leaves the folder is refused."""
    if not isinstance(meta, Mapping):
        return None
    raw = meta.get("pieces", meta.get("bundle_info"))
    if not isinstance(raw, Mapping) or not raw:
        return None
    pieces: dict[str, dict[str, Any]] = {}
    for name, info in raw.items():
        if not isinstance(info, Mapping) or not isinstance(info.get("path"), str):
            raise PublishError(f"bundle piece {name!r} needs a path")
        rel = PurePosixPath(info["path"].replace("\\", "/"))
        if rel.is_absolute() or ".." in rel.parts:
            raise PublishError(f"bundle piece {name!r} must stay inside its folder: {rel}")
        piece = {
            k: v for k, v in info.items() if isinstance(v, (str, int, float, bool)) or v is None
        }
        piece["path"] = rel.as_posix()
        pieces[str(name)] = piece
    return pieces


def hash_file(path: str | os.PathLike[str]) -> tuple[str, int]:
    """(sha256 hex, size in bytes), read in 1 MiB chunks. For a folder (a bundle), the
    hash of its files' relative paths and hashes, sorted, and their total size: the same
    as ``tik_manager5.workflows.runs.hash_path``."""
    if os.path.isdir(path):
        folder = Path(path)
        tree = hashlib.sha256()
        total = 0
        for child in sorted(p for p in folder.rglob("*") if p.is_file()):
            sha, n = hash_file(child)
            tree.update(child.relative_to(folder).as_posix().encode("utf-8") + b"\0")
            tree.update(sha.encode("ascii") + b"\n")
            total += n
        return tree.hexdigest(), total
    digest = hashlib.sha256()
    size = 0
    with open(path, "rb") as handle:
        while chunk := handle.read(_CHUNK):
            digest.update(chunk)
            size += len(chunk)
    return digest.hexdigest(), size


@dataclass(frozen=True)
class PublishTicket:
    """A claimed publish version number and the directory its files go into."""

    publish_id: str
    number: int
    owner_token: str
    work_version_id: str
    directory: Path
    rel_dir: str


@dataclass(frozen=True)
class OutOfDate:
    """``input`` is consumed, but ``current`` is what its publish resolves to now."""

    input: Record
    current: Record | None


class Publishing:
    def __init__(self, ctx: EngineContext, projects):
        self.ctx = ctx
        self.projects = projects

    # Publishes -----------------------------------------------------------
    def publish_of(self, work_id: str) -> Record | None:
        """The work's publish, or None before its first publish. Deleted ones included."""
        found = self.ctx.index.children(work_id, "publish", include_deleted=True)
        if not found:
            return None
        expected = publish_id_for(work_id)
        # Only one can exist; prefer the derived id should anything have made another.
        return next((r for r in found if r.id == expected), found[0])

    def _publish_for(self, principal: Principal, work: Record) -> Record:
        """Find or create the work's publish. Safe when two first publishes race."""
        publish = self.publish_of(work.id)
        if publish is None:
            record = Record.new(
                "publish",
                work.id,
                principal.id,
                {"name": work.body.get("name", "")},
                id=publish_id_for(work.id),
            )
            try:
                publish = self.ctx.write(record)
            except RecordExists:
                # Another writer created it first: use theirs.
                self.ctx.index.refresh()
                publish = self.ctx.get(record.id, "publish")
        if self.ctx.index.is_deleted(publish.id):
            raise PublishError(f"publish {publish.body.get('name')!r} is deleted; revive it first")
        return publish

    # Publish -------------------------------------------------------------
    def expected_number(self, work_version_id: str) -> int:
        """The publish version number a publish of this work version would get now. Only a
        guide: nothing is reserved, and the number is claimed when files are written."""
        work_version = self.ctx.get(work_version_id, "work_version")
        stream = publish_id_for(work_version.parent_id or "")
        return self.ctx.store.highest_claimed(stream) + 1

    def prepare_publish(self, work_version_id: str, principal: Principal) -> PublishTicket:
        """Claim the next publish version number and create its package directory."""
        self.ctx.authorize(principal, "publish", work_version_id)
        work_version = self.ctx.get(work_version_id, "work_version")
        work = self.ctx.get(work_version.parent_id or "", "work")
        names = self.ctx.work_path_names(work)
        naming.publish_dir(*names)  # a bad name raises before anything is written
        publish = self._publish_for(principal, work)

        token = new_id()
        claim = self.ctx.claim_next(
            publish.id, token, principal.id, extra={"kind": "publish_version"}
        )
        rel_dir = naming.publish_version_dir(*names, claim.number)
        directory = self.ctx.abs_path(rel_dir)
        directory.mkdir(parents=True, exist_ok=True)
        return PublishTicket(
            publish_id=publish.id,
            number=claim.number,
            owner_token=token,
            work_version_id=work_version_id,
            directory=directory,
            rel_dir=rel_dir,
        )

    def commit_publish(
        self,
        ticket: PublishTicket,
        principal: Principal,
        elements: ElementSpec,
        entry_role: str,
        inputs: Iterable[str] | None = None,
        notes: str = "",
        workflow: Mapping[str, Any] | None = None,
        submission: Mapping[str, Any] | None = None,
        validations: Iterable[Mapping[str, Any]] | None = None,
        required: Iterable[str] = (),
    ) -> Record:
        """Hash the package, write its manifest and publish version record, move ``live``.

        ``elements`` are ``(role, path)`` pairs (an extractor's ``ExtractedElement`` is
        one); a relative path is relative to the package directory, and every file must be
        inside it. A folder is a bundle: hashed as a whole and recorded ``bundled``, with
        its ``pieces`` when the element's ``meta`` names them. ``inputs`` (publish
        version ids) defaults to the work version's inputs. ``workflow`` is the
        provenance of the publish workflow that made the package
        (``WorkflowRunResult.provenance()``: name, version, content hash and every
        step's plugin version); it goes in the record and manifest as given.

        ``submission`` is set when an external seat's submission is accepted from the
        studio's inbox (``tik_manager5.inbox``): ``{id, submitted_by, ...}``. It is recorded as
        ``body.submission`` and the publish version's ``author`` is the seat that made it;
        ``created_by`` stays whoever accepted it.

        ``validations`` are the validators' results and ``required`` the validators the
        work's category requires; :func:`tik_manager5.engine.gates.check_validations` refuses
        the commit (``PublishGateError``) before anything is written when they do not
        allow it, and the results are recorded as ``body.validations``.
        """
        self.ctx.authorize(principal, "publish", ticket.publish_id)
        checked = check_validations(validations, required)
        publish = self.ctx.get(ticket.publish_id, "publish")
        work_version = self.ctx.get(ticket.work_version_id, "work_version")
        work = self.ctx.get(work_version.parent_id or "", "work")

        entries = self._hash_elements(ticket, elements)
        roles = [e["role"] for e in entries]
        if entry_role not in roles:
            raise PublishError(f"entry role {entry_role!r} is not one of the elements {roles}")
        if inputs is None:
            inputs = work_version.body.get("inputs", [])
        inputs = list(dict.fromkeys(inputs))

        provenance = _submission_provenance(submission) if submission is not None else None
        publish_version_id = new_id()
        body = {
            "number": ticket.number,
            "author": provenance["submitted_by"] if provenance else principal.id,
            "work_version_id": work_version.id,
            "entry": entry_role,
            "elements": entries,
            "inputs": inputs,
            "notes": notes,
            "dcc": work.body.get("dcc", ""),
            "dcc_version": work_version.body.get("dcc_version", ""),
        }
        if workflow is not None:
            body["workflow"] = _workflow_provenance(workflow)
        if validations is not None or checked:
            body["validations"] = checked
        if provenance is not None:
            body["submission"] = provenance
        manifest = {
            "schema_version": 1,
            "publish_version_id": publish_version_id,
            "publish_id": publish.id,
            "publish_name": publish.body.get("name", ""),
            **body,
        }
        (ticket.directory / MANIFEST_NAME).write_bytes(canonical.dumps(manifest))

        record = self.ctx.write(
            Record.new("publish_version", publish.id, principal.id, body, id=publish_version_id)
        )
        self.ctx.store.promote_claim(publish.id, ticket.number, ticket.owner_token, record.id)
        ignored = any(v.get("ignored") for v in checked)
        held = (
            ignored
            and self.ctx.shared_setting("publish", "auto_live") == "clean"
            and self.ctx.store.read_pointer(live_pointer(publish.id)) is not None
        )
        if held:
            LOG.info("v%03d ignored a check: live stays where it is", ticket.number)
        else:
            streams.advance_pointer(
                self.ctx.store, live_pointer(publish.id), record.id, ticket.number, self._number_of
            )
        self.refresh_stable_paths(publish.id)
        return record

    def publish(
        self,
        work_version_id: str,
        principal: Principal,
        elements: ElementSpec | Callable[[Path], ElementSpec],
        entry_role: str,
        inputs: Iterable[str] | None = None,
        notes: str = "",
        workflow: Mapping[str, Any] | None = None,
        submission: Mapping[str, Any] | None = None,
        validations: Iterable[Mapping[str, Any]] | None = None,
        required: Iterable[str] = (),
    ) -> Record:
        """``prepare_publish`` then ``commit_publish``; returns the publish version.

        ``elements`` may be a callable (the extractors) that receives the package
        directory, writes into it and returns ``(role, path)`` pairs.
        """
        ticket = self.prepare_publish(work_version_id, principal)
        try:
            spec = elements(ticket.directory) if callable(elements) else elements
            return self.commit_publish(
                ticket,
                principal,
                spec,
                entry_role,
                inputs,
                notes,
                workflow=workflow,
                submission=submission,
                validations=validations,
                required=required,
            )
        except BaseException as exc:
            if not self._has_record(ticket):
                try:
                    self.abandon_publish(ticket, principal, f"{type(exc).__name__}: {exc}")
                except TikError as release_error:  # never hide the original failure
                    LOG.warning(
                        "could not release publish version v%03d: %s", ticket.number, release_error
                    )
            raise

    def abandon_publish(
        self, ticket: PublishTicket, principal: Principal, reason: str = ""
    ) -> Claim:
        """Release a prepared publish that will not be committed (a failed extraction).

        The claim is marked ``abandoned`` by its owner, so the hub shows it at
        once instead of after the stale timeout. Its number is never reused, and
        files already written to ``ticket.directory`` are left for inspection.
        Raises ``ClaimAlreadyRecorded`` if the publish version was committed.
        """
        self.ctx.authorize(principal, "publish", ticket.publish_id)
        return self.ctx.abandon_claim(ticket.publish_id, ticket.number, ticket.owner_token, reason)

    def _has_record(self, ticket: PublishTicket) -> bool:
        return any(
            int(p.body.get("number", 0)) == ticket.number
            for p in self.ctx.index.publish_versions(ticket.publish_id, include_deleted=True)
        )

    def _hash_elements(self, ticket: PublishTicket, elements: ElementSpec) -> list[dict]:
        if not elements:
            raise PublishError("a publish version needs at least one element")
        root = Path(os.path.abspath(ticket.directory))
        entries = []
        seen: set[str] = set()
        for element in elements:
            role, path = element
            meta = getattr(element, "meta", None)
            if not role or role in seen:
                raise PublishError(f"element roles must be unique and non-empty: {role!r}")
            seen.add(role)
            full = Path(path)
            if not full.is_absolute():
                full = root / full
            full = Path(os.path.abspath(full))
            if not full.is_relative_to(root):
                raise PublishError(f"{full} is outside the publish version package {root}")
            if full.name == MANIFEST_NAME and full.parent == root:
                raise PublishError(f"{MANIFEST_NAME} is reserved for the package manifest")
            if full.is_dir() and full != root:
                pieces = _pieces(meta)
                if not any(p.is_file() for p in full.rglob("*")):
                    raise PublishError(f"element {role!r} folder {full} is empty")
            elif full.is_file():
                pieces = None
            else:
                raise PublishError(f"element {role!r} file {full} does not exist")
            sha, size = hash_file(full)
            entry = {"role": role, "path": self.ctx.rel_path(full), "sha256": sha, "size": size}
            colorspace = meta.get("colorspace") if isinstance(meta, Mapping) else None
            if isinstance(colorspace, str) and colorspace:
                entry["colorspace"] = colorspace
            if full.is_dir():
                entry["bundled"] = True
                # Frame sequences, scanned once here for every ingest (TM5-166).
                entry.update(describe_folder(full, meta if isinstance(meta, Mapping) else None))
                if pieces:
                    entry["pieces"] = _piece_sequences(pieces, entry)
            entries.append(entry)
        return entries

    def _number_of(self, record_id: str) -> int | None:
        record = self.ctx.index.find(record_id)
        try:
            return None if record is None else int(record.body["number"])
        except (KeyError, TypeError, ValueError):
            return None

    def verify(self, publish_version_id: str, principal: Principal) -> list[str]:
        """Re-hash a package against its record and manifest. Returns the problems found."""
        self.ctx.authorize(principal, "read_files", publish_version_id)
        record = self.ctx.get(publish_version_id, "publish_version")
        problems = []
        manifest_path = self.package_dir(record) / MANIFEST_NAME
        for element in record.body.get("elements", []):
            path = self.ctx.abs_path(element["path"])
            if not (path.is_dir() if element.get("bundled") else path.is_file()):
                problems.append(f"{element['role']}: {element['path']} is missing")
                continue
            sha, size = hash_file(path)
            if sha != element["sha256"] or size != element["size"]:
                problems.append(f"{element['role']}: {element['path']} does not match its hash")
        try:
            manifest = canonical.loads(manifest_path.read_bytes())
        except (OSError, ValueError):
            problems.append(f"{MANIFEST_NAME} is missing or unreadable")
        else:
            if manifest.get("publish_version_id") != record.id or manifest.get(
                "elements"
            ) != record.body.get("elements"):
                problems.append(f"{MANIFEST_NAME} does not match the publish version record")
        return problems

    def package_dir(self, publish_version: Record) -> Path:
        """Absolute package directory of a publish version record."""
        publish = self.ctx.get(publish_version.parent_id or "", "publish")
        work = self.ctx.get(publish.parent_id or "", "work")
        rel = naming.publish_version_dir(
            *self.ctx.work_path_names(work), int(publish_version.body["number"])
        )
        return self.ctx.abs_path(rel)

    # Live and promoted -----------------------------------------------------
    def promote(self, publish_version_id: str, principal: Principal) -> Record:
        """Point ``promoted/<publish_id>`` at this publish version (TM4's Promote)."""
        self.ctx.authorize(principal, "promote_publish_version", publish_version_id)
        record = self._point_at(promoted_pointer, publish_version_id)
        self.refresh_stable_paths(record.parent_id or "")
        return record

    def set_live(self, publish_version_id: str, principal: Principal) -> Record:
        """Point ``live/<publish_id>`` at this publish version, forward or back (TM4's
        Set Live). The next publish moves it forward to the new publish version again."""
        self.ctx.authorize(principal, "set_live_publish_version", publish_version_id)
        record = self._point_at(live_pointer, publish_version_id)
        self.refresh_stable_paths(record.parent_id or "")
        return record

    def stable_dir(self, publish_id: str) -> Path:
        """The publish's folder, where ``v<NNN>``, ``LIVE`` and ``PROMOTED`` live."""
        publish = self.ctx.get(publish_id, "publish")
        work = self.ctx.get(publish.parent_id or "", "work")
        return self.ctx.abs_path(naming.publish_dir(*self.ctx.work_path_names(work)))

    def refresh_stable_paths(self, publish_id: str) -> list[str]:
        """Rewrite the publish's LIVE and PROMOTED folders from its pointers, as the
        project's ``publish.stable_paths`` asks (removing ones it no longer asks for).
        Returns the problems; never raises, since the pointers are the truth and the next
        move tries again."""
        from tik_manager5.engine import stable_paths as sp

        problems: list[str] = []
        try:
            wanted = sp.branches_for(self.ctx.shared_setting("publish", "stable_paths"))
            folder = self.stable_dir(publish_id)
            publish = self.ctx.get(publish_id, "publish")
        except Exception as exc:
            return [f"stable paths: {exc}"]
        for branch, pointer in (("live", live_pointer), ("promoted", promoted_pointer)):
            try:
                if branch not in wanted:
                    sp.remove_stable_folder(folder, branch)
                    continue
                record = self._pointed(pointer(publish_id), publish_id)
                if record is None and branch == "live":  # as resolve: the highest one
                    found = self.ctx.index.publish_versions(publish_id)
                    record = max(found, key=lambda r: int(r.body["number"]), default=None)
                if record is None:
                    sp.remove_stable_folder(folder, branch)
                    continue
                current = sp.read_stable(folder, branch)
                if current and current.get("publish_version_id") == record.id:
                    continue
                sp.write_stable_folder(
                    folder, branch, record, self.ctx.abs_path, publish.body.get("name", "")
                )
            except Exception as exc:  # a file held open (Windows), a share gone away
                LOG.warning("could not refresh %s of %s: %s", branch, publish_id, exc)
                problems.append(f"{sp.BRANCH_FOLDERS[branch]}: {exc}")
        return problems

    def _point_at(self, pointer: Callable[[str], str], publish_version_id: str) -> Record:
        record = self.ctx.get(publish_version_id, "publish_version")
        if self.ctx.index.is_deleted(record.id):
            raise PublishError(f"publish version v{int(record.body['number']):03d} is deleted")
        if self.ctx.index.is_deleted(record.parent_id or ""):
            raise PublishError(f"the publish of v{int(record.body['number']):03d} is deleted")
        name = pointer(record.parent_id or "")
        for _ in range(_MAX_PROMOTE_ATTEMPTS):
            current = self.ctx.store.read_pointer(name)
            if current is not None and current.value == record.id:
                return record
            try:
                self.ctx.store.swap_pointer(name, record.id, current.revision if current else None)
                return record
            except PointerConflict:
                continue
        raise TikError(f"could not move {name} to {publish_version_id}: it kept changing")

    def _pointed(self, name: str, publish_id: str) -> Record | None:
        pointer = self.ctx.store.read_pointer(name)
        if pointer is None:
            return None
        record = self.ctx.index.find(pointer.value)
        if (
            record is not None
            and record.kind == "publish_version"
            and record.parent_id == publish_id
            and not self.ctx.index.is_deleted(record.id)
        ):
            return record
        return None

    # Resolution and dependencies -----------------------------------------
    def resolve(
        self,
        publish_id: str,
        principal: Principal,
        pinned_number: int | None = None,
        *,
        via: str = "live",
    ) -> Record | None:
        """The publish version consumers get: ``pinned_number`` if given, else by ``via``.

        ``via="live"``: the live pointer when it names a publish version of this
        publish that is not deleted, otherwise the highest-numbered one that is
        not deleted. ``via="promoted"``: the promoted publish version, or None
        when none is promoted (or it was deleted since).
        """
        if via not in RESOLVE_VIA:
            raise ValueError(f"via must be one of {RESOLVE_VIA}")
        self.ctx.authorize(principal, "read", publish_id)
        self.ctx.get(publish_id, "publish")
        self.ctx.index.refresh()
        if pinned_number is not None:
            for record in self.ctx.index.publish_versions(publish_id, include_deleted=True):
                if int(record.body.get("number", 0)) == pinned_number:
                    return record
            raise RecordNotFound(f"publish version v{pinned_number:03d} of publish {publish_id}")
        if via == "promoted":
            return self._pointed(promoted_pointer(publish_id), publish_id)
        pointed = self._pointed(live_pointer(publish_id), publish_id)
        if pointed is not None:
            return pointed
        live = self.ctx.index.publish_versions(publish_id)
        return live[-1] if live else None

    def consumers_of(self, publish_version_id: str, principal: Principal) -> list[Record]:
        """Work versions and publish versions whose ``inputs`` include ``publish_version_id``."""
        self.ctx.authorize(principal, "read", publish_version_id)
        self.ctx.index.refresh()
        return self.ctx.index.consumers_of(publish_version_id)

    def inputs_of(self, record_id: str, principal: Principal) -> list[Record]:
        """The publish versions a work version or publish version consumed (unknown ids
        are skipped)."""
        self.ctx.authorize(principal, "read", record_id)
        record = self.ctx.get(record_id)
        if record.kind not in ("work_version", "publish_version"):
            raise WrongKind(f"{record.kind} records have no inputs")
        out = []
        for input_id in record.body.get("inputs", []):
            found = self.ctx.index.find(input_id)
            if found is not None and found.kind == "publish_version":
                out.append(found)
        return out

    def out_of_date(self, record_id: str, principal: Principal) -> list[OutOfDate]:
        """Inputs of ``record_id`` that are not their publish's current live publish version
        (or, for a work version brought in unprotected, its work's newest)."""
        stale = []
        for used in self.inputs_of(record_id, principal):
            current = self.resolve(used.parent_id or "", principal)
            if current is None or current.id != used.id:
                stale.append(OutOfDate(input=used, current=current))
        # Work versions brought in unprotected (TM5-166): behind when their work moved on.
        for input_id in self.ctx.get(record_id).body.get("inputs", []):
            found = self.ctx.index.find(input_id)
            if found is None or found.kind != "work_version":
                continue
            latest = self.ctx.index.latest_work_version(found.parent_id or "")
            if latest is not None and latest.id != found.id:
                stale.append(OutOfDate(input=found, current=latest))
        return stale

    def abandoned_claims(self, principal: Principal, publish_id: str | None = None, **kwargs):
        """Publish version numbers claimed but never committed."""
        self.ctx.authorize(principal, "read", publish_id)
        self.ctx.index.refresh()
        if publish_id:
            publishes = [publish_id]
        else:
            publishes = [p.id for p in self.ctx.index.records("publish")]
        out = []
        for pid in publishes:
            recorded = {
                int(p.body.get("number", 0))
                for p in self.ctx.index.publish_versions(pid, include_deleted=True)
            }
            out.extend(streams.abandoned_claims(self.ctx.store, pid, recorded, **kwargs))
        return out
