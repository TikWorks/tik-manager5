"""Import and Reference through ingestor plugins: the element, the ingestor, the source
category and the stamp (TM5-111)."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from tik_bridge.session import Session
from tik_manager5.plugins import (
    Extractor,
    Ingestor,
    PluginFailure,
    PluginRegistry,
    rank_ingestors,
)
from tik_manager5.workflows import WorkflowRunner

SEEN: list = []
REQUESTS: list = []


class Source(Extractor):
    name = "source"
    dcc = "maya"
    role = "source"

    def extract(self, output_dir, context):
        path = Path(output_dir) / "hero.ma"
        path.write_text("scene")
        return [self.element(path, role="source")]


class Alembic(Extractor):
    name = "alembic"
    dcc = "maya"
    role = "alembic"

    def extract(self, output_dir, context):
        path = Path(output_dir) / "hero.abc"
        path.write_text("abc")
        return [self.element(path, role="alembic")]


class Preview(Extractor):
    name = "preview"
    dcc = "maya"
    role = "preview"

    def extract(self, output_dir, context):
        folder = Path(output_dir) / "hero_preview"
        folder.mkdir()
        pieces = {}
        for camera in ("persp", "front"):
            for frame in (1001, 1002):
                (folder / f"{camera}.{frame}.jpg").write_text(camera)
            pieces[camera] = {"path": f"{camera}.1001-1002#.jpg", "sequential": True}
        return [self.element(folder, role="preview", bundled=True, bundle_info=pieces)]


class ImagePlane(Ingestor):
    name = "image_plane"
    label = "Image Plane"
    dcc = "maya"
    extensions = (".jpg",)
    modes = ("import",)

    def ingest(self, request, context):
        SEEN.append((self.name, request.path.name, request.sequential))
        REQUESTS.append(request)
        context.dcc.write_input_stamp(
            "plane_" + request.path.name.split(".")[0], request.publish_version_id, request.number
        )
        return self.stamp(request)


class IngestAlembic(Ingestor):
    """Bring an Alembic in, the way the publishing category wants it."""

    name = "alembic"
    label = "Ingest Alembic"
    dcc = "maya"
    roles = ("alembic",)
    extensions = (".abc",)
    modes = ("import", "reference")

    def ingest(self, request, context):
        SEEN.append((self.name, request.mode, request.role, context.category, request.path.name))
        SEEN.append(("metadata", dict(context.metadata), dict(context.source_metadata)))
        node = "heroRN" if request.mode == "reference" else "hero_abc"
        context.dcc.write_input_stamp(node, request.publish_version_id, request.number)
        return self.stamp(request)


class AnyFile(Ingestor):
    name = "any_file"
    label = "Import Any File"
    dcc = "maya"
    modes = ("import",)

    def ingest(self, request, context):
        SEEN.append((self.name, request.mode, request.role, context.category, request.path.name))
        context.dcc.write_input_stamp("any", request.publish_version_id, request.number)
        return self.stamp(request)


class Broken(Ingestor):
    name = "broken"
    label = "Broken"
    dcc = "maya"
    extensions = (".abc",)

    def ingest(self, request, context):
        raise PluginFailure("The cache is empty.")


@pytest.fixture
def published(project, handler):
    """Model publishes hero (source + alembic); a fresh animation scene is open."""
    SEEN.clear()
    REQUESTS.clear()
    registry = PluginRegistry()
    for plugin in (Source, Alembic, Preview, IngestAlembic, ImagePlane, AnyFile, Broken):
        registry.register(plugin)
    runner = WorkflowRunner(registry, "maya", dcc_handler=handler)
    session = Session(project["engine"], handler, runner=runner)
    engine = project["engine"]
    model_task = engine.create_task(project["shot"].id, "model", ["Model"])
    (model,) = engine.children(model_task.id, "category")
    engine.set_setting("categories", "Model", {"type": "asset"})
    model_work = session.new_work(model.id, "hero", "model")
    assert model_work.ok
    result = session.publish("hero model")
    assert result.ok, (result.message, result.details)
    assert session.new_work(project["category"].id, "main", "anim").ok
    session.model_work_version = model_work.work_version
    return session, result.publish_version


def _publish_model_again(session):
    """The modeller publishes hero v002; the animator's scene is open again after."""
    anim = session.context().work_version_id
    assert session.open_work_version(session.model_work_version.id).ok
    again = session.publish("hero v2")
    assert again.ok, again.message
    assert session.open_work_version(anim).ok
    return again.publish_version


