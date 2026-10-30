"""Launch profiles (TM5-174): settings by scope, the environment a DCC starts with, and one
version constraint shared by the launcher and the pre-flight."""

from __future__ import annotations

import os

import pytest

from tik_manager5.core import settings as st
from tik_manager5.engine import launch
from tik_manager5.engine.launch import (
    LaunchProfile,
    check_profile,
    default_profile,
    find_profile,
    launch_environment,
    profiles_from,
    version_constraint,
)

MAYA = {
    "dcc": "Maya",
    "version": ">=2025,<2026",
    "env": {"STUDIO_TOOLS": "${TIK_PROJECT_ROOT}/tools", "LOG": "$HOME/log", "KEEP": "$NOPE"},
    "paths": {"PYTHONPATH": ["/pipe/python", "  "], "MAYA_MODULE_PATH": ["/pipe/modules"]},
    "args": ["-noAutoloadPlugins"],
    "label": " Maya 2025 ",
}


def test_a_profile_is_checked_and_cleaned():
    assert check_profile("maya", MAYA) == {
        "dcc": "maya",
        "version": ">=2025,<2026",
        "env": MAYA["env"],
        "paths": {"PYTHONPATH": ["/pipe/python"], "MAYA_MODULE_PATH": ["/pipe/modules"]},
        "args": ["-noAutoloadPlugins"],
        "label": "Maya 2025",
    }
    assert check_profile("hou", {"dcc": "houdini_fx", "version": ""}) == {"dcc": "houdini"}


@pytest.mark.parametrize(
    "bad",
    [
        "maya",
        {"dcc": "notepad"},
        {"dcc": "maya", "version": "latest"},
        {"dcc": "maya", "env": {"1BAD": "x"}},
        {"dcc": "maya", "env": {"A": 1}},
        {"dcc": "maya", "paths": {"PATH": "/one"}},
        {"dcc": "maya", "args": "-batch"},
        {"dcc": "maya", "colour": "red"},
    ],
)
def test_bad_profiles_say_why(bad):
    with pytest.raises(ValueError):
        check_profile("p", bad)
    with pytest.raises(st.InvalidSetting):
        st.check_value("launch", "p", bad, "project")


def test_launch_profiles_are_project_and_studio_settings():
    section = st.section("launch")
    assert section.definitions and section.scopes == ("project", "studio")
    with pytest.raises(st.InvalidSetting):
        st.check_value("launch", "maya", {"dcc": "maya"}, "user")


def test_profiles_resolve_by_scope(engine, shot, tmp_path, monkeypatch):
    from tik_manager5.engine.settings import Studio, resolve

    from .conftest import ARDA

    (tmp_path / "studio").mkdir()
    studio = Studio.init(tmp_path / "studio", "Studio", ARDA)
    studio.set("launch", "maya", {"dcc": "maya", "version": "2024"})
    studio.set("launch", "nuke", {"dcc": "nuke"})
    engine.set_setting("launch", "maya", {"dcc": "maya", "version": "2025"})
    resolved = resolve(project=engine, studio=studio)
    found = profiles_from(resolved.section("launch"))
    assert [(p.name, p.version) for p in found] == [("maya", "2025"), ("nuke", "")]
    item = resolved.item("launch", "maya")
    assert item.source == "project" and item.scopes["studio"]["version"] == "2024"


def test_default_and_named_profiles():
    found = profiles_from(
        {
            "maya_2024": {"dcc": "maya", "version": "2024"},
            "maya": {"dcc": "maya", "version": "2025"},
            "houdini_20": {"dcc": "houdini"},
            "broken": {"dcc": "notepad"},
        }
    )
    assert [p.name for p in found] == ["maya_2024", "maya", "houdini_20"]
    assert default_profile(found, "Maya").name == "maya"  # the one named after the DCC
    assert default_profile(found, "houdini").name == "houdini_20"  # else its first
    assert default_profile(found, "nuke") is None
    assert find_profile(found, "maya_2024").version == "2024"
    assert find_profile(found, None) is None


def test_the_metadata_pin_wins_over_the_profile():
    profile = LaunchProfile("maya", "maya", "2025")
    assert version_constraint({}, "maya", profile) == "2025"
    assert version_constraint({"dcc_versions": {"maya": "2026"}}, "maya", profile) == "2026"
    assert version_constraint({"maya_version": "2024"}, "maya", profile) == "2024"
    assert version_constraint({}, "nuke", profile) == ""  # another DCC's profile
    assert version_constraint({}, "maya") == ""


