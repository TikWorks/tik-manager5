"""``sqlite3``, or a stand-in where the DCC's Python comes without it.

Krita's AppImages for Linux leave the module out. Everything Tik Manager keeps in SQLite is
this machine's own shortcut (the project index cache, the local files DB), never the truth,
so the engine has to import and run there. ``connect`` then raises ``Error``, which callers
already handle for a file they cannot open: a project is indexed in memory instead.

Import it as ``from tik_manager5.core import sqlite as sqlite3``.
"""

from __future__ import annotations

from typing import Any

__all__ = ["AVAILABLE", "Connection", "DatabaseError", "Error", "Row", "connect"]

try:
    from sqlite3 import Connection, DatabaseError, Error, Row, connect

    AVAILABLE = True
except ImportError:
    AVAILABLE = False

    class Error(Exception):  # type: ignore[no-redef]
        """Stands in for ``sqlite3.Error``."""

    class DatabaseError(Error):  # type: ignore[no-redef]
        """Stands in for ``sqlite3.DatabaseError``: a damaged file, so never raised here."""

    class Connection:  # type: ignore[no-redef]
        """Only a name for annotations."""

    class Row:  # type: ignore[no-redef]
        """Only a name for ``row_factory``."""

    def connect(*_args: Any, **_kwargs: Any) -> Any:
        raise Error("this application's Python comes without SQLite")
