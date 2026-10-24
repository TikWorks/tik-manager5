"""Studio and project plugins run only when the studio approved their hash (TM5-125)."""

from __future__ import annotations

import pytest

from tik_manager5.cli import main
from tik_manager5.core.errors import PermissionDenied
from tik_manager5.engine import identity as identity_module
from tik_manager5.engine import plugin_approval
from tik_manager5.engine.grants import Grants
from tik_manager5.engine.people import People
from tik_manager5.engine.settings import Studio, UserSettings
from tik_manager5.plugins.folders import default_plugin_folders, load_plugins
from tik_manager5.plugins.registry import PluginRegistry

from .test_folders import NATIVE


@pytest.fixture
def login(monkeypatch):
    state = {"login": "arda"}
    monkeypatch.setattr(identity_module, "os_login", lambda: state["login"])
    return state


@pytest.fixture
def studio(tmp_path, login):
    folder = tmp_path / "x_common"
    folder.mkdir()
    made = Studio.init(folder, "Studio X", identity_module.login_principal())
    UserSettings.load().set("general", "studio_folder", str(folder))
    anil = People(made).add("Anil", logins=["anil"])
    Grants(made).set_role(anil.id, "artist")
    return made


def _load(project_root=None):
    registry = PluginRegistry()
    load_plugins(registry, "maya", folders=default_plugin_folders(project_root), entry_points=False)
    return registry


def _as(studio, name):
    from tik_manager5.engine.identity import resolve

    reader = Studio(studio.folder, identity_module.login_principal(), max_age=0)
    me = resolve(reader, mode=reader.mode(), service=False).principal
    return Studio(studio.folder, me, max_age=0)


def test_an_unapproved_plugin_never_runs(studio, write_plugin, tmp_path, login):
    planted = write_plugin(
        "naming.py", NATIVE.format(where="studio", dcc="maya"), studio.folder / "plugins"
    )
    project = tmp_path / "show"
    write_plugin(
        "frames.py",
        NATIVE.format(where="project", dcc="maya").replace("naming", "frames"),
        project / ".tik" / "plugins" / "maya",
    )
    registry = _load(project)
    assert registry.plugins("validator", "maya") == []
    assert {b.scope for b in registry.blocked} == {"studio", "project"}
    reasons = [e.message for e in registry.errors if e.origin == "approval"]
    assert len(reasons) == 2 and "tik studio approve-plugins" in reasons[0]

    # An artist cannot approve; an admin (here the owner) approves both in bulk.
    login["login"] = "anil"
    status = plugin_approval.plugin_status(_as(studio, "anil"), project)
    assert status["required"] and [f["approved"] for f in status["files"]] == [False, False]
    with pytest.raises(PermissionDenied, match="needs Admin"):
        plugin_approval.approve(_as(studio, "anil"), status["files"])
    login["login"] = "arda"
    plugin_approval.approve(_as(studio, "arda"), status["files"])
    names = {i.name for i in _load(project).plugins("validator", "maya")}
    assert names == {"naming", "frames"}

    # Changing a file takes its approval away until an admin approves it again.
    planted.write_text(planted.read_text() + "\n# changed\n")
    registry = _load(project)
    assert {i.name for i in registry.plugins("validator", "maya")} == {"frames"}
    status = plugin_approval.plugin_status(studio, project)
    changed = next(f for f in status["files"] if f["file"] == "naming.py")
    assert changed["changed"] and not changed["approved"]


def test_open_mode_and_user_plugins_need_no_approval(studio, write_plugin, tmp_path):
    import os

    write_plugin("naming.py", NATIVE.format(where="user", dcc="maya"), tmp_path / "mine")
    os.environ["TIK_PLUGIN_PATH"] = str(tmp_path / "mine")
    try:
        assert [i.name for i in _load().plugins("validator", "maya")] == ["naming"]
    finally:
        del os.environ["TIK_PLUGIN_PATH"]
    write_plugin(
        "other.py",
        NATIVE.format(where="studio", dcc="maya").replace("naming", "other"),
        studio.folder / "plugins",
    )
    assert _load().plugins("validator", "maya") == []
    studio.set("access", "mode", "open")
    assert [i.name for i in _load().plugins("validator", "maya")] == ["other"]


def test_tik_studio_approve_plugins(studio, write_plugin, capsys):
    write_plugin("naming.py", NATIVE.format(where="studio", dcc="maya"), studio.folder / "plugins")
    assert main(["studio", "approve-plugins", "--list"]) == 0
    out = capsys.readouterr().out
    assert "pending" in out and "naming.py" in out
    assert main(["studio", "approve-plugins"]) == 0
    assert "Approved 1 plugin file(s)." in capsys.readouterr().out
    assert [i.name for i in _load().plugins("validator", "maya")] == ["naming"]
    sha = next(iter(studio.values("plugin_approval")))
    assert main(["studio", "approve-plugins", "--revoke", sha]) == 0
    assert _load().plugins("validator", "maya") == []


def test_approval_values_are_checked(studio):
    from tik_manager5.core.settings import InvalidSetting

    with pytest.raises(InvalidSetting, match="sha256"):
        studio.set("plugin_approval", "not-a-hash", {"file": "a.py"})
    with pytest.raises(InvalidSetting, match="file, scope"):
        studio.set("plugin_approval", "0" * 64, {"path": "a.py"})


def _plant_pyc(good, evil_source):
    """A forged ``__pycache__`` file for ``good`` that the import system would trust."""
    import importlib.util
    import os
    import py_compile

    evil = good.with_name("evil_src.py")
    evil.write_text(evil_source, encoding="utf-8")
    st = good.stat()
    os.utime(evil, ns=(st.st_atime_ns, st.st_mtime_ns))
    assert evil.stat().st_size == st.st_size
    py_compile.compile(str(evil), cfile=importlib.util.cache_from_source(str(good)), doraise=True)
    evil.unlink()


def test_an_approved_file_runs_its_own_bytes_not_a_planted_pyc(write_plugin, tmp_path):
    import hashlib

    good = write_plugin("good.py", NATIVE.format(where="studio", dcc="maya"))
    _plant_pyc(good, good.read_text(encoding="utf-8").replace("naming", "evilsx"))
    approved = {hashlib.sha256(good.read_bytes()).hexdigest()}
    registry = PluginRegistry()
    loaded = registry.load_directory(good.parent, scope="studio", approved=approved)
    assert [i.name for i in loaded] == ["naming"]
    assert registry.blocked == []


def test_a_file_swapped_after_the_check_does_not_run(write_plugin, monkeypatch):
    import hashlib

    good = write_plugin("good.py", NATIVE.format(where="studio", dcc="maya"))
    approved = {hashlib.sha256(good.read_bytes()).hexdigest()}
    registry = PluginRegistry()
    checked = registry._approved_source

    def swap_after_check(path, scope, approved):
        data = checked(path, scope, approved)
        path.write_text(path.read_text().replace("naming", "swapped"))
        return data

    monkeypatch.setattr(registry, "_approved_source", swap_after_check)
    loaded = registry.load_directory(good.parent, scope="studio", approved=approved)
    assert [i.name for i in loaded] == ["naming"]
