"""Dependency tracking for everything ingested through Tik Manager (TM5-175).

Every ingest is recorded by the engine on the work version it went into; at save the new
work version carries what it derives from, adds the ingests recorded since, drops the
removals, and takes stamps and paths as more evidence. The closure reaches every
dependency, each once."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import pytest

from tik_manager5.core.annotations import input_field
from tik_manager5.core.errors import PermissionDenied
from tik_manager5.engine.errors import WrongKind
from tik_manager5.engine.ingests import SOURCES, add_source
from tik_manager5.engine.protect import unprotect
from tik_manager5.plugins.api import ExtractedElement

from .conftest import ANIL, FakeSceneHandler


@dataclass
class StamplessHandler(FakeSceneHandler):
    """An application that cannot stamp anything: its scene says nothing of its inputs."""

    name: str = "maya"

    def read_input_stamps(self) -> list[str]:
        return []


@dataclass
class StampingHandler(FakeSceneHandler):
    """A DCC that stamps what it brings in; ``stamps`` is what the scene still has."""

    stamps_inputs: bool = True
    paths: tuple = ()

    def read_input_paths(self) -> list[str]:
        return list(self.paths)


def _publish(engine, work, *, inputs=None, name="out.ma"):
    wv = engine.new_work_version(work.id, FakeSceneHandler())

    def extract(directory):
        (directory / name).write_text(wv.id)
        return [("source", directory / name)]

    return engine.publish(wv.id, extract, "source", inputs=inputs)


@pytest.fixture
def assets(engine, shot):
    """A model and a rig publish, and the shot's animation work version v001."""
    hero = engine.create_subproject(shot["project"].id, "Hero", "character")

    def work(task_name, category):
        task = engine.create_task(hero.id, task_name, [category])
        (cat,) = engine.children(task.id, "category")
        return engine.create_work(cat.id, "main", "maya")

    model, rig = work("model", "Model"), work("rig", "Rig")
    model_v1 = _publish(engine, model, name="model.ma")
    rig_v1 = _publish(engine, rig, inputs=[model_v1.id], name="rig.ma")
    anim_v1 = engine.new_work_version(shot["work"].id, StamplessHandler())
    return {"model": model, "rig": rig, "model_v1": model_v1, "rig_v1": rig_v1, "anim": anim_v1}


def _sources(record):
    return dict(record.body.get("input_sources") or {})


# -- recording ----------------------------------------------------------------------------


def test_a_dcc_with_no_stamps_still_records_its_inputs(engine, shot, assets):
    """The ingest is recorded by the engine, so a scene that stamps nothing still lists it."""
    anim, rig = assets["anim"], assets["rig_v1"]
    note = engine.record_ingest(anim.id, rig.id, route="dcc.reference", mode="reference")
    assert note.body["field"] == input_field(rig.id)
    assert note.body["value"] == {"state": "in", "route": "dcc.reference", "mode": "reference"}
    # Recorded again the same way: nothing new is written.
    assert engine.record_ingest(anim.id, rig.id, route="dcc.reference") is None

    v2 = engine.new_work_version(shot["work"].id, StamplessHandler(), derived_from=anim.id)
    assert v2.body["inputs"] == [rig.id]
    assert _sources(v2) == {rig.id: ["ingest"]}
    v3 = engine.new_work_version(shot["work"].id, StamplessHandler(), derived_from=v2.id)
    assert _sources(v3) == {rig.id: ["carried"]}
    assert "stamps" not in v3.body  # it cannot stamp: nothing is "not found in scene"
    assert engine.tracked_inputs(v3.id) == [
        {
            "id": rig.id,
            "kind": "publish_version",
            "number": 1,
            "known": True,
            "deleted": False,
            "sources": ["carried"],
            "in_scene": None,
        }
    ]


def test_a_publish_takes_the_ingests_recorded_after_its_save(engine, shot, assets):
    """Ingest, plain Save over the work version, publish: the publish lists the ingest."""
    anim, rig = assets["anim"], assets["rig_v1"]
    engine.record_ingest(anim.id, rig.id, route="dcc.import", mode="import")
    assert [r.id for r in engine.inputs_of(anim.id)] == [rig.id]

    def extract(directory):
        (directory / "anim.ma").write_text("anim")
        return [("source", directory / "anim.ma")]

    pv = engine.publish(anim.id, extract, "source")
    assert pv.body["inputs"] == [rig.id]
    assert _sources(pv) == {rig.id: ["ingest"]}
    up = engine.dependencies(anim.id, "up")
    assert [c["id"] for c in up["root"]["children"]] == [rig.id]


