"""Products and publishes.

A publish is a package: a directory of element files plus a ``manifest.json``
listing every file's role, path, size and SHA-256. The flow is two-phase so the
DCC's extractors write straight into the package directory:

1. ``prepare_publish`` finds or creates the product, claims the next publish
   number in its stream and hands back the target directory;
2. the extractors write their files there;
3. ``commit_publish`` hashes every file, writes ``manifest.json``, writes the
   publish record, promotes the claim and moves ``live/<product_id>`` forward.

A prepared publish whose extraction fails is released with ``abandon_publish``:
its claim is marked ``abandoned`` by its owner. One that is never committed nor
released is derived abandoned by readers later. Either way its number is never
reused. A work version referenced by a publish is frozen.
"""

from __future__ import annotations

import hashlib
import logging
import os
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path

from tik.core import canonical
from tik.core.errors import RecordNotFound, TikError
from tik.core.ids import new_id
from tik.core.records import Record
from tik.engine import naming, streams
from tik.engine.auth import Principal
from tik.engine.context import EngineContext
from tik.engine.errors import PublishError, WrongKind
from tik.store.port import Claim

__all__ = [
    "MANIFEST_NAME",
    "PublishTicket",
    "OutOfDate",
    "Publishing",
    "hash_file",
    "live_pointer",
]

LOG = logging.getLogger(__name__)

MANIFEST_NAME = "manifest.json"
_CHUNK = 1024 * 1024

ElementSpec = Sequence[tuple[str, "str | os.PathLike[str]"]]


def live_pointer(product_id: str) -> str:
    return f"live/{product_id}"


def hash_file(path: str | os.PathLike[str]) -> tuple[str, int]:
    """(sha256 hex, size in bytes), read in 1 MiB chunks."""
    digest = hashlib.sha256()
    size = 0
    with open(path, "rb") as handle:
        while chunk := handle.read(_CHUNK):
            digest.update(chunk)
            size += len(chunk)
    return digest.hexdigest(), size


@dataclass(frozen=True)
class PublishTicket:
    """A claimed publish number and the directory its files go into."""

    product_id: str
    number: int
    owner_token: str
    work_version_id: str
    directory: Path
    rel_dir: str


@dataclass(frozen=True)
class OutOfDate:
    """``input`` is consumed, but ``current`` is what its product resolves to now."""

    input: Record
    current: Record | None


