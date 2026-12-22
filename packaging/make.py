"""The jobs behind ``make.bat`` (Windows) and ``Makefile`` (macOS, Linux): one command each.

    python packaging/make.py help

Development (a ``.venv`` at the repository root, made by ``dev``):

    dev [DCC...]     make .venv (or reuse it) and install what is missing: the engine, the
                     dev tools, PySide6 and pytest-qt; every job below then uses it. Then
                     this checkout goes into every DCC found, or only the ones named
                     (make dev maya houdini); make dev --no-dcc leaves the DCCs alone
    shell            open a new shell with .venv active (exit to leave; cmd on Windows)
    check            lint, format check and every test: what to run before a commit
    lint             ruff check and ruff format --check
    format           ruff format and ruff check --fix
    tests            every test (engine, bridge, hub); narrow it with one or more of:
                       --unit         the engine, bridge and services, with no real projects
                                      or processes
                       --integration  real projects on disk, many processes, package builds,
                                      Maya (skipped without mayapy) and the slow scale tests
                       --hub          the hub's tests (PySide6, off screen)
                     anything else goes to pytest (make tests --unit -k publish)
    tests-unit       the same as tests --unit (also tests-integration, tests-hub)
    hub [PROJECT]    run the hub from this checkout
    dcc-list         the DCCs found on this computer and whether Tik Manager is in them
    dcc-install [DCC...]   put this checkout's Tik Manager into every DCC found, or only
                     the ones named (make dcc-install trigger3: Trigger only when named)
    dcc-uninstall [DCC...] take it out again
    docs-ref         regenerate the command line and sidecar pages of the docs
    docs             build the documentation site into build/docs, as Read the Docs does

Packaging (into ``build/``; the pinned Python and PySide6 are downloaded once and kept):

    version          print the version stamp (src/tik_manager5/__init__.py)
    installer [T]    the installer for this computer: Windows .exe, macOS .dmg, Linux .deb + .tar.gz
    stage [T]        only lay out the install folder in build/stage-<T>
    server [T]       the relay and gateway package (.zip on Windows, .tar.gz elsewhere)
    smoke [T]        smoke-test build/stage-<T> the way CI tests an installed copy
    release          check, installer, server and smoke in one go
    clean            delete build/

T is ``win-x64``, ``osx-arm64``, ``osx-x64`` or ``linux-x64`` and defaults to this computer.
A Windows installer needs Inno Setup 6 (``winget install JRSoftware.InnoSetup``, or set
``ISCC`` to its ISCC.exe); a .dmg needs a Mac. Signing: set ``MACOS_SIGN_IDENTITY`` for a
Developer ID signature (otherwise ad hoc); Windows builds made here are unsigned.
Standard library only, so any Python 3.9+ runs it.
"""

from __future__ import annotations

import os
import platform
import shutil
import stat
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
BUILD = REPO / "build"
sys.path.insert(0, str(HERE))

import build  # noqa: E402  (packaging/build.py, beside this file)

WINDOWS = sys.platform.startswith("win")


def host_target() -> str:
    if WINDOWS:
        return "win-x64"
    if sys.platform == "darwin":
        return "osx-arm64" if platform.machine() == "arm64" else "osx-x64"
    return "linux-x64"


VENV = REPO / ".venv"
VENV_BIN = VENV / ("Scripts" if WINDOWS else "bin")


def venv_python() -> Path:
    """Where the .venv's Python is (it may be missing, or a link to a removed Python)."""
    return VENV_BIN / ("python.exe" if WINDOWS else "python")


def venv_runs() -> bool:
    """Whether the .venv's Python starts: on Windows its python.exe is a copied redirector
    that is still there after its base Python is removed."""
    try:
        return (
            subprocess.call(
                [str(venv_python()), "-c", ""], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
            )
            == 0
        )
    except OSError:
        return False


def dev_python() -> str:
    """The checkout's .venv Python when ``dev`` made one, else the Python running this."""
    venv = venv_python()
    return str(venv) if venv.is_file() else sys.executable


def run(*args: str, env: dict | None = None) -> None:
    print("> " + " ".join(f'"{a}"' if " " in a else a for a in args), flush=True)
    code = subprocess.call(list(args), cwd=REPO, env=env)
    if code:
        raise SystemExit(code)


