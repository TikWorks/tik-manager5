"""TM4 parity for permission levels (TM5-124): a studio in guardrails allows and refuses
exactly what TM4's levels 0-3 did, through a plain engine script, ``tik``, the hub's sidecar
and the DCC bridge, plus TM5's owner rules, scoped grants and the rules that keep a studio
governable."""

from __future__ import annotations

import dataclasses
import time

import pytest

from tik_manager5.cli import main
from tik_manager5.core.errors import PermissionDenied
from tik_manager5.engine import Engine, Principal
from tik_manager5.engine import grants as grants_module
from tik_manager5.engine import identity as identity_module
from tik_manager5.engine.auth import expand
from tik_manager5.engine.grants import Grants
from tik_manager5.engine.identity import apply
from tik_manager5.engine.people import People
from tik_manager5.engine.settings import Studio, UserSettings

from .conftest import FakeSceneHandler
from .test_publishing import _extract

LEVELS = {"obi": "observer", "ann": "artist", "lee": "lead", "ada": "admin"}
LEVEL = {"obi": 0, "ann": 1, "lee": 2, "ada": 3}


@pytest.fixture
def login(monkeypatch):
    state = {"login": "arda"}
    monkeypatch.setattr(identity_module, "os_login", lambda: state["login"])
    return state


@pytest.fixture
def world(tmp_path, login):
    """Studio X in guardrails: Arda founded it; Obi, Ann, Lee and Ada hold TM4's levels."""
    folder = tmp_path / "x_common"
    folder.mkdir()
    studio = Studio.init(folder, "Studio X", Principal("arda", "Arda"))
    UserSettings.load().set("general", "studio_folder", str(folder))
    people = People(studio)
    grants = Grants(studio)
    ids = {}
    for login_name, role in LEVELS.items():
        person = people.add(login_name.title(), logins=[login_name])
        grants.set_role(person.id, role)
        ids[login_name] = person.id
    root = tmp_path / "show"
    root.mkdir()
    owner = Engine.open(root, Principal("arda", "Arda"), host="ws1")
    apply(owner)
    project = owner.create_project("Show")
    assets = owner.create_subproject(project.id, "Assets", "asset")
    hero = owner.create_task(assets.id, "Hero", ["Model"])
    model = next(r for r in owner.index.children(hero.id) if r.kind == "category")
    work = owner.create_work(model.id, "hero", "maya")
    version = owner.new_work_version(work.id, FakeSceneHandler())
    published = owner.publish(version.id, _extract({"main": ("a.abc", b"x")}), "main")
    return {
        "studio": studio,
        "root": root,
        "ids": ids,
        "project": project,
        "assets": assets,
        "hero": hero,
        "model": model,
        "work": work,
        "version": version,
        "published": published,
    }


def _as(world, login, name):
    login["login"] = name
    engine = Engine.open(world["root"], Principal(name), host="ws2")
    apply(engine)
    return engine


def _allowed(call, *args, **kwargs) -> bool:
    try:
        call(*args, **kwargs)
    except PermissionDenied:
        return False
    return True


# What each action needed in TM4 (objects/*.py check_permissions), and what it needs here.
MATRIX = [
    # (name, the lowest TM4 level allowed, the call)
    ("create a work", 1, lambda e, w: e.create_work(w["model"].id, f"w{time.time_ns()}", "maya")),
    ("save a work version", 1, lambda e, w: e.new_work_version(w["work"].id, FakeSceneHandler())),
    (
        "create a subproject",
        2,
        lambda e, w: e.create_subproject(w["project"].id, f"S{time.time_ns()}", "asset"),
    ),
    ("create a task", 2, lambda e, w: e.create_task(w["assets"].id, f"T{time.time_ns()}", [])),
    ("add a category", 2, lambda e, w: e.create_category(w["hero"].id, f"C{time.time_ns()}")),
    ("rename a task", 2, lambda e, w: e.rename(w["hero"].id, f"Hero{time.time_ns()}")),
    ("delete an empty task", 2, None),  # the owner makes it; only the delete is checked
    ("delete someone's work version", 3, lambda e, w: e.delete_version(w["version"].id)),
    ("delete a publish version", 3, lambda e, w: e.delete_version(w["published"].id)),
    ("promote a publish version", 3, lambda e, w: e.promote_publish_version(w["published"].id)),
    ("change a project setting", 3, lambda e, w: e.set_setting("checks", "fps", "block")),
]


