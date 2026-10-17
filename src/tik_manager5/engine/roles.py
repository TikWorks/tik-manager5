"""Roles: named bundles of capabilities (decision 0013, docs/schema.md "Roles").

The presets reproduce Tik Manager 4's four permission levels exactly (observer 0, artist 1,
lead 2 "Experienced", admin 3) plus supervisor (a lead who promotes), owner and external,
and the two services TM5 runs itself. Studios add roles, or change a preset other than
owner, in the ``roles`` settings section (``{label, capabilities, description}`` per
name); a project may add its own on top. Rights are resolved when they are checked, so a
role edit applies at once.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

from tik_manager5.engine.auth import CAPABILITIES, CONFIGURE_GROUP, expand

__all__ = [
    "Role",
    "PRESETS",
    "OWNER",
    "LEVELS",
    "TM4_LEVEL_ROLES",
    "role_definitions",
    "role_capabilities",
    "lowest_role_with",
]

OWNER = "owner"


@dataclass(frozen=True)
class Role:
    name: str
    label: str
    capabilities: frozenset[str]
    description: str = ""
    preset: bool = False
    tm4: str = ""
    order: int = 100
    extra: Mapping[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "label": self.label,
            "capabilities": sorted(self.capabilities),
            "description": self.description,
            "preset": self.preset,
            "tm4": self.tm4,
        }


_OBSERVER = frozenset({"read_meta", "read_files"})
_ARTIST = _OBSERVER | {"write_work_versions", "publish"}
_LEAD = _ARTIST | {"create_structure", "review", "assign"}
_ADMIN = _LEAD | CONFIGURE_GROUP | {"configure"}

#: The presets, lowest first. ``owner`` is ``admin`` plus being the only one who grants
#: owner or manage_access, edits roles, and counts for the last-owner rule.
PRESETS: dict[str, Role] = {
    r.name: r
    for r in (
        Role(
            "observer",
            "Observer",
            _OBSERVER,
            "Looks at everything, changes nothing (TM4 level 0).",
            True,
            "0 Observer",
            0,
        ),
        Role(
            "artist",
            "Artist",
            frozenset(_ARTIST),
            "Saves work versions and publishes; deletes, renames and omits their own "
            "unpublished work (TM4 level 1, Generic).",
            True,
            "1 Generic",
            1,
        ),
        Role(
            "lead",
            "Lead",
            frozenset(_LEAD),
            "An artist who also creates, renames and restores subprojects, tasks and "
            "categories, deletes empty ones, reviews and assigns (TM4 level 2, Experienced).",
            True,
            "2 Experienced",
            2,
        ),
        Role(
            "supervisor",
            "Supervisor",
            frozenset(_LEAD | {"promote"}),
            "A lead who also promotes and sets live publish versions (TM4 left this to admins).",
            True,
            "",
            3,
        ),
        Role(
            "admin",
            "Admin",
            frozenset(_ADMIN),
            "A lead who also deletes anyone's work and published work, promotes, and manages "
            "settings, trackers, people and projects (TM4 level 3, Admin).",
            True,
            "3 Admin",
            4,
        ),
        Role(
            OWNER,
            "Owner",
            frozenset(_ADMIN),
            "An admin who also makes owners and admins and edits roles. A studio always keeps one.",
            True,
            "",
            5,
        ),
        Role(
            "external",
            "External",
            frozenset(),
            "Someone outside the studio: only what their assignments give.",
            True,
            "",
            6,
        ),
        Role(
            "tik-farm",
            "Farm",
            frozenset({"read_meta", "read_files", "write_work_versions", "publish", "act_for"}),
            "The render farm: publishes for the person who sent the job.",
            True,
            "",
            7,
        ),
        Role(
            "tik-tracker-sync",
            "Tracker sync",
            frozenset(
                {
                    "read_meta",
                    "read_files",
                    "create_structure",
                    "delete_nonempty",
                    "manage_integrations",
                }
            ),
            "Production tracker sync: builds and hides the structure the tracker drives.",
            True,
            "",
            8,
        ),
    )
}

#: The order of the four TM4 levels, as their roles.
LEVELS = ("observer", "artist", "lead", "admin")
#: A TM4 user's ``permissionLevel`` -> the role that does exactly what it did.
TM4_LEVEL_ROLES = {0: "observer", 1: "artist", 2: "lead", 3: "admin"}


def _role(name: str, value: Mapping[str, Any], base: Role | None) -> Role | None:
    caps = value.get("capabilities")
    if not isinstance(caps, (list, tuple)):
        return base
    known = frozenset(c for c in caps if c in CAPABILITIES)
    return Role(
        name,
        str(value.get("label") or (base.label if base else name)),
        expand(known),
        str(value.get("description") or (base.description if base else "")),
        preset=base is not None,
        tm4=base.tm4 if base else "",
        order=base.order if base else 50,
    )


def role_definitions(*layers: Mapping[str, Any] | None) -> dict[str, Role]:
    """Every role: the presets, then each layer's ``roles`` definitions on top (the
    studio's, then the project's). ``owner`` never changes."""
    roles = dict(PRESETS)
    for layer in layers:
        for name, value in (layer or {}).items():
            if name == OWNER or not isinstance(value, Mapping):
                continue
            made = _role(name, value, roles.get(name))
            if made is not None:
                roles[name] = made
    return dict(sorted(roles.items(), key=lambda kv: (kv[1].order, kv[0])))


def role_capabilities(name: str | None, roles: Mapping[str, Role] | None = None) -> frozenset[str]:
    """The capabilities role ``name`` holds; nothing for an unknown or empty name."""
    if not name:
        return frozenset()
    role = (roles or PRESETS).get(str(name))
    return role.capabilities if role is not None else frozenset()


def lowest_role_with(
    capability: str, roles: Mapping[str, Role] | None = None, among: Iterable[str] = ()
) -> Role | None:
    """The lowest role holding ``capability`` (TM4's level order, custom roles between),
    for the sentence a refusal says: 'needs Lead'."""
    roles = roles or PRESETS
    names = list(among) or [n for n in roles if not n.startswith("tik-") and n != "external"]
    found = [roles[n] for n in names if n in roles and capability in roles[n].capabilities]
    return min(found, key=lambda r: (r.order, len(r.capabilities)), default=None)
