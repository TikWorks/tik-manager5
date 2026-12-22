"""studio.* and the studio lock over the dispatcher (TM5-122)."""

from __future__ import annotations

import shutil

import pytest

from tik_manager5.core.errors import PermissionDenied
from tik_manager5.engine import Principal
from tik_manager5.engine.errors import WrongKind
from tik_manager5.engine.settings import UserSettings
from tik_manager5.sidecar.api import Dispatcher, SidecarApi
from tik_manager5.sidecar.errors import InvalidParams


@pytest.fixture
def rpc():
    """Projects in their own folders (FileStore), as the hub opens them."""
    return Dispatcher(SidecarApi(Principal("arda", "Arda"), host="ws1"))


def test_a_new_project_is_bound_and_locate_restores_writing(rpc, tmp_path, monkeypatch):
    studio = tmp_path / "x_common"
    studio.mkdir()
    made = rpc.call("studio.init", {"folder": str(studio), "name": "Studio X"})
    assert UserSettings.load().get("general", "studio_folder") == str(studio)
    assert rpc.call("studio.known", {})["studios"][0]["uid"] == made["uid"]
    jobs = tmp_path / "jobs"
    jobs.mkdir()
    created = rpc.call("project.create", {"parent_folder": str(jobs), "name": "Show"})
    personal = rpc.call(
        "project.create", {"parent_folder": str(jobs), "name": "Mine", "personal": True}
    )
    handle = rpc.call("project.open", {"project_root": created["project_root"]})["handle"]
    shown = rpc.call("studio.show", {"handle": handle})
    assert shown["uid"] == made["uid"] and shown["choice"]["why"] == "accepted"
    own = rpc.call("project.open", {"project_root": personal["project_root"]})["handle"]
    assert rpc.call("studio.show", {"handle": own})["choice"]["why"] == "default"

    # Another machine, the studio mounted somewhere else: read-only until located.
    moved = tmp_path / "Z_x_common"
    shutil.move(str(studio), str(moved))
    monkeypatch.setenv("TIK_USER_SETTINGS", str(tmp_path / "other" / "settings.json"))
    handle = rpc.call("project.open", {"project_root": created["project_root"]})["handle"]
    shown = rpc.call("studio.show", {"handle": handle})
    assert not shown["exists"] and shown["name"] == "Studio X"
    assert "Locate studio" in shown["choice"]["locked"]
    project_id = created["project"]["id"]
    with pytest.raises(PermissionDenied, match="bound to Studio X"):
        rpc.call(
            "create.subproject",
            {
                "handle": handle,
                "parent_id": project_id,
                "name": "Assets",
                "subproject_type": "asset",
            },
        )
    with pytest.raises(WrongKind):
        rpc.call("studio.locate", {"handle": handle, "folder": str(jobs)})
    located = rpc.call("studio.locate", {"handle": handle, "folder": str(moved)})
    assert located["exists"] and located["choice"]["locked"] == ""
    rpc.call(
        "create.subproject",
        {"handle": handle, "parent_id": project_id, "name": "Assets", "subproject_type": "asset"},
    )


def test_projects_release_and_forget(tmp_path, monkeypatch):
    from tik_manager5.engine import identity as identity_module

    login = {"login": "john"}
    monkeypatch.setattr(identity_module, "os_login", lambda: login["login"])
    rpc = Dispatcher(SidecarApi(host="ws1"))  # each call acts as the login
    studio, other = tmp_path / "x_common", tmp_path / "y_common"
    studio.mkdir()
    other.mkdir()
    rpc.call("studio.init", {"folder": str(studio), "name": "Studio X"})
    y = rpc.call("studio.init", {"folder": str(other), "name": "Studio Y"})
    rpc.call("principals.create", {"name": "Jane Doe", "logins": ["jane"]})
    assert rpc.call("studio.projects", {})["projects"] == []
    jobs = tmp_path / "jobs"
    jobs.mkdir()
    created = rpc.call("project.create", {"parent_folder": str(jobs), "name": "Show"})
    project_id = created["project"]["id"]
    handle = rpc.call("project.open", {"project_root": created["project_root"]})["handle"]

    login["login"] = "jane"
    listed = rpc.call("studio.projects", {"folder": str(studio), "handle": handle})
    assert [p["name"] for p in listed["projects"]] == ["Show"]
    assert listed["projects"][0]["folder"] == created["project_root"]
    assert not listed["can_release"] and "needs Admin" in listed["reason"]
    with pytest.raises(PermissionDenied, match="needs Admin"):
        rpc.call("studio.release", {"project_id": project_id})

    login["login"] = "john"
    assert rpc.call("studio.projects", {"handle": handle})["can_release"]
    assert rpc.call("access.whoami", {"handle": handle})["mode"] == "guardrails"
    with pytest.raises(InvalidParams, match="has no project"):
        rpc.call("studio.release", {"project_id": handle})
    left = rpc.call("studio.release", {"folder": str(studio), "project_id": project_id})
    assert left["projects"] == [] and left["can_release"]
    assert [p["id"] for p in left["released"]] == [project_id]
    # The open project knows at once.
    assert rpc.call("access.whoami", {"handle": handle})["mode"] == "open"
    assert rpc.call("studio.show", {"handle": handle})["choice"]["why"] == "bound"

    login["login"] = "jane"
    with pytest.raises(PermissionDenied, match="needs Admin"):
        rpc.call("studio.take_back", {"project_id": project_id})
    login["login"] = "john"
    back = rpc.call("studio.take_back", {"folder": str(studio), "project_id": project_id})
    assert [p["id"] for p in back["projects"]] == [project_id] and back["released"] == []
    assert rpc.call("access.whoami", {"handle": handle})["mode"] == "guardrails"
    with pytest.raises(InvalidParams, match="has not released"):
        rpc.call("studio.take_back", {"project_id": project_id})

    known = {s["name"]: s for s in rpc.call("studio.known", {})["studios"]}
    assert known["Studio X"]["default"] and not known["Studio Y"]["default"]
    with pytest.raises(WrongKind, match="your studio folder"):
        rpc.call("studio.forget", {"uid": known["Studio X"]["uid"]})
    after = rpc.call("studio.forget", {"uid": y["uid"]})["studios"]
    assert [s["name"] for s in after] == ["Studio X"] and (other / ".tik-studio").is_dir()
