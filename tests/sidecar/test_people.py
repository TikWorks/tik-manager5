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
    who = rpc.call("access.whoami", {})
    assert who["identity"]["source"] == "newcomer" and who["principal"]["id"] == "login:arda"
    assert who["mode"] == "open" and who["mode_label"]

    arda = rpc.call("principals.create", {"name": "Arda Kutlu", "logins": ["arda"]})
    anil = rpc.call("principals.create", {"name": "Anil", "initials": "AY"})
    with pytest.raises(NameCollision):
        rpc.call("principals.create", {"name": "anil"})
    rpc.call("principals.bind_login", {"id": anil["id"], "login": "anil"})
    changed = rpc.call("principals.update", {"id": anil["id"], "email": "anil@x.studio"})
    assert changed["email"] == "anil@x.studio" and changed["logins"] == ["anil"]
    names = [p["name"] for p in rpc.call("principals.list", {})["people"]]
    assert names == ["Anil", "Arda Kutlu"]

    jobs = tmp_path / "jobs"
    jobs.mkdir()
    created = rpc.call("project.create", {"parent_folder": str(jobs), "name": "Show"})
    assert created["project"]["created_by"] == arda["id"]
    handle = rpc.call("project.open", {"project_root": created["project_root"]})["handle"]
    who = rpc.call("access.whoami", {"handle": handle})
    assert who["principal"]["id"] == arda["id"] and who["identity"]["source"] == "person"
    assert who["chip"].startswith("Arda Kutlu")

    # A newcomer asks for access; the People page sees them until they are a person.
    login["login"] = "ece"
    theirs = rpc.call("project.open", {"project_root": created["project_root"]})["handle"]
    assert rpc.call("access.whoami", {"handle": theirs})["principal"]["id"] == "login:ece"
    rpc.call("access.request", {"handle": theirs, "message": "I light shots"})
    seen = rpc.call("principals.seen", {"handle": handle})["seen"]
    assert seen[0]["login"] == "ece" and seen[0]["requested"]
    ece = rpc.call("principals.create", {"handle": handle, "name": "Ece", "logins": ["ece"]})
    assert rpc.call("principals.seen", {"handle": handle})["seen"] == []
    gone = rpc.call("principals.deactivate", {"id": ece["id"]})
    assert gone["display_name"] == "Ece (inactive)" and not gone["active"]
    assert rpc.call("principals.deactivate", {"id": ece["id"], "reactivate": True})["active"]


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
            {"project_root": created["project_root"], "principal": {"id": "anil", "name": "A"}},
        )


def test_policy_and_startup_principal_are_only_requests(login, tmp_path):
    root = tmp_path / "show"
    root.mkdir()
    api = SidecarApi(host="ws1", requested="anil")
    rpc = Dispatcher(api)
    rpc.call("project.create", {"parent_folder": str(tmp_path), "name": "show"})
    with pytest.raises(PermissionDenied, match="access mode"):
        rpc.call("project.open", {"project_root": str(root), "policy": "grants"})
    # No studio, open mode: the request is honoured, and says so.
    handle = rpc.call("project.open", {"project_root": str(root)})["handle"]
    who = rpc.call("access.whoami", {"handle": handle})
    assert who["principal"]["id"] == "anil" and who["identity"]["source"] == "requested"
    assert not who["identity"]["assured"] and who["identity"]["login"] == "arda"
    service = Dispatcher(SidecarApi(host="ws1", service=True))
    assert service.call("project.open", {"project_root": str(root), "policy": "grants"})
