"""packaging/: the version stamp, staging, the Linux tarball, the smoke test and the Inno
Setup script (its structure; it compiles only on Windows, in .github/workflows/package.yml)."""

from __future__ import annotations

import importlib.util
import json
import re
import shutil
import subprocess
import sys
import tarfile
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


@pytest.mark.parametrize(
    ("version", "semver", "numeric"),
    [
        ("5.0.0.dev0", "5.0.0-dev0", "5.0.0.0"),
        ("5.1.2", "5.1.2", "5.1.2.0"),
        ("5.1.0rc3", "5.1.0-rc3", "5.1.0.3"),
    ],
)
def test_version_formats(version, semver, numeric):
    assert build.version_as("pep440", version) == version
    assert build.version_as("semver", version) == semver
    assert build.version_as("numeric", version) == numeric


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
        "licenses/hub-LICENSE",
        "VERSION",
    ):
        assert (staged / rel).exists(), rel
    assert (staged / "VERSION").read_text().strip() == tik_manager5.__version__
    # The proprietary services are never part of the LGPL distribution (decision 0001).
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
        "licenses/relay-LICENSE",
        "licenses/gateway-LICENSE",
        "VERSION",
    ):
        assert (server / rel).exists(), rel
    # The artist's install stays out of it: no hub, bridge or Qt.
    for folder in ("hub", "bridge", "wheels"):
        assert not (server / folder).exists(), folder
    assert "proprietary" in (server / "licenses" / "relay-LICENSE").read_text()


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


def test_linux_tarball(staged, tmp_path):
    path = build.linux_tarball(staged, tmp_path)
    name = f"tik-manager5-{tik_manager5.__version__}-linux-x64"
    assert path.name == f"{name}.tar.gz"
    with tarfile.open(path) as tar:
        names = tar.getnames()
        member = tar.getmember(f"{name}/install.sh")
    assert f"{name}/bin/tik" in names and f"{name}/src/tik_manager5/cli.py" in names
    assert member.mode & 0o111 and member.uid == 0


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


@pytest.mark.skipif(shutil.which("sh") is None, reason="no POSIX sh here")
def test_install_sh_is_posix_sh():
    script = PACKAGING / "linux" / "install.sh"
    result = subprocess.run(["sh", "-n", str(script)], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    for path in (PACKAGING / "macos").glob("*.sh"):
        assert subprocess.run(["sh", "-n", str(path)]).returncode == 0
    command = PACKAGING / "macos" / "Install into DCCs.command"
    assert subprocess.run(["sh", "-n", str(command)]).returncode == 0


# Inno Setup ---------------------------------------------------------------------------

ISS = PACKAGING / "windows" / "TikManager5.iss"
SECTIONS = {
    "Setup",
    "Languages",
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
    for section in ("Languages", "Files", "Icons", "Run", "UninstallRun", "UninstallDelete"):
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
    # The DCC page lists what `tik dcc list --tsv` finds and installs the ticked ones; a
    # silent install takes every DCC found, /DCCS="maya,houdini" or /NODCC.
    assert "-E -s -m tik_manager5.cli " in text
    assert "RunTik('dcc list --tsv --output " in text
    assert "RunTik('dcc install' + Add)" in text
    assert "RunTik('dcc install --uninstall' + Remove)" in text
    assert "RunTik('dcc install --all')" in text
    assert "-m tik_manager5.cli dcc install --all --uninstall" in text
    assert "CreateInputOptionPage(wpInfoAfter," in text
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
    assert {
        "NoDcc",
        "AddToPath",
        "RemoveFromPath",
        "CurStepChanged",
        "InitializeWizard",
        "FindDccs",
        "ApplyDccs",
        "ShouldSkipPage",
        "NextButtonClick",
    } <= set(routines)


def test_workflow_is_valid_yaml():
    yaml = pytest.importorskip("yaml")
    for name in ("package.yml", "ci.yml"):
        data = yaml.safe_load((REPO / ".github" / "workflows" / name).read_text())
        assert data["jobs"], name
    package = yaml.safe_load((REPO / ".github" / "workflows" / "package.yml").read_text())
    triggers = package[True]  # YAML 1.1 reads the "on" key as True
    assert {"workflow_dispatch", "pull_request", "push"} <= set(triggers)
    assert set(package["jobs"]) == {"windows", "macos", "linux", "release"}


def test_the_lgpl_engine_never_imports_the_proprietary_services():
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
    for folder in ("relay", "gateway"):
        assert "proprietary" in (REPO / folder / "LICENSE").read_text(encoding="utf-8")
