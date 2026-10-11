"""What the in-DCC main window shows, read from the engine. No Qt.

Tik Manager 4's main window walks project > subprojects > tasks > categories > works and
publishes > work versions and publish versions. ``ProjectBrowser`` answers each of those
columns from one ``Engine`` (in process, so DCCs on Python 3.11+), in TM4's order: subprojects
and tasks by name, categories in the task's order, versions by their claimed number.

Python 3.9 syntax. ``tik`` is imported lazily, as in ``session``.
"""

from __future__ import annotations

import dataclasses
import datetime
import os
from typing import Any, Dict, List, Optional

__all__ = [
    "SubprojectNode",
    "TaskItem",
    "CategoryItem",
    "WorkItem",
    "WorkVersionItem",
    "ElementItem",
    "PublishVersionItem",
    "ProjectBrowser",
    "local_time",
]


def local_time(created_at: str) -> str:
    """``"2026-10-11 21:04"`` in this machine's time zone, from a record's UTC stamp."""
    if not created_at:
        return ""
    try:
        when = datetime.datetime.fromisoformat(created_at.replace("Z", "+00:00"))
        return when.astimezone().strftime("%Y-%m-%d %H:%M")
    except (ValueError, OverflowError, OSError):
        return created_at


@dataclasses.dataclass
class SubprojectNode:
    """The project (``kind == "project"``) or a subproject, with its subprojects."""

    id: str
    kind: str
    name: str
    subproject_type: str = ""
    deleted: bool = False
    children: List[SubprojectNode] = dataclasses.field(default_factory=list)

    def walk(self):
        yield self
        for child in self.children:
            for node in child.walk():
                yield node


@dataclasses.dataclass(frozen=True)
class TaskItem:
    id: str
    name: str
    parent_id: str
    #: Subproject names from the top, for "Get Tasks Recursively".
    path: str = ""
    deleted: bool = False


@dataclasses.dataclass(frozen=True)
class CategoryItem:
    id: str
    name: str
    deleted: bool = False


@dataclasses.dataclass(frozen=True)
class WorkItem:
    id: str
    name: str
    dcc: str
    creator: str
    created: str
    version_count: int
    #: "active", "published" (it has a publish version) or "omitted".
    state: str
    deleted: bool = False
    publish_id: Optional[str] = None
    publish_version_count: int = 0


@dataclasses.dataclass(frozen=True)
class WorkVersionItem:
    id: str
    number: int
    author: str
    created: str
    notes: str
    file_format: str
    scene_path: str
    abs_path: str
    exists: bool
    thumbnail: Optional[str]
    published: bool
    deleted: bool = False

    @property
    def label(self) -> str:
        return "v%03d" % self.number


@dataclasses.dataclass(frozen=True)
class ElementItem:
    role: str
    path: str
    abs_path: str
    exists: bool
    entry: bool


@dataclasses.dataclass(frozen=True)
class PublishVersionItem:
    id: str
    number: int
    author: str
    created: str
    notes: str
    dcc: str
    work_version_id: str
    elements: List[ElementItem]
    thumbnail: Optional[str]
    is_live: bool
    is_promoted: bool
    deleted: bool = False

    @property
    def label(self) -> str:
        text = "v%03d" % self.number
        if self.is_live:
            text += " (live)"
        return text

    @property
    def entry(self) -> Optional[ElementItem]:
        for element in self.elements:
            if element.entry:
                return element
        return self.elements[0] if self.elements else None


def _name_key(text: str) -> str:
    return text.lower()


