"""The plugin kit for TDs (TM5-110): templates, the overview, tik plugins list/new/test."""

from __future__ import annotations

import json
import os
import textwrap
from pathlib import Path

import pytest

from tik_manager5.cli import main
from tik_manager5.plugins import PluginRegistry
from tik_manager5.plugins.folders import PluginFolder
from tik_manager5.plugins.overview import plugin_overview
from tik_manager5.plugins.templates import (
    TEMPLATE_KINDS,
    TemplateError,
    new_plugin,
    plugin_folder_for,
    render,
)


@pytest.mark.parametrize("kind", TEMPLATE_KINDS)
@pytest.mark.parametrize("dcc", ["*", "maya"])
def test_every_template_is_a_working_commented_plugin(tmp_path, kind, dcc):
    path = new_plugin(kind, "studio_check", dcc, folder=tmp_path)
    assert path == (
        tmp_path / "maya" / "studio_check.py" if dcc == "maya" else tmp_path / "studio_check.py"
    )
    source = path.read_text()
    assert source.count("#") >= 5  # commented for the TD who edits it
    assert "tik plugins test studio_check" in source
    registry = PluginRegistry()
    (info,) = registry.load_file(path)
    assert not registry.errors
    assert (info.kind, info.name, info.dcc, info.version) == (kind, "studio_check", dcc, "1")
    assert info.label == "Studio check"


@pytest.mark.parametrize("kind", TEMPLATE_KINDS)
@pytest.mark.parametrize(
    "label", ['Check "ngons"', "ends with \\", "100% ok", "it's", 'a """ b', "two\nlines"]
)
def test_any_label_makes_a_template_that_loads(tmp_path, kind, label):
    from types import SimpleNamespace

    path = new_plugin(kind, "studio_check", folder=tmp_path, label=label)
    registry = PluginRegistry()
    (info,) = registry.load_file(path)
    assert not registry.errors and info.label == label
    if kind == "hook":
        record = SimpleNamespace(body={"number": 3})
        event = SimpleNamespace(record_kind="publish_version", record=record)
        assert info.plugin().post(event) == f"{label}: saw publish_version v003."


def test_a_template_never_overwrites_and_names_are_checked(tmp_path):
    new_plugin("validator", "naming", folder=tmp_path)
    with pytest.raises(TemplateError, match="exists"):
        new_plugin("validator", "naming", folder=tmp_path)
    new_plugin("validator", "naming", folder=tmp_path, force=True)
    for bad in ("Naming", "1st", "class", "with-dash", ""):
        with pytest.raises(TemplateError, match="not a plugin name"):
            render("validator", bad)
    # Names whose class would be a keyword or shadow a name the template imports.
    for bad in ("none", "true", "false", "path", "validation_result", "input_stamp", "hook"):
        with pytest.raises(TemplateError, match="not a plugin name"):
            render("validator", bad)
    for kind in TEMPLATE_KINDS:
        for name in ("naming", "my_validator", "a_b"):
            compile(render(kind, name), name, "exec")
    with pytest.raises(TemplateError, match="say one of"):
        render("workflow", "x")


def test_the_scopes_are_the_plugin_folders(tmp_path, monkeypatch):
    user = Path(os.environ["TIK_USER_SETTINGS"]).parent / "plugins"
    assert plugin_folder_for("user") == user
    assert plugin_folder_for("project", tmp_path) == tmp_path / ".tik" / "plugins"
    with pytest.raises(TemplateError, match="needs a project"):
        plugin_folder_for("project")
    monkeypatch.delenv("TIK_STUDIO", raising=False)
    with pytest.raises(TemplateError, match="no studio folder"):
        plugin_folder_for("studio")
    monkeypatch.setenv("TIK_STUDIO", str(tmp_path / "commons"))
    assert plugin_folder_for("studio") == tmp_path / "commons" / "plugins"


BROKEN = "import nothing_like_this_exists\n"
NEEDS_MAYA = "import maya.cmds\n"


def _scopes(tmp_path):
    studio = tmp_path / "studio" / "plugins"
    project = tmp_path / "show"
    new_plugin("validator", "naming", folder=studio)
    new_plugin("hook", "notify", folder=studio)
    new_plugin("validator", "naming", folder=project / ".tik" / "plugins", label="Show naming")
    new_plugin("extractor", "notes", "maya", folder=studio)
    (studio / "broken.py").write_text(BROKEN)
    (studio / "maya").mkdir(exist_ok=True)
    (studio / "maya" / "maya_only.py").write_text(NEEDS_MAYA)
    return [
        PluginFolder("studio", studio),
        PluginFolder("project", project / ".tik" / "plugins"),
    ]


