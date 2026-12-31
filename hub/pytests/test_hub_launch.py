"""Launching DCCs from the hub with launch profiles (TM5-174): the menu, the environment the
DCC starts with, and a launched DCC attaching to the hub on its own."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import SAMPLE, _env
from tik_manager5_hub.views.launch_profile import (
    args_text,
    env_text,
    parse_args,
    parse_env,
    parse_paths,
    paths_text,
    profile_summary,
)


class FakeProcess:
    def __init__(self):
        self.code = None

    def poll(self):
        return self.code


@pytest.fixture
def opened(window, project, tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path / "run"))
    (tmp_path / "run").mkdir()
    window.open_project(str(project[0]))
    window.settle()
    exes = {}
    for version in ("2025", "2026"):
        exe = tmp_path / f"maya{version}" / "bin" / "maya"
        exe.parent.mkdir(parents=True)
        exe.write_text("")
        exes[f"maya@{version}"] = str(exe)
    window.settings.dcc_executables = exes
    started = []

    def popen(args, env=None, cwd=None):
        started.append({"args": args, "env": env, "cwd": cwd})
        return FakeProcess()

    window.popen = popen
    window.started = started
    return window, project[1]


def _profile(window, key, value, scope="project"):
    window.api.raw(
        "settings.set",
        handle=window.api.handle,
        scope=scope,
        section="launch",
        key=key,
        value=value,
    )


def _texts(menu):
    return [a.text() for a in menu.actions() if a.text()]


def test_launch_a_profile_for_the_selected_task(opened):
    window, info = opened
    _profile(
        window,
        "maya_2026",
        {
            "dcc": "maya",
            "version": "2026",
            "env": {"TOOLS": "${TIK_PROJECT_ROOT}/tools"},
            "paths": {"PYTHONPATH": ["/pipe/python"]},
            "args": ["-noAutoloadPlugins"],
            "label": "Maya 2026 (pipeline)",
        },
    )
    window.reveal(info["anim_category_id"])
    window.settle()
    target = window.launch_target()
    assert target["id"] == info["anim_task_id"]  # the category's task
    assert window.launch_button.isEnabled()
    menu = window.build_launch_menu()
    texts = _texts(menu)
    assert texts[0].startswith("Launch for ")
    assert "Maya 2026 (pipeline)" in texts  # its label names the version already
    assert texts[-1] == "Launch Profiles..."
    entry = next(a for a in menu.actions() if a.text().startswith("Maya 2026"))
    entry.trigger()
    assert len(window.started) == 1
    started = window.started[0]
    assert started["args"] == [window.settings.dcc_executables["maya@2026"], "-noAutoloadPlugins"]
    env = started["env"]
    root = window.api.project_root
    assert env["TIK_PROJECT_ROOT"] == root and env["TOOLS"] == f"{root}/tools"
    assert env["TIK_TASK_ID"] == info["anim_task_id"]
    assert env["TIK_LAUNCH_PROFILE"] == "maya_2026"
    assert env["PYTHONPATH"].split(os.pathsep)[0] == "/pipe/python"
    assert os.path.basename(os.path.dirname(env["TIK_HUB_RUNTIME_DIR"])) == "launch"
    assert "Starting Maya" in window.status_text.text()

    # The metadata's pin wins over the profile, as in the scene checks.
    window.api.call(
        "metadata.set", record_id=info["anim_task_id"], key="dcc_versions", value={"maya": "2025"}
    )
    assert window.launch(info["anim_task_id"], dcc="maya")
    assert window.started[-1]["env"]["TIK_LAUNCH_PROFILE"] == "maya_2026"  # its first
    assert window.started[-1]["args"][0] == window.settings.dcc_executables["maya@2025"]
    # A version nothing here has says so.
    window.api.call(
        "metadata.set", record_id=info["anim_task_id"], key="dcc_versions", value={"maya": "2030"}
    )
    assert window.launch(info["anim_task_id"], dcc="maya") is None
    assert "Maya 2030 is not installed here" in window.status_text.text()


def test_a_task_menu_and_dccs_without_a_profile(opened):
    window, info = opened
    node = next(n for n in window.nodes if n["id"] == info["anim_task_id"])
    menu = window.tree_panel.build_menu(node)
    launch = next(a.menu() for a in menu.actions() if a.text() == "Launch")
    texts = _texts(launch)
    assert "Maya" in texts  # installed, no profile: launched as it is
    next(a for a in launch.actions() if a.text() == "Maya").trigger()
    started = window.started[-1]
    assert started["args"] == [window.settings.dcc_executables["maya@2026"]]  # the newest
    assert "TIK_LAUNCH_PROFILE" not in started["env"]
    assert started["env"]["TIK_TASK_ID"] == info["anim_task_id"]


def test_the_launch_menus_scan_for_dccs_once_per_setting(opened, monkeypatch):
    from tik_manager5_hub import dccs, launching

    # Only the DCCs set in Settings: never this machine's own installs (a Nuke here).
    monkeypatch.setattr(dccs.DccResolver, "installed", lambda self, dcc: [])
    monkeypatch.setattr(dccs.DccResolver, "_on_path", lambda self, name: None)
    window, info = opened
    window.settle()
    # Only the DCCs the test sets: a Nuke really installed here would stay in the menu.
    monkeypatch.setattr(dccs.DccResolver, "installed", lambda self, dcc: [])
    monkeypatch.setattr(dccs.DccResolver, "_on_path", lambda self, name: None)
    for dcc in launching.KNOWN_DCCS:
        monkeypatch.delenv(f"TIK_{dcc.upper()}_EXE", raising=False)
    window._installed_dccs = None
    scans = []
    real = launching._scan_installed
    monkeypatch.setattr(launching, "_scan_installed", lambda c: scans.append(c) or real(c))
    node = next(n for n in window.nodes if n["id"] == info["anim_task_id"])
    for _ in range(3):
        menu = window.tree_panel.build_menu(node)
        launch = next(a.menu() for a in menu.actions() if a.text() == "Launch")
        assert "Maya" in _texts(launch)
    assert len(scans) <= 1  # once, or none when the warm-up already saw these paths
    # Another DCC set in Settings shows on the next menu, Maya too.
    nuke = os.path.join(os.path.dirname(window.settings.dcc_executables["maya@2026"]), "Nuke")
    with open(nuke, "w") as f:
        f.write("")
    before = len(scans)
    window.settings.dcc_executables = dict(window.settings.dcc_executables, nuke=nuke)
    texts = _texts(window.build_launch_menu(node))
    assert "Maya" in texts and "Nuke" in texts
    assert len(scans) == before + 1
    window.build_launch_menu(node)
    assert len(scans) == before + 1
    # Closing Settings scans again: a DCC gone from the disk leaves the menus.
    os.remove(nuke)
    assert "Nuke" in _texts(window.build_launch_menu(node))  # the scan is kept meanwhile
    monkeypatch.setattr("tik_manager5_hub.views.settings_dialog.SettingsDialog.exec", lambda d: 0)
    window.open_settings()
    window.settle()
    texts = _texts(window.build_launch_menu(node))
    assert "Maya" in texts and "Nuke" not in texts


def test_open_uses_the_dccs_profile(opened):
    window, info = opened
    _profile(window, "maya", {"dcc": "maya", "version": "2025", "args": ["-proj", "x"]})
    window.reveal(info["anim_category_id"], info["anim_work_id"])
    window.settle()
    window.works_panel.versions.setCurrentRow(0)
    window.settle()
    version = window.works_panel.selected_version()
    window.open_version(version)
    assert window.started, window.status_text.text()
    started = window.started[-1]
    exe = window.settings.dcc_executables["maya@2025"]
    assert started["args"][:3] == [exe, "-proj", "x"]
    assert started["args"][3:] == ["-file", version["abs_path"]]
    assert started["env"]["TIK_LAUNCH_PROFILE"] == "maya"
    assert started["env"]["TIK_TASK_ID"] == info["anim_task_id"]


def test_a_work_of_an_application_tm5_does_not_drive_opens_as_a_file(opened, monkeypatch):
    """TM4's Photoshop works (decision 0020): opened as files, no launch is tried."""
    window, info = opened
    window.reveal(info["anim_category_id"], info["anim_work_id"])
    window.settle()
    window.works_panel.versions.setCurrentRow(0)
    window.settle()
    version = window.works_panel.selected_version()
    work = dict(window.works_panel.selected_work(), dcc="Photoshop")
    monkeypatch.setattr(window.works_panel, "selected_work", lambda: work)
    scene = os.path.splitext(version["abs_path"])[0] + ".psd"
    with open(scene, "w") as f:
        f.write("")
    viewed = []
    monkeypatch.setattr(window, "view_file", viewed.append)
    window.open_version(dict(version, abs_path=scene))
    assert viewed == [scene]
    assert not window.started


