"""Turn a Tik Manager 4 commons folder into a studio (TM5-126, ``tik studio import-tm4``).

A TM4 commons holds what every TM4 project shares; a TM5 studio is the same thing made on
purpose (decision 0013). Importing one:

- ``category_definitions.json``, ``metadata.json`` and ``preview_settings.json`` become the
  studio's ``categories``, ``metadata`` and ``preview`` settings: only what differs from
  TM4's (and TM5's) defaults, each value checked; anything TM5 cannot hold is reported,
  never guessed.
- ``structures.json``: the structures that are not TM4's five become studio templates
  (``<studio>/templates/tm4_structures.json``, read as TM4's own format).
- ``management_settings.json``'s ``commons_id`` goes to the studio record's ``meta.tm4``
  (or a ``tm4_commons`` annotation on a studio that already existed), so a TM4 project
  locked to that commons imports bound to this studio and accepted by it.
- ``users.json`` becomes studio people with TM4's exact levels as role grants (0 observer,
  1 artist, 2 lead, 3 admin) and a proposed login that is bound only when the admin
  confirms it. Passwords are never read: only the name, initials, email and level are.
  TM4's four seeded accounts (Admin, Experienced, Generic, Observer) arrive deactivated
  and flagged, with no alias, so work they made shows "unknown (TM4: Generic)".
- TM4 plugins in the studio folder are listed for approval (``tik studio approve-plugins``).

Everything is idempotent: people get ids derived from the commons id and their TM4 name,
settings already set to the same value are not written again.

Standard library only.
"""

from __future__ import annotations

import json
import os
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from tik_manager5.core import settings as st
from tik_manager5.core.ids import derived_id
from tik_manager5.engine.settings import STUDIO_RECORD_ID

__all__ = [
    "SEEDED_ACCOUNTS",
    "CommonsPlan",
    "TM4Person",
    "author_names",
    "commons_id_of",
    "import_commons",
    "proposed_login",
    "read_commons",
    "studio_commons_id",
]

#: TM4's ``defaults/users.json``: every TM4 commons starts with these four, sharing one
#: published password. They are imported deactivated and flagged.
SEEDED_ACCOUNTS = {"Admin": 3, "Experienced": 2, "Generic": 1, "Observer": 0}

#: TM4's ``preview_settings.json`` keys whose snake case is not TM5's key.
_PREVIEW_KEYS = {"ShowFPS": "show_fps"}


def _snake(name: str) -> str:
    return _PREVIEW_KEYS.get(name) or re.sub(r"(?<!^)(?=[A-Z])", "_", name).lower()


def proposed_login(name: str) -> str:
    """A login to propose for a TM4 user: ``John Smith`` -> ``john.smith``. Only a
    proposal: the admin confirms or corrects it."""
    parts = re.split(r"\s+", name.strip().casefold())
    return ".".join(p for p in parts if p)


@dataclass
class TM4Person:
    tm4_name: str
    name: str
    initials: str
    email: str
    level: int | None
    role: str
    login: str  # proposed
    seeded: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "tm4_name": self.tm4_name,
            "name": self.name,
            "initials": self.initials,
            "email": self.email,
            "level": self.level,
            "role": self.role,
            "login": self.login,
            "seeded": self.seeded,
        }


@dataclass
class CommonsPlan:
    folder: Path
    commons_id: str | None
    name: str
    settings: list[tuple[str, str, Any]] = field(default_factory=list)
    templates: dict[str, Any] = field(default_factory=dict)
    people: list[TM4Person] = field(default_factory=list)
    plugins: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "folder": str(self.folder),
            "commons_id": self.commons_id,
            "name": self.name,
            "settings": [{"section": s, "key": k, "value": v} for s, k, v in self.settings],
            "templates": sorted(self.templates),
            "people": [p.to_dict() for p in self.people],
            "plugins": list(self.plugins),
            "notes": list(self.notes),
        }


