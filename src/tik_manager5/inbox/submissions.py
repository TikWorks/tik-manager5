"""Submissions: an external seat's publish, held in the studio's inbox (decision 0007).

A freelancer never publishes. Their publish is a **submission**: a write-once
``submission`` record under the work version it was made from, and its files, held in the
inbox folder of the project's metadata root, outside the project tree::

    <metadata root>/inbox/<submission id>/package/<role>/<file name>

Its state is an ``ingest`` annotation on the record (the latest change wins, decision
0003), written only by this package:

``submitted``
    The record exists (no ``ingest`` annotation yet).
``quarantined``
    The files were checked against the hashes the seat sent and are held. Where a
    submission arrives through the gateway this is written at once: quarantine is the
    default. A failed validation leaves it quarantined, with the report.
``validated``
    The project's publish workflow (decision 0006) ran over it on a studio machine and
    passed (``tik_manager5.inbox.validation``).
``live``
    Accepted: the files went through the engine's normal publish path into a publish
    version, which records ``body.submission`` (who submitted it). Final.
``rejected``
    Turned down, with a reason the seat sees. Final.

Validating, accepting and rejecting need ``publish`` on the submission; submitting needs
``submit`` on the work version, which must be the submitter's own.
"""

from __future__ import annotations

import os
import re
import shutil
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from tik_manager5.core.annotations import INGEST_STATES
from tik_manager5.core.errors import TikError
from tik_manager5.core.ids import is_id, new_id
from tik_manager5.core.iters import zip_equal
from tik_manager5.core.records import Record
from tik_manager5.engine import Engine
from tik_manager5.engine.errors import WrongKind
from tik_manager5.engine.publishing import hash_file

__all__ = [
    "INBOX_DIR",
    "PACKAGE_DIR",
    "FINAL_STATES",
    "SubmissionError",
    "SubmittedFile",
    "IngestState",
    "Submission",
    "inbox_root",
    "submission_dir",
    "submit",
    "get_submission",
    "list_submissions",
    "find_submission",
    "accept",
    "reject",
    "write_state",
]

INBOX_DIR = "inbox"
PACKAGE_DIR = "package"
FINAL_STATES = ("live", "rejected")

_ROLE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]{0,63}$")
_BAD_NAME = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


class SubmissionError(TikError):
    """A submission cannot be made, validated, accepted or rejected (the message says why)."""


@dataclass(frozen=True)
class SubmittedFile:
    """One element of a submission: its role, the file, the name it keeps, and the
    SHA-256 the seat computed (checked when given)."""

    role: str
    path: Path
    name: str = ""
    sha256: str | None = None


@dataclass(frozen=True)
class IngestState:
    """A submission's resolved state, and what the annotation that set it says."""

    state: str = "submitted"
    by: str = ""
    reason: str = ""
    validation: dict[str, Any] | None = None
    publish_version_id: str | None = None
    annotation_id: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "state": self.state,
            "by": self.by,
            "reason": self.reason,
            "validation": self.validation,
            "publish_version_id": self.publish_version_id,
            "annotation_id": self.annotation_id,
        }


@dataclass(frozen=True)
class Submission:
    record: Record
    ingest: IngestState = field(default_factory=IngestState)

    @property
    def id(self) -> str:
        return self.record.id

    @property
    def state(self) -> str:
        return self.ingest.state

    @property
    def principal_id(self) -> str:
        return str(self.record.body.get("principal_id", ""))

    @property
    def work_version_id(self) -> str:
        return str(self.record.body.get("work_version_id", ""))

    def to_dict(self) -> dict[str, Any]:
        return {"record": self.record.to_dict(), **self.ingest.to_dict()}


# Where the files are -------------------------------------------------------------------
def inbox_root(engine: Engine) -> Path:
    """``<metadata root>/inbox``: the store's folder, else ``<project root>/.tik``."""
    root = getattr(engine.store, "root", None)
    if root is None:
        root = Path(engine.project_root) / ".tik"
    return Path(root) / INBOX_DIR


