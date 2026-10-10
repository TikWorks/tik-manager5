"""This machine's relay settings: the shared secret per project, and offline mode.

The relay's address is project-wide and shared (a ``relay`` annotation on the
project record). The secret is not: it lives only on each machine, in a file only
its user can read, never in a record (records are write-once and travel with the
project folder)::

    Windows   %APPDATA%\\Tik\\relay.json
    others    $XDG_CONFIG_HOME/tik/relay.json, else ~/.config/tik/relay.json

``TIK_RELAY_CONFIG`` points at another file. ``TIK_RELAY_SECRET`` supplies the
secret for every project (render farms, CI). ``TIK_RELAY_OFFLINE=1`` turns offline
mode on for every project.

Offline mode is a deliberate choice for when the relay is down and work must go
on: numbers are claimed with claim files alone, as without a relay, which brings
back the risk of two machines taking the same number on a sync folder. Claims made
that way are marked ``relay: offline`` and the next relay claim starts above them.
"""

from __future__ import annotations

import json
import os
import secrets
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

__all__ = [
    "CONFIG_ENV",
    "SECRET_ENV",
    "OFFLINE_ENV",
    "LocalRelaySettings",
    "ProjectRelaySettings",
    "default_config_path",
]

CONFIG_ENV = "TIK_RELAY_CONFIG"
SECRET_ENV = "TIK_RELAY_SECRET"
OFFLINE_ENV = "TIK_RELAY_OFFLINE"

_IS_WINDOWS = sys.platform == "win32"


def default_config_path() -> Path:
    override = os.environ.get(CONFIG_ENV)
    if override:
        return Path(override)
    if _IS_WINDOWS:
        base = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
        return Path(base) / "Tik" / "relay.json"
    xdg = os.environ.get("XDG_CONFIG_HOME")
    base = Path(xdg) if xdg and os.path.isabs(xdg) else Path.home() / ".config"
    return base / "tik" / "relay.json"


def _truthy(value: str | None) -> bool:
    return (value or "").strip().lower() in ("1", "true", "yes", "on")


@dataclass(frozen=True)
class ProjectRelaySettings:
    secret: str | None = None
    offline: bool = False


class LocalRelaySettings:
    """Reads and writes this user's relay file. Reads every time: it is tiny."""

    def __init__(self, path: str | os.PathLike[str] | None = None, env: dict | None = None):
        self._path = Path(path) if path is not None else None
        self._env = env

    @property
    def path(self) -> Path:
        return self._path if self._path is not None else default_config_path()

    def _getenv(self, name: str) -> str | None:
        env = self._env if self._env is not None else os.environ
        return env.get(name)

    def _load(self) -> dict[str, Any]:
        try:
            with open(self.path, encoding="utf-8") as handle:
                doc = json.load(handle)
        except (FileNotFoundError, NotADirectoryError):
            return {"projects": {}}
        except (OSError, ValueError):
            return {"projects": {}}
        if not isinstance(doc, dict) or not isinstance(doc.get("projects"), dict):
            return {"projects": {}}
        return doc

    def for_project(self, project_id: str) -> ProjectRelaySettings:
        entry = self._load()["projects"].get(project_id)
        entry = entry if isinstance(entry, dict) else {}
        secret = self._getenv(SECRET_ENV) or entry.get("secret") or None
        offline = _truthy(self._getenv(OFFLINE_ENV)) or entry.get("offline") is True
        return ProjectRelaySettings(
            secret=str(secret) if secret else None,
            offline=offline,
        )

    def set_secret(self, project_id: str, secret: str) -> Path:
        if not secret or not secret.strip():
            raise ValueError("the relay secret is empty")
        return self._update(project_id, secret=secret.strip())

    def set_offline(self, project_id: str, offline: bool) -> Path:
        return self._update(project_id, offline=bool(offline))

    def forget(self, project_id: str) -> Path:
        doc = self._load()
        doc["projects"].pop(project_id, None)
        return self._save(doc)

    def _update(self, project_id: str, **fields: Any) -> Path:
        doc = self._load()
        entry = doc["projects"].get(project_id)
        entry = dict(entry) if isinstance(entry, dict) else {}
        entry.update(fields)
        doc["projects"][project_id] = entry
        return self._save(doc)

    def _save(self, doc: dict[str, Any]) -> Path:
        path = self.path
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        tmp = path.with_name(f".{path.name}.{secrets.token_hex(6)}.tmp")
        data = json.dumps(doc, indent=2, sort_keys=True).encode("utf-8")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600)
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(data)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp, path)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise
        return path
