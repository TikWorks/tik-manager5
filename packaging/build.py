"""Build the Tik Manager 5 packages (standard library only).

The CI workflow ``.github/workflows/package.yml`` runs these steps; each also runs by hand::

    python packaging/build.py version [--format pep440|semver|numeric]
    python packaging/build.py fetch-python TARGET --out FILE
    python packaging/build.py fetch-qt TARGET --out DIR
    python packaging/build.py stage TARGET --out DIR --wheel WHEEL [--qt-wheels DIR]
        (--python-archive FILE | --python-venv)
    python packaging/build.py stage-server TARGET --out DIR --wheel WHEEL
        (--python-archive FILE | --python-venv)
    python packaging/build.py server-archive TARGET --stage DIR --out DIR
    python packaging/build.py linux-tarball --stage DIR --out DIR
    python packaging/build.py linux-deb --stage DIR --out DIR
    python packaging/build.py macos-tarball TARGET --stage DIR --out DIR
    python packaging/build.py macos-app --stage DIR --out DIR

TARGET is ``win-x64``, ``osx-arm64``, ``osx-x64`` or ``linux-x64``.

A staged folder (the "home") is what gets installed::

    python/        a private CPython 3.13 (python-build-standalone, pinned in python-pins.json)
    src/tik_manager5/       the engine, unpacked from its wheel (src/tik_engine-*.dist-info too)
    bridge/        the DCC bridge (tik_bridge), found by ``tik dcc install`` beside src/
    hub/           the hub: run_hub.py and tik_manager5_hub, run by python/ (which has PySide6)
    bin/           tik.cmd and tik-hub.cmd (Windows) or tik and tik-hub (macOS, Linux)
    wheels/        the engine wheel, for anyone who wants it in their own Python
    licenses/      COPYING, COPYING.LESSER (Tik Manager 5 is LGPL-3.0-or-later)
    VERSION

The private Python gets a ``tik_manager5.pth`` pointing at ``../src`` so
``python -m tik_manager5.cli`` works with no environment variables, and PySide6 (the
PySide6-Essentials and shiboken6 wheels pinned in python-pins.json) in its site-packages.
Downloads happen only here, at build time; the packages make no network calls.

The server package (``stage-server``, ``server-archive``) is separate: the same private
Python and engine with the relay and gateway (``relay/``, ``gateway/``) and
``bin/tik-relay``, ``bin/tik-gateway`` and ``bin/tik``; no hub, bridge or Qt. The artist's
install never carries the services: artists do not run them.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import ssl
import stat
import subprocess
import sys
import tarfile
import urllib.parse
import urllib.request
import venv
import zipfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
PINS = Path(__file__).resolve().parent / "python-pins.json"
TARGETS = ("win-x64", "osx-arm64", "osx-x64", "linux-x64")
APP_NAME = "Tik Manager"
#: The bundle's file name: no space, so DCC start-up files (Maya .mod lines) hold plain paths.
APP_BUNDLE = "TikManager.app"
BUNDLE_ID = "io.github.masqu3rad3.tikmanager5"


# Version -------------------------------------------------------------------------


def pep440_version() -> str:
    """``__version__`` from src/tik_manager5/__init__.py: the one version stamp."""
    text = (REPO / "src" / "tik_manager5" / "__init__.py").read_text(encoding="utf-8")
    match = re.search(r'^__version__\s*=\s*"([^"]+)"', text, re.MULTILINE)
    if not match:
        raise SystemExit("no __version__ in src/tik_manager5/__init__.py")
    return match.group(1)


def version_as(fmt: str, version: str | None = None) -> str:
    """``5.0.0.dev0`` as ``pep440`` (itself), ``semver`` (5.0.0-dev0, the hub's), ``numeric``
    (5.0.0.0, Windows file versions: the fourth number is the dev/rc number) or ``deb``
    (5.0.0~dev0: ``~`` sorts a pre-release before 5.0.0, as dpkg compares versions)."""
    version = version or pep440_version()
    match = re.match(r"^(\d+)\.(\d+)\.(\d+)(?:[.-]?([a-z]+)\.?(\d+))?", version)
    if not match:
        raise SystemExit(f"cannot read version {version!r}")
    major, minor, patch, tag, number = match.groups()
    if fmt == "pep440":
        return version
    if fmt == "semver":
        return f"{major}.{minor}.{patch}" + (f"-{tag}{number}" if tag else "")
    if fmt == "numeric":
        return f"{major}.{minor}.{patch}.{number if tag else 0}"
    if fmt == "deb":
        return f"{major}.{minor}.{patch}" + (f"~{tag}{number}" if tag else "")
    raise SystemExit(f"unknown version format {fmt!r}")


# Python ----------------------------------------------------------------------------


def pins() -> dict:
    return json.loads(PINS.read_text(encoding="utf-8"))


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def verify_python(target: str, archive: Path) -> None:
    expected = pins()["targets"][target]["sha256"]
    actual = sha256(archive)
    if actual != expected:
        raise SystemExit(
            f"{archive}: SHA-256 {actual} does not match the pin {expected} for {target}"
        )


def _https_context() -> ssl.SSLContext:
    """Full certificate checks, accepting a chain that ends at any certificate this computer
    trusts. Python hands OpenSSL the Windows certificates in a random order, and where Windows
    holds two copies of one authority (its root, and one signed by an older authority),
    OpenSSL could pick the second and refuse github.com: downloads failed every few runs.
    Python 3.13 does this by default."""
    context = ssl.create_default_context()
    # 0x80000 is OpenSSL's X509_V_FLAG_PARTIAL_CHAIN, unnamed before Python 3.10.
    context.verify_flags |= getattr(ssl, "VERIFY_X509_PARTIAL_CHAIN", 0x80000)
    return context


def _download(url: str, out: Path) -> None:
    """``url`` into ``out``, which appears only once it is whole."""
    print(f"downloading {url}", flush=True)
    partial = out.with_name(f"{out.name}.part")
    with (
        urllib.request.urlopen(url, timeout=300, context=_https_context()) as response,
        open(partial, "wb") as handle,
    ):
        shutil.copyfileobj(response, handle)
    partial.replace(out)


def fetch_python(target: str, out: Path) -> Path:
    """Download the pinned Python for ``target`` and check its SHA-256."""
    url = pins()["targets"][target]["url"]
    out.parent.mkdir(parents=True, exist_ok=True)
    if not out.is_file():
        _download(url, out)
    verify_python(target, out)
    print(f"{out}: SHA-256 matches the pin")
    return out


def fetch_qt(target: str, out: Path) -> list[Path]:
    """Download the pinned PySide6 wheels for ``target`` into ``out`` and check their SHA-256."""
    out.mkdir(parents=True, exist_ok=True)
    for pin in pins()["pyside6"]["targets"][target]:
        path = out / _wheel_name(pin["url"])
        if not path.is_file():
            _download(pin["url"], path)
    wheels = verify_qt(target, out)
    print(f"{out}: PySide6 wheels match the pins")
    return wheels


def _wheel_name(url: str) -> str:
    return urllib.parse.unquote(url.rsplit("/", 1)[-1])


def verify_qt(target: str, folder: Path) -> list[Path]:
    """The pinned PySide6 wheels for ``target`` in ``folder``, each checked against its pin."""
    wheels = []
    for pin in pins()["pyside6"]["targets"][target]:
        path = folder / _wheel_name(pin["url"])
        if not path.is_file():
            raise SystemExit(f"{folder} has no {path.name}; run fetch-qt {target} first")
        actual = sha256(path)
        if actual != pin["sha256"]:
            raise SystemExit(
                f"{path}: SHA-256 {actual} does not match the pin {pin['sha256']} for {target}"
            )
        wheels.append(path)
    return wheels


def _install_wheel(wheel: Path, site: Path) -> None:
    """Unpack a binary wheel into ``site`` (what pip does for one with no .data folder),
    keeping the executable bits zip files record."""
    with zipfile.ZipFile(wheel) as archive:
        for info in archive.infolist():
            if info.filename.split("/", 1)[0].endswith(".data"):
                raise SystemExit(f"{wheel.name} has a .data folder; unpacking it is not supported")
            target = archive.extract(info, site)
            mode = (info.external_attr >> 16) & 0o777
            if mode and not info.is_dir():
                os.chmod(target, mode)


def _extract_python(archive: Path, home: Path) -> None:
    with tarfile.open(archive) as tar:
        if hasattr(tarfile, "data_filter"):
            tar.extractall(home, filter="data")
        else:  # pragma: no cover - Python < 3.12
            tar.extractall(home)
    if not (home / "python").is_dir():
        raise SystemExit(f"{archive} has no python/ folder")


def _venv_python(home: Path) -> None:
    """A local stand-in for the bundled Python (for testing the layout without a download)."""
    venv.EnvBuilder(with_pip=False, symlinks=os.name != "nt").create(home / "python")
    if os.name == "nt":
        scripts = home / "python" / "Scripts"
        for item in scripts.iterdir():
            shutil.copy2(item, home / "python" / item.name)


def site_packages(home: Path, target: str) -> Path:
    py = home / "python"
    if target.startswith("win"):
        return py / "Lib" / "site-packages"
    found = sorted(py.glob("lib/python3.*/site-packages"))
    if not found:
        raise SystemExit(f"no site-packages under {py}/lib")
    return found[-1]


def python_exe(home: Path, target: str) -> Path:
    return home / "python" / ("python.exe" if target.startswith("win") else "bin/python3")


# Staging ------------------------------------------------------------------------------


def _copy_tree(src: Path, dst: Path) -> None:
    shutil.copytree(
        src, dst, ignore=shutil.ignore_patterns("__pycache__", "*.pyc", ".DS_Store"), symlinks=True
    )


def _write(path: Path, text: str, executable: bool = False, newline: str = "\n") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline=newline) as handle:
        handle.write(text)
    if executable:
        path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


TIK_CMD = """@echo off
rem Tik Manager 5 command line. Uses the Python installed with Tik Manager.
setlocal
"%~dp0..\\python\\python.exe" -E -s -m tik_manager5.cli %*
exit /b %ERRORLEVEL%
"""

TIK_SH = """#!/bin/sh
# Tik Manager 5 command line. Uses the Python installed with Tik Manager.
HOME_DIR=$(cd "$(dirname "$0")/.." && pwd -P)
exec "$HOME_DIR/python/bin/python3" -B -E -s -m tik_manager5.cli "$@"
"""

PYSIDE6_NOTICE = """The hub runs on PySide6 {version} (Qt for Python) and the Qt {version}
libraries it carries, unmodified, in python/ (site-packages/PySide6 and shiboken6).

They are used under the GNU Lesser General Public License v3 (COPYING.LESSER, with
COPYING). Their source code: https://download.qt.io/official_releases/QtForPython/ and
https://code.qt.io/cgit/pyside/pyside-setup.git/ (tag v{version}). You may replace them with
another build of the same version.
"""

TIK_HUB_CMD = """@echo off
rem Start the Tik Manager 5 hub with the Python installed with Tik Manager, without a console.
start "" "%~dp0..\\python\\pythonw.exe" -E -s "%~dp0..\\hub\\run_hub.py" %*
"""

TIK_HUB_SH = """#!/bin/sh
# Start the Tik Manager 5 hub with the Python installed with Tik Manager.
HOME_DIR=$(cd "$(dirname "$0")/.." && pwd -P)
exec "$HOME_DIR/python/bin/python3" -B -E -s "$HOME_DIR/hub/run_hub.py" "$@"
"""


def _stage_base(
    target: str, out: Path, wheel: Path, python_archive: Path | None, python_venv: bool
) -> Path:
    """The part every package shares: the private Python, the engine from its wheel (found
    through a ``tik_manager5.pth``), COPYING and VERSION. Returns site-packages."""
    if target not in TARGETS:
        raise SystemExit(f"unknown target {target!r}; expected one of {', '.join(TARGETS)}")
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)

    if python_archive is not None:
        verify_python(target, python_archive)
        _extract_python(python_archive, out)
    elif python_venv:
        _venv_python(out)
    else:
        raise SystemExit("pass --python-archive FILE or --python-venv")

    src = out / "src"
    with zipfile.ZipFile(wheel) as archive:
        archive.extractall(src)
    if not (src / "tik_manager5" / "__init__.py").is_file():
        raise SystemExit(f"{wheel} has no tik package")
    licenses = out / "licenses"
    licenses.mkdir()
    for name in ("COPYING", "COPYING.LESSER"):
        shutil.copy2(REPO / name, licenses / name)
    _write(out / "VERSION", pep440_version() + "\n")

    # The private Python finds the engine through a .pth file (paths relative to it).
    sp = site_packages(out, target)
    sp.mkdir(parents=True, exist_ok=True)
    rel = os.path.relpath(src, sp).replace("\\", "/")
    _write(sp / "tik_manager5.pth", rel + "\n")
    return sp


def stage(
    target: str,
    out: Path,
    wheel: Path,
    python_archive: Path | None = None,
    python_venv: bool = False,
    qt_wheels: Path | None = None,
) -> Path:
    """Lay out the install folder. Without ``qt_wheels`` the bundled Python gets no PySide6
    (local tests of the layout); every package build passes them."""
    sp = _stage_base(target, out, wheel, python_archive, python_venv)
    _copy_tree(REPO / "bridge" / "tik_bridge", out / "bridge" / "tik_bridge")
    (out / "wheels").mkdir()
    shutil.copy2(wheel, out / "wheels" / wheel.name)
    if qt_wheels is not None:
        for qt_wheel in verify_qt(target, qt_wheels):
            _install_wheel(qt_wheel, sp)
        _write(out / "licenses" / "PySide6-NOTICE.txt", PYSIDE6_NOTICE.format(**pins()["pyside6"]))

    # The hub runs from source on the bundled Python; run_hub.py finds ../src itself.
    (out / "hub").mkdir()
    shutil.copy2(REPO / "hub" / "run_hub.py", out / "hub" / "run_hub.py")
    _copy_tree(REPO / "hub" / "tik_manager5_hub", out / "hub" / "tik_manager5_hub")

    if target.startswith("win"):
        _write(out / "bin" / "tik.cmd", TIK_CMD, newline="\r\n")
        _write(out / "bin" / "tik-hub.cmd", TIK_HUB_CMD, newline="\r\n")
    else:
        _write(out / "bin" / "tik", TIK_SH, executable=True)
        _write(out / "bin" / "tik-hub", TIK_HUB_SH, executable=True)
    if target == "linux-x64":
        for name in ("install.sh", "README.txt"):
            shutil.copy2(Path(__file__).parent / "linux" / name, out / name)
        (out / "install.sh").chmod(0o755)
    if target.startswith("osx"):
        # The manual install (macos-tarball): the same install.sh as Linux, a macOS README.
        shutil.copy2(Path(__file__).parent / "linux" / "install.sh", out / "install.sh")
        shutil.copy2(Path(__file__).parent / "macos" / "README.txt", out / "README.txt")
        (out / "install.sh").chmod(0o755)
    if target.startswith("osx"):
        shutil.copy2(
            Path(__file__).parent / "macos" / "Install into DCCs.command",
            out / "bin" / "Install into DCCs.command",
        )
        (out / "bin" / "Install into DCCs.command").chmod(0o755)

    _precompile(out, target)
    print(f"staged {target} in {out}")
    return out


#: The source folders a staged home may hold, byte-compiled when its Python runs here
#: (with the bundled Python's site-packages: PySide6 and shiboken6 carry .py files too).
PACKAGE_FOLDERS = ("src", "bridge", "hub", "relay", "gateway")


def _precompile(home: Path, target: str) -> None:
    """Byte-compile the staged sources and site-packages with the bundled Python when it runs
    here. The launchers run it with -B, so what is not compiled now never gets a .pyc."""
    exe = python_exe(home, target)
    folders = [home / name for name in PACKAGE_FOLDERS if (home / name).is_dir()]
    try:
        folders.append(site_packages(home, target))
    except SystemExit:
        pass
    try:
        subprocess.run(
            [
                str(exe),
                "-E",
                "-s",
                "-m",
                "compileall",
                "-q",
                *(str(folder) for folder in folders if folder.is_dir()),
            ],
            check=True,
            capture_output=True,
            timeout=300,
        )
    except (OSError, subprocess.SubprocessError):
        # Another OS's Python (a macOS folder staged on Linux): .pyc files do not depend on
        # the OS, only on the Python version, so this Python compiles them when it matches.
        if f"{sys.version_info[0]}.{sys.version_info[1]}" == pins()["python"].rsplit(".", 1)[0]:
            import compileall

            for folder in folders:
                if folder.is_dir():
                    compileall.compile_dir(str(folder), quiet=1, workers=0)
            print(f"note: {exe} does not run here; byte-compiled with {sys.executable}")
        else:
            print(f"note: {exe} does not run on this machine; skipped byte-compiling")


# The server package ---------------------------------------------------------------------

#: The services the server package carries: folder -> its Python package.
SERVICES = {"relay": "tik_relay", "gateway": "tik_gateway"}

SERVICE_CMD = """@echo off
rem Tik Manager 5 {name}. Uses the Python shipped with it.
setlocal
"%~dp0..\\python\\python.exe" -E -s -m {package} %*
exit /b %ERRORLEVEL%
"""

SERVICE_SH = """#!/bin/sh
# Tik Manager 5 {name}. Uses the Python shipped with it.
HOME_DIR=$(cd "$(dirname "$0")/.." && pwd -P)
exec "$HOME_DIR/python/bin/python3" -E -s -m {package} "$@"
"""

SERVER_README = """Tik Manager 5 Server {version}

The relay and the gateway, with their own Python and the Tik Manager engine, for the
machine that runs them (a small server or an always-on workstation). Artists do not need
this package: the Tik Manager installer has everything they use.

  bin/tik-relay      hands out version numbers for sync-folder teams (Dropbox, Drive...)
  bin/tik-gateway    lets external seats (freelancers) work on chosen tasks over HTTPS
  bin/tik            the Tik Manager command line, for "tik relay use" and the like

Unpack it anywhere and run, for example:

  bin/tik-relay serve --db relay.sqlite3 --host 0.0.0.0 --port 8765
  bin/tik-gateway serve --db gateway.sqlite3 --host 0.0.0.0 --port 8770 \\
      --tls-cert cert.pem --tls-key key.pem

Each command's --help lists the rest. docs/installing.md (Running a relay, Running a
gateway) walks through setting them up. Nothing here makes a network call on its own.

