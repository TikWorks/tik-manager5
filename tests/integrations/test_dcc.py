"""``tik dcc``: detection and installation against fake install trees and home folders for
Windows, macOS and Linux layouts."""

from __future__ import annotations

import argparse
import ast
import json
import os
from pathlib import Path

import pytest

from tik_manager5.commands import dcc as dcc_command
from tik_manager5.integrations import Host, detect
from tik_manager5.integrations.install import (
    _existing_houdini_versions,
    find_bridge,
    install,
    is_installed,
    targets,
    uninstall,
)

BRIDGE = Path(__file__).resolve().parents[2] / "bridge"


def touch(path: Path, text: str = "") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


# Fake computers ---------------------------------------------------------------


def windows_host(tmp_path: Path, registry: dict[str, list[Path]] | None = None) -> Host:
    pf = tmp_path / "C" / "Program Files"
    touch(pf / "Autodesk/Maya2025/bin/maya.exe")
    touch(pf / "Autodesk/Maya2025/bin/python311.dll")
    touch(pf / "Autodesk/Maya2024/bin/maya.exe")  # no dll: Python from the release table
    touch(pf / "Side Effects Software/Houdini 20.5.332/bin/houdini.exe")
    touch(pf / "Side Effects Software/Houdini 20.5.332/bin/houdinifx.exe")
    touch(pf / "Side Effects Software/Houdini 20.5.332/bin/python311.dll")
    touch(pf / "Nuke15.1v3/Nuke15.1.exe")
    touch(pf / "Nuke15.1v3/python310.dll")
    touch(pf / "Blender Foundation/Blender 4.2/blender.exe")
    touch(pf / "Blender Foundation/Blender 4.2/4.2/python/bin/python311.dll")
    home = tmp_path / "Users" / "artist"
    home.mkdir(parents=True)
    reg = registry or {}
    return Host(
        system="windows",
        home=home,
        env={"APPDATA": str(home / "AppData" / "Roaming")},
        program_files=(pf,),
        documents=home / "OneDrive" / "Documents",
        path_dirs=(pf / "Blender Foundation/Blender 4.2",),  # the same Blender again
        registry=lambda dcc: reg.get(dcc, []),
    )


def test_program_files_on_a_second_drive(tmp_path):
    """Gaffer unzipped to D:\\Program Files, with no registry entry, is found."""
    from tik_manager5.integrations.detect import drive_program_files

    c, d, e = tmp_path / "C", tmp_path / "D", tmp_path / "E"
    (c / "Program Files").mkdir(parents=True)
    gaffer = d / "Program Files" / "gaffer-1.5.15.0-windows"
    touch(gaffer / "bin" / "gaffer.cmd")
    touch(gaffer / "bin" / "python310.dll")
    e.mkdir()  # a drive with no Program Files
    folders = drive_program_files([c, d, e])
    assert folders == [c / "Program Files", d / "Program Files"]

    host = Host(system="windows", home=tmp_path / "home", program_files=tuple(folders))
    (found,) = detect(host, ["gaffer"])
    assert (found.version, found.python, found.source) == ("1.5.15.0", "3.10", "install folder")


def macos_host(tmp_path: Path) -> Host:
    root = tmp_path / "mac"
    apps = root / "Applications"
    touch(apps / "Autodesk/maya2025/Maya.app/Contents/bin/maya")
    (apps / "Autodesk/maya2025/Maya.app/Contents/Frameworks/Python.framework/Versions/3.11").mkdir(
        parents=True
    )
    hou = apps / "Houdini/Houdini20.5.332"
    touch(hou / "Frameworks/Houdini.framework/Versions/Current/Resources/bin/houdini")
    (hou / "Frameworks/Python.framework/Versions/3.11").mkdir(parents=True)
    touch(apps / "Nuke15.1v3/Nuke15.1v3.app/Contents/MacOS/Nuke15.1v3")
    touch(apps / "Nuke15.1v3/Nuke15.1v3.app/Contents/MacOS/NukeCrashReporter")
    touch(apps / "Blender.app/Contents/MacOS/Blender")
    (apps / "Blender.app/Contents/Resources/4.2/python/lib/python3.11").mkdir(parents=True)
    home = tmp_path / "Users" / "artist"
    home.mkdir(parents=True)
    return Host(system="macos", home=home, env={}, root=root)


