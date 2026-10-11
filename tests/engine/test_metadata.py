"""Metadata on the project, subprojects and tasks, inherited down the tree as in TM4.

Every test runs on both index implementations (the ``index_kind`` fixture).
"""

from __future__ import annotations

import pytest

from tik_manager5.core import metadata as md
from tik_manager5.core.errors import PermissionDenied
from tik_manager5.engine import GrantPolicy, Principal
from tik_manager5.engine.errors import InvalidMetadata, WrongKind

from .conftest import ANIL


def test_values_are_inherited_and_the_nearest_wins(engine, shot):
    p, sh, task, cat = shot["project"].id, shot["shot"].id, shot["task"].id, shot["category"].id
    engine.set_metadata(p, "fps", 25)
    engine.set_metadata(p, "start_frame", 1001)
    engine.set_metadata(p, "end_frame", 1100)
    engine.set_metadata(sh, "end_frame", 1050)

    on_task = engine.metadata(task)
    assert on_task.values == {"fps": 25, "start_frame": 1001, "end_frame": 1050}
    fps = on_task.item("fps")
    assert (fps.source.kind, fps.source.label, fps.overridden) == ("project", "Demo", False)
    end = on_task.item("end_frame")
    assert (end.source.label, end.overridden, end.inherited) == ("SH010", False, 1050)

    on_shot = engine.metadata(sh)
    end = on_shot.item("end_frame")
    assert end.overridden and end.value == 1050
    assert (end.inherited, end.inherited_from.label) == (1100, "Demo")
    assert not on_shot.item("fps").overridden

    # A category (and anything below it) sees its task's metadata and owns none.
    on_category = engine.metadata(cat)
    assert on_category.owner_id == task
    assert on_category.values == on_task.values
    assert not any(i.overridden for i in on_category)
    assert engine.metadata(shot["work"].id).values == on_task.values


def test_task_overrides_and_custom_keys(engine, shot):
    engine.set_metadata(shot["project"].id, "fps", 24.0)
    engine.set_metadata(shot["task"].id, "fps", 30)
    engine.set_metadata_text(shot["task"].id, "look", "night")
    resolved = engine.metadata(shot["category"].id)
    assert resolved.values == {"fps": 30, "look": "night"}
    assert resolved.item("look").type == "string" and not resolved.item("look").defined
    assert [i.key for i in resolved] == ["fps", "look"]  # defined keys (TM4's order) first


def test_unset_inherits_again_and_is_an_annotation(engine, shot):
    p, sh = shot["project"].id, shot["shot"].id
    engine.set_metadata(p, "start_frame", 1001)
    engine.set_metadata(sh, "start_frame", 990)
    ann = engine.unset_metadata(sh, "start_frame")
    assert ann.kind == "annotation" and ann.body["field"] == "metadata.start_frame"
    assert ann.body["value"] is None
    item = engine.metadata(sh).item("start_frame")
    assert (item.value, item.overridden, item.source.label) == (1001, False, "Demo")
    with pytest.raises(InvalidMetadata, match="already inherits"):
        engine.unset_metadata(sh, "start_frame")
    # Setting it again after the reset works: latest change wins.
    engine.set_metadata(sh, "start_frame", 1010)
    assert engine.metadata(sh).get("start_frame") == 1010


def test_defined_keys_are_typed(engine, shot):
    p = shot["project"].id
    with pytest.raises(InvalidMetadata, match="whole number"):
        engine.set_metadata(p, "start_frame", 1.5)
    with pytest.raises(InvalidMetadata, match="2 numbers"):
        engine.set_metadata(p, "resolution", [1920])
    with pytest.raises(InvalidMetadata, match="one of global, asset, shot"):
        engine.set_metadata(p, "mode", "prop")
    with pytest.raises(InvalidMetadata, match="null"):
        engine.set_metadata(p, "fps", None)
    with pytest.raises(InvalidMetadata, match="space"):
        engine.set_metadata(p, " fps", 24)
    assert engine.set_metadata(p, "start_frame", 1001.0).body["value"] == 1001
    engine.set_metadata_text(p, "resolution", "2048 x 858")
    engine.set_metadata_text(p, "fps", "23.976")
    engine.set_metadata_text(p, "stereo", "true")
    values = engine.metadata(p).values
    assert values["resolution"] == [2048, 858]
    assert values["fps"] == pytest.approx(23.976)
    assert values["stereo"] is True
    with pytest.raises(InvalidMetadata, match="a number"):
        engine.set_metadata_text(p, "fps", "fast")


