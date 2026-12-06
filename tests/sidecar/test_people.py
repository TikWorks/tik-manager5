"""access.* and principals.* over the dispatcher (TM5-123)."""

from __future__ import annotations

import pytest

from tik_manager5.core.errors import PermissionDenied
from tik_manager5.engine import identity as identity_module
from tik_manager5.engine.errors import NameCollision
from tik_manager5.sidecar.api import Dispatcher, SidecarApi


@pytest.fixture
def login(monkeypatch):
    state = {"login": "arda"}
    monkeypatch.setattr(identity_module, "os_login", lambda: state["login"])
    return state


@pytest.fixture
def rpc(login):
    """The hub's sidecar: no principal given, so it resolves who acts itself."""
    return Dispatcher(SidecarApi(host="ws1"))


def test_people_and_whoami(rpc, login, tmp_path):
    studio = tmp_path / "x_common"
    studio.mkdir()
    rpc.call("studio.init", {"folder": str(studio), "name": "Studio X"})
    # Whoever makes the studio is its first person, and its owner.
    who = rpc.call("access.whoami", {})
    assert who["identity"]["source"] == "person" and who["mode"] == "guardrails"
    assert who["mode_label"] == "Guardrails: prevents mistakes, not a lock"
    arda = rpc.call("principals.update", {"id": who["principal"]["id"], "name": "Arda Kutlu"})
    assert arda["logins"] == ["arda"]

    adam = rpc.call("principals.create", {"name": "Adam", "initials": "AY"})
    with pytest.raises(NameCollision):
        rpc.call("principals.create", {"name": "adam"})
    rpc.call("principals.bind_login", {"id": adam["id"], "login": "adam"})
    changed = rpc.call("principals.update", {"id": adam["id"], "email": "adam@x.studio"})
    assert changed["email"] == "adam@x.studio" and changed["logins"] == ["adam"]
    names = [p["name"] for p in rpc.call("principals.list", {})["people"]]
    assert names == ["Adam", "Arda Kutlu"]

    jobs = tmp_path / "jobs"
    jobs.mkdir()
    created = rpc.call("project.create", {"parent_folder": str(jobs), "name": "Show"})
    assert created["project"]["created_by"] == arda["id"]
    handle = rpc.call("project.open", {"project_root": created["project_root"]})["handle"]
    who = rpc.call("access.whoami", {"handle": handle})
    assert who["principal"]["id"] == arda["id"] and who["identity"]["source"] == "person"
    assert who["chip"].startswith("Arda Kutlu")

    # A newcomer asks for access; the People page sees them until they are a person.
    login["login"] = "emma"
    theirs = rpc.call("project.open", {"project_root": created["project_root"]})["handle"]
    assert rpc.call("access.whoami", {"handle": theirs})["principal"]["id"] == "login:emma"
    rpc.call("access.request", {"handle": theirs, "message": "I light shots"})
    with pytest.raises(PermissionDenied):
        rpc.call("principals.create", {"handle": theirs, "name": "Emma", "logins": ["emma"]})
    login["login"] = "arda"
    seen = rpc.call("principals.seen", {"handle": handle})["seen"]
    assert seen[0]["login"] == "emma" and seen[0]["requested"]
    emma = rpc.call("principals.create", {"handle": handle, "name": "Emma", "logins": ["emma"]})
    assert rpc.call("principals.seen", {"handle": handle})["seen"] == []
    gone = rpc.call("principals.deactivate", {"id": emma["id"]})
    assert gone["display_name"] == "Emma (inactive)" and not gone["active"]
    assert rpc.call("principals.deactivate", {"id": emma["id"], "reactivate": True})["active"]
    with pytest.raises(PermissionDenied, match="themselves"):
        rpc.call("principals.deactivate", {"id": arda["id"]})


def test_asking_for_someone_else_is_refused_outside_open_mode(rpc, login, tmp_path):
    studio = tmp_path / "x_common"
    studio.mkdir()
    rpc.call("studio.init", {"folder": str(studio), "name": "Studio X"})
    rpc.call(
        "settings.set",
        {"scope": "studio", "section": "access", "key": "mode", "value": "guardrails"},
    )
    jobs = tmp_path / "jobs"
    jobs.mkdir()
    created = rpc.call("project.create", {"parent_folder": str(jobs), "name": "Show"})
    with pytest.raises(PermissionDenied, match="guardrails"):
        rpc.call(
            "project.open",
            {"project_root": created["project_root"], "principal": {"id": "adam", "name": "A"}},
        )


def test_policy_and_startup_principal_are_only_requests(login, tmp_path):
    root = tmp_path / "show"
    root.mkdir()
    api = SidecarApi(host="ws1", requested="adam")
    rpc = Dispatcher(api)
    created = rpc.call("project.create", {"parent_folder": str(tmp_path), "name": "show"})
    assert created["project"]["created_by"] == "adam"  # as project.open below
    with pytest.raises(PermissionDenied, match="access mode"):
        rpc.call("project.open", {"project_root": str(root), "policy": "grants"})
    # No studio, open mode: the request is honoured, and says so.
    handle = rpc.call("project.open", {"project_root": str(root)})["handle"]
    who = rpc.call("access.whoami", {"handle": handle})
    assert who["principal"]["id"] == "adam" and who["identity"]["source"] == "requested"
    assert not who["identity"]["assured"] and who["identity"]["login"] == "arda"
    service = Dispatcher(SidecarApi(host="ws1", service=True))
    assert service.call("project.open", {"project_root": str(root), "policy": "grants"})


