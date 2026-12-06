"""``tik init --template`` and ``tik templates list|show|save``."""

from __future__ import annotations

import json

from tik_manager5.cli import main
from tik_manager5.engine import Engine, Principal


def _run(capsys, *argv):
    code = main([str(a) for a in argv])
    out, err = capsys.readouterr()
    return code, out, err


def _tree(root):
    engine = Engine.open(root, Principal("arda"))
    (project,) = engine.index.records("project")

    def walk(record_id, depth=0):
        for kind in ("subproject", "task"):
            for r in engine.children(record_id, kind):
                yield depth, kind, engine.label(r.id)
                yield from walk(r.id, depth + 1)

    return engine, project, list(walk(project.id))


def test_init_with_a_template_makes_its_tree(tmp_path, capsys):
    root = tmp_path / "show"
    code, out, _ = _run(
        capsys, "init", root, "--name", "Show", "--template", "Asset-Shot Project", "--user", "arda"
    )
    assert code == 0
    assert "template: Asset-Shot Project (6 subprojects, 1 task, 11 categories)" in out
    engine, project, rows = _tree(root)
    assert rows == [
        (0, "subproject", "Assets"),
        (1, "subproject", "Characters"),
        (1, "subproject", "Props"),
        (1, "subproject", "Environment"),
        (1, "subproject", "Vehicles"),
        (0, "subproject", "Shots"),
        (0, "task", "main"),
    ]
    assert project.body["settings"] == {
        "template": {"id": "asset_shot", "name": "Asset-Shot Project"}
    }
    assert engine.metadata(project.id).values == {
        "resolution": [1920, 1080],
        "fps": 25,
        "mode": "global",
    }


def test_init_without_a_template_starts_empty_as_before(tmp_path, capsys):
    root = tmp_path / "show"
    assert _run(capsys, "init", root, "--name", "Show")[0] == 0
    assert _tree(root)[2] == []


def test_init_with_an_unknown_or_bad_template_writes_nothing(tmp_path, capsys, monkeypatch):
    code, _, err = _run(capsys, "init", tmp_path / "a", "--name", "A", "--template", "nope")
    assert code == 1
    assert "There is no template “nope”. The templates are: empty, simple, asset_only" in err
    assert not (tmp_path / "a").exists()
    bad = tmp_path / "bad.json"
    bad.write_text('{"name": "Bad", "subprojects": [{"name": "a:b"}]}')
    code, _, err = _run(capsys, "init", tmp_path / "b", "--name", "B", "--template", bad)
    assert (
        code == 1
        and f"tik: error: {bad}: subproject name in the project 'a:b' cannot contain :" in err
    )
    assert not (tmp_path / "b").exists()


def test_templates_list_and_show(tmp_path, capsys, monkeypatch):
    user = tmp_path / "user"
    user.mkdir()
    (user / "mine.json").write_text('{"name": "Mine", "subprojects": [{"name": "Edit"}]}')
    monkeypatch.setenv("TIK_USER_TEMPLATES", str(user))
    code, out, _ = _run(capsys, "templates", "list")
    assert code == 0
    lines = out.splitlines()
    assert lines[0].split() == [
        "empty",
        "Empty",
        "Project:",
        "0",
        "subprojects,",
        "1",
        "task,",
        "11",
        "categories",
    ]
    assert lines[3].startswith("asset_shot      Asset-Shot Project: 6 subprojects")
    assert (
        f"mine            Mine: 1 subproject, 1 task, 11 categories  (user: {user / 'mine.json'})"
        in lines
    )
    assert f"user templates: {user}" in lines

    code, out, _ = _run(capsys, "templates", "list", "--json")
    data = json.loads(out)
    assert [t["id"] for t in data["templates"]][-1] == "mine" and data["problems"] == []

    code, out, _ = _run(capsys, "templates", "show", "asset_sequence")
    assert code == 0
    assert out.splitlines()[:4] == [
        "Asset-Sequence Project (asset_sequence, builtin)",
        "  Assets (Characters, Props, Environment, Vehicles) and Sequences.",
        "  project metadata: resolution 1920x1080, fps 25, mode global",
        "  makes: 6 subprojects, 1 task, 11 categories",
    ]
    assert "  Sequences/  (shot)  [mode shot]" in out
    assert (
        "  main: Model, Assembly, LookDev, Rig, Animation, Layout, Lighting, Fx, Comp, Temp, Garbage"  # noqa: E501
        in out
    )
    shown = json.loads(_run(capsys, "templates", "show", "simple", "--json")[1])
    assert shown["metadata"] == {"resolution": "1920x1080", "fps": "25", "mode": "global"}

    (user / "broken.json").write_text("{")
    code, out, _ = _run(capsys, "templates", "list")
    assert code == 1 and f"not read: {user / 'broken.json'}: is not valid JSON" in out
    code, _, err = _run(capsys, "templates", "show", "broken")
    assert code == 1 and "broken.json: is not valid JSON" in err