def test_the_overview_lists_each_plugin_with_scope_version_dccs_and_errors(tmp_path):
    found = plugin_overview(dccs=["maya", "nuke"], folders=_scopes(tmp_path), entry_points=False)
    rows = {(p["kind"], p["name"], p["scope"]): p for p in found["plugins"]}
    studio = rows[("validator", "naming", "studio")]
    project = rows[("validator", "naming", "project")]
    assert studio["replaced_by"] == "project" and not project["replaced_by"]
    assert project["label"] == "Show naming" and project["version"] == "1"
    assert studio["dccs"] == ["maya", "nuke"] and studio["sha256"]
    assert rows[("extractor", "notes", "studio")]["dccs"] == ["maya"]
    hook = rows[("hook", "notify", "studio")]
    assert hook["records"] == ["publish_version"] and hook["stage"] == "before_extract"
    errors = {Path(e["source"]).name: e for e in found["errors"]}
    assert errors["broken.py"]["scope"] == "studio" and not errors["broken.py"]["dcc_only"]
    assert "nothing_like_this_exists" in errors["broken.py"]["message"]
    assert errors["broken.py"]["traceback"]
    assert errors["maya_only.py"]["dcc_only"] == "maya"
    assert [p["kind"] for p in found["plugins"]] == sorted(
        (p["kind"] for p in found["plugins"]),
        key=["validator", "extractor", "ingestor", "hook"].index,
    )