class Publishing:
    def __init__(self, ctx: EngineContext, projects):
        self.ctx = ctx
        self.projects = projects

    # Products ------------------------------------------------------------
    def find_product(self, task_id: str, name: str) -> Record | None:
        key = naming.collision_key(name)
        for product in self.ctx.index.children(task_id, "product", include_deleted=True):
            if naming.collision_key(product.body.get("name", "")) == key:
                return product
        return None

    def _product_for(
        self, principal: Principal, task_id: str, name: str, product_type: str
    ) -> Record:
        product = self.find_product(task_id, name)
        if product is None:
            return self.projects.create_product(principal, task_id, name, product_type)
        if product.body.get("product_type") != product_type:
            raise PublishError(
                f"product {product.body.get('name')!r} is a {product.body.get('product_type')}, "
                f"not a {product_type}"
            )
        if self.ctx.index.is_deleted(product.id):
            raise PublishError(f"product {product.body.get('name')!r} is deleted; revive it first")
        return product

    # Publish -------------------------------------------------------------
    def prepare_publish(
        self, work_version_id: str, principal: Principal, product_name: str, product_type: str
    ) -> PublishTicket:
        """Claim the next publish number and create the package directory for extractors."""
        self.ctx.authorize(principal, "publish", work_version_id)
        version = self.ctx.get(work_version_id, "version")
        work = self.ctx.get(version.parent_id or "", "work")
        task = self.ctx.get(work.parent_id or "", "task")
        product = self._product_for(principal, task.id, product_name, product_type)
        folders, task_name, step = self.ctx.task_path_names(task)

        token = new_id()
        claim = streams.claim_next(
            self.ctx.store,
            product.id,
            token,
            principal.id,
            extra={"kind": "publish"},
            host=self.ctx.host,
        )
        rel_dir = naming.publish_dir(
            folders, task_name, step, product.body.get("name", ""), claim.number
        )
        directory = self.ctx.abs_path(rel_dir)
        directory.mkdir(parents=True, exist_ok=True)
        return PublishTicket(
            product_id=product.id,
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
    ) -> Record:
        """Hash the package, write its manifest and publish record, move ``live`` forward.

        ``elements`` are ``(role, path)`` pairs; a relative path is relative to the
        package directory, and every file must be inside it. ``inputs`` defaults
        to the work version's inputs.
        """
        self.ctx.authorize(principal, "publish", ticket.product_id)
        product = self.ctx.get(ticket.product_id, "product")
        version = self.ctx.get(ticket.work_version_id, "version")
        work = self.ctx.get(version.parent_id or "", "work")

        entries = self._hash_elements(ticket, elements)
        roles = [e["role"] for e in entries]
        if entry_role not in roles:
            raise PublishError(f"entry role {entry_role!r} is not one of the elements {roles}")
        inputs = list(dict.fromkeys(version.body.get("inputs", []) if inputs is None else inputs))

        publish_id = new_id()
        body = {
            "number": ticket.number,
            "author": principal.id,
            "work_version_id": version.id,
            "entry": entry_role,
            "elements": entries,
            "inputs": inputs,
            "notes": notes,
            "dcc": work.body.get("dcc", ""),
            "dcc_version": version.body.get("dcc_version", ""),
        }
        manifest = {
            "schema_version": 1,
            "publish_id": publish_id,
            "product_id": product.id,
            "product_name": product.body.get("name", ""),
            "product_type": product.body.get("product_type", ""),
            **body,
        }
        (ticket.directory / MANIFEST_NAME).write_bytes(canonical.dumps(manifest))

        record = self.ctx.write(
            Record.new("publish", product.id, principal.id, body, id=publish_id)
        )
        self.ctx.store.promote_claim(product.id, ticket.number, ticket.owner_token, record.id)
        streams.advance_pointer(
            self.ctx.store, live_pointer(product.id), record.id, ticket.number, self._number_of
        )
        return record

    def publish(
        self,
        work_version_id: str,
        principal: Principal,
        product_name: str,
        product_type: str,
        elements: ElementSpec | Callable[[Path], ElementSpec],
        entry_role: str,
        inputs: Iterable[str] | None = None,
        notes: str = "",
    ) -> Record:
        """``prepare_publish`` then ``commit_publish``.

        ``elements`` may be a callable (the extractors) that receives the package
        directory, writes into it and returns ``(role, path)`` pairs.
        """
        ticket = self.prepare_publish(work_version_id, principal, product_name, product_type)
        try:
            spec = elements(ticket.directory) if callable(elements) else elements
            return self.commit_publish(ticket, principal, spec, entry_role, inputs, notes)
        except BaseException as exc:
            if not self._has_record(ticket):
                try:
                    self.abandon_publish(ticket, principal, f"{type(exc).__name__}: {exc}")
                except TikError as release_error:  # never hide the original failure
                    LOG.warning("could not release publish v%03d: %s", ticket.number, release_error)
            raise

    def abandon_publish(
        self, ticket: PublishTicket, principal: Principal, reason: str = ""
    ) -> Claim:
        """Release a prepared publish that will not be committed (a failed extraction).

        The claim is marked ``abandoned`` by its owner, so the hub shows it at
        once instead of after the stale timeout. Its number is never reused, and
        files already written to ``ticket.directory`` are left for inspection.
        Raises ``ClaimAlreadyRecorded`` if the publish was committed.
        """
        self.ctx.authorize(principal, "publish", ticket.product_id)
        return self.ctx.store.abandon_claim(
            ticket.product_id, ticket.number, ticket.owner_token, reason
        )

    def _has_record(self, ticket: PublishTicket) -> bool:
        return any(
            int(p.body.get("number", 0)) == ticket.number
            for p in self.ctx.index.publishes(ticket.product_id, include_deleted=True)
        )

    def _hash_elements(self, ticket: PublishTicket, elements: ElementSpec) -> list[dict]:
        if not elements:
            raise PublishError("a publish needs at least one element")
        root = Path(os.path.abspath(ticket.directory))
        entries = []
        seen: set[str] = set()
        for role, path in elements:
            if not role or role in seen:
                raise PublishError(f"element roles must be unique and non-empty: {role!r}")
            seen.add(role)
            full = Path(path)
            if not full.is_absolute():
                full = root / full
            full = Path(os.path.abspath(full))
            if not full.is_relative_to(root):
                raise PublishError(f"{full} is outside the publish package {root}")
            if full.name == MANIFEST_NAME and full.parent == root:
                raise PublishError(f"{MANIFEST_NAME} is reserved for the package manifest")
            if not full.is_file():
                raise PublishError(f"element {role!r} file {full} does not exist")
            sha, size = hash_file(full)
            entries.append(
                {"role": role, "path": self.ctx.rel_path(full), "sha256": sha, "size": size}
            )
        return entries

    def _number_of(self, record_id: str) -> int | None:
        record = self.ctx.index.find(record_id)
        try:
            return None if record is None else int(record.body["number"])
        except (KeyError, TypeError, ValueError):
            return None

    def verify(self, publish_id: str, principal: Principal) -> list[str]:
        """Re-hash a package against its record and manifest. Returns the problems found."""
        self.ctx.authorize(principal, "read_files", publish_id)
        record = self.ctx.get(publish_id, "publish")
        problems = []
        manifest_path = self.package_dir(record) / MANIFEST_NAME
        for element in record.body.get("elements", []):
            path = self.ctx.abs_path(element["path"])
            if not path.is_file():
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
            if manifest.get("publish_id") != record.id or manifest.get(
                "elements"
            ) != record.body.get("elements"):
                problems.append(f"{MANIFEST_NAME} does not match the publish record")
        return problems

    def package_dir(self, publish: Record) -> Path:
        """Absolute package directory of a publish record."""
        product = self.ctx.get(publish.parent_id or "", "product")
        task = self.ctx.get(product.parent_id or "", "task")
        folders, task_name, step = self.ctx.task_path_names(task)
        rel = naming.publish_dir(
            folders, task_name, step, product.body.get("name", ""), int(publish.body["number"])
        )
        return self.ctx.abs_path(rel)

    # Resolution and dependencies -----------------------------------------
    def resolve(
        self, product_id: str, principal: Principal, pinned_number: int | None = None
    ) -> Record | None:
        """The publish consumers get: ``pinned_number`` if given, else the live one.

        The live pointer is used when it names a publish of this product that is
        not deleted; otherwise the highest-numbered publish that is not deleted.
        """
        self.ctx.authorize(principal, "read", product_id)
        self.ctx.get(product_id, "product")
        self.ctx.index.refresh()
        if pinned_number is not None:
            for record in self.ctx.index.publishes(product_id, include_deleted=True):
                if int(record.body.get("number", 0)) == pinned_number:
                    return record
            raise RecordNotFound(f"publish v{pinned_number:03d} of product {product_id}")
        pointer = self.ctx.store.read_pointer(live_pointer(product_id))
        if pointer is not None:
            record = self.ctx.index.find(pointer.value)
            if (
                record is not None
                and record.kind == "publish"
                and record.parent_id == product_id
                and not self.ctx.index.is_deleted(record.id)
            ):
                return record
        live = self.ctx.index.publishes(product_id)
        return live[-1] if live else None

    def consumers_of(self, publish_id: str, principal: Principal) -> list[Record]:
        """Versions and publishes whose ``inputs`` include ``publish_id``."""
        self.ctx.authorize(principal, "read", publish_id)
        self.ctx.index.refresh()
        return self.ctx.index.consumers_of(publish_id)

    def inputs_of(self, record_id: str, principal: Principal) -> list[Record]:
        """The publish records a version or publish consumed (unknown ids are skipped)."""
        self.ctx.authorize(principal, "read", record_id)
        record = self.ctx.get(record_id)
        if record.kind not in ("version", "publish"):
            raise WrongKind(f"{record.kind} records have no inputs")
        out = []
        for pub_id in record.body.get("inputs", []):
            found = self.ctx.index.find(pub_id)
            if found is not None and found.kind == "publish":
                out.append(found)
        return out

    def out_of_date(self, record_id: str, principal: Principal) -> list[OutOfDate]:
        """Inputs of ``record_id`` that are not their product's current live publish."""
        stale = []
        for pub in self.inputs_of(record_id, principal):
            current = self.resolve(pub.parent_id or "", principal)
            if current is None or current.id != pub.id:
                stale.append(OutOfDate(input=pub, current=current))
        return stale

    def abandoned_claims(self, principal: Principal, product_id: str | None = None, **kwargs):
        """Publish numbers claimed but never committed."""
        self.ctx.authorize(principal, "read", product_id)
        self.ctx.index.refresh()
        products = [product_id] if product_id else [p.id for p in self.ctx.index.records("product")]
        out = []
        for pid in products:
            recorded = {
                int(p.body.get("number", 0))
                for p in self.ctx.index.publishes(pid, include_deleted=True)
            }
            out.extend(streams.abandoned_claims(self.ctx.store, pid, recorded, **kwargs))
        return out
