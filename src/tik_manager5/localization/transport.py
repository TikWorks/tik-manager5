"""``LocalCacheTransport``: the plugins' ``Transport`` for local work (decision 0014).

``tik_manager5.plugins.dcc.Transport`` sits between plugins and the bytes; until now only
``FilesystemTransport`` existed and nothing fetched. With localization on:

- ``ensure_local(path)``: a file of the project an ingestor is about to read comes from
  this machine's copy when there is one (and the studio has not replaced it since);
  otherwise, with ``pull_on_open``, its version is made available here first (verified by
  sha256), so a remote artist never imports a 2 GB cache over a VPN. Any problem returns
  the path as given: the studio's file still reads.
- ``after_write(paths)``: a file written into the Local Cache Folder that belongs to a
  version saved on this machine and never sent is queued to send when Auto-send latest is
  on. Publish staging (``.staging``) is not: a staged package is sent and recorded by the
  publish itself.
- ``before_write`` and ``is_locked`` do nothing.
"""

from __future__ import annotations

import logging
import os
from collections.abc import Iterable
from pathlib import Path
from typing import TYPE_CHECKING

from tik_manager5.core.machine import same_host

if TYPE_CHECKING:
    from tik_manager5.engine import Engine

__all__ = ["LocalCacheTransport"]

_log = logging.getLogger(__name__)


def _inside(path: Path, root: Path) -> str | None:
    """``path`` relative to ``root`` (forward slashes), or None when outside it."""
    try:
        rel = Path(os.path.abspath(path)).relative_to(Path(os.path.abspath(root)))
    except ValueError:
        return None
    return rel.as_posix()


class LocalCacheTransport:
    def __init__(self, engine: Engine):
        self.engine = engine

    def _version_at(self, rel: str):
        """The work version or publish version whose file ``rel`` is (or is inside)."""
        engine = self.engine
        found = engine.context_for_path(engine.ctx.abs_path(rel))
        if found is not None:
            return engine.index.find(found.work_version_id)
        for record in engine.index.records("publish_version"):
            for element in record.body.get("elements") or ():
                path = str(element.get("path") or "").rstrip("/")
                if path and (rel == path or rel.startswith(path + "/")):
                    return record
        return None

    def ensure_local(self, path: Path) -> Path:
        engine = self.engine
        path = Path(path)
        try:
            area = engine.local_area()
            if area is None or _inside(path, area.root) is not None:
                return path
            rel = _inside(path, engine.project_root)
            if rel is None:
                return path
            record = self._version_at(rel)
            if record is None:
                return path
            local = engine.ctx.locator(record, rel)
            if Path(local) != engine.ctx.abs_path(rel):
                return Path(local)  # this machine's own copy, still current
            found = engine.localization()
            if not (found.enabled and found.pull_on_open):
                return path
            engine.make_available([record.id])
            return Path(engine.ctx.locator(record, rel))
        except Exception as exc:  # noqa: BLE001 - the studio's file still reads
            _log.info("could not make %s available here: %s", path, exc)
            return path

    def before_write(self, path: Path) -> None:
        return None

    def after_write(self, paths: Iterable[Path]) -> None:
        engine = self.engine
        try:
            area = engine.local_area()
            if area is None or not engine.localization().auto_send_latest:
                return
            ids = []
            for path in paths:
                rel = _inside(Path(path), area.root)
                if rel is None or rel.startswith(".staging/") or rel.startswith(".tik-local/"):
                    continue
                record = self._version_at(rel)
                if record is None or record.body.get("storage") != "local":
                    continue
                if same_host(record.host, engine.ctx.host) and record.id not in ids:
                    ids.append(record.id)
            if ids:
                engine.queue_transfers("send", ids)
        except Exception as exc:  # noqa: BLE001 - the write is done; the send can wait
            _log.info("could not queue sends after a write: %s", exc)

    def is_locked(self, path: Path) -> bool:
        return False
