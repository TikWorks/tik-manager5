"""This machine's seats: which studios' gateways this user has joined, with each seat's
refresh token and sandbox folder. Never in a project or a record::

    Windows   %APPDATA%\\Tik\\seats.json
    others    $XDG_CONFIG_HOME/tik/seats.json, else ~/.config/tik/seats.json

``TIK_SEATS_CONFIG`` points at another file. The file is written only for this user
(mode 0600), like the relay's secrets (``tik_manager5.relay.local``).
"""

from __future__ import annotations

import json
import os
import re
import secrets
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from tik_manager5.seats.errors import SeatNotJoined

__all__ = ["CONFIG_ENV", "SeatProfile", "SeatProfiles", "default_config_path", "alias_for"]

CONFIG_ENV = "TIK_SEATS_CONFIG"

_IS_WINDOWS = sys.platform == "win32"
_ALIAS = re.compile(r"[^a-z0-9_-]+")


def default_config_path() -> Path:
    override = os.environ.get(CONFIG_ENV)
    if override:
        return Path(override)
    if _IS_WINDOWS:
        base = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
        return Path(base) / "Tik" / "seats.json"
    xdg = os.environ.get("XDG_CONFIG_HOME")
    base = Path(xdg) if xdg and os.path.isabs(xdg) else Path.home() / ".config"
    return base / "tik" / "seats.json"


def alias_for(name: str) -> str:
    """A short name for a seat, from the project's name: lowercase, ``-`` for the rest."""
    alias = _ALIAS.sub("-", name.strip().lower()).strip("-")
    return alias or "seat"


@dataclass
class SeatProfile:
    alias: str
    url: str
    project_id: str
    project_name: str
    seat_id: str
    seat_name: str
    sandbox: str
    refresh_token: str = ""
    cafile: str = ""

    def to_dict(self, *, secrets_too: bool = False) -> dict[str, Any]:
        out = asdict(self)
        if not secrets_too:
            out.pop("refresh_token")
        return out


class SeatProfiles:
    """Reads and writes this user's seats file. Reads every time: it is tiny."""

    def __init__(self, path: str | os.PathLike[str] | None = None):
        self._path = Path(path) if path is not None else None

    @property
    def path(self) -> Path:
        return self._path if self._path is not None else default_config_path()

    def _load(self) -> dict[str, Any]:
        try:
            with open(self.path, encoding="utf-8") as handle:
                doc = json.load(handle)
        except (OSError, ValueError):
            return {"seats": {}, "default": None}
        if not isinstance(doc, dict) or not isinstance(doc.get("seats"), dict):
            return {"seats": {}, "default": None}
        return doc

    def all(self) -> list[SeatProfile]:
        doc = self._load()
        out = []
        for alias, entry in sorted(doc["seats"].items()):
            if isinstance(entry, dict):
                try:
                    out.append(SeatProfile(**{**entry, "alias": alias}))
                except TypeError:
                    continue
        return out

    def get(self, alias: str | None = None) -> SeatProfile:
        """The seat ``alias``, else the default one (the last joined)."""
        doc = self._load()
        profiles = {p.alias: p for p in self.all()}
        if alias is None:
            alias = doc.get("default") if doc.get("default") in profiles else None
            if alias is None and len(profiles) == 1:
                alias = next(iter(profiles))
        if alias is None:
            if not profiles:
                raise SeatNotJoined("this machine has joined no seat yet: run `tik seat join`")
            raise SeatNotJoined(f"say which seat with --seat ({', '.join(sorted(profiles))})")
        if alias not in profiles:
            raise SeatNotJoined(f"this machine has no seat {alias!r}")
        return profiles[alias]

    def save(self, profile: SeatProfile, *, default: bool = True) -> Path:
        doc = self._load()
        doc["seats"][profile.alias] = {
            k: v for k, v in profile.to_dict(secrets_too=True).items() if k != "alias"
        }
        if default:
            doc["default"] = profile.alias
        return self._save(doc)

    def set_refresh_token(self, alias: str, token: str) -> None:
        doc = self._load()
        entry = doc["seats"].get(alias)
        if isinstance(entry, dict):
            entry["refresh_token"] = token
            self._save(doc)

    def forget(self, alias: str) -> Path:
        doc = self._load()
        doc["seats"].pop(alias, None)
        if doc.get("default") == alias:
            doc["default"] = None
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
