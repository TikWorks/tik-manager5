"""A TM4 commons becomes a studio; TM4 projects import bound to it (TM5-126)."""

from __future__ import annotations

import json
import shutil
from io import StringIO
from pathlib import Path

import pytest

from tik_manager5.cli import main
from tik_manager5.engine import Principal, tm4_commons
from tik_manager5.engine import identity as identity_module
from tik_manager5.engine.grants import Grants, Rights
from tik_manager5.engine.people import People
from tik_manager5.engine.settings import STUDIO_RECORD_ID, Studio, UserSettings
from tik_manager5.importers.tm4 import run_import

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures" / "tm4"


@pytest.fixture
def login(monkeypatch):
    state = {"login": "arda"}
    monkeypatch.setattr(identity_module, "os_login", lambda: state["login"])
    return state


@pytest.fixture
def commons(tmp_path):
    folder = tmp_path / "commons"
    shutil.copytree(FIXTURES / "commons", folder)
    (folder / "management_settings.json").write_text(json.dumps({"commons_id": "abc123"}))
    users = json.loads((folder / "users.json").read_text())
    users["Generic"] = {"initials": "gn", "pass": "secret-hash", "permissionLevel": 1}
    (folder / "users.json").write_text(json.dumps(users))
    (folder / "category_definitions.json").write_text(
        json.dumps({"Groom": {"type": "asset", "validations": [], "extracts": [], "color": "x"}})
    )
    (folder / "preview_settings.json").write_text(
        json.dumps({"Resolution": [1280, 720], "Codec": 12, "Bogus": 1})
    )
    structures = json.loads((folder / "structures.json").read_text())
    structures["film"] = {"name": "film", "subs": []}
    (folder / "structures.json").write_text(json.dumps(structures))
    (folder / "plugins").mkdir()
    (folder / "plugins" / "naming.py").write_text("# a TM4 plugin\n")
    return folder


def test_plan_reads_without_passwords_or_writes(commons, capsys):
    before = {p: p.read_bytes() for p in commons.rglob("*") if p.is_file()}
    plan = tm4_commons.read_commons(commons)
    assert plan.commons_id == "abc123"
    people = {p.tm4_name: p for p in plan.people}
    assert people["Arda Kutlu"].role == "admin" and people["Arda Kutlu"].login == "arda.kutlu"
    assert people["Adam"].role == "artist" and not people["Adam"].seeded
    assert people["Admin"].seeded and people["Generic"].seeded and people["Admin"].login == ""
    planned = json.dumps(plan.to_dict())
    assert "7110eda4" not in planned and "secret" not in planned
    sections = {(s, k) for s, k, _v in plan.settings}
    assert ("categories", "Groom") in sections and ("preview", "resolution") in sections
    assert any("Bogus" in n for n in plan.notes) and any("color" in n for n in plan.notes)
    assert list(plan.templates) == ["film"] and plan.plugins == ["plugins/naming.py"]

    assert main(["studio", "import-tm4", str(commons), "--dry-run"]) == 0
    out = capsys.readouterr().out
    assert "person Arda Kutlu: admin (TM4 level 3), login? arda.kutlu" in out
    assert "person Generic: artist (TM4 level 1), seeded, arrives deactivated" in out
    assert "plugin plugins/naming.py: needs approval" in out
    assert {p: p.read_bytes() for p in commons.rglob("*") if p.is_file()} == before


def test_tm4_s_default_thumbnail_size_does_not_shrink_tm5_s(commons):
    """TM5-195: a commons that never changed TM4's 220 x 124 gets TM5's bigger default; a
    size the studio chose comes over."""
    path = commons / "preview_settings.json"

    def planned(size):
        path.write_text(json.dumps({"ThumbnailResolution": size}))
        settings = tm4_commons.read_commons(commons).settings
        return [v for s, k, v in settings if (s, k) == ("preview", "thumbnail_resolution")]

    assert planned([220, 124]) == []
    assert planned([440, 248]) == [[440, 248]]


