"""Where tracker sessions and keys are kept: the operating system's secret store (TM5-146).

TM4 kept a Kitsu password XOR-ed with a key made from the MAC address, and a ShotGrid key
in the commons folder. TM5 keeps a tracker's session (Kitsu's access and refresh tokens,
Flow's refresh token) or an API key, never a password, in the store the OS ties to the
person's account:

- **Windows**: DPAPI (``CryptProtectData`` through ``ctypes``); the protected bytes sit in
  ``trackers.json`` and only this Windows account can unprotect them;
- **macOS**: the login Keychain, through the ``security`` command;
- **Linux**: the Secret Service (GNOME Keyring, KWallet), through ``secret-tool``, when it
  is installed and a session bus is running.

With none of these (a headless Linux box, a container), the secret stays in
``trackers.json``, which only the user can read (mode 0600), and :func:`default_store` says
so (``SecretStore.warning``). ``TIK_SECRET_STORE`` picks one: ``dpapi``, ``keychain``,
``secret-service`` or ``file``.

``trackers.json`` holds a *reference* per login: ``{"store": "keychain", "key": "..."}``;
the file store's reference holds the secret itself.
"""

from __future__ import annotations

import base64
import os
import shutil
import subprocess
import sys
from collections.abc import Callable
from typing import Any

__all__ = [
    "SECRET_STORE_ENV",
    "SERVICE",
    "DpapiStore",
    "FileStore",
    "KeychainStore",
    "SecretServiceStore",
    "SecretStore",
    "default_store",
    "store_for",
]

SECRET_STORE_ENV = "TIK_SECRET_STORE"
#: The service (Keychain) or attribute (Secret Service) every Tik Manager secret is under.
SERVICE = "tik-manager5"

Runner = Callable[..., Any]


class SecretStoreError(RuntimeError):
    """The OS store refused to keep or give back a secret."""


class SecretStore:
    """One way to keep secrets. ``put`` returns the reference to write in trackers.json."""

    name = ""
    label = ""
    #: Said to the person when this store is the fallback (no OS store here).
    warning = ""

    def available(self) -> bool:
        return True

    def put(self, key: str, secret: str) -> dict[str, Any]:
        raise NotImplementedError

    def get(self, ref: dict[str, Any]) -> str | None:
        raise NotImplementedError

    def delete(self, ref: dict[str, Any]) -> None:
        """Drop the secret; nothing happens when it is already gone."""


class FileStore(SecretStore):
    """No OS store: the secret is kept in trackers.json (readable by the user only)."""

    name = "file"
    label = "trackers.json, readable by you only"
    warning = (
        "This computer has no secret store (Windows DPAPI, the macOS Keychain or a Linux "
        "Secret Service with secret-tool), so the session token is kept in trackers.json, "
        "readable by you only."
    )

    def put(self, key: str, secret: str) -> dict[str, Any]:
        return {"store": self.name, "value": secret}

    def get(self, ref: dict[str, Any]) -> str | None:
        value = ref.get("value")
        return value if isinstance(value, str) else None


class _CommandStore(SecretStore):
    """A store driven by a command line tool; ``run`` is ``subprocess.run`` (tests fake it)."""

    tool = ""

    def __init__(self, run: Runner | None = None, which: Callable[[str], Any] | None = None):
        self._run = run or subprocess.run
        self._which = which or shutil.which

    def _call(self, args: list[str], stdin: str | None = None) -> Any:
        try:
            return self._run(
                args, input=stdin, capture_output=True, text=True, timeout=20, check=False
            )
        except (OSError, subprocess.SubprocessError) as exc:
            raise SecretStoreError(f"{self.label} could not be used: {exc}") from None


class KeychainStore(_CommandStore):
    """The macOS login Keychain (``security``), one generic password per login."""

    name = "keychain"
    label = "the macOS Keychain"
    tool = "security"

    def available(self) -> bool:
        return sys.platform == "darwin" and bool(self._which(self.tool))

    def put(self, key: str, secret: str) -> dict[str, Any]:
        # The secret goes in on stdin (``security -i`` reads commands from it), never as an
        # argument other processes could see; base64 keeps it one plain word there.
        word = base64.b64encode(secret.encode("utf-8")).decode("ascii")
        escaped = key.replace("\\", "\\\\").replace('"', '\\"')
        quoted = f'"{escaped}"'
        command = f'add-generic-password -U -s "{SERVICE}" -a {quoted} -w {word}\n'
        done = self._call([self.tool, "-i"], stdin=command)
        if done.returncode != 0 or done.stderr.strip():
            raise SecretStoreError(f"the Keychain refused the secret: {done.stderr.strip()}")
        return {"store": self.name, "key": key, "encoding": "base64"}

    def get(self, ref: dict[str, Any]) -> str | None:
        done = self._call(
            [self.tool, "find-generic-password", "-s", SERVICE, "-a", str(ref.get("key")), "-w"]
        )
        if done.returncode != 0:
            return None
        found = done.stdout.rstrip("\n")
        if ref.get("encoding") == "base64":
            try:
                return base64.b64decode(found.encode("ascii"), validate=True).decode("utf-8")
            except (ValueError, UnicodeError):
                return None
        return found

    def delete(self, ref: dict[str, Any]) -> None:
        self._call([self.tool, "delete-generic-password", "-s", SERVICE, "-a", str(ref.get("key"))])