def linux_host(tmp_path: Path) -> Host:
    root = tmp_path / "linux"
    touch(root / "usr/autodesk/maya2025/bin/maya")
    touch(root / "usr/autodesk/maya2025/lib/libpython3.11.so.1.0")
    touch(root / "opt/hfs20.5.332/bin/houdini")
    touch(root / "opt/hfs20.5.332/bin/houdinifx")
    (root / "opt/hfs20.5.332/python/lib/python3.11").mkdir(parents=True)
    touch(root / "usr/local/Nuke16.0v2/Nuke16.0")
    (root / "usr/local/Nuke16.0v2/lib/python3.11").mkdir(parents=True)
    blender = touch(root / "opt/blender-4.2.3-linux-x64/blender")
    (root / "opt/blender-4.2.3-linux-x64/4.2/python/lib/python3.11").mkdir(parents=True)
    bin_dir = root / "usr/local/bin"
    bin_dir.mkdir(parents=True)
    try:
        os.symlink(blender, bin_dir / "blender")  # the same Blender through PATH
    except OSError:  # Windows without the symlink privilege
        pass
    home = tmp_path / "home" / "artist"
    home.mkdir(parents=True)
    return Host(system="linux", home=home, env={}, root=root, path_dirs=(bin_dir,))


HOSTS = {"windows": windows_host, "macos": macos_host, "linux": linux_host}


def summary(host: Host) -> list[tuple[str, str, str | None, str]]:
    return [(i.dcc, i.version, i.python, i.python_from) for i in detect(host)]


# Detection ------------------------------------------------------------------------


def test_detect_windows(tmp_path):
    host = windows_host(tmp_path)
    assert summary(host) == [
        ("maya", "2025", "3.11", "files"),
        ("maya", "2024", "3.10", "release"),
        ("houdini", "20.5.332", "3.11", "files"),
        ("nuke", "15.1v3", "3.10", "files"),
        ("blender", "4.2", "3.11", "files"),
    ]
    found = detect(host)
    # Python 3.9 and newer run the engine in process (TM5-156): Maya 2024 and Nuke 15 too.
    assert [i.supported for i in found] == [True, True, True, True, True]
    assert found[0].label == "Maya 2025"
    assert found[2].pref_version == "20.5"
    assert all(i.source == "install folder" for i in found)


def test_detect_windows_registry_and_environment(tmp_path):
    elsewhere = tmp_path / "D" / "Apps" / "Maya2026"
    touch(elsewhere / "bin" / "maya.exe")
    custom = touch(tmp_path / "E" / "blender-5.0" / "blender.exe")
    (custom.parent / "5.0" / "python" / "bin").mkdir(parents=True)
    host = windows_host(tmp_path, registry={"maya": [elsewhere, tmp_path / "missing"]})
    host = Host(**{**host.__dict__, "env": {**host.env, "TIK_BLENDER_EXE": str(custom)}})
    found = {(i.dcc, i.version): i for i in detect(host)}
    assert found[("maya", "2026")].source == "registry"
    assert found[("maya", "2026")].python == "3.11"  # from the release table
    assert found[("blender", "5.0")].source == "environment"
    assert [i.version for i in detect(host, ["blender"])] == ["5.0", "4.2"]


class FakeWinreg:
    """Just enough of ``winreg`` for the Uninstall walk; counts each key opened."""

    HKEY_LOCAL_MACHINE = "HKLM"
    HKEY_CURRENT_USER = "HKCU"

    def __init__(self, keys: dict[tuple[str, str], dict[str, str]]):
        self.keys = keys  # (hive, path) -> values; subkeys are found by path prefix
        self.opened: list[tuple[str, str]] = []

    def OpenKey(self, root, path):
        import contextlib

        self.opened.append((root, path))
        known = {p for hive, p in self.keys if hive == root}
        if path not in known and not any(p.startswith(path + "\\") for p in known):
            raise OSError(path)
        return contextlib.nullcontext((root, path))

    def EnumKey(self, key, index):
        root, path = key
        subs = sorted(
            {
                p[len(path) + 1 :].split("\\")[0]
                for h, p in self.keys
                if h == root and p.startswith(path + "\\")
            }
        )
        if index >= len(subs):
            raise OSError(index)
        return subs[index]

    def QueryValueEx(self, key, name):
        values = self.keys.get(key, {})
        if name not in values:
            raise OSError(name)
        return values[name], 1


