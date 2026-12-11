"""Editing the structure: rename, delete, restore, subproject type, and the name rules."""

from __future__ import annotations

import pytest

from tik_manager5.engine.errors import InvalidName, NameCollision, ParentDeleted, WrongKind

from .conftest import ADAM


def _labels(engine, parent_id, kind=None, include_deleted=False):
    return [
        engine.label(r.id)
        for r in engine.children(parent_id, kind, include_deleted=include_deleted)
    ]


@pytest.mark.parametrize(
    "bad",
    ["", "   ", " Hero", "Hero ", "Hero.", "a/b", "a\\b", "what?", "x:y", "tab\there", "..", "*"],
)
def test_typed_names_are_checked_on_create_and_rename(engine, shot, bad):
    with pytest.raises((InvalidName, ValueError)):
        engine.create_subproject(shot["project"].id, bad, "asset")
    with pytest.raises((InvalidName, ValueError)):
        engine.create_task(shot["shot"].id, bad, ["Model"])
    with pytest.raises((InvalidName, ValueError)):
        engine.create_task(shot["shot"].id, "ok", [bad])
    with pytest.raises((InvalidName, ValueError)):
        engine.create_category(shot["task"].id, bad)
    with pytest.raises((InvalidName, ValueError)):
        engine.rename(shot["shot"].id, bad)
    assert engine.label(shot["shot"].id) == "SH010"


def test_rename_changes_the_label_only(engine, shot):
    sh = shot["shot"]
    annotation = engine.rename(sh.id, "SH0010")
    assert annotation.kind == "annotation" and annotation.body == {
        "field": "label",
        "value": "SH0010",
        "supersedes": [],  # nothing renamed it before
    }
    assert engine.label(sh.id) == "SH0010"
    assert engine.get(sh.id).body["name"] == "SH010"  # the record (and its folder) keep the name
    engine.rename(sh.id, "sh0010")  # a case-only rename of itself is fine
    assert engine.label(sh.id) == "sh0010"
    engine.rename(shot["category"].id, "Anim")
    engine.rename(shot["task"].id, "animation")
    assert _labels(engine, shot["task"].id) == ["Anim"]


def test_labels_are_unique_among_live_siblings_of_a_kind(engine, shot):
    seq = shot["seq"].id
    sh20 = engine.create_subproject(seq, "SH020", "shot")
    with pytest.raises(NameCollision) as err:
        engine.rename(sh20.id, "sh010")
    assert "already a subproject named 'SH010'" in str(err.value)
    # A renamed sibling's label counts, not only the name it was created with.
    engine.rename(shot["shot"].id, "Hero")
    with pytest.raises(NameCollision):
        engine.create_subproject(seq, "HERO", "shot")
    with pytest.raises(NameCollision):
        engine.rename(sh20.id, "hero")
    # Other kinds are other namespaces for labels (the folder rule is separate).
    engine.create_task(shot["shot"].id, "Hero2", ["Model"])
    task = engine.create_task(seq, "layout", ["Layout"])
    engine.rename(task.id, "SH020")  # a task may show the label of a sibling subproject
    # Categories of one task.
    rig = engine.create_category(shot["task"].id, "Rig")
    with pytest.raises(NameCollision):
        engine.rename(rig.id, "ANIMATION")
    with pytest.raises(NameCollision):
        engine.create_category(shot["task"].id, "rig")
    with pytest.raises(NameCollision) as err:
        engine.create_task(shot["shot"].id, "fx", ["Sim", "sim"])
    assert "listed twice" in str(err.value)


def test_the_rule_holds_through_plain_annotate_too(engine, shot):
    sh20 = engine.create_subproject(shot["seq"].id, "SH020", "shot")
    with pytest.raises(NameCollision):
        engine.annotate(sh20.id, "label", "SH010")
    with pytest.raises(InvalidName):
        engine.annotate(sh20.id, "label", "a/b")
    # Works are renamed from the hub too: their labels follow the same name rule.
    with pytest.raises(InvalidName):
        engine.annotate(shot["work"].id, "label", "any / thing")