class ProjectBrowser:
    """Read-only views of one project for the main window, plus ``locate`` to find where a
    record sits. Every list call refreshes nothing: call ``refresh`` once per redraw."""

    def __init__(self, engine):
        self.engine = engine

    # -- the project -------------------------------------------------------------------

    @property
    def index(self):
        return self.engine.index

    def refresh(self) -> None:
        self.engine.refresh()

    def project(self):
        """The project record, or None in a folder whose ``.tik`` holds no project yet."""
        projects = [r for r in self.index.records("project")]
        return projects[0] if projects else None

    def project_name(self) -> str:
        project = self.project()
        if project is None:
            return os.path.basename(os.path.normpath(str(self.engine.project_root)))
        return self.index.label(project.id)

    # -- columns -----------------------------------------------------------------------

    def subproject_tree(self, include_deleted: bool = False) -> Optional[SubprojectNode]:
        """The project node with its subprojects, nested, each level by name."""
        project = self.project()
        if project is None:
            return None
        index = self.index
        root = SubprojectNode(project.id, "project", index.label(project.id))

        def fill(node: SubprojectNode) -> None:
            subs = index.children(node.id, "subproject", include_deleted=include_deleted)
            for sub in sorted(subs, key=lambda r: _name_key(index.label(r.id))):
                child = SubprojectNode(
                    sub.id,
                    "subproject",
                    index.label(sub.id),
                    str(
                        index.value(sub.id, "subproject_type", sub.body.get("subproject_type"))
                        or ""
                    ),
                    index.is_deleted(sub.id),
                )
                node.children.append(child)
                fill(child)

        fill(root)
        return root

    def tasks(
        self, parent_id: str, recursive: bool = False, include_deleted: bool = False
    ) -> List[TaskItem]:
        """Tasks directly under ``parent_id`` (a project or subproject); with ``recursive``,
        also every task below it (TM4's "Get Tasks Recursively")."""
        index = self.index
        out: List[TaskItem] = []

        def collect(node_id: str, path: List[str]) -> None:
            for task in index.children(node_id, "task", include_deleted=include_deleted):
                out.append(
                    TaskItem(
                        task.id,
                        index.label(task.id),
                        node_id,
                        "/".join(path),
                        index.is_deleted(task.id),
                    )
                )
            if recursive:
                for sub in index.children(node_id, "subproject", include_deleted=include_deleted):
                    collect(sub.id, path + [index.label(sub.id)])

        collect(parent_id, [])
        return sorted(out, key=lambda t: (_name_key(t.path), _name_key(t.name)))

    def categories(self, task_id: str, include_deleted: bool = False) -> List[CategoryItem]:
        """The task's categories in the order they were added (TM4 keeps the task's order)."""
        index = self.index
        return [
            CategoryItem(c.id, index.label(c.id), index.is_deleted(c.id))
            for c in index.children(task_id, "category", include_deleted=include_deleted)
        ]

    def works(self, category_id: str, include_deleted: bool = False) -> List[WorkItem]:
        index = self.index
        out = []
        for work in index.children(category_id, "work", include_deleted=include_deleted):
            versions = index.work_versions(work.id)
            publish = self._publish_of(work.id)
            publish_versions = [] if publish is None else index.publish_versions(publish.id)
            deleted = index.is_deleted(work.id)
            status = index.status(work.id)
            if status == "omitted":
                state = "omitted"
            elif publish_versions:
                state = "published"
            else:
                state = "active"
            out.append(
                WorkItem(
                    id=work.id,
                    name=index.label(work.id),
                    dcc=str(work.body.get("dcc", "")),
                    creator=_principal_of(work.created_by),
                    created=local_time(work.created_at),
                    version_count=len(versions),
                    state=state,
                    deleted=deleted,
                    publish_id=None if publish is None else publish.id,
                    publish_version_count=len(publish_versions),
                )
            )
        return sorted(out, key=lambda w: _name_key(w.name))

    def work_versions(self, work_id: str, include_deleted: bool = False) -> List[WorkVersionItem]:
        index = self.index
        out = []
        for wv in index.work_versions(work_id, include_deleted=include_deleted):
            body = wv.body
            abs_path = self._abs(body.get("scene_path"))
            out.append(
                WorkVersionItem(
                    id=wv.id,
                    number=int(body.get("number", 0)),
                    author=str(body.get("author", "")),
                    created=local_time(wv.created_at),
                    notes=self.engine.current_notes(wv),
                    file_format=str(body.get("file_format", "")),
                    scene_path=str(body.get("scene_path", "")),
                    abs_path=abs_path or "",
                    exists=bool(abs_path and os.path.isfile(abs_path)),
                    thumbnail=self._existing(body.get("thumbnail")),
                    published=bool(index.publish_versions_of_work_version(wv.id)),
                    deleted=index.is_deleted(wv.id),
                )
            )
        return out

    def publish_versions(
        self, work_id: str, include_deleted: bool = False
    ) -> List[PublishVersionItem]:
        publish = self._publish_of(work_id)
        if publish is None:
            return []
        index = self.index
        live = self.engine.resolve(publish.id)
        promoted = self.engine.resolve(publish.id, via="promoted")
        out = []
        for pv in index.publish_versions(publish.id, include_deleted=include_deleted):
            body = pv.body
            entry = body.get("entry")
            elements = []
            for element in body.get("elements") or []:
                if not isinstance(element, dict):
                    continue
                abs_path = self._abs(element.get("path")) or ""
                elements.append(
                    ElementItem(
                        role=str(element.get("role", "")),
                        path=str(element.get("path", "")),
                        abs_path=abs_path,
                        exists=bool(abs_path and os.path.isfile(abs_path)),
                        entry=element.get("role") == entry,
                    )
                )
            out.append(
                PublishVersionItem(
                    id=pv.id,
                    number=int(body.get("number", 0)),
                    author=str(body.get("author", "")),
                    created=local_time(pv.created_at),
                    notes=self.engine.current_notes(pv),
                    dcc=str(body.get("dcc", "")),
                    work_version_id=str(body.get("work_version_id", "")),
                    elements=elements,
                    thumbnail=self._existing(body.get("thumbnail"))
                    or self._work_version_thumbnail(body.get("work_version_id")),
                    is_live=live is not None and live.id == pv.id,
                    is_promoted=promoted is not None and promoted.id == pv.id,
                    deleted=index.is_deleted(pv.id),
                )
            )
        return out

    def _work_version_thumbnail(self, work_version_id) -> Optional[str]:
        """A publish without its own thumbnail shows its work version's, as in TM4."""
        if not work_version_id:
            return None
        try:
            record = self.index.get(str(work_version_id))
        except Exception:  # RecordNotFound: the work version is not synced here yet
            return None
        return self._existing(record.body.get("thumbnail"))

    # -- where things are --------------------------------------------------------------

    def locate(self, record_id: str) -> Dict[str, Any]:
        """``{subproject_id, task_id, category_id, work_id, version_id}`` for a record at or
        below a subproject (missing levels are None), to select it in the columns."""
        index = self.index
        found: Dict[str, Any] = {
            "subproject_id": None,
            "task_id": None,
            "category_id": None,
            "work_id": None,
            "version_id": None,
        }
        record = index.find(record_id)
        if record is None:
            return found
        chain = [record] + index.ancestors(record.id)
        for r in chain:
            if r.kind in ("work_version", "publish_version") and found["version_id"] is None:
                found["version_id"] = r.id
            elif r.kind == "publish" and found["work_id"] is None:
                found["work_id"] = r.parent_id
            elif r.kind == "work" and found["work_id"] is None:
                found["work_id"] = r.id
            elif r.kind == "category" and found["category_id"] is None:
                found["category_id"] = r.id
            elif r.kind == "task" and found["task_id"] is None:
                found["task_id"] = r.id
            elif r.kind in ("subproject", "project") and found["subproject_id"] is None:
                found["subproject_id"] = r.id
        return found

    def new_work_preview(self, category_id: str, name: str, dcc: str, file_format: str):
        """``(folder, file name)`` Save New Work would write (TM4's resolved path and name
        labels), relative to the project root. Raises ``InvalidName`` for a bad name."""
        from tik.engine import naming

        category = self.index.get(category_id)
        subprojects, task_name, category_name = self.engine.ctx.category_path_names(category)
        work_name = naming.construct_work_name(task_name, category_name, name.strip())
        path = naming.work_file_path(
            subprojects, task_name, category_name, dcc, work_name, 1, file_format
        )
        folder, _sep, file_name = path.rpartition("/")
        return folder, file_name

    def next_version_preview(self, work_id: str, file_format: str):
        """``(folder, file name)`` of the next work version of ``work_id``. The number is the
        latest plus one; the engine claims the real number when it saves."""
        from tik.engine import naming

        work = self.index.get(work_id)
        subprojects, task_name, category_name, dcc, work_name = self.engine.ctx.work_path_names(
            work
        )
        latest = self.index.latest_work_version(work_id)
        number = int(latest.body.get("number", 0)) + 1 if latest is not None else 1
        path = naming.work_file_path(
            subprojects, task_name, category_name, dcc, work_name, number, file_format
        )
        folder, _sep, file_name = path.rpartition("/")
        return folder, file_name

    def principal(self) -> str:
        return str(self.engine.principal.id)

    # -- helpers -----------------------------------------------------------------------

    def _publish_of(self, work_id: str):
        try:
            return self.engine.publish_of(work_id)
        except Exception:
            return None

    def _abs(self, rel_path: Any) -> Optional[str]:
        if not isinstance(rel_path, str) or not rel_path.strip():
            return None
        return os.path.normpath(str(self.engine.ctx.abs_path(rel_path)))

    def _existing(self, rel_path: Any) -> Optional[str]:
        path = self._abs(rel_path)
        return path if path and os.path.isfile(path) else None