def test_reference_goes_through_the_best_ingestor_with_the_source_category(published, handler):
    session, pv = published
    result = session.ingest(pv.id, "reference", element="alembic")
    assert result.ok, result.message
    assert SEEN[0] == ("alembic", "reference", "alembic", "Model", "hero.abc")
    assert result.ingested["ingestor"] == "alembic"
    assert "with Ingest Alembic" in result.message
    assert handler.stamps["heroRN"] == (pv.id, 1)
    # The animator's next work version knows it uses the model.
    saved = session.increment_version("with the model")
    assert pv.id in saved.work_version.body["inputs"]


def test_the_artist_can_pick_another_ingestor(published):
    session, pv = published
    result = session.ingest(pv.id, "import", element="alembic", ingestor="any_file")
    assert result.ok, result.message
    assert SEEN[0][0] == "any_file"


def test_an_ingestor_that_cannot_take_the_element_says_so(published):
    session, pv = published
    result = session.ingest(pv.id, "reference", element="alembic", ingestor="any_file")
    assert not result.ok and "any_file cannot reference" in result.message


def test_a_failing_ingestor_is_a_clear_failure(published):
    session, pv = published
    result = session.ingest(pv.id, "import", element="alembic", ingestor="broken")
    assert not result.ok and result.message == "The cache is empty."


def test_the_entry_element_by_default_and_unknown_elements(published):
    session, pv = published
    result = session.ingest(pv.id, "import")
    assert result.ok, result.message
    assert SEEN[0][2] in ("source", "alembic")
    missing = session.ingest(pv.id, "import", element="usd")
    assert not missing.ok and "no usd element" in missing.message


def test_ingestors_lists_what_is_loaded(published):
    session, _pv = published
    names = [e["name"] for e in session.ingestors()]
    assert names == ["alembic", "image_plane", "any_file", "broken"]
    alembic = session.ingestors()[0]
    assert alembic["description"].startswith("Bring an Alembic in, the way the publishing")


def test_rank_ingestors_role_then_extension_then_any():
    entries = [
        {"name": "any", "modes": ["import"]},
        {"name": "ext", "extensions": [".ABC"], "modes": ["import"]},
        {"name": "role", "roles": ["alembic"], "modes": ["import", "reference"]},
        {"name": "usd", "roles": ["usd"], "modes": ["import"]},
    ]
    ranked = rank_ingestors(entries, "alembic", "C:\\pub\\hero.abc")
    assert [(e["name"], e["match"]) for e in ranked] == [
        ("role", "role"),
        ("ext", "extension"),
        ("any", "any"),
    ]
    assert [e["name"] for e in rank_ingestors(entries, "alembic", "x.abc", "reference")] == ["role"]
    assert [e["name"] for e in rank_ingestors(entries, "preview", "x.jpg")] == ["any"]


