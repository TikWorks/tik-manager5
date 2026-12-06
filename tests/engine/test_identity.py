"""One identity resolver (TM5-123): the OS login from the process token, studio people with
stable ids, newcomers, requests honoured only where the access mode allows them, and the same
person id from the hub's sidecar, ``tik`` and a DCC."""

from __future__ import annotations

import os
import socket

import pytest

from tik_manager5.cli import main
from tik_manager5.engine import Engine, Principal
from tik_manager5.engine import identity as identity_module
from tik_manager5.engine.access import request_access, seen_not_in_studio
from tik_manager5.engine.errors import NameCollision
from tik_manager5.engine.identity import IdentityRefused, apply, host_name, os_login, resolve
from tik_manager5.engine.people import People
from tik_manager5.engine.settings import Studio, UserSettings

from .conftest import ARDA, FakeSceneHandler


@pytest.fixture
def studio(tmp_path):
    folder = tmp_path / "x_common"
    folder.mkdir()
    studio = Studio.init(folder, "Studio X", ARDA)
    UserSettings.load().set("general", "studio_folder", str(folder))
    return studio


@pytest.fixture
def login(monkeypatch):
    """Pretend the process token says ``adam`` (a test cannot change its real login)."""
    state = {"login": "adam"}
    monkeypatch.setattr(identity_module, "os_login", lambda: state["login"])
    return state


def _project(root, principal=ARDA, **kwargs):
    root.mkdir(parents=True, exist_ok=True)
    engine = Engine.open(root, principal, host="ws1")
    engine.create_project(root.name, **kwargs)
    return engine


@pytest.mark.skipif(os.name == "nt", reason="reads the POSIX account database")
def test_the_login_comes_from_the_process_token_not_the_environment(monkeypatch):
    import pwd

    for name in ("USERNAME", "USER", "LOGNAME", "TIK_USER"):
        monkeypatch.setenv(name, "mallory")
    real = pwd.getpwuid(os.geteuid()).pw_name.casefold()
    assert os_login() == real and real != "mallory"
    monkeypatch.setattr(socket, "gethostname", lambda: "WS1.studio.local")
    assert host_name() == "WS1"


def test_people_are_unique_bound_renamed_and_deactivated(studio):
    people = People(studio)
    adam = people.add("Adam Young", logins=["Adam", "STUDIOX\\adam"], initials="AY")
    assert list(adam.logins) == ["adam", "studiox\\adam"] and people.by_login("ADAM").id == adam.id
    with pytest.raises(NameCollision):
        people.add("adam young")
    with pytest.raises(NameCollision):
        people.add("Someone", logins=["adam"])
    emma = people.add("Emma")
    people.bind_login(emma.id, "emma")
    assert people.lookup("emma").id == emma.id
    renamed = people.rename(adam.id, "Adam Y.")
    assert renamed.id == adam.id and people.lookup("Adam Y.").id == adam.id
    gone = people.deactivate(adam.id)
    assert not gone.active and gone.display_name == "Adam Y. (inactive)"
    assert people.by_login("adam") is None
    assert people.get(adam.id).display_name == "Adam Y. (inactive)"
    assert people.reactivate(adam.id).active
    assert not people.unbind_login(emma.id, "emma").logins
    # Arda founded the studio: a person with the owner grant (decision 0013).
    assert [p.name for p in people.list()] == ["Adam Y.", "Arda", "Emma"]


def test_resolve_person_newcomer_login_and_requests(studio):
    people = People(studio)
    adam = people.add("Adam", logins=["adam"])
    farm = people.add("Farm", logins=["farmsvc"], principal_type="service")

    assert resolve(None, login="adam", host="ws1").source == "login"
    assert resolve(None, login="adam", host="ws1").principal.id == "adam"
    found = resolve(studio, login="ADAM", host="ws1")
    assert found.source == "person" and found.principal.id == adam.id and found.assured
    assert found.principal.is_me("adam") and found.studio_uid == studio.uid
    new = resolve(studio, login="emma", host="ws1")
    assert new.source == "newcomer" and new.principal.id == "login:emma"

    # A request is honoured in open mode only, and never silently.
    honoured = resolve(studio, requested="Adam", login="emma", host="ws1")
    assert honoured.source == "requested" and not honoured.assured
    assert honoured.principal.id == adam.id
    with pytest.raises(IdentityRefused, match="(?i)you act as your login \\(emma\\)"):
        resolve(studio, requested="Adam", login="emma", mode="guardrails", service=False)
    with pytest.raises(IdentityRefused):
        resolve(None, requested="adam", login="emma", mode="enforced", service=False)
    # Asking to be who you are is fine everywhere.
    assert resolve(studio, requested="adam", login="adam", mode="enforced").source == "person"
    for asked in ("emma", "EMMA", "login:emma"):
        for mode in ("open", "guardrails", "enforced"):
            own = resolve(studio, requested=asked, login="emma", mode=mode, service=False)
            assert own.source == "newcomer" and own.principal.id == "login:emma" and own.assured
    # A service person may act for someone (the farm), and says so.
    acting = resolve(studio, requested="Adam", login="farmsvc", mode="enforced", service=True)
    assert acting.principal.id == adam.id and acting.acting_for == farm.id
    with pytest.raises(IdentityRefused):
        resolve(studio, requested="Adam", login="farmsvc", mode="enforced", service=False)