def test_delete_hides_the_subtree_and_restore_brings_it_back(engine, shot, tmp_path):
    folder = tmp_path / "SEQ01" / "SH010"
    folder.mkdir(parents=True)
    (folder / "keep.txt").write_text("x")
    seq = shot["seq"].id
    engine.delete(seq)
    assert engine.is_deleted(seq)
    assert engine.children(shot["project"].id) == []
    assert _labels(engine, shot["project"].id, include_deleted=True) == ["SEQ01"]
    assert (folder / "keep.txt").read_text() == "x"  # nothing on disk is touched
    # A record under a deleted one cannot come back on its own.
    engine.delete(shot["shot"].id)
    with pytest.raises(ParentDeleted) as err:
        engine.restore(shot["shot"].id)
    assert "subproject 'SEQ01' above it is deleted" in str(err.value)
    engine.restore(seq)
    assert _labels(engine, shot["project"].id) == ["SEQ01"]
    assert engine.children(seq) == []  # SH010 was deleted on its own
    engine.restore(shot["shot"].id)
    assert _labels(engine, seq) == ["SH010"]
    assert _labels(engine, shot["task"].id) == ["Animation"]


def test_delete_frees_the_label_but_not_the_folder(engine, shot):
    seq = shot["seq"].id
    engine.delete(shot["shot"].id)
    # The deleted subproject's folder is still on disk: a new one cannot take it.
    with pytest.raises(NameCollision) as err:
        engine.create_subproject(seq, "SH010", "shot")
    assert "deleted subproject 'SH010'" in str(err.value)
    # A live sibling may take the label; the deleted one then cannot be restored as is.
    other = engine.create_subproject(seq, "SH020", "shot")
    engine.rename(other.id, "SH010")
    with pytest.raises(NameCollision) as err:
        engine.restore(shot["shot"].id)
    assert "rename one of them" in str(err.value)
    engine.rename(other.id, "SH020")
    engine.restore(shot["shot"].id)
    assert sorted(_labels(engine, seq)) == ["SH010", "SH020"]


def test_categories_delete_and_restore(engine, shot):
    task = shot["task"].id
    rig = engine.create_category(task, "Rig")
    engine.delete(shot["category"].id)
    assert _labels(engine, task) == ["Rig"]
    engine.create_category(task, "Layout")
    engine.restore(shot["category"].id)
    assert _labels(engine, task) == ["Animation", "Rig", "Layout"]
    engine.delete(rig.id)
    engine.rename(shot["category"].id, "Rig")  # the deleted Rig no longer holds the label
    assert _labels(engine, task) == ["Rig", "Layout"]


def test_structure_methods_refuse_other_kinds(engine, shot):
    for method in (engine.delete, engine.restore):
        with pytest.raises(WrongKind):
            method(shot["work"].id)
        with pytest.raises(WrongKind):
            method(shot["project"].id)
    with pytest.raises(WrongKind):
        engine.rename(shot["work"].id, "x")


def test_subproject_type_is_an_annotation(engine, shot):
    sh = shot["shot"].id
    assert engine.subproject_type(sh) == "shot"
    annotation = engine.set_subproject_type(sh, "asset")
    assert annotation.body == {"field": "subproject_type", "value": "asset", "supersedes": []}
    assert engine.subproject_type(sh) == "asset"
    assert engine.get(sh).body["subproject_type"] == "shot"  # the record never changes
    with pytest.raises(WrongKind):
        engine.set_subproject_type(shot["task"].id, "asset")
    for bad in ("", " asset", None, 3):
        with pytest.raises(ValueError):
            engine.set_subproject_type(sh, bad)
    assert engine.subproject_type(sh) == "asset"


def test_other_writers_see_the_edits(make_engine, shot):
    adam = make_engine(ADAM)
    arda = make_engine()
    arda.rename(shot["shot"].id, "Hero")
    arda.set_subproject_type(shot["shot"].id, "character")
    arda.delete(shot["task"].id)
    adam.refresh()
    assert adam.label(shot["shot"].id) == "Hero"
    assert adam.subproject_type(shot["shot"].id) == "character"
    assert adam.children(shot["shot"].id) == []