def test_a_launched_dcc_attaches_on_its_own_and_lets_go_when_closed(opened, qtbot, monkeypatch):
    window, info = opened
    from tik_manager5_hub import actions, launching

    owners = []
    attached = []
    real_connect = launching.connect_dcc

    def connect_dcc(runtime_dir, **kwargs):
        attached.append(kwargs)
        return real_connect(runtime_dir, **kwargs)

    monkeypatch.setattr(launching, "connect_dcc", connect_dcc)
    monkeypatch.setattr(actions, "set_owner", lambda widget, handle: owners.append(handle))
    monkeypatch.setattr(actions, "clear_owner", lambda widget: owners.append("cleared"))
    window.reveal(info["anim_category_id"])
    window.settle()
    processes = []

    def popen(args, env=None, cwd=None):
        # A stand-in Maya that serves from the folder the hub gave it, as the bridge does.
        process = subprocess.Popen(
            [sys.executable, str(SAMPLE), "maya", env["TIK_HUB_RUNTIME_DIR"]],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
            env={**env, **{"PYTHONPATH": _env()["PYTHONPATH"]}},
        )
        processes.append(process)
        return process

    window.popen = popen
    local = window.api
    assert window.launch(info["anim_task_id"], dcc="maya") is not None
    try:
        try:
            qtbot.waitUntil(lambda: bool(window.api.dcc), timeout=30000)
        except Exception:
            # Say where it stopped: the stand-in exited, never served, or the attach failed.
            folder = Path(processes[0].args[-1])
            raise AssertionError(
                f"not attached: stand-in exit code {[p.poll() for p in processes]}, "
                f"runtime folder {folder} holds "
                f"{sorted(os.listdir(folder)) if folder.is_dir() else 'nothing (missing)'}, "
                f"status {window.status_text.text()!r}"
            ) from None
        window.settle()
        assert window.api is not local and window.api.remote
        # Scene calls wait as long as on a hub opened from the DCC, not a short handshake limit.
        assert attached and attached[0].get("timeout", 120.0) >= 120.0
        assert window.dcc_bar.isVisibleTo(window)
        assert "Maya" in window.windowTitle()
        # Owned by the launched DCC's window, like a hub opened from the DCC's menu.
        assert owners == [4242]  # the stand-in Maya's main window
        qtbot.waitUntil(lambda: window.api.is_open, timeout=10000)
        window.settle()
        assert window.save_new_work_button.isVisibleTo(window)
        assert window.current_node["id"] == info["anim_category_id"]  # where it was
        # A second DCC while attached runs on its own: no folder to attach through.
        window.popen = lambda args, env=None, cwd=None: window.started.append(env) or FakeProcess()
        window.launch(info["anim_task_id"], dcc="maya")
        assert "TIK_HUB_RUNTIME_DIR" not in window.started[-1]
    finally:
        processes[0].stdin.close()
        processes[0].wait(timeout=20)
    qtbot.waitUntil(lambda: window.api is local, timeout=15000)
    window.settle()
    qtbot.waitUntil(lambda: window.api.is_open, timeout=10000)
    assert not window.dcc_bar.isVisibleTo(window)
    assert not window.api.remote and "Maya" not in window.windowTitle()
    assert owners[-1] == "cleared"