@pytest.mark.parametrize("who", list(LEVELS))
def test_tm4_levels_through_a_plain_engine_script(world, login, who):
    engine = _as(world, login, who)
    assert engine.principal.id == world["ids"][who]
    level = LEVEL[who]
    for name, needed, call in MATRIX:
        if name == "delete an empty task":
            # Made by the owner so only the delete is checked.
            owner = _as(world, login, "arda")
            empty = owner.create_task(world["assets"].id, f"E{time.time_ns()}", [])
            engine = _as(world, login, who)
            got = _allowed(engine.delete, empty.id)
        else:
            engine.refresh()
            got = _allowed(call, engine, world)
        assert got == (level >= needed), f"{who} (level {level}): {name}"
        # Undo what changes state the next actions rely on.
        if got and name in ("delete someone's work version", "delete a publish version"):
            owner = _as(world, login, "arda")
            target = world["version" if "work version" in name else "published"].id
            owner.restore_version(target)
        engine = _as(world, login, who)
    # Reading is never refused, even to an observer.
    engine.get(world["work"].id)


def test_owner_rules_let_artists_clean_up_their_own_work(world, login):
    ann = _as(world, login, "ann")
    mine = ann.create_work(world["model"].id, "mine", "maya")
    v1 = ann.new_work_version(mine.id, FakeSceneHandler())
    ann.add_note(v1.id, "my note")  # their own notes
    ann.rename_work(mine.id, "mine_renamed")  # their own work
    ann.delete_version(v1.id)
    ann.restore_version(v1.id)
    ann.delete_work(mine.id)
    with pytest.raises(PermissionDenied, match="needs Lead"):
        ann.add_note(world["version"].id, "not mine")
    with pytest.raises(PermissionDenied, match="needs Admin"):
        ann.delete_work(world["work"].id)


def test_a_lead_on_one_sequence_only(world, login):
    owner = _as(world, login, "arda")
    shots = owner.create_subproject(world["project"].id, "Shots", "sequence")
    sq010 = owner.create_subproject(shots.id, "SQ010", "sequence")
    sq020 = owner.create_subproject(shots.id, "SQ020", "sequence")
    Grants(world["studio"]).set_role(
        world["ids"]["ann"], "lead", scope_id=sq010.id, project_engine=owner
    )
    ann = _as(world, login, "ann")
    ann.create_task(sq010.id, "Layout", [])
    with pytest.raises(PermissionDenied, match="needs Lead"):
        ann.create_task(sq020.id, "Layout", [])
    assert "Artist" in ann.chip() or "Lead" in ann.chip()


def test_a_forged_assignment_gives_no_admin_right(world, login):
    from tik_manager5.core.records import Record

    ann = _as(world, login, "ann")
    forged = Record.new(
        "assignment",
        world["hero"].id,
        world["ids"]["ann"],
        {
            "principal_id": world["ids"]["ann"],
            "task_id": world["hero"].id,
            "capabilities": ["configure", "delete_nonempty", "publish"],
            "inputs": [],
        },
    )
    ann.ctx.write(forged)  # anyone who can write the project folder can do this
    ann.refresh()
    with pytest.raises(PermissionDenied):
        ann.delete(world["hero"].id)
    with pytest.raises(PermissionDenied):
        ann.create_category(world["hero"].id, "Forged")