Tik Manager 5 (engine, relay and gateway) is free software under the GNU LGPL v3 or later
(licenses/COPYING.LESSER with licenses/COPYING); the Python it runs on keeps its own license.
"""


def stage_server(
    target: str,
    out: Path,
    wheel: Path,
    python_archive: Path | None = None,
    python_venv: bool = False,
) -> Path:
    """Lay out the server package: the relay and gateway beside the engine, on their own
    Python, and nothing of the artist's install (no hub, bridge or Qt). A package of its own
    because artists never run the services: the two never ship in one archive."""
    sp = _stage_base(target, out, wheel, python_archive, python_venv)
    lines = []
    for folder, package in SERVICES.items():
        _copy_tree(REPO / folder / package, out / folder / package)
        lines.append(os.path.relpath(out / folder, sp).replace("\\", "/"))
        if target.startswith("win"):
            text = SERVICE_CMD.format(name=folder, package=package)
            _write(out / "bin" / f"tik-{folder}.cmd", text, newline="\r\n")
        else:
            text = SERVICE_SH.format(name=folder, package=package)
            _write(out / "bin" / f"tik-{folder}", text, executable=True)
    _write(sp / "tik_services.pth", "\n".join(lines) + "\n")
    if target.startswith("win"):
        _write(out / "bin" / "tik.cmd", TIK_CMD, newline="\r\n")
    else:
        _write(out / "bin" / "tik", TIK_SH, executable=True)
    _write(out / "README.txt", SERVER_README.format(version=pep440_version()))
    _precompile(out, target)
    print(f"staged the {target} server in {out}")
    return out


def server_archive(stage_dir: Path, target: str, out: Path) -> Path:
    """``tik-manager5-server-<version>-<target>``: a .zip for Windows, else a .tar.gz."""
    if not all((stage_dir / folder).is_dir() for folder in SERVICES):
        raise SystemExit(f"{stage_dir} is not a staged server (run stage-server first)")
    name = f"tik-manager5-server-{pep440_version()}-{target}"
    if not target.startswith("win"):
        return _tarball(stage_dir, out, name)
    out.mkdir(parents=True, exist_ok=True)
    path = out / f"{name}.zip"
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        for item in sorted(stage_dir.rglob("*")):
            if item.is_file():
                archive.write(item, f"{name}/{item.relative_to(stage_dir).as_posix()}")
    print(path)
    return path


# Archives -----------------------------------------------------------------------------


def linux_tarball(stage_dir: Path, out: Path) -> Path:
    return _tarball(stage_dir, out, f"tik-manager5-{pep440_version()}-linux-x64")


def macos_tarball(target: str, stage_dir: Path, out: Path) -> Path:
    """The manual macOS install, as Tik Manager 4 offers it: the staged folder with
    install.sh and README.txt, packed on any OS (no codesign, no hdiutil)."""
    if not target.startswith("osx"):
        raise SystemExit(f"{target} is not a macOS target")
    if not (stage_dir / "install.sh").is_file() or not (stage_dir / "bin" / "tik").is_file():
        raise SystemExit(f"{stage_dir} is not a staged {target} folder (run stage first)")
    return _tarball(stage_dir, out, f"tik-manager5-{pep440_version()}-{target}")


def _tarball(stage_dir: Path, out: Path, name: str) -> Path:
    out.mkdir(parents=True, exist_ok=True)
    path = out / f"{name}.tar.gz"

    def normalise(info: tarfile.TarInfo) -> tarfile.TarInfo:
        info.uid = info.gid = 0
        info.uname = info.gname = ""
        return info

    with tarfile.open(path, "w:gz") as tar:
        tar.add(stage_dir, arcname=name, filter=normalise)
    print(path)
    return path


# The Debian package --------------------------------------------------------------------

#: Where the .deb puts the staged folder. /opt: a self-contained program with its own Python.
DEB_PREFIX = "opt/tik-manager5"

#: What Qt's xcb and wayland plugins load from the system (the rest ships inside PySide6).
DEB_DEPENDS = (
    "libc6 (>= 2.28), libegl1, libgl1, libfontconfig1, libfreetype6, libdbus-1-3, "
    "libxkbcommon0, libxkbcommon-x11-0, libx11-xcb1, libxcb-cursor0, libxcb-icccm4, "
    "libxcb-image0, libxcb-keysyms1, libxcb-randr0, libxcb-render-util0, libxcb-shape0, "
    "libxcb-xinerama0, libxcb-xkb1"
)

DEB_CONTROL = """Package: tik-manager5
Version: {version}
Architecture: amd64
Maintainer: Tik Manager <https://github.com/TikWorks/tik-manager5/issues>
Installed-Size: {size_kib}
Depends: {depends}
Section: graphics
Priority: optional
Homepage: https://github.com/TikWorks/tik-manager5
Description: pipeline and project manager for VFX, animation and game studios
 Tik Manager 5 keeps every save as its own work version, turns each publish into a
 package others can rely on and never silently overwrites anyone's work. It needs no
 server. This package carries its own Python with PySide6 in /opt/tik-manager5 and
 adds the tik and tik-hub commands and a "Tik Manager Hub" menu entry.
 .
 The Tik Manager menu inside Maya, Houdini, Nuke, Blender and the other DCCs is set up
 per user: run "tik dcc install --pick" once as yourself.