def test_rank_ingestors_takes_another_roles_file_by_extension():
    entries = [
        {
            "name": "source",
            "roles": ["source"],
            "extensions": [".ma", ".mb"],
            "modes": ["import", "reference"],
        },
        {"name": "rig_only", "roles": ["rig"], "modes": ["import"]},
        {"name": "guides", "roles": ["guides"], "modes": ["import"]},
    ]
    ranked = rank_ingestors(entries, "rig", "C:\\pub\\rig\\hero_rig_v003.mb")
    assert [(e["name"], e["match"]) for e in ranked] == [
        ("rig_only", "role"),
        ("source", "extension"),
    ]
    assert [e["name"] for e in rank_ingestors(entries, "rig", "x.mb", "reference")] == ["source"]
    assert [e["name"] for e in rank_ingestors(entries, "rig", "x.abc")] == ["rig_only"]
    assert [e["name"] for e in rank_ingestors(entries, "rig", "no_suffix")] == ["rig_only"]
    folder = rank_ingestors(entries, "extras", "pub/extras", folder=[".mb"])
    assert [(e["name"], e["match"]) for e in folder] == [("source", "extension")]


def test_inventory_says_what_the_scene_uses_and_updates_a_reference_in_place(published, handler):
    session, pv = published
    assert session.inventory() == []
    assert session.ingest(pv.id, "reference", element="alembic").ok
    (entry,) = session.inventory()
    assert (entry["number"], entry["mode"], entry["role"], entry["ingestor"]) == (
        1,
        "reference",
        "alembic",
        "alembic",
    )
    assert entry["label"] == "model_Model_hero (Model)" and entry["nodes"] == ["heroRN"]
    assert not entry["out_of_date"] and entry["live_number"] == 1

    v2 = _publish_model_again(session)
    (entry,) = session.inventory()
    assert entry["out_of_date"] and entry["live_number"] == 2
    assert [v["number"] for v in entry["versions"]] == [1, 2]

    result = session.update_input(pv.id)
    assert result.ok and result.message == "model_Model_hero is now v002."
    assert handler.repathed == [("heroRN", "hero.abc")]
    assert handler.stamps["heroRN"] == (v2.id, 2)
    assert handler.ingest_notes["heroRN"]["mode"] == "reference"  # the note stays
    assert not session.inventory()[0]["out_of_date"]


def test_an_import_is_removed_and_brought_in_again(published, handler):
    session, pv = published
    assert session.ingest(pv.id, "import", element="alembic").ok
    v2 = _publish_model_again(session)
    SEEN.clear()
    result = session.update_input(pv.id, to=v2.id)
    assert result.ok, result.message
    assert handler.removed == ["hero_abc"]
    assert SEEN[0][:3] == ("alembic", "import", "alembic")
    assert handler.stamps["hero_abc"] == (v2.id, 2)
    assert session.update_input(v2.id).message == "Already up to date."


def test_select_and_remove_an_input(published, handler):
    session, pv = published
    assert session.ingest(pv.id, "reference", element="alembic").ok
    assert session.select_input(pv.id).ok and handler.selected == ["heroRN"]
    assert session.remove_input(pv.id).ok
    assert session.inventory() == []
    assert not session.remove_input(pv.id).ok


def test_a_file_referenced_by_hand_counts_as_an_input(published, handler, project):
    session, pv = published
    abc = next(e for e in pv.body["elements"] if e["role"] == "alembic")
    handler.input_paths = [
        str(project["engine"].ctx.abs_path(abc["path"])),
        "/somewhere/else/plate.exr",  # outside the project: skipped
        str(project["root"] / "not_published.abc"),  # no publish version has it
    ]
    saved = session.increment_version("hand-made reference")
    assert saved.work_version.body["inputs"] == [pv.id]


def test_a_bundle_piece_comes_in_with_its_own_ingestor(published, handler):
    session, pv = published
    preview = next(e for e in pv.body["elements"] if e["role"] == "preview")
    assert preview["bundled"] and sorted(preview["pieces"]) == ["front", "persp"]
    result = session.ingest(pv.id, "import", element="preview", piece="front")
    assert result.ok, result.message
    assert SEEN == [("image_plane", "front.1001-1002#.jpg", True)]
    frames = REQUESTS[0].frames  # recorded at publish, not scanned again (TM5-166)
    assert (frames["first"], frames["last"], frames["padding"]) == (1001, 1002, 4)
    assert result.ingested["piece"] == "front"
    assert handler.ingest_notes["plane_front"]["piece"] == "front"
    missing = session.ingest(pv.id, "import", element="preview", piece="top")
    assert not missing.ok and "has no piece top" in missing.message