def test_a_forged_role_definition_gives_no_admin_right(world, login):
    from tik_manager5.core.records import Record
    from tik_manager5.core.settings import field_for
    from tik_manager5.engine.grants import Rights

    ann = _as(world, login, "ann")
    forged = Record.new(
        "annotation",
        world["project"].id,
        world["ids"]["ann"],
        {
            "field": field_for("roles", "artist"),
            "value": {"label": "Artist", "capabilities": ["configure"]},
        },
    )
    ann.ctx.write(forged)  # the project store is writable, so this is no studio role
    ann.refresh()
    caps = Rights(world["studio"], ann).capabilities(ann.principal, world["hero"].id)
    assert "manage_access" not in caps
    assert "delete_nonempty" not in caps
    with pytest.raises(PermissionDenied):
        ann.delete(world["hero"].id)
    with pytest.raises(PermissionDenied):
        ann.create_category(world["hero"].id, "Forged")
    # The resolved settings say so too: the project's role does not apply here.
    item = ann.settings().item("roles", "artist")
    assert item.scopes["project"]["capabilities"] == ["configure"]
    assert item.ignored == ("project",)
    assert (item.source, item.value) == ("default", None)


def test_a_studio_projects_roles_resolve_from_the_studio_only(world, login):
    from tik_manager5.core.settings import field_for

    owner = _as(world, login, "arda")
    world["studio"].set("roles", "supervisor", {"label": "Sup", "capabilities": ["promote"]})
    owner.annotate(
        world["project"].id,
        field_for("roles", "supervisor"),
        {"label": "Sup", "capabilities": ["configure"]},
    )
    item = owner.settings().item("roles", "supervisor")
    assert (item.source, item.value["capabilities"]) == ("studio", ["promote"])
    assert item.ignored == ("project",)
    assert owner.settings().to_dict()["items"][-1]["ignored"] == []


def test_the_rules_that_keep_a_studio_governable(world, login):
    studio = world["studio"]
    ids = world["ids"]
    arda = Studio(studio.folder, Principal("arda", "Arda"), max_age=0)
    grants = Grants(arda)
    founder = grants.owners()
    assert len(founder) == 1
    with pytest.raises(PermissionDenied, match="their own"):
        grants.set_role(founder[0], "admin")  # no self-edit
    with pytest.raises(PermissionDenied, match="last owner"):
        People(Studio(studio.folder, Principal(ids["ada"]), max_age=0)).deactivate(founder[0])
    # An admin may not make owners or admins (no escalation), a lead may not touch roles.
    ada = Grants(Studio(studio.folder, Principal(ids["ada"]), max_age=0))
    with pytest.raises(PermissionDenied, match="only an owner"):
        ada.set_role(ids["lee"], "owner")
    with pytest.raises(PermissionDenied, match="only an owner"):
        ada.set_role(ids["lee"], "admin")
    ada.set_role(ids["obi"], "artist")
    lee = Grants(Studio(studio.folder, Principal(ids["lee"]), max_age=0))
    with pytest.raises(PermissionDenied, match="needs Admin"):
        lee.set_role(ids["obi"], "lead")
    # The owner hands ownership over, then may be removed; the last owner never is.
    grants.set_role(ids["ada"], "owner")
    ada_owner = Grants(Studio(studio.folder, Principal(ids["ada"]), max_age=0))
    founder_grant = next(g for g in ada_owner.list() if g.body.get("principal_id") == founder[0])
    ada_owner.revoke(founder_grant.id)
    assert ada_owner.owners() == [ids["ada"]]
    ada_grant = next(
        g
        for g in grants.list()
        if g.body.get("principal_id") == ids["ada"] and g.body.get("role") == "owner"
    )
    with pytest.raises(PermissionDenied):
        Grants(Studio(studio.folder, Principal(ids["lee"]), max_age=0)).revoke(ada_grant.id)
    # Deactivated people hold nothing.
    People(Studio(studio.folder, Principal(ids["ada"]), max_age=0)).deactivate(ids["lee"])
    lee_engine = _as(world, login, "lee")
    assert lee_engine.principal.id.startswith("login:")  # their login is a newcomer again