def test_on_exit_the_hub_closes_the_project_it_works_through():
    """After adopting a DCC it launched, the hub works through the DCC's sidecar: on exit
    that project closes, not only the one of the API the hub started with."""
    from tik_manager5_hub.app import close_on_exit

    closed = []

    class Api:
        def __init__(self, name):
            self.name = name

        def close_project(self):
            closed.append(self.name)

    class Window:
        def __init__(self, api):
            self.api = api
            self.background = type("Background", (), {"shutdown": lambda _self: None})()

    local, dcc = Api("local"), Api("dcc")
    close_on_exit(Window(dcc), local)
    assert closed == ["dcc", "local"]
    closed.clear()
    close_on_exit(Window(local), local)  # never adopted, or the DCC let go
    assert closed == ["local"]


def test_profile_text_round_trips():
    assert parse_env("A=1\n\n# note\nB = two words ") == {"A": "1", "B": "two words"}
    assert env_text({"A": "1"}) == "A=1"
    assert parse_paths("PYTHONPATH=/a\nPYTHONPATH=/b\nX=") == {"PYTHONPATH": ["/a", "/b"]}
    assert paths_text({"P": ["/a", "/b"]}) == "P=/a\nP=/b"
    assert parse_args('-proj "my folder"') == ["-proj", "my folder"]
    assert parse_args(args_text(["-a", "b c"])) == ["-a", "b c"]
    if sys.platform == "win32":  # a backslash is a folder separator there, not an escape
        script = r"C:\My Tools\boot.mel"
        assert parse_args(f'-script "{script}"') == ["-script", script]
        assert parse_args(args_text(["-script", script])) == ["-script", script]
    with pytest.raises(ValueError):
        parse_env("no equals sign")
    assert profile_summary({"env": {"A": "1"}, "args": ["-a", "-b"]}) == "1 variable, 2 arguments"
    assert profile_summary({}) == "Environment..."