def test_detect_reads_the_uninstall_tree_once(tmp_path, monkeypatch):
    """The Uninstall entries are walked once per ``detect``, not once per DCC, and each
    DCC still finds its own InstallLocation (HKLM before HKCU)."""
    import importlib
    import sys

    detect_module = importlib.import_module("tik_manager5.integrations.detect")

    blender = tmp_path / "D" / "Blender 4.3"
    touch(blender / "blender.exe")
    (blender / "4.3" / "python" / "bin").mkdir(parents=True)
    gaffer = tmp_path / "D" / "gaffer-1.5"
    base = detect_module._UNINSTALL_KEY
    fake = FakeWinreg(
        {
            ("HKLM", rf"{base}\a"): {"DisplayName": "Blender 4.3", "InstallLocation": str(blender)},
            ("HKLM", rf"{base}\b"): {"DisplayName": "Some Other App"},
            ("HKCU", rf"{base}\c"): {"DisplayName": "Gaffer 1.5", "InstallLocation": str(gaffer)},
        }
    )
    monkeypatch.setitem(sys.modules, "winreg", fake)
    per_dcc = {d: detect_module._windows_registry(d) for d in detect_module.DCCS}
    assert per_dcc["blender"] == [blender]
    assert per_dcc["gaffer"] == [gaffer]
    assert not any(per_dcc[d] for d in detect_module.DCCS if d not in ("blender", "gaffer"))

    fake.opened.clear()
    host = Host(system="windows", home=tmp_path, registry=detect_module._windows_registry)
    found = {(i.dcc, i.version): i for i in detect(host)}
    assert found[("blender", "4.3")].source == "registry"
    assert fake.opened.count(("HKLM", base)) == 1
    assert fake.opened.count(("HKCU", base)) == 1


STORE_PACKAGE = "BlenderFoundation.Blender_5.3.1.0_x64__ppwjx1n5r4v9t"


def store_blender(tmp_path: Path) -> tuple[Path, Path]:
    """Blender from the Microsoft Store: the package folder and its launcher alias."""
    package = tmp_path / "C/Program Files/WindowsApps" / STORE_PACKAGE
    touch(package / "Blender/blender.exe")
    touch(package / "Blender/5.3/python/bin/python313.dll")
    alias = tmp_path / "Local/Microsoft/WindowsApps/BlenderFoundation.Blender_ppwjx1n5r4v9t"
    return package, touch(alias / "blender-launcher.exe")


def test_blender_from_the_microsoft_store(tmp_path):
    """Found through its package, started through its alias (Windows refuses to run the
    blender.exe inside the package), and installed into the version it really is."""
    package, alias = store_blender(tmp_path)
    host = windows_host(tmp_path)
    host = Host(**{**host.__dict__, "store": lambda dcc: [(alias, package / "Blender")]})
    found = detect(host, ["blender"])
    assert [(item.version, item.python, item.source) for item in found] == [
        ("5.3", "3.13", "Microsoft Store"),
        ("4.2", "3.11", "install folder"),
    ]
    assert found[0].executable == alias
    assert found[0].install_dir == package / "Blender"
    actions = install(host, ["blender"], found, BRIDGE, "")
    assert [(action.label, action.status) for action in actions] == [
        ("Blender 4.2", "installed"),
        ("Blender 5.3", "installed"),
    ]
    assert is_installed(host, found[0])
    # Made by the install, not by Blender: Windows hides a folder a Store app makes in
    # AppData from every other program, so the hub would never find Blender's sidecar.
    assert (host.home / "AppData/Local/Tik/run").is_dir()


