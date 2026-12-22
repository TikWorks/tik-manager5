"""Read a TM4 project from disk into a plain in-memory model.

TM4 layout (tik_manager4 4.x), all JSON written in place with ``json.dump(indent=4)``:

``<project>/tikDatabase/`` (the "database"; ``Project._set`` in objects/project.py)
    ``project_structure.json``  nested subproject tree: ``id``, ``name``, ``path``, ``subs``
        and any overridden metadata (``mode``, ``fps``, ``deleted``...) on each node
        (``Subproject.get_sub_tree``).
    ``project_settings.json``, ``project_metadata.json``, ``category_definitions.json``,
        ``preview_settings.json``.
    ``<sub path>/<task>.ttask``  one task: ``task_id``, ``name``, ``nice_name``, ``creator``,
        ``categories``, ``path`` (sub path), ``metadata_overrides``, ``state``, ``deleted``
        (``Subproject.add_task``).
    ``<sub path>/<task>/<category>/<dcc>/<work>.twork``  one work and its work versions:
        ``work_id``, ``name``, ``creator``, ``category``, ``dcc``, ``dcc_version``,
        ``task_id``, ``path`` (``<sub>/<task>/<category>/<dcc>``), ``state``, ``versions``
        (``Category.__add_work_properties``). A work version is ``version_number``, ``user``,
        ``scene_path`` (relative to ``<project>/<work path>``), ``file_format``, ``notes``,
        ``dcc_version``, ``thumbnail`` (relative to ``<database>/<work path>``),
        ``workstation``, ``previews``, ``localized``, ``localized_path``, ``deleted``
        (``Work.new_version`` in objects/work.py).
    ``<work path>/publish/<work>/<work>_v###.tpub``  one publish version: ``publish_id``,
        ``version_number``, ``work_version``, ``creator``, ``dcc``, ``dcc_version``,
        ``path`` (``<work path>/publish``), ``elements`` (``type``, ``name``, ``suffix``,
        ``path`` relative to ``<project>/<publish path>``, ``bundled``, ...), ``notes``,
        ``thumbnail`` (relative to ``<database>/<publish path>``), ``deleted``
        (``Publisher.reserve`` / ``Publisher.publish``).
    ``<work path>/publish/<work>/live.json`` and ``promoted.json``: ``publish_id`` of the
        live / promoted publish (``PublishVersion.make_live`` / ``promote``).
``<project>/.purgatory/<relative path>``
    where deleted work and publish files are moved.

Users live in the TM4 commons folder, ``users.json``: ``{name: {initials, pass,
permissionLevel, email}}``. Passwords are never read into the model.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from tik_manager5.importers.tm4.report import Code, Problem, Severity

__all__ = ["TM4Project", "read_project", "SUBPROJECT_TYPES", "GENERIC_SUBPROJECT_TYPE"]

DATABASE_DIR = "tikDatabase"
PURGATORY_DIR = ".purgatory"

SUBPROJECT_TYPES = frozenset(
    {"asset", "sequence", "shot", "show", "season", "episode", "level", "character", "build"}
)
#: The type of a subproject that only groups others: TM4's default ``mode``.
GENERIC_SUBPROJECT_TYPE = "global"

_NAME_TYPES = [
    (re.compile(r"^(seq|sq)[_\-]?\d+", re.I), "sequence"),
    (re.compile(r"^(shot|sh)[_\-]?\d+", re.I), "shot"),
    (re.compile(r"^(episode|ep)[_\-]?\d+", re.I), "episode"),
    (re.compile(r"^(season)[_\-]?\d+", re.I), "season"),
]

_SUB_PERSISTENT_KEYS = {"id", "name", "path", "subs"}


# --------------------------------------------------------------------------- model


@dataclass
class Sub:
    key: str
    tm4_id: Any
    name: str
    path: str
    parent_key: str | None
    overrides: dict[str, Any]
    mode: str | None  # effective (inherited) mode
    deleted: bool
    children: list[str] = field(default_factory=list)
    has_tasks: bool = False
    source: str = ""
    synthetic: bool = False  # made up for an orphan task, not in project_structure.json
    subproject_type: str = GENERIC_SUBPROJECT_TYPE


@dataclass
class Task:
    key: str  # task:<sub path>/<task name>
    tm4_id: Any
    name: str
    nice_name: str
    sub_key: str | None  # None: task at the project root
    categories: list[str]
    creator: str | None
    state: str
    deleted: bool
    metadata_overrides: dict[str, Any]
    source: str


@dataclass
class Category:
    """One category of a TM4 task (``Model``, ``Rig``...)."""

    key: str  # category:<sub path>/<task name>/<category>
    task_key: str
    name: str
    listed: bool  # the category is in the TM4 task's ``categories``


@dataclass
class WorkVersion:
    key: str
    index: int
    number: int
    original_number: Any
    user: str | None
    scene_path: str | None  # relative to the project root, POSIX
    file_format: str
    notes: str
    dcc_version: str | None
    thumbnail: str | None  # relative to the project root, POSIX
    workstation: str | None
    deleted: bool
    localized: bool
    localized_path: str | None
    previews: dict[str, Any]
    file_exists: bool = False
    purgatory_path: str | None = None


@dataclass
class Work:
    key: str
    tm4_id: Any
    name: str
    dcc: str
    dcc_version: str | None
    creator: str | None
    category: str
    work_path: str
    category_key: str
    state: str
    source: str
    work_versions: list[WorkVersion] = field(default_factory=list)


@dataclass
class Element:
    role: str
    name: str | None
    path: str  # relative to the project root, POSIX
    abs_path: Path
    bundled: bool
    extra: dict[str, Any]
    exists: bool = False
    purgatory_path: str | None = None


@dataclass
class PublishVersion:
    key: str
    tm4_id: Any
    number: int
    original_number: Any
    creator: str | None
    work_key: str
    work_version: Any
    elements: list[Element]
    notes: str
    dcc: str | None
    dcc_version: str | None
    thumbnail: str | None
    deleted: bool
    source: str
    live: bool = False
    promoted: bool = False
    #: TM4's Cache Publish Files: the package was written to a local cache and not synced.
    localized: bool = False
    localized_path: str | None = None
    #: Localized and its package is not in the project: imported with ``storage: local``.
    local_only: bool = False


@dataclass
class User:
    key: str
    name: str
    email: str
    initials: str | None
    permission_level: Any
    source: str


@dataclass
class TM4Project:
    root: Path
    database: Path
    name: str
    tm4_id: Any = None
    structure_source: str = ""
    root_overrides: dict[str, Any] = field(default_factory=dict)
    settings: dict[str, Any] = field(default_factory=dict)
    subs: dict[str, Sub] = field(default_factory=dict)
    tasks: dict[str, Task] = field(default_factory=dict)
    categories: dict[str, Category] = field(default_factory=dict)
    works: dict[str, Work] = field(default_factory=dict)
    publish_versions: dict[str, PublishVersion] = field(default_factory=dict)
    users: dict[str, User] = field(default_factory=dict)
    problems: list[Problem] = field(default_factory=list)

    @property
    def key(self) -> str:
        return "project"

    def problem(self, code: str, severity: str, message: str, path: str | None = None) -> None:
        self.problems.append(Problem(code, severity, message, path))

    def tm4_counts(self) -> dict[str, int]:
        work_versions = sum(len(w.work_versions) for w in self.works.values())
        publishes = len({pv.work_key for pv in self.publish_versions.values()})
        return {
            "subproject": sum(1 for s in self.subs.values() if not s.synthetic),
            "task": len(self.tasks),
            "category": len(self.categories),
            "work": len(self.works),
            "work_version": work_versions,
            "publish": publishes,
            "publish_version": len(self.publish_versions),
            "user": len(self.users),
        }


# --------------------------------------------------------------------------- helpers


def _posix(value: str) -> str:
    return value.replace("\\", "/").strip("/")


def _join(*parts: str) -> str:
    return "/".join(p for p in (_posix(x) for x in parts if x) if p)


class _Reader:
    def __init__(self, root: Path, database: Path, commons: Path | None):
        self.root = root
        self.database = database
        self.commons = commons
        self.p = TM4Project(root=root, database=database, name=root.name)

    # -- paths
    def _find(self, pattern: str) -> list[Path]:
        return sorted(self.database.rglob(pattern))

    def scan(self) -> dict[str, list[Path]]:
        """Walk the database once; the ``.ttask``, ``.twork`` and ``.tpub`` paths, each sorted.

        One listing per folder instead of one walk per kind (each walk lists every folder,
        slow on a NAS). ``PurePath.match`` keeps the case rules ``rglob`` uses.
        """
        found: dict[str, list[Path]] = {"*.ttask": [], "*.twork": [], "*.tpub": []}
        for path in self.database.rglob("*"):
            for pattern, bucket in found.items():
                if path.match(pattern):
                    bucket.append(path)
                    break
        for bucket in found.values():
            bucket.sort()
        return found

    def rel(self, path: Path) -> str:
        """Source path for ``meta.tm4.path``: relative to the project root when possible."""
        try:
            return path.relative_to(self.root).as_posix()
        except ValueError:
            return path.as_posix()

    def db_rel(self, *parts: str) -> str:
        """A path under the database, expressed relative to the project root."""
        return self.rel(self.database.joinpath(*_join(*parts).split("/")))

    def project_rel(self, value: str | None, base: str = "") -> str | None:
        """Make a TM4 path (relative to ``base`` in the project, or absolute) project-relative."""
        if not value:
            return None
        text = str(value).replace("\\", "/")
        if re.match(r"^[A-Za-z]:/", text) or text.startswith("/"):
            try:
                return Path(text).relative_to(self.root).as_posix()
            except ValueError:
                self.p.problem(
                    Code.PATH_OUTSIDE_PROJECT,
                    Severity.WARNING,
                    f"path {text!r} is outside the project root; kept as is",
                    text,
                )
                return text
        return _join(base, text)

    def load(self, path: Path) -> Any:
        """Read a TM4 JSON file. Corrupt, empty or unreadable files are reported, not raised."""
        try:
            raw = path.read_bytes()
        except OSError as exc:
            self.p.problem(Code.CORRUPT_JSON, Severity.ERROR, f"unreadable: {exc}", self.rel(path))
            return None
        try:
            if not raw.strip():
                raise ValueError("file is empty (TM4 writes in place; a save was interrupted)")
            return json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError) as exc:
            self.p.problem(
                Code.CORRUPT_JSON,
                Severity.ERROR,
                f"corrupt JSON, skipped: {exc}",
                self.rel(path),
            )
            return None

    def load_dict(self, path: Path) -> dict[str, Any] | None:
        data = self.load(path)
        if data is None:
            return None
        if not isinstance(data, dict):
            self.p.problem(
                Code.CORRUPT_JSON,
                Severity.ERROR,
                f"expected a JSON object, got {type(data).__name__}; skipped",
                self.rel(path),
            )
            return None
        return data

    # -- structure
    def read_structure(self) -> None:
        path = self.database / "project_structure.json"
        self.p.structure_source = self.rel(path)
        if not path.is_file():
            self.p.problem(
                Code.MISSING_PROJECT,
                Severity.ERROR,
                "project_structure.json not found; is this a TM4 project?",
                self.rel(path),
            )
            return
        data = self.load_dict(path)
        if data is None:
            return
        self.p.tm4_id = data.get("id")
        self.p.root_overrides = {k: v for k, v in data.items() if k not in _SUB_PERSISTENT_KEYS}
        root_mode = self.p.root_overrides.get("mode")
        queue: list[tuple[dict, str | None, str | None]] = [
            (s, None, root_mode) for s in data.get("subs") or [] if isinstance(s, dict)
        ]
        # Breadth-first like Subproject.set_sub_tree, so parents exist before children.
        while queue:
            node, parent_key, inherited_mode = queue.pop(0)
            name = str(node.get("name") or "")
            parent_path = self.p.subs[parent_key].path if parent_key else ""
            sub_path = _posix(str(node.get("path") or _join(parent_path, name)))
            key = f"subproject:{sub_path}"
            overrides = {k: v for k, v in node.items() if k not in _SUB_PERSISTENT_KEYS}
            mode = overrides.get("mode", inherited_mode)
            if key in self.p.subs:
                self.p.problem(
                    Code.DUPLICATE_TM4_ID,
                    Severity.WARNING,
                    f"subproject path {sub_path!r} appears twice in the structure; "
                    "the second is merged into the first",
                    self.p.structure_source,
                )
                sub = self.p.subs[key]
            else:
                sub = Sub(
                    key=key,
                    tm4_id=node.get("id"),
                    name=name,
                    path=sub_path,
                    parent_key=parent_key,
                    overrides=overrides,
                    mode=mode,
                    deleted=bool(overrides.get("deleted", False)),
                    source=self.p.structure_source,
                )
                self.p.subs[key] = sub
                if parent_key:
                    self.p.subs[parent_key].children.append(key)
            for child in node.get("subs") or []:
                if isinstance(child, dict):
                    queue.append((child, key, mode))

    def ensure_sub(self, sub_path: str) -> str | None:
        """Subproject key for ``sub_path``, making up subprojects missing from the structure."""
        if not sub_path:
            return None
        key = f"subproject:{sub_path}"
        if key in self.p.subs:
            return key
        parent_path, _, name = sub_path.rpartition("/")
        parent_key = self.ensure_sub(parent_path)
        parent = self.p.subs.get(parent_key) if parent_key else None
        self.p.subs[key] = Sub(
            key=key,
            tm4_id=None,
            name=name,
            path=sub_path,
            parent_key=parent_key,
            overrides={},
            mode=parent.mode if parent else self.p.root_overrides.get("mode"),
            deleted=False,
            source=self.p.structure_source,
            synthetic=True,
        )
        if parent is not None:
            parent.children.append(key)
        self.p.problem(
            Code.ORPHAN,
            Severity.WARNING,
            f"subproject {sub_path!r} is not in project_structure.json; created anyway",
            self.db_rel(sub_path),
        )
        return key

    # -- tasks
    def read_tasks(self, paths: list[Path] | None = None) -> None:
        for path in paths if paths is not None else self._find("*.ttask"):
            rel_dir = path.parent.relative_to(self.database).as_posix()
            rel_dir = "" if rel_dir == "." else rel_dir
            data = self.load_dict(path)
            if data is None:
                continue
            name = str(data.get("name") or path.stem)
            key = f"task:{_join(rel_dir, name)}"
            categories = data.get("categories") or []
            if isinstance(categories, dict):
                categories = list(categories)
            self.p.tasks[key] = Task(
                key=key,
                tm4_id=data.get("task_id"),
                name=name,
                nice_name=str(data.get("nice_name") or name),
                sub_key=self.ensure_sub(rel_dir),
                categories=[str(c) for c in categories],
                creator=data.get("creator"),
                state=str(data.get("state") or "active"),
                deleted=bool(data.get("deleted", False)),
                metadata_overrides=dict(data.get("metadata_overrides") or {}),
                source=self.rel(path),
            )
            if self.p.tasks[key].sub_key:
                self.p.subs[self.p.tasks[key].sub_key].has_tasks = True
            for category in self.p.tasks[key].categories:
                self.ensure_category(key, category, listed=True)

    def ensure_category(self, task_key: str, category: str, listed: bool) -> str:
        key = f"category:{task_key.removeprefix('task:')}/{category}"
        if key not in self.p.categories:
            self.p.categories[key] = Category(
                key=key, task_key=task_key, name=category, listed=listed
            )
        return key

    def ensure_task(self, task_path: str, source: Path) -> str:
        key = f"task:{task_path}"
        if key in self.p.tasks:
            return key
        sub_path, _, name = task_path.rpartition("/")
        self.p.tasks[key] = Task(
            key=key,
            tm4_id=None,
            name=name,
            nice_name=name,
            sub_key=self.ensure_sub(sub_path),
            categories=[],
            creator=None,
            state="active",
            deleted=False,
            metadata_overrides={},
            source=self.db_rel(f"{task_path}.ttask"),
        )
        if self.p.tasks[key].sub_key:
            self.p.subs[self.p.tasks[key].sub_key].has_tasks = True
        self.p.problem(
            Code.ORPHAN,
            Severity.WARNING,
            f"work found for task {task_path!r} but its .ttask is missing; task made up",
            self.rel(source),
        )
        return key

    # -- works
    def read_works(self, paths: list[Path] | None = None) -> None:
        for path in paths if paths is not None else self._find("*.twork"):
            rel_dir = path.parent.relative_to(self.database).as_posix()
            parts = [] if rel_dir == "." else rel_dir.split("/")
            if len(parts) < 3:
                self.p.problem(
                    Code.ORPHAN,
                    Severity.ERROR,
                    "work file is not under <task>/<category>/<dcc>; skipped",
                    self.rel(path),
                )
                continue
            data = self.load_dict(path)
            if data is None:
                continue
            task_path = "/".join(parts[:-2])
            category = str(data.get("category") or parts[-2])
            dcc = str(data.get("dcc") or parts[-1])
            task_key = self.ensure_task(task_path, path)
            listed = category in self.p.tasks[task_key].categories
            category_key = self.ensure_category(task_key, category, listed=listed)
            work_path = _posix(str(data.get("path") or rel_dir))
            name = str(data.get("name") or path.stem)
            work = Work(
                key=f"work:{self.rel(path)}",
                tm4_id=data.get("work_id"),
                name=name,
                dcc=dcc,
                dcc_version=data.get("dcc_version"),
                creator=data.get("creator"),
                category=category,
                work_path=work_path,
                category_key=category_key,
                state=str(data.get("state") or "active"),
                source=self.rel(path),
            )
            raw_versions = data.get("versions") or []
            for index, raw in enumerate(raw_versions):
                if not isinstance(raw, dict):
                    self.p.problem(
                        Code.CORRUPT_JSON,
                        Severity.ERROR,
                        f"work version entry #{index} is not an object; skipped",
                        work.source,
                    )
                    continue
                work.work_versions.append(self.read_work_version(work, index, raw))
            self.number_work_versions(work)
            self.p.works[work.key] = work

    def read_work_version(self, work: Work, index: int, raw: dict[str, Any]) -> WorkVersion:
        number = raw.get("version_number", raw.get("version"))
        scene = self.project_rel(raw.get("scene_path"), work.work_path)
        thumb = raw.get("thumbnail")
        return WorkVersion(
            key=f"work_version:{work.source}#{index}",
            index=index,
            number=number if isinstance(number, int) and number > 0 else 0,
            original_number=number,
            user=raw.get("user"),
            scene_path=scene,
            file_format=str(raw.get("file_format") or ""),
            notes=str(raw.get("notes") or ""),
            dcc_version=raw.get("dcc_version"),
            thumbnail=self.db_rel(work.work_path, thumb) if thumb else None,
            workstation=raw.get("workstation"),
            deleted=bool(raw.get("deleted", False)),
            localized=bool(raw.get("localized", False)),
            localized_path=raw.get("localized_path") or None,
            previews=dict(raw.get("previews") or {}),
        )

    def number_work_versions(self, work: Work) -> None:
        """Keep TM4's numbers; renumber duplicates and invalid numbers after the highest."""
        seen: set[int] = set()
        dupes: list[WorkVersion] = []
        for v in work.work_versions:
            if v.number <= 0 or v.number in seen:
                dupes.append(v)
            else:
                seen.add(v.number)
        top = max(seen, default=0)
        for v in dupes:
            top += 1
            self.p.problem(
                Code.WORK_VERSION_DUPLICATE,
                Severity.WARNING,
                f"{work.name}: work version number {v.original_number!r} (entry #{v.index}) is "
                f"{'a duplicate' if v.number > 0 else 'invalid'}; imported as v{top:03d}",
                work.source,
            )
            v.number = top
        self._report_gaps(
            Code.WORK_VERSION_GAP, f"{work.name} work versions", sorted(seen), work.source
        )

    def _report_gaps(self, code: str, name: str, numbers: list[int], source: str) -> None:
        if not numbers:
            return
        missing = sorted(set(range(1, numbers[-1] + 1)) - set(numbers))
        if missing:
            shown = ", ".join(f"v{n:03d}" for n in missing[:10])
            more = f" and {len(missing) - 10} more" if len(missing) > 10 else ""
            self.p.problem(code, Severity.WARNING, f"{name}: missing numbers {shown}{more}", source)

    # -- publish versions
    def read_publish_versions(self, paths: list[Path] | None = None) -> None:
        by_work: dict[str, list[PublishVersion]] = {}
        for path in paths if paths is not None else self._find("*.tpub"):
            # <database>/<work path>/publish/<work name>/<work name>_v###.tpub
            work_json = path.parent.parent.parent / f"{path.parent.name}.twork"
            work_key = f"work:{self.rel(work_json)}"
            if path.parent.parent.name != "publish" or work_key not in self.p.works:
                reason = (
                    "its work (.twork) could not be read"
                    if work_json.is_file()
                    else "it has no matching work (.twork)"
                )
                self.p.problem(
                    Code.ORPHAN,
                    Severity.ERROR,
                    f"publish version skipped: {reason}",
                    self.rel(path),
                )
                continue
            data = self.load_dict(path)
            if data is None:
                continue
            work = self.p.works[work_key]
            publish_rel = _posix(str(data.get("path") or f"{work.work_path}/publish"))
            number = data.get("version_number")
            elements = []
            for raw in data.get("elements") or []:
                if not isinstance(raw, dict) or not raw.get("path"):
                    continue
                el_rel = self.project_rel(raw["path"], publish_rel) or ""
                elements.append(
                    Element(
                        role=str(raw.get("type") or raw.get("name") or "source"),
                        name=raw.get("name"),
                        path=el_rel,
                        abs_path=self.root.joinpath(*el_rel.split("/")),
                        bundled=bool(raw.get("bundled", False)),
                        extra={
                            k: raw[k]
                            for k in ("suffix", "bundle_info", "bundle_match_id")
                            if k in raw
                        },
                    )
                )
            thumb = data.get("thumbnail")
            pub = PublishVersion(
                key=f"publish_version:{self.rel(path)}",
                tm4_id=data.get("publish_id"),
                number=number if isinstance(number, int) and number > 0 else 0,
                original_number=number,
                creator=data.get("creator"),
                work_key=work_key,
                work_version=data.get("work_version"),
                elements=elements,
                notes=str(data.get("notes") or ""),
                dcc=data.get("dcc") or work.dcc,
                dcc_version=data.get("dcc_version"),
                thumbnail=self.db_rel(publish_rel, thumb) if thumb else None,
                deleted=bool(data.get("deleted", False)),
                source=self.rel(path),
                localized=bool(data.get("localized", False)),
                localized_path=data.get("localized_path") or None,
            )
            self.p.publish_versions[pub.key] = pub
            by_work.setdefault(work_key, []).append(pub)

        for work_key, pubs in by_work.items():
            work = self.p.works[work_key]
            self.number_publish_versions(work, pubs)
            folder = self.database.joinpath(*work.work_path.split("/"), "publish", work.name)
            for flag in ("live", "promoted"):
                marker = folder / f"{flag}.json"
                if not marker.is_file():
                    continue
                data = self.load_dict(marker)
                if data is None:
                    continue
                target = data.get("publish_id")
                matches = [p for p in pubs if p.tm4_id == target and target is not None]
                if not matches:
                    number = data.get("version_number")
                    matches = [p for p in pubs if p.original_number == number]
                for p in matches[-1:]:
                    setattr(p, flag, True)

    def number_publish_versions(self, work: Work, pubs: list[PublishVersion]) -> None:
        seen: set[int] = set()
        dupes = []
        for p in sorted(pubs, key=lambda p: (p.number <= 0, p.number, p.source)):
            if p.number <= 0 or p.number in seen:
                dupes.append(p)
            else:
                seen.add(p.number)
        top = max(seen, default=0)
        for p in dupes:
            top += 1
            self.p.problem(
                Code.PUBLISH_VERSION_DUPLICATE,
                Severity.WARNING,
                f"{work.name}: publish version number {p.original_number!r} is "
                f"{'a duplicate' if p.number > 0 else 'invalid'}; imported as v{top:03d}",
                p.source,
            )
            p.number = top
        self._report_gaps(
            Code.PUBLISH_VERSION_GAP, f"{work.name} publish versions", sorted(seen), work.source
        )

    # -- users
    def read_users(self) -> None:
        if self.commons is None:
            return
        path = self.commons / "users.json"
        if not path.is_file():
            return
        data = self.load_dict(path)
        if data is None:
            return
        for name, info in data.items():
            info = info if isinstance(info, dict) else {}
            # Only whitelisted fields are kept: "pass" (a password hash) never leaves here.
            self.p.users[name] = User(
                key=f"principal:{name}",
                name=str(name),
                email=str(info.get("email") or ""),
                initials=info.get("initials"),
                permission_level=info.get("permissionLevel"),
                source=self.rel(path),
            )

    def add_history_users(self) -> None:
        """Users that appear in TM4 history but not in users.json still get a principal."""
        names: set[str] = set()
        for t in self.p.tasks.values():
            names.add(t.creator or "")
        for w in self.p.works.values():
            names.add(w.creator or "")
            names.update(v.user or "" for v in w.work_versions)
        for pub in self.p.publish_versions.values():
            names.add(pub.creator or "")
        for name in sorted(n for n in names if n and n not in self.p.users):
            self.p.users[name] = User(
                key=f"principal:{name}",
                name=name,
                email="",
                initials=None,
                permission_level=None,
                source="history",
            )

    # -- settings
    def read_settings(self) -> None:
        tm4: dict[str, Any] = {"structure": self.p.root_overrides}
        for name in (
            "project_settings",
            "project_metadata",
            "category_definitions",
            "preview_settings",
        ):
            path = self.database / f"{name}.json"
            if path.is_file():
                data = self.load(path)
                if data is not None:
                    tm4[name] = data
        if self.commons is not None:
            for name in ("structures", "metadata", "category_definitions"):
                path = self.commons / f"{name}.json"
                if path.is_file():
                    data = self.load(path)
                    if data is not None:
                        tm4.setdefault("commons", {})[name] = data
        tm4["subproject_metadata"] = {
            s.path: s.overrides for s in self.p.subs.values() if s.overrides
        }
        tm4["task_metadata_overrides"] = {
            t.key.removeprefix("task:"): t.metadata_overrides
            for t in self.p.tasks.values()
            if t.metadata_overrides
        }
        self.p.settings = tm4

    # -- subproject types
    def infer_subproject_types(self) -> None:
        for sub in self.p.subs.values():
            sub.subproject_type = self._subproject_type(sub)

    def _subproject_type(self, sub: Sub) -> str:
        for key in ("subproject_type", "type"):
            explicit = sub.overrides.get(key)
            if isinstance(explicit, str) and explicit:
                return explicit.lower()
        for pattern, kind in _NAME_TYPES:
            if pattern.match(sub.name):
                return kind
        mode = (sub.mode or "").lower()
        children = [self.p.subs[c] for c in sub.children]
        if mode == "asset":
            return "asset" if sub.has_tasks or not children else GENERIC_SUBPROJECT_TYPE
        if mode == "shot":
            if sub.has_tasks or not children:
                return "shot"
            if any(c.has_tasks for c in children):
                return "sequence"
            return GENERIC_SUBPROJECT_TYPE
        if mode in SUBPROJECT_TYPES:
            return mode
        return GENERIC_SUBPROJECT_TYPE


def read_project(
    root: str | Path, database: str | Path | None = None, commons: str | Path | None = None
) -> TM4Project:
    root = Path(root)
    db = Path(database) if database else root / DATABASE_DIR
    reader = _Reader(root, db, Path(commons) if commons else None)
    if not db.is_dir():
        reader.p.problem(
            Code.MISSING_PROJECT, Severity.ERROR, "TM4 database folder not found", db.as_posix()
        )
        return reader.p
    found = reader.scan()
    reader.read_structure()
    reader.read_tasks(found["*.ttask"])
    reader.read_works(found["*.twork"])
    reader.read_publish_versions(found["*.tpub"])
    reader.read_users()
    reader.add_history_users()
    reader.infer_subproject_types()
    reader.read_settings()
    return reader.p