def submission_dir(engine: Engine, submission_id: str) -> Path:
    if not is_id(submission_id):
        raise SubmissionError(f"{submission_id!r} is not a submission id")
    return inbox_root(engine) / submission_id


def element_path(engine: Engine, record: Record, element: dict[str, Any]) -> Path:
    """The absolute path of one element of a submission; never outside its folder."""
    base = submission_dir(engine, record.id).resolve()
    path = (base / str(element.get("path", ""))).resolve()
    if not path.is_relative_to(base):
        raise SubmissionError(f"element {element.get('role')!r} points outside its submission")
    return path


def _file_name(item: SubmittedFile) -> str:
    name = (item.name or Path(item.path).name).strip()
    if (
        not name
        or name in (".", "..")
        or _BAD_NAME.search(name)
        or name.endswith((".", " "))
        or len(name) > 200
    ):
        raise SubmissionError(f"element {item.role!r}: {name!r} is not a usable file name")
    return name


# Submitting ------------------------------------------------------------------------------
def submit(
    engine: Engine,
    work_version_id: str,
    files: Sequence[SubmittedFile],
    entry: str,
    *,
    inputs: Iterable[str] | None = None,
    notes: str = "",
    move: bool = False,
    service: Engine | None = None,
) -> Submission:
    """Hold ``files`` in the inbox as a submission of ``work_version_id``; returns it
    quarantined.

    ``engine`` acts as the submitter (``create_submission`` on the work version, which must
    be theirs). ``service`` writes the ``quarantined`` state when the submitter may not
    (the gateway passes its own engine). ``move`` moves the files instead of copying them
    (the gateway's staged uploads). Nothing is written when a check fails, and moved files
    go back where they were, so a retry finds them.
    """
    engine.authorize("create_submission", work_version_id)
    engine.refresh()
    work_version = engine.ctx.get(work_version_id, "work_version")
    principal = engine.principal
    if work_version.body.get("author") != principal.id:
        raise SubmissionError("only the author of a work version can submit it")
    work = engine.ctx.get(work_version.parent_id or "", "work")
    for record_id in engine.index.lineage(work_version.id):
        if engine.index.is_deleted(record_id):
            kind = engine.index.get(record_id).kind.replace("_", " ")
            raise SubmissionError(f"the {kind} {engine.index.label(record_id)!r} is deleted")
    if not files:
        raise SubmissionError("a submission needs at least one file")
    roles = [f.role for f in files]
    for role in roles:
        if not isinstance(role, str) or not _ROLE.match(role):
            raise SubmissionError(f"{role!r} is not a usable element role")
    if len(set(roles)) != len(roles):
        raise SubmissionError("element roles must be unique")
    if entry not in roles:
        raise SubmissionError(f"entry role {entry!r} is not one of the elements {roles}")
    names = [_file_name(f) for f in files]
    for item in files:
        if not Path(item.path).is_file():
            raise SubmissionError(f"element {item.role!r}: {item.path} is not a file")
    refs = list(dict.fromkeys(work_version.body.get("inputs") or () if inputs is None else inputs))
    for ref in refs:
        found = engine.index.find(ref) if isinstance(ref, str) else None
        if found is None or found.kind != "publish_version":
            raise SubmissionError(f"input {ref} is not a publish version of this project")

    submission_id = new_id()
    base = submission_dir(engine, submission_id)
    base.mkdir(parents=True, exist_ok=False)
    moved: list[tuple[Path, Path]] = []
    try:
        elements = []
        for item, name in zip_equal(files, names):
            target = base / PACKAGE_DIR / item.role / name
            target.parent.mkdir(parents=True, exist_ok=True)
            if move:
                shutil.move(str(item.path), target)
                moved.append((Path(item.path), target))
            else:
                shutil.copyfile(item.path, target)
            sha, size = hash_file(target)
            if item.sha256 is not None and item.sha256.lower() != sha:
                raise SubmissionError(
                    f"element {item.role!r} arrived damaged: its SHA-256 does not match"
                )
            elements.append(
                {
                    "role": item.role,
                    "name": name,
                    "path": target.relative_to(base).as_posix(),
                    "sha256": sha,
                    "size": size,
                }
            )
        body = {
            "principal_id": principal.id,
            "work_version_id": work_version.id,
            "work_id": work.id,
            "entry": entry,
            "elements": elements,
            "inputs": refs,
            "notes": str(notes or ""),
            "dcc": work.body.get("dcc", ""),
            "dcc_version": work_version.body.get("dcc_version", ""),
        }
        record = engine.ctx.write(
            Record.new("submission", work_version.id, principal.id, body, id=submission_id)
        )
    except BaseException:
        for source, target in reversed(moved):
            try:
                shutil.move(str(target), str(source))
            except OSError:
                pass
        shutil.rmtree(base, ignore_errors=True)
        raise
    writer = service or engine
    writer.refresh()
    write_state(writer, record.id, "quarantined", reason="held for validation")
    return get_submission(writer, record.id)