def test_store_packages_are_read_from_the_registry(tmp_path, monkeypatch):
    import importlib
    import sys

    detect_module = importlib.import_module("tik_manager5.integrations.detect")
    package, alias = store_blender(tmp_path)
    base = detect_module._PACKAGES_KEY
    fake = FakeWinreg(
        {
            ("HKCU", rf"{base}\{STORE_PACKAGE}"): {"PackageRootFolder": str(package)},
            ("HKCU", rf"{base}\Other.App_1.0_x64__abc"): {"PackageRootFolder": str(tmp_path)},
        }
    )
    monkeypatch.setitem(sys.modules, "winreg", fake)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "Local"))
    assert detect_module._windows_store("blender") == [(alias, package / "Blender")]
    assert detect_module._windows_store("maya") == []


def test_detect_macos(tmp_path):
    host = macos_host(tmp_path)
    assert summary(host) == [
        ("maya", "2025", "3.11", "files"),
        ("houdini", "20.5.332", "3.11", "files"),
        ("nuke", "15.1v3", "3.10", "release"),
        ("blender", "4.2", "3.11", "files"),
    ]


def test_detect_linux(tmp_path):
    host = linux_host(tmp_path)
    assert summary(host) == [
        ("maya", "2025", "3.11", "files"),
        ("houdini", "20.5.332", "3.11", "files"),
        ("nuke", "16.0v2", "3.11", "files"),
        ("blender", "4.2", "3.11", "files"),
    ]
    blender = detect(host, ["blender"])
    assert len(blender) == 1 and blender[0].source == "install folder"


def test_detect_nothing(tmp_path):
    host = Host(system="linux", home=tmp_path, root=tmp_path / "empty")
    assert detect(host) == []
    with pytest.raises(ValueError):
        detect(host, ["modo"])


# Installing -------------------------------------------------------------------------


def expected_files(system: str, host: Host) -> dict[str, list[Path]]:
    home = host.home
    if system == "windows":
        docs = host.documents
        blender = home / "AppData/Roaming/Blender Foundation/Blender/4.2/scripts"
        return {
            "maya": [docs / "maya/modules/tik_bridge.mod"],
            "houdini": [docs / "houdini20.5/packages/tik_bridge.json"],
            "nuke": [home / ".nuke/init.py", home / ".nuke/menu.py"],
            "blender": [
                blender / "addons/tik_manager5_menu.py",
                blender / "startup/tik_manager5_enable.py",
            ],
        }
    if system == "macos":
        prefs = home / "Library/Preferences"
        blender = home / "Library/Application Support/Blender/4.2/scripts"
        return {
            "maya": [prefs / "Autodesk/maya/modules/tik_bridge.mod"],
            "houdini": [prefs / "houdini/20.5/packages/tik_bridge.json"],
            "nuke": [home / ".nuke/init.py", home / ".nuke/menu.py"],
            "blender": [
                blender / "addons/tik_manager5_menu.py",
                blender / "startup/tik_manager5_enable.py",
            ],
        }
    blender = home / ".config/blender/4.2/scripts"
    return {
        "maya": [home / "maya/modules/tik_bridge.mod"],
        "houdini": [home / "houdini20.5/packages/tik_bridge.json"],
        "nuke": [home / ".nuke/init.py", home / ".nuke/menu.py"],
        "blender": [
            blender / "addons/tik_manager5_menu.py",
            blender / "startup/tik_manager5_enable.py",
        ],
    }


