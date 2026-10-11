"""Build the Tik Manager 5 packages (standard library only).

The CI workflow ``.github/workflows/package.yml`` runs these steps; each also runs by hand::

    python packaging/build.py version [--format pep440|semver|numeric]
    python packaging/build.py fetch-python TARGET --out FILE
    python packaging/build.py stage TARGET --out DIR --wheel WHEEL --hub DIR
        (--python-archive FILE | --python-venv)
    python packaging/build.py linux-tarball --stage DIR --out DIR
    python packaging/build.py macos-app --stage DIR --out DIR

TARGET is ``win-x64``, ``osx-arm64``, ``osx-x64`` or ``linux-x64``.

A staged folder (the "home") is what gets installed::

    python/        a private CPython 3.13 (python-build-standalone, pinned in python-pins.json)
    src/tik_manager5/       the engine, unpacked from its wheel (src/tik_engine-*.dist-info too)
    bridge/        the DCC bridge (tik_bridge), found by ``tik dcc install`` beside src/
    hub/           the self-contained hub (Tik.Hub or Tik.Hub.exe); it finds ../python itself
    bin/           tik.cmd (Windows) or tik and tik-hub (macOS, Linux)
    wheels/        the engine wheel, for anyone who wants it in their own Python
    licenses/      COPYING, COPYING.LESSER, the hub's LICENSE
    VERSION

The private Python gets a ``tik_manager5.pth`` pointing at ``../src`` so
``python -m tik_manager5.cli`` works with no environment variables. Downloads happen only
here, at build time; the packages make no network calls.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tarfile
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
    """``5.0.0.dev0`` as ``pep440`` (itself), ``semver`` (5.0.0-dev0, the hub's) or ``numeric``
    (5.0.0.0, Windows file versions: the fourth number is the dev/rc number)."""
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


def fetch_python(target: str, out: Path) -> Path:
    """Download the pinned Python for ``target`` and check its SHA-256."""
    url = pins()["targets"][target]["url"]
    out.parent.mkdir(parents=True, exist_ok=True)
    if not out.is_file():
        print(f"downloading {url}")
        partial = out.with_suffix(out.suffix + ".part")
        with urllib.request.urlopen(url, timeout=300) as response, open(partial, "wb") as handle:
            shutil.copyfileobj(response, handle)
        partial.replace(out)
    verify_python(target, out)
    print(f"{out}: SHA-256 matches the pin")
    return out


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
exec "$HOME_DIR/python/bin/python3" -E -s -m tik_manager5.cli "$@"
"""

TIK_HUB_SH = """#!/bin/sh
# Start the Tik Manager 5 hub.
HOME_DIR=$(cd "$(dirname "$0")/.." && pwd -P)
exec "$HOME_DIR/hub/Tik.Hub" "$@"
"""


def stage(
    target: str,
    out: Path,
    wheel: Path,
    hub: Path | None,
    python_archive: Path | None = None,
    python_venv: bool = False,
) -> Path:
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
    _copy_tree(REPO / "bridge" / "tik_bridge", out / "bridge" / "tik_bridge")
    (out / "wheels").mkdir()
    shutil.copy2(wheel, out / "wheels" / wheel.name)
    licenses = out / "licenses"
    licenses.mkdir()
    for name in ("COPYING", "COPYING.LESSER"):
        shutil.copy2(REPO / name, licenses / name)
    shutil.copy2(REPO / "hub" / "LICENSE", licenses / "hub-LICENSE")
    _write(out / "VERSION", pep440_version() + "\n")

    # The private Python finds the engine through a .pth file (paths relative to it).
    sp = site_packages(out, target)
    sp.mkdir(parents=True, exist_ok=True)
    rel = os.path.relpath(src, sp).replace("\\", "/")
    _write(sp / "tik_manager5.pth", rel + "\n")

    if hub is not None:
        _copy_tree(hub, out / "hub")
        for name in ("Tik.Hub", "Tik.Hub.exe"):
            exe = out / "hub" / name
            if exe.is_file():
                exe.chmod(exe.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)

    if target.startswith("win"):
        _write(out / "bin" / "tik.cmd", TIK_CMD, newline="\r\n")
    else:
        _write(out / "bin" / "tik", TIK_SH, executable=True)
        _write(out / "bin" / "tik-hub", TIK_HUB_SH, executable=True)
    if target == "linux-x64":
        for name in ("install.sh", "README.txt"):
            shutil.copy2(Path(__file__).parent / "linux" / name, out / name)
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


def _precompile(home: Path, target: str) -> None:
    """Byte-compile the engine and bridge with the bundled Python when it runs here."""
    exe = python_exe(home, target)
    try:
        subprocess.run(
            [
                str(exe),
                "-E",
                "-s",
                "-m",
                "compileall",
                "-q",
                str(home / "src"),
                str(home / "bridge"),
            ],
            check=True,
            capture_output=True,
            timeout=300,
        )
    except (OSError, subprocess.SubprocessError):
        print(f"note: {exe} does not run on this machine; skipped byte-compiling")


# Archives -----------------------------------------------------------------------------


def linux_tarball(stage_dir: Path, out: Path) -> Path:
    version = pep440_version()
    name = f"tik-manager5-{version}-linux-x64"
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


INFO_PLIST = """<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleName</key><string>{name}</string>
  <key>CFBundleDisplayName</key><string>{name}</string>
  <key>CFBundleIdentifier</key><string>{bundle_id}</string>
  <key>CFBundleExecutable</key><string>Tik.Hub</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleShortVersionString</key><string>{short}</string>
  <key>CFBundleVersion</key><string>{numeric}</string>
  <key>LSMinimumSystemVersion</key><string>12.0</string>
  <key>NSHighResolutionCapable</key><true/>
  <key>NSHumanReadableCopyright</key><string>Copyright (c) 2026 Arda Kutlu</string>
</dict>
</plist>
"""


def macos_app(stage_dir: Path, out: Path) -> Path:
    """``TikManager.app`` (shown as "Tik Manager"): the hub in Contents/MacOS, the rest in
    Contents/Resources/tik."""
    app = out / APP_BUNDLE
    if app.exists():
        shutil.rmtree(app)
    contents = app / "Contents"
    resources = contents / "Resources" / "tik"
    resources.parent.mkdir(parents=True)
    hub = stage_dir / "hub"
    if not hub.is_dir():
        raise SystemExit(f"{stage_dir} has no hub/")
    shutil.copytree(hub, contents / "MacOS", symlinks=True)
    shutil.copytree(
        stage_dir,
        resources,
        symlinks=True,
        ignore=lambda d, names: ["hub"] if d == str(stage_dir) else [],
    )
    _write(
        resources / "bin" / "tik-hub",
        "#!/bin/sh\n"
        'HERE=$(cd "$(dirname "$0")/../../.." && pwd -P)\n'
        'exec "$HERE/MacOS/Tik.Hub" "$@"\n',
        executable=True,
    )
    _write(
        contents / "Info.plist",
        INFO_PLIST.format(
            name=APP_NAME,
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

    p = sub.add_parser("stage", help="lay out the install folder")
    p.add_argument("target", choices=TARGETS)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--wheel", type=Path, required=True)
    p.add_argument("--hub", type=Path, help="the dotnet publish output folder")
    group = p.add_mutually_exclusive_group(required=True)
    group.add_argument("--python-archive", type=Path)
    group.add_argument(
        "--python-venv", action="store_true", help="use a venv of this Python (local tests)"
    )

    p = sub.add_parser("linux-tarball", help="tar.gz a staged linux-x64 folder")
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
    elif args.command == "stage":
        stage(args.target, args.out, args.wheel, args.hub, args.python_archive, args.python_venv)
    elif args.command == "linux-tarball":
        linux_tarball(args.stage, args.out)
    elif args.command == "macos-app":
        macos_app(args.stage, args.out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