def test_grants_preview_and_read_only_settings(rpc, login, tmp_path):
    studio = tmp_path / "x_common"
    studio.mkdir()
    rpc.call("studio.init", {"folder": str(studio), "name": "Studio X"})
    adam = rpc.call("principals.create", {"name": "Adam", "logins": ["adam"]})
    jobs = tmp_path / "jobs"
    jobs.mkdir()
    created = rpc.call("project.create", {"parent_folder": str(jobs), "name": "Show"})
    handle = rpc.call("project.open", {"project_root": created["project_root"]})["handle"]
    listed = rpc.call("grants.list", {"handle": handle})
    assert listed["mode"] == "guardrails" and len(listed["owners"]) == 1
    assert [r["name"] for r in listed["roles"]][:5] == [
        "observer",
        "artist",
        "lead",
        "supervisor",
        "admin",
    ]
    preview = rpc.call("access.preview", {"role": "artist", "capabilities": ["read_meta"]})
    assert preview["losses"] == [
        {"id": adam["id"], "name": "Adam", "lost": ["publish", "write_work_versions"]}
    ]
    made = rpc.call(
        "grants.set_role", {"handle": handle, "principal_id": adam["id"], "role": "lead"}
    )
    assert made["grant"]["role_label"] == "Lead" and made["grant"]["where"] == "Show"
    with pytest.raises(PermissionDenied, match="their own"):
        rpc.call("grants.set_role", {"principal_id": listed["owners"][0], "role": "artist"})

    # Adam may not change studio or project settings: the hub shows them read-only.
    login["login"] = "adam"
    theirs = rpc.call("project.open", {"project_root": created["project_root"]})["handle"]
    settings = rpc.call("settings.get", {"handle": theirs})
    assert settings["can_write"] == {"user": True, "project": False, "studio": False}
    assert settings["managed_by"]["studio"] == ["arda"]
    with pytest.raises(PermissionDenied, match="needs Admin"):
        rpc.call(
            "settings.set",
            {"scope": "studio", "section": "checks", "key": "fps", "value": "block"},
        )
    assert rpc.call("access.whoami", {"handle": theirs})["role"] == "Lead"
    login["login"] = "arda"
    revoked = rpc.call("grants.revoke", {"handle": handle, "id": made["grant"]["id"]})
    assert made["grant"]["id"] not in [g["id"] for g in revoked["grants"]]


def test_plugin_approval_and_history(rpc, login, tmp_path):
    # TM5-125 over the sidecar: plugin files listed, blocked and approved; a record's
    # history.
    studio = tmp_path / "x_common"
    (studio / "plugins").mkdir(parents=True)
    rpc.call("studio.init", {"folder": str(studio), "name": "Studio X"})
    (studio / "plugins" / "naming.py").write_text("x = 1\n")
    jobs = tmp_path / "jobs"
    jobs.mkdir()
    created = rpc.call("project.create", {"parent_folder": str(jobs), "name": "Show"})
    handle = rpc.call("project.open", {"project_root": created["project_root"]})["handle"]

    found = rpc.call("studio.plugins", {"handle": handle})
    assert found["required"] and [f["file"] for f in found["files"]] == ["naming.py"]
    listed = rpc.call("plugins.list", {"handle": handle, "dcc": "maya", "entry_points": False})
    assert [b["source"].endswith("naming.py") for b in listed["blocked"]] == [True]
    approved = rpc.call("studio.approve_plugins", {"handle": handle, "files": found["files"]})
    assert approved["files"][0]["approved"]
    listed = rpc.call("plugins.list", {"handle": handle, "dcc": "maya", "entry_points": False})
    assert listed["blocked"] == []

    project_id = created["project"]["id"]
    rpc.call(
        "annotations.set",
        {"handle": handle, "target_id": project_id, "field": "tag", "value": ["hero"]},
    )
    history = rpc.call("records.history", {"handle": handle, "record_id": project_id})
    assert [h["change"] for h in history["history"]][:1] == ["created"]
    tags = [h for h in history["history"] if h["field"] == "tag"]
    assert tags and tags[0]["by_name"] == "arda" and tags[0]["host"]


def test_import_tm4_commons(rpc, login, tmp_path):
    # TM5-126 over the sidecar: the plan first, then the import with confirmed logins.
    import json
    import shutil
    from pathlib import Path

    commons = tmp_path / "commons"
    shutil.copytree(Path(__file__).parent.parent / "fixtures" / "tm4" / "commons", commons)
    (commons / "management_settings.json").write_text(json.dumps({"commons_id": "abc123"}))
    plan = rpc.call("studio.import_tm4", {"commons": str(commons), "dry_run": True})
    assert plan["commons_id"] == "abc123" and not (commons / ".tik-studio").exists()
    assert {p["tm4_name"]: p["login"] for p in plan["people"]}["Arda Kutlu"] == "arda.kutlu"
    done = rpc.call(
        "studio.import_tm4",
        {"commons": str(commons), "logins": {"Arda Kutlu": "arda", "Adam": "adam"}},
    )
    assert done["made"] and done["studio"]["name"] == "commons"
    states = {p["tm4_name"]: p["state"] for p in done["people"]}
    assert states["Admin"].endswith("(TM4's seeded account)")
    assert states["Arda Kutlu"] == "matched an existing person"
    assert {p["tm4_name"]: p["bound_login"] for p in done["people"]}["Adam"] == "adam"