# Reading ---------------------------------------------------------------------------------
def _ingest(engine: Engine, record: Record) -> IngestState:
    index = engine.index
    for pv in index.publish_versions_of_work_version(record.body.get("work_version_id", "")):
        provenance = pv.body.get("submission")
        if isinstance(provenance, dict) and provenance.get("id") == record.id:
            current = index.current(record.id, "ingest")
            value = current.body.get("value") if current is not None else {}
            value = value if isinstance(value, dict) else {}
            return IngestState(
                state="live",
                by=str(provenance.get("accepted_by") or pv.created_by),
                validation=value.get("validation"),
                publish_version_id=pv.id,
                annotation_id=current.id if current is not None else None,
            )
    current = index.current(record.id, "ingest")
    if current is None:
        return IngestState()
    value = current.body.get("value")
    if not isinstance(value, dict) or value.get("state") not in INGEST_STATES:
        return IngestState(annotation_id=current.id)
    return IngestState(
        state=value["state"],
        by=str(value.get("by") or current.created_by),
        reason=str(value.get("reason") or ""),
        validation=value.get("validation") if isinstance(value.get("validation"), dict) else None,
        publish_version_id=value.get("publish_version_id"),
        annotation_id=current.id,
    )


def get_submission(engine: Engine, submission_id: str) -> Submission:
    engine.authorize("read", submission_id)
    record = engine.ctx.get(submission_id)
    if record.kind != "submission":
        raise WrongKind(f"{submission_id} is a {record.kind}, expected a submission")
    return Submission(record, _ingest(engine, record))


def list_submissions(
    engine: Engine,
    *,
    states: Iterable[str] | None = None,
    principal_id: str | None = None,
) -> list[Submission]:
    """Submissions the engine's principal may read, oldest first (by id), optionally only
    those in ``states`` or from one principal."""
    engine.refresh()
    wanted = set(states) if states is not None else None
    out = []
    for record in sorted(engine.index.records("submission"), key=lambda r: r.id):
        if principal_id is not None and record.body.get("principal_id") != principal_id:
            continue
        if not engine.ctx.policy.allows(engine.principal, "read_meta", record.id):
            continue
        submission = Submission(record, _ingest(engine, record))
        if wanted is None or submission.state in wanted:
            out.append(submission)
    return out


def find_submission(engine: Engine, ref: str) -> Submission:
    """A submission by id, or by a unique prefix of its id (as ``tik inbox list`` shows)."""
    ref = ref.strip()
    if is_id(ref):
        return get_submission(engine, ref)
    engine.refresh()
    found = [r for r in engine.index.records("submission") if r.id.startswith(ref)] if ref else []
    if not found:
        raise SubmissionError(f"no submission {ref!r}")
    if len(found) > 1:
        raise SubmissionError(f"{ref!r} names {len(found)} submissions; give more of the id")
    return get_submission(engine, found[0].id)


# State changes ---------------------------------------------------------------------------
def write_state(engine: Engine, submission_id: str, state: str, **fields: Any) -> Record:
    """Write the submission's ``ingest`` annotation (``annotate.ingest``: ``publish``)."""
    value = {"state": state, "by": engine.principal.id}
    value.update({k: v for k, v in fields.items() if v is not None})
    return engine.projects.annotate(engine.principal, submission_id, "ingest", value, reserved=True)


