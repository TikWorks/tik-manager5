"""Project structure templates (TM4's New Project templates): what each built-in one writes,
studio and user template files, bad files, and Save as Template."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from tik_manager5.engine import Engine, Principal
from tik_manager5.engine.errors import InvalidTemplate
from tik_manager5.engine.templates import (
    BUILTIN_TEMPLATES,
    DEFAULT_TEMPLATE,
    TM4_CATEGORIES,
    apply_template,
    delete_template_file,
    duplicate_template_file,
    editable_scope,
    find_templates,
    load_template_file,
    parse_template,
    rename_template_file,
    save_template,
    template_folder,
    template_from_project,
)

ALL_CATEGORIES = [
    "Model",
    "Assembly",
    "LookDev",
    "Rig",
    "Animation",
    "Layout",
    "Lighting",
    "Fx",
    "Comp",
    "Temp",
    "Garbage",
]
ASSET_GROUPS = ["Characters", "Props", "Environment", "Vehicles"]
TM4_SETTINGS = {"resolution": [1920, 1080], "fps": 25}


def tree(engine: Engine, project_id: str) -> dict:
    """{name: (type, own metadata, children)} for subprojects; tasks as {name: [categories]}."""

    def own(record_id):
        return {i.key: i.value for i in engine.metadata(record_id) if i.overridden}

    def node(record_id):
        subs = {
            engine.label(s.id): (engine.subproject_type(s.id), own(s.id), node(s.id))
            for s in engine.children(record_id, "subproject")
        }
        tasks = {
            engine.label(t.id): [engine.label(c.id) for c in engine.children(t.id, "category")]
            for t in engine.children(record_id, "task")
        }
        return {"subprojects": subs, "tasks": tasks}

    return node(project_id)


def made(engine, template_id, **kw):
    template = find_templates().get(template_id)
    project = engine.create_project("Show", {"template": {"id": template.id}})
    written = apply_template(engine, project.id, template, **kw)
    return project, written


# The built-in templates are TM4's ------------------------------------------------
def test_builtins_are_tm4s_five_in_tm4s_order_and_empty_is_the_default():
    assert [(t.id, t.name) for t in BUILTIN_TEMPLATES] == [
        ("empty", "Empty Project"),
        ("simple", "Simple Project"),
        ("asset_only", "Asset Project"),
        ("asset_shot", "Asset-Shot Project"),
        ("asset_sequence", "Asset-Sequence Project"),
    ]
    assert DEFAULT_TEMPLATE == "empty"
    assert list(TM4_CATEGORIES) == ALL_CATEGORIES
    assert all(t.description and t.origin == "builtin" for t in BUILTIN_TEMPLATES)


def test_empty_makes_the_main_task_with_every_category_and_nothing_else(engine):
    project, written = made(engine, "empty")
    assert tree(engine, project.id) == {"subprojects": {}, "tasks": {"main": ALL_CATEGORIES}}
    assert {i.key for i in engine.metadata(project.id) if i.overridden} == set()
    assert [r.kind for r in written] == ["task"] + ["category"] * 11


def test_simple_sets_tm4s_project_settings(engine):
    project, _ = made(engine, "simple")
    assert tree(engine, project.id) == {"subprojects": {}, "tasks": {"main": ALL_CATEGORIES}}
    own = {i.key: i.value for i in engine.metadata(project.id) if i.overridden}
    assert own == {**TM4_SETTINGS, "mode": "global"}


def test_asset_project(engine):
    project, _ = made(engine, "asset_only")
    groups = {n: ("asset", {}, {"subprojects": {}, "tasks": {}}) for n in ASSET_GROUPS}
    assert tree(engine, project.id) == {
        "subprojects": {"Assets": ("global", {}, {"subprojects": groups, "tasks": {}})},
        "tasks": {"main": ALL_CATEGORIES},
    }
    own = {i.key: i.value for i in engine.metadata(project.id) if i.overridden}
    assert own == {**TM4_SETTINGS, "mode": "asset"}


@pytest.mark.parametrize(
    ("template_id", "second"), [("asset_shot", "Shots"), ("asset_sequence", "Sequences")]
)
def test_asset_shot_and_asset_sequence(engine, template_id, second):
    project, written = made(engine, template_id)
    groups = {n: ("asset", {}, {"subprojects": {}, "tasks": {}}) for n in ASSET_GROUPS}
    empty = {"subprojects": {}, "tasks": {}}
    assert tree(engine, project.id) == {
        "subprojects": {
            "Assets": ("global", {"mode": "asset"}, {"subprojects": groups, "tasks": {}}),
            second: ("shot", {"mode": "shot"}, empty),
        },
        "tasks": {"main": ALL_CATEGORIES},
    }
    own = {i.key: i.value for i in engine.metadata(project.id) if i.overridden}
    assert own == {**TM4_SETTINGS, "mode": "global"}
    # Inherited as TM4 resolves it: a character group sees the Assets' mode.
    characters = next(
        r for r in written if r.kind == "subproject" and r.body["name"] == "Characters"
    )
    assert engine.metadata(characters.id).get("mode") == "asset"
    assert engine.metadata(characters.id).get("fps") == 25
    # Only ordinary records: no updates, everything a create or an annotation.
    assert {r.kind for r in written} == {"annotation", "subproject", "task", "category"}
    assert len(written) == len({r.id for r in written})


def test_typed_settings_replace_the_templates_and_none_drops_one(engine):
    project, _ = made(
        engine, "simple", metadata={"fps": 24.0, "resolution": None, "end_frame": 1100}
    )
    own = {i.key: i.value for i in engine.metadata(project.id) if i.overridden}
    assert own == {"fps": 24.0, "mode": "global", "end_frame": 1100}


def test_types_match_what_the_tm4_importer_makes_of_the_same_structure(tmp_path):
    """A TM4 project made from TM4's Asset-Shot template, imported, has the same subprojects,
    types and metadata as a TM5 project made from the built-in one."""
    from tik_manager5.engine.templates import _TM4_STRUCTURES
    from tik_manager5.importers.tm4 import TM4Importer
    from tik_manager5.store.fs import FileStore

    def with_ids(node, counter):
        node = dict(node)
        node["id"] = next(counter)
        node["subs"] = [with_ids(s, counter) for s in node.get("subs", [])]
        return node

    root = tmp_path / "tm4"
    (root / "tikDatabase").mkdir(parents=True)
    structure = with_ids(_TM4_STRUCTURES["asset_shot"][1], iter(range(1000, 2000)))
    (root / "tikDatabase" / "project_structure.json").write_text(json.dumps(structure))
    TM4Importer(root).apply(FileStore(root / ".tik", "arda@ws"), "arda")
    imported = Engine.open(root, Principal("arda"))
    (tm4_project,) = imported.index.records("project")

    fresh = Engine.open(tmp_path / "tm5", Principal("arda"))
    project, _ = made(fresh, "asset_shot")
    a, b = tree(imported, tm4_project.id), tree(fresh, project.id)
    assert a["subprojects"] == b["subprojects"]


# Template files ------------------------------------------------------------------
def write(folder: Path, name: str, data) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    path.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")
    return path


STUDIO_SHOW = {
    "schema_version": 1,
    "name": "Studio Episodic",
    "description": "Episodes with their sequences, and a lookdev task per asset group.",
    "metadata": {"fps": 23.976, "resolution": [2048, 858], "colorspace": "ACEScg"},
    "main_task": {"name": "admin", "categories": ["Temp"]},
    "subprojects": [
        {
            "name": "Assets",
            "metadata": {"mode": "asset"},
            "subprojects": [
                {"name": "Characters", "tasks": [{"name": "lookdev", "categories": ["LookDev"]}]}
            ],
        },
        {"name": "EP101", "subprojects": [{"name": "SQ010", "type": "sequence"}]},
        {"name": "Edit", "type": "editorial", "metadata": {"studio_key": "x"}},
    ],
    "tasks": [{"name": "pitch", "categories": ["Comp", "Layout"], "metadata": {"fps": 12}}],
}


def test_a_studio_template_file_in_tm5s_shape(engine, tmp_path):
    studio = tmp_path / "studio"
    write(studio, "episodic.json", STUDIO_SHOW)
    found = find_templates(studio_dirs=[studio], user_dir=tmp_path / "none")
    template = found.get("episodic")
    assert found.get("Studio Episodic") is template and template.origin == "studio"
    assert template.source == str(studio / "episodic.json")
    assert template.summary() == "5 subprojects, 3 tasks, 4 categories"
    assert [r["name"] for r in template.preview()] == [
        "Assets", "Characters", "lookdev", "EP101", "SQ010", "Edit", "pitch", "admin"
    ]  # fmt: skip
    project = engine.create_project("Show")
    apply_template(engine, project.id, template)
    got = tree(engine, project.id)
    assert got["tasks"] == {"pitch": ["Comp", "Layout"], "admin": ["Temp"]}
    assets = got["subprojects"]["Assets"]
    assert assets[0] == "global"  # an asset-mode group, as the importer types it
    assert assets[2]["subprojects"]["Characters"][0] == "asset"
    assert assets[2]["subprojects"]["Characters"][2]["tasks"] == {"lookdev": ["LookDev"]}
    assert got["subprojects"]["EP101"][0] == "episode"  # from the name, as the importer does
    assert got["subprojects"]["EP101"][2]["subprojects"]["SQ010"][0] == "sequence"
    assert got["subprojects"]["Edit"][:2] == ("editorial", {"studio_key": "x"})
    pitch = next(t for t in engine.children(project.id, "task") if t.body["name"] == "pitch")
    assert engine.metadata(pitch.id).get("fps") == 12


def test_a_template_written_back_reads_the_same(tmp_path):
    for data in (
        STUDIO_SHOW,
        {"name": "Off", "main_task": False},
        {"name": "Renamed", "main_task": {"name": "admin"}},
    ):  # noqa: E501
        template = parse_template(data, "t")
        assert parse_template(template.to_file_dict(), "t") == template
    assert parse_template(
        {"name": "Renamed", "main_task": {"name": "admin"}}, "t"
    ).main_task.categories == tuple(ALL_CATEGORIES)  # noqa: E501


def test_user_templates_replace_studio_and_builtin_ones_with_the_same_id(tmp_path):
    studio, user = tmp_path / "studio", tmp_path / "user"
    write(studio, "simple.json", {"name": "Studio Simple", "subprojects": []})
    write(studio, "shared.json", {"name": "Shared (studio)"})
    write(user, "shared.json", {"name": "Shared (mine)", "main_task": False})
    found = find_templates(studio_dirs=[studio], user_dir=user)
    ids = [t.id for t in found.templates]
    assert ids == ["empty", "simple", "asset_only", "asset_shot", "asset_sequence", "shared"]
    assert found.get("simple").name == "Studio Simple"  # in TM4's place, like commons
    shared = found.get("shared")
    assert (shared.name, shared.origin, shared.main_task) == ("Shared (mine)", "user", None)
    assert shared.summary() == "Nothing: an empty project"


def test_environment_names_the_folders(tmp_path, monkeypatch):
    a, b, user = tmp_path / "a", tmp_path / "b", tmp_path / "user"
    write(a, "one.json", {"name": "One"})
    write(b, "two.json", {"name": "Two"})
    write(user, "three.json", {"name": "Three"})
    monkeypatch.setenv("TIK_TEMPLATES_PATH", f"{a}{__import__('os').pathsep}{b}")
    monkeypatch.setenv("TIK_USER_TEMPLATES", str(user))
    assert [t.id for t in find_templates().templates][-3:] == ["one", "two", "three"]


def test_a_tm4_structures_json_and_a_tm4_shaped_template_are_read_too(tmp_path):
    tm4_commons = json.loads(
        """{"tiny": {"name": "Tiny", "path": "", "fps": 30, "mode": "shot",
                     "subs": [{"name": "SQ010", "path": "SQ010", "subs": [
                               {"name": "SH0010", "path": "SQ010/SH0010", "subs": []}]}]},
            "flat": {"name": "Flat Project", "path": "", "mode": "root", "subs": []}}"""
    )
    write(tmp_path / "studio", "structures.json", tm4_commons)
    found = find_templates(studio_dirs=[tmp_path / "studio"], user_dir=tmp_path / "none")
    tiny = found.get("Tiny")
    assert dict(tiny.metadata) == {"fps": 30, "mode": "shot"}
    assert [(r["name"], r.get("type")) for r in tiny.preview()] == [
        ("SQ010", "sequence"),
        ("SH0010", "shot"),
        ("main", None),
    ]
    assert dict(found.get("flat").metadata) == {}  # TM4's "root" mode is not a value


@pytest.mark.parametrize(
    ("content", "words"),
    [
        ("{not json", "is not valid JSON (line 1, column 2"),
        ("[1, 2]", "a template must be a JSON object"),
        ({"description": "no name"}, "name must be a non-empty text"),
        ({"name": "X", "subproject": []}, "unknown key subproject (allowed:"),
        ({"name": "X", "schema_version": 2}, "schema_version 2 is not one this Tik Manager reads"),
        ({"name": "X", "subprojects": [{"name": "A/B"}]}, "subproject name in the project 'A/B' cannot contain /"),  # noqa: E501
        ({"name": "X", "subprojects": [{"name": "A"}, {"name": "a"}]}, "the project has two subprojects or tasks named 'A' and 'a'"),  # noqa: E501
        ({"name": "X", "subprojects": [{"name": "main"}]}, "named 'main' and 'main'"),
        ({"name": "X", "metadata": {"fps": "fast"}}, "project metadata: fps must be a number"),
        ({"name": "X", "metadata": {"mode": "anim"}}, "mode must be one of global, asset, shot"),
        ({"name": "X", "tasks": [{"name": "t"}]}, "task 't' in the project needs a list of categories"),  # noqa: E501
        ({"name": "X", "tasks": [{"name": "t", "categories": ["Rig", "rig"]}]}, "lists the category 'rig' twice"),  # noqa: E501
        ({"name": "X", "main_task": "yes"}, "main_task must be true, false or a task"),
        ({"name": "X", "subprojects": [{"name": "A", "type": ""}]}, "type must be a word"),
    ],
)  # fmt: skip
def test_a_bad_template_file_is_refused_in_plain_words(tmp_path, content, words):
    path = write(tmp_path, "bad.json", content)
    with pytest.raises(InvalidTemplate) as caught:
        load_template_file(path)
    assert str(caught.value).startswith(f"{path}: ")
    assert words in str(caught.value)


def test_a_bad_file_does_not_hide_the_others_and_asking_for_it_says_why(tmp_path):
    user = tmp_path / "user"
    write(user, "broken.json", "{")
    write(user, "fine.json", {"name": "Fine"})
    found = find_templates(studio_dirs=[], user_dir=user)
    assert [t.id for t in found.templates][-1] == "fine"
    (problem,) = found.problems
    assert problem.source == str(user / "broken.json") and "not valid JSON" in problem.message
    with pytest.raises(InvalidTemplate, match="broken.json: is not valid JSON"):
        found.get("broken")
    with pytest.raises(
        InvalidTemplate, match="There is no template “nope”. The templates are: empty, simple"
    ):
        found.get("nope")


# Save as Template (TM4's Set Project as A Structure Template) ----------------------
def test_save_as_template_structure_only_is_tm4s(engine, tmp_path):
    project, written = made(engine, "asset_shot")
    shots = next(r for r in written if r.kind == "subproject" and r.body["name"] == "Shots")
    seq = engine.create_subproject(shots.id, "SQ010", "sequence")
    engine.set_metadata(seq.id, "end_frame", 1200)
    engine.create_task(seq.id, "layout", ["Layout"])  # structure only: no tasks, as in TM4
    gone = engine.create_subproject(project.id, "Old", "global")
    engine.delete(gone.id)
    engine.rename(shots.id, "Shots Renamed")

    template = template_from_project(
        engine, project.id, "Studio Show", "Ours", keep_tasks=False, keep_settings=False
    )
    assert (template.id, template.name, template.description) == (
        "studio_show",
        "Studio Show",
        "Ours",
    )
    path = save_template(template, tmp_path)
    assert path == tmp_path / "studio_show.json"
    (again,) = load_template_file(path)
    assert again.to_file_dict() == template.to_file_dict()
    assert [(r["name"], r.get("type")) for r in again.preview()][-3:] == [
        ("Shots Renamed", "shot"),
        ("SQ010", "sequence"),
        ("main", None),
    ]
    assert dict(again.metadata) == {**TM4_SETTINGS, "mode": "global"}

    other = Engine.open(tmp_path / "next", Principal("arda"))
    p2 = other.create_project("Next")
    apply_template(other, p2.id, again)
    got = tree(other, p2.id)
    sq = got["subprojects"]["Shots Renamed"][2]["subprojects"]["SQ010"]
    assert sq == ("sequence", {"end_frame": 1200}, {"subprojects": {}, "tasks": {}})
    assert got["tasks"] == {"main": ALL_CATEGORIES}

    with pytest.raises(InvalidTemplate, match="already exists"):
        save_template(template, tmp_path)
    save_template(template, tmp_path, overwrite=True)
    with pytest.raises(InvalidTemplate, match="would replace the built-in template"):
        save_template(parse_template({"name": "Empty"}, "empty"), tmp_path)
    with pytest.raises(InvalidTemplate, match="Enter a name"):
        template_from_project(engine, project.id, "  ")


# Save as Template keeps tasks and settings; Me or Studio; the manager (TM5-164) ------
def test_save_as_template_keeps_tasks_categories_and_project_settings(engine, tmp_path):
    project, written = made(engine, "asset_shot")
    shots = next(r for r in written if r.kind == "subproject" and r.body["name"] == "Shots")
    seq = engine.create_subproject(shots.id, "SQ010", "sequence")
    layout = engine.create_task(seq.id, "layout", ["Layout", "Animation"])
    engine.set_metadata(layout.id, "end_frame", 1150)
    engine.set_setting("categories", "Groom", {"type": "asset", "archived": False})
    engine.set_setting("checks", "fps", "block")
    engine.set_setting("checks", "frame_range", "off")
    engine.set_setting("checks", "frame_range", None)  # unset again: not kept

    template = template_from_project(engine, project.id, "Full Show")
    assert template.main_task is None  # the project's own main task is in the tasks
    assert [t.name for t in template.tasks] == ["main"]
    assert dict(template.settings) == {
        "checks": {"fps": "block"},
        "categories": {"Groom": {"type": "asset", "archived": False}},
    }
    assert template.summary().endswith("2 project settings")
    (again,) = load_template_file(save_template(template, tmp_path))
    assert again.to_file_dict() == template.to_file_dict()

    other = Engine.open(tmp_path / "next", Principal("arda"))
    p2 = other.create_project("Next")
    apply_template(other, p2.id, again)
    got = tree(other, p2.id)
    sq = got["subprojects"]["Shots"][2]["subprojects"]["SQ010"]
    assert sq[2]["tasks"] == {"layout": ["Layout", "Animation"]}
    assert got["tasks"] == {"main": ALL_CATEGORIES}
    resolved = other.settings()
    assert resolved.get("checks", "fps") == "block"
    assert "Groom" in resolved.categories("asset")


def test_a_bad_setting_in_a_template_file_is_refused():
    with pytest.raises(InvalidTemplate, match="settings: "):
        parse_template({"name": "X", "settings": {"checks": {"fps": "maybe"}}}, "x")
    with pytest.raises(InvalidTemplate, match="unknown settings section"):
        parse_template({"name": "X", "settings": {"nope": {"a": 1}}}, "x")


def test_studio_scope_writes_to_the_studio_folder(tmp_path, monkeypatch):
    with pytest.raises(InvalidTemplate, match="no studio folder"):
        template_folder("studio")
    monkeypatch.setenv("TIK_STUDIO", str(tmp_path / "studio"))
    assert template_folder("studio") == tmp_path / "studio" / "templates"
    path = save_template(parse_template({"name": "Shared"}, "shared"), template_folder("studio"))
    found = {t.id: t for t in find_templates().templates}
    assert found["shared"].origin == "studio" and editable_scope(path) == "studio"
    with pytest.raises(InvalidTemplate, match="for the user or the studio"):
        template_folder("project")


def test_the_manager_renames_duplicates_and_trashes(tmp_path, monkeypatch):
    user = template_folder("user")
    first = save_template(parse_template({"name": "Show A", "description": "a"}, "show_a"), user)
    renamed = rename_template_file(first, "Show B", "the b one")
    assert renamed == user / "show_b.json" and not first.exists()
    (b,) = load_template_file(renamed)
    assert (b.name, b.description) == ("Show B", "the b one")
    assert [p.name.split(".")[0] for p in (user / ".trash").iterdir()] == ["show_a"]
    # Same id, new spelling: rewritten in place.
    assert rename_template_file(renamed, "show b") == renamed
    assert load_template_file(renamed)[0].name == "show b"

    copy = duplicate_template_file("asset_shot", "My Asset Shot")
    assert copy == user / "my_asset_shot.json"
    assert load_template_file(copy)[0].counts() == BUILTIN_TEMPLATES[3].counts()
    with pytest.raises(InvalidTemplate, match="already exists"):
        duplicate_template_file(str(copy), "My Asset Shot")

    trashed = delete_template_file(copy)
    assert trashed.parent == user / ".trash" and not copy.exists()
    assert "my_asset_shot" not in {t.id for t in find_templates().templates}
    elsewhere = tmp_path / "loose.json"
    elsewhere.write_text(json.dumps({"name": "Loose"}))
    with pytest.raises(InvalidTemplate, match="is not in your or the studio"):
        delete_template_file(elsewhere)
    (user / "both.json").write_text(
        json.dumps({"a": {"name": "A", "subs": []}, "b": {"name": "B", "subs": []}})
    )
    with pytest.raises(InvalidTemplate, match="several TM4 structures"):
        rename_template_file(user / "both.json", "Both")


def test_renaming_never_replaces_another_template_of_that_name(tmp_path, monkeypatch):
    user = template_folder("user")
    user.mkdir(parents=True, exist_ok=True)
    (user / "My Show.json").write_text(json.dumps({"name": "My Show", "description": "A"}))
    other = save_template(parse_template({"name": "my show", "description": "B"}, "my_show"), user)
    assert other == user / "my_show.json"
    with pytest.raises(InvalidTemplate, match="already exists"):
        rename_template_file(user / "My Show.json", "My Show", "A2")
    assert load_template_file(other)[0].description == "B"
    assert (user / "My Show.json").exists()


def test_editing_a_template_whose_file_name_differs_only_by_case(tmp_path, monkeypatch):
    user = template_folder("user")
    user.mkdir(parents=True, exist_ok=True)
    (user / "Commercial.json").write_text(json.dumps({"name": "Commercial", "description": "A"}))
    written = rename_template_file(user / "Commercial.json", "Commercial", "edited")
    # On a case-insensitive disk this is the same file, rewritten in place, not trashed.
    assert written.exists()
    assert load_template_file(written)[0].description == "edited"
    assert [t.description for t in find_templates().templates if t.id == "commercial"] == ["edited"]
