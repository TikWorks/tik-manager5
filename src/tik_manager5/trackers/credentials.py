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
   elsewhere, or the path in ``TIK_TRACKERS_CONFIG``. Signing in from the hub or with
   ``tik tracker login`` writes it, readable by the user only. It never holds a password
   (TM5-146): a sign-in keeps the tracker's *session* (Kitsu's access and refresh tokens,
   Flow's refresh token) or an API key, in the OS secret store
   (``tik_manager5.trackers.secret_store``: DPAPI, the Keychain, the Secret Service), and
   the file keeps a reference to it::

       {"kitsu": {"https://kitsu.example.com": {
            "login": "arda@example.com", "kind": "session",
            "secret": {"store": "keychain", "key": "kitsu https://kitsu.example.com"}}}}

   With no OS store the secret itself stays in the file (``{"store": "file", ...}``).
   Entries are keyed by the server URL, so one file serves several studios. A file
   written by hand may still hold ``token`` (or ``api_key``, ``script_key``) in the clear,
   and one from before TM5-146 a ``password``: it is used, and replaced by a session the
   next time the login works.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from tik_manager5.trackers.secret_store import (
    FileStore,
    SecretStore,
    SecretStoreError,
    default_store,
    store_for,
)

__all__ = [
    "CONFIG_ENV",
    "Credentials",
    "config_path",
    "env_names",
    "normalize_url",
    "load_credentials",
    "save_credentials",
    "forget_credentials",
    "secret_store_note",
]

CONFIG_ENV = "TIK_TRACKERS_CONFIG"


@dataclass(frozen=True)
class Credentials:
    """One login. ``source`` says where it came from, for people (never the secret).

    A session (TM5-146) is ``token`` (the access token) with ``refresh_token`` to renew
    it, or Flow's ``session_token`` from a browser sign-in; ``store`` names the secret
    store it came from. ``password`` is only ever typed in or set in the environment."""

    login: str = ""
    password: str = ""
    token: str = ""
    source: str = ""
    refresh_token: str = ""
    session_token: str = ""
    store: str = ""

    @property
    def usable(self) -> bool:
        return bool(
            self.token or self.refresh_token or self.session_token or (self.login and self.password)
        )

    @property
    def kind(self) -> str:
        if self.refresh_token or self.session_token:
            return "session"
        if self.token:
            return "token"
        return "password" if self.usable else ""

    def describe(self) -> dict[str, Any]:
        """What may be shown: who and from where, never the password or token."""
        out = {
            "found": self.usable,
            "login": self.login,
            "kind": self.kind,
            "source": self.source,
        }
        if self.store:
            out["store"] = self.store
        return out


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
            login = str(
                found.get("login")
                or found.get("email")
                or found.get("api_user")
                or found.get("script_name")
                or ""
            )
            ref = found.get("secret")
            if isinstance(ref, dict):
                return _from_store(login, ref, path)
            password = str(found.get("password") or "")
            creds = Credentials(
                login,
                password,
                str(found.get("token") or found.get("api_key") or found.get("script_key") or ""),
                source=f"config file ({path})"
                + (
                    ", a password from before TM5-146: sign in again to replace it"
                    if password
                    else ""
                ),
            )
            if creds.usable:
                return creds
    return Credentials()


def _from_store(login: str, ref: dict[str, Any], path: Path) -> Credentials:
    store = store_for(str(ref.get("store") or "file"))
    try:
        raw = store.get(ref)
        payload = json.loads(raw) if raw else None
    except (ValueError, SecretStoreError):
        payload = None
    if not isinstance(payload, dict):
        return Credentials()
    found = Credentials(
        login,
        "",
        str(payload.get("token") or ""),
        refresh_token=str(payload.get("refresh_token") or ""),
        session_token=str(payload.get("session_token") or ""),
        store=store.name,
    )
    what = "a session" if found.kind == "session" else "a key"
    return replace(found, source=f"{what} kept in {store.label} ({path})")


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
    tracker: str,
    url: str,
    *,
    login: str = "",
    password: str = "",
    token: str = "",
    refresh_token: str = "",
    session_token: str = "",
    store: SecretStore | None = None,
) -> Path:
    """Remember a session or an API key for ``url``: the secret goes to the OS secret
    store (``store``, else :func:`default_store`), the user's config file keeps who it is
    and where the secret is. Returns the file. A password is refused: sign in
    (:func:`tik_manager5.trackers.sign_in`) to keep the session it opens instead."""
    if password:
        raise ValueError(
            "Tik Manager never stores a password; sign in to keep the session it opens"
        )
    if not (token or refresh_token or session_token):
        raise ValueError("nothing to remember: give a token or a session")
    store = store or default_store()
    key = f"{tracker} {normalize_url(url)}"
    payload = {
        k: v
        for k, v in (
            ("token", token),
            ("refresh_token", refresh_token),
            ("session_token", session_token),
        )
        if v
    }
    try:
        ref = store.put(key, json.dumps(payload, sort_keys=True))
    except SecretStoreError:
        ref = FileStore().put(key, json.dumps(payload, sort_keys=True))
    path = config_path()
    data = _read_config(path)
    entry = data.get(tracker)
    if not isinstance(entry, dict):
        entry = {}
    old = entry.get(normalize_url(url))
    record: dict[str, Any] = {
        "kind": "session" if (refresh_token or session_token) else "key",
        "secret": ref,
    }
    if login:
        record["login"] = login  # whose key it is (ftrack's API user, Flow's script)
    entry[normalize_url(url)] = record
    data[tracker] = entry
    _write_private(path, data)
    _drop_secret(old, keep=ref)
    return path


def _drop_secret(record: Any, keep: dict[str, Any] | None = None) -> None:
    ref = record.get("secret") if isinstance(record, dict) else None
    if isinstance(ref, dict) and ref != keep:
        same_place = keep is not None and ref.get("store") == keep.get("store")
        if not (same_place and ref.get("key") == keep.get("key")):
            try:
                store_for(str(ref.get("store") or "file")).delete(ref)
            except SecretStoreError:
                pass


def forget_credentials(tracker: str, url: str) -> bool:
    """Sign out: drop the remembered session or key for ``url``, from the secret store
    too. True when there was one."""
    path = config_path()
    data = _read_config(path)
    entry = data.get(tracker)
    if not isinstance(entry, dict) or normalize_url(url) not in entry:
        return False
    old = entry.pop(normalize_url(url))
    _write_private(path, data)
    _drop_secret(old)
    return True


def secret_store_note() -> str:
    """What to tell people about where sessions are kept on this computer."""
    store = default_store()
    return store.warning or f"The session is kept in {store.label}."