def tik(*args: str) -> None:
    """``tik`` from this checkout: the engine from src/, the bridge beside it."""
    env = dict(os.environ)
    paths = [str(REPO / "src"), str(REPO / "bridge")]
    env["PYTHONPATH"] = os.pathsep.join(paths + [env.get("PYTHONPATH", "")]).rstrip(os.pathsep)
    run(dev_python(), "-m", "tik_manager5.cli", *args, env=env)


# Development --------------------------------------------------------------------------

ACTIVATE = """
To use it by hand (make jobs use it on their own):
  cmd:         .venv\\Scripts\\activate.bat
  PowerShell:  .venv\\Scripts\\Activate.ps1
  bash, zsh:   source .venv/bin/activate
or "make shell" opens a new shell with it active."""


def _named_dccs(names) -> list[str]:
    """``maya,houdini trigger3`` as ``["maya", "houdini", "trigger3"]``."""
    return [dcc for name in names for dcc in name.split(",") if dcc]


def dev(*dccs: str) -> None:
    """Make .venv, or reuse it, and install whatever is missing or out of date; then put this
    checkout into the DCCs found (or the ones named), unless ``--no-dcc``."""
    if VENV.exists() and not venv_runs():
        print(f"{VENV} has no Python (it was moved or its Python removed); making it again")
        shutil.rmtree(VENV)
    if not VENV.exists():
        if sys.version_info < (3, 11):
            print("note: the hub needs Python 3.11+; the engine and tests run on 3.9+")
        run(sys.executable, "-m", "venv", str(VENV))
    else:
        print(f"using {VENV}")
    run(dev_python(), "-m", "pip", "install", "--quiet", "--upgrade", "pip")
    run(dev_python(), "-m", "pip", "install", "-e", ".[dev]", "PySide6", "pytest-qt")
    if "--no-dcc" not in dccs and "none" not in dccs:
        print()
        try:
            tik("dcc", "install", *[d for c in dccs for d in c.split(",") if d] or ["--all"])
        except SystemExit:
            print("Some DCCs could not be set up (see above); the .venv is ready all the same.")
    print(f"\nready: {dev_python()}" + ACTIVATE)


def shell() -> None:
    """A new shell with .venv active; ``exit`` returns to the one you were in."""
    if not VENV_BIN.is_dir():
        raise SystemExit("no .venv yet: run make dev first")
    env = dict(os.environ, VIRTUAL_ENV=str(VENV))
    env["PATH"] = os.pathsep.join([str(VENV_BIN), env.get("PATH", "")])
    env.pop("PYTHONHOME", None)
    if WINDOWS:
        command = [env.get("COMSPEC", "cmd.exe"), "/k", "prompt (.venv) $P$G"]
    else:
        command = [env.get("SHELL", "/bin/sh")]
    print(f"{VENV} is active in this shell; type exit to leave it", flush=True)
    raise SystemExit(subprocess.call(command, cwd=REPO, env=env))


def lint() -> None:
    run(dev_python(), "-m", "ruff", "check", ".")
    run(dev_python(), "-m", "ruff", "format", "--check", ".")


def format_code() -> None:
    run(dev_python(), "-m", "ruff", "format", ".")
    run(dev_python(), "-m", "ruff", "check", "--fix", ".")


#: Tests that need more than one process and the code under test: real projects on disk,
#: concurrency, package builds and Maya. The tests marked ``slow`` count as integration too.
INTEGRATION = ("tests/integration", "tests/mayapy", "tests/packaging")
SUITES = ("--unit", "--integration", "--hub")


def tests(*args: str) -> None:
    """``pytest -q``, or only the suites named (``--unit``, ``--integration``, ``--hub``);
    every other argument goes to pytest."""
    suites = [a for a in args if a in SUITES]
    extra = [a for a in args if a not in SUITES]
    pytest = [dev_python(), "-m", "pytest", "-q", *extra]
    ignore = [f"--ignore={path}" for path in INTEGRATION]
    if not suites:
        run(*pytest)
    if "--unit" in suites:
        run(*pytest, "tests", *ignore, "-m", "not slow")
    if "--integration" in suites:
        run(*pytest, *INTEGRATION)
        run(*pytest, "tests", *ignore, "-m", "slow")
    if "--hub" in suites:
        run(*pytest, "hub/pytests")


