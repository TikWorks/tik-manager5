"""The studio lock (TM5-122): projects bound to their studio from both sides, several known
studios per machine, a studio chosen per project, read-only until Locate."""

from __future__ import annotations

import shutil
import types
from pathlib import Path

import pytest

from tik_manager5.engine import Engine
from tik_manager5.engine.errors import InvalidName, ReadOnlyProject, WrongKind
from tik_manager5.engine.grants import Grants
from tik_manager5.engine.settings import Studio, UserSettings, acceptance_id
from tik_manager5.engine.studios import KnownStudio, KnownStudios, take_back

from .conftest import ADAM, ARDA


@pytest.fixture
def studios(tmp_path):
    x_dir, my_dir = tmp_path / "x_common", tmp_path / "my_commons"
    x_dir.mkdir()
    my_dir.mkdir()
    # Open mode: these tests are about the lock, not roles.
    x = Studio.init(x_dir, "Studio X", ARDA, mode="open")
    mine = Studio.init(my_dir, "Mine", ARDA, mode="open")
    x.set("categories", "Groom", {"type": "asset"})
    mine.set("categories", "Doodle", {"type": ""})
    return x, mine


def _project(root, name, **kwargs):
    root.mkdir(parents=True, exist_ok=True)
    engine = Engine.open(root, ARDA, host="ws1")
    engine.create_project(name, **kwargs)
    return engine


def test_creating_a_project_binds_it_from_both_sides(tmp_path, studios):
    x, _mine = studios
    UserSettings.load().set("general", "studio_folder", str(x.folder))
    engine = _project(tmp_path / "show", "Show")
    project_id = engine.ctx.project_id()
    binding = engine.index.value(project_id, "studio")
    assert binding["uid"] == x.uid and binding["name"] == "Studio X"
    assert x.acceptance(project_id).body["project_id"] == project_id
    assert x.acceptance(project_id).id == acceptance_id(project_id)
    choice = engine.studio_choice()
    assert choice.why == "accepted" and choice.studio.uid == x.uid
    assert KnownStudios.load().find(x.uid).folder() == str(x.folder)
    personal = _project(tmp_path / "mine", "Mine", personal=True)
    assert personal.index.value(personal.ctx.project_id(), "studio") is None
    assert personal.studio_choice().why == "default"


def test_one_process_two_studios(tmp_path, studios):
    x, mine = studios
    UserSettings.load().set("general", "studio_folder", str(x.folder))
    x_project = _project(tmp_path / "x_show", "X Show")
    UserSettings.load().set("general", "studio_folder", str(mine.folder))
    own = _project(tmp_path / "own", "Own")
    assert x_project.studio().uid == x.uid and own.studio().uid == mine.uid
    assert "Groom" in x_project.settings().categories()
    assert "Doodle" not in x_project.settings().categories()
    assert "Doodle" in own.settings().categories() and "Groom" not in own.settings().categories()


def test_a_studio_this_machine_does_not_know_makes_the_project_read_only(
    tmp_path, studios, monkeypatch
):
    x, _mine = studios
    UserSettings.load().set("general", "studio_folder", str(x.folder))
    root = tmp_path / "show"
    _project(root, "Show")
    uid = x.uid
    # Another machine: its own settings, and the studio share mounted elsewhere.
    moved = tmp_path / "Z" / "x_common"
    moved.parent.mkdir()
    shutil.move(str(x.folder), str(moved))
    monkeypatch.setenv("TIK_USER_SETTINGS", str(tmp_path / "other" / "settings.json"))
    other = Engine.open(root, ADAM, host="ws2")
    project_id = other.ctx.project_id()
    reason = other.read_only_reason()
    assert "bound to Studio X" in reason and str(tmp_path / "x_common") in reason
    with pytest.raises(ReadOnlyProject, match="Locate studio"):
        other.create_subproject(project_id, "Assets", "asset")
    other.get(project_id)  # reading still works
    wrong = tmp_path / "wrong"
    wrong.mkdir()
    Studio.init(wrong, "Studio Y", ADAM)
    with pytest.raises(WrongKind, match="is Studio Y"):
        other.locate_studio(wrong)
    located = other.locate_studio(moved)
    assert located.uid == uid and other.read_only_reason() == ""
    other.create_subproject(project_id, "Assets", "asset")
    assert KnownStudios.load().find(uid).folder() == str(moved)


