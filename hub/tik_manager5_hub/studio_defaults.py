"""The studio's defaults for the hub's own user settings (TM5-172).

TM4 copied the commons ``user_defaults.json`` into a user's settings once, when theirs was
missing or empty: a later studio change never reached existing users, and a user who
cleared their bookmarks got them back. Here the studio's ``projects`` and ``viewers``
settings (Settings > Studio) are read live through the engine's nearest-first resolution
each time the hub starts or the Settings window closes, and the user's own values in
``hub.json`` (projects root, bookmarks) and their settings file (viewers) sit on top.
"""

from __future__ import annotations

from typing import Any

from tik_manager5.engine.settings import bookmark_entries, projects_root_key
from tik_manager5_hub.api import HubApi
from tik_manager5_hub.settings import HubSettings

__all__ = ["load_studio_defaults", "resolved_items", "viewers"]


def resolved_items(api: HubApi) -> list[dict[str, Any]]:
    """Every resolved setting (``settings.get``); [] when the engine cannot say."""
    try:
        params = {"handle": api.handle} if api.handle else {}
        return list(api.raw("settings.get", **params).get("items") or [])
    except Exception:  # noqa: BLE001 - an older sidecar or no studio: nothing to add
        return []


def load_studio_defaults(
    api: HubApi, settings: HubSettings, items: list[dict[str, Any]] | None = None
) -> None:
    """Put the studio's projects root (this OS) and bookmarks on ``settings`` (in memory
    only; ``hub.json`` keeps the user's own)."""
    items = resolved_items(api) if items is None else items
    root_key = projects_root_key()
    settings.studio_projects_root = ""
    settings.studio_bookmarks = []
    for item in items:
        if item.get("section") != "projects":
            continue
        if item.get("key") == root_key:
            settings.studio_projects_root = str(item.get("value") or "")
        elif item.get("key") == "bookmarks":
            settings.studio_bookmarks = bookmark_entries(item.get("value"))


def viewers(api: HubApi, items: list[dict[str, Any]] | None = None) -> dict[str, str]:
    """``{viewer key: program}``: the user's, else the studio's, per file type."""
    items = resolved_items(api) if items is None else items
    return {
        str(i["key"]): str(i.get("value") or "") for i in items if i.get("section") == "viewers"
    }