class SecretServiceStore(_CommandStore):
    """A Linux desktop's Secret Service (``secret-tool``): GNOME Keyring, KWallet."""

    name = "secret-service"
    label = "the desktop's Secret Service"
    tool = "secret-tool"

    def available(self) -> bool:
        return (
            sys.platform.startswith("linux")
            and bool(os.environ.get("DBUS_SESSION_BUS_ADDRESS"))
            and bool(self._which(self.tool))
        )

    def put(self, key: str, secret: str) -> dict[str, Any]:
        done = self._call(
            [self.tool, "store", f"--label=Tik Manager: {key}", "service", SERVICE, "key", key],
            stdin=secret,
        )
        if done.returncode != 0:
            raise SecretStoreError(f"the Secret Service refused the secret: {done.stderr.strip()}")
        return {"store": self.name, "key": key}

    def get(self, ref: dict[str, Any]) -> str | None:
        done = self._call([self.tool, "lookup", "service", SERVICE, "key", str(ref.get("key"))])
        return done.stdout.rstrip("\n") if done.returncode == 0 and done.stdout else None

    def delete(self, ref: dict[str, Any]) -> None:
        self._call([self.tool, "clear", "service", SERVICE, "key", str(ref.get("key"))])


class DpapiStore(SecretStore):
    """Windows DPAPI: the secret is encrypted for this Windows account and kept, base64,
    in trackers.json; another account (or another computer) cannot read it."""

    name = "dpapi"
    label = "Windows DPAPI"

    def available(self) -> bool:
        return sys.platform == "win32"

    def put(self, key: str, secret: str) -> dict[str, Any]:
        blob = _dpapi(secret.encode("utf-8"), protect=True, entropy=key.encode("utf-8"))
        return {"store": self.name, "key": key, "blob": base64.b64encode(blob).decode("ascii")}

    def get(self, ref: dict[str, Any]) -> str | None:
        try:
            blob = base64.b64decode(str(ref.get("blob") or ""))
            data = _dpapi(blob, protect=False, entropy=str(ref.get("key") or "").encode("utf-8"))
        except (ValueError, SecretStoreError):
            return None
        return data.decode("utf-8")


def _dpapi(data: bytes, *, protect: bool, entropy: bytes = b"") -> bytes:  # pragma: no cover
    """CryptProtectData / CryptUnprotectData (Windows only)."""
    import ctypes
    from ctypes import wintypes

    class Blob(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

    def blob(raw: bytes) -> tuple[Blob, Any]:
        buffer = ctypes.create_string_buffer(raw, len(raw))
        return Blob(len(raw), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_char))), buffer

    crypt32 = ctypes.windll.crypt32  # type: ignore[attr-defined]
    kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
    source, _keep = blob(data)
    extra, _keep_extra = blob(entropy)
    out = Blob()
    ui_forbidden = 0x1
    call = crypt32.CryptProtectData if protect else crypt32.CryptUnprotectData
    args = (
        ctypes.byref(source),
        "tik-manager5" if protect else None,
        ctypes.byref(extra),
        None,
        None,
        ui_forbidden,
        ctypes.byref(out),
    )
    if not call(*args):
        raise SecretStoreError("DPAPI refused (another Windows account's secret?)")
    try:
        return ctypes.string_at(out.pbData, out.cbData)
    finally:
        kernel32.LocalFree(out.pbData)


_STORES: dict[str, Callable[[], SecretStore]] = {
    "dpapi": DpapiStore,
    "keychain": KeychainStore,
    "secret-service": SecretServiceStore,
    "file": FileStore,
}


def store_for(name: str) -> SecretStore:
    """The store a reference names (``FileStore`` for one it does not know)."""
    return _STORES.get(name, FileStore)()


def default_store() -> SecretStore:
    """``TIK_SECRET_STORE`` when set, else the first OS store that works here, else the
    user-only file (whose ``warning`` says so)."""
    chosen = os.environ.get(SECRET_STORE_ENV, "").strip().lower()
    if chosen:
        return store_for(chosen)
    for name in ("dpapi", "keychain", "secret-service"):
        store = _STORES[name]()
        if store.available():
            return store
    return FileStore()