def test_a_whole_bundle_comes_in_as_its_folder(published):
    session, pv = published
    whole = session.ingest(pv.id, "import", element="preview")
    assert whole.ok and whole.ingested["piece"] is None
    assert SEEN == [("image_plane", "hero_preview", False)]


def test_a_bundle_folder_only_goes_to_ingestors_for_all_its_pieces():
    entries = [
        {"name": "alembic", "extensions": [".abc"], "modes": ["import"]},
        {"name": "plane", "extensions": [".jpg", ".png"], "modes": ["import"]},
        {"name": "any", "modes": ["import"]},
    ]
    ranked = rank_ingestors(entries, "preview", "pub/v001/preview", folder=[".jpg"])
    assert [e["name"] for e in ranked] == ["plane", "any"]
    mixed = rank_ingestors(entries, "preview", "pub/v001/preview", folder=[".jpg", ".exr"])
    assert [e["name"] for e in mixed] == ["any"]
    assert [e["name"] for e in rank_ingestors(entries, "x", "f", folder=[])] == ["any"]


def test_a_reference_can_follow_live(published, handler):
    session, pv = published
    engine = session.engine
    engine.set_setting("publish", "stable_paths", "none")  # on by default
    engine.publishing.refresh_stable_paths(pv.parent_id)
    missing = session.ingest(pv.id, "reference", element="alembic", follow="live")
    assert not missing.ok and "no LIVE folder" in missing.message

    engine.set_setting("publish", "stable_paths", "live")
    # Turned on after the publish: the first follow writes the LIVE folder.
    result = session.ingest(pv.id, "reference", element="alembic", follow="live")
    assert result.ok, result.message
    assert Path(SEEN[0][4]).name == "hero.abc"
    assert handler.ingest_notes["heroRN"]["follows"] == "live"
    (entry,) = session.inventory()
    assert entry["follows"] == "live"

    v2 = _publish_model_again(session)
    assert session.inventory()[0]["out_of_date"]
    result = session.update_input(pv.id)
    assert result.ok, result.message
    assert Path(handler.repathed_to[-1]).parent.name == "LIVE"
    assert handler.stamps["heroRN"] == (v2.id, 2)


def test_a_promoted_follower_moves_with_promoted_not_live(published, handler):
    session, pv = published
    engine = session.engine
    engine.set_setting("publish", "stable_paths", "live_promoted")
    engine.promote_publish_version(pv.id)
    result = session.ingest(pv.id, "reference", element="alembic", follow="promoted")
    assert result.ok, result.message
    assert SEEN[0][4] == "hero.abc"

    v2 = _publish_model_again(session)  # live moves; PROMOTED stays on v001
    (entry,) = session.inventory()
    assert entry["follows"] == "promoted" and entry["live_number"] == 2
    assert entry["target_number"] == 1 and not entry["out_of_date"]
    assert session.update_input(pv.id).message == "Already up to date."

    engine.promote_publish_version(v2.id)
    (entry,) = session.inventory()
    assert entry["target_number"] == 2 and entry["out_of_date"]
    result = session.update_input(pv.id)
    assert result.ok, result.message
    assert Path(handler.repathed_to[-1]).parent.name == "PROMOTED"
    assert handler.stamps["heroRN"] == (v2.id, 2)


def test_follow_must_name_a_branch(published):
    session, pv = published
    result = session.ingest(pv.id, "reference", element="alembic", follow="latest")
    assert not result.ok and "live or promoted" in result.message


