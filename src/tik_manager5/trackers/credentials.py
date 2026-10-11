"""Tracker logins: from the environment or a per-user config file, never from a project.

A project only records *which* tracker server and project it is linked to. Who logs in is
the person's business, so credentials are looked up on the machine, in this order:

1. Environment variables, for render farms and studio launchers (``<NAME>`` is the tracker
   in capitals: ``KITSU``, ``FTRACK``, ``FLOW``):

   - ``TIK_<NAME>_TOKEN``: an API token or key (Kitsu: a bot's token; ftrack: the API key,
     also read from ``TIK_FTRACK_API_KEY``; Flow: a script's key, also read from
     ``TIK_FLOW_SCRIPT_KEY``), with ``TIK_<NAME>_LOGIN`` naming whose key it is where the
     tracker needs that (ftrack: the API user, also ``TIK_FTRACK_API_USER``; Flow: the
     script name, also ``TIK_FLOW_SCRIPT_NAME``), or
   - ``TIK_<NAME>_LOGIN`` (or ``TIK_<NAME>_EMAIL``) and ``TIK_<NAME>_PASSWORD``.

2. The user's tracker config file, ``trackers.json`` next to the hub's settings:
   ``%APPDATA%\\Tik\\trackers.json`` on Windows,
   ``~/Library/Application Support/Tik/trackers.json`` on macOS,
   ``$XDG_CONFIG_HOME/tik/trackers.json`` (default ``~/.config/tik/trackers.json``)
   elsewhere, or the path in ``TIK_TRACKERS_CONFIG``. Logging in from the hub or with
   ``tik tracker login`` writes it, readable by the user only::

       {"kitsu": {"https://kitsu.example.com": {"login": "arda@example.com",
                                               "password": "..."}},
        "ftrack": {"https://studio.ftrackapp.com": {"login": "arda", "token": "<API key>"}},
        "flow": {"https://studio.shotgrid.autodesk.com": {"login": "tik_pipeline",
                                                          "token": "<script key>"}}}

   An entry may hold ``token`` instead of ``login``/``password`` (or a ``token`` with the
   ``login`` it belongs to). Entries are keyed by the server URL, so one file serves
   several studios.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

__all__ = [
    "CONFIG_ENV",
    "Credentials",
    "config_path",
    "env_names",
    "normalize_url",
    "load_credentials",
    "save_credentials",
    "forget_credentials",
]

CONFIG_ENV = "TIK_TRACKERS_CONFIG"


@dataclass(frozen=True)
class Credentials:
    """One login. ``source`` says where it came from, for people (never the secret)."""

    login: str = ""
    password: str = ""
    token: str = ""
    source: str = ""

    @property
    def usable(self) -> bool:
        return bool(self.token or (self.login and self.password))

    def describe(self) -> dict[str, Any]:
        """What may be shown: who and from where, never the password or token."""
        return {
            "found": self.usable,
            "login": self.login,
            "kind": "token" if self.token else "password" if self.usable else "",
            "source": self.source,
        }


def config_path() -> Path:
    """The user's ``trackers.json`` (``TIK_TRACKERS_CONFIG`` wins)."""
    override = os.environ.get(CONFIG_ENV)
    if override:
        return Path(override)
    if sys.platform.startswith("win"):
        base = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
        return Path(base) / "Tik" / "trackers.json"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "Tik" / "trackers.json"
    xdg = os.environ.get("XDG_CONFIG_HOME")
    return (Path(xdg) if xdg else Path.home() / ".config") / "tik" / "trackers.json"


#: Other names a tracker's own tools use for the token and login variables.
_ALIASES = {
    "ftrack": {"api_key": "token", "api_user": "login"},
    "flow": {"script_key": "token", "script_name": "login"},
}


def env_names(tracker: str) -> dict[str, str]:
    """Every environment variable read for ``tracker``: ``token``, ``login``, ``email``,
    ``password`` and the tracker's aliases (``api_key``, ``script_name``...)."""
    prefix = f"TIK_{tracker.upper()}_"
    names = {
        "token": prefix + "TOKEN",
        "login": prefix + "LOGIN",
        "email": prefix + "EMAIL",
        "password": prefix + "PASSWORD",
    }
    for alias in _ALIASES.get(tracker, {}):
        names[alias] = prefix + alias.upper()
    return names


def _first_env(names: dict[str, str], tracker: str, field: str) -> tuple[str, str]:
    """(value, variable) of the first set variable for ``field`` (``token`` or ``login``)."""
    keys = [field] + (["email"] if field == "login" else [])
    keys += [alias for alias, of in _ALIASES.get(tracker, {}).items() if of == field]
    for key in keys:
        value = os.environ.get(names[key], "")
        if value:
            return value, names[key]
    return "", ""


def normalize_url(url: str) -> str:
    """The key a server is filed under: no trailing slash or ``/api``, scheme and host
    lower-cased."""
    text = (url or "").strip().rstrip("/")
    if text.lower().endswith("/api"):
        text = text[: -len("/api")].rstrip("/")
    scheme, sep, rest = text.partition("://")
    if not sep:
        return text
    host, slash, path = rest.partition("/")
    return f"{scheme.lower()}://{host.lower()}{slash}{path}"


def _read_config(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def load_credentials(tracker: str, url: str) -> Credentials:
    """The login for ``url`` from the environment, else the config file; empty when none."""
    names = env_names(tracker)
    token, token_var = _first_env(names, tracker, "token")
    login, login_var = _first_env(names, tracker, "login")
    if token:
        return Credentials(login=login, token=token, source=f"environment ({token_var})")
    password = os.environ.get(names["password"], "")
    if login and password:
        return Credentials(login, password, source=f"environment ({login_var})")
    path = config_path()
    entry = _read_config(path).get(tracker, {})
    if isinstance(entry, dict):
        found = entry.get(normalize_url(url))
        if isinstance(found, dict):
            creds = Credentials(
                str(
                    found.get("login")
                    or found.get("email")
                    or found.get("api_user")
                    or found.get("script_name")
                    or ""
                ),
                str(found.get("password") or ""),
                str(found.get("token") or found.get("api_key") or found.get("script_key") or ""),
                source=f"config file ({path})",
            )
            if creds.usable:
                return creds
    return Credentials()


def _write_private(path: Path, data: dict[str, Any]) -> None:
    """Replace ``path`` atomically with a file only this user can read."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".trackers-", suffix=".json", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(data, handle, indent=2, sort_keys=True)
            handle.write("\n")
        if not sys.platform.startswith("win"):
            os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def save_credentials(
    tracker: str, url: str, *, login: str = "", password: str = "", token: str = ""
) -> Path:
    """Remember a login for ``url`` in the user's config file. Returns the file."""
    path = config_path()
    data = _read_config(path)
    entry = data.get(tracker)
    if not isinstance(entry, dict):
        entry = {}
    record: dict[str, str] = {}
    if token:
        record["token"] = token
        if login:
            record["login"] = login  # whose key it is (ftrack's API user, Flow's script)
    else:
        record["login"] = login
        record["password"] = password
    entry[normalize_url(url)] = record
    data[tracker] = entry
    _write_private(path, data)
    return path


def forget_credentials(tracker: str, url: str) -> bool:
    """Drop the remembered login for ``url``. True when there was one."""
    path = config_path()
    data = _read_config(path)
    entry = data.get(tracker)
    if not isinstance(entry, dict) or normalize_url(url) not in entry:
        return False
    del entry[normalize_url(url)]
    _write_private(path, data)
    return True