def test_the_environment_a_dcc_starts_with():
    profile = LaunchProfile.from_value("maya", MAYA)
    base = {
        "HOME": "/home/a",
        "PYTHONPATH": "/mine",
        "TIK_TASK_ID": "old",
        "TIK_HUB_RUNTIME_DIR": "/old",
        "TIK_FOCUS_ID": "x",
        "TIK_PLUGIN_PATH": "/user-plugins",
    }
    env = launch_environment(
        profile,
        project_root="/projects/demo",
        task_id="task-1",
        runtime_dir="/run/launch/maya-1",
        plugin_dirs=["/hub-plugins"],
        base=base,
        pathsep=":",
    )
    assert env["TIK_PROJECT_ROOT"] == "/projects/demo"
    assert env["TIK_TASK_ID"] == "task-1"
    assert env["TIK_HUB_RUNTIME_DIR"] == "/run/launch/maya-1"
    assert env["TIK_LAUNCH_PROFILE"] == "maya"
    assert "TIK_FOCUS_ID" not in env
    assert env["STUDIO_TOOLS"] == "/projects/demo/tools"
    assert env["LOG"] == "/home/a/log"
    assert env["KEEP"] == "$NOPE"  # unknown variables stay as written
    assert env["PYTHONPATH"] == "/pipe/python:/mine"
    assert env["MAYA_MODULE_PATH"] == "/pipe/modules"
    assert env["TIK_PLUGIN_PATH"] == "/hub-plugins:/user-plugins"
    assert base["TIK_TASK_ID"] == "old"  # the hub's own environment is untouched
    bare = launch_environment(None, project_root="/p", base=base)
    assert "TIK_TASK_ID" not in bare and "TIK_HUB_RUNTIME_DIR" not in bare
    assert "TIK_LAUNCH_PROFILE" not in bare


def test_windows_variable_names_ignore_case():
    profile = LaunchProfile(
        "maya",
        "maya",
        env={"Tools": "${UserProfile}/tools"},
        paths={"Path": ["//server/bin"]},
    )
    base = {"PATH": "C:/Windows", "USERPROFILE": "C:/Users/a", "TOOLS": "old"}
    env = launch_environment(
        profile, project_root="P:/demo", base=base, pathsep=";", fold_case=True
    )
    assert [k for k in env if k.upper() == "PATH"] == ["PATH"]  # one PATH, prepended
    assert env["PATH"] == "//server/bin;C:/Windows"
    assert env["TOOLS"] == "C:/Users/a/tools" and "Tools" not in env
    posix = launch_environment(profile, project_root="/p", base=base, pathsep=":", fold_case=False)
    assert posix["Path"] == "//server/bin" and posix["PATH"] == "C:/Windows"
    assert posix["Tools"] == "${UserProfile}/tools"


def test_a_handshake_dir_is_new_each_launch(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    first, second = launch.handshake_dir("maya"), launch.handshake_dir("maya")
    assert first != second
    assert os.path.basename(os.path.dirname(first)) == "launch"
    assert os.path.basename(first).startswith("maya-")


def test_the_preflight_checks_the_launch_profile_version(engine, shot, handler, monkeypatch):
    """The DCC launched with a profile is checked against the profile's version, unless
    the metadata pins one, as when the hub picked the executable."""
    engine.set_setting("launch", "maya_2026", {"dcc": "maya", "version": "2026"})
    engine.set_setting("checks", "dcc_version", "block")
    scene = {"dcc": "maya", "dcc_version": "2025", "fps": None, "ranges": None}
    work = shot["work"].id
    assert engine.preflight(work, scene) == []  # started by hand: no profile
    monkeypatch.setenv("TIK_LAUNCH_PROFILE", "maya_2026")
    found = engine.preflight(work, scene)
    assert [(f.key, f.expected, f.blocking) for f in found] == [("dcc_version", "2026", True)]
    engine.set_metadata(shot["project"].id, "dcc_versions", {"maya": "2025"})
    assert engine.preflight(work, scene) == []  # the metadata's pin wins
    monkeypatch.setenv("TIK_LAUNCH_PROFILE", "gone")
    engine.unset_metadata(shot["project"].id, "dcc_versions")
    assert engine.preflight(work, scene) == []