def test_work_from_publish_saves_the_source_as_a_new_work_version(published, handler, project):
    session, pv = published
    model_work = session.model_work_version.parent_id
    anim_scene = handler.scene
    result = session.work_from_publish(pv.id)
    assert result.ok, result.message
    saved = result.work_version
    assert saved.parent_id == model_work and saved.body["number"] == 2
    assert saved.body["from_publish_version"] == pv.id
    assert saved.body["derived_from"] == session.model_work_version.id
    assert saved.body["inputs"][0] == pv.id
    assert saved.body["notes"] == "Work from model_Model_hero publish v001."
    # The open scene is the new work version, never the published file.
    assert handler.scene == str(project["root"] / saved.body["scene_path"])
    assert handler.scene != anim_scene and "publish" not in Path(handler.scene).parts
    assert session.context().work_version_id == saved.id


def test_work_from_publish_into_another_work(published, project):
    session, pv = published
    result = session.work_from_publish(pv.id, category_id=project["category"].id, name="fix")
    assert result.ok, result.message
    work = session.engine.index.get(result.work_version.parent_id)
    assert work.body["name"] == "anim_Animation_fix"
    again = session.work_from_publish(pv.id, work_id=work.id, notes="second try")
    assert again.work_version.body["number"] == 2
    assert again.work_version.body["notes"] == "second try"


def test_a_failed_save_brings_the_previous_scene_back(published, handler, monkeypatch):
    session, pv = published
    before = handler.scene

    def broken(*args, **kwargs):
        raise OSError("The disk is full.")

    monkeypatch.setattr(session.engine, "new_work_version", broken)
    result = session.work_from_publish(pv.id)
    assert not result.ok
    assert result.message == "The disk is full. The scene you had open is back."
    assert handler.scene == before


def test_work_from_publish_needs_a_scene_this_dcc_opens(published):
    session, pv = published
    session.handler.formats = [".blend"]
    result = session.work_from_publish(pv.id)
    assert not result.ok and "no maya scene to work from" in result.message


def test_a_sequence_folder_comes_in_as_its_first_frame_with_its_range(published, project):
    from tik_manager5.plugins import ExtractedElement

    session, _pv = published
    engine = project["engine"]

    def extract(directory):
        plate = directory / "plate"
        plate.mkdir()
        for frame in (1, 2, 3):
            (plate / f"plate.{frame:04d}.jpg").write_text("x")
        return [ExtractedElement("plate", plate, {"colorspace": "sRGB"})]

    pv = engine.publish(session.model_work_version.id, extract, "plate")
    result = session.ingest(pv.id, "import", element="plate")
    assert result.ok, result.message
    assert SEEN == [("image_plane", "plate.0001.jpg", True)]
    request = REQUESTS[0]
    assert request.frames["pattern"] == "plate.####.jpg" and request.frames["last"] == 3
    assert request.colorspace == "sRGB"


def test_open_read_only_opens_a_locked_copy_and_refuses_saves(published, handler, project):
    import stat

    session, pv = published
    result = session.open_read_only(pv.id)
    assert result.ok, result.message
    held = session.read_only()
    assert held["label"] == "read-only model_Model_hero publish v001"
    copy = Path(handler.scene)
    assert copy == Path(held["path"]) and copy.name == "hero.ma"
    assert project["root"] not in copy.parents  # never the published file itself
    assert not os.stat(copy).st_mode & stat.S_IWUSR
    assert session.context_label() == held["label"]
    refused = session.save()
    assert not refused.ok and "read-only model_Model_hero publish v001" in refused.message
    assert "New Version" in refused.message

    # Save New Work keeps a copy as a work version that says where it came from.
    kept = session.new_work(project["category"].id, "fromread", "kept")
    assert kept.ok, kept.message
    assert kept.work_version.body["from_publish_version"] == pv.id
    assert session.read_only() is None and not copy.exists()  # the copy is cleaned up