def _load(path: Path, notes: list[str]) -> Any:
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        notes.append(f"{path.name}: could not be read ({exc}); skipped")
        return None


def commons_id_of(folder: str | os.PathLike[str]) -> str | None:
    """The ``commons_id`` of a TM4 commons folder (``management_settings.json``)."""
    data = _load(Path(folder) / "management_settings.json", [])
    value = data.get("commons_id") if isinstance(data, Mapping) else None
    return str(value) if value else None


def _checked(section: str, key: str, value: Any, notes: list[str], what: str) -> Any:
    try:
        return st.check_value(section, key, value, "studio")
    except st.InvalidSetting as exc:
        notes.append(f"{what}: {exc}; kept out")
        return None


def read_commons(folder: str | os.PathLike[str]) -> CommonsPlan:
    """What importing the commons at ``folder`` would write. Reads only."""
    from tik_manager5.engine.project import is_email
    from tik_manager5.engine.roles import TM4_LEVEL_ROLES
    from tik_manager5.engine.templates import BUILTIN_TEMPLATES

    root = Path(folder)
    plan = CommonsPlan(root, commons_id_of(root), root.name)
    notes = plan.notes
    if not (root / "users.json").is_file() and not (root / "category_definitions.json").is_file():
        notes.append(f"{root} holds no users.json or category_definitions.json: not a TM4 commons")

    # A commons is compared to TM4's own defaults: a category it never changed stays
    # TM5's default, which may differ (TM5_CATEGORY_EXTRACTS).
    defaults = st.tm4_default_categories()
    categories = _load(root / "category_definitions.json", notes)
    if isinstance(categories, Mapping):
        for name, raw in categories.items():
            if not isinstance(raw, Mapping):
                continue
            value = {k: raw[k] for k in ("type", "archived", "validations", "extracts") if k in raw}
            dropped = sorted(set(raw) - set(value))
            if dropped:
                notes.append(f"category {name}: {', '.join(dropped)} has no place in TM5; kept out")
            value.setdefault("archived", False)
            checked = _checked("categories", str(name), value, notes, f"category {name}")
            if checked is not None and checked != defaults.get(name):
                plan.settings.append(("categories", str(name), checked))

    meta_defaults = st.default_metadata_definitions()
    metadata = _load(root / "metadata.json", notes)
    if isinstance(metadata, Mapping):
        for key, raw in metadata.items():
            if not isinstance(raw, Mapping):
                continue
            value = {k: raw[k] for k in ("type", "default", "enum") if k in raw}
            checked = _checked("metadata", str(key), value, notes, f"metadata {key}")
            if checked is not None and checked != _normal(meta_defaults.get(key)):
                plan.settings.append(("metadata", str(key), checked))

    preview = _load(root / "preview_settings.json", notes)
    if isinstance(preview, Mapping):
        section = st.section("preview")
        for tm4_key, raw in preview.items():
            key = _snake(str(tm4_key))
            definition = section.key(key)
            if definition is None:
                notes.append(f"preview {tm4_key}: TM5 has no such preview setting; kept out")
                continue
            checked = _checked("preview", key, raw, notes, f"preview {tm4_key}")
            if key == "thumbnail_resolution" and checked == st.TM4_THUMBNAIL_RESOLUTION:
                continue  # TM4's default, never chosen: TM5's bigger one applies (TM5-195)
            if checked is not None and checked != definition.default:
                plan.settings.append(("preview", key, checked))

    structures = _load(root / "structures.json", notes)
    if isinstance(structures, Mapping):
        builtin = {t.id for t in BUILTIN_TEMPLATES}
        for key, raw in structures.items():
            if isinstance(raw, Mapping) and str(key) not in builtin:
                plan.templates[str(key)] = raw

    users = _load(root / "users.json", notes)
    if isinstance(users, Mapping):
        for tm4_name, raw in users.items():
            info = raw if isinstance(raw, Mapping) else {}
            # Only these fields are read: "pass" (a password hash) never leaves the file.
            level = info.get("permissionLevel")
            level = int(level) if isinstance(level, (int, float)) else None
            role = TM4_LEVEL_ROLES.get(level if level is not None else 1, "artist")
            if level is not None and level > 3:
                role = "admin"
            seeded = SEEDED_ACCOUNTS.get(str(tm4_name)) == level
            # TM4 never checked emails: one TM5 cannot hold (``ann@studiox``) is left out.
            email = str(info.get("email") or "").strip()
            if email and not is_email(email):
                notes.append(f"user {tm4_name}: email {email!r} is not an address; kept out")
                email = ""
            plan.people.append(
                TM4Person(
                    tm4_name=str(tm4_name),
                    name=str(tm4_name),
                    initials=str(info.get("initials") or "")[:4],
                    email=email,
                    level=level,
                    role=role,
                    login="" if seeded else proposed_login(str(tm4_name)),
                    seeded=seeded,
                )
            )

    for path in sorted(root.glob("plugins/**/*.py")):
        if not path.name.startswith("_"):
            plan.plugins.append(path.relative_to(root).as_posix())
    return plan


