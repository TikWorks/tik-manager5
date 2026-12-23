"""Settings at user, project and studio scope (decision 0011).

Every test runs on both index implementations (the ``index_kind`` fixture).
"""

from __future__ import annotations

import json

import pytest

from tests.grant_helper import grant
from tik_manager5.core import settings as st
from tik_manager5.core.errors import PermissionDenied
from tik_manager5.engine import Engine, GrantPolicy, actor_for
from tik_manager5.engine.errors import InvalidMetadata, WrongKind
from tik_manager5.engine.settings import (
    STUDIO_RECORD_ID,
    Studio,
    UserSettings,
    resolve,
    studio_folder,
    user_settings_path,
)
from tik_manager5.store.memory import MemoryStore

from .conftest import ADAM, ARDA


@pytest.fixture
def studio_dir(tmp_path_factory):
    """A studio folder the user picked in their settings (a studio made on purpose)."""
    folder = tmp_path_factory.mktemp("studio")
    UserSettings.load().set("general", "studio_folder", str(folder))
    Studio.init(folder, "Studio X", ARDA, host="ws1")
    return folder


# Declarations and checks -------------------------------------------------------------------
def test_fields_name_a_section_and_a_key():
    assert st.field_for("preview", "codec") == "setting.preview.codec"
    assert st.split_field("setting.categories.Look.Dev") == ("categories", "Look.Dev")
    assert st.split_field("setting.preview") is None
    assert st.split_field("metadata.fps") is None
    with pytest.raises(st.InvalidSetting):
        st.field_for("nope", "x")


def test_values_are_checked_by_their_declaration_and_scope():
    assert st.check_value("preview", "thumbnail_resolution", [320, 180.0], "project") == [320, 180]
    assert st.check_value("preview", "format", "image", "studio") == "image"
    with pytest.raises(st.InvalidSetting, match="one of"):
        st.check_value("preview", "format", "gif", "project")
    with pytest.raises(st.InvalidSetting, match="no setting"):
        st.check_value("preview", "made_up", 1, "project")
    # Viewers are this person's; preview settings are the project's or the studio's.
    with pytest.raises(st.InvalidSetting, match="not the project"):
        st.check_value("viewers", "usd_viewer", "usdview", "project")
    with pytest.raises(st.InvalidSetting, match="not the user"):
        st.check_value("preview", "codec", "h264", "user")


def test_definitions_are_checked():
    assert st.check_value("categories", "Groom", {"type": "asset"}, "studio") == {
        "type": "asset",
        "archived": False,
    }
    with pytest.raises(st.InvalidSetting, match="type"):
        st.check_value("categories", "Groom", {"type": "fx"}, "studio")
    with pytest.raises(st.InvalidSetting):
        st.check_value("categories", "Bad/Name", {"type": ""}, "studio")
    # Ticked by default is what leaving it out means, so only "not ticked" is stored (TM5-194).
    unticked = {"type": "asset", "archived": False, "ticked": False}
    assert st.check_value("categories", "Groom", unticked, "studio") == unticked
    assert "ticked" not in st.check_value("categories", "Groom", {"ticked": True}, "studio")
    with pytest.raises(st.InvalidSetting, match="ticked"):
        st.check_value("categories", "Groom", {"ticked": "no"}, "studio")
    combo = {"type": "combo", "enum": ["day", "night"], "default": "day"}
    assert st.check_value("metadata", "look", combo, "project") == combo
    with pytest.raises(st.InvalidSetting, match="choices"):
        st.check_value("metadata", "look", {"type": "combo"}, "project")
    with pytest.raises(st.InvalidSetting, match="default"):
        st.check_value("metadata", "frames", {"type": "integer", "default": "x"}, "project")


# User --------------------------------------------------------------------------------------
def test_user_settings_round_trip_and_drop_bad_values(tmp_path):
    path = tmp_path / "settings.json"
    user = UserSettings.load(path)
    user.set("viewers", "usd_viewer", "/opt/usd/bin/usdview")
    user.set("general", "studio_folder", "/mnt/studio")
    assert UserSettings.load(path).get("viewers", "usd_viewer") == "/opt/usd/bin/usdview"
    user.unset("viewers", "usd_viewer")
    assert UserSettings.load(path).get("viewers", "usd_viewer") is None

    path.write_text(json.dumps({"viewers": {"usd_viewer": 3}, "preview": {"codec": "x"}}))
    assert UserSettings.load(path).values == {}
    assert user_settings_path().name == "settings.json"
    assert studio_folder(UserSettings.load(path)) is None