"""

DEB_WRAPPER = """#!/bin/sh
exec /{prefix}/bin/{name} "$@"
"""

DEB_DESKTOP = """[Desktop Entry]
Type=Application
Name=Tik Manager Hub
Comment=Tik Manager 5 project hub
Exec=/usr/bin/tik-hub
Terminal=false
Categories=Graphics;
"""

DEB_POSTINST = """#!/bin/sh
set -e
if [ "$1" = configure ]; then
    echo "Tik Manager 5 is installed. Run 'tik dcc install --pick' as yourself to add the"
    echo "Tik Manager menu to your DCCs, then start Tik Manager Hub from the applications menu."
fi
exit 0
"""

DEB_PRERM = """#!/bin/sh
set -e
if [ "$1" = remove ]; then
    echo "Tik Manager 5: DCC menus set up per user stay until each user runs"
    echo "'tik dcc install --all --uninstall' (before removing) or deletes them."
fi
exit 0
"""

DEB_COPYRIGHT = """Format: https://www.debian.org/doc/packaging-manuals/copyright-format/1.0/
Upstream-Name: Tik Manager 5
Source: https://github.com/TikWorks/tik-manager5

Files: *
Copyright: 2026 Arda Kutlu
License: LGPL-3.0-or-later
 The full text is in /{prefix}/licenses/COPYING.LESSER and COPYING, and in
 /usr/share/common-licenses/LGPL-3 and GPL-3.
 .
 The private Python in /{prefix}/python keeps its own license (python/lib/python3.*/LICENSE.txt);
 PySide6 and Qt are LGPL-3.0 (/{prefix}/licenses/PySide6-NOTICE.txt).