def _normal(value: Any) -> Any:
    if not isinstance(value, Mapping):
        return value
    try:
        return st.check_value("metadata", "x", dict(value), "studio")
    except st.InvalidSetting:
        return value


def studio_commons_id(studio) -> str | None:
    """The TM4 commons id a studio was imported from, or None."""
    engine = studio._fresh()
    value = engine.index.value(STUDIO_RECORD_ID, "tm4_commons") if engine is not None else None
    if isinstance(value, Mapping) and value.get("commons_id"):
        return str(value["commons_id"])
    record = studio.record()
    tm4 = (record.meta.get("tm4") if record is not None else None) or {}
    return str(tm4["commons_id"]) if isinstance(tm4, Mapping) and tm4.get("commons_id") else None


def _person_id(commons_id: str | None, tm4_name: str) -> str:
    # Per studio store, so the studio record's fixed id is a fine parent.
    return derived_id(STUDIO_RECORD_ID, f"tm4:{commons_id or ''}:person:{tm4_name.casefold()}")


def import_commons(
    plan: CommonsPlan,
    studio_folder: str | os.PathLike[str],
    principal,
    *,
    studio_name: str | None = None,
    logins: Mapping[str, str] | None = None,
    accept_proposed_logins: bool = False,
    host: str | None = None,
) -> dict[str, Any]:
    """Apply ``plan`` to the studio at ``studio_folder``, making the studio when there is
    none (``principal`` founds it and owns it). Returns what was done."""
    from tik_manager5.engine.grants import Grants
    from tik_manager5.engine.identity import resolve
    from tik_manager5.engine.people import People
    from tik_manager5.engine.project import is_email
    from tik_manager5.engine.settings import Studio
    from tik_manager5.engine.studios import KnownStudios

    folder = Path(studio_folder)
    tm4_meta = {
        "commons_id": plan.commons_id,
        "commons_name": plan.name,
        "folder": str(plan.folder),
    }
    reader = Studio(folder, principal, host=host, max_age=0)
    made = reader.record() is None
    if made:
        Studio.init(folder, studio_name or plan.name, principal, host=host, meta={"tm4": tm4_meta})
        reader.expire()
    me = resolve(reader, mode=reader.mode(), host=host, service=False).principal
    # Cached reads are safe: every write here refreshes first, and its own writes expire it.
    studio = Studio(folder, me, host=host)
    done: dict[str, Any] = {
        "studio": studio.status(),
        "made": made,
        "settings": 0,
        "templates": [],
        "people": [],
        "plugins": list(plan.plugins),
        "notes": list(plan.notes),
    }
    if not made and plan.commons_id and studio_commons_id(studio) != plan.commons_id:
        studio.annotate(STUDIO_RECORD_ID, "tm4_commons", tm4_meta, reserved=True)

    for section, key, value in plan.settings:
        if studio.values(section).get(key) == value:
            continue
        studio.set(section, key, value)
        done["settings"] += 1

    if plan.templates:
        target = folder / "templates" / "tm4_structures.json"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(plan.templates, indent=2, sort_keys=True), encoding="utf-8")
        done["templates"] = sorted(plan.templates)

    people = People(studio)
    grants = Grants(studio)
    confirmed = {k.casefold(): v for k, v in (logins or {}).items()}
    for tm4 in plan.people:
        pid = _person_id(plan.commons_id, tm4.tm4_name)
        key = tm4.tm4_name.casefold()
        login = confirmed.get(key)
        if login is None and accept_proposed_logins and not tm4.seeded:
            login = tm4.login
        entry = {**tm4.to_dict(), "id": pid, "bound_login": "", "state": "exists"}
        existing = people.find(pid)
        if existing is None and not tm4.seeded:
            # A login the admin confirmed names the person (often the importer, the founder).
            confirmed_person = people.by_login(confirmed[key]) if key in confirmed else None
            tag = f"tm4:{tm4.tm4_name}"
            existing = (
                confirmed_person
                or next((p for p in people.list() if tag in p.aliases), None)
                or people.by_name(tm4.name)
            )
        if existing is None:
            name = tm4.name
            if people.by_name(name) is not None:
                name = f"{name} (TM4)"
            free = login if login and people.by_login(login) is None else ""
            aliases = [] if tm4.seeded else [tm4.tm4_name, f"tm4:{tm4.tm4_name}"]
            email = tm4.email if is_email(tm4.email) else ""
            if tm4.email and not email:
                done["notes"].append(f"{tm4.name}: email {tm4.email!r} is not an address; kept out")
            person = people.add(
                name,
                logins=[free] if free else [],
                email=email,
                initials=tm4.initials,
                aliases=aliases,
                id=pid,
            )
            entry["state"] = "added"
            entry["bound_login"] = free
            if login and not free:
                done["notes"].append(f"{tm4.name}: login {login} is someone else's; not bound")
            try:
                grants.set_role(person.id, tm4.role)
            except Exception as exc:  # noqa: BLE001 - reported, never half-silent
                done["notes"].append(f"{tm4.name}: role {tm4.role} not given ({exc})")
            if tm4.seeded:
                people.deactivate(person.id)
                entry["state"] = "added, deactivated (TM4's seeded account)"
        else:
            entry["id"] = existing.id
            # An existing person keeps their roles; only what is missing is filled in. A
            # person still named after their login (a founder) takes the TM4 full name.
            if (
                not tm4.seeded
                and existing.name.casefold() in {x.casefold() for x in existing.logins}
                and existing.name != tm4.name
                and people.by_name(tm4.name) is None
            ):
                people.rename(existing.id, tm4.name)
            if tm4.email and not existing.email and is_email(tm4.email):
                people.set_email(existing.id, tm4.email)
            if tm4.initials and not existing.initials:
                people.set_initials(existing.id, tm4.initials)
            if not tm4.seeded and f"tm4:{tm4.tm4_name}" not in existing.aliases:
                people.add_alias(existing.id, f"tm4:{tm4.tm4_name}")
                if tm4.tm4_name not in existing.aliases and tm4.tm4_name not in existing.logins:
                    people.add_alias(existing.id, tm4.tm4_name)
                entry["state"] = "matched an existing person"
            if login and login not in existing.logins and people.by_login(login) is None:
                people.bind_login(existing.id, login)
                entry["bound_login"] = login
            # A person an earlier, interrupted import made but never gave a role gets it now.
            # Revoked grants count: a role an admin took away stays away.
            if (
                existing.id == pid
                and not tm4.seeded
                and not any(g.body.get("principal_id") == pid for g in grants.list(live=False))
            ):
                try:
                    grants.set_role(pid, tm4.role)
                except Exception as exc:  # noqa: BLE001 - reported, never half-silent
                    done["notes"].append(f"{tm4.name}: role {tm4.role} not given ({exc})")
        done["people"].append(entry)
    KnownStudios.load().remember(studio)
    return done