def test_the_studio_side_is_the_authority(tmp_path, studios):
    x, _mine = studios
    UserSettings.load().set("general", "studio_folder", str(x.folder))
    engine = _project(tmp_path / "show", "Show")
    project_id = engine.ctx.project_id()
    engine.bind_studio(None)  # an artist deletes the project-side binding
    assert engine.index.value(project_id, "studio") is None
    assert engine.studio_choice(force=True).why == "accepted"
    x.release(project_id)
    engine.bind_studio(x)  # accepting again revives it
    assert engine.studio_choice(force=True).why == "accepted"
    x.release(project_id)
    choice = engine.studio_choice(force=True)
    assert choice.why == "bound" and "unconfirmed" in choice.text()


def test_tik_studio_is_refused_for_another_studio(tmp_path, studios, monkeypatch):
    x, mine = studios
    UserSettings.load().set("general", "studio_folder", str(x.folder))
    engine = _project(tmp_path / "show", "Show")
    monkeypatch.setenv("TIK_STUDIO", str(mine.folder))
    choice = engine.studio_choice(force=True)
    assert choice.studio.uid == x.uid and "TIK_STUDIO" in choice.refused
    UserSettings.load().set("general", "studio_folder", "")
    personal = _project(tmp_path / "p", "P", personal=True)
    assert personal.studio_choice().why == "override"
    assert personal.studio().uid == mine.uid


def test_no_studio_no_binding(tmp_path):
    engine = _project(tmp_path / "show", "Show")
    assert engine.index.value(engine.ctx.project_id(), "studio") is None
    assert engine.studio() is None and engine.studio_choice().why == "none"
    folder = tmp_path / "not_yet"
    folder.mkdir()
    UserSettings.load().set("general", "studio_folder", str(folder))
    other = _project(tmp_path / "other", "Other")  # a folder that is not a studio binds nothing
    assert other.index.value(other.ctx.project_id(), "studio") is None


@pytest.mark.parametrize("name", ["", "   ", None])
def test_a_bad_project_name_writes_nothing_in_the_studio(tmp_path, studios, name):
    x, _mine = studios
    UserSettings.load().set("general", "studio_folder", str(x.folder))
    grants = len(Grants(x).list())
    root = tmp_path / "show"
    root.mkdir()
    engine = Engine.open(root, ARDA, host="ws1")
    with pytest.raises(InvalidName):
        engine.create_project(name)
    assert x.accepted_projects() == []
    assert len(Grants(x).list()) == grants


def test_known_studios_save_through_a_temp_file_of_their_own(tmp_path, monkeypatch):
    target = tmp_path / "studios.json"
    (tmp_path / "studios.json.tmp").mkdir()  # a fixed temp name would be taken
    KnownStudios([KnownStudio("u1", "A")], target).save()
    KnownStudios([KnownStudio("u1", "A"), KnownStudio("u2", "B")], target).save()
    assert [e.uid for e in KnownStudios.load(target).entries] == ["u1", "u2"]
    assert not list(tmp_path.glob(".studios.json.*.tmp"))

    def refuse(src, dst):
        raise OSError("in use")

    monkeypatch.setattr("tik_manager5.engine.studios.os.replace", refuse)
    with pytest.raises(OSError):
        KnownStudios([KnownStudio("u3", "C")], target).save()
    assert not list(tmp_path.glob(".studios.json.*.tmp"))  # no stray temp file
    assert [e.uid for e in KnownStudios.load(target).entries] == ["u1", "u2"]