def test_user_settings_keep_what_this_build_does_not_know(tmp_path):
    # A newer build sharing the file wrote a section, a key and a value this one rejects.
    path = tmp_path / "settings.json"
    newer = {
        "future_section": {"a": 1},
        "general": {"future_key": True},
        "viewers": {"usd_viewer": 3},
    }
    path.write_text(json.dumps(newer))
    user = UserSettings.load(path)
    assert user.values == {} and user.get("general", "future_key") is None
    user.set("general", "studio_folder", "/mnt/studio")
    on_disk = json.loads(path.read_text())
    assert on_disk == {**newer, "general": {"future_key": True, "studio_folder": "/mnt/studio"}}
    assert UserSettings.load(path).values == {"general": {"studio_folder": "/mnt/studio"}}
    user.unset("general", "studio_folder")
    assert json.loads(path.read_text()) == newer


def test_studio_folder_falls_back_to_the_environment(monkeypatch, tmp_path):
    monkeypatch.setenv("TIK_STUDIO", str(tmp_path))
    assert studio_folder() == tmp_path
    UserSettings.load().set("general", "studio_folder", str(tmp_path / "mine"))
    assert studio_folder() == tmp_path / "mine"


# Project -----------------------------------------------------------------------------------
def test_a_project_setting_is_an_annotation_and_unsetting_inherits(engine, shot):
    item = engine.settings().item("preview", "codec")
    assert (item.value, item.source) == ("h264", "default")

    ann = engine.set_setting("preview", "codec", "prores")
    assert (ann.kind, ann.parent_id, ann.body["field"]) == (
        "annotation",
        shot["project"].id,
        "setting.preview.codec",
    )
    item = engine.settings().item("preview", "codec")
    assert (item.value, item.source, item.scopes) == ("prores", "project", {"project": "prores"})

    engine.set_setting("preview", "codec", None)
    assert engine.settings().item("preview", "codec").source == "default"
    with pytest.raises(st.InvalidSetting):
        engine.set_setting("preview", "crf_value", "high")
    with pytest.raises(st.InvalidSetting):
        engine.set_setting("preview", "codec", "png")  # TM4's value did nothing


def test_preview_keys_say_which_dccs_use_them():
    keys = {k.key: k for k in st.section("preview").keys}
    assert keys["display_film_gate"].dccs == ("maya",)
    assert keys["display_film_gate"].to_dict()["dccs"] == ["maya"]
    assert keys["codec"].dccs == () and "dccs" not in keys["crf_value"].to_dict()


def test_settings_live_on_the_project_or_the_studio_only(engine, shot):
    with pytest.raises(WrongKind):
        engine.annotate(shot["task"].id, "setting.preview.codec", "h264")


def test_setting_needs_configure(make_engine, engine, shot):
    p = shot["project"].id
    engine.create_principal(p, "Adam")
    grant(engine, p, ADAM.id, p, ["read_meta", "publish"])
    adam = make_engine(ADAM, policy=GrantPolicy(engine.store))
    with pytest.raises(PermissionDenied):
        adam.set_setting("preview", "codec", "h264")


def test_concurrent_project_settings_are_flagged(make_engine, engine, shot):
    other = make_engine(ADAM)
    other.refresh()
    with pytest.MonkeyPatch.context() as offline:
        for eng in (engine, other):  # neither sees the other's change
            offline.setattr(eng.ctx.index, "refresh", lambda: None)
        engine.set_setting("preview", "codec", "h264")
        other.set_setting("preview", "codec", "prores")
    engine.refresh()
    item = engine.settings().item("preview", "codec")
    assert item.conflicted == ("project",)
    engine.set_setting("preview", "codec", item.value)  # seen both: settled
    assert engine.settings().item("preview", "codec").conflicted == ()


def test_thumbnails_follow_the_preview_setting(engine, shot):
    assert engine.work_versions.thumbnail_resolution() == (220, 124)
    engine.set_setting("preview", "thumbnail_resolution", [480, 270])
    assert engine.work_versions.thumbnail_resolution() == (480, 270)


