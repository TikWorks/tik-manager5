"""One form schema (TM5-165): min, max, decimals, placeholder, required and visible_if, the
same for settings keys, plugin options and metadata definitions; and no dead settings."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from tik_manager5.core import forms
from tik_manager5.core import metadata as md
from tik_manager5.core import settings as st
from tik_manager5.engine.settings import metadata_definitions
from tik_manager5.plugins import Setting
from tik_manager5.plugins.settings import merge_settings
from tik_manager5.sidecar.plugins import schema_dict

ROOT = Path(__file__).resolve().parents[2]
_QUOTE = "['\"]"


def test_rules_read_from_json_and_keywords_alike():
    data = {
        "min": 0,
        "max": 51,
        "decimals": 2,
        "placeholder": "Empty: TIK_FFMPEG",
        "required": True,
        "visible_if": [
            {"key": "format", "equals": ["video", "both"]},
            {"key": "on", "equals": True},
        ],
    }
    rules = forms.rules_from(data)
    assert rules.to_dict() == data
    assert forms.rules_from(rules.to_dict()) == rules
    same = forms.rules_from(
        minimum=0,
        maximum=51,
        decimals=2,
        placeholder="Empty: TIK_FFMPEG",
        required=True,
        visible_if=[("format", ["video", "both"]), {"key": "on", "equals": True}],
    )
    assert same == rules
    assert not forms.Rules() and forms.Rules().to_dict() == {}


def test_rules_say_what_a_value_breaks():
    rules = forms.rules_from({"min": 1, "max": 10, "required": True})
    assert rules.problem(5) == ""
    assert rules.problem(0) == "must be at least 1"
    assert rules.problem(10.5) == "must be at most 10"
    assert rules.problem([4, 11]) == "must be at most 10"  # each number of a vector
    assert rules.problem("") == "must not be empty"
    assert forms.rules_from({"required": True}).problem([]) == "must not be empty"
    assert forms.Rules().problem(-5) == ""


@pytest.mark.parametrize(
    "bad",
    [
        {"minimum": 0},  # a typo is refused, never kept as a rule that does nothing
        {"min": 5, "max": 1},
        {"min": "low"},
        {"decimals": 11},
        {"placeholder": 3},
        {"required": "yes"},
        {"visible_if": [{"equals": 1}]},
        {"visible_if": ["format"]},
    ],
)
def test_rules_that_make_no_sense_are_refused(bad):
    with pytest.raises(forms.InvalidRules):
        forms.rules_from(bad)


def test_visible_if_shows_a_field_only_while_its_conditions_hold():
    rules = forms.rules_from(
        visible_if=[{"key": "format", "equals": "video"}, {"key": "convert", "equals": True}]
    )
    assert forms.is_visible(rules.visible_if, {"format": "video", "convert": True})
    assert not forms.is_visible(rules.visible_if, {"format": "image", "convert": True})
    assert not forms.is_visible(rules.visible_if, {"format": "video", "convert": False})
    assert forms.is_visible(rules.to_dict()["visible_if"], {"format": "video", "convert": True})
    assert forms.is_visible([{"key": "a", "equals": [1, 2]}], {"a": 2})
    assert forms.is_visible(None, {})


def test_settings_keys_carry_their_rules_and_check_them():
    preview = st.section("preview")
    crf = preview.key("crf_value")
    assert crf is not None
    assert crf.to_dict()["min"] == 0 and crf.to_dict()["max"] == 51
    assert st.check_value("preview", "crf_value", 18, "project") == 18
    with pytest.raises(st.InvalidSetting, match="crf_value must be at most 51"):
        st.check_value("preview", "crf_value", 60, "project")
    with pytest.raises(st.InvalidSetting, match="at least 16"):
        st.check_value("preview", "thumbnail_resolution", [8, 8], "studio")
    # TM4's disables: codec and CRF only for a converted video; viewport options only
    # when the playblast does not keep the artist's viewport.
    assert forms.is_visible(crf.rules.visible_if, {"format": "video", "post_conversion": True})
    assert not forms.is_visible(crf.rules.visible_if, {"format": "image", "post_conversion": True})
    grid = preview.key("show_grid")
    assert grid is not None and not forms.is_visible(
        grid.rules.visible_if, {"viewport_as_it_is": True}
    )
    fps = preview.key("show_fps")
    assert fps is not None and not forms.is_visible(fps.rules.visible_if, {"huds_as_it_is": True})
    # Declared, never guessed: ffmpeg is a program (a browse button), with a placeholder.
    ffmpeg = preview.key("ffmpeg_path")
    assert ffmpeg is not None and ffmpeg.type == "file"
    assert "TIK_FFMPEG" in ffmpeg.rules.placeholder


def test_every_visible_if_names_a_key_of_its_own_section_and_defaults_keep_the_rules():
    for section in st.SECTIONS.values():
        names = {k.key for k in section.keys}
        for key in section.keys:
            assert key.rules.problem(key.default) == "", f"{section.name}.{key.key}"
            for name, wanted in key.rules.visible_if:
                assert name in names, f"{section.name}.{key.key} follows {name}"
                follows = section.key(name)
                assert follows is not None
                for value in wanted:
                    follows.check(value)  # each value it waits for is one the key can hold


def test_plugin_options_use_the_same_rules():
    schema = {
        "crf": Setting(23, "int", minimum=0, maximum=51),
        "codec": Setting("h264", "str", visible_if={"key": "format", "equals": "video"}),
        "format": Setting("video", "str", choices=("video", "image")),
        "folder": Setting("", "str", placeholder="Empty: next to the scene"),
    }
    assert schema["crf"].accepts(30) and not schema["crf"].accepts(52)
    merged = merge_settings(
        {"crf": 23, "codec": "h264", "format": "video", "folder": ""},
        {"crf": 99},
        schema=schema,
        warn=False,
    )
    assert merged.values["crf"] == 23 and "rejected value 99" in merged.warnings[0]
    out = schema_dict(schema)
    assert out["crf"]["min"] == 0 and out["crf"]["max"] == 51
    assert out["codec"]["visible_if"] == [{"key": "format", "equals": "video"}]
    assert out["folder"]["placeholder"] == "Empty: next to the scene"
    assert "min" not in out["format"]


def test_metadata_definitions_use_the_same_rules():
    with pytest.raises(md.InvalidMetadata, match="fps must be at least 1"):
        md.check_value("fps", 0)
    assert md.DEFAULT_DEFINITIONS["pre_roll"].to_dict()["min"] == 0
    stored = st.check_value(
        "metadata",
        "shot_count",
        {"type": "integer", "default": 4, "min": 1, "max": 10, "required": True},
        "project",
    )
    assert stored == {"type": "integer", "default": 4, "min": 1, "max": 10, "required": True}
    with pytest.raises(st.InvalidSetting, match="at most 10"):
        st.check_value(
            "metadata", "shot_count", {"type": "integer", "default": 40, "max": 10}, "project"
        )
    with pytest.raises(st.InvalidSetting, match="unknown fields maximum"):
        st.check_value("metadata", "shot_count", {"type": "integer", "maximum": 10}, "project")
    definitions = metadata_definitions({"shot_count": stored}, {}, md.DEFAULT_DEFINITIONS)
    assert definitions["shot_count"].rules.maximum == 10
    with pytest.raises(md.InvalidMetadata, match="shot_count must be at most 10"):
        md.check_value("shot_count", 11, definitions)


def _code_files():
    for folder in ("src/tik_manager5", "bridge/tik_bridge", "hub/tik_manager5_hub"):
        for path in (ROOT / folder).rglob("*.py"):
            if path.name == "settings.py" and path.parent.name == "core":
                continue  # the declarations themselves
            yield path


def test_no_dead_keys_every_setting_shown_is_read_by_code():
    """Decision 0011's rule: a setting the Settings window shows must do something. Each
    key is named, quoted, by the code that reads it (outside its declaration)."""
    text = "\n".join(p.read_text(encoding="utf-8") for p in _code_files())
    dead = [
        f"{section.name}.{key.key}"
        for section in st.SECTIONS.values()
        for key in section.keys
        if not re.search(_QUOTE + re.escape(key.key) + _QUOTE, text)
    ]
    # Declared ahead of the code that reads them: deciding a review (TM5-200, phase 1).
    # Take them out with the commit that reads them.
    assert dead == ["review.self_approve", "review.approve_promotes"]