@pytest.mark.parametrize("system", sorted(HOSTS))
def test_install_and_uninstall(tmp_path, system):
    host = HOSTS[system](tmp_path)
    found = detect(host)
    engine = str(tmp_path / "engine" / "src")
    nuke_init = touch(host.home / ".nuke/init.py", "import os\n# TM4 [Start]\nx = 1\n# TM4 [End]\n")
    dccs = ["maya", "houdini", "nuke", "blender"]
    assert not any(is_installed(host, i) for i in found)

    actions = install(host, dccs, found, BRIDGE, engine)
    assert [a.status for a in actions] == ["installed"] * 4
    files = expected_files(system, host)
    for dcc, paths in files.items():
        written = [Path(p) for a in actions if a.dcc == dcc for p in a.paths]
        assert written == paths, dcc
        for path in paths:
            assert path.is_file(), path
    assert all(is_installed(host, i) for i in found)

    bridge_posix = str(BRIDGE).replace("\\", "/")
    engine_posix = engine.replace("\\", "/")
    mod = files["maya"][0].read_text()
    assert f"PYTHONPATH+={bridge_posix}" in mod and f"PYTHONPATH+={engine_posix}" in mod
    package = json.loads(files["houdini"][0].read_text())
    assert package["env"][0]["PYTHONPATH"]["value"] == [bridge_posix, engine_posix]
    init_text = nuke_init.read_text()
    assert init_text.startswith("import os\n# TM4 [Start]") and repr(bridge_posix) in init_text
    addon = files["blender"][0].read_text()
    assert f"TIK_PATHS = [{bridge_posix!r}, {engine_posix!r}]" in addon
    ast.parse(files["blender"][1].read_text(), feature_version=(3, 9))

    # Idempotent: a second run writes the same bytes.
    before = {p: p.read_bytes() for paths in files.values() for p in paths}
    install(host, dccs, found, BRIDGE, engine)
    assert {p: p.read_bytes() for p in before} == before
    assert init_text.count("# Tik Manager 5 [Start]") == 1

    actions = uninstall(host, dccs, found, BRIDGE)
    assert [a.status for a in actions] == ["removed"] * 4
    for dcc, paths in files.items():
        for path in paths:
            if dcc == "nuke":
                continue
            assert not path.exists(), path
    assert nuke_init.read_text() == "import os\n# TM4 [Start]\nx = 1\n# TM4 [End]\n"
    assert not (host.home / ".nuke/menu.py").exists()
    assert [a.status for a in uninstall(host, dccs, found, BRIDGE)] == ["not installed"] * 4


def test_targets_include_leftover_versions_and_overrides(tmp_path):
    host = linux_host(tmp_path)
    (host.home / "houdini19.5").mkdir()
    (host.home / ".config/blender/3.6").mkdir(parents=True)
    found = detect(host)
    assert [t.label for t in targets(host, "houdini", found)] == ["Houdini 19.5", "Houdini 20.5"]
    assert [t.label for t in targets(host, "blender", found)] == ["Blender 3.6", "Blender 4.2"]

    pref = tmp_path / "prefs" / "houdini__HVER__"
    host = Host(**{**host.__dict__, "env": {"HOUDINI_USER_PREF_DIR": str(pref)}})
    assert [t.folder for t in targets(host, "houdini", found)] == [
        tmp_path / "prefs/houdini19.5/packages",
        tmp_path / "prefs/houdini20.5/packages",
    ]
    host = Host(**{**host.__dict__, "env": {"MAYA_APP_DIR": str(tmp_path / "mayaprefs")}})
    assert targets(host, "maya", found)[0].folder == tmp_path / "mayaprefs/modules"


def test_leftover_houdini_versions_stat_only_matching_names(tmp_path, monkeypatch):
    home = tmp_path / "home"
    for name in ("houdini20.0", "houdini19.5", "houdini20", "Documents", "projects"):
        (home / name).mkdir(parents=True)
    (home / "houdini21.0").write_text("a file, not a folder")
    try:  # a linked prefs folder counts like a real one
        (home / "houdini20.5").symlink_to(home / "projects", target_is_directory=True)
    except OSError:  # Windows without the symlink privilege (Developer Mode off)
        (home / "houdini20.5").mkdir()
    stat_ed: list[str] = []
    real_is_dir = Path.is_dir

    def counting(self):
        stat_ed.append(self.name)
        return real_is_dir(self)

    monkeypatch.setattr(Path, "is_dir", counting)
    for host in (
        Host(system="linux", home=home),
        Host(system="windows", home=tmp_path / "elsewhere", documents=home),
    ):
        stat_ed.clear()
        assert _existing_houdini_versions(host) == {"20.0", "19.5", "20.5"}
        assert sorted(stat_ed) == ["houdini19.5", "houdini20.0", "houdini20.5", "houdini21.0"]
    assert _existing_houdini_versions(Host(system="linux", home=tmp_path / "x")) == set()