def test_recover_owner_is_recorded_and_bannered(world, login):
    studio = world["studio"]
    ids = world["ids"]
    grants = Grants(Studio(studio.folder, Principal("it-admin"), max_age=0))
    grant = grants.recover_owner(ids["lee"], "every owner left", login="it", host="srv")
    assert grant.body["recovery"] == {"os_login": "it", "host": "srv", "reason": "every owner left"}
    assert [g.id for g in grants.recoveries()] == [grant.id]
    lee = Grants(Studio(studio.folder, Principal(ids["lee"]), max_age=0))
    with pytest.raises(PermissionDenied, match="another owner"):
        lee.acknowledge(grant.id)
    Grants(Studio(studio.folder, Principal("arda"), max_age=0)).acknowledge(grant.id)
    assert grants.recoveries() == []


def test_a_project_cannot_lower_the_studio_mode(world, login):
    owner = _as(world, login, "arda")
    owner.set_setting("access", "mode", "open")  # an artist could write this annotation
    ann = _as(world, login, "ann")
    with pytest.raises(PermissionDenied, match="needs Lead"):
        ann.create_task(world["assets"].id, "Sneaky", [])
    # Raising works: enforced makes local engines read-only.
    owner.set_setting("access", "mode", "enforced")
    owner = _as(world, login, "arda")
    with pytest.raises(PermissionDenied, match="enforced"):
        owner.create_task(world["assets"].id, "Late", [])


def test_tm4_levels_through_tik_the_sidecar_and_the_bridge(world, login, capsys):
    from tik_bridge.session import open_engine as bridge_open
    from tik_manager5.sidecar.api import Dispatcher, SidecarApi

    root = str(world["root"])
    for who in LEVELS:
        login["login"] = who
        lead = LEVEL[who] >= 2
        # tik
        code = main(["create", "subproject", root, f"CLI_{who}"])
        assert (code == 0) == lead, who
        capsys.readouterr()
        # the hub's sidecar: access.can says it first, the call agrees
        rpc = Dispatcher(SidecarApi(host="ws3"))
        handle = rpc.call("project.open", {"project_root": root})["handle"]
        checks = [
            {"action": "create_task", "target_id": world["assets"].id},
            {"action": "new_work_version", "target_id": world["work"].id},
            {"action": "promote_publish_version", "target_id": world["published"].id},
        ]
        results = rpc.call("access.can", {"handle": handle, "checks": checks})["results"]
        assert [r["allowed"] for r in results] == [lead, LEVEL[who] >= 1, LEVEL[who] >= 3]
        if not lead:
            assert results[0]["role"] == "Lead" and "Arda" in results[0]["granters"]
        task = {"handle": handle, "parent_id": world["assets"].id, "name": who}
        allowed = _allowed(rpc.call, "create.task", task)
        assert allowed == lead
        # a DCC
        dcc = bridge_open(root)
        saved = _allowed(dcc.new_work_version, world["work"].id, FakeSceneHandler())
        assert saved == (LEVEL[who] >= 1)


def test_a_five_person_studio_takes_under_a_minute_with_no_password(tmp_path, login):
    start = time.monotonic()
    folder = tmp_path / "studio"
    folder.mkdir()
    studio = Studio.init(folder, "Five", Principal("arda", "Arda"))
    people = People(studio)
    grants = Grants(studio)
    for name, role in (("Adam", "artist"), ("Emma", "artist"), ("Lee", "lead"), ("Ada", "admin")):
        grants.set_role(people.add(name, logins=[name.lower()]).id, role)
    assert len(people.list()) == 5 and time.monotonic() - start < 60


def test_promote_needs_supervisor_and_is_attributed(world, login):
    lee = _as(world, login, "lee")  # a lead
    with pytest.raises(PermissionDenied, match="needs Supervisor"):
        lee.promote_publish_version(world["published"].id)
    owner = _as(world, login, "arda")
    Grants(world["studio"]).set_role(world["ids"]["lee"], "supervisor", project_engine=owner)
    lee = _as(world, login, "lee")
    lee.promote_publish_version(world["published"].id, reason="dailies")
    history = lee.index.current(world["published"].parent_id, "promoted")
    assert history.created_by == world["ids"]["lee"]