def test_a_removal_drops_it_from_the_next_work_version_and_publish(engine, shot, assets):
    anim, rig, model = assets["anim"], assets["rig_v1"], assets["model_v1"]
    engine.record_ingest(anim.id, rig.id, route="dcc.reference")
    engine.record_ingest(anim.id, model.id, route="dcc.import")
    v2 = engine.new_work_version(shot["work"].id, StamplessHandler(), derived_from=anim.id)
    assert set(v2.body["inputs"]) == {rig.id, model.id}

    removal = engine.record_removal(v2.id, model.id)
    assert removal.body["value"] == {"state": "removed", "route": "scene_inventory"}
    assert engine.record_removal(v2.id, model.id) is None  # removed twice: nothing new
    assert [i["id"] for i in engine.tracked_inputs(v2.id)] == [rig.id]
    v3 = engine.new_work_version(shot["work"].id, StamplessHandler(), derived_from=v2.id)
    assert v3.body["inputs"] == [rig.id]

    def extract(directory):
        (directory / "anim.ma").write_text("anim")
        return [("source", directory / "anim.ma")]

    assert engine.publish(v2.id, extract, "source").body["inputs"] == [rig.id]
    # Brought in again after the removal: the latest change wins.
    engine.record_ingest(v2.id, model.id, route="dcc.import")
    assert {i["id"] for i in engine.tracked_inputs(v2.id)} == {rig.id, model.id}
    # Removing what the work version never had changes nothing.
    assert engine.record_removal(v3.id, model.id) is None


def test_stamps_and_paths_are_more_evidence(engine, shot, assets, tmp_path):
    anim, rig, model = assets["anim"], assets["rig_v1"], assets["model_v1"]
    engine.record_ingest(anim.id, rig.id, route="dcc.reference")
    model_file = tmp_path / model.body["elements"][0]["path"]
    handler = StampingHandler(stamps=[rig.id], paths=(str(model_file),))
    v2 = engine.new_work_version(shot["work"].id, handler, derived_from=anim.id)
    assert _sources(v2) == {rig.id: ["ingest", "stamp"], model.id: ["path"]}
    assert v2.body["stamps"] is True
    assert all(i["in_scene"] for i in engine.tracked_inputs(v2.id))


def test_a_carried_input_whose_stamp_is_gone_is_kept_and_marked(engine, shot, assets):
    """The rule: a stamp-capable DCC that no longer has the stamp of a carried input keeps
    it, marked "not found in scene"; only Scene Inventory > Remove drops it."""
    anim, rig = assets["anim"], assets["rig_v1"]
    v2 = engine.new_work_version(
        shot["work"].id, StampingHandler(stamps=[rig.id]), derived_from=anim.id
    )
    # The artist merged the rig's nodes: the stamp is gone.
    v3 = engine.new_work_version(shot["work"].id, StampingHandler(), derived_from=v2.id)
    assert v3.body["inputs"] == [rig.id]
    (tracked,) = engine.tracked_inputs(v3.id)
    assert tracked["sources"] == ["carried"] and tracked["in_scene"] is False
    up = engine.dependencies(v3.id, "up")
    assert up["root"]["children"][0]["in_scene"] is False
    engine.record_removal(v3.id, rig.id)
    v4 = engine.new_work_version(shot["work"].id, StampingHandler(), derived_from=v3.id)
    assert v4.body["inputs"] == [] and "input_sources" not in v4.body


def test_a_new_work_version_without_derived_from_carries_nothing(engine, shot, assets):
    engine.record_ingest(assets["anim"].id, assets["rig_v1"].id, route="dcc.import")
    fresh = engine.new_work_version(shot["work"].id, StamplessHandler())
    assert fresh.body["inputs"] == []


def test_an_unsaved_scene_records_its_ingests_when_it_becomes_a_work_version(engine, shot, assets):
    rig = assets["rig_v1"]
    v = engine.new_work_version(
        shot["work"].id, StamplessHandler(), ingested=[rig.id, "0" * 8, assets["model"].id]
    )
    # Unknown ids and records that are no version are not inputs.
    assert v.body["inputs"] == [rig.id] and _sources(v) == {rig.id: ["ingest"]}


def test_work_from_publish_records_the_publish_and_carries_its_inputs(engine, shot, assets):
    rig_v1, model_v1 = assets["rig_v1"], assets["model_v1"]
    wv = engine.new_work_version(
        assets["rig"].id, StamplessHandler(), from_publish_version=rig_v1.id
    )
    assert wv.body["inputs"] == [rig_v1.id, model_v1.id]
    assert _sources(wv) == {rig_v1.id: ["ingest"], model_v1.id: ["carried"]}


def test_continue_from_carries_the_inputs(engine, shot, assets):
    anim, rig = assets["anim"], assets["rig_v1"]
    engine.record_ingest(anim.id, rig.id, route="dcc.import")
    again = engine.continue_from(anim.id)
    assert again.body["inputs"] == [rig.id] and _sources(again) == {rig.id: ["ingest"]}