def test_install_skips_versioned_dccs_without_a_version(tmp_path):
    host = Host(system="linux", home=tmp_path / "home", root=tmp_path / "empty")
    actions = install(host, ["houdini", "maya"], [], BRIDGE, "")
    assert [(a.dcc, a.status) for a in actions] == [("houdini", "skipped"), ("maya", "installed")]
    mod = (tmp_path / "home/maya/modules/tik_bridge.mod").read_text()
    assert len(mod.splitlines()) == 2  # no engine path line


def test_find_bridge(tmp_path, monkeypatch):
    assert find_bridge({}) == BRIDGE
    fake = tmp_path / "elsewhere"
    touch(fake / "tik_bridge/maya_setup/__init__.py")
    assert find_bridge({"TIK_BRIDGE_PATH": str(fake)}) == fake.resolve()


# The command ----------------------------------------------------------------------------


def test_cli_list_and_install(tmp_path, capsys):
    host = windows_host(tmp_path)
    assert dcc_command.run_list(argparse.Namespace(json=False), host) == 0
    out = capsys.readouterr().out.splitlines()
    assert out[0].split() == [
        "DCC",
        "Python",
        "Runs",
        "Tik",
        "Integration",
        "Found",
        "in",
        "Executable",
    ]
    assert out[1].startswith("Maya 2025") and "3.11" in out[1] and "yes" in out[1]
    assert "3.10 (typical)" in out[2] and "yes" in out[2]

    args = argparse.Namespace(names=[], all=True, uninstall=False, json=True)
    assert dcc_command.run_install(args, host) == 0
    actions = json.loads(capsys.readouterr().out)["actions"]
    assert {a["dcc"] for a in actions} == {"maya", "houdini", "nuke", "blender"}

    assert dcc_command.run_list(argparse.Namespace(json=True), host) == 0
    listed = json.loads(capsys.readouterr().out)
    assert listed["system"] == "windows"
    assert all(row["integration_installed"] for row in listed["dccs"])

    args = argparse.Namespace(names=[], all=True, uninstall=True, json=False)
    assert dcc_command.run_install(args, host) == 0
    assert "Maya: removed" in capsys.readouterr().out


def test_cli_list_tsv_is_the_installer_dcc_page(tmp_path, capsys):
    """One line per DCC found: name, label with its versions, ticked, installed."""
    host = windows_host(tmp_path)
    tsv = argparse.Namespace(json=False, tsv=True, output=None)
    assert dcc_command.run_list(tsv, host) == 0
    rows = [line.split("\t") for line in capsys.readouterr().out.splitlines()]
    assert [row[0] for row in rows] == ["maya", "houdini", "nuke", "blender"]
    assert all(len(row) == 4 and row[2:] == ["1", "0"] for row in rows)
    assert rows[0][1].startswith("Maya 2025")

    args = argparse.Namespace(names=["maya"], all=False, uninstall=False, json=True)
    assert dcc_command.run_install(args, host) == 0
    capsys.readouterr()
    out = tmp_path / "dccs.tsv"
    tsv.output = str(out)
    assert dcc_command.run_list(tsv, host) == 0
    assert capsys.readouterr().out == ""
    rows = {row[0]: row[2:] for row in (line.split("\t") for line in out.read_text().splitlines())}
    assert rows["maya"] == ["1", "1"] and rows["nuke"] == ["1", "0"]


def test_cli_pick(tmp_path, capsys):
    host = windows_host(tmp_path)

    def args():
        return argparse.Namespace(names=[], all=False, pick=True, uninstall=False, json=True)

    answers = iter(["7", "2, 4"])  # out of range first: asked again
    assert dcc_command.run_install(args(), host, ask=lambda _prompt: next(answers)) == 0
    out = capsys.readouterr().out
    assert "Type numbers from 1 to 4" in out
    actions = json.loads(out[out.index("{") :])["actions"]
    assert {a["dcc"] for a in actions} == {"houdini", "blender"}

    assert dcc_command.run_install(args(), host, ask=lambda _prompt: "none") == 0
    assert "Nothing installed" in capsys.readouterr().out