@pytest.mark.parametrize("platform", ["win32", "linux"])
def test_arguments_with_quotes_round_trip(platform, monkeypatch):
    monkeypatch.setattr(sys, "platform", platform)
    for args in (
        ["-c", "print('x')"],
        ["-c", "it's"],
        ["-command", 'python("import tik")'],
        ["a\"b'c", ""],
        ["#x", "a#b"],
        ["-script", r"C:\My Tools\boot.mel"],
    ):
        assert parse_args(args_text(args)) == args


@pytest.mark.parametrize("platform", ["win32", "linux"])
def test_a_typed_hash_is_an_argument_not_a_comment(platform, monkeypatch):
    """An unquoted ``#`` dropped itself and every argument after it."""
    monkeypatch.setattr(sys, "platform", platform)
    assert parse_args("-color #ff0000 -noAutoloadPlugins") == [
        "-color",
        "#ff0000",
        "-noAutoloadPlugins",
    ]
    assert parse_args("-file shot#10.ma -batch") == ["-file", "shot#10.ma", "-batch"]


def test_the_launch_profiles_settings_page(qtbot, opened):
    from tik_manager5_hub.views.settings_dialog import SettingsDialog

    window, _info = opened
    dialog = SettingsDialog(window.api, window.settings, parent=window, page="project/launch")
    qtbot.addWidget(dialog)
    page = dialog.pages["project/launch"]
    page.new_name.setText("houdini_20")
    page._add()
    row = page._row_of("houdini_20")
    assert page.table.cellWidget(row, 1).currentData() == "houdini"
    page.table.cellWidget(row, 2).setText(">=20.5,<21")
    page._edited("houdini_20")
    editor = page.edit_profile("houdini_20", exec_dialog=False)
    qtbot.addWidget(editor)
    editor.env.setPlainText("HOUDINI_NO_SPLASH=1")
    editor.paths.setPlainText("HOUDINI_PATH=/pipe/houdini")
    editor.args.setText("-n")
    page.profile_edited("houdini_20", editor.value())
    assert page.table.cellWidget(row, 3).text() == "1 variable, 1 path, 1 argument"
    page.table.cellWidget(row, 2).setText("latest")
    page._edited("houdini_20")
    assert "not a version" in page.problem.text()
    page.table.cellWidget(row, 2).setText(">=20.5,<21")
    page._edited("houdini_20")
    assert dialog.apply()
    resolved = window.api.raw("settings.get", handle=window.api.handle)
    item = next(i for i in resolved["items"] if i["section"] == "launch")
    assert item["key"] == "houdini_20" and item["source"] == "project"
    assert item["value"] == {
        "dcc": "houdini",
        "version": ">=20.5,<21",
        "env": {"HOUDINI_NO_SPLASH": "1"},
        "paths": {"HOUDINI_PATH": ["/pipe/houdini"]},
        "args": ["-n"],
    }
    assert [p.name for p in window.launch_profiles()] == ["houdini_20"]