def test_a_project_s_access_mode_decides_whether_tik_user_counts(tmp_path, studio, login):
    engine = _project(tmp_path / "show")
    studio.set("access", "mode", "guardrails")
    other = Engine.open(engine.project_root, ARDA, host="ws1")
    with pytest.raises(IdentityRefused):
        apply(other, requested="arda", service=False)
    studio.set("access", "mode", "open")
    other = Engine.open(engine.project_root, ARDA, host="ws1")
    assert apply(other, requested="arda", service=False).source == "requested"
    # An honoured request is never silent: the record says which login asked.
    made = other.create_subproject(other.ctx.project_id(), "Assets", "asset")
    assert made.created_by == People(studio).lookup("arda").id  # the founder, by alias
    stored = other.store.get_record(made.id).meta["identity"]
    assert stored == {"login": "adam", "host": "ws1", "source": "requested"}


def test_the_same_person_from_the_sidecar_the_cli_and_a_dcc(tmp_path, studio, login, capsys):
    from tik_bridge.session import open_engine as bridge_open
    from tik_manager5.commands._common import open_engine as cli_open
    from tik_manager5.engine.grants import Grants
    from tik_manager5.sidecar.api import SidecarApi

    adam = People(studio).add("Adam", logins=["adam"])
    Grants(studio).set_role(adam.id, "lead")  # leads create structure (TM4 level 2)
    root = tmp_path / "show"
    _project(root)
    api = SidecarApi(host=host_name())
    sidecar = api.open(root).engine
    cli = cli_open(root)
    dcc = bridge_open(str(root))
    for engine in (sidecar, cli, dcc):
        assert engine.principal.id == adam.id
        assert engine.store.actor == f"{adam.id}@{host_name()}"
        assert engine.identity.source == "person"
    assert main(["create", "subproject", str(root), "Assets"]) == 0
    capsys.readouterr()
    fresh = cli_open(root)
    project_id = fresh.ctx.project_id()
    assets = next(r for r in fresh.index.children(project_id) if r.body.get("name") == "Assets")
    assert assets.created_by == adam.id
    # TIK_USER does not let another login become Adam once the studio guards changes.
    studio.set("access", "mode", "guardrails")
    login["login"] = "emma"
    assert main(["create", "subproject", str(root), "Shots", "--user", adam.id]) == 1
    assert "guardrails" in capsys.readouterr().err


def test_work_saved_before_someone_became_a_person_stays_theirs(tmp_path, studio, login):
    root = tmp_path / "show"
    engine = _project(root)
    project_id = engine.ctx.project_id()
    assets = engine.create_subproject(project_id, "Assets", "asset")
    task = engine.create_task(assets.id, "Hero", ["Model"])
    category = next(r for r in engine.index.children(task.id) if r.kind == "category")
    work = engine.create_work(category.id, "hero", "maya")
    # Before TM5: a bare login. Then a newcomer, before an admin added them.
    old = Engine.open(root, Principal("Adam", "Adam"), host="ws2")
    first = old.new_work_version(work.id, FakeSceneHandler())
    newcomer = Engine.open(root, ARDA, host="ws2")
    apply(newcomer)
    assert newcomer.principal.id == "login:adam"
    second = newcomer.new_work_version(work.id, FakeSceneHandler())
    request_access(newcomer, "I model the hero")
    seen = {s["id"]: s for s in seen_not_in_studio(engine)}
    assert seen["login:adam"]["requested"] and seen["login:adam"]["message"] == "I model the hero"
    assert "Adam" in seen

    adam = People(studio).add("Adam", logins=["adam"])
    person = Engine.open(root, ARDA, host="ws2")
    apply(person)
    assert person.principal.id == adam.id
    person.save(first.id, FakeSceneHandler())
    person.save(second.id, FakeSceneHandler())
    left = {s["id"] for s in seen_not_in_studio(Engine.open(root, ARDA, host="ws1"))}
    assert "login:adam" not in left and "Adam" not in left