def test_errors_from_a_symlinked_folder_keep_their_scope(tmp_path):
    real = tmp_path / "real"
    real.mkdir()
    (real / "broken.py").write_text("raise RuntimeError('broken on import')\n")
    (real / "blocked.py").write_text("X = 1\n")
    link = tmp_path / "link"
    try:
        os.symlink(real, link, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("this system cannot make a symlink")
    broken = plugin_overview(
        dccs=["standalone"],
        folders=[PluginFolder("studio", link)],
        entry_points=False,
        builtin=False,
    )
    assert [(Path(e["source"]).name, e["scope"]) for e in broken["errors"]] == [
        ("broken.py", "studio")
    ]
    blocked = plugin_overview(
        dccs=["standalone"],
        folders=[PluginFolder("studio", link, approved=frozenset())],
        entry_points=False,
        builtin=False,
    )
    assert {e["scope"] for e in blocked["errors"]} == {"studio"}


def test_the_overview_loads_each_folders_own_files_once_for_every_dcc(tmp_path, monkeypatch):
    import collections
    import hashlib

    from tik_manager5.plugins import registry as registry_module

    folders = _scopes(tmp_path)
    studio, project = (f.path for f in folders)
    new_plugin("validator", "naming", "maya", folder=project)  # project/maya over both roots
    gated = tmp_path / "gated"
    new_plugin("hook", "approved", folder=gated)
    new_plugin("hook", "planted", folder=gated)
    ok = hashlib.sha256((gated / "approved.py").read_bytes()).hexdigest()
    folders.append(PluginFolder("project", gated, frozenset({ok})))
    imported = collections.Counter()
    real_import = registry_module._import_file

    def counting(path, source=None):
        imported[Path(path).relative_to(tmp_path).as_posix()] += 1
        return real_import(path, source)

    monkeypatch.setattr(registry_module, "_import_file", counting)
    dccs = ["maya", "nuke", "houdini"]
    found = plugin_overview(dccs=dccs, folders=folders, entry_points=False)
    assert imported["studio/plugins/naming.py"] == 1 and imported["studio/plugins/broken.py"] == 1
    assert imported["show/.tik/plugins/naming.py"] == 1 and imported["gated/approved.py"] == 1
    assert imported["studio/plugins/maya/notes.py"] == 1 and "gated/planted.py" not in imported
    rows = {(p["kind"], p["name"], p["scope"], p["dcc"]): p for p in found["plugins"]}
    assert rows[("validator", "naming", "studio", "*")]["replaced_by"] == "project"
    assert rows[("validator", "naming", "project", "*")]["dccs"] == dccs
    assert rows[("validator", "naming", "project", "maya")]["dccs"] == ["maya"]
    assert rows[("hook", "approved", "project", "*")]["dccs"] == dccs
    errors = {Path(e["source"]).name: e for e in found["errors"]}
    assert errors["broken.py"]["dccs"] == dccs and errors["planted.py"]["dccs"] == dccs
    assert errors["planted.py"]["origin"] == "approval"
    assert errors["maya_only.py"]["dccs"] == ["maya"]
    # Nothing outlives one overview: a file changed since is read again.
    new_plugin("validator", "naming", folder=project, label="Renamed", force=True)
    again = plugin_overview(dccs=dccs, folders=folders, entry_points=False)
    (row,) = [
        p
        for p in again["plugins"]
        if p["scope"] == "project" and p["dcc"] == "*" and p["name"] == "naming"
    ]
    assert (
        row["label"] == "Renamed"
        and row["sha256"] != rows[("validator", "naming", "project", "*")]["sha256"]
    )
    assert imported["show/.tik/plugins/naming.py"] == 2


def test_tik_plugins_list(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("TIK_STUDIO", str(tmp_path / "studio"))
    _scopes(tmp_path)
    args = ["plugins", "list", "--project", str(tmp_path / "show"), "--dcc", "maya"]
    assert main(args + ["--no-entry-points"]) == 1  # broken.py did not load
    out = capsys.readouterr().out
    assert "1 plugin(s) did not load" in out and "broken.py" in out
    assert "replaced by project" in out and "1 plugin file(s) load only inside" in out
    assert main(args + ["--no-entry-points", "--json", "--kind", "hook"]) == 0
    listed = json.loads(capsys.readouterr().out)
    assert [p["name"] for p in listed["plugins"]] == ["notify"]


def test_tik_plugins_new(tmp_path, capsys):
    root = tmp_path / "show"
    args = ["plugins", "new", "validator", "uv_sets", "--dcc", "maya", "--scope", "project"]
    assert main(args + ["--project", str(root)]) == 0
    path = root / ".tik" / "plugins" / "maya" / "uv_sets.py"
    assert path.is_file() and f"Wrote {path}" in capsys.readouterr().out
    assert main(args + ["--project", str(root)]) == 2
    assert "exists" in capsys.readouterr().err
    assert main(["plugins", "new", "hook"]) == 0
    user = Path(os.environ["TIK_USER_SETTINGS"]).parent / "plugins" / "my_hook.py"
    assert user.is_file()


KIT = """
from pathlib import Path

from tik_manager5.plugins import Extractor, Hook, Ingestor, InputStamp, ValidationResult, Validator


class Todo(Validator):
    name = "todo"
    label = "No TODOs"

    def check(self, context):
        scene = Path(context.dcc.get_scene_file())
        lines = [l for l in scene.read_text().splitlines() if "TODO" in l]
        if lines:
            return ValidationResult.failed("%d TODOs left." % len(lines), items=lines)
        return ValidationResult.ok("No TODOs.")

    def fix(self, context, result):
        scene = Path(context.dcc.get_scene_file())
        scene.write_text(scene.read_text().replace("TODO", "DONE"))
        return self.check(context)


class Copy(Extractor):
    name = "copy"
    role = "text"

    def extract(self, output_dir, context):
        path = Path(output_dir) / (context.name + "_copy.txt")
        path.write_text(Path(context.dcc.get_scene_file()).read_text())
        return [self.element(path)]


class Freeze(Hook):
    label = "Freeze"
    records = ("publish_version",)

    def pre(self, event):
        if "FREEZE" in Path(event.context.dcc.get_scene_file()).read_text():
            self.veto("the shot is frozen")


class Reader(Ingestor):
    name = "reader"
    roles = ("text",)

    def ingest(self, request, context):
        print("READ", Path(request.path).read_text().strip())
        return InputStamp(request.publish_version_id, request.number)
"""


@pytest.fixture
def kit(tmp_path, monkeypatch):
    folder = tmp_path / "studio" / "plugins"
    folder.mkdir(parents=True)
    (folder / "kit.py").write_text(textwrap.dedent(KIT))
    monkeypatch.setenv("TIK_STUDIO", str(tmp_path / "studio"))
    scene = tmp_path / "shot.txt"
    return scene


def test_tik_plugins_test_runs_a_validator_and_its_fix(kit, capsys):
    kit.write_text("a\nTODO b\nTODO c\n")
    assert main(["plugins", "test", "todo", str(kit)]) == 1
    out = capsys.readouterr().out
    assert "No TODOs (validator v1, studio): FAILED" in out and "2 TODOs left." in out
    assert "- TODO b" in out
    assert main(["plugins", "test", "todo", str(kit), "--fix", "--json"]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["fixed"] == {"state": "ok", "message": "No TODOs."}
    assert "DONE b" in kit.read_text()


def test_tik_plugins_test_runs_an_extractor_a_hook_and_an_ingestor(kit, tmp_path, capsys):
    kit.write_text("FREEZE now")
    out_dir = tmp_path / "out"
    assert main(["plugins", "test", "copy", str(kit), "--output", str(out_dir), "--json"]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["elements"] == [{"role": "text", "path": str(out_dir / "shot_copy.txt")}]
    assert (out_dir / "shot_copy.txt").read_text() == "FREEZE now"

    assert main(["plugins", "test", "freeze", str(kit)]) == 1
    assert "Freeze stopped the publish: the shot is frozen" in capsys.readouterr().out

    assert main(["plugins", "test", "reader", str(kit), "--json"]) == 0
    captured = capsys.readouterr()
    assert json.loads(captured.out)["stamp"]["number"] == 1
    assert "READ FREEZE now" in captured.err


def test_tik_plugins_test_says_when_nothing_is_called_that(kit, capsys):
    kit.write_text("x")
    assert main(["plugins", "test", "nope", str(kit)]) == 2
    assert "No plugin called 'nope' loads for standalone." in capsys.readouterr().out
    assert main(["plugins", "test", "todo", str(kit) + ".missing"]) == 2


def test_a_new_template_passes_tik_plugins_test(kit, tmp_path, capsys):
    assert main(["plugins", "new", "validator", "fresh", "--scope", "studio"]) == 0
    kit.write_text("anything")
    assert main(["plugins", "test", "fresh", str(kit)]) == 0
    assert "Fresh (validator v1, studio): OK" in capsys.readouterr().out