def test_remembering_an_unchanged_studio_leaves_the_file_alone(tmp_path, studios, monkeypatch):
    x, mine = studios
    target = tmp_path / "known.json"
    minute = ["2026-01-01 10:00"]
    monkeypatch.setattr("tik_manager5.engine.studios.time.strftime", lambda fmt: minute[0])
    KnownStudios.load(target).remember(x)
    stamp = target.stat().st_mtime_ns
    saves = []
    real_save = KnownStudios.save
    monkeypatch.setattr(KnownStudios, "save", lambda self: saves.append(1) or real_save(self))
    KnownStudios.load(target).remember(x)  # same studio, same minute: nothing to write
    assert saves == [] and target.stat().st_mtime_ns == stamp
    KnownStudios.load(target).remember(mine)  # a new studio on top
    assert len(saves) == 1
    KnownStudios.load(target).remember(x)  # back on top
    assert len(saves) == 2
    minute[0] = "2026-01-01 10:01"
    KnownStudios.load(target).remember(x)  # a new last_seen
    assert len(saves) == 3
    assert KnownStudios.load(target).entries[0].last_seen == "2026-01-01 10:01"


def test_an_automatic_choice_does_not_reorder_known_studios(tmp_path, studios, monkeypatch):
    x, mine = studios
    target = tmp_path / "known.json"
    minute = ["2026-01-01 10:00"]
    # Only the studios module's clock: copying a studio below needs the real strftime.
    clock = types.SimpleNamespace(strftime=lambda fmt: minute[0])
    monkeypatch.setattr("tik_manager5.engine.studios.time", clock)
    KnownStudios.load(target).remember(x, touch=False)  # a new studio is still added
    KnownStudios.load(target).remember(mine, touch=False)  # and goes on top
    assert [e.uid for e in KnownStudios.load(target).entries] == [mine.uid, x.uid]
    saves = []
    real_save = KnownStudios.save
    monkeypatch.setattr(KnownStudios, "save", lambda self: saves.append(1) or real_save(self))
    for i in range(10):  # two engines choosing their studios in turn
        minute[0] = f"2026-01-0{1 + i % 2} 10:{i:02d}"
        KnownStudios.load(target).remember(x if i % 2 == 0 else mine, touch=False)
    assert saves == []
    entries = KnownStudios.load(target).entries
    assert [e.uid for e in entries] == [mine.uid, x.uid]
    assert [e.last_seen for e in entries] == ["2026-01-01 10:00"] * 2
    moved = tmp_path / "x_moved"
    shutil.copytree(str(x.folder), str(moved))
    KnownStudios.load(target).remember(Studio(moved, ARDA), touch=False)  # a new folder
    assert len(saves) == 1
    entries = KnownStudios.load(target).entries
    assert [e.uid for e in entries] == [mine.uid, x.uid]
    assert entries[1].folder() == str(moved)


def test_two_engines_on_two_studios_keep_their_cached_choices(tmp_path, studios, monkeypatch):
    x, mine = studios
    UserSettings.load().set("general", "studio_folder", str(x.folder))
    x_project = _project(tmp_path / "x_show", "X Show")
    UserSettings.load().set("general", "studio_folder", str(mine.folder))
    own = _project(tmp_path / "own", "Own")
    UserSettings.load().set("general", "studio_folder", "")
    from tik_manager5.engine import studios as studios_mod

    x_project.studio_choice(force=True)
    own.studio_choice(force=True)
    order = [e.uid for e in KnownStudios.load().entries]
    calls = []
    real_choose = studios_mod.choose_studio
    monkeypatch.setattr(
        studios_mod, "choose_studio", lambda *a, **k: calls.append(1) or real_choose(*a, **k)
    )
    for _ in range(10):
        assert x_project.studio_choice().studio.uid == x.uid
        assert own.studio_choice().studio.uid == mine.uid
    assert calls == []
    assert [e.uid for e in KnownStudios.load().entries] == order


def test_the_studio_choice_is_reused_for_an_accepted_project(tmp_path, studios, monkeypatch):
    x, _mine = studios
    UserSettings.load().set("general", "studio_folder", str(x.folder))
    engine = _project(tmp_path / "show", "Show")
    monkeypatch.setattr("tik_manager5.engine.studios.time.strftime", lambda fmt: "2026-01-01")
    from tik_manager5.engine import studios as studios_mod

    calls = []
    real = studios_mod.choose_studio

    def counting(*args, **kwargs):
        calls.append(1)
        return real(*args, **kwargs)

    monkeypatch.setattr(studios_mod, "choose_studio", counting)
    engine.studio_choice(force=True)
    for _ in range(3):
        assert engine.studio_choice().why == "accepted"
    # The first lookup may still see the file it rewrote itself; after that it is reused.
    assert len(calls) <= 2