"""


def _ar_member(name: str, data: bytes) -> bytes:
    """One member of an ``ar`` archive, the container format of a .deb."""
    header = f"{name:<16}{0:<12}{0:<6}{0:<6}{0o100644:<8o}{len(data):<10}".encode("ascii") + b"`\n"
    return header + data + (b"\n" if len(data) % 2 else b"")


def _tar_bytes(entries: list[tuple[str, bytes, int]]) -> bytes:
    """A gzip tar of in-memory files: (path, content, mode), owned by root."""
    import io

    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz", format=tarfile.GNU_FORMAT) as tar:
        for name, data, mode in entries:
            info = tarfile.TarInfo(name)
            info.size, info.mode, info.mtime = len(data), mode, 0
            tar.addfile(info, io.BytesIO(data))
    return buffer.getvalue()


def linux_deb(stage_dir: Path, out: Path) -> Path:
    """``tik-manager5_<version>_amd64.deb``: the staged linux-x64 folder in /opt/tik-manager5,
    ``tik`` and ``tik-hub`` in /usr/bin, the hub in the applications menu. Written with the
    standard library (an ``ar`` of control.tar.gz and data.tar.gz), so it builds anywhere."""
    import io

    if (
        not (stage_dir / "hub" / "run_hub.py").is_file()
        or not (stage_dir / "bin" / "tik").is_file()
    ):
        raise SystemExit(f"{stage_dir} is not a staged linux-x64 folder (run stage first)")
    version = version_as("deb")
    out.mkdir(parents=True, exist_ok=True)
    path = out / f"tik-manager5_{version}_amd64.deb"
    # install.sh and its README are the tarball's way in; dpkg replaces them here.
    skip = {"install.sh", "README.txt"}

    def root_owned(info: tarfile.TarInfo) -> tarfile.TarInfo | None:
        info.uid = info.gid = 0
        info.uname = info.gname = "root"
        if info.isdir() or info.mode & stat.S_IXUSR:
            info.mode = 0o755
        elif info.isfile():
            info.mode = 0o644
        return info

    md5sums = []
    size = 0
    data = io.BytesIO()
    with tarfile.open(fileobj=data, mode="w:gz", format=tarfile.GNU_FORMAT) as tar:
        made = set()

        def add_dirs(rel: str) -> None:
            parts = rel.split("/")
            for i in range(1, len(parts)):
                folder = "./" + "/".join(parts[:i])
                if folder not in made:
                    made.add(folder)
                    info = tarfile.TarInfo(folder)
                    info.type, info.mode, info.mtime = tarfile.DIRTYPE, 0o755, 0
                    info.uname = info.gname = "root"
                    tar.addfile(info)

        def add_bytes(rel: str, content: bytes, mode: int) -> None:
            nonlocal size
            add_dirs(rel)
            info = tarfile.TarInfo("./" + rel)
            info.size, info.mode, info.mtime = len(content), mode, 0
            info.uname = info.gname = "root"
            tar.addfile(info, io.BytesIO(content))
            md5sums.append(f"{hashlib.md5(content).hexdigest()}  {rel}")  # noqa: S324 - dpkg's format
            size += len(content)

        for item in sorted(stage_dir.rglob("*")):
            rel_in_stage = item.relative_to(stage_dir).as_posix()
            if rel_in_stage in skip:
                continue
            rel = f"{DEB_PREFIX}/{rel_in_stage}"
            add_dirs(rel)
            if item.is_dir() and not item.is_symlink():
                made.add("./" + rel)
            info = root_owned(tar.gettarinfo(str(item), "./" + rel))
            if info.isfile():
                with open(item, "rb") as handle:
                    content = handle.read()
                md5sums.append(f"{hashlib.md5(content).hexdigest()}  {rel}")  # noqa: S324
                size += len(content)
                tar.addfile(info, io.BytesIO(content))
            else:
                tar.addfile(info)
        for name in ("tik", "tik-hub"):
            add_bytes(
                f"usr/bin/{name}", DEB_WRAPPER.format(prefix=DEB_PREFIX, name=name).encode(), 0o755
            )
        add_bytes("usr/share/applications/tik-manager5-hub.desktop", DEB_DESKTOP.encode(), 0o644)
        add_bytes(
            "usr/share/doc/tik-manager5/copyright",
            DEB_COPYRIGHT.format(prefix=DEB_PREFIX).encode(),
            0o644,
        )

    control = DEB_CONTROL.format(version=version, size_kib=size // 1024 + 1, depends=DEB_DEPENDS)
    control_tar = _tar_bytes(
        [
            ("./control", control.encode(), 0o644),
            ("./md5sums", ("\n".join(md5sums) + "\n").encode(), 0o644),
            ("./postinst", DEB_POSTINST.encode(), 0o755),
            ("./prerm", DEB_PRERM.encode(), 0o755),
        ]
    )
    with open(path, "wb") as handle:
        handle.write(b"!<arch>\n")
        handle.write(_ar_member("debian-binary", b"2.0\n"))
        handle.write(_ar_member("control.tar.gz", control_tar))
        handle.write(_ar_member("data.tar.gz", data.getvalue()))
    print(path)
    return path


INFO_PLIST = """<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleName</key><string>{name}</string>
  <key>CFBundleDisplayName</key><string>{name}</string>
  <key>CFBundleIdentifier</key><string>{bundle_id}</string>
  <key>CFBundleExecutable</key><string>{executable}</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleShortVersionString</key><string>{short}</string>
  <key>CFBundleVersion</key><string>{numeric}</string>
  <key>LSMinimumSystemVersion</key><string>12.0</string>
  <key>NSHighResolutionCapable</key><true/>
  <key>NSHumanReadableCopyright</key><string>Copyright (c) 2026 Arda Kutlu</string>