def _open_for_change(engine: Engine, submission_id: str) -> Submission:
    engine.authorize("annotate.ingest", submission_id)
    engine.refresh()
    submission = get_submission(engine, submission_id)
    if submission.state in FINAL_STATES:
        raise SubmissionError(f"the submission is {submission.state} already")
    return submission


def check_files(engine: Engine, submission: Submission) -> list[str]:
    """Problems with the held files: missing, or not matching the hashes recorded."""
    problems = []
    for element in submission.record.body.get("elements") or ():
        try:
            path = element_path(engine, submission.record, element)
        except SubmissionError as exc:
            problems.append(str(exc))
            continue
        if not path.is_file():
            problems.append(f"{element.get('role')}: {element.get('path')} is missing")
            continue
        sha, size = hash_file(path)
        if sha != element.get("sha256") or size != element.get("size"):
            problems.append(f"{element.get('role')}: {element.get('path')} was changed")
    return problems


def accept(engine: Engine, submission_id: str, *, notes: str | None = None) -> Record:
    """Publish a validated submission through the engine's normal publish path; returns
    the new publish version, which records who submitted it (``body.submission``).

    Refused unless the submission is ``validated`` and its files are still the ones the
    validation checked.
    """
    submission = _open_for_change(engine, submission_id)
    if submission.state != "validated":
        raise SubmissionError(
            f"the submission is {submission.state}: validate it before accepting it"
        )
    record = submission.record
    problems = check_files(engine, submission)
    validated = (submission.ingest.validation or {}).get("files") or {}
    current = {e["role"]: e["sha256"] for e in record.body.get("elements") or ()}
    if validated != current:
        problems.append("the files are not the ones that were validated")
    if problems:
        raise SubmissionError("cannot accept: " + "; ".join(problems))

    principal_record = engine.index.find(submission.principal_id)
    provenance = {
        "id": record.id,
        "submitted_by": submission.principal_id,
        "submitted_by_name": (
            principal_record.body.get("name", "") if principal_record is not None else ""
        ),
        "accepted_by": engine.principal.id,
        "validated_by": submission.ingest.by,
    }
    elements = list(record.body.get("elements") or ())

    def copy_package(directory: Path) -> list[tuple[str, Path]]:
        out = []
        taken: set[str] = set()
        for element in elements:
            name = str(element["name"])
            if name.casefold() in taken:
                renamed = f"{element['role']}_{name}"
                stem, suffix = os.path.splitext(renamed)
                count = 2
                while renamed.casefold() in taken:
                    renamed = f"{stem}_{count}{suffix}"
                    count += 1
                name = renamed
            taken.add(name.casefold())
            target = directory / name
            shutil.copyfile(element_path(engine, record, element), target)
            out.append((str(element["role"]), target))
        return out

    validation = submission.ingest.validation or {}
    workflow = validation.get("workflow")
    if not (isinstance(workflow, dict) and workflow.get("name") and workflow.get("hash")):
        workflow = None
    publish_version = engine.publish(
        submission.work_version_id,
        copy_package,
        str(record.body.get("entry", "")),
        inputs=list(record.body.get("inputs") or ()),
        notes=str(record.body.get("notes", "")) if notes is None else notes,
        workflow=workflow,
        submission=provenance,
    )
    write_state(
        engine,
        record.id,
        "live",
        publish_version_id=publish_version.id,
        validation=submission.ingest.validation,
    )
    return publish_version


def reject(engine: Engine, submission_id: str, reason: str) -> Submission:
    """Turn a submission down. The reason is shown to the seat; its files stay held."""
    if not isinstance(reason, str) or not reason.strip():
        raise SubmissionError("give a reason: the seat sees it")
    submission = _open_for_change(engine, submission_id)
    write_state(engine, submission.id, "rejected", reason=reason.strip())
    return get_submission(engine, submission.id)
