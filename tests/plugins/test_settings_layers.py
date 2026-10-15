"""Plugin settings layers (TM5-169): scoped values on top of the defaults, metadata only
through declared bindings, the artist last, and the source of each value."""

from __future__ import annotations

from tik_manager5.plugins.settings import METADATA, Setting, metadata_bindings, resolve_settings

SCHEMA = {
    "Animation": {
        "start_frame": Setting(None, type="float", from_metadata="start_frame"),
        "sub_steps": Setting(1, type="int"),
    },
    "resolution": Setting("", type="str"),
    "size": Setting([1920, 1080], type="vector2Int", from_metadata="resolution"),
}
DEFAULTS = {
    "Animation": {"start_frame": None, "sub_steps": 1},
    "resolution": "",
    "size": [1920, 1080],
}


def test_bindings_are_declared_not_matched_by_name():
    assert metadata_bindings(SCHEMA) == {
        "Animation.start_frame": "start_frame",
        "size": "resolution",
    }


def test_layers_stack_and_say_where_each_value_came_from():
    resolved = resolve_settings(
        DEFAULTS,
        SCHEMA,
        [
            ("studio", {"Animation": {"sub_steps": 2}}),
            ("project", {"Animation": {"sub_steps": 3}}),
            (METADATA, None),
            ("artist", {"Animation": {"start_frame": 990}}),
        ],
        metadata={"start_frame": 1001, "resolution": [2048, 858]},
        metadata_from={"start_frame": "SH010", "resolution": "Demo"},
    )
    assert resolved.values == {
        "Animation": {"start_frame": 990, "sub_steps": 3},
        "resolution": "",  # a metadata key of the same name never reaches it
        "size": [2048, 858],
    }
    assert resolved.sources == {
        "Animation.sub_steps": {"source": "project"},
        "Animation.start_frame": {"source": "artist"},
        "size": {"source": "metadata", "key": "resolution", "from": "Demo"},
    }
    assert resolved.warnings == []


def test_bad_values_are_reported_not_used():
    resolved = resolve_settings(
        DEFAULTS,
        SCHEMA,
        [("project", {"Animation": {"sub_steps": "two"}, "nope": 1}), (METADATA, None)],
        metadata={"start_frame": "first"},
    )
    assert resolved.values == DEFAULTS
    assert resolved.sources == {}
    assert resolved.warnings == [
        "project: setting 'Animation.sub_steps' rejected value 'two' (expects int)",
        "project: unknown setting 'nope' ignored",
        "metadata 'start_frame' = 'first' does not fit setting 'Animation.start_frame'",
    ]