def author_names(engine) -> dict[str, str]:
    """How the hub names whoever wrote a record in this project: each studio person by id,
    alias and login; a TM4 user (from an import) no person claims as "unknown (TM4: X)"."""
    names: dict[str, str] = {}
    for record in engine.index.records("principal"):
        tm4 = record.meta.get("tm4") or {}
        tm4_name = str(record.body.get("name") or "")
        if isinstance(tm4, Mapping) and str(tm4.get("key", "")).startswith("principal:"):
            names[tm4_name] = f"unknown (TM4: {tm4_name})"
    studio = None
    try:
        from tik_manager5.engine.access import studio_applies

        studio = engine.studio() if studio_applies(engine) else None
    except Exception:  # noqa: BLE001
        studio = None
    if studio is not None:
        from tik_manager5.engine.people import People

        for person in People(studio).list():
            label = person.display_name
            names[person.id] = label
            for alias in (*person.aliases, *person.logins):
                names[alias] = label
                if alias.startswith("tm4:"):
                    names[alias[4:]] = label
    return names


def studio_for_commons(commons_id: str, principal, *, host: str | None = None):
    """The studio this machine knows that was imported from ``commons_id``, or None."""
    from tik_manager5.engine.settings import Studio, studio_folder
    from tik_manager5.engine.studios import KnownStudios

    folders = [e.folder() for e in KnownStudios.load().entries]
    default = studio_folder()
    if default:
        folders.append(str(default))
    seen = set()
    for folder in folders:
        if not folder or folder in seen:
            continue
        seen.add(folder)
        studio = Studio(folder, principal, host=host, max_age=0)
        try:
            if studio.record() is not None and studio_commons_id(studio) == commons_id:
                return studio
        except Exception:  # noqa: BLE001 - an unreachable studio is not this one
            continue
    return None