def test_a_work_made_from_a_publish_file_lists_that_publish(engine, shot, assets, tmp_path):
    model = assets["model_v1"]
    element = tmp_path / model.body["elements"][0]["path"]
    _work, wv, _created = engine.create_work_from_file(shot["category"].id, "copy", element)
    assert wv.body["inputs"] == [model.id] and _sources(wv) == {model.id: ["ingest"]}
    outside = tmp_path.parent / "outside.ma"
    outside.write_text("theirs")
    _work, other, _created = engine.create_work_from_file(shot["category"].id, "x", outside)
    assert other.body["inputs"] == []  # a file from outside Tik Manager: out of scope


def test_a_publish_lists_what_its_extractors_read(engine, shot, assets):
    anim, model = assets["anim"], assets["model_v1"]
    engine.record_ingest(anim.id, assets["rig_v1"].id, route="dcc.import")

    def extract(directory):
        (directory / "anim.abc").write_text("abc")
        return [ExtractedElement("cache", directory / "anim.abc", {"inputs": [model.id]})]

    pv = engine.publish(anim.id, extract, "cache")
    assert _sources(pv) == {assets["rig_v1"].id: ["ingest"], model.id: ["extractor"]}
    given = _publish(engine, shot["work"], inputs=[model.id], name="given.ma")
    assert _sources(given) == {model.id: ["given"]}


def test_recording_checks_kinds_and_permissions(engine, make_engine, shot, assets):
    anim, rig = assets["anim"], assets["rig_v1"]
    with pytest.raises(WrongKind):
        engine.record_ingest(anim.id, shot["work"].id, route="cli")  # a work is no input
    with pytest.raises(WrongKind):
        engine.record_ingest(anim.id, "0" * 8, route="cli")
    with pytest.raises(WrongKind):
        engine.record_ingest(rig.id, anim.id, route="cli")  # into a publish version
    with pytest.raises(ValueError):
        engine.record_ingest(anim.id, anim.id, route="cli")
    with pytest.raises(ValueError, match="written by its own commands"):
        engine.annotate(anim.id, input_field(rig.id), {"state": "in"})
    with pytest.raises(ValueError):
        engine.projects.annotate(
            engine.principal, anim.id, input_field(rig.id), {"state": "maybe"}, reserved=True
        )
    # A person with no access to the project cannot record into its work versions.
    from tik_manager5.engine.auth import GrantPolicy

    stranger = make_engine(ANIL, policy=GrantPolicy(engine.index))
    stranger.refresh()
    with pytest.raises(PermissionDenied):
        stranger.record_ingest(anim.id, rig.id, route="cli")


# -- the closure --------------------------------------------------------------------------


def test_the_closure_reaches_every_dependency_once_with_its_files(engine, shot, assets, tmp_path):
    anim, rig, model = assets["anim"], assets["rig_v1"], assets["model_v1"]
    engine.record_ingest(anim.id, rig.id, route="dcc.reference")
    engine.record_ingest(anim.id, model.id, route="dcc.import")  # also reached via the rig
    found = engine.dependency_closure(anim.id)
    assert found["root"]["id"] == anim.id and found["root"]["files"][0]["role"] == "scene"
    # In the order first reached (a work version's ingests in the order of their ids).
    assert [n["id"] for n in found["records"]] == [model.id, rig.id]
    by_id = {n["id"]: n for n in found["records"]}
    assert by_id[model.id]["via"] == [anim.id, rig.id] and by_id[model.id]["depth"] == 1
    assert by_id[rig.id]["work_name"] == "rig_Rig_main" and not by_id[rig.id]["out_of_date"]
    paths = [f["path"] for f in found["files"]]
    assert paths == [model.body["elements"][0]["path"], rig.body["elements"][0]["path"]]
    model_file = found["files"][0]
    assert model_file["abs_path"] == str(tmp_path / model_file["path"])
    assert model_file["sha256"] == model.body["elements"][0]["sha256"]
    assert model_file["size"] == model.body["elements"][0]["size"]
    assert "exists" not in model_file  # nothing read without verify
    assert found["missing"] == [] and found["cycles"] == [] and found["hidden"] == 0
    assert found["totals"]["records"] == 2 and found["totals"]["files"] == 2

    checked = engine.dependency_closure(anim.id, verify=True)
    assert all(f["ok"] for f in checked["files"]) and checked["totals"]["problems"] == 0
    unprotect(
        tmp_path / model_file["path"]
    )  # read-only (TM5-125); Windows will not delete it otherwise
    (tmp_path / model_file["path"]).unlink()
    broken = engine.dependency_closure(anim.id, verify=True)
    (bad,) = [f for f in broken["files"] if not f["ok"]]
    assert bad["problem"] == "missing on disk" and broken["totals"]["problems"] == 1
    names_only = engine.dependency_closure(rig.id, files=False)
    assert names_only["files"] == [] and "files" not in names_only["root"]
    with pytest.raises(WrongKind):
        engine.dependency_closure(shot["work"].id)