def test_import_makes_the_studio_people_and_roles(commons, login, capsys):
    args = ["studio", "import-tm4", str(commons), "--name", "Studio X", "--login", "Adam=adam"]
    assert main([*args, "--login", "Arda Kutlu=arda"]) == 0
    out = capsys.readouterr().out
    assert "Made studio Studio X" in out and "wait for approval" in out
    studio = Studio(commons, identity_module.login_principal(), max_age=0)
    assert studio.record().meta["tm4"]["commons_id"] == "abc123"
    assert tm4_commons.studio_commons_id(studio) == "abc123"
    people = People(studio)
    adam = people.by_login("adam")
    assert adam.name == "Adam" and "tm4:Adam" in adam.aliases
    # The founder (login arda) is the TM4 user Arda Kutlu: matched, not duplicated.
    arda = people.by_login("arda")
    assert arda.email == "arda@example.com" and "tm4:Arda Kutlu" in arda.aliases
    admin = people.by_name("Admin (inactive)") or next(
        p for p in people.list() if p.name == "Admin"
    )
    assert not admin.active and not admin.aliases and not admin.logins
    assert Rights(studio).role_names(Principal("adam")) == ["artist"]
    assert studio.values("categories")["Groom"]["type"] == "asset"
    assert studio.values("preview")["resolution"] == [1280, 720]
    template = json.loads((commons / "templates" / "tm4_structures.json").read_text())
    assert list(template) == ["film"]

    # Running it again writes nothing new and keeps the same people.
    count = len(people.list())
    assert main([*args, "--json"]) == 0
    done = json.loads(capsys.readouterr().out)
    assert not done["made"] and done["settings"] == 0
    assert len(People(Studio(commons, identity_module.login_principal(), max_age=0)).list()) == (
        count
    )


def test_an_existing_studio_gets_the_commons_id_and_matches_people(tmp_path, commons, login):
    folder = tmp_path / "studio"
    folder.mkdir()
    made = Studio.init(folder, "Existing", identity_module.login_principal())
    People(made).add("Adam", logins=["adam"])
    plan = tm4_commons.read_commons(commons)
    done = tm4_commons.import_commons(plan, folder, identity_module.login_principal())
    assert not done["made"]
    states = {p["tm4_name"]: p["state"] for p in done["people"]}
    assert states["Adam"] == "matched an existing person"
    studio = Studio(folder, identity_module.login_principal(), max_age=0)
    assert studio._fresh().index.value(STUDIO_RECORD_ID, "tm4_commons")["commons_id"] == "abc123"
    assert tm4_commons.studio_commons_id(studio) == "abc123"


def _add_users(commons, **users):
    current = json.loads((commons / "users.json").read_text())
    current.update(users)
    (commons / "users.json").write_text(json.dumps(current))


def test_an_email_tm5_cannot_hold_is_kept_out_and_the_import_finishes(commons, login):
    _add_users(
        commons,
        **{
            "Ann Lee": {"permissionLevel": 2, "email": "ann@studiox"},
            "Bob Ray": {"permissionLevel": 1, "email": "bob@x.com"},
        },
    )
    plan = tm4_commons.read_commons(commons)
    people = {p.tm4_name: p for p in plan.people}
    assert people["Ann Lee"].email == "" and people["Bob Ray"].email == "bob@x.com"
    assert any("ann@studiox" in n for n in plan.notes)
    tm4_commons.import_commons(plan, commons, identity_module.login_principal())
    studio = Studio(commons, identity_module.login_principal(), max_age=0)
    ann = People(studio).by_name("Ann Lee")
    bob = People(studio).by_name("Bob Ray")
    assert ann.email == "" and bob.email == "bob@x.com"
    assert Rights(studio).role_names(Principal(ann.id)) == ["lead"]
    assert Rights(studio).role_names(Principal(bob.id)) == ["artist"]
    # A second run finishes too and changes nothing.
    count = len(People(studio).list())
    done = tm4_commons.import_commons(plan, commons, identity_module.login_principal())
    assert not done["made"] and done["settings"] == 0
    assert len(People(Studio(commons, identity_module.login_principal(), max_age=0)).list()) == (
        count
    )


def test_a_person_an_interrupted_import_left_without_a_role_gets_it(tmp_path, commons, login):
    _add_users(commons, **{"Ann Lee": {"permissionLevel": 2, "email": "ann@studiox"}})
    folder = tmp_path / "studio"
    folder.mkdir()
    made = Studio.init(folder, "Existing", identity_module.login_principal())
    # What an earlier import that stopped at Ann's email left: Ann, with no grant.
    pid = tm4_commons._person_id("abc123", "Ann Lee")
    People(made).add("Ann Lee", aliases=["Ann Lee", "tm4:Ann Lee"], id=pid)
    plan = tm4_commons.read_commons(commons)
    plan.people = [
        tm4_commons.TM4Person(**{**p.to_dict(), "email": "ann@studiox"})
        if p.tm4_name == "Ann Lee"
        else p
        for p in plan.people
    ]
    tm4_commons.import_commons(plan, folder, identity_module.login_principal())
    studio = Studio(folder, identity_module.login_principal(), max_age=0)
    assert People(studio).find(pid).email == ""
    assert Rights(studio).role_names(Principal(pid)) == ["lead"]