def test_holders_and_refusals_match_each_persons_capabilities(world, login):
    owner = _as(world, login, "arda")
    shots = owner.create_subproject(world["project"].id, "Shots", "sequence")
    Grants(world["studio"]).set_role(
        world["ids"]["ann"], "lead", scope_id=shots.id, project_engine=owner
    )
    rights = Grants(world["studio"]).rights(owner)
    everyone = People(world["studio"]).list(include_inactive=False)
    for target in (None, world["hero"].id, shots.id):
        for capability in ("create_task", "delete_version", "manage_access"):
            # holders reads the roles and the studio once for everyone: the same answer
            # as asking each person in turn.
            expected = [
                p.name for p in everyone if capability in rights.capabilities(p.principal(), target)
            ]
            assert rights.holders(capability, target) == expected
            refusal = rights.refusal(Principal("obi"), capability, target)
            assert refusal.holders == expected
            assert refusal.granters == rights.holders("manage_access", target)
    # A person found by a login, case-insensitively, through one alias map.
    ann = rights.person_for(world["ids"]["ann"])
    assert rights.person_for("ANN") == ann and rights.person_for("lee").name == "Lee"
    assert rights.person_for("nobody") is None


def test_preview_losses_reads_everyone_once_with_the_same_answer(world, login, monkeypatch):
    owner = _as(world, login, "arda")
    shots = owner.create_subproject(world["project"].id, "Shots", "sequence")
    ids = world["ids"]
    Grants(world["studio"]).set_role(ids["ann"], "lead", scope_id=shots.id, project_engine=owner)
    owner.assign([world["hero"].id], [ids["obi"], ids["lee"]])
    owner.unassign([world["hero"].id], [ids["lee"]])
    project_id = world["project"].id
    rights = Grants(world["studio"]).rights(owner)
    everyone = People(world["studio"]).list(include_inactive=False)
    write = set(grants_module._WRITE_CAPABILITIES)

    def reference(current, mode, roles):
        # Each person in turn, through capabilities: the answer before the shared read.
        out = []
        for person in everyone:
            principal = person.principal()
            before = write if current == "open" else set(rights.capabilities(principal, project_id))
            new_mode = mode or current
            if new_mode == "open":
                after = write
            elif new_mode == "enforced":
                after = set()
            else:
                with monkeypatch.context() as m:
                    if roles is not None:
                        m.setattr(rights, "roles", lambda: roles)
                    after = set(rights.capabilities(principal, project_id))
            lost = sorted((before - after) & write)
            if lost:
                out.append({"id": person.id, "name": person.name, "lost": lost})
        return out

    narrowed = dict(rights.roles())
    narrowed["artist"] = dataclasses.replace(narrowed["artist"], capabilities=expand(["read_meta"]))
    scans = []
    real_records = owner.index.records
    monkeypatch.setattr(
        owner.index, "records", lambda kind=None: scans.append(kind) or real_records(kind)
    )
    for current in ("guardrails", "open"):
        monkeypatch.setattr(rights, "mode", lambda current=current: current)
        for mode in (None, "open", "guardrails", "enforced"):
            expected = reference(current, mode, None)
            scans.clear()
            assert grants_module.preview_losses(rights, mode=mode) == expected
            # One pass over the assignments and the grants, however many people.
            assert scans.count("assignment") == 1 and scans.count("grant") == 1
        expected = reference(current, None, narrowed)
        losses = grants_module.preview_losses(rights, role="artist", capabilities=["read_meta"])
        assert losses == expected
        if current == "guardrails":  # narrowing the artist role costs Ann something
            assert any(row["id"] == ids["ann"] for row in losses)
    # The assignment on Hero counts through the shared read as it does per person.
    rights = Grants(world["studio"]).rights(owner)
    hero = world["hero"].id
    for capability in ("write_work_versions", "submit"):
        assert rights.holders(capability, hero) == [
            p.name for p in everyone if capability in rights.capabilities(p.principal(), hero)
        ]