# Studio ------------------------------------------------------------------------------------
def test_the_studio_is_a_store_of_its_own_with_one_record(tmp_path):
    folder = tmp_path / "studio"
    folder.mkdir()
    first = Studio(folder, ARDA, host="ws1")
    second = Studio(folder, ADAM, host="ws2")
    assert first.values("preview") == {} and not first.exists
    a = first.create("Studio X")
    b = second.create("Studio Y")  # already a studio: nothing changes
    assert a.id == b.id == STUDIO_RECORD_ID and a.kind == "studio"
    assert second.name == "Studio X" and first.uid == second.uid
    assert (folder / ".tik-studio").is_dir()
    assert not (folder / ".tik").exists()  # not a project
    second.set("preview", "codec", "h264")
    first.max_age = 0
    assert first.values("preview") == {"codec": "h264"}
    with pytest.raises(st.InvalidSetting):
        first.set("general", "user_templates", "/mine")  # the user's own only
    first.set("viewers", "usd_viewer", "usdview")  # everyone's default viewer (TM5-172)


def test_a_project_inherits_the_studio_and_overrides_it(studio_dir, engine, shot):
    studio = engine.studio()
    assert studio is not None and studio.folder == studio_dir
    studio.max_age = 0
    studio.set("preview", "codec", "h264")
    studio.set("preview", "crf_value", 18)
    engine.set_setting("preview", "codec", "prores")

    resolved = engine.settings()
    codec = resolved.item("preview", "codec")
    assert (codec.value, codec.source) == ("prores", "project")
    assert codec.scopes == {"project": "prores", "studio": "h264"}
    crf = resolved.item("preview", "crf_value")
    assert (crf.value, crf.source) == (18, "studio")
    where = resolved.where["studio"]
    assert (where["folder"], where["exists"], where["name"]) == (str(studio_dir), True, "Studio X")
    assert where["reachable"] and where["writable"] and where["uid"] == studio.uid
    assert resolved.where["project"]["name"] == "Demo"
    assert engine.ctx.shared_setting("preview", "crf_value") == 18


def test_categories_merge_name_by_name(studio_dir, engine, shot):
    studio = engine.studio()
    studio.max_age = 0
    studio.set("categories", "Groom", {"type": "asset"})
    engine.set_setting("categories", "Fx", {"type": "shot", "archived": True})
    engine.set_setting("categories", "Edit", {"type": ""})

    resolved = engine.settings()
    names = resolved.categories()
    assert names[:4] == ["Model", "Assembly", "LookDev", "Rig"]  # TM4's order first
    assert "Fx" not in names and "Garbage" not in names  # archived
    assert names[-2:] == ["Groom", "Edit"]  # the studio's, then the project's
    assert "Groom" in resolved.categories("asset") and "Groom" not in resolved.categories("shot")
    assert "Edit" in resolved.categories("shot") and "Edit" in resolved.categories("asset")
    assert resolved.item("categories", "Groom").source == "studio"


def test_metadata_definitions_type_metadata(studio_dir, engine, shot):
    studio = engine.studio()
    studio.max_age = 0
    studio.set("metadata", "look", {"type": "combo", "enum": ["day", "night"], "default": "day"})
    engine.set_setting("metadata", "fps", {"type": "integer", "default": 25})

    task = shot["task"].id
    engine.set_metadata(task, "look", "night")
    with pytest.raises(InvalidMetadata, match="day, night"):
        engine.set_metadata(task, "look", "dusk")
    with pytest.raises(InvalidMetadata, match="whole number"):
        engine.set_metadata(task, "fps", 23.976)
    resolved = engine.metadata(task)
    assert resolved.item("look").defined
    assert resolved.definitions["fps"].type == "integer"

    items = engine.settings().section("metadata")
    assert items["look"]["enum"] == ["day", "night"]
    assert items["start_frame"] == {"type": "integer", "default": 1001}  # TM4's


def test_an_unreachable_studio_never_breaks_the_project(engine, shot, tmp_path):
    engine._studio_auto, engine._studio = False, Studio(tmp_path / "offline" / "share", ARDA)
    assert engine.ctx.shared_setting("preview", "codec") == "h264"
    engine.set_metadata(shot["task"].id, "fps", 25)
    assert engine.settings().item("preview", "codec").source == "default"