def test_a_role_an_admin_took_away_stays_away_on_a_rerun(commons, login):
    _add_users(commons, **{"Ann Lee": {"permissionLevel": 2, "email": "ann@x.com"}})
    plan = tm4_commons.read_commons(commons)
    tm4_commons.import_commons(plan, commons, identity_module.login_principal())
    studio = Studio(commons, identity_module.login_principal(), max_age=0)
    pid = People(studio).by_name("Ann Lee").id
    assert Rights(studio).role_names(Principal(pid)) == ["lead"]
    Grants(studio).set_role(pid, None)
    studio = Studio(commons, identity_module.login_principal(), max_age=0)
    # Left with no grant, Ann has only the studio's member role.
    before = Rights(studio).role_names(Principal(pid))
    assert "lead" not in before
    tm4_commons.import_commons(plan, commons, identity_module.login_principal())
    studio = Studio(commons, identity_module.login_principal(), max_age=0)
    assert Rights(studio).role_names(Principal(pid)) == before


def test_the_import_reads_the_studio_a_bounded_number_of_times(
    tmp_path, commons, login, monkeypatch
):
    from tik_manager5.engine import Engine

    users = json.loads((commons / "users.json").read_text())
    extra = [f"Artist {n:02d}" for n in range(20)]
    for name in extra:
        users[name] = {"initials": "x", "pass": "secret-hash", "permissionLevel": 1}
    (commons / "users.json").write_text(json.dumps(users))
    plan = tm4_commons.read_commons(commons)
    refreshes = []
    real_refresh = Engine.refresh

    def counting(self, *args, **kwargs):
        refreshes.append(1)
        return real_refresh(self, *args, **kwargs)

    monkeypatch.setattr(Engine, "refresh", counting)
    folder = tmp_path / "studio"
    folder.mkdir()
    logins = {name: f"artist{n:02d}" for n, name in enumerate(extra)}
    done = tm4_commons.import_commons(
        plan, folder, identity_module.login_principal(), logins=logins
    )
    # Its own writes expire its reads; it does not read the store again on every lookup.
    assert len(refreshes) < 15 * len(plan.people)
    people = People(Studio(folder, identity_module.login_principal(), max_age=0))
    for n, name in enumerate(extra):
        person = people.by_login(f"artist{n:02d}")
        assert person.name == name and f"tm4:{name}" in person.aliases
    assert {p["tm4_name"] for p in done["people"]} >= set(extra)
    added = {p["tm4_name"]: p for p in done["people"] if p["tm4_name"] in extra}
    assert {p["state"] for p in added.values()} == {"added"}
    assert all(added[name]["bound_login"] == logins[name] for name in extra)
    assert Rights(people.studio).role_names(Principal("artist07")) == ["artist"]

    # Importing again into the existing studio finds every person it made.
    again = tm4_commons.import_commons(
        plan, folder, identity_module.login_principal(), logins=logins
    )
    assert [p["id"] for p in again["people"]] == [p["id"] for p in done["people"]]
    assert {p["state"] for p in again["people"]} == {"exists"}
    assert len(People(Studio(folder, identity_module.login_principal(), max_age=0)).list()) == (
        len(people.list())
    )


def _import_project(tmp_path, settings):
    project = tmp_path / "proj"
    shutil.copytree(FIXTURES / "clean", project)
    (project / "tikDatabase" / "project_settings.json").write_text(json.dumps(settings))
    out = StringIO()
    meta = tmp_path / "meta"
    code = run_import([str(project), "--metadata-root", str(meta)], out=out)
    assert code in (0, 1)
    return project, meta, out.getvalue()


def test_a_locked_tm4_project_imports_bound_to_its_studio(tmp_path, commons, login):
    from tik_manager5.engine import Engine
    from tik_manager5.engine.auth import AllowAllPolicy

    # Not imported yet: the project says what to do instead of guessing.
    _p, _m, out = _import_project(tmp_path / "a", {"commons_id": "abc123"})
    assert "import it first" in out
    assert main(["studio", "import-tm4", str(commons), "--login", "Arda Kutlu=arda"]) == 0
    UserSettings.load().set("general", "studio_folder", str(commons))
    project, meta, out = _import_project(tmp_path / "b", {"commons_id": "abc123"})
    assert "bound to studio commons and accepted by it" in out
    engine = Engine.open(project, Principal("arda"), AllowAllPolicy(), metadata_root=meta)
    bound = engine.index.value(engine.ctx.project_id(), "studio")
    assert bound["uid"] == Studio(commons, Principal("arda")).uid
    names = tm4_commons.author_names(engine)
    assert names["Arda Kutlu"] == "Arda Kutlu"
    assert names["Admin"] == "unknown (TM4: Admin)"
    assert names["Adam"] == "Adam"


def test_an_unrestricted_tm4_project_is_personal(tmp_path, login):
    from tik_manager5.engine import Engine
    from tik_manager5.engine.auth import AllowAllPolicy

    project, meta, out = _import_project(tmp_path, {})
    assert "unrestricted: imported as a personal project" in out
    engine = Engine.open(project, Principal("arda"), AllowAllPolicy(), metadata_root=meta)
    assert engine.index.value(engine.ctx.project_id(), "studio") is None
