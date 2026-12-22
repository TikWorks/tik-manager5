"""``tik studio init | show | rename`` (TM5-121)."""

from __future__ import annotations

import json

from tik_manager5.cli import main
from tik_manager5.engine.identity import login_principal
from tik_manager5.engine.people import People
from tik_manager5.engine.settings import STUDIO_RECORD_ID, Studio, UserSettings


def _run(capsys, *argv):
    code = main([str(a) for a in argv])
    out, err = capsys.readouterr()
    return code, out, err


def test_init_show_and_rename(tmp_path, capsys):
    folder = tmp_path / "studio"
    code, _, err = _run(capsys, "studio", "init", folder, "--name", "Studio X")
    assert code == 1 and "does not exist" in err and not folder.exists()
    folder.mkdir()
    code, out, _ = _run(capsys, "studio", "init", folder, "--name", "Studio X")
    assert code == 0 and "Studio:   Studio X (" in out
    code, out, _ = _run(capsys, "studio", "show", folder, "--json")
    shown = json.loads(out)
    assert shown["exists"] and shown["name"] == "Studio X" and shown["uid"]
    _run(capsys, "studio", "rename", folder, "Studio Ex")
    code, out, _ = _run(capsys, "studio", "show", folder, "--json")
    assert json.loads(out)["name"] == "Studio Ex" and json.loads(out)["uid"] == shown["uid"]


def test_show_without_a_studio(tmp_path, capsys):
    code, _, err = _run(capsys, "studio", "show")
    assert code == 1 and "no studio folder" in err
    UserSettings.load().set("general", "studio_folder", str(tmp_path))
    code, out, _ = _run(capsys, "studio", "show")
    assert code == 0 and "not a studio yet" in out


def test_init_binds_and_show_says_why(tmp_path, capsys):
    studio = tmp_path / "x_common"
    studio.mkdir()
    _run(capsys, "studio", "init", studio, "--name", "Studio X")
    UserSettings.load().set("general", "studio_folder", str(studio))
    code, out, _ = _run(capsys, "init", tmp_path / "show", "--name", "Show")
    assert code == 0 and "studio: Studio X (bound" in out
    code, out, _ = _run(capsys, "studio", "show", "--project", tmp_path / "show")
    assert "Studio:   Studio X" in out and "accepted this project" in out
    code, out, _ = _run(capsys, "init", tmp_path / "mine", "--name", "Mine", "--personal")
    assert "studio:" not in out
    code, out, _ = _run(capsys, "studio", "show", "--project", tmp_path / "mine")
    assert "your default studio" in out
    code, out, _ = _run(capsys, "studio", "known")
    assert out.startswith("Studio X (")
    code, _, err = _run(capsys, "studio", "locate", tmp_path / "show", tmp_path / "mine")
    assert code == 1 and "not a studio" in err


def test_init_founds_the_studio_as_the_login_not_tik_user(tmp_path, capsys, monkeypatch):
    from tik_manager5.engine import identity as identity_module
    from tik_manager5.engine.identity import login_principal
    from tik_manager5.engine.people import People
    from tik_manager5.engine.settings import Studio

    monkeypatch.setattr(identity_module, "os_login", lambda: "arda")
    monkeypatch.setenv("TIK_USER", "Someone")
    folder = tmp_path / "studio"
    folder.mkdir()
    code, _, err = _run(capsys, "studio", "init", folder, "--name", "Studio X")
    assert code == 0, err
    people = People(Studio(folder, login_principal("arda"), max_age=0))
    founder = people.by_login("arda")
    assert founder is not None
    assert [p for p in people.list() if not p.logins] == []
    monkeypatch.delenv("TIK_USER")
    code, _, err = _run(capsys, "studio", "rename", folder, "Studio Y")
    assert code == 0, err


def test_rename_is_always_the_logins(tmp_path, capsys, monkeypatch):
    from tik_manager5.engine import identity as identity_module

    login = {"login": "arda"}
    monkeypatch.setattr(identity_module, "os_login", lambda: login["login"])
    folder = tmp_path / "studio"
    folder.mkdir()
    _run(capsys, "studio", "init", folder, "--name", "Studio X")
    UserSettings.load().set("general", "studio_folder", str(folder))
    _run(capsys, "people", "add", "Mallory", "--login", "mallory")

    # Guardrails: an artist is refused, and asking to be the owner changes nothing.
    login["login"] = "mallory"
    code, _, err = _run(capsys, "studio", "rename", folder, "Studio M")
    assert code == 1 and "needs Admin" in err
    monkeypatch.setenv("TIK_USER", "arda")
    code, _, err = _run(capsys, "studio", "rename", folder, "Studio M")
    assert code == 1 and "needs Admin" in err
    code, out, _ = _run(capsys, "studio", "show", folder, "--json")
    assert json.loads(out)["name"] == "Studio X"
    # Show reads as the login too: the asked-for identity changes nothing it reports.
    monkeypatch.delenv("TIK_USER")
    assert _run(capsys, "studio", "show", folder, "--json")[1] == out
    monkeypatch.setenv("TIK_USER", "arda")

    # Open mode lets everyone rename it, but it is written as who did it (TM5-192).
    monkeypatch.delenv("TIK_USER")
    login["login"] = "arda"
    assert _run(capsys, "access", "mode", "open")[0] == 0
    login["login"] = "mallory"
    monkeypatch.setenv("TIK_USER", "arda")
    code, _, err = _run(capsys, "studio", "rename", folder, "Studio M")
    assert code == 0, err
    code, out, _ = _run(capsys, "studio", "show", folder, "--json")
    assert json.loads(out)["name"] == "Studio M"
    studio = Studio(folder, login_principal("arda"), max_age=0)
    (label,) = studio.engine().index.annotations(STUDIO_RECORD_ID, "label")
    assert People(studio).get(label.created_by).name == "Mallory"