def test_tik_studio_is_never_saved_to_the_known_studios(tmp_path, studios, monkeypatch):
    x, _mine = studios
    UserSettings.load().set("general", "studio_folder", str(x.folder))
    engine = _project(tmp_path / "show", "Show")
    assert KnownStudios.load().find(x.uid).folder() == str(x.folder)
    UserSettings.load().set("general", "studio_folder", "")
    mirror = tmp_path / "mirror"
    shutil.copytree(str(x.folder), str(mirror))  # a copy of Studio X: the same uid
    monkeypatch.setenv("TIK_STUDIO", str(mirror))
    choice = engine.studio_choice(force=True)
    assert choice.why == "accepted" and str(choice.studio.folder) == str(mirror)
    assert KnownStudios.load().find(x.uid).folder() == str(x.folder)
    monkeypatch.delenv("TIK_STUDIO")
    assert engine.studio_choice(force=True).studio.folder == x.folder


def test_choosing_a_studio_keeps_one_another_process_added_meanwhile(
    tmp_path, studios, monkeypatch
):
    from tik_manager5.engine.studios import choose_studio

    x, mine = studios
    UserSettings.load().set("general", "studio_folder", str(x.folder))
    engine = _project(tmp_path / "show", "Show")
    for entry in list(KnownStudios.load().entries):
        KnownStudios.load().forget(entry.uid)
    real = Studio.acceptance

    def slow_share(self, project_id):
        # The hub's Locate studio, while this process probes the shares.
        if KnownStudios.load().find(mine.uid) is None:
            KnownStudios.load().remember(mine)
        return real(self, project_id)

    monkeypatch.setattr(Studio, "acceptance", slow_share)
    choice = choose_studio(engine.ctx.project_id(), None, ARDA, "ws1")
    assert choice.why == "accepted" and choice.studio.uid == x.uid
    assert {e.uid for e in KnownStudios.load().entries} == {x.uid, mine.uid}

    # The same through a binding's roots hint.
    for entry in list(KnownStudios.load().entries):
        KnownStudios.load().forget(entry.uid)
    UserSettings.load().set("general", "studio_folder", "")
    monkeypatch.setattr(Studio, "acceptance", lambda self, project_id: None)
    real_is_dir = Path.is_dir
    hint = []

    def slow_is_dir(self):
        if str(self) == str(x.folder) and not hint:
            hint.append(self)
            KnownStudios.load().remember(mine)
        return real_is_dir(self)

    monkeypatch.setattr(Path, "is_dir", slow_is_dir)
    binding = {"uid": x.uid, "name": "Studio X", "roots": {"linux": str(x.folder)}}
    choice = choose_studio(engine.ctx.project_id(), binding, ARDA, "ws1")
    assert choice.why == "bound" and choice.studio.uid == x.uid
    assert {e.uid for e in KnownStudios.load().entries} == {x.uid, mine.uid}


def test_reviving_a_released_project_needs_the_studio_to_allow_it(tmp_path, studios):
    from tik_manager5.core.errors import PermissionDenied

    x, _mine = studios
    UserSettings.load().set("general", "studio_folder", str(x.folder))
    root = tmp_path / "show"
    root.mkdir()
    owner = Engine.open(root, ADAM, host="ws2")
    owner.create_project("Show")  # bound to Studio X while it is open
    project_id = owner.ctx.project_id()
    x.set("access", "mode", "guardrails")
    x.release(project_id)  # the studio admin lets it go
    with pytest.raises(PermissionDenied):
        owner.bind_studio(Studio(x.folder, ADAM))  # its owner cannot take it back alone
    assert x.acceptance(project_id) is None
    admin = Engine.open(root, ARDA, host="ws1")
    admin.bind_studio(x)
    assert x.acceptance(project_id) is not None


