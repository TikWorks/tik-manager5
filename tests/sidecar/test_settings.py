"""settings.get / settings.set / settings.apply over the dispatcher."""

from __future__ import annotations

import json

import pytest

from tests.grant_helper import grant
from tik_manager5.core.errors import PermissionDenied
from tik_manager5.core.settings import InvalidSetting
from tik_manager5.engine.errors import StudioNotFound
from tik_manager5.engine.settings import UserSettings
from tik_manager5.sidecar import errors as codes
from tik_manager5.sidecar.errors import InvalidParams, error_for


def _items(resolved):
    return {(i["section"], i["key"]): i for i in resolved["items"]}


def test_without_a_project_user_and_studio_settings_work(rpc, tmp_path):
    studio = tmp_path / "studio"
    studio.mkdir()
    got = rpc.call("settings.get", {})
    assert got["where"]["project"] is None and got["where"]["studio"] is None
    assert [s["name"] for s in got["sections"]] == [
        "general",
        "viewers",
        "projects",
        "paths",
        "preview",
        "checks",
        "publish",
        "review",
        "categories",
        "metadata",
        "access",
        "roles",
        "plugin_approval",
        "plugins",
        "launch",
        "local_cache",
        "localization",
        "updates",
        "help",
    ]

    with pytest.raises(InvalidParams, match="no studio folder"):
        rpc.call(
            "settings.set",
            {"scope": "studio", "section": "preview", "key": "codec", "value": "h265"},
        )
    got = rpc.call(
        "settings.set",
        {"scope": "user", "section": "general", "key": "studio_folder", "value": str(studio)},
    )
    where = got["where"]["studio"]
    assert (where["folder"], where["exists"], where["reachable"]) == (str(studio), False, True)
    # Writing to a folder that is not a studio yet creates nothing (TM5-121).
    with pytest.raises(StudioNotFound):
        rpc.call(
            "settings.set",
            {"scope": "studio", "section": "preview", "key": "codec", "value": "h264"},
        )
    assert list(studio.iterdir()) == []
    made = rpc.call("studio.init", {"folder": str(studio), "name": "Studio X"})
    assert made["exists"] and made["name"] == "Studio X" and len(made["short_uid"]) == 6
    assert rpc.call("studio.show", {}) == made
    got = rpc.call(
        "settings.set",
        {"scope": "studio", "section": "preview", "key": "codec", "value": "h264"},
    )
    codec = _items(got)[("preview", "codec")]
    assert (codec["value"], codec["source"], codec["text"]) == ("h264", "studio", "h264")
    assert UserSettings.load().get("general", "studio_folder") == str(studio)
    json.dumps(got)


def test_project_settings_need_a_project_and_inherit(rpc, opened, tmp_path):
    with pytest.raises(InvalidParams, match="open project"):
        rpc.call(
            "settings.set",
            {"scope": "project", "section": "preview", "key": "codec", "value": "h264"},
        )
    c = opened["call"]
    got = c(
        "settings.apply",
        changes=[
            {"scope": "project", "section": "preview", "key": "codec", "value": "h264"},
            {
                "scope": "project",
                "section": "categories",
                "key": "Groom",
                "value": {"type": "asset"},
            },
            {"scope": "user", "section": "viewers", "key": "usd_viewer", "value": "usdview"},
        ],
    )
    items = _items(got)
    assert items[("preview", "codec")]["source"] == "project"
    assert items[("categories", "Groom")]["value"] == {"type": "asset", "archived": False}
    assert items[("viewers", "usd_viewer")]["value"] == "usdview"
    assert got["where"]["project"]["name"] == "Demo"

    got = c("settings.set", scope="project", section="preview", key="codec", value=None)
    assert _items(got)[("preview", "codec")]["source"] == "default"


def test_refused_values_and_scopes(opened):
    c = opened["call"]
    with pytest.raises(InvalidSetting) as info:
        c("settings.set", scope="project", section="preview", key="format", value="gif")
    assert error_for(info.value)["code"] == codes.INVALID_VALUE
    with pytest.raises(InvalidSetting, match="not the project"):
        c("settings.set", scope="project", section="viewers", key="usd_viewer", value="x")
    with pytest.raises(InvalidParams):
        c("settings.apply", changes=[{"scope": "project", "section": "preview"}])
    with pytest.raises(InvalidParams):
        c("settings.set", scope="everyone", section="preview", key="codec", value="x")


