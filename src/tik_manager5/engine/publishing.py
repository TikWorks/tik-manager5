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
import shutil
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any

from tik_manager5.core import canonical
from tik_manager5.core.errors import PointerConflict, RecordExists, RecordNotFound, TikError
from tik_manager5.core.files import bundle_files
from tik_manager5.core.ids import derived_id, new_id
from tik_manager5.core.machine import same_host
from tik_manager5.core.records import Record
from tik_manager5.engine import naming, streams
from tik_manager5.engine.auth import Principal
from tik_manager5.engine.context import EngineContext
from tik_manager5.engine.errors import PublishError, SceneChanged, WrongKind
from tik_manager5.engine.gates import check_validations
from tik_manager5.engine.index import find_known
from tik_manager5.engine.ingests import add_source, tracked_inputs
from tik_manager5.engine.protect import protect_tree
from tik_manager5.engine.required_notes import check_notes
from tik_manager5.engine.sequences import describe_folder
from tik_manager5.store.port import Claim

__all__ = [
    "MANIFEST_NAME",
    "RESOLVE_VIA",
    "PublishTicket",
    "OutOfDate",
    "Publishing",
    "copy_and_hash_file",
    "copy_and_hash_tree",
    "hash_file",
    "inputs_from_paths",
    "publish_inputs",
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


def _ignored_a_check(publish_version: Record) -> bool:
    return any(
        isinstance(v, Mapping) and v.get("ignored")
        for v in publish_version.body.get("validations") or ()
    )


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


def publish_inputs(
    index: Any, work_version: Record, given: Iterable[str] | None, elements: Any
) -> dict[str, list[str]]:
    """A publish version's ``{input id: sources}`` (TM5-175): ``given`` when the caller
    names them (an external seat, a script), else what its work version stands for now
    (recorded inputs, plus ingests since its save, minus removals), plus what any
    extractor read through Tik Manager (an element's ``meta["inputs"]``)."""
    sources: dict[str, list[str]] = {}
    if given is not None:
        for input_id in given:
            add_source(sources, input_id, "given")
    else:
        for input_id, found in tracked_inputs(index, work_version).items():
            add_source(sources, input_id, "ingest" if found == ["ingest"] else "work_version")
    for element in elements or ():
        meta = getattr(element, "meta", None)
        read = meta.get("inputs") if isinstance(meta, Mapping) else None
        for input_id in read if isinstance(read, (list, tuple)) else ():
            add_source(sources, input_id, "extractor")
    return sources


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
        sha, size, _files = hash_tree(path)
        return sha, size
    return _hash_bytes(path)


def _hash_bytes(path: str | os.PathLike[str]) -> tuple[str, int]:
    """:func:`hash_file` for a path known to be a file: no stat first."""
    digest = hashlib.sha256()
    size = 0
    with open(path, "rb") as handle:
        while chunk := handle.read(_CHUNK):
            digest.update(chunk)
            size += len(chunk)
    return digest.hexdigest(), size


def hash_tree(folder: str | os.PathLike[str]) -> tuple[str, int, dict[str, list]]:
    """``(sha256, total size, {relative path: [sha256, size]})`` of a folder's files: the
    folder's hash (as :func:`hash_file`) and the per-file hash tree the manifest keeps,
    so a damaged package names the file that changed (TM5-167)."""
    root = Path(folder)
    files: dict[str, list] = {}
    if not root.is_dir():  # rglob's answer for a missing folder
        return _tree_digest(files), 0, files
    for child in bundle_files(root):  # the listing says what is a file: no stat each
        files[child.relative_to(root).as_posix()] = list(_hash_bytes(child))
    return _tree_digest(files), sum(n for _sha, n in files.values()), files


def copy_and_hash_file(src: str | os.PathLike[str], dst: str | os.PathLike[str]) -> tuple[str, int]:
    """Copy ``src``'s bytes to ``dst`` (as ``shutil.copyfile``: no metadata) and return
    ``src``'s (sha256 hex, size) as :func:`hash_file` would, reading ``src`` only once."""
    if os.path.exists(dst) and os.path.samefile(src, dst):
        # copyfile's guard: opening dst for writing would truncate src itself
        raise shutil.SameFileError(f"{src!r} and {dst!r} are the same file")
    digest = hashlib.sha256()
    size = 0
    with open(src, "rb") as reader, open(dst, "wb") as writer:
        while chunk := reader.read(_CHUNK):
            digest.update(chunk)
            writer.write(chunk)
            size += len(chunk)
    return digest.hexdigest(), size


def copy_and_hash_tree(
    src: str | os.PathLike[str], dst: str | os.PathLike[str]
) -> tuple[str, int, dict[str, list]]:
    """``shutil.copytree(src, dst)`` that hashes each file as it copies it: the source
    tree's :func:`hash_tree` triple, reading every source file only once."""
    root = Path(src)
    files: dict[str, list] = {}

    def copy(source: str, target: str) -> str:
        files[Path(source).relative_to(root).as_posix()] = list(copy_and_hash_file(source, target))
        shutil.copystat(source, target)  # as copytree's default copy2
        return target

    shutil.copytree(src, dst, copy_function=copy)
    return _tree_digest(files), sum(n for _sha, n in files.values()), files


def _tree_digest(files: Mapping[str, Sequence[Any]]) -> str:
    tree = hashlib.sha256()
    for rel in sorted(files):
        tree.update(rel.encode("utf-8") + b"\0")
        tree.update(str(files[rel][0]).encode("ascii") + b"\n")
    return tree.hexdigest()


def recorded_scene_sha256(ctx: EngineContext, work_version: Record) -> str | None:
    """The scene hash a work version was sealed with (TM5-106): the latest save over it
    (a ``scene_sha256`` annotation), else the one recorded when it was made. None for
    work versions saved before hashes were recorded."""
    value = ctx.index.value(work_version.id, "scene_sha256")
    return str(value) if value else (work_version.body.get("scene_sha256") or None)


def current_scene_sha256(ctx: EngineContext, work_version: Record) -> str | None:
    """The hash of the work version's scene file as it is on disk now; None if unread."""
    try:
        path = ctx.file_path(work_version, work_version.body["scene_path"])
        return hash_file(path)[0] if path.exists() else None
    except (KeyError, OSError, ValueError):
        return None


#: Roles that are previews of a publish (a playblast, a turntable) unless the element's
#: meta says otherwise.
PREVIEW_ROLES = ("preview", "playblast", "turntable", "review")
#: A folder element with more files and sequences than this gets no automatic pieces.
MAX_AUTO_PIECES = 500


def _sequence_regex(pattern: str):
    import re

    name = pattern.rsplit("/", 1)[-1]
    folder = pattern[: -len(name)]
    head, _sep, tail = re.split(r"(#+)", name, maxsplit=1) if "#" in name else (name, "", "")
    return re.compile("^" + re.escape(folder + head) + r"-?\d+" + re.escape(tail) + "$")


def _piece_files(piece: Mapping[str, Any], files: Mapping[str, Sequence[Any]]) -> list[str]:
    """The files of a bundle piece: its exact path, else its sequence's frames."""
    path = str(piece.get("path", ""))
    if path in files:
        return [path]
    sequence = piece.get("sequence")
    if isinstance(sequence, Mapping) and sequence.get("pattern"):
        match = _sequence_regex(str(sequence["pattern"]))
        return [rel for rel in files if match.match(rel)]
    return []


def _suffix_of(name: str) -> str:
    return PurePosixPath(name).suffix.lower()


def _complete_pieces(entry: dict, files: Mapping[str, Sequence[Any]]) -> None:
    """Give each piece of a bundle its extension, file count, size and sha256 (the hash of
    its files, as a folder's), and, when the extractor named none, make the pieces: one
    per sequence and one per other file, keyed by relative path so files with the same
    stem cannot collide."""
    pieces = entry.get("pieces")
    if not pieces:
        sequences = [entry["sequence"]] if entry.get("sequence") else []
        sequences += list(entry.get("sequences") or ())
        in_sequence: set[str] = set()
        made: dict[str, dict[str, Any]] = {}
        for sequence in sequences:
            piece = {"path": sequence["pattern"], "sequential": True, "sequence": sequence}
            in_sequence.update(_piece_files(piece, files))
            made[sequence["pattern"]] = piece
        for rel in files:
            if rel not in in_sequence:
                made[rel] = {"path": rel, "sequential": False}
        if len(made) < 2 or len(made) > MAX_AUTO_PIECES:
            return
        pieces = made
        entry["pieces_from"] = "engine"
    for piece in pieces.values():
        mine = {rel: files[rel] for rel in _piece_files(piece, files)}
        if not mine:
            continue
        piece.setdefault("extension", _suffix_of(next(iter(mine))))
        piece["files"] = len(mine)
        piece["size"] = sum(int(n) for _sha, n in mine.values())
        piece["sha256"] = _tree_digest(mine) if len(mine) > 1 else str(next(iter(mine.values()))[0])
    entry["pieces"] = pieces


@dataclass(frozen=True)
class PublishTicket:
    """A claimed publish version number and the directory its files go into."""

    publish_id: str
    number: int
    owner_token: str
    work_version_id: str
    directory: Path
    rel_dir: str
    #: Local work (decision 0014): ``direct`` (files written at the studio), ``staged``
    #: (extracted on this machine, recorded once the package is at the studio) or
    #: ``cached`` (recorded now with ``storage: local``, sent later).
    mode: str = "direct"


@dataclass(frozen=True)
class OutOfDate:
    """``input`` is consumed, but ``current`` is what its publish resolves to now."""

    input: Record
    current: Record | None


class Publishing:
    def __init__(self, ctx: EngineContext, projects):
        self.ctx = ctx
        self.projects = projects
        #: Local work (``tik_manager5.localization.Localizer``), set by the engine; None:
        #: every publish is made at the studio.
        self.local = None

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

    def prepare_publish(
        self, work_version_id: str, principal: Principal, *, local: bool = True
    ) -> PublishTicket:
        """Claim the next publish version number and create its package directory.
        ``local=False`` publishes at the studio whatever this machine's local work says
        (an accepted submission)."""
        self.ctx.authorize(principal, "publish", work_version_id)
        work_version = self.ctx.get(work_version_id, "work_version")
        work = self.ctx.get(work_version.parent_id or "", "work")
        names = self.ctx.work_path_names(work)
        naming.publish_dir(*names)  # a bad name raises before anything is written
        mode, area = "direct", None
        if local and self.local is not None:
            mode, area = self.local.publish_mode(work)  # refuses before the claim
        publish = self._publish_for(principal, work)

        token = new_id()
        claim = self.ctx.claim_next(
            publish.id, token, principal.id, extra={"kind": "publish_version"}
        )
        rel_dir = naming.publish_version_dir(*names, claim.number)
        if mode == "staged" and area is not None:
            directory = area.staging / publish.id / f"v{claim.number:03d}"
        elif mode == "cached" and area is not None:
            directory = area.path(rel_dir)
        else:
            directory = self.ctx.abs_path(rel_dir)
        directory.mkdir(parents=True, exist_ok=True)
        return PublishTicket(
            publish_id=publish.id,
            number=claim.number,
            owner_token=token,
            work_version_id=work_version_id,
            directory=directory,
            rel_dir=rel_dir,
            mode=mode,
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
        thumbnail: str | os.PathLike[str] | None = None,
        snapshot: Mapping[str, Any] | None = None,
    ) -> Record:
        """Hash the package, write its manifest and publish version record, move ``live``.

        ``snapshot`` marks a publish of a work version as it is (TM5-107): ``{source,
        delivery?}``, recorded as ``body.snapshot``.

        Every element keeps what it is (TM5-167): ``extension``, the ``extractor`` that
        made it (from its meta), ``preview`` for a playblast or turntable, and for a
        folder its file count, sequences and pieces (each with its own sha256). The
        manifest also keeps each folder's per-file hash tree. ``thumbnail`` (an image) is
        copied into the package; without one the work version's thumbnail is.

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
        check_notes(self.ctx, notes, "publish")
        publish = self.ctx.get(ticket.publish_id, "publish")
        work_version = self.ctx.get(ticket.work_version_id, "work_version")
        work = self.ctx.get(work_version.parent_id or "", "work")

        # Publish only from a sealed work version (TM5-106): its scene file must still be
        # what was saved, or the publish version's backlink would lie.
        scene_sha = None
        if submission is None:
            scene_sha = current_scene_sha256(self.ctx, work_version)
            recorded = recorded_scene_sha256(self.ctx, work_version)
            if recorded and scene_sha != recorded:
                number = int(work_version.body.get("number", 0))
                raise SceneChanged(
                    f"the scene file of work version v{number:03d} changed after it was "
                    "saved; save a new work version and publish from it"
                )
        elements = list(elements) if elements else elements
        entries, trees = self._hash_elements(ticket, elements)
        roles = [e["role"] for e in entries]
        if entry_role not in roles:
            raise PublishError(f"entry role {entry_role!r} is not one of the elements {roles}")
        sources = publish_inputs(self.ctx.index, work_version, inputs, elements)
        inputs = list(sources)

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
        if inputs:
            body["input_sources"] = sources
        if scene_sha:
            body["work_version_sha256"] = scene_sha
        if snapshot is not None:
            body["snapshot"] = dict(snapshot)
        if workflow is not None:
            body["workflow"] = _workflow_provenance(workflow)
        if validations is not None or checked:
            body["validations"] = checked
        if provenance is not None:
            body["submission"] = provenance
        previews = [e["role"] for e in entries if e.get("preview")]
        if previews:
            body["previews"] = previews
        kept = self._package_thumbnail(ticket, work_version, thumbnail)
        if kept is not None:
            body["thumbnail"], body["thumbnail_sha256"] = kept
        if ticket.mode == "cached":
            body["storage"] = "local"  # write-once: the package is on this machine
        manifest = {
            "schema_version": 1,
            "publish_version_id": publish_version_id,
            "publish_id": publish.id,
            "publish_name": publish.body.get("name", ""),
            **body,
        }
        if trees:
            manifest["files"] = trees
        (ticket.directory / MANIFEST_NAME).write_bytes(canonical.dumps(manifest))
        delivered = None
        if ticket.mode == "staged" and self.local is not None:
            # The whole package, manifest included, reaches the studio verified before
            # anyone can see the record; a failure leaves an abandoned number and no record.
            delivered = self.local.deliver_staged(ticket, entries)
        if self._write_protect():
            # The studio's package (the staged copy on this machine stays the artist's).
            for problem in protect_tree(delivered if delivered is not None else ticket.directory):
                LOG.warning("could not make a published file read-only: %s", problem)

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
        if ticket.mode == "cached":
            LOG.info("v%03d is on this machine: live moves when it is sent", ticket.number)
        elif held:
            LOG.info("v%03d ignored a check: live stays where it is", ticket.number)
        else:
            streams.advance_pointer(
                self.ctx.store, live_pointer(publish.id), record.id, ticket.number, self._number_of
            )
        self.refresh_stable_paths(publish.id)
        if ticket.mode == "staged":
            import shutil

            shutil.rmtree(ticket.directory, ignore_errors=True)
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
        thumbnail: str | os.PathLike[str] | None = None,
        snapshot: Mapping[str, Any] | None = None,
    ) -> Record:
        """``prepare_publish`` then ``commit_publish``; returns the publish version.

        ``elements`` may be a callable (the extractors) that receives the package
        directory, writes into it and returns ``(role, path)`` pairs.
        """
        check_notes(self.ctx, notes, "publish")  # before a number is claimed (TM5-158)
        ticket = self.prepare_publish(work_version_id, principal, local=submission is None)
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
                thumbnail=thumbnail,
                snapshot=snapshot,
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

    def _hash_elements(
        self, ticket: PublishTicket, elements: ElementSpec
    ) -> tuple[list[dict], dict[str, dict[str, list]]]:
        """The element entries of the record, and each folder element's hash tree for the
        manifest (``{role: {relative path: [sha256, size]}}``)."""
        if not elements:
            raise PublishError("a publish version needs at least one element")
        root = Path(os.path.abspath(ticket.directory))
        entries = []
        trees: dict[str, dict[str, list]] = {}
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
            files = None
            if full.is_dir():
                sha, size, files = hash_tree(full)
            else:
                sha, size = hash_file(full)
            entry = {
                "role": role,
                "path": self._package_rel(ticket, full),
                "sha256": sha,
                "size": size,
            }
            info = meta if isinstance(meta, Mapping) else {}
            # What made it and what it is (TM4's .tpub element type and suffix, TM5-167).
            if isinstance(info.get("extractor"), str) and info["extractor"]:
                entry["extractor"] = info["extractor"]
            if info.get("preview", role in PREVIEW_ROLES):
                entry["preview"] = True
            colorspace = info.get("colorspace")
            if isinstance(colorspace, str) and colorspace:
                entry["colorspace"] = colorspace
            if files is None:
                entry["extension"] = full.suffix.lower()
            else:
                entry["bundled"] = True
                kinds = {_suffix_of(rel) for rel in files}
                entry["extension"] = kinds.pop() if len(kinds) == 1 else ""
                entry["files"] = len(files)
                trees[role] = files
                # Frame sequences, scanned once here for every ingest (TM5-166).
                entry.update(describe_folder(full, info or None))
                if pieces:
                    entry["pieces"] = _piece_sequences(pieces, entry)
                _complete_pieces(entry, files)
            entries.append(entry)
        return entries, trees

    def _package_thumbnail(self, ticket, work_version: Record, thumbnail) -> tuple[str, str] | None:
        """Copy the publish's thumbnail into its package: ``(project path, sha256)``, or
        None when there is none. A thumbnail never fails a publish."""
        import shutil

        source = Path(thumbnail) if thumbnail else None
        if source is None and work_version.body.get("thumbnail"):
            source = self.ctx.abs_path(work_version.body["thumbnail"])
        if source is None or not source.is_file():
            return None
        target = Path(ticket.directory) / ("thumbnail" + (source.suffix.lower() or ".jpg"))
        try:
            if source.resolve() != target.resolve():
                shutil.copyfile(source, target)
            sha, _size = hash_file(target)
        except OSError as exc:
            LOG.warning("could not keep the publish thumbnail: %s", exc)
            return None
        return self._package_rel(ticket, target), sha

    def _package_rel(self, ticket: PublishTicket, path: Path) -> str:
        """A path in the package as the record keeps it: project-relative, also while the
        package is on this machine (staged or cached)."""
        if ticket.mode == "direct":
            return self.ctx.rel_path(path)
        root = Path(os.path.abspath(ticket.directory))
        inside = Path(os.path.abspath(path)).relative_to(root).as_posix()
        return ticket.rel_dir if inside == "." else f"{ticket.rel_dir}/{inside}"

    def unsent(self, record: Record) -> bool:
        """A cached publish version whose package is not at the studio yet (decision
        0014): live does not move to it, Set Live and Promote refuse it."""
        if record.body.get("storage") != "local":
            return False
        value = self.ctx.index.value(record.id, "storage")
        return not (isinstance(value, Mapping) and value.get("state") == "origin")

    def _number_of(self, record_id: str) -> int | None:
        # SchemaTooNew (a newer TM5's version) propagates: advance_pointer then leaves
        # the pointer alone instead of reading "number unknown" and moving it back.
        record = find_known(self.ctx.index, record_id)
        try:
            return None if record is None else int(record.body["number"])
        except (KeyError, TypeError, ValueError):
            return None

    def verify(self, publish_version_id: str, principal: Principal) -> list[str]:
        """Re-hash a package against its record and manifest. Returns the problems found."""
        self.ctx.authorize(principal, "read_files", publish_version_id)
        record = self.ctx.get(publish_version_id, "publish_version")
        problems = []
        # Read where this machine holds the package: a cached (unsent) one is only here.
        manifest_path = self.ctx.file_path(
            record, f"{self._package_rel_dir(record)}/{MANIFEST_NAME}"
        )
        # A folder's hash tree, by element index: each folder is read once.
        trees_now: dict[int, tuple[str, dict[str, Any]]] = {}
        for index, element in enumerate(record.body.get("elements", [])):
            path = self.ctx.file_path(record, element["path"])
            if not (path.is_dir() if element.get("bundled") else path.is_file()):
                problems.append(f"{element['role']}: {element['path']} is missing")
                continue
            if element.get("bundled"):
                sha, size, files = hash_tree(path)
                trees_now[index] = (sha, files)
            else:
                sha, size = hash_file(path)
            if sha != element["sha256"] or size != element["size"]:
                problems.append(f"{element['role']}: {element['path']} does not match its hash")
        try:
            manifest = canonical.loads(manifest_path.read_bytes())
        except (OSError, ValueError):
            manifest = None
            problems.append(f"{MANIFEST_NAME} is missing or unreadable")
        # A folder that changed: the manifest's hash tree names the files (TM5-167).
        trees = (manifest or {}).get("files") or {}
        for index, element in enumerate(record.body.get("elements", [])):
            tree = trees.get(element["role"])
            path = self.ctx.file_path(record, element["path"])
            if not tree or not path.is_dir():
                continue
            if index in trees_now:
                sha, now = trees_now[index]
            else:
                sha, _size, now = hash_tree(path)
            if sha == element["sha256"]:
                continue
            for rel in sorted(set(tree) | set(now)):
                if rel not in now:
                    problems.append(f"{element['role']}: {rel} is missing")
                elif rel not in tree:
                    problems.append(f"{element['role']}: {rel} was added")
                elif list(now[rel]) != list(tree[rel]):
                    problems.append(f"{element['role']}: {rel} does not match its hash")
        thumb = record.body.get("thumbnail")
        if thumb and record.body.get("thumbnail_sha256"):
            path = self.ctx.file_path(record, thumb)
            if not path.is_file() or hash_file(path)[0] != record.body["thumbnail_sha256"]:
                problems.append(f"thumbnail: {thumb} is missing or changed")
        if manifest is not None:
            if manifest.get("publish_version_id") != record.id or manifest.get(
                "elements"
            ) != record.body.get("elements"):
                problems.append(f"{MANIFEST_NAME} does not match the publish version record")
        return problems

    def package_dir(self, publish_version: Record) -> Path:
        """Absolute package directory of a publish version record."""
        return self.ctx.abs_path(self._package_rel_dir(publish_version))

    def _package_rel_dir(self, publish_version: Record) -> str:
        """Project-relative package directory of a publish version record."""
        publish = self.ctx.get(publish_version.parent_id or "", "publish")
        work = self.ctx.get(publish.parent_id or "", "work")
        return naming.publish_version_dir(
            *self.ctx.work_path_names(work), int(publish_version.body["number"])
        )

    # Live and promoted -----------------------------------------------------
    def promote(self, publish_version_id: str, principal: Principal, reason: str = "") -> Record:
        """Make this the promoted publish version of its publish (TM4's Promote, which only
        an admin could do; here the ``promote`` capability). A ``promoted`` annotation on
        the publish says who, from which machine and why, before ``promoted/<publish_id>``
        moves; the pointer is a cache ``repair_pointers`` rebuilds from it."""
        self.ctx.authorize(principal, "promote_publish_version", publish_version_id)
        record = self._pointable(publish_version_id)
        self._move(principal, record, "promoted", promoted_pointer, reason)
        self.refresh_stable_paths(record.parent_id or "")
        return record

    def set_live(self, publish_version_id: str, principal: Principal, reason: str = "") -> Record:
        """Point ``live/<publish_id>`` at this publish version, forward or back (TM4's
        Set Live), after a ``live_set`` annotation records who did it. The next publish
        moves it forward to the new publish version again."""
        self.ctx.authorize(principal, "set_live_publish_version", publish_version_id)
        record = self._pointable(publish_version_id)
        self._move(principal, record, "live_set", live_pointer, reason)
        self.refresh_stable_paths(record.parent_id or "")
        return record

    def _move(
        self,
        principal: Principal,
        record: Record,
        field: str,
        pointer: Callable[[str], str],
        reason: str,
    ) -> None:
        publish_id = record.parent_id or ""
        self.ctx.index.refresh()  # the floor covers what other machines committed
        current = self.ctx.store.read_pointer(pointer(publish_id))
        if current is not None and current.value == record.id:
            return
        numbers = [
            int(r.body["number"])
            for r in self.ctx.index.publish_versions(publish_id)
            if not self.unsent(r)
        ]
        value = {
            "publish_version_id": record.id,
            "number": int(record.body["number"]),
            # Publish versions numbered above this reached the studio after it (numbers
            # are claimed in order; a cached one not yet sent moves live on when it is,
            # as send does), so a rebuilt live pointer moves on to them.
            "latest_number": max(numbers, default=0),
            "reason": str(reason or ""),
        }
        action = "promote_publish_version" if field == "promoted" else "set_live_publish_version"
        self.projects.annotate(principal, publish_id, field, value, reserved=True, action=action)
        self._point_at(pointer, record.id)

    def _write_protect(self) -> bool:
        try:
            return bool(self.ctx.shared_setting("publish", "write_protect"))
        except Exception:  # noqa: BLE001 - a setting that cannot be read keeps the default
            return True

    def expected_pointers(self, publish_id: str) -> dict[str, str | None]:
        """What ``live/`` and ``promoted/`` should name, from the attributed annotations:
        the latest ``promoted``; the latest ``live_set``, or a publish version published
        after it that moved live on (``auto_live``), else the highest one. None: no
        opinion (nothing promoted, or no publish version)."""
        out: dict[str, str | None] = {"live": None, "promoted": None}
        promoted = self.ctx.index.value(publish_id, "promoted")
        if isinstance(promoted, Mapping):
            found = self._valid(str(promoted.get("publish_version_id") or ""), publish_id)
            out["promoted"] = found.id if found is not None else None
        versions = self.ctx.index.publish_versions(publish_id)
        live_set = self.ctx.index.value(publish_id, "live_set")
        floor = 0
        if isinstance(live_set, Mapping):
            found = self._valid(str(live_set.get("publish_version_id") or ""), publish_id)
            if found is not None:
                out["live"] = found.id
                floor = int(live_set.get("latest_number") or 0)
        clean_only = self._setting("auto_live") == "clean"
        for version in versions:  # ordered by claimed number
            if int(version.body["number"]) <= floor:
                continue
            if self.unsent(version):
                continue  # a cached publish version moves live only once sent (0014)
            held = clean_only and out["live"] is not None and _ignored_a_check(version)
            if not held:
                out["live"] = version.id
        return out

    def repair_pointers(
        self,
        publish_id: str,
        *,
        dry_run: bool = False,
        branches: Iterable[str] = ("live", "promoted"),
    ) -> list[str]:
        """Move ``live/`` and ``promoted/`` back to what the annotations say (a pointer a
        sync folder lost or reverted). Returns one line per pointer it moved (or would)."""
        moved = []
        wanted = set(branches)
        for branch, pointer in (("live", live_pointer), ("promoted", promoted_pointer)):
            if branch not in wanted:
                continue
            want = self.expected_pointers(publish_id)[branch]
            if want is None:
                continue
            current = self.ctx.store.read_pointer(pointer(publish_id))
            if current is not None and current.value == want:
                continue
            record = self.ctx.index.get(want)
            was = current.value if current is not None else "nothing"
            moved.append(
                f"{pointer(publish_id)}: {was} -> v{int(record.body['number']):03d} ({want})"
            )
            if not dry_run:
                self._point_at(pointer, want)
        if moved and not dry_run:
            self.refresh_stable_paths(publish_id)
        return moved

    def _setting(self, key: str) -> Any:
        try:
            return self.ctx.shared_setting("publish", key)
        except Exception:  # noqa: BLE001
            return None

    def _valid(self, publish_version_id: str, publish_id: str) -> Record | None:
        record = self.ctx.index.find(publish_version_id) if publish_version_id else None
        if (
            record is None
            or record.kind != "publish_version"
            or record.parent_id != publish_id
            or self.ctx.index.is_deleted(record.id)
        ):
            return None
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
        # Publish versions whose hard links this call removes or tries to (None: one it
        # cannot name).
        unlinked: set[str | None] = set()

        def removing(current: dict[str, Any] | None) -> None:
            unlinked.add(str((current or {}).get("publish_version_id") or "") or None)

        def remove(branch: str, current: dict[str, Any] | None) -> None:
            # Recorded before the removal: one that fails partway (a file held open) has
            # already made some links writable.
            if (folder / sp.BRANCH_FOLDERS[branch] / sp.STABLE_FILE).is_file():
                removing(current)
            sp.remove_stable_folder(folder, branch)

        for branch, pointer in (("live", live_pointer), ("promoted", promoted_pointer)):
            try:
                current = sp.read_stable(folder, branch)
                if branch not in wanted:
                    remove(branch, current)
                    continue
                record = self._pointed(pointer(publish_id), publish_id)
                if record is None and branch == "live":  # as resolve: the highest one
                    found = [
                        r for r in self.ctx.index.publish_versions(publish_id) if not self.unsent(r)
                    ]
                    record = max(found, key=lambda r: int(r.body["number"]), default=None)
                if record is None:
                    remove(branch, current)
                    continue
                if current and current.get("publish_version_id") == record.id:
                    continue
                # The old folder is swapped out and removed; only a failed write removes
                # the new one, which links ``record``'s files (a successful one removes
                # none of them, so its package is not walked again).
                if (folder / sp.BRANCH_FOLDERS[branch]).exists():
                    removing(current)
                try:
                    sp.write_stable_folder(
                        folder,
                        branch,
                        record,
                        self.ctx.abs_path,
                        publish.body.get("name", ""),
                        # Imported from TM4: keep the names its scenes reference.
                        tm4_names=bool(publish.meta.get("tm4")),
                    )
                except BaseException:
                    unlinked.add(record.id)
                    raise
            except Exception as exc:  # a file held open (Windows), a share gone away
                LOG.warning("could not refresh %s of %s: %s", branch, publish_id, exc)
                problems.append(f"{sp.BRANCH_FOLDERS[branch]}: {exc}")
        if self._write_protect() and unlinked:
            # Removing a hard link to a read-only file makes Windows clear the attribute,
            # which every link shares: protect the packages whose links were removed again
            # (all of them when a removed folder did not say which it held).
            # Deleted ones too: a deleted version's links go when live drops off it.
            for version in self.ctx.index.publish_versions(publish_id, include_deleted=True):
                if None not in unlinked and version.id not in unlinked:
                    continue
                try:
                    problems.extend(protect_tree(self.package_dir(version)))
                except Exception as exc:  # noqa: BLE001
                    problems.append(f"protect v{int(version.body['number']):03d}: {exc}")
        return problems

    def _pointable(self, publish_version_id: str) -> Record:
        record = self.ctx.get(publish_version_id, "publish_version")
        if self.ctx.index.is_deleted(record.id):
            raise PublishError(f"publish version v{int(record.body['number']):03d} is deleted")
        if self.ctx.index.is_deleted(record.parent_id or ""):
            raise PublishError(f"the publish of v{int(record.body['number']):03d} is deleted")
        if self.unsent(record):
            raise PublishError(
                f"publish version v{int(record.body['number']):03d} is only on "
                f"{record.host or 'another machine'}; send it to the studio first"
            )
        return record

    def _point_at(self, pointer: Callable[[str], str], publish_version_id: str) -> Record:
        record = self._pointable(publish_version_id)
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
        refresh: bool = True,
    ) -> Record | None:
        """The publish version consumers get: ``pinned_number`` if given, else by ``via``.

        ``via="live"``: the live pointer when it names a publish version of this
        publish that is not deleted, otherwise the highest-numbered one that is
        not deleted. ``via="promoted"``: the promoted publish version, or None
        when none is promoted (or it was deleted since). ``refresh=False`` skips
        catching the index up, for a caller that just did (one refresh for many
        resolves).
        """
        if via not in RESOLVE_VIA:
            raise ValueError(f"via must be one of {RESOLVE_VIA}")
        self.ctx.authorize(principal, "read", publish_id)
        self.ctx.get(publish_id, "publish")
        if refresh:
            self.ctx.index.refresh()
        return self._resolve_current(publish_id, pinned_number, via=via)

    def _resolve_current(
        self, publish_id: str, pinned_number: int | None = None, *, via: str = "live"
    ) -> Record | None:
        """``resolve`` from the index as it is: no refresh, no authorization (the caller
        refreshed and checked once for many lookups). The pointer is still read."""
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
        # A cached publish version not sent yet is only for the machine that holds it.
        live = [
            r
            for r in self.ctx.index.publish_versions(publish_id)
            if not (self.unsent(r) and not same_host(r.host, self.ctx.host))
        ]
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
        for input_id in tracked_inputs(self.ctx.index, record):
            found = self.ctx.index.find(input_id)
            if found is not None and found.kind == "publish_version":
                out.append(found)
        return out

    def out_of_date(
        self,
        record_id: str,
        principal: Principal,
        *,
        live: dict[str, Record | None] | None = None,
    ) -> list[OutOfDate]:
        """Inputs of ``record_id`` that are not their publish's current live publish version
        (or, for a work version brought in unprotected, its work's newest).

        The index is refreshed once, before the first publish is resolved, and each
        input publish's live pointer read once. ``live``: a dict shared by the calls of
        one listing, which keeps the publish versions resolved so far; once it holds one,
        the listing has refreshed."""
        if live is None:
            live = {}
        refreshed = bool(live)
        stale = []
        for used in self.inputs_of(record_id, principal):
            publish_id = used.parent_id or ""
            self.ctx.authorize(principal, "read", publish_id)
            self.ctx.get(publish_id, "publish")
            if publish_id not in live:
                if not refreshed:
                    self.ctx.index.refresh()
                    refreshed = True
                live[publish_id] = self._resolve_current(publish_id)
            current = live[publish_id]
            if current is None or current.id != used.id:
                stale.append(OutOfDate(input=used, current=current))
        # Work versions brought in unprotected (TM5-166): behind when their work moved on.
        for input_id in tracked_inputs(self.ctx.index, self.ctx.get(record_id)):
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