def test_resolve_without_a_project(studio_dir):
    studio = Studio(studio_dir, ARDA, max_age=0)
    studio.set("preview", "codec", "h264")
    resolved = resolve(studio=studio)
    assert resolved.where["project"] is None
    assert resolved.get("preview", "codec") == "h264"
    assert resolved.get("general", "studio_folder") == str(studio_dir)
    assert resolved.item("general", "studio_folder").source == "user"
    names = [s["name"] for s in resolved.to_dict()["sections"]]
    assert names == [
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


def test_a_personal_projects_roles_resolve_from_the_project_only(
    studio_dir, engine, shot, monkeypatch
):
    """A project the studio did not accept reads its own roles (``Rights.roles``), so the
    studio's are listed as ignored."""
    from tik_manager5.engine import access

    studio = engine.studio()
    studio.max_age = 0
    studio.set("roles", "supervisor", {"label": "Sup", "capabilities": ["promote"]})
    engine.set_setting("roles", "lead", {"label": "Lead", "capabilities": ["review"]})
    monkeypatch.setattr(access, "studio_applies", lambda _engine: False)
    roles = engine.settings()
    assert roles.item("roles", "lead").source == "project"
    assert roles.item("roles", "lead").ignored == ()
    sup = roles.item("roles", "supervisor")
    assert (sup.source, sup.value, sup.ignored) == ("default", None, ("studio",))


def test_engine_without_studio(backend, tmp_path, studio_dir):
    store = MemoryStore(actor_for(ARDA, "ws"), backend)
    engine = Engine(store, tmp_path, ARDA, studio=None)
    engine.create_project("Demo")
    assert engine.studio() is None
    assert engine.settings().where["studio"] is None


def test_plugin_settings_layer_studio_under_project(studio_dir, engine, shot):
    """TM5-169: one ``plugins`` entry per plugin, at the studio and the project; the
    runner gets them as layers so each value keeps its scope."""
    studio = engine.studio()
    studio.max_age = 0
    studio.set("plugins", "alembic", {"Animation": {"sub_steps": 2}})
    engine.set_setting("plugins", "alembic", {"Fx": {"sub_steps": 4}})
    engine.set_setting("plugins", "fbx", {"bake_step": 2})
    assert engine.settings().plugin_layers() == [
        ("studio", {"alembic": {"Animation": {"sub_steps": 2}}}),
        ("project", {"alembic": {"Fx": {"sub_steps": 4}}, "fbx": {"bake_step": 2}}),
    ]
    with pytest.raises(st.InvalidSetting, match="setting: value"):
        engine.set_setting("plugins", "alembic", ["not", "an", "object"])
    with pytest.raises(st.InvalidSetting, match="set for the project or studio"):
        st.check_value("plugins", "alembic", {}, "user")


def test_a_new_task_starts_with_the_ticked_categories(engine, shot):
    engine.set_setting("categories", "Assembly", {"type": "asset", "ticked": False})
    engine.set_setting("categories", "Temp", {"type": "", "ticked": False})
    categories = engine.settings().section("categories")
    assert st.ticked_categories(categories, "asset") == ["Model", "LookDev", "Rig"]
    assert "Temp" not in st.ticked_categories(categories, "shot")
    assert "Assembly" in st.category_names(categories, kind="asset")  # still offered


def test_a_rig_publishes_trigger_s_rig_and_extras_by_default(engine, shot):
    # Arda, 2026-12-13: TM5's Rig differs from TM4's (source only), so a new project's
    # Trigger rig publish carries the session, the rig and the Rig Extras untouched.
    assert st.default_categories()["Rig"]["extracts"] == ["source", "rig", "rig_extras"]
    assert st.tm4_default_categories()["Rig"]["extracts"] == ["source"]
    others = {k: v for k, v in st.default_categories().items() if k != "Rig"}
    assert others == {k: v for k, v in st.tm4_default_categories().items() if k != "Rig"}
    resolved = engine.settings().section("categories")
    assert resolved["Rig"]["extracts"] == ["source", "rig", "rig_extras"]
    # A project that set its own Rig keeps it whole: the default never fills it in.
    engine.set_setting(
        "categories", "Rig", {"type": "asset", "validations": [], "extracts": ["source"]}
    )
    assert engine.settings().section("categories")["Rig"]["extracts"] == ["source"]