</dict>
</plist>
"""


#: The app's executable in Contents/MacOS: starts the hub on the bundled Python.
APP_EXECUTABLE = "TikManager"

APP_LAUNCHER = """#!/bin/sh
# Start the Tik Manager 5 hub with the Python inside this app. -B: nothing is written into
# the signed bundle (its sources are byte-compiled when it is staged).
TIK=$(cd "$(dirname "$0")/../Resources/tik" && pwd -P)
exec "$TIK/python/bin/python3" -B -E -s "$TIK/hub/run_hub.py" "$@"
"""


def macos_app(stage_dir: Path, out: Path) -> Path:
    """``TikManager.app`` (shown as "Tik Manager"): the staged folder in Contents/Resources/tik
    and a launcher in Contents/MacOS that runs the hub with its Python."""
    app = out / APP_BUNDLE
    if app.exists():
        shutil.rmtree(app)
    contents = app / "Contents"
    resources = contents / "Resources" / "tik"
    resources.parent.mkdir(parents=True)
    if not (stage_dir / "hub" / "run_hub.py").is_file():
        raise SystemExit(f"{stage_dir} has no hub/run_hub.py")
    shutil.copytree(stage_dir, resources, symlinks=True)
    _write(contents / "MacOS" / APP_EXECUTABLE, APP_LAUNCHER, executable=True)
    _write(
        contents / "Info.plist",
        INFO_PLIST.format(
            name=APP_NAME,
            executable=APP_EXECUTABLE,
            bundle_id=BUNDLE_ID,
            short=version_as("semver"),
            numeric=version_as("numeric"),
        ),
    )
    print(app)
    return app


# Command line ---------------------------------------------------------------------------


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="packaging/build.py", description=__doc__.split("\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("version", help="print the version stamp")
    p.add_argument("--format", default="pep440", choices=["pep440", "semver", "numeric"])

    p = sub.add_parser("fetch-python", help="download the pinned Python and check its SHA-256")
    p.add_argument("target", choices=TARGETS)
    p.add_argument("--out", type=Path, required=True)

    p = sub.add_parser("fetch-qt", help="download the pinned PySide6 wheels and check them")
    p.add_argument("target", choices=TARGETS)
    p.add_argument("--out", type=Path, required=True)

    p = sub.add_parser("stage", help="lay out the install folder")
    p.add_argument("target", choices=TARGETS)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--wheel", type=Path, required=True)
    p.add_argument("--qt-wheels", type=Path, help="the folder fetch-qt filled")
    group = p.add_mutually_exclusive_group(required=True)
    group.add_argument("--python-archive", type=Path)
    group.add_argument(
        "--python-venv", action="store_true", help="use a venv of this Python (local tests)"
    )

    p = sub.add_parser("stage-server", help="lay out the server package (relay, gateway)")
    p.add_argument("target", choices=TARGETS)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--wheel", type=Path, required=True)
    group = p.add_mutually_exclusive_group(required=True)
    group.add_argument("--python-archive", type=Path)
    group.add_argument(
        "--python-venv", action="store_true", help="use a venv of this Python (local tests)"
    )

    p = sub.add_parser("server-archive", help="zip or tar.gz a staged server package")
    p.add_argument("target", choices=TARGETS)
    p.add_argument("--stage", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)

    p = sub.add_parser("linux-tarball", help="tar.gz a staged linux-x64 folder")
    p.add_argument("--stage", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)

    p = sub.add_parser("macos-tarball", help="tar.gz a staged macOS folder (manual install)")
    p.add_argument("target", choices=[t for t in TARGETS if t.startswith("osx")])
    p.add_argument("--stage", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)

    p = sub.add_parser("linux-deb", help="make a .deb from a staged linux-x64 folder")
    p.add_argument("--stage", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)

    p = sub.add_parser("macos-app", help="make TikManager.app from a staged macOS folder")
    p.add_argument("--stage", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)

    args = parser.parse_args(argv)
    if args.command == "version":
        print(version_as(args.format))
    elif args.command == "fetch-python":
        fetch_python(args.target, args.out)
    elif args.command == "fetch-qt":
        fetch_qt(args.target, args.out)
    elif args.command == "stage":
        stage(
            args.target,
            args.out,
            args.wheel,
            args.python_archive,
            args.python_venv,
            args.qt_wheels,
        )
    elif args.command == "stage-server":
        stage_server(args.target, args.out, args.wheel, args.python_archive, args.python_venv)
    elif args.command == "server-archive":
        server_archive(args.stage, args.target, args.out)
    elif args.command == "linux-tarball":
        linux_tarball(args.stage, args.out)
    elif args.command == "macos-tarball":
        macos_tarball(args.target, args.stage, args.out)
    elif args.command == "linux-deb":
        linux_deb(args.stage, args.out)
    elif args.command == "macos-app":
        macos_app(args.stage, args.out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