def test_new_version_of_a_read_only_publish_is_the_next_version_of_its_work(
    published, handler, project
):
    # Arda (13 Dec 2026): New Version works on a read-only publish too, in every DCC:
    # the open scene becomes the next work version of the work it was published from.
    session, pv = published
    engine = project["engine"]
    source = engine.get(pv.body["work_version_id"])
    before = len(engine.index.work_versions(source.parent_id))
    assert session.open_read_only(pv.id).ok
    copy = Path(handler.scene)
    result = session.increment_version("from the publish")
    assert result.ok, result.message
    made = result.work_version
    assert made.parent_id == source.parent_id
    assert made.body["number"] == before + 1 and "from publish v001" in result.message
    assert made.body["from_publish_version"] == pv.id
    assert made.body["derived_from"] == source.id
    assert session.read_only() is None and not copy.exists()  # the copy is cleaned up
    ctx = session.context()
    assert ctx is not None and ctx.work_version_id == made.id  # writable now
    assert session.save().ok


def test_open_read_only_of_a_named_element(published, handler):
    session, pv = published
    result = session.open_read_only(pv.id, element="alembic")
    assert result.ok and Path(handler.scene).name == "hero.abc"
    whole = session.open_read_only(pv.id, element="preview")
    assert not whole.ok and "bundle folder" in whole.message


def test_a_work_version_comes_in_only_after_the_warning(published, handler, project):
    session, _pv = published
    model_wv = session.model_work_version
    refused = session.ingest_work_version(model_wv.id, "reference")
    assert not refused.ok and "not protected" in refused.message
    result = session.ingest_work_version(model_wv.id, "reference", accept_unsafe=True)
    assert result.ok, result.message
    assert "(unprotected)" in result.message
    assert handler.stamps["model_Model_hero_v001RN"] == (model_wv.id, 1)
    assert handler.ingest_notes["model_Model_hero_v001RN"]["unsafe"] is True
    (entry,) = session.inventory()
    assert entry["kind"] == "work_version" and entry["unsafe"]
    assert not entry["out_of_date"]
    saved = session.increment_version("uses the model scene")
    assert model_wv.id in saved.work_version.body["inputs"]

    project["engine"].set_setting("publish", "work_version_ingest", "forbid")
    forbidden = session.ingest_work_version(model_wv.id, "import", accept_unsafe=True)
    assert not forbidden.ok and "does not allow" in forbidden.message


def test_an_unsafe_input_updates_to_its_newest_work_version(published, handler):
    session, _pv = published
    model_wv = session.model_work_version
    assert session.ingest_work_version(model_wv.id, "reference", accept_unsafe=True).ok
    anim = session.context().work_version_id
    assert session.open_work_version(model_wv.id).ok
    newer = session.increment_version("more topo").work_version
    assert session.open_work_version(anim).ok
    (entry,) = session.inventory()
    assert entry["out_of_date"] and entry["live_number"] == newer.body["number"]
    result = session.update_input(model_wv.id)
    assert result.ok, result.message
    assert "work version v" in result.message
    assert not session.inventory()[0]["out_of_date"]


def test_one_version_imported_and_referenced_keeps_both_ways(published, handler):
    """Imported and also referenced: the inventory says both, and an update moves each
    the way it came in (the reference in place, the import brought in again)."""
    session, pv = published
    assert session.ingest(pv.id, "import", element="alembic").ok
    assert session.ingest(pv.id, "reference", element="alembic").ok
    (entry,) = session.inventory()
    assert (entry["mode"], entry["role"]) == ("import + reference", "alembic")
    assert sorted(entry["nodes"]) == ["heroRN", "hero_abc"]

    v2 = _publish_model_again(session)
    SEEN.clear()
    result = session.update_input(pv.id, to=v2.id)
    assert result.ok, result.message
    assert handler.repathed == [("heroRN", "hero.abc")]
    assert handler.removed == ["hero_abc"]
    assert [s[:2] for s in SEEN if s[0] == "alembic"] == [("alembic", "import")]
    assert handler.stamps["heroRN"] == (v2.id, 2) and handler.stamps["hero_abc"] == (v2.id, 2)