def test_cli_install_errors(tmp_path):
    host = Host(system="linux", home=tmp_path, root=tmp_path / "empty")
    with pytest.raises(dcc_command.CommandError):
        dcc_command.run_install(
            argparse.Namespace(names=["modo"], all=False, uninstall=False, json=False), host
        )
    with pytest.raises(dcc_command.CommandError):
        dcc_command.run_install(
            argparse.Namespace(names=[], all=False, uninstall=False, json=False), host
        )
    args = argparse.Namespace(names=[], all=True, uninstall=False, json=False)
    assert dcc_command.run_install(args, host) == 0


def test_a_dcc_whose_files_do_not_decode_fails_alone(tmp_path, monkeypatch):
    """A setup module that cannot decode a startup file reports that DCC as failed; the
    other DCCs are still installed and uninstalled."""
    import importlib

    install_module = importlib.import_module("tik_manager5.integrations.install")
    host = linux_host(tmp_path)
    found = detect(host)
    real = install_module._setup_module

    class Broken:
        @staticmethod
        def install(*_args):
            raise UnicodeDecodeError("utf-8", b"\xfc", 0, 1, "invalid start byte")

        uninstall = install

    monkeypatch.setattr(
        install_module,
        "_setup_module",
        lambda bridge, dcc: Broken if dcc == "nuke" else real(bridge, dcc),
    )
    actions = install(host, ["nuke", "blender"], found, BRIDGE, "")
    assert [(a.dcc, a.status) for a in actions] == [("nuke", "failed"), ("blender", "installed")]
    actions = uninstall(host, ["nuke", "blender"], found, BRIDGE)
    assert [(a.dcc, a.status) for a in actions] == [("nuke", "failed"), ("blender", "removed")]


def test_bridge_setup_runs_without_a_dcc(tmp_path):
    """The bridge's own install/uninstall helpers, called as tik dcc install calls them."""
    from tik_bridge import blender_setup, houdini_setup, maya_setup, nuke_setup

    mod = maya_setup.install_module(str(tmp_path / "modules"), "/b", "")
    assert Path(mod).read_text().startswith("+ tik_bridge ")  # what tik dcc uninstall matches

    package = houdini_setup.install_package(str(tmp_path / "packages"), "/b", "/e")
    assert json.loads(Path(package).read_text())["env"][0]["PYTHONPATH"]["value"] == ["/b", "/e"]
    assert Path(package).name == "tik_bridge.json"  # what tik dcc uninstall removes

    nuke = tmp_path / "nuke"
    nuke_setup.install(str(nuke), "/b", "")
    assert len(nuke_setup.uninstall(str(nuke))) == 2
    assert not (nuke / "init.py").exists() and nuke_setup.uninstall(str(nuke)) == []

    addon = blender_setup.install_addon(str(tmp_path / "addons"), "/b", "")
    enabler = blender_setup.install_enabler(str(tmp_path / "startup"))
    assert "TIK_PATHS = ['/b']" in Path(addon).read_text()
    assert "addon_utils.enable('tik_manager5_menu', default_set=True)" in Path(enabler).read_text()
    removed = blender_setup.uninstall(str(tmp_path / "addons"), str(tmp_path / "startup"))
    assert removed == [addon, enabler]


def test_python_37_dccs_are_not_supported():
    """TM5-156: the floor is Python 3.9 (Maya 2023, Houdini 19.5, Nuke 14)."""
    from tik_manager5.integrations.detect import DccInstall

    def install(python):
        return DccInstall("maya", "2022", Path("/x/maya.exe"), Path("/x"), python=python)

    assert install("3.7").supported is False
    assert install("3.9").supported is True
    assert install(None).supported is None


def test_cli_list_names_the_real_python_floor(tmp_path, capsys):
    """An unsupported DCC is told the engine's floor (Python 3.9), not a newer one."""
    pf = tmp_path / "C" / "Program Files"
    touch(pf / "Autodesk/Maya2022/bin/maya.exe")
    touch(pf / "Autodesk/Maya2022/bin/python37.dll")
    home = tmp_path / "Users" / "artist"
    home.mkdir(parents=True)
    host = Host(system="windows", home=home, env={}, program_files=(pf,))
    assert dcc_command.run_list(argparse.Namespace(json=False), host) == 0
    out = capsys.readouterr().out
    assert "no, needs Python 3.9+" in out and "3.11" not in out