def _studio_with_projects(tmp_path, capsys, monkeypatch, *names):
    """Studio X in guardrails, owned by John Smith's login, with Jane Doe as an artist."""
    from tik_manager5.engine import identity as identity_module

    login = {"login": "john"}
    monkeypatch.setattr(identity_module, "os_login", lambda: login["login"])
    folder = tmp_path / "studio"
    folder.mkdir()
    _run(capsys, "studio", "init", folder, "--name", "Studio X")
    UserSettings.load().set("general", "studio_folder", str(folder))
    _run(capsys, "people", "add", "Jane Doe", "--login", "jane")
    for number, name in enumerate(names):
        assert _run(capsys, "init", tmp_path / f"p{number}", "--name", name)[0] == 0
    return folder, login


def test_projects_and_release(tmp_path, capsys, monkeypatch):
    folder, login = _studio_with_projects(tmp_path, capsys, monkeypatch, "Show", "Ads", "Ads")
    code, out, _ = _run(capsys, "studio", "projects", folder, "--json")
    rows = json.loads(out)["projects"]
    assert code == 0 and [r["name"] for r in rows] == ["Ads", "Ads", "Show"]
    assert rows[2]["folder"] == str(tmp_path / "p0")
    code, out, _ = _run(capsys, "studio", "projects")
    assert rows[2]["id"] in out and "Show" in out

    # Guardrails: an artist sees them but may not release one, whatever TIK_USER says.
    login["login"] = "jane"
    monkeypatch.setenv("TIK_USER", "john")
    code, _, err = _run(capsys, "studio", "release", "Show")
    assert code == 1 and "needs Admin" in err
    monkeypatch.delenv("TIK_USER")
    assert len(json.loads(_run(capsys, "studio", "projects", "--json")[1])["projects"]) == 3
    make_shots = ("create", "subproject", tmp_path / "p0", "Shots", "--type", "shot")
    code, _, err = _run(capsys, *make_shots)
    assert code == 1 and "needs Lead" in err

    login["login"] = "john"
    code, _, err = _run(capsys, "studio", "release", "ads")
    assert code == 1 and "2 projects named 'ads'" in err and rows[0]["id"] in err
    code, _, err = _run(capsys, "studio", "release", "Nope")
    assert code == 1 and "no project 'Nope'" in err
    code, out, _ = _run(capsys, "studio", "release", rows[0]["id"], "--studio", folder)
    assert code == 0 and "Released Ads from Studio X." in out
    code, out, _ = _run(capsys, "studio", "release", "show")
    assert code == 0 and "roles and access mode of Studio X stop applying to Show" in out
    left = json.loads(_run(capsys, "studio", "projects", "--json")[1])["projects"]
    assert [r["id"] for r in left] == [rows[1]["id"]]

    # What it says is so: the artist may now change the project, which still names the studio.
    login["login"] = "jane"
    code, _, err = _run(capsys, *make_shots)
    assert code == 0, err
    code, out, _ = _run(capsys, "studio", "show", "--project", tmp_path / "p0")
    assert "has not accepted the project" in out

    # And it can be undone, by an admin.
    code, _, err = _run(capsys, "studio", "take-back", "show")
    assert code == 1 and "needs Admin" in err
    login["login"] = "john"
    code, out, _ = _run(capsys, "studio", "projects")
    assert "Released (tik studio take-back):" in out and "Show" in out
    code, _, err = _run(capsys, "studio", "take-back", "Nope")
    assert code == 1 and "has not released a project 'Nope'" in err
    code, out, _ = _run(capsys, "studio", "take-back", "show")
    assert code == 0 and "Took Show back." in out
    login["login"] = "jane"
    assert _run(capsys, *make_shots[:3], "More", "--type", "shot")[0] == 1


def test_forget(tmp_path, capsys):
    uids = {}
    for folder, name in (("a", "Studio X"), ("b", "Studio Y"), ("c", "Studio Y")):
        (tmp_path / folder).mkdir()
        _run(capsys, "studio", "init", tmp_path / folder, "--name", name)
        shown = _run(capsys, "studio", "show", tmp_path / folder, "--json")[1]
        uids[folder] = json.loads(shown)["uid"]
    UserSettings.load().set("general", "studio_folder", str(tmp_path / "a"))
    code, _, err = _run(capsys, "studio", "forget", "Studio X")
    assert code == 1 and "Studio X is your studio folder" in err
    code, _, err = _run(capsys, "studio", "forget", "studio y")
    assert code == 1 and "2 studios match" in err and uids["b"] in err and uids["c"] in err
    code, _, err = _run(capsys, "studio", "forget", "Nope")
    assert code == 1 and "does not know a studio" in err
    code, out, _ = _run(capsys, "studio", "forget", tmp_path / "b")
    assert code == 0 and "Nothing in the studio folder was touched" in out
    code, out, _ = _run(capsys, "studio", "forget", uids["c"].replace("-", "")[-6:])
    assert code == 0
    code, out, _ = _run(capsys, "studio", "known")
    assert "Studio X" in out and "Studio Y" not in out
    assert json.loads(_run(capsys, "studio", "show", tmp_path / "b", "--json")[1])["exists"]