def hub(*args: str) -> None:
    run(dev_python(), str(REPO / "hub" / "run_hub.py"), *args)


def docs_ref() -> None:
    run(dev_python(), str(REPO / "tools" / "gen_reference.py"))


def docs() -> None:
    """docs/source, built with the pinned tools and as strictly as Read the Docs does."""
    requirements = str(REPO / "docs" / "requirements.txt")
    run(dev_python(), "-m", "pip", "install", "-q", "-r", requirements)
    source, out = str(REPO / "docs" / "source"), BUILD / "docs"
    strict = ("-W", "--keep-going", "-j", "auto")
    run(dev_python(), "-m", "sphinx", *strict, "-b", "html", source, str(out))
    print(f"open {out / 'index.html'}")


# Packaging ----------------------------------------------------------------------------


def wheel() -> Path:
    """The engine wheel, built fresh into build/dist."""
    dist = BUILD / "dist"
    shutil.rmtree(dist, ignore_errors=True)
    run(sys.executable, "-m", "pip", "wheel", ".", "--no-deps", "-w", str(dist))
    return next(dist.glob("tik_engine-*.whl"))


def python_archive(target: str) -> Path:
    # Named after the pinned URL, as fetch_qt names its wheels: a pin bump downloads anew
    # instead of failing on the archive kept from the old pin.
    url = build.pins()["targets"][target]["url"]
    return build.fetch_python(target, BUILD / build._wheel_name(url))


def stage(target: str) -> Path:
    qt = BUILD / f"qt-{target}"
    build.fetch_qt(target, qt)
    out = BUILD / f"stage-{target}"
    return build.stage(target, out, wheel(), python_archive(target), qt_wheels=qt)


def write_sha256(path: Path) -> None:
    line = f"{build.sha256(path)}  {path.name}\n"
    Path(f"{path}.sha256").write_text(line, encoding="ascii")
    print(f"{path}.sha256")


def find_iscc() -> str:
    candidates = [os.environ.get("ISCC", "")]
    for base in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA"):
        root = os.environ.get(base)
        if root:
            candidates.append(os.path.join(root, "Inno Setup 6", "ISCC.exe"))
            candidates.append(os.path.join(root, "Programs", "Inno Setup 6", "ISCC.exe"))
    candidates.append(shutil.which("iscc") or "")
    for candidate in candidates:
        if candidate and os.path.isfile(candidate):
            return candidate
    raise SystemExit(
        "Inno Setup 6 was not found. Install it (winget install JRSoftware.InnoSetup) "
        "or set ISCC to the full path of ISCC.exe."
    )


def remove_tree(path: Path) -> None:
    """Delete a folder that may hold read-only files: published files are read-only, and on
    Windows ``rmtree`` cannot remove those, so an earlier smoke run's publish stayed behind
    and failed the next one."""

    def make_writable(func, name, _info):  # noqa: ANN001 - rmtree's error hook
        # Windows refuses a read-only file; POSIX refuses an entry of a read-only folder.
        for target in (os.path.dirname(name), name):
            try:
                os.chmod(target, stat.S_IWRITE | stat.S_IREAD | stat.S_IEXEC)
            except OSError:
                pass
        try:
            func(name)
        except OSError:
            pass

    if not path.exists():
        return
    if sys.version_info >= (3, 12):
        shutil.rmtree(path, onexc=make_writable)
    else:
        shutil.rmtree(path, onerror=make_writable)