def test_project_settings_need_configure(api, backend, tmp_path, opened):
    from tik_manager5.engine import Principal
    from tik_manager5.sidecar.api import Dispatcher, SidecarApi
    from tik_manager5.store.memory import MemoryStore

    engine = api.project(opened["handle"]).engine
    project = opened["project"]["id"]
    engine.create_principal(project, "Adam")
    grant(engine, project, "adam", project, ["read_meta"])
    adam_api = SidecarApi(
        Principal("adam", "Adam"),
        store_factory=lambda root, actor: MemoryStore(actor, backend),
        host="ws2",
    )
    adam = Dispatcher(adam_api)
    handle = adam.call("project.open", {"project_root": str(tmp_path), "policy": "grants"})[
        "handle"
    ]
    assert _items(adam.call("settings.get", {"handle": handle}))
    with pytest.raises(PermissionDenied):
        adam.call(
            "settings.set",
            {
                "handle": handle,
                "scope": "project",
                "section": "preview",
                "key": "codec",
                "value": "h264",
            },
        )


def test_a_category_carries_its_publish(opened):
    c = opened["call"]
    value = {
        "type": "asset",
        "label": " Rigging ",
        "description": "Rigs for animation",
        "validations": ["forbidden_nodes", "ngons", "ngons"],
        "extracts": ["source"],
        "settings": {"ngons": {}, "alembic": {"Animation": {"sub_steps": 4}}},
    }
    got = c("settings.set", scope="project", section="categories", key="Rig", value=value)
    assert _items(got)[("categories", "Rig")]["value"] == {
        "type": "asset",
        "archived": False,
        "label": "Rigging",
        "description": "Rigs for animation",
        "validations": ["forbidden_nodes", "ngons"],
        "extracts": ["source"],
        "settings": {"alembic": {"Animation": {"sub_steps": 4}}},
    }
    with pytest.raises(InvalidSetting, match="settings must be an object"):
        c(
            "settings.set",
            scope="project",
            section="categories",
            key="Rig",
            value={"type": "asset", "settings": {"ngons": 3}},
        )
    default = _items(c("settings.get"))[("categories", "Model")]["value"]
    assert default["validations"][0] == "forbidden_nodes" and default["extracts"] == [
        "source",
        "alembic",
    ]


def test_localize_path_through_the_path_roots(rpc, tmp_path):
    rpc.call(
        "settings.set",
        {"scope": "user", "section": "paths", "key": "windows", "value": "P:/Projects"},
    )
    for system in ("linux", "darwin"):
        rpc.call(
            "settings.set",
            {"scope": "user", "section": "paths", "key": system, "value": str(tmp_path)},
        )
    (tmp_path / "show").mkdir()
    got = rpc.call("settings.localize_path", {"path": "p:\\projects\\show"})
    if got["local_root"] == str(tmp_path):  # this machine is Linux or macOS
        assert got == {"path": f"{tmp_path}/show", "exists": True, "local_root": str(tmp_path)}
    unknown = rpc.call("settings.localize_path", {"path": "/elsewhere/show"})
    assert unknown["path"] == "/elsewhere/show" and not unknown["exists"]


def test_studio_methods(rpc, tmp_path):
    missing = tmp_path / "typo"
    with pytest.raises(StudioNotFound) as caught:
        rpc.call("studio.init", {"folder": str(missing), "name": "Studio X"})
    assert error_for(caught.value)["code"] == codes.STUDIO_NOT_FOUND
    assert error_for(caught.value)["data"]["folder"] == str(missing)
    assert not missing.exists()
    folder = tmp_path / "studio"
    folder.mkdir()
    made = rpc.call(
        "studio.init", {"folder": str(folder), "name": "Studio X", "use_as_default": False}
    )
    assert UserSettings.load().get("general", "studio_folder", "") == ""
    assert rpc.call("studio.show", {}) is None
    renamed = rpc.call("studio.rename", {"folder": str(folder), "name": "Studio Ex"})
    assert (renamed["name"], renamed["uid"]) == ("Studio Ex", made["uid"])
    assert rpc.call("studio.show", {"folder": str(folder)})["name"] == "Studio Ex"
