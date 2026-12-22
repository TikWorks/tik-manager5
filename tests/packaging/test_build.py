"""packaging/: the version stamp, staging, the Linux tarball, the smoke test and the Inno
Setup script (its structure; it compiles only on Windows, in .github/workflows/package.yml)."""

from __future__ import annotations

import hashlib
import importlib.util
import io
import json
import os
import py_compile
import re
import shutil
import ssl
import subprocess
import sys
import tarfile
import threading
import zipfile
from pathlib import Path

import pytest

import tik_manager5

REPO = Path(__file__).resolve().parents[2]
PACKAGING = REPO / "packaging"


def load(name: str):
    spec = importlib.util.spec_from_file_location(f"packaging_{name}", PACKAGING / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


build = load("build")


def test_one_version_stamp():
    import tik_bridge

    assert build.pep440_version() == tik_manager5.__version__
    assert tik_bridge.__version__ == tik_manager5.__version__
    pyproject = (REPO / "pyproject.toml").read_text()
    assert (
        'dynamic = ["version"]' in pyproject
        and 'path = "src/tik_manager5/__init__.py"' in pyproject
    )


def test_hatchling_floor_reads_the_list_form_license_files():
    # Hatchling before 1.26 takes `project.license-files` only as a table and
    # fails on the list form; 1.27 is the PEP 639 release that writes
    # License-Expression. The declared floor must be able to build the engine.
    pyproject = (REPO / "pyproject.toml").read_text(encoding="utf-8")
    assert re.search(r"^license-files = \[", pyproject, re.MULTILINE)
    floor = re.search(r'"hatchling>=(\d+)\.(\d+)', pyproject)
    assert floor and (int(floor.group(1)), int(floor.group(2))) >= (1, 27)


@pytest.mark.parametrize(
    ("version", "semver", "numeric", "deb"),
    [
        ("5.0.0.dev0", "5.0.0-dev0", "5.0.0.0", "5.0.0~dev0"),
        ("5.1.2", "5.1.2", "5.1.2.0", "5.1.2"),
        ("5.1.0rc3", "5.1.0-rc3", "5.1.0.3", "5.1.0~rc3"),
    ],
)
def test_version_formats(version, semver, numeric, deb):
    assert build.version_as("pep440", version) == version
    assert build.version_as("semver", version) == semver
    assert build.version_as("numeric", version) == numeric
    assert build.version_as("deb", version) == deb


def test_python_pins_are_complete():
    pins = json.loads((PACKAGING / "python-pins.json").read_text())
    assert set(pins["targets"]) == set(build.TARGETS)
    for target, pin in pins["targets"].items():
        assert re.fullmatch(r"[0-9a-f]{64}", pin["sha256"]), target
        assert pin["url"].startswith("https://github.com/astral-sh/python-build-standalone/")
        assert pins["python"] in pin["url"] and pins["release"] in pin["url"]


def test_pyside6_pins_are_complete():
    qt = json.loads((PACKAGING / "python-pins.json").read_text())["pyside6"]
    assert set(qt["targets"]) == set(build.TARGETS)
    for target, wheels in qt["targets"].items():
        names = sorted(build._wheel_name(pin["url"]).split("-")[0] for pin in wheels)
        assert names == ["PySide6_Essentials", "shiboken6"], target
        for pin in wheels:
            assert re.fullmatch(r"[0-9a-f]{64}", pin["sha256"]), target
            assert pin["url"].startswith("https://files.pythonhosted.org/packages/")
            assert f"-{qt['version']}-" in pin["url"]


def test_verify_qt_refuses_a_missing_or_wrong_wheel(tmp_path):
    with pytest.raises(SystemExit, match="run fetch-qt"):
        build.verify_qt("linux-x64", tmp_path)
    for pin in build.pins()["pyside6"]["targets"]["linux-x64"]:
        (tmp_path / build._wheel_name(pin["url"])).write_bytes(b"not a wheel")
    with pytest.raises(SystemExit, match="does not match the pin"):
        build.verify_qt("linux-x64", tmp_path)


def test_install_wheel_unpacks_into_site_packages(tmp_path):
    wheel = tmp_path / "demo-1.0-cp39-abi3-any.whl"
    with zipfile.ZipFile(wheel, "w") as archive:
        tool = zipfile.ZipInfo("demo/tool")
        tool.external_attr = 0o755 << 16
        archive.writestr(tool, "#!/bin/sh\n")
        archive.writestr("demo/__init__.py", "")
        archive.writestr("demo-1.0.dist-info/METADATA", "Name: demo\n")
    site = tmp_path / "site"
    build._install_wheel(wheel, site)
    assert (site / "demo" / "__init__.py").is_file()
    assert (site / "demo-1.0.dist-info" / "METADATA").is_file()
    if sys.platform != "win32":
        assert (site / "demo" / "tool").stat().st_mode & 0o111
    with zipfile.ZipFile(wheel, "a") as archive:
        archive.writestr("demo-1.0.data/scripts/demo", "")
    with pytest.raises(SystemExit, match=".data folder"):
        build._install_wheel(wheel, tmp_path / "other")


def test_verify_python_refuses_a_wrong_archive(tmp_path):
    bogus = tmp_path / "python.tar.gz"
    bogus.write_bytes(b"not python")
    with pytest.raises(SystemExit, match="does not match the pin"):
        build.verify_python("linux-x64", bogus)


@pytest.fixture(scope="module")
def wheel(tmp_path_factory):
    """A wheel shaped like the real one (the real one is built with pip in CI)."""
    out = (
        tmp_path_factory.mktemp("dist") / f"tik_engine-{tik_manager5.__version__}-py3-none-any.whl"
    )
    src = REPO / "src"
    with zipfile.ZipFile(out, "w") as archive:
        for path in sorted((src / "tik_manager5").rglob("*.py")):
            archive.write(path, path.relative_to(src).as_posix())
        archive.writestr(
            f"tik_engine-{tik_manager5.__version__}.dist-info/METADATA",
            f"Metadata-Version: 2.1\nName: tik-engine\nVersion: {tik_manager5.__version__}\n",
        )
    return out


@pytest.fixture(scope="module")
def staged(tmp_path_factory, wheel):
    if sys.platform == "win32":
        pytest.skip("the local stand-in Python is a POSIX venv")
    out = tmp_path_factory.mktemp("stage") / "home"
    return build.stage("linux-x64", out, wheel, python_venv=True)


def test_stage_layout(staged):
    for rel in (
        "python/bin/python3",
        "src/tik_manager5/__init__.py",
        "bridge/tik_bridge/maya_setup/__init__.py",
        "bridge/tik_bridge/maya_setup/module/scripts/userSetup.py",
        "hub/run_hub.py",
        "hub/tik_manager5_hub/app.py",
        "bin/tik",
        "bin/tik-hub",
        "install.sh",
        "README.txt",
        "licenses/COPYING",
        "licenses/COPYING.LESSER",
        "VERSION",
    ):
        assert (staged / rel).exists(), rel
    assert (staged / "VERSION").read_text().strip() == tik_manager5.__version__
    # The services are never part of the artist's install: artists do not run them.
    for folder in ("relay", "gateway"):
        assert not (staged / folder).exists(), folder
    for package in ("tik_relay", "tik_gateway"):
        assert not list(staged.rglob(package)), package
    pth = next(staged.glob("python/lib/python3.*/site-packages/tik_manager5.pth"))
    assert (pth.parent / pth.read_text().strip()).resolve() == (staged / "src").resolve()
    assert next(staged.glob("wheels/tik_engine-*.whl"))
    assert not list((staged / "hub").rglob("__pycache__/*.cpython-*-pytest-*.pyc"))
    assert "run_hub.py" in (staged / "bin" / "tik-hub").read_text()


@pytest.fixture(scope="module")
def server(tmp_path_factory, wheel):
    if sys.platform == "win32":
        pytest.skip("the local stand-in Python is a POSIX venv")
    out = tmp_path_factory.mktemp("server") / "home"
    return build.stage_server("linux-x64", out, wheel, python_venv=True)


def test_server_package_layout(server):
    for rel in (
        "python/bin/python3",
        "src/tik_manager5/__init__.py",
        "relay/tik_relay/__main__.py",
        "gateway/tik_gateway/__main__.py",
        "bin/tik-relay",
        "bin/tik-gateway",
        "bin/tik",
        "README.txt",
        "licenses/COPYING",
        "licenses/COPYING.LESSER",
        "VERSION",
    ):
        assert (server / rel).exists(), rel
    # The artist's install stays out of it: no hub, bridge or Qt.
    for folder in ("hub", "bridge", "wheels"):
        assert not (server / folder).exists(), folder
    assert "LGPL" in (server / "README.txt").read_text()


@pytest.mark.parametrize(("name", "command"), [("relay", "serve"), ("gateway", "invite")])
def test_server_commands_run_from_their_own_python(server, tmp_path, name, command):
    env = {"HOME": str(tmp_path), "PATH": "/usr/bin:/bin"}
    result = subprocess.run(
        [str(server / "bin" / f"tik-{name}"), command, "--help"],
        capture_output=True,
        text=True,
        env=env,
    )
    assert result.returncode == 0, result.stderr
    assert "--db" in result.stdout
    version = subprocess.run(
        [str(server / "bin" / "tik"), "--version"], capture_output=True, text=True, env=env
    )
    assert version.stdout.strip() == f"tik {tik_manager5.__version__}"


def test_server_archive(server, tmp_path):
    path = build.server_archive(server, "linux-x64", tmp_path / "out")
    name = f"tik-manager5-server-{tik_manager5.__version__}-linux-x64"
    assert path.name == f"{name}.tar.gz"
    with tarfile.open(path) as tar:
        names = tar.getnames()
    assert f"{name}/bin/tik-relay" in names and f"{name}/relay/tik_relay/cli.py" in names
    windows = build.server_archive(server, "win-x64", tmp_path / "win")
    assert windows.suffix == ".zip"
    with zipfile.ZipFile(windows) as archive:
        assert f"{name.replace('linux-x64', 'win-x64')}/README.txt" in archive.namelist()
    with pytest.raises(SystemExit, match="not a staged server"):
        build.server_archive(tmp_path, "linux-x64", tmp_path / "x")


def test_staged_tik_runs_from_its_own_python(staged, tmp_path):
    env = {"HOME": str(tmp_path), "PATH": "/usr/bin:/bin"}
    version = subprocess.run(
        [str(staged / "bin/tik"), "--version"], capture_output=True, text=True, env=env
    )
    assert version.stdout.strip() == f"tik {tik_manager5.__version__}"
    listing = subprocess.run(
        [str(staged / "bin/tik"), "dcc", "list", "--json"], capture_output=True, text=True, env=env
    )
    assert listing.returncode == 0, listing.stderr
    expected = "macos" if sys.platform == "darwin" else "linux"
    assert json.loads(listing.stdout)["system"] == expected


def test_smoke_script_against_the_staged_copy(staged, tmp_path):
    smoke = load("smoke")
    summary = tmp_path / "summary.md"
    code = smoke.main(
        [
            "--home",
            str(staged),
            "--work",
            str(tmp_path / "work"),
            "--transcript",
            str(tmp_path / "transcript.txt"),
            "--summary",
            str(summary),
            "--skip-hub",
        ]
    )
    text = summary.read_text()
    assert code == 0, (tmp_path / "transcript.txt").read_text()
    assert "**FAIL**" not in text
    for step in ("tik --version", "first save and publish", "tik verify", "engine.ping"):
        assert step in text


def test_smoke_never_reads_the_machines_own_settings(tmp_path, monkeypatch):
    """A tester's real studio (guardrails mode refuses to act as the smoke person) once failed
    the smoke test on a developer machine: every command runs on an empty profile."""
    smoke = load("smoke")
    for name in (
        "APPDATA",
        "LOCALAPPDATA",
        "XDG_CONFIG_HOME",
        "TIK_USER_SETTINGS",
        "TIK_CACHE_DIR",
    ):
        monkeypatch.setenv(name, str(tmp_path / "real" / name))
    runner = smoke.Smoke(tmp_path / "home", None)
    runner.isolate(tmp_path / "work" / "profile")
    profile = (tmp_path / "work" / "profile").resolve()
    for name in (
        "APPDATA",
        "LOCALAPPDATA",
        "XDG_CONFIG_HOME",
        "XDG_CACHE_HOME",
        "XDG_DATA_HOME",
        "TIK_USER_SETTINGS",
        "TIK_CACHE_DIR",
    ):
        assert Path(runner.env[name]).resolve().is_relative_to(profile), name
    assert not (profile / "settings.json").exists()


@pytest.mark.skipif(sys.platform == "win32", reason="the stand-in Python is a sh script")
def test_smoke_gives_up_on_a_sidecar_that_never_gets_ready(tmp_path, monkeypatch):
    smoke = load("smoke")
    monkeypatch.setattr(smoke, "SIDECAR_START_TIMEOUT", 1)
    home = tmp_path / "home"
    python = home / "python" / "bin" / "python3"
    python.parent.mkdir(parents=True)
    python.write_text("#!/bin/sh\nexec sleep 600\n")  # starts, never prints its ready line
    python.chmod(0o755)
    runner = smoke.Smoke(home, None)
    started = []
    real_popen = subprocess.Popen

    def popen(*args, **kwargs):
        started.append(real_popen(*args, **kwargs))
        return started[-1]

    monkeypatch.setattr(smoke.subprocess, "Popen", popen)
    done = []
    worker = threading.Thread(
        target=lambda: done.append(smoke._start_sidecar(runner, tmp_path / "run")), daemon=True
    )
    worker.start()
    worker.join(timeout=30)
    assert done == [None], "the start wait never returned"
    assert runner.results[-1][:2] == ("sidecar starts", False)
    assert "no ready line" in runner.results[-1][2]
    assert started[0].poll() is not None  # killed


def test_make_dev_remakes_a_broken_venv(tmp_path, monkeypatch):
    make = load("make")
    venv = tmp_path / ".venv"
    venv_bin = venv / ("Scripts" if sys.platform == "win32" else "bin")
    venv_bin.mkdir(parents=True)
    if sys.platform != "win32":
        (venv_bin / "python").symlink_to(tmp_path / "removed-python3.12")  # dangling
    monkeypatch.setattr(make, "VENV", venv)
    monkeypatch.setattr(make, "VENV_BIN", venv_bin)
    calls = []

    def run(*args, env=None):
        calls.append(list(args))
        if args[1:3] == ("-m", "venv"):
            new = make.venv_python()
            new.parent.mkdir(parents=True, exist_ok=True)
            new.write_text("")

    monkeypatch.setattr(make, "run", run)
    make.dev("--no-dcc")
    assert calls[0] == [sys.executable, "-m", "venv", str(venv)]
    pip = [call for call in calls if "pip" in call]
    assert pip and all(call[0] == str(make.venv_python()) for call in pip)


def test_make_dev_remakes_a_venv_whose_python_does_not_run(tmp_path, monkeypatch):
    # Windows: the venv's python.exe is a copied redirector that outlives its base Python.
    make = load("make")
    venv = tmp_path / ".venv"
    venv_bin = venv / ("Scripts" if sys.platform == "win32" else "bin")
    venv_bin.mkdir(parents=True)
    monkeypatch.setattr(make, "VENV", venv)
    monkeypatch.setattr(make, "VENV_BIN", venv_bin)
    make.venv_python().write_text("not a program")
    calls = []
    monkeypatch.setattr(make, "run", lambda *args, env=None: calls.append(list(args)))
    assert not make.venv_runs()
    make.dev("--no-dcc")
    assert calls[0] == [sys.executable, "-m", "venv", str(venv)]
    assert not venv.exists()  # removed; the stubbed run made nothing


@pytest.mark.skipif(
    sys.platform == "win32" or shutil.which("make") is None, reason="needs GNU make"
)
def test_makefile_skips_a_venv_whose_python_is_gone(tmp_path):
    shutil.copy2(REPO / "Makefile", tmp_path / "Makefile")
    venv_bin = tmp_path / ".venv" / "bin"
    venv_bin.mkdir(parents=True)
    (venv_bin / "python").symlink_to(tmp_path / "removed-python3.12")  # dangling

    def dry_run():
        env = {k: v for k, v in os.environ.items() if k != "PYTHON"}
        result = subprocess.run(
            ["make", "-n", "-f", "Makefile", "dev"],
            cwd=tmp_path,
            env=env,
            capture_output=True,
            text=True,
        )
        assert result.returncode == 0, result.stderr
        return result.stdout

    assert dry_run().startswith("python3 packaging/make.py dev")
    (venv_bin / "python").unlink()
    (venv_bin / "python").symlink_to(sys.executable)
    assert dry_run().startswith(".venv/bin/python packaging/make.py dev")


def test_python_archive_is_named_after_the_pin(tmp_path, monkeypatch):
    # A pin bump must not reuse the archive kept from the old pin (it fails its SHA-256).
    make = load("make")
    base = "https://example.invalid/download/{0}/cpython-3.13.{0}%2B2026-x86_64.tar.gz"
    pin = {"targets": {"linux-x64": {"url": base.format(1), "sha256": "a"}}}
    monkeypatch.setattr(make.build, "pins", lambda: pin)
    monkeypatch.setattr(make, "BUILD", tmp_path)
    monkeypatch.setattr(make.build, "fetch_python", lambda target, out: out)
    old = make.python_archive("linux-x64")
    pin["targets"]["linux-x64"]["url"] = base.format(2)
    new = make.python_archive("linux-x64")
    assert old == tmp_path / "cpython-3.13.1+2026-x86_64.tar.gz"
    assert new == tmp_path / "cpython-3.13.2+2026-x86_64.tar.gz"


def test_downloads_accept_any_trusted_certificate_as_the_chain_end(tmp_path, monkeypatch):
    # Windows may hold a root and a cross-signed copy of it; Python loads them in a random
    # order, and without this flag OpenSSL refused github.com on some runs and not others.
    seen = []

    def urlopen(url, timeout, context):
        seen.append(context)
        return io.BytesIO(b"python")

    digest = hashlib.sha256(b"python").hexdigest()
    pin = {"url": "https://example.invalid/python.tar.gz", "sha256": digest}
    monkeypatch.setattr(build, "pins", lambda: {"targets": {"linux-x64": pin}})
    monkeypatch.setattr(build.urllib.request, "urlopen", urlopen)
    out = build.fetch_python("linux-x64", tmp_path / "python.tar.gz")
    assert out.read_bytes() == b"python"
    assert [path.name for path in tmp_path.iterdir()] == ["python.tar.gz"]  # no .part left
    (context,) = seen
    assert context.verify_flags & 0x80000  # X509_V_FLAG_PARTIAL_CHAIN
    assert context.check_hostname and context.verify_mode == ssl.CERT_REQUIRED


def test_lint_skips_local_scratch_in_dot_folders(tmp_path):
    # Scripts left in .speed-results failed "make release" at its first step.
    pytest.importorskip("ruff")
    shutil.copy2(REPO / "pyproject.toml", tmp_path)
    for folder in (".scratch", "src"):
        (tmp_path / folder).mkdir()
        (tmp_path / folder / "messy.py").write_text("import sys\n", encoding="utf-8")
    result = subprocess.run(
        [sys.executable, "-m", "ruff", "check", ".", "--no-cache", "--output-format", "concise"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
    )
    assert "src" in result.stdout and ".scratch" not in result.stdout, result.stderr


def test_linux_tarball(staged, tmp_path):
    path = build.linux_tarball(staged, tmp_path)
    name = f"tik-manager5-{tik_manager5.__version__}-linux-x64"
    assert path.name == f"{name}.tar.gz"
    with tarfile.open(path) as tar:
        names = tar.getnames()
        member = tar.getmember(f"{name}/install.sh")
    assert f"{name}/bin/tik" in names and f"{name}/src/tik_manager5/cli.py" in names
    assert member.mode & 0o111 and member.uid == 0


def _ar_members(path: Path) -> dict[str, bytes]:
    data = path.read_bytes()
    assert data[:8] == b"!<arch>\n"
    members, at = {}, 8
    while at < len(data):
        header = data[at : at + 60]
        assert header[58:60] == b"`\n"
        size = int(header[48:58])
        members[header[:16].decode().strip()] = data[at + 60 : at + 60 + size]
        at += 60 + size + (size % 2)
    return members


def test_linux_deb(staged, tmp_path):
    import io

    path = build.linux_deb(staged, tmp_path)
    assert path.name == f"tik-manager5_{build.version_as('deb')}_amd64.deb"
    members = _ar_members(path)
    assert list(members) == ["debian-binary", "control.tar.gz", "data.tar.gz"]
    assert members["debian-binary"] == b"2.0\n"
    with tarfile.open(fileobj=io.BytesIO(members["control.tar.gz"])) as tar:
        control = tar.extractfile("./control").read().decode()
        md5sums = tar.extractfile("./md5sums").read().decode()
        assert tar.getmember("./postinst").mode == 0o755
    assert f"Version: {build.version_as('deb')}\n" in control
    assert "Package: tik-manager5\n" in control and "Architecture: amd64\n" in control
    assert "opt/tik-manager5/src/tik_manager5/cli.py" in md5sums
    with tarfile.open(fileobj=io.BytesIO(members["data.tar.gz"])) as tar:
        infos = {info.name: info for info in tar.getmembers()}
    # dpkg reads ustar/GNU tar only: a PAX header ('x') makes it refuse the package.
    assert all(
        info.type in (tarfile.REGTYPE, tarfile.DIRTYPE, tarfile.SYMTYPE) for info in infos.values()
    )
    assert all(info.uid == 0 and info.gid == 0 for info in infos.values())
    for rel in (
        "./opt/tik-manager5/bin/tik",
        "./opt/tik-manager5/bin/tik-hub",
        "./opt/tik-manager5/hub/run_hub.py",
        "./opt/tik-manager5/licenses/COPYING.LESSER",
        "./usr/bin/tik",
        "./usr/bin/tik-hub",
        "./usr/share/applications/tik-manager5-hub.desktop",
        "./usr/share/doc/tik-manager5/copyright",
    ):
        assert rel in infos, rel
    assert (
        infos["./usr/bin/tik"].mode == 0o755 and infos["./opt/tik-manager5/bin/tik"].mode == 0o755
    )
    # install.sh is the tarball's installer; dpkg does its job here.
    assert "./opt/tik-manager5/install.sh" not in infos
    if shutil.which("dpkg-deb"):
        listing = subprocess.run(
            ["dpkg-deb", "--contents", str(path)], capture_output=True, text=True
        )
        assert listing.returncode == 0, listing.stderr
        assert "./usr/bin/tik-hub" in listing.stdout


def test_macos_tarball_is_the_manual_install(wheel, tmp_path):
    """macOS ships as a manual install, as Tik Manager 4: the staged folder with install.sh
    and a macOS README, packed on any OS."""
    if sys.platform == "win32":
        pytest.skip("the local stand-in Python is a POSIX venv")
    staged = build.stage("osx-arm64", tmp_path / "stage", wheel, python_venv=True)
    assert (staged / "install.sh").stat().st_mode & 0o111
    assert "xattr -dr com.apple.quarantine" in (staged / "README.txt").read_text()
    path = build.macos_tarball("osx-arm64", staged, tmp_path / "out")
    name = f"tik-manager5-{tik_manager5.__version__}-osx-arm64"
    assert path.name == f"{name}.tar.gz"
    with tarfile.open(path) as tar:
        names = tar.getnames()
    for rel in ("install.sh", "README.txt", "bin/tik", "bin/tik-hub", "hub/run_hub.py"):
        assert f"{name}/{rel}" in names, rel
    with pytest.raises(SystemExit):
        build.macos_tarball("linux-x64", staged, tmp_path / "out")


def test_install_sh_skips_the_menu_entry_on_macos():
    text = (PACKAGING / "linux" / "install.sh").read_text()
    assert 'if [ "$(uname -s)" != Darwin ]; then' in text


def test_macos_app(staged, tmp_path):
    app = build.macos_app(staged, tmp_path)
    contents = app / "Contents"
    launcher = contents / "MacOS" / build.APP_EXECUTABLE
    assert launcher.is_file() and launcher.stat().st_mode & 0o111
    assert "Resources/tik" in launcher.read_text() and "run_hub.py" in launcher.read_text()
    assert (contents / "Resources/tik/src/tik_manager5/__init__.py").is_file()
    assert (contents / "Resources/tik/hub/run_hub.py").is_file()
    plist = (contents / "Info.plist").read_text()
    assert f"<string>{build.APP_EXECUTABLE}</string>" in plist
    assert f"<string>{build.version_as('semver')}</string>" in plist


def test_launchers_never_write_bytecode():
    # The .app is signed: a .pyc written on first launch would break its seal.
    for launcher in (build.APP_LAUNCHER, build.TIK_SH, build.TIK_HUB_SH):
        assert " -B -E -s " in launcher


def test_precompile_covers_site_packages(tmp_path):
    if sys.platform == "win32":
        pytest.skip("the local stand-in Python is a POSIX venv")
    build._venv_python(tmp_path)
    package = build.site_packages(tmp_path, "linux-x64") / "fakeqt"
    package.mkdir()
    (package / "__init__.py").write_text("VALUE = 1\n")
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "mod.py").write_text("VALUE = 2\n")
    build._precompile(tmp_path, "linux-x64")
    assert list((package / "__pycache__").glob("__init__.cpython-*.pyc"))
    assert list((tmp_path / "src" / "__pycache__").glob("mod.cpython-*.pyc"))


@pytest.mark.skipif(shutil.which("sh") is None, reason="no POSIX sh here")
def test_install_sh_is_posix_sh():
    script = PACKAGING / "linux" / "install.sh"
    result = subprocess.run(["sh", "-n", str(script)], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    for path in (PACKAGING / "macos").glob("*.sh"):
        assert subprocess.run(["sh", "-n", str(path)]).returncode == 0
    command = PACKAGING / "macos" / "Install into DCCs.command"
    assert subprocess.run(["sh", "-n", str(command)]).returncode == 0


def sh_path(folder: Path, env: dict[str, str]) -> str:
    """``folder`` as install.sh's sh spells it under ``env``: itself on Linux and macOS,
    ``/c/...`` in Git for Windows' sh (``/tmp/...`` there only when TMP is set)."""
    out = subprocess.run(
        ["sh", "-c", 'cd "$1" && pwd', "sh", str(folder)],
        capture_output=True,
        text=True,
        env=env,
    )
    return out.stdout.strip()


@pytest.mark.skipif(shutil.which("sh") is None, reason="no POSIX sh here")
def test_install_sh_writes_absolute_paths_for_a_relative_prefix(tmp_path):
    unpacked = tmp_path / "unpacked"
    (unpacked / "src" / "tik_manager5").mkdir(parents=True)
    shutil.copy2(PACKAGING / "linux" / "install.sh", unpacked / "install.sh")
    for rel in ("python/bin/python3", "bin/tik", "bin/tik-hub"):
        stub = unpacked / rel
        stub.parent.mkdir(parents=True, exist_ok=True)
        stub.write_text("#!/bin/sh\nexit 0\n")
        stub.chmod(0o755)
    env = {"HOME": str(tmp_path / "home"), "PATH": "/usr/bin:/bin"}
    result = subprocess.run(
        ["sh", str(unpacked / "install.sh"), "--prefix", "rel/tik", "--bin-dir", "rel/bin"]
        + ["--no-dcc"],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    prefix = sh_path(tmp_path / "rel", env) + "/tik"
    wrapper = tmp_path / "rel" / "bin" / "tik"
    assert f'exec "{prefix}/bin/tik"' in wrapper.read_text()
    desktop = tmp_path / "home" / ".local/share/applications/tik-manager5-hub.desktop"
    if sys.platform == "darwin":
        assert not desktop.exists()  # macOS has no .desktop menu entries
    else:
        assert f'Exec="{prefix}/bin/tik-hub"' in desktop.read_text()
    runner = ["sh"] if sys.platform == "win32" else []  # no #! on Windows
    elsewhere = subprocess.run([*runner, str(wrapper), "--version"], cwd=unpacked, env=env)
    assert elsewhere.returncode == 0

    if sys.platform == "win32":
        return  # the rest is a Linux layout (symlinked /home); Windows uses Inno Setup
    # HOME reached through a symlink (Silverblue: /home -> /var/home): the default
    # ~/.local/bin is on PATH as given, so no "Add ... to your PATH" hint.
    (tmp_path / "var" / "home").mkdir(parents=True)
    (tmp_path / "linked").symlink_to(tmp_path / "var")
    home = tmp_path / "linked" / "home"
    env = {"HOME": str(home), "PATH": f"{home}/.local/bin:/usr/bin:/bin"}
    result = subprocess.run(
        ["sh", str(unpacked / "install.sh"), "--no-dcc"],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    assert "to your PATH" not in result.stdout
    wrapper = home / ".local" / "bin" / "tik"
    assert f'exec "{home}/.local/share/tik-manager5/bin/tik"' in wrapper.read_text()


@pytest.mark.skipif(shutil.which("sh") is None, reason="no POSIX sh here")
def test_install_sh_never_deletes_a_prefix_that_is_not_an_install(tmp_path):
    unpacked = tmp_path / "unpacked"
    (unpacked / "src" / "tik_manager5").mkdir(parents=True)


@pytest.mark.skipif(shutil.which("sh") is None, reason="no POSIX sh here")
def test_install_sh_keeps_the_shipped_bytecode_valid(tmp_path):
    # The launchers run -B: a .pyc whose recorded source mtime no longer matches is never
    # rewritten, so the install must keep the mtimes (cp -Rp, not cp -R).
    unpacked = tmp_path / "unpacked"
    package = unpacked / "src" / "tik_manager5"
    package.mkdir(parents=True)
    shutil.copy2(PACKAGING / "linux" / "install.sh", unpacked / "install.sh")
    for rel in ("python/bin/python3", "bin/tik", "bin/tik-hub"):
        stub = unpacked / rel
        stub.parent.mkdir(parents=True, exist_ok=True)
        stub.write_text("#!/bin/sh\nexit 0\n")
        stub.chmod(0o755)
    home = tmp_path / "home"
    env = {"HOME": str(home), "PATH": "/usr/bin:/bin"}

    def install(*args):
        return subprocess.run(
            ["sh", str(unpacked / "install.sh"), "--bin-dir", str(tmp_path / "bin"), *args],
            cwd=tmp_path,
            env=env,
            capture_output=True,
            text=True,
        )

    # --prefix ~/.local style: a folder that holds other things.
    keep = tmp_path / "base" / "other" / "keep.txt"
    keep.parent.mkdir(parents=True)
    keep.write_text("mine")
    for args in (("--no-dcc",), ("--uninstall",)):
        result = install("--prefix", str(tmp_path / "base"), *args)
        assert result.returncode == 1, result.stdout
        assert "not a Tik Manager 5 install" in result.stderr
        assert keep.read_text() == "mine"
    assert not (tmp_path / "base.new").exists()
    home.mkdir()
    (home / "notes.txt").write_text("mine")
    for args in (("--no-dcc",), ("--uninstall",)):
        result = install("--prefix", str(home), *args)
        assert result.returncode == 1 and "refusing" in result.stderr
        assert (home / "notes.txt").is_file()
    # The home folder under another name (~/. or a link to it) is refused the same way.
    names = [f"{home}/."] + ([] if sys.platform == "win32" else [str(tmp_path / "home-link")])
    if sys.platform != "win32":
        (tmp_path / "home-link").symlink_to(home)
    for name in names:
        result = install("--prefix", name, "--uninstall")
        assert result.returncode == 1 and "refusing" in result.stderr, result.stderr
        assert (home / "notes.txt").is_file()

    # A real install is upgraded (keeping its defaults) and uninstalled as before.
    tik = tmp_path / "tik"
    assert install("--prefix", str(tik), "--no-dcc").returncode == 0
    (tik / "defaults.json").write_text("{}")
    result = install("--prefix", str(tik), "--no-dcc")
    assert result.returncode == 0, result.stderr
    assert (tik / "defaults.json").is_file()
    result = install("--prefix", str(tik), "--uninstall")
    assert result.returncode == 0, result.stderr
    assert not tik.exists()

    module = package / "m.py"
    module.write_text("VALUE = 1\n")
    old = 1_000_000_000
    os.utime(module, (old, old))
    pyc = Path(py_compile.compile(str(module), doraise=True))
    env = {"HOME": str(tmp_path / "home"), "PATH": "/usr/bin:/bin"}
    result = subprocess.run(
        ["sh", str(unpacked / "install.sh"), "--prefix", str(tmp_path / "inst")]
        + ["--bin-dir", str(tmp_path / "bin"), "--no-dcc"],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    installed = tmp_path / "inst" / "src" / "tik_manager5" / "m.py"
    assert int(installed.stat().st_mtime) == old
    header = (installed.parent / "__pycache__" / pyc.name).read_bytes()
    assert int.from_bytes(header[8:12], "little") == old


# Inno Setup ---------------------------------------------------------------------------

ISS = PACKAGING / "windows" / "TikManager5.iss"
SECTIONS = {
    "Setup",
    "Languages",
    "InstallDelete",
    "Files",
    "Icons",
    "Run",
    "UninstallRun",
    "UninstallDelete",
    "Code",
}


def iss_sections() -> dict[str, list[str]]:
    sections: dict[str, list[str]] = {}
    current = None
    for raw in ISS.read_text().splitlines():
        line = raw.strip()
        if current != "Code" and (not line or line.startswith(";")):
            continue
        match = re.fullmatch(r"\[(\w+)\]", line)
        if match:
            current = match.group(1)
            sections[current] = []
        elif line.startswith("#"):
            continue
        elif current is not None:
            sections[current].append(raw)
    return sections


def test_inno_script_structure():
    text = ISS.read_text()
    sections = iss_sections()
    assert set(sections) == SECTIONS
    # Preprocessor blocks balance.
    opens = len(re.findall(r"^\s*#if(n?def)?\b", text, re.MULTILINE))
    assert opens == len(re.findall(r"^\s*#endif\b", text, re.MULTILINE))
    # Every {#Name} used is defined.
    defined = set(re.findall(r"#define\s+(\w+)", text))
    assert set(re.findall(r"\{#(\w+)\}", text)) <= defined
    setup = dict(line.split("=", 1) for line in sections["Setup"])
    assert setup["PrivilegesRequired"] == "lowest"
    assert "commandline" in setup["PrivilegesRequiredOverridesAllowed"]
    assert setup["DefaultDirName"] == "{autopf}\\TikManager5"
    assert " " not in setup["DefaultDirName"].split("}")[1]
    # Entry lines are "Key: value; Key: value" with known keys.
    keys = {
        "Name",
        "Source",
        "DestDir",
        "Flags",
        "Filename",
        "Parameters",
        "WorkingDir",
        "StatusMsg",
        "Description",
        "Check",
        "Comment",
        "RunOnceId",
        "Type",
        "MessagesFile",
    }
    for section in (
        "Languages",
        "InstallDelete",
        "Files",
        "Icons",
        "Run",
        "UninstallRun",
        "UninstallDelete",
    ):
        for line in sections[section]:
            for part in re.split(r";\s+(?=\w+:)", line):
                key, sep, value = part.partition(":")
                assert sep and key.strip() in keys, (section, part)
                value = value.strip()
                if value.startswith('"'):
                    assert value.endswith('"') and value.count('"') % 2 == 0, part


def test_inno_script_runs_what_the_package_has(staged):
    text = ISS.read_text()
    assert r"{app}\python\pythonw.exe" in text and r"{app}\python\python.exe" in text
    assert r'""{app}\hub\run_hub.py""' in text
    assert "-m tik_manager5.cli dcc install --all --uninstall" in text
    # The DCC page lists what dcc list --tsv found and installs into the ticked ones;
    # silent installs take every DCC found, or the ones /DCC= names.
    assert "RunTik('dcc list --tsv --output" in text and "RunTik('dcc install ' + Args" in text
    assert "InstallDccs('--all')" in text and "{param:DCC|}" in text
    assert "InstallDccs('--uninstall' + Remove)" in text  # unticked loses it
    assert 'Name: "{autoprograms}\\Tik Manager Hub"' in text
    # The staged layout (here the Linux one) has what the installer refers to.
    assert (staged / "src" / "tik_manager5" / "cli.py").is_file() and (staged / "bin").is_dir()
    assert (staged / "hub" / "run_hub.py").is_file()


def test_inno_code_blocks_balance():
    code = "\n".join(iss_sections()["Code"])
    code = re.sub(r"'[^']*'", "''", code)  # strings
    words = re.findall(r"\b(begin|end|function|procedure)\b", code, re.IGNORECASE)
    depth = 0
    for word in words:
        word = word.lower()
        if word == "begin":
            depth += 1
        elif word == "end":
            depth -= 1
            assert depth >= 0
    assert depth == 0
    routines = re.findall(r"^(?:function|procedure)\s+(\w+)", code, re.MULTILINE | re.IGNORECASE)
    assert {"NoDcc", "AddToPath", "RemoveFromPath", "CurStepChanged"} <= set(routines)
    assert {"InitializeWizard", "LoadDccs", "NextButtonClick", "ShouldSkipPage"} <= set(routines)


def test_inno_upgrade_clears_code_folders(staged):
    # Inno copies over the old install: a module removed since would stay and be imported.
    entries = iss_sections()["InstallDelete"]
    names = set()
    for line in entries:
        fields = dict(part.split(": ", 1) for part in line.split("; "))
        assert fields["Type"] == "filesandordirs"
        names.add(fields["Name"].strip('"'))
    folders = {p.name for p in staged.iterdir() if p.is_dir()}
    assert {f"{{app}}\\{name}" for name in folders} <= names
    assert "{app}" not in names and not any("defaults.json" in n for n in names)


def test_inno_studio_keeps_a_trailing_backslash():
    # "\\server\studio\" would end in \" on the command line: the CRT reads an escaped quote.
    run = "\n".join(iss_sections()["Run"])
    assert '--studio ""{code:StudioArg}""' in run and "StudioParam}" not in run
    code = "\n".join(iss_sections()["Code"])
    body = code[code.index("function StudioArg") :]
    body = body[: body.index("end;\n\n") + 4]
    assert "Result := StudioParam('')" in body
    assert "while (I > 0) and (Result[I] = '\\') do" in body
    assert "Result := Result + '\\';" in body


def test_workflow_is_valid_yaml():
    yaml = pytest.importorskip("yaml")
    workflows = REPO / ".github" / "workflows"
    for name in ("package.yml", "ci.yml", "release.yml"):
        data = yaml.safe_load((workflows / name).read_text())
        assert data["jobs"], name
    # YAML 1.1 reads the "on" key as True.
    ci = yaml.safe_load((workflows / "ci.yml").read_text())
    assert set(ci[True]) == {"push", "pull_request"}
    assert ci[True]["push"]["branches"] == ["main"]
    package = yaml.safe_load((workflows / "package.yml").read_text())
    # Builds on every pull request and when release.yml calls it; never releases by itself.
    assert set(package[True]) == {"pull_request", "workflow_call"}
    assert set(package["jobs"]) == {"windows", "macos", "linux", "collect"}
    release = yaml.safe_load((workflows / "release.yml").read_text())
    assert set(release[True]) == {"workflow_dispatch"}  # manual only, as Tik Manager 4
    assert release["jobs"]["package"]["uses"] == "./.github/workflows/package.yml"
    assert release["jobs"]["draft"]["if"] == "inputs.mode == 'draft release'"


def test_what_signpath_foundation_asks_of_the_pages_and_the_installer():
    """signpath.org/terms: the policy on the home and release pages, one product version,
    and no system change without saying so."""
    for page in ("README.md", "packaging/release-notes-top.md", "docs/code-signing-policy.md"):
        text = " ".join((REPO / page).read_text(encoding="utf-8").split())
        assert "code signing policy" in text.lower(), page
        assert "Free code signing provided by [SignPath.io](https://about.signpath.io)" in text
        assert "certificate by [SignPath Foundation](https://signpath.org)" in text, page
    release = (REPO / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
    assert "packaging/release-notes-top.md" in release and "body_path: notes.md" in release
    iss = ISS.read_text(encoding="utf-8")
    assert "VersionInfoProductVersion={#AppVersionNumeric}" in iss
    assert "VersionInfoProductTextVersion={#AppVersionNumeric}" in iss
    memo = iss.split("function UpdateReadyMemo", 1)[1].split("end;", 1)[0]
    assert "PATH" in memo and "Start menu" in memo and "{app}" in memo


def test_the_engine_never_imports_the_services():
    """The wheel is src/tik_manager5 alone, and nothing in it reaches for relay/ or gateway/."""
    text = (REPO / "pyproject.toml").read_text(encoding="utf-8")
    assert 'packages = ["src/tik_manager5"]' in text
    pattern = re.compile(r"^\s*(from|import)\s+tik_(relay|gateway)\b", re.M)
    offenders = [
        str(path.relative_to(REPO))
        for root in ("src", "bridge")
        for path in (REPO / root).rglob("*.py")
        if pattern.search(path.read_text(encoding="utf-8"))
    ]
    assert offenders == []


def test_every_part_is_lgpl():
    """Decision 0016: the whole repository is LGPL-3.0-or-later, with no proprietary folder
    (SignPath Foundation signs only fully open-source packages)."""
    text = (REPO / "pyproject.toml").read_text(encoding="utf-8")
    assert 'license = "LGPL-3.0-or-later"' in text
    for name in ("COPYING", "COPYING.LESSER"):
        assert (REPO / name).is_file()
    for folder in ("hub", "relay", "gateway", "bridge", "src"):
        assert not (REPO / folder / "LICENSE").exists(), folder
    proprietary = [
        str(path.relative_to(REPO))
        for folder in ("hub", "relay", "gateway", "bridge", "src", "packaging")
        for path in (REPO / folder).rglob("*.py")
        if "proprietary" in path.read_text(encoding="utf-8").lower()
    ]
    assert proprietary == []


def test_make_removes_read_only_smoke_leftovers(tmp_path):
    """Publishes are read-only: an earlier smoke run's publish must not survive the clean-up
    (on Windows ``rmtree`` alone leaves it and the next smoke run fails)."""
    make = load("make")
    folder = tmp_path / "smoke" / "publish"
    folder.mkdir(parents=True)
    published = folder / "scene_v001.ma"
    published.write_text("x")
    published.chmod(0o444)
    folder.chmod(0o555)
    make.remove_tree(tmp_path / "smoke")
    assert not (tmp_path / "smoke").exists()
    make.remove_tree(tmp_path / "missing")  # nothing to remove is fine
