"""The opt-in update check (TM5-162).

Off by default: studios that work offline never see a request leave the machine. Nothing
in this module opens a connection unless the ``updates.check`` setting is on; ``check``
returns ``{"status": "off"}`` without touching the network otherwise, and the hub's
Help > Check for Updates says how to turn it on.

Where it looks (``updates.feed``):

* empty: the public releases of Tik Manager 5 on GitHub;
* an ``https://`` URL: the studio's own feed (an internal server, the gateway);
* a file path: a feed file in the studio folder, read with no network at all.

A studio feed is JSON::

    {"approved": "5.1.2",
     "releases": [{"version": "5.1.2", "channel": "stable",
                   "url": "https://.../release-notes", "installer": "https://.../TikManager5-5.1.2.exe",
                   "sha256": "<hex>", "notes": "..."}]}

``approved`` (or the ``updates.pinned`` setting) is the version the studio rolls out:
the hub then offers that one and says "your studio approved 5.1.2", whatever newer
releases exist. Without one, the newest release of the ``updates.channel`` is offered
(``stable`` skips pre-releases, ``beta`` includes them).

``download`` fetches an installer and keeps it only when its SHA-256 matches the one the
feed gives (``package.yml`` publishes a ``.sha256`` beside each installer); an installer
with no hash is never offered for download, only its page. A failure of any kind (no
DNS, a proxy, a timeout, a truncated reply, a malformed feed) is a status, never an exception.
"""

from __future__ import annotations

import hashlib
import http.client
import json
import os
import platform
import re
import sys
import urllib.error
import urllib.request
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

__all__ = [
    "DEFAULT_FEED",
    "UpdateError",
    "check",
    "download",
    "is_newer",
    "parse_version",
    "releases_from",
    "sha256_of",
]

DEFAULT_FEED = "https://api.github.com/repos/TikWorks/tik-manager5/releases"
TIMEOUT = 8.0

#: ``fetch(url, timeout) -> bytes``; tests pass their own.
Fetch = Callable[[str, float], bytes]

_VERSION = re.compile(
    r"^v?(?P<release>\d+(?:\.\d+)*)"
    r"(?:[.-]?(?P<phase>dev|a|alpha|b|beta|rc|c|pre|preview)[.-]?(?P<n>\d*))?",
    re.IGNORECASE,
)
_PHASES = {"dev": 0, "a": 1, "alpha": 1, "b": 2, "beta": 2, "pre": 3, "preview": 3, "c": 3, "rc": 3}


class UpdateError(Exception):
    """A download that failed or did not match its hash."""


def parse_version(text: Any) -> tuple | None:
    """A sortable key for ``5.1.2``, ``v5.1.2``, ``5.1.0b1`` or ``5.0.0.dev0``; None when it
    is not a version. A final release sorts after its pre-releases."""
    found = _VERSION.match(str(text or "").strip())
    if not found:
        return None
    release = tuple(int(p) for p in found.group("release").split("."))
    release = release + (0,) * (4 - len(release)) if len(release) < 4 else release
    phase = found.group("phase")
    if phase:
        return (release, _PHASES[phase.lower()], int(found.group("n") or 0))
    return (release, 9, 0)


def is_newer(candidate: Any, current: Any) -> bool:
    a, b = parse_version(candidate), parse_version(current)
    return a is not None and b is not None and a > b


def is_prerelease(version: Any) -> bool:
    parsed = parse_version(version)
    return parsed is not None and parsed[1] != 9


def _clean(version: Any) -> str:
    return str(version or "").strip().lstrip("vV")


def _platform_tag(system: str | None = None, machine: str | None = None) -> str | None:
    """The ``package.yml`` target this machine installs (``win-x64``, ``osx-arm64``,
    ``osx-x64``, ``linux-x64``); None when no installer is built for it."""
    system = sys.platform if system is None else system
    machine = (platform.machine() if machine is None else machine).lower()
    if system == "win32":
        return "win-x64"
    if system == "darwin":
        return "osx-arm64" if machine in ("arm64", "aarch64") else "osx-x64"
    if system.startswith("linux") and machine in ("x86_64", "amd64"):
        return "linux-x64"
    return None


#: The name each target's installer ends with on a GitHub release.
_INSTALLER_SUFFIX = {
    "win-x64": "-win-x64-setup.exe",
    "osx-arm64": "-osx-arm64.dmg",
    "osx-x64": "-osx-x64.dmg",
    "linux-x64": "-linux-x64.tar.gz",
}


