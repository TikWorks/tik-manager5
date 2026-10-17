"""Localization settings, the studio policy and the Local Cache Folder (TM5-132)."""

from __future__ import annotations

import pytest

from tik_manager5.core import settings as st
from tik_manager5.engine.settings import UserSettings
from tik_manager5.localization import default_cache_folder


def _effective(engine):
    engine.local.forget_settings()
    return engine.localization()


def test_sections_and_tm4_names():
    policy = st.section("localization")
    assert policy.scopes == ("project", "studio")
    assert policy.key("policy").choices == st.LOCALIZATION_POLICIES
    user = st.section("local_cache")
    assert user.scopes == ("user",)
    labels = {k.label for k in (*policy.keys, *user.keys)}
    assert {"Localization", "Local Cache Folder", "Cache Work Files", "Cache Publish Files"} <= (
        labels
    )
    with pytest.raises(st.InvalidSetting):
        st.check_value("localization", "policy", "sometimes", "project")
    with pytest.raises(st.InvalidSetting):
        st.check_value("local_cache", "enabled", True, "project")


def test_policy_off_is_the_default_and_wins(engine, shot):
    UserSettings.load().set("local_cache", "enabled", True)
    found = _effective(engine)
    assert found.policy == "off" and found.enabled is False and found.locked
    assert found.cache_works is False and found.publish_staging == "direct"
    assert found.cache_folder == str(default_cache_folder())


def test_optional_follows_the_switch_then_the_project_choice(engine, shot):
    engine.set_setting("localization", "policy", "optional")
    assert _effective(engine).enabled is False
    user = UserSettings.load()
    user.set("local_cache", "enabled", True)
    found = _effective(engine)
    assert found.enabled and found.cache_works and not found.locked
    assert found.source == "switch" and found.publish_staging == "local_then_send"
    # Per project id: a freelancer turns it off for this project only.
    user.set("local_cache", "projects", {shot["project"].id: False, "someone-else": True})
    found = _effective(engine)
    assert found.enabled is False and found.source == "project"


def test_default_on_and_required(engine, shot):
    engine.set_setting("localization", "policy", "default_on")
    found = _effective(engine)
    assert found.enabled and found.source == "default"
    UserSettings.load().set("local_cache", "projects", {shot["project"].id: False})
    assert _effective(engine).enabled is False
    engine.set_setting("localization", "policy", "required")
    found = _effective(engine)
    assert found.enabled and found.locked and "required" in found.reason


def test_what_goes_local_is_clamped_by_the_policy(engine, shot):
    engine.set_setting("localization", "policy", "required")
    user = UserSettings.load()
    user.set("local_cache", "cache_publishes", True)
    assert _effective(engine).cache_publishes is False  # the policy keeps publishes central
    engine.set_setting("localization", "cache_publishes", True)
    assert _effective(engine).cache_publishes is True
    user.set("local_cache", "cache_works", False)
    assert _effective(engine).cache_works is False
    engine.set_setting("localization", "cache_works", False)
    user.set("local_cache", "cache_works", True)
    assert _effective(engine).cache_works is False


def test_cache_folder_setting(engine, shot, tmp_path):
    folder = tmp_path / "my-cache"
    UserSettings.load().set("local_cache", "cache_folder", str(folder))
    assert _effective(engine).cache_folder == str(folder)
    assert engine.local.folder == folder
    engine.set_setting("localization", "policy", "required")
    area = engine.local_area()
    assert area.root.parent == folder