def test_only_project_subproject_and_task_carry_metadata(engine, shot):
    for record in (shot["category"], shot["work"]):
        with pytest.raises(WrongKind):
            engine.set_metadata(record.id, "fps", 24)
        with pytest.raises(WrongKind):
            engine.annotate(record.id, md.field_for("fps"), 24)


def test_edits_supersede_what_the_writer_saw(make_engine, shot):
    arda = make_engine()
    anil = make_engine(ANIL)
    sh = shot["shot"].id
    first = arda.set_metadata(sh, "fps", 25)
    second = anil.set_metadata(sh, "fps", 30)
    assert second.body["supersedes"] == [first.id]
    reset = arda.unset_metadata(sh, "fps")
    assert reset.body["supersedes"] == sorted([first.id, second.id])
    for eng in (arda, anil):
        eng.refresh()
        assert eng.metadata(sh).item("fps") is None
        assert eng.index.conflicts(sh, "metadata.fps") == []


def test_concurrent_edits_report_a_conflict(make_engine, shot, monkeypatch):
    arda = make_engine()
    anil = make_engine(ANIL)
    for eng in (arda, anil):
        monkeypatch.setattr(eng.ctx.index, "refresh", lambda: None)
    sh = shot["shot"].id
    a = arda.set_metadata(sh, "fps", 25)
    b = anil.set_metadata(sh, "fps", 30)
    monkeypatch.undo()
    arda.refresh()
    item = arda.metadata(sh).item("fps")
    assert item.conflicted
    assert item.value == (25 if a.id > b.id else 30)


def test_setting_metadata_needs_configure(make_engine, shot):
    admin = make_engine()
    artist = Principal("artist", "Artist", "user")
    policy = GrantPolicy(admin.store)
    engine = make_engine(artist, policy=policy)
    assert engine.metadata(shot["task"].id).values == {}
    with pytest.raises(PermissionDenied):
        engine.set_metadata(shot["shot"].id, "fps", 25)
    admin.create_grant(shot["project"].id, artist.id, shot["shot"].id, ["configure"])
    engine.set_metadata(shot["shot"].id, "fps", 25)
    with pytest.raises(PermissionDenied):
        engine.set_metadata(shot["seq"].id, "fps", 25)


def test_definitions_include_imported_tm4_ones(engine):
    settings = {"tm4": {"project_metadata": {"shutter": {"default": 0.5, "type": "float"}}}}
    project = engine.create_project("Imported", settings)
    defs = engine.metadata_definitions(project.id)
    assert defs["shutter"].type == "float" and defs["fps"].default == 24.0
    with pytest.raises(InvalidMetadata, match="a number"):
        engine.set_metadata(project.id, "shutter", "open")
    resolved = engine.metadata(project.id)
    assert "shutter" in resolved.definitions


@pytest.mark.parametrize(
    ("key", "text", "value"),
    [
        ("fps", "25", 25),
        ("fps", "29.97", 29.97),
        ("resolution", "1920x1080", [1920, 1080]),
        ("resolution", "[3840, 2160]", [3840, 2160]),
        ("start_frame", "1001", 1001),
        ("mode", "shot", "shot"),
        ("camera", "123", "123"),  # a string key keeps the digits as text
        ("custom", "12", 12),
        ("custom", "1.5", 1.5),
        ("custom", "no", False),
        ("custom", "4 5 6", [4, 5, 6]),
        ("custom", '{"a": 1}', {"a": 1}),
        ("custom", "hello world", "hello world"),
    ],
)
def test_parse_and_format_round_trip(key, text, value):
    parsed = md.parse_text(key, text)
    assert parsed == value
    kind = md.DEFAULT_DEFINITIONS[key].type if key in md.DEFAULT_DEFINITIONS else None
    assert md.parse_text(key, md.format_value(parsed, kind)) == parsed