def _pick_installer(names: Any, tag: str | None) -> str:
    """The asset name of ``tag``'s installer: never a ``.sha256`` or a server archive;
    empty when the release has none for it (only its page is offered then)."""
    suffix = _INSTALLER_SUFFIX.get(tag or "")
    if not suffix:
        return ""
    return next(
        (n for n in names if n.endswith(suffix) and "-server-" not in n),
        "",
    )


def releases_from(
    data: Any, *, platform_tag: str | None = None
) -> tuple[list[dict[str, Any]], str]:
    """(releases, approved version) from a GitHub releases list or a studio feed. A
    GitHub release carries every platform's files; the installer offered is the one for
    ``platform_tag`` (this machine's when not given; ``""`` matches no installer)."""
    tag = _platform_tag() if platform_tag is None else platform_tag
    approved = ""
    rows: list[dict[str, Any]] = []
    if isinstance(data, Mapping):
        approved = _clean(data.get("approved"))
        items = data.get("releases")
        for item in items if isinstance(items, list) else []:
            if not isinstance(item, Mapping) or parse_version(item.get("version")) is None:
                continue
            version = _clean(item.get("version"))
            rows.append(
                {
                    "version": version,
                    "channel": str(
                        item.get("channel") or ("beta" if is_prerelease(version) else "stable")
                    ),
                    "url": str(item.get("url") or ""),
                    "installer": str(item.get("installer") or ""),
                    "sha256": str(item.get("sha256") or "").lower(),
                    "sha256_url": str(item.get("sha256_url") or ""),
                    "notes": str(item.get("notes") or ""),
                }
            )
    elif isinstance(data, list):
        for item in data:
            if not isinstance(item, Mapping) or item.get("draft"):
                continue
            version = _clean(item.get("tag_name") or item.get("name"))
            if parse_version(version) is None:
                continue
            raw_assets = item.get("assets")
            assets = [
                a
                for a in (raw_assets if isinstance(raw_assets, list) else [])
                if isinstance(a, Mapping)
            ]
            urls = {
                str(a.get("name") or ""): str(a.get("browser_download_url") or "") for a in assets
            }
            installer = _pick_installer(urls, tag)
            rows.append(
                {
                    "version": version,
                    "channel": "beta"
                    if item.get("prerelease") or is_prerelease(version)
                    else "stable",
                    "url": str(item.get("html_url") or ""),
                    "installer": urls.get(installer, ""),
                    "sha256": "",
                    "sha256_url": urls.get(f"{installer}.sha256", "") if installer else "",
                    "notes": str(item.get("body") or ""),
                }
            )
    return rows, approved


def _is_url(feed: str) -> bool:
    return feed.lower().startswith(("https://", "http://"))