def test_what_a_release_changes(tmp_path):
    """TM5-190: the studio's roles, grants and access mode stop; the binding on the project,
    who its people are and the studio's other settings stay."""
    from tik_manager5.engine.identity import resolve
    from tik_manager5.engine.people import People

    folder = tmp_path / "x_common"
    folder.mkdir()
    Studio.init(folder, "Studio X", ARDA, owner_login="arda")
    me = resolve(Studio(folder, ARDA), login="arda").principal
    x = Studio(folder, me, max_age=0)
    jane = People(x).add("Jane Doe", logins=["jane"])
    x.set("categories", "Groom", {"type": "asset"})
    x.set("roles", "super", {"label": "Supervisor", "capabilities": ["review"]})
    UserSettings.load().set("general", "studio_folder", str(folder))
    root = tmp_path / "show"
    root.mkdir()
    Engine.open(root, me, host="ws1").create_project("Show")

    def seen():
        engine = Engine.open(root, jane.principal(), host="ws2")
        project_id = engine.ctx.project_id()
        policy = engine.ctx.policy
        return {
            "mode": policy.mode(),
            "may": policy.allows(engine.principal, "create_structure", project_id),
            "super": "super" in policy.rights().roles(),
            "why": engine.studio_choice().why,
            "groom": "Groom" in engine.settings().categories(),
            "uid": (engine.index.value(project_id, "studio") or {}).get("uid"),
            "me": resolve(engine.studio(), login="jane").principal.id,
        }

    stays = {"groom": True, "uid": x.uid, "me": jane.id}
    assert seen() == {"mode": "guardrails", "may": False, "super": True, "why": "accepted", **stays}
    x.release(x.accepted_projects()[0].body["project_id"])
    assert seen() == {"mode": "open", "may": True, "super": False, "why": "bound", **stays}
    assert x.accepted_projects() == []
    # Taking it back restores all of it, from the studio alone.
    (gone,) = x.released_projects()
    take_back(x, gone.body["project_id"])
    assert seen() == {"mode": "guardrails", "may": False, "super": True, "why": "accepted", **stays}
    assert x.released_projects() == []


def test_taking_back_needs_an_admin_and_no_other_studio(tmp_path, studios):
    from tik_manager5.core.errors import PermissionDenied
    from tik_manager5.engine.errors import StudioNotFound

    x, mine = studios
    UserSettings.load().set("general", "studio_folder", str(x.folder))
    engine = _project(tmp_path / "show", "Show")
    project_id = engine.ctx.project_id()
    with pytest.raises(StudioNotFound):
        mine.take_back(project_id)  # never its project
    x.release(project_id)
    engine.bind_studio(mine)  # another studio has it now
    KnownStudios.load().remember(mine)
    with pytest.raises(WrongKind, match="Mine has accepted this project since"):
        take_back(x, project_id)
    assert x.acceptance(project_id) is None
    mine.release(project_id)
    x.set("access", "mode", "guardrails")
    with pytest.raises(PermissionDenied):
        take_back(Studio(x.folder, ADAM), project_id)
    take_back(x, project_id)
    assert x.acceptance(project_id) is not None


def test_forgetting_a_studio_only_edits_this_machines_list(tmp_path, studios):
    from tik_manager5.engine.errors import StudioNotFound
    from tik_manager5.engine.studios import forget_studio

    x, mine = studios
    KnownStudios.load().remember(x)
    KnownStudios.load().remember(mine)
    UserSettings.load().set("general", "studio_folder", str(mine.folder))
    before = sorted(p.name for p in x.folder.rglob("*"))
    with pytest.raises(WrongKind, match="Mine is your studio folder"):
        forget_studio(mine.uid)
    assert forget_studio(x.uid).name == "Studio X"
    assert [e.uid for e in KnownStudios.load().entries] == [mine.uid]
    assert sorted(p.name for p in x.folder.rglob("*")) == before
    with pytest.raises(StudioNotFound):
        forget_studio(x.uid)