def test_the_closure_marks_cycles_and_reports_missing_and_deleted(engine, shot, assets):
    anim, rig, model = assets["anim"], assets["rig_v1"], assets["model_v1"]
    # Two work versions brought into each other unprotected: a loop.
    model_wv = engine.index.work_versions(assets["model"].id)[0]
    rig_wv = engine.index.work_versions(assets["rig"].id)[0]
    engine.record_ingest(model_wv.id, rig_wv.id, route="dcc.ingest_work_version")
    engine.record_ingest(rig_wv.id, model_wv.id, route="dcc.ingest_work_version")
    found = engine.dependency_closure(model_wv.id)
    (loop,) = found["cycles"]
    assert loop == {
        "from": rig_wv.id,
        "to": model_wv.id,
        "path": [model_wv.id, rig_wv.id, model_wv.id],
    }
    assert found["root"]["cycle"] and found["records"][0]["cycle"]
    assert [n["id"] for n in found["records"]] == [rig_wv.id]  # each once

    engine.delete_version(rig.id)
    engine.record_ingest(anim.id, rig.id, route="dcc.import")
    engine.record_ingest(anim.id, model.id, route="dcc.import")
    ghost = engine.new_work_version(
        shot["work"].id, FakeSceneHandler(stamps=["0" * 26]), derived_from=anim.id
    )
    found = engine.dependency_closure(ghost.id)
    reasons = {(m["id"], m["reason"]) for m in found["missing"]}
    assert ("0" * 26, "unknown") in reasons and (rig.id, "deleted") in reasons
    assert any(n["id"] == rig.id and n["deleted"] for n in found["records"])
    # Purged files are reported the same way.
    engine.projects.annotate(
        engine.principal, model.id, "purged", {"by": "arda", "files": []}, reserved=True
    )
    found = engine.dependency_closure(ghost.id)
    assert (model.id, "purged") in {(m["id"], m["reason"]) for m in found["missing"]}
    assert engine.dependency_ids([ghost.id]) == [
        n["id"] for n in found["records"] if not (n["deleted"] or n["purged"])
    ]


def test_the_closure_counts_what_you_cannot_read(engine, shot, assets, monkeypatch):
    anim, rig, model = assets["anim"], assets["rig_v1"], assets["model_v1"]
    engine.record_ingest(anim.id, rig.id, route="dcc.import")
    real = engine.authorize

    def authorize(action, target_id):
        if target_id == rig.id:
            raise PermissionDenied("no")
        real(action, target_id)

    monkeypatch.setattr(engine, "authorize", authorize)
    found = engine.dependency_closure(anim.id)
    assert found["records"] == [] and found["hidden"] == 1  # nor what only the rig reaches
    assert model.id not in {n["id"] for n in found["records"]}


def test_a_folder_work_version_lists_each_file(engine, shot, tmp_path):
    folder = tmp_path.parent / f"delivery-{tmp_path.name}"
    (folder / "sub").mkdir(parents=True)
    (folder / "a.txt").write_text("a")
    (folder / "sub" / "b.txt").write_text("bb")
    _work, wv, _created = engine.create_work_from_file(shot["category"].id, "plates", folder)
    target = engine.new_work_version(shot["work"].id, StamplessHandler(), ingested=[wv.id])
    found = engine.dependency_closure(target.id)
    (node,) = found["records"]
    assert node["unsafe"] and node["kind"] == "work_version"
    paths = sorted(Path(f["path"]).name for f in found["files"])
    assert paths == ["a.txt", "b.txt"]
    assert {f["size"] for f in found["files"]} == {1, 2}


def test_dependency_problems_for_a_headless_run(engine, shot, assets, tmp_path):
    from tik_manager5.headless import dependency_problems

    anim, rig = assets["anim"], assets["rig_v1"]
    engine.record_ingest(anim.id, rig.id, route="dcc.import")
    assert dependency_problems(engine, anim.id) == []
    unprotect(
        tmp_path / rig.body["elements"][0]["path"]
    )  # read-only (TM5-125); Windows will not delete it otherwise
    (tmp_path / rig.body["elements"][0]["path"]).unlink()
    (problem,) = dependency_problems(engine, anim.id)
    assert problem.startswith("dependency file missing: ")


def test_add_source_takes_only_the_known_sources():
    sources: dict[str, list[str]] = {}
    for source in SOURCES:
        add_source(sources, "abc", source)
    assert sources == {"abc": list(SOURCES)}
    with pytest.raises(ValueError):
        add_source({}, "abc", "stmap")
    with pytest.raises(ValueError):
        add_source({}, "", "stmap")