def installer(target: str) -> Path:
    out = BUILD / "installers"
    if target.startswith("win") and not WINDOWS:
        raise SystemExit("the Windows installer is built on Windows (it needs Inno Setup)")
    if target.startswith("osx") and sys.platform != "darwin":
        raise SystemExit("the macOS .dmg is built on a Mac (it needs codesign and hdiutil)")
    staged = stage(target)
    version = build.pep440_version()
    if target.startswith("win"):
        for old in out.glob("TikManager5-*-win-x64-setup.exe*"):
            old.unlink()
        run(
            find_iscc(),
            f"/DAppVersion={version}",
            f"/DAppVersionNumeric={build.version_as('numeric')}",
            f"/DStageDir={staged}",
            f"/DOutputDir={out}",
            str(HERE / "windows" / "TikManager5.iss"),
        )
        path = next(out.glob(f"TikManager5-{version}-win-x64-setup.exe"))
    elif target.startswith("osx"):
        app = build.macos_app(staged, BUILD / f"app-{target}")
        run(
            "sh",
            str(HERE / "macos" / "sign.sh"),
            str(app),
            os.environ.get("MACOS_SIGN_IDENTITY", "-"),
        )
        root = BUILD / f"dmgroot-{target}"
        shutil.rmtree(root, ignore_errors=True)
        root.mkdir(parents=True)
        shutil.copytree(app, root / app.name, symlinks=True)
        (root / "Applications").symlink_to("/Applications")
        command = root / "Install into DCCs.command"
        shutil.copy2(HERE / "macos" / "Install into DCCs.command", command)
        command.chmod(0o755)
        out.mkdir(parents=True, exist_ok=True)
        path = out / f"TikManager5-{version}-{target}.dmg"
        run(
            "hdiutil",
            "create",
            "-volname",
            "Tik Manager 5",
            "-srcfolder",
            str(root),
            "-ov",
            "-format",
            "UDZO",
            str(path),
        )
    else:
        write_sha256(build.linux_deb(staged, out))
        path = build.linux_tarball(staged, out)
    write_sha256(path)
    return path


def server(target: str) -> Path:
    staged = build.stage_server(target, BUILD / f"server-{target}", wheel(), python_archive(target))
    path = build.server_archive(staged, target, BUILD / "server")
    write_sha256(path)
    return path


def smoke(target: str) -> None:
    staged = BUILD / f"stage-{target}"
    if not (staged / "bin").is_dir():
        raise SystemExit(f"{staged} is not staged yet: run the installer or stage job first")
    remove_tree(BUILD / "smoke")  # smoke.py makes its project afresh
    run(
        sys.executable,
        str(HERE / "smoke.py"),
        "--home",
        str(staged),
        "--work",
        str(BUILD / "smoke"),
        "--transcript",
        str(BUILD / f"smoke-{target}.txt"),
    )


def clean() -> None:
    remove_tree(BUILD)
    print(f"removed {BUILD}")


# Command line -------------------------------------------------------------------------

JOBS = {
    "dev": lambda *a: dev(*a),
    "shell": lambda *a: shell(),
    "check": lambda *a: (lint(), tests()),
    "lint": lambda *a: lint(),
    "format": lambda *a: format_code(),
    "tests": lambda *a: tests(*a),
    "tests-unit": lambda *a: tests("--unit", *a),
    "tests-integration": lambda *a: tests("--integration", *a),
    "tests-hub": lambda *a: tests("--hub", *a),
    "hub": lambda *a: hub(*a),
    "dcc-list": lambda *a: tik("dcc", "list", *a),
    "dcc-install": lambda *names: tik("dcc", "install", *(_named_dccs(names) or ("--all",))),
    "dcc-uninstall": lambda *names: tik(
        "dcc", "install", *(_named_dccs(names) or ("--all",)), "--uninstall"
    ),
    "docs-ref": lambda *a: docs_ref(),
    "docs": lambda *a: docs(),
    "version": lambda *a: print(build.version_as("pep440")),
    "installer": lambda *a: installer(a[0] if a else host_target()),
    "stage": lambda *a: stage(a[0] if a else host_target()),
    "server": lambda *a: server(a[0] if a else host_target()),
    "smoke": lambda *a: smoke(a[0] if a else host_target()),
    "release": lambda *a: release(),
    "clean": lambda *a: clean(),
}


def release() -> None:
    target = host_target()
    lint()
    tests()
    installer(target)
    server(target)
    smoke(target)
    print(f"release files for {target} are in {BUILD / 'installers'} and {BUILD / 'server'}")


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if not argv or argv[0] in ("help", "-h", "--help"):
        print(__doc__.split("\n\n", 2)[2].rstrip())
        return 0
    job, args = argv[0], argv[1:]
    if job not in JOBS:
        print(f"unknown job {job!r}; run: make help", file=sys.stderr)
        return 1
    if job in ("installer", "stage", "server", "smoke") and args and args[0] not in build.TARGETS:
        print(f"unknown target {args[0]!r}; expected one of {', '.join(build.TARGETS)}")
        return 1
    JOBS[job](*args)
    return 0


if __name__ == "__main__":
    sys.exit(main())
