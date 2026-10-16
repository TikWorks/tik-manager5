"""studio.* and the studio lock over the dispatcher (TM5-122)."""

from __future__ import annotations

import shutil

import pytest

from tik_manager5.core.errors import PermissionDenied
from tik_manager5.engine import Principal
from tik_manager5.engine.errors import WrongKind
from tik_manager5.engine.settings import UserSettings
from tik_manager5.sidecar.api import Dispatcher, SidecarApi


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
