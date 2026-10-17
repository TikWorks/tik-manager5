"""The localization in effect for one person in one project (decision 0014, item 4).

The studio and the project set a policy (``localization`` settings: off, optional, on by
default, required) and what may go local. The artist's own ``local_cache`` settings say
what they want: the switch, a choice per project id (so a freelancer can localize Studio
X's project only) and Cache Work Files / Cache Publish Files. The effective value is the
artist's choice clamped by the policy: ``required`` forces it on, ``off`` forces it off.
TM4 had only the artist's switch, so one artist's Cache Publish Files made publishes
unreachable for everyone.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

__all__ = ["Effective", "effective"]


@dataclass(frozen=True)
class Effective:
    """What localization does for this person in this project."""

    #: The project's (or studio's) policy: off, optional, default_on or required.
    policy: str = "off"
    #: Localization is on for this project.
    enabled: bool = False
    #: The policy decides it (off or required): the artist's switch is locked.
    locked: bool = True
    #: Work versions are saved in the Local Cache Folder.
    cache_works: bool = False
    #: Publish versions may be recorded before their package is at the studio.
    cache_publishes: bool = False
    #: ``local_then_send`` or ``direct``; always direct while localization is off.
    publish_staging: str = "direct"
    send_source_on_publish: bool = True
    auto_send_latest: bool = False
    send_on_close: bool = True
    send_when_idle_minutes: int = 0
    max_unsent_days: int = 0
    keep_local_after_send: bool = True
    pull_on_open: bool = True
    cache_limit_gb: int = 0
    #: The Local Cache Folder on this machine.
    cache_folder: str = ""
    #: Where the artist's choice comes from: "policy", "project" (chosen for this
    #: project), "switch" (the general switch) or "default".
    source: str = "policy"
    #: Why it is what it is, as a sentence for the hub.
    reason: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _get(settings: Any, section: str, key: str, default: Any) -> Any:
    value = settings.get(section, key, None)
    return default if value is None else value


def effective(settings: Any, project_id: str | None) -> Effective:
    """The localization in effect, from a :class:`ResolvedSettings` (the user's
    ``local_cache`` and the project's or studio's ``localization``)."""
    from tik_manager5.localization.area import default_cache_folder

    policy = str(_get(settings, "localization", "policy", "off"))
    folder = str(_get(settings, "local_cache", "cache_folder", "") or "").strip()
    folder = folder or str(default_cache_folder())
    common = {
        "policy": policy,
        "send_source_on_publish": bool(
            _get(settings, "localization", "send_source_on_publish", True)
        ),
        "auto_send_latest": bool(_get(settings, "localization", "auto_send_latest", False)),
        "send_on_close": bool(_get(settings, "localization", "send_on_close", True)),
        "send_when_idle_minutes": int(
            _get(settings, "localization", "send_when_idle_minutes", 0) or 0
        ),
        "max_unsent_days": int(_get(settings, "localization", "max_unsent_days", 0) or 0),
        "keep_local_after_send": bool(
            _get(settings, "localization", "keep_local_after_send", True)
        ),
        "pull_on_open": bool(_get(settings, "local_cache", "pull_on_open", True)),
        "cache_limit_gb": int(_get(settings, "local_cache", "cache_limit_gb", 0) or 0),
        "cache_folder": str(Path(folder)),
    }
    if policy == "off" or project_id is None:
        return Effective(
            enabled=False,
            locked=True,
            source="policy",
            reason="Localization is off for this project; every file is saved at the studio.",
            **common,
        )
    projects = _get(settings, "local_cache", "projects", {}) or {}
    chosen = projects.get(project_id) if isinstance(projects, dict) else None
    switch_item = settings.item("local_cache", "enabled")
    switch_set = switch_item is not None and "user" in (switch_item.scopes or {})
    if policy == "required":
        enabled, locked, source = True, True, "policy"
        reason = "Localization is required by the studio for this project."
    elif isinstance(chosen, bool):
        enabled, locked, source = chosen, False, "project"
        reason = f"You turned Localization {'on' if chosen else 'off'} for this project."
    elif switch_set:
        enabled, locked, source = bool(switch_item.value), False, "switch"
        reason = f"Localization is {'on' if enabled else 'off'} (your setting)."
    else:
        enabled, locked, source = policy == "default_on", False, "default"
        reason = (
            "Localization is on by default for this project."
            if enabled
            else "Localization is optional for this project; it is off until you turn it on."
        )
    works = enabled and bool(_get(settings, "localization", "cache_works", True))
    works = works and bool(_get(settings, "local_cache", "cache_works", True))
    publishes = enabled and bool(_get(settings, "localization", "cache_publishes", False))
    publishes = publishes and bool(_get(settings, "local_cache", "cache_publishes", False))
    staging = str(_get(settings, "localization", "publish_staging", "local_then_send"))
    return Effective(
        enabled=enabled,
        locked=locked,
        cache_works=works,
        cache_publishes=publishes,
        publish_staging=staging if enabled else "direct",
        source=source,
        reason=reason,
        **common,
    )