def test_templates_save_then_init_from_it(tmp_path, capsys):
    root = tmp_path / "show"
    _run(capsys, "init", root, "--name", "Show", "--template", "asset_only", "--user", "arda")
    _run(
        capsys,
        "create",
        "subproject",
        root,
        "Assets/Characters/Bob",
        "--type",
        "asset",
        "--user",
        "arda",
    )
    code, out, _ = _run(capsys, "templates", "save", root, "Our Assets", "--user", "arda")
    assert code == 0 and "Saved template 'Our Assets' (our_assets): 6 subprojects, 1 task" in out
    code, _, err = _run(capsys, "templates", "save", root, "Our Assets", "--user", "arda")
    assert code == 1 and "already exists" in err
    assert _run(capsys, "templates", "save", root, "Our Assets", "--force")[0] == 0
    second = tmp_path / "second"
    assert _run(capsys, "init", second, "--name", "Second", "--template", "our_assets")[0] == 0
    assert (2, "subproject", "Bob") in _tree(second)[2]


def test_templates_save_studio_checks_the_studio_it_writes_into(tmp_path, capsys, monkeypatch):
    from tik_manager5.engine import identity as identity_module
    from tik_manager5.engine.settings import UserSettings

    login = {"login": "adam"}
    monkeypatch.setattr(identity_module, "os_login", lambda: login["login"])
    ours, theirs = tmp_path / "ours", tmp_path / "theirs"
    ours.mkdir()
    theirs.mkdir()
    _run(capsys, "studio", "init", ours, "--name", "Ours")  # adam owns this one
    login["login"] = "arda"
    _run(capsys, "studio", "init", theirs, "--name", "Theirs")  # adam is nobody here
    login["login"] = "adam"
    settings = UserSettings.load()
    settings.set("general", "studio_folder", str(ours))
    root = tmp_path / "show"
    assert _run(capsys, "init", root, "--name", "Show")[0] == 0
    # The default studio changes: the project still belongs to "ours", the file goes to
    # "theirs", so the rights are checked on "theirs".
    settings.set("general", "studio_folder", str(theirs))
    code, _, err = _run(capsys, "templates", "save", root, "Ours Too", "--studio")
    assert code == 1 and err
    assert not (theirs / "templates").exists() or not list((theirs / "templates").iterdir())
    plain = tmp_path / "plain"
    plain.mkdir()
    settings.set("general", "studio_folder", str(plain))
    code, _, err = _run(capsys, "templates", "save", root, "Ours Too", "--studio")
    assert code == 1 and "is not a studio" in err
    assert not (plain / "templates").exists()
    settings.set("general", "studio_folder", str(ours))
    assert _run(capsys, "templates", "save", root, "Ours Too", "--studio")[0] == 0
    assert (ours / "templates" / "ours_too.json").is_file()
