"""Plugin folders: studio, project and user scopes, TM4's commons layout, and errors."""

from __future__ import annotations

import os

from tik_manager5.plugins import (
    PluginFolder,
    PluginRegistry,
    default_plugin_folders,
    load_plugin_folders,
    load_plugins,
    plugin_folders,
)

NATIVE = """
from tik_manager5.plugins import Validator, ValidationResult

class Naming(Validator):
    name = "naming"
    label = "Naming ({where})"
    dcc = "{dcc}"

    def check(self, context):
        return ValidationResult.ok("{where}")
"""

TM4 = """
from tik_manager4.dcc.validate_core import ValidateCore

class Saved(ValidateCore):
    nice_name = "Scene Saved"

    def validate(self):
        self.passed()
"""


def _native(write_plugin, folder, where, dcc="*", name="naming.py"):
    return write_plugin(name, NATIVE.format(where=where, dcc=dcc), folder)


def test_folders_in_load_order(tmp_path, monkeypatch):
    extra = tmp_path / "extra"
    monkeypatch.setenv("TIK_PLUGIN_PATH", os.pathsep.join([str(extra), "", str(extra)]))
    folders = plugin_folders(tmp_path / "show", studio=tmp_path / "studio", user=tmp_path / "me")
    assert [(f.scope, f.path) for f in folders] == [
        ("studio", tmp_path / "studio" / "plugins"),
        ("project", tmp_path / "show" / ".tik" / "plugins"),
        ("user", tmp_path / "me" / "plugins"),
        ("user", extra),
    ]
    assert plugin_folders(extra=[]) == []


def test_default_folders_follow_the_users_settings(tmp_path, monkeypatch):
    monkeypatch.setenv("TIK_STUDIO", str(tmp_path / "commons"))
    folders = default_plugin_folders(tmp_path / "show")
    user_dir = os.path.dirname(os.environ["TIK_USER_SETTINGS"])
    assert [str(f.path) for f in folders] == [
        str(tmp_path / "commons" / "plugins"),
        str(tmp_path / "show" / ".tik" / "plugins"),
        os.path.join(user_dir, "plugins"),
    ]


def test_a_later_scope_overrides_an_earlier_one(tmp_path, write_plugin):
    studio, project = tmp_path / "studio" / "plugins", tmp_path / "show" / ".tik" / "plugins"
    _native(write_plugin, studio, "studio")
    _native(write_plugin, project, "project")
    registry = PluginRegistry()
    load_plugin_folders(
        registry, [PluginFolder("studio", studio), PluginFolder("project", project)], "maya"
    )
    info = registry.get("validator", "naming", "maya")
    assert info.scope == "project" and info.label == "Naming (project)"
    (shadowed,) = registry.shadowed
    assert shadowed[0].scope == "studio"


def test_tm4_commons_layout_loads_unchanged(tmp_path, write_plugin):
    studio = tmp_path / "commons" / "plugins"
    write_plugin("scene_saved.py", TM4, studio / "maya" / "validation")
    _native(write_plugin, studio / "maya", "maya folder", dcc="maya", name="frames.py")
    write_plugin("other.py", TM4, studio / "houdini" / "validation")
    registry = PluginRegistry()
    load_plugin_folders(registry, [PluginFolder("studio", studio)], "maya")
    assert not registry.errors, registry.errors
    names = {(i.name, i.dcc, i.scope) for i in registry.plugins("validator", "maya")}
    assert names == {("scene_saved", "maya", "studio"), ("naming", "maya", "studio")}
    assert registry.get("validator", "scene_saved", "maya").label == "Scene Saved"


def test_a_broken_plugin_is_reported_with_its_traceback(tmp_path, write_plugin):
    folder = tmp_path / "plugins"
    write_plugin("broken.py", "import does_not_exist\n", folder)
    write_plugin("_private.py", "raise SystemExit\n", folder)
    _native(write_plugin, folder, "here")
    registry = PluginRegistry()
    loaded = load_plugins(
        registry,
        "maya",
        folders=[PluginFolder("user", folder), PluginFolder("user", tmp_path / "missing")],
        entry_points=False,
    )
    assert [i.name for i in loaded] == ["naming"]
    (error,) = registry.errors
    assert error.source.endswith("broken.py")
    assert "ModuleNotFoundError" in error.message
    assert "does_not_exist" in error.traceback
