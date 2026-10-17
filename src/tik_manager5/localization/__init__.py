"""Local work: TM4's Localization, done safely (decision 0014, docs/design/local-work.md).

Artists work in a Local Cache Folder on their own machine and send only what is needed to
the studio's project folder, which saves space, time and bandwidth. Every version stays a
central write-once record with a centrally claimed number; only its file may live on one
machine. ``Engine.locate`` tells every reader where a file is.
"""

from __future__ import annotations

from tik_manager5.localization.area import (
    LOCAL_FILES_ENV,
    MARKER_NAME,
    LocalArea,
    area_name,
    areas,
    check_cache_folder,
    default_cache_folder,
    find_area_root,
)
from tik_manager5.localization.db import LocalDB
from tik_manager5.localization.locate import Localizer, version_rel_path
from tik_manager5.localization.policy import Effective, effective
from tik_manager5.localization.storage import (
    BADGES,
    STORAGE,
    STORAGE_STATES,
    SYNC_REQUEST,
    WHERE,
    Location,
    badge,
    body_storage,
    storage_annotation,
    storage_state,
)

__all__ = [
    "BADGES",
    "LOCAL_FILES_ENV",
    "MARKER_NAME",
    "STORAGE",
    "STORAGE_STATES",
    "SYNC_REQUEST",
    "WHERE",
    "Effective",
    "LocalArea",
    "LocalDB",
    "Localizer",
    "Location",
    "area_name",
    "areas",
    "badge",
    "body_storage",
    "check_cache_folder",
    "default_cache_folder",
    "effective",
    "find_area_root",
    "storage_annotation",
    "storage_state",
    "version_rel_path",
]
