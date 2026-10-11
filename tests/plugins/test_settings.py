from __future__ import annotations

import pytest

from tik_manager5.plugins import Extractor, Setting, SettingsWarning, merge_settings
from tik_manager5.plugins.settings import defaults_from_schema

SCHEMA = {
    "step": 1.0,
    "format": Setting("ogawa", type="str", choices=("ogawa", "hdf5")),
    "frames": Setting(10, type="int", label="Frames"),
    "Animation": {"sub_steps": Setting(1, type="integer"), "euler_filter": False},
}


def test_defaults_from_schema():
    assert defaults_from_schema(SCHEMA) == {
        "step": 1.0,
        "format": "ogawa",
        "frames": 10,
        "Animation": {"sub_steps": 1, "euler_filter": False},
    }


def test_override_merges_on_top_of_defaults():
    defaults = defaults_from_schema(SCHEMA)
    merged = merge_settings(
        defaults,
        {"frames": 24, "Animation": {"sub_steps": 4}},
        schema=SCHEMA,
        warn=False,
    )
    assert merged.values == {
        "step": 1.0,
        "format": "ogawa",
        "frames": 24,
        "Animation": {"sub_steps": 4, "euler_filter": False},
    }
    assert merged.warnings == []
    assert defaults["Animation"]["sub_steps"] == 1  # defaults untouched


def test_unknown_keys_are_warned_and_ignored():
    defaults = defaults_from_schema(SCHEMA)
    with pytest.warns(SettingsWarning) as caught:
        merged = merge_settings(
            defaults, {"colour": "red", "Animation": {"typo": 1}}, schema=SCHEMA, plugin="abc"
        )
    assert [str(w.message) for w in caught] == [
        "plugin 'abc': unknown setting 'colour' ignored",
        "plugin 'abc': unknown setting 'Animation.typo' ignored",
    ]
    assert "colour" not in merged.values
    assert "typo" not in merged.values["Animation"]
    assert merged.warnings == [
        "unknown setting 'colour' ignored",
        "unknown setting 'Animation.typo' ignored",
    ]


def test_wrong_types_and_choices_are_rejected():
    defaults = defaults_from_schema(SCHEMA)
    merged = merge_settings(
        defaults,
        {"frames": "ten", "format": "fbx", "Animation": {"sub_steps": True}, "step": "x"},
        schema=SCHEMA,
        warn=False,
    )
    assert merged.values["frames"] == 10
    assert merged.values["format"] == "ogawa"
    assert merged.values["Animation"]["sub_steps"] == 1  # bool is not an int here
    assert merged.values["step"] == "x"  # plain defaults carry no type
    assert len(merged.warnings) == 3


def test_group_needs_a_mapping():
    merged = merge_settings({"g": {"a": 1}}, {"g": 5}, warn=False)
    assert merged.values == {"g": {"a": 1}}
    assert "needs a mapping" in merged.warnings[0]


def test_plugin_declares_defaults():
    class Abc(Extractor):
        settings = SCHEMA

    assert Abc().default_settings()["format"] == "ogawa"
    assert Abc().settings_schema() is SCHEMA