def _principal_of(actor: str) -> str:
    """``arda@ws01`` -> ``arda``."""
    return actor.split("@", 1)[0] if actor else ""


def project_templates() -> List[Any]:
    """``[(id, name, summary), ...]`` of the project structure templates New Project offers
    (built-in, studio and user ones, as the hub lists them)."""
    from tik.engine.templates import find_templates

    return [(t.id, t.name, t.summary()) for t in find_templates().templates]


def create_new_project(parent: str, name: str, template_id: Optional[str] = None, user=None):
    """Make project ``name`` in folder ``parent`` (TM4's Create New Project), laid out by
    ``template_id`` when given. Returns the project root. Raises ``ValueError`` with the
    reason when the folder cannot hold a new project."""
    from tik.engine.new_project import check_new_project
    from tik.engine.templates import apply_template, find_templates
    from tik_bridge.session import open_engine

    check = check_new_project(parent, name)
    if not check.ok:
        raise ValueError(check.problem or "Cannot create the project.")
    template = find_templates().get(template_id) if template_id else None
    root = str(check.project_root)
    os.makedirs(root, exist_ok=True)
    engine = open_engine(root, user=user)
    settings = {} if template is None else {"template": {"id": template.id, "name": template.name}}
    project = engine.create_project(check.name, settings)
    if template is not None:
        apply_template(engine, project.id, template)
    return root
