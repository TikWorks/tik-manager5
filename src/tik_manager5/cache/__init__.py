"""The disposable local cache: a SQLite index derived from a store's records and event logs.

It lives on local disk, is never shared, and can be deleted at any time. Deleting it changes
speed, never results.
"""

from tik_manager5.cache.local import (
    CACHE_SCHEMA_VERSION,
    AnnotationRef,
    LocalCache,
    RefreshSummary,
    pick_annotation,
)

__all__ = [
    "CACHE_SCHEMA_VERSION",
    "AnnotationRef",
    "LocalCache",
    "RefreshSummary",
    "pick_annotation",
]