def _urlopen(url: str, timeout: float) -> bytes:
    request = urllib.request.Request(
        url, headers={"User-Agent": "tik-manager5-update-check", "Accept": "application/json"}
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310 - https feed
        return response.read()


def _read_feed(feed: str, fetch: Fetch, timeout: float) -> Any:
    if not feed:
        feed = DEFAULT_FEED
    if _is_url(feed):
        raw = fetch(feed, timeout)
    else:
        raw = Path(os.path.expanduser(feed)).read_bytes()
    return json.loads(raw.decode("utf-8") if isinstance(raw, bytes) else raw)


def _result(status: str, current: str, message: str, **extra: Any) -> dict[str, Any]:
    out = {"status": status, "current": current, "message": message, "release": None}
    out.update(extra)
    return out


def check(
    config: Mapping[str, Any],
    current: str,
    *,
    fetch: Fetch | None = None,
    timeout: float = TIMEOUT,
) -> dict[str, Any]:
    """Whether a newer version is offered. ``config`` is the ``updates`` settings
    section. ``status`` is ``off`` (nothing was fetched), ``offline`` (the feed could not
    be reached), ``error`` (it was reached but made no sense), ``current`` or ``newer``;
    ``release`` is the offered release, ``approved`` whether the studio chose it."""
    current = _clean(current)
    if not config.get("check"):
        return _result(
            "off",
            current,
            "The update check is off. Turn it on in Settings > Updates (studios that work "
            "offline keep it off).",
        )
    feed = str(config.get("feed") or "").strip()
    try:
        data = _read_feed(feed, fetch or _urlopen, timeout)
    except (OSError, urllib.error.URLError, TimeoutError, http.client.HTTPException) as exc:
        reason = getattr(exc, "reason", None) or exc
        return _result("offline", current, f"Could not reach the update feed: {reason}", feed=feed)
    except ValueError as exc:
        return _result("error", current, f"The update feed is not valid JSON: {exc}", feed=feed)
    releases, approved = releases_from(data)
    pinned = _clean(config.get("pinned")) or approved
    channel = str(config.get("channel") or "stable")
    if pinned:
        release = next((r for r in releases if r["version"] == pinned), None) or {
            "version": pinned,
            "channel": "stable",
            "url": "",
            "installer": "",
            "sha256": "",
            "sha256_url": "",
            "notes": "",
        }
        # The studio may roll back too: any version but the approved one is offered it.
        newer = parse_version(pinned) != parse_version(current)
        message = f"Your studio approved {pinned}." + (
            " You have it." if not newer else f" You have {current}."
        )
        return _result(
            "newer" if newer else "current", current, message, release=release, approved=True
        )
    wanted = [r for r in releases if channel == "beta" or r["channel"] == "stable"]
    wanted.sort(key=lambda r: parse_version(r["version"]), reverse=True)
    if not wanted:
        return _result("current", current, f"No {channel} release is listed.", approved=False)
    best = wanted[0]
    if is_newer(best["version"], current):
        return _result(
            "newer",
            current,
            f"{best['version']} is available; you have {current}.",
            release=best,
            approved=False,
        )
    return _result(
        "current",
        current,
        f"You have the newest {channel} release.",
        release=best,
        approved=False,
    )


def sha256_of(path: str | os.PathLike[str]) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def expected_sha256(release: Mapping[str, Any], fetch: Fetch, timeout: float = TIMEOUT) -> str:
    """The release's SHA-256: given in the feed, or read from its ``.sha256`` file."""
    given = str(release.get("sha256") or "").strip().lower()
    if given:
        return given
    url = str(release.get("sha256_url") or "")
    if not url:
        return ""
    text = _read_file_or_url(url, fetch, timeout).decode("utf-8", "replace").strip()
    return text.split()[0].lower() if text else ""


def download(
    config: Mapping[str, Any],
    release: Mapping[str, Any],
    folder: str | os.PathLike[str],
    *,
    fetch: Fetch | None = None,
    timeout: float = 120.0,
) -> Path:
    """Fetch ``release``'s installer into ``folder`` and check its SHA-256. Raises
    ``UpdateError`` (and keeps no file) when the check is off, there is no installer or
    hash, it cannot be fetched or the hash does not match."""
    if not config.get("check"):
        raise UpdateError("The update check is off.")
    url = str(release.get("installer") or "")
    if not url:
        raise UpdateError("This release lists no installer; open its page instead.")
    get = fetch or _urlopen
    try:
        expected = expected_sha256(release, get)
    except (
        OSError,
        ValueError,
        urllib.error.URLError,
        TimeoutError,
        http.client.HTTPException,
    ) as exc:
        raise UpdateError(f"Could not read the installer's SHA-256: {exc}") from None
    if not re.fullmatch(r"[0-9a-f]{64}", expected):
        raise UpdateError("The feed gives no SHA-256 for this installer, so it is not offered.")
    target = Path(folder) / _installer_name(url)
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise UpdateError(f"Could not save the installer: {exc}") from None
    try:
        data = _read_file_or_url(url, get, timeout)
    except (
        OSError,
        ValueError,
        urllib.error.URLError,
        TimeoutError,
        http.client.HTTPException,
    ) as exc:
        raise UpdateError(f"Could not download the installer: {exc}") from None
    actual = hashlib.sha256(data).hexdigest()
    if actual != expected:
        raise UpdateError(
            f"The installer's SHA-256 is {actual}, not the {expected} the feed gives; "
            "it was not kept."
        )
    try:
        target.write_bytes(data)
    except OSError as exc:
        raise UpdateError(f"Could not save the installer: {exc}") from None
    return target


def _installer_name(url: str) -> str:
    """The installer's file name, from a URL (without its query) or a file path in either
    separator (``S:\\tik\\x.exe``, ``\\\\nas\\tik\\x.exe``): only ever a bare name, so the
    download stays in its folder and never lands back on the studio's own copy."""
    source = urlsplit(url).path if _is_url(url) else url
    name = source.replace("\\", "/").rstrip("/").rsplit("/", 1)[-1]
    if name in ("", ".", "..") or ":" in name:
        return "installer"
    return name


def _read_file_or_url(url: str, fetch: Fetch, timeout: float) -> bytes:
    if _is_url(url):
        return fetch(url, timeout)
    return Path(os.path.expanduser(url)).read_bytes()