def bind_imported_project(engine, tm4_settings: Mapping[str, Any]) -> str:
    """After ``tik import-tm4``: a project TM4 locked to a commons (``commons_id`` in its
    ``project_settings.json``) is bound to the studio imported from that commons and
    accepted by it; an unrestricted one is personal. Returns a sentence saying which."""
    project_settings = tm4_settings.get("project_settings") or {}
    commons_id = (
        project_settings.get("commons_id") if isinstance(project_settings, Mapping) else None
    )
    project_id = engine.ctx.project_id()
    current = engine.index.current(project_id, "studio") if project_id else None
    if not commons_id:
        if current is None or current.body.get("value") is not None:
            engine.bind_studio(None)
        return "TM4 project was unrestricted: imported as a personal project"
    studio = studio_for_commons(str(commons_id), engine.principal, host=engine.ctx.host)
    if studio is None:
        name = project_settings.get("commons_name") or commons_id
        return (
            f"TM4 project is locked to commons {name}, which no studio here was imported "
            "from: import it first (tik studio import-tm4 COMMONS), then import again"
        )
    from tik_manager5.engine.identity import resolve

    me = resolve(studio, mode=studio.mode(), host=engine.ctx.host, service=False).principal
    from tik_manager5.engine.settings import Studio

    acting = Studio(studio.folder, me, host=engine.ctx.host, max_age=0)
    bound = current.body.get("value") if current is not None else None
    if not (isinstance(bound, Mapping) and bound.get("uid") == studio.uid):
        engine.bind_studio(acting)
    return f"bound to studio {studio.name} and accepted by it (TM4 commons {commons_id})"
