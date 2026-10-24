"""Tik Manager's built-in Houdini validators, extractors and ingestors (TM5-46) against the
scripted fake ``hou`` in ``fake_hou``."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from tik_bridge.handlers.houdini import STAMP_ID_PARM, HoudiniHandler
from tik_bridge.plugins import builtin_folders
from tik_manager5.plugins import (
    IngestRequest,
    PluginContext,
    PluginFailure,
    PluginRegistry,
    PluginSkipped,
    PublishRunner,
    load_plugin_folders,
    run_ingest,
)
from tik_manager5.plugins.ingest import bundle_extensions, ingestor_entry, rank_ingestors

from .fake_hou import Node, Parm, geo_object, make_hou

EXPECTED = {
    "validator": {"fps", "missing_files", "job_paths"},
    "extractor": {"source", "alembic", "usd", "stl"},
    "ingestor": {"source", "alembic", "usd", "stl"},
}


@pytest.fixture
def hou(monkeypatch):
    module = make_hou()
    monkeypatch.setitem(sys.modules, "hou", module)
    return module


@pytest.fixture
def registry(hou):
    found = PluginRegistry()
    load_plugin_folders(found, builtin_folders("houdini"), "houdini")
    assert not found.errors, [e.message for e in found.errors]
    return found


def make(registry, kind, name, tmp_path, **fields):
    plugin = registry.get(kind, name, "houdini").plugin()
    settings = fields.pop("settings", None)
    fields.setdefault("name", "hero")
    fields.setdefault("dcc", HoudiniHandler())
    context = PluginContext(**fields).with_settings(settings or plugin.default_settings())
    out = tmp_path / "publish"
    out.mkdir(exist_ok=True)
    return plugin, context, out


def rops(hou, kind):
    return [c for c in hou.calls if c[0] == "render" and c[2] == kind]


# -- loading ---------------------------------------------------------------------------


def test_every_plugin_loads_from_the_builtin_folder(registry):
    for kind, names in EXPECTED.items():
        found = {i.name for i in registry.plugins(kind, "houdini")}
        assert names <= found, (kind, found)
        for name in names:
            info = registry.get(kind, name, "houdini")
            assert info.scope == "builtin"
            assert info.plugin.dcc == "houdini"


def test_without_houdini_nothing_loads(monkeypatch):
    monkeypatch.setitem(sys.modules, "hou", None)
    assert builtin_folders("houdini") == []


# -- extractors ------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("category", "expected"),
    [
        ("Model", None),
        ("Animation", (1.0, 120.0, 0.5)),
        ("Fx", (1.0, 120.0, 0.5)),
        ("Layout", (1.0, 120.0, 1.0)),
        ("Lighting", (1.0, 120.0, 1.0)),
    ],
)
def test_alembic_frames_per_category(registry, hou, tmp_path, category, expected):
    geo_object(hou, "hero")
    settings = registry.get("extractor", "alembic", "houdini").plugin().default_settings()
    for group in ("Animation", "Fx"):
        settings[group]["sub_steps"] = 2
    plugin, context, out = make(
        registry, "extractor", "alembic", tmp_path, category=category, settings=settings
    )
    (element,) = plugin.extract(out, context)
    assert element.path == out / "hero.abc"
    assert element.path.read_bytes() == b"rop_alembic"
    (render,) = rops(hou, "rop_alembic")
    # The network is gone: read the ROP's parameters as they were when it was destroyed.
    trange = hou.last_parms[render[1]]["trange"]
    if expected is None:
        assert trange == "off"
    else:
        parms = hou.last_parms[render[1]]
        assert trange == "normal"
        assert (parms["f1"], parms["f2"], parms["f3"]) == expected
    # The temporary network is destroyed and nothing else is touched.
    assert "/obj/__tik_export_alembic" in hou.destroyed
    assert not [p for p in hou.nodes if "__tik_export" in p]
    assert "/obj/hero" in hou.nodes


def test_alembic_exports_displayed_geometry_only(registry, hou, tmp_path):
    geo_object(hou, "hero")
    geo_object(hou, "hidden", display=False)
    Node(hou, "/obj/cam1", "cam")
    plugin, context, out = make(registry, "extractor", "alembic", tmp_path, category="Model")
    plugin.extract(out, context)
    merge = hou.last_parms["/obj/__tik_export_alembic/object_merge1"]
    assert merge["numobj"] == 1
    assert merge["objpath1"] == "/obj/hero"
    assert merge["pack"] is True


def test_objects_setting_picks_by_pattern(registry, hou, tmp_path):
    geo_object(hou, "hero_body")
    geo_object(hou, "hero_hair", display=False)
    geo_object(hou, "set")
    settings = registry.get("extractor", "alembic", "houdini").plugin().default_settings()
    settings["objects"] = "/obj/hero_* set"
    plugin, context, out = make(registry, "extractor", "alembic", tmp_path, settings=settings)
    plugin.extract(out, context)
    merge = hou.last_parms["/obj/__tik_export_alembic/object_merge1"]
    assert [merge[f"objpath{i}"] for i in range(1, merge["numobj"] + 1)] == [
        "/obj/hero_body",
        "/obj/hero_hair",
        "/obj/set",
    ]
    settings["objects"] = "/obj/nothing*"
    plugin, context, out = make(registry, "extractor", "alembic", tmp_path, settings=settings)
    with pytest.raises(PluginFailure, match="No object matches"):
        plugin.extract(out, context)


def test_objects_pattern_never_picks_the_sops_inside_an_object(registry, hou, tmp_path):
    geo_object(hou, "hero")
    Node(hou, "/obj/hero/file1", "file")
    Node(hou, "/obj/hero/OUT", "null")
    Node(hou, "/obj/rig", "subnet")
    Node(hou, "/obj/rig/hero_prop", "geo")
    Node(hou, "/obj/rig/hero_prop/OUT", "null")
    settings = registry.get("extractor", "alembic", "houdini").plugin().default_settings()
    settings["objects"] = "/obj/hero* /obj/rig/hero*"
    plugin, context, out = make(registry, "extractor", "alembic", tmp_path, settings=settings)
    plugin.extract(out, context)
    merge = hou.last_parms["/obj/__tik_export_alembic/object_merge1"]
    assert [merge[f"objpath{i}"] for i in range(1, merge["numobj"] + 1)] == [
        "/obj/hero",
        "/obj/rig/hero_prop",
    ]
    settings["objects"] = "OUT"  # a bare name matches objects, not SOPs
    plugin, context, out = make(registry, "extractor", "alembic", tmp_path, settings=settings)
    with pytest.raises(PluginFailure, match="No object matches"):
        plugin.extract(out, context)
    settings = registry.get("extractor", "stl", "houdini").plugin().default_settings()
    settings["objects"] = "/obj/hero*"
    plugin, context, out = make(registry, "extractor", "stl", tmp_path, settings=settings)
    (element,) = plugin.extract(out, context)
    assert sorted(p.name for p in element.path.iterdir()) == ["hero.stl"]


def test_nothing_to_export_skips(registry, hou, tmp_path):
    plugin, context, out = make(registry, "extractor", "usd", tmp_path)
    with pytest.raises(PluginSkipped, match="no displayed geometry"):
        plugin.extract(out, context)


def test_apprentice_cannot_write_alembic(registry, hou, tmp_path):
    hou.license = "Apprentice"
    geo_object(hou, "hero")
    plugin, context, out = make(registry, "extractor", "alembic", tmp_path)
    with pytest.raises(PluginSkipped, match="Apprentice"):
        plugin.extract(out, context)


def test_a_failed_rop_fails_clearly_and_cleans_up(registry, hou, tmp_path):
    geo_object(hou, "hero")
    hou.fail_render = "Error: cannot write to /publish\nmore detail"
    plugin, context, out = make(registry, "extractor", "alembic", tmp_path)
    with pytest.raises(PluginFailure, match="Alembic export failed: Error: cannot write") as exc:
        plugin.extract(out, context)
    assert "more detail" in exc.value.detail
    assert not [p for p in hou.nodes if "__tik_export" in p]


@pytest.mark.parametrize(
    ("license_category", "suffix"),
    [("Commercial", ".usd"), ("Indie", ".usdlc"), ("Apprentice", ".usdnc")],
)
def test_usd_suffix_follows_the_license(registry, hou, tmp_path, license_category, suffix):
    hou.license = license_category
    geo_object(hou, "hero")
    plugin, context, out = make(registry, "extractor", "usd", tmp_path, category="Layout")
    (element,) = plugin.extract(out, context)
    assert element.path.name == "hero" + suffix
    (render,) = rops(hou, "usdexport")
    parms = hou.last_parms[render[1]]
    assert parms["trange"] == "normal"
    assert (parms["f1"], parms["f2"]) == (1.0, 120.0)


def test_stl_writes_one_file_per_object(registry, hou, tmp_path):
    geo_object(hou, "rock")
    Node(hou, "/obj/sub", "subnet")
    Node(hou, "/obj/sub/rock", "geo")
    plugin, context, out = make(registry, "extractor", "stl", tmp_path)
    (element,) = plugin.extract(out, context)
    assert element.path == out / "hero_stl"
    assert sorted(p.name for p in element.path.iterdir()) == ["rock.stl", "rock_1.stl"]
    assert element.meta["bundled"] is True
    assert set(element.meta["bundle_info"]) == {"rock", "rock_1"}
    assert len(rops(hou, "rop_geometry")) == 2


def test_source_copies_the_saved_scene(registry, hou, tmp_path):
    scene = tmp_path / "work" / "hero_v003.hiplc"
    scene.parent.mkdir()
    HoudiniHandler()._save_as(str(scene))  # Commercial: writes .hiplc as asked
    plugin, context, out = make(registry, "extractor", "source", tmp_path)
    (element,) = plugin.extract(out, context)
    assert element.path == out / "hero.hiplc"
    assert element.path.read_bytes() == scene.read_bytes()
    assert not [c for c in hou.calls if c[0] == "saveAsBackup"]


def test_source_of_an_unsaved_scene_goes_through_a_backup(registry, hou, tmp_path):
    scene = tmp_path / "hero_v003.hip"
    HoudiniHandler()._save_as(str(scene))
    hou.hipFile.dirty = True
    plugin, context, out = make(registry, "extractor", "source", tmp_path)
    (element,) = plugin.extract(out, context)
    assert element.path == out / "hero.hip"
    assert element.path.read_text() == "backup of " + str(scene)
    assert hou.hipFile.path() == str(scene)  # never renamed
    assert hou.hipFile.hasUnsavedChanges()
    assert not list(tmp_path.glob("*_bak1*"))  # moved, not left behind


def test_source_in_hython_copies_the_scene_the_handler_saved(registry, hou, tmp_path):
    """hython reports unsaved changes even right after a save: the handler's own view
    decides, so a headless publish copies the sealed work version byte for byte."""
    hou.ui_available = False
    handler = HoudiniHandler()
    scene = tmp_path / "work" / "hero_v003.hip"
    scene.parent.mkdir()
    handler.save_as(str(scene))
    hou.hipFile.dirty = True  # what hython reports
    plugin, context, out = make(registry, "extractor", "source", tmp_path, dcc=handler)
    (element,) = plugin.extract(out, context)
    assert element.path.read_bytes() == scene.read_bytes()
    assert not [c for c in hou.calls if c[0] == "saveAsBackup"]

    hou.node("/obj").createNode("geo", "ball")  # changed since the save
    out2 = tmp_path / "publish2"
    out2.mkdir()
    (element,) = plugin.extract(out2, context)
    assert [c for c in hou.calls if c[0] == "saveAsBackup"]


def test_runner_extracts_all_formats_into_one_folder(registry, hou, tmp_path):
    geo_object(hou, "hero")
    HoudiniHandler()._save_as(str(tmp_path / "hero_v001.hip"))
    runner = PublishRunner(registry, "houdini")
    outcomes = runner.extract(
        tmp_path / "v003",
        runner.context(category="Animation", name="hero", publish_version=3),
        extractors=["source", "alembic", "usd", "stl"],
    )
    assert {o.plugin: o.state for o in outcomes} == dict.fromkeys(EXPECTED["extractor"], "ok"), [
        o.message for o in outcomes
    ]
    assert sorted(p.name for p in (tmp_path / "v003").iterdir()) == [
        "hero.abc",
        "hero.hip",
        "hero.usd",
        "hero_stl",
    ]


# -- validators ------------------------------------------------------------------------


def run_check(registry, name, tmp_path, **fields):
    plugin, context, _out = make(registry, "validator", name, tmp_path, **fields)
    return plugin, context, plugin.run(context)


def test_fps_checks_and_fixes_keeping_the_ranges(registry, hou, tmp_path):
    _p, _c, result = run_check(registry, "fps", tmp_path)
    assert result.passed and "No fps metadata" in result.message
    plugin, context, result = run_check(registry, "fps", tmp_path, metadata={"fps": 25})
    assert not result.passed
    assert "24 fps; the metadata says 25" in result.message
    fixed = result.fix()
    assert fixed.passed
    assert hou.current_fps == 25
    assert hou.playbar.frame_range == (1.0, 120.0)


def test_missing_files_lists_reading_nodes_only(registry, hou, tmp_path):
    present = tmp_path / "rock.abc"
    present.write_bytes(b"abc")
    geo = geo_object(hou, "set")
    ok = Node(hou, "/obj/set/rock", "alembic")
    ok.parms["fileName"].set(str(present))
    bad = Node(hou, "/obj/set/tree", "alembic")
    bad.parms["fileName"].set("$JOB/cache/tree.abc")
    hou.env["JOB"] = str(tmp_path)
    rop = Node(hou, "/out/geo1", "rop_geometry")
    rop.parms["sopoutput"].set(str(tmp_path / "not_yet.bgeo.sc"))  # an output
    locked = Node(hou, "/obj/asset", "asset")
    locked.locked_hda = True
    inner = Node(hou, "/obj/asset/file1", "file")
    inner.parms["file"].set("/nowhere/x.bgeo")
    stage = Node(hou, "/stage", "lopnet")  # Houdini makes its gallery when it needs one
    stage.parms["rendergallerysource"].set("$HIP/galleries/untitled.stage/rendergallery.db")
    assert geo.path() == "/obj/set"
    _plugin, _context, result = run_check(registry, "missing_files", tmp_path)
    assert not result.passed
    assert result.message == "1 file is missing, read by 1 node: tree.abc"
    assert result.items == ("/obj/set/tree",)
    result.select()
    assert bad.selected and not ok.selected


def test_job_paths_warns_and_fixes_project_paths(registry, hou, tmp_path):
    hou.env["JOB"] = str(tmp_path).replace("\\", "/")
    (tmp_path / "cache").mkdir()
    inside = Node(hou, "/obj/a", "file")
    inside.parms["file"].set(str(tmp_path / "cache" / "a.bgeo"))
    outside = Node(hou, "/obj/b", "file")
    outside.parms["file"].set("/library/b.bgeo")
    good = Node(hou, "/obj/c", "file")
    good.parms["file"].set("$JOB/cache/c.bgeo")
    _plugin, _context, result = run_check(registry, "job_paths", tmp_path)
    assert result.passed  # a warning
    assert result.state.value == "warning"
    assert result.message == "1 path under the project without $JOB; 1 file outside the project."
    assert set(result.items) == {"/obj/a", "/obj/b"}
    fixed = result.fix()
    assert inside.parms["file"].unexpandedString() == "$JOB/cache/a.bgeo"
    assert outside.parms["file"].unexpandedString() == "/library/b.bgeo"
    assert fixed.message == "1 file outside the project."


# -- ingestors -------------------------------------------------------------------------


def ingest(registry, name, path, mode="import", role="alembic"):
    plugin = registry.get("ingestor", name, "houdini").plugin()
    request = IngestRequest("pv-1", 4, role, Path(path), mode)
    return run_ingest(plugin, request, PluginContext(dcc=HoudiniHandler(), category="Model"))


def stamped(hou):
    return {
        n.path(): n.parms[STAMP_ID_PARM].eval()
        for n in hou.nodes.values()
        if STAMP_ID_PARM in n.parms
    }


def test_alembic_and_usd_ingest_make_loaders_and_stamp_them(registry, hou, tmp_path):
    abc = tmp_path / "hero.abc"
    abc.write_bytes(b"abc")
    ingest(registry, "alembic", abc, "reference")
    assert stamped(hou) == {"/obj/hero/hero": "pv-1"}
    usd = tmp_path / "set.usd"
    usd.write_bytes(b"usd")
    ingest(registry, "usd", usd, "reference", role="usd")
    ingest(registry, "usd", usd, "import", role="usd")
    kinds = {hou.nodes[p].type_name for p in stamped(hou) if p.startswith("/stage")}
    assert kinds == {"reference", "sublayer"}


def test_source_ingest_merges_only(registry, hou, tmp_path):
    plugin = registry.get("ingestor", "source", "houdini").plugin()
    assert plugin.modes == ("import",)
    scene = tmp_path / "fx.hip"
    scene.write_text("hip")
    ingest(registry, "source", scene, role="source")
    assert stamped(hou)["/obj/merged_geo"] == "pv-1"


def test_geometry_bundle_comes_in_whole(registry, hou, tmp_path):
    bundle = tmp_path / "hero_stl"
    bundle.mkdir()
    for name in ("a.stl", "b.stl", "notes.txt"):
        (bundle / name).write_bytes(b"x")
    ingest(registry, "stl", bundle, role="stl")
    assert sorted(stamped(hou)) == ["/obj/a/a", "/obj/b/b"]
    empty = tmp_path / "empty"
    empty.mkdir()
    with pytest.raises(PluginFailure, match="holds no geometry"):
        ingest(registry, "stl", empty, role="stl")


def test_geometry_ingest_takes_compressed_bgeo(registry, hou, tmp_path):
    """``.bgeo.sc`` (Houdini's default cache) and ``.bgeo.gz`` are matched on their last
    suffix; ingest() then checks the whole extension."""
    plugin = registry.get("ingestor", "stl", "houdini").plugin
    entries = [ingestor_entry(plugin)]
    for name in ("sim.bgeo.sc", "sim.bgeo.gz", "sim.bgeo"):
        path = tmp_path / name
        path.write_bytes(b"x")
        assert [e["name"] for e in rank_ingestors(entries, "cache", str(path), "import")] == ["stl"]
        assert plugin().accepts("cache", path, "import")
    piece = {"bundled": True, "pieces": {"a": {"path": "a.bgeo.sc", "extension": ".sc"}}}
    ranked = rank_ingestors(entries, "cache", str(tmp_path), folder=bundle_extensions(piece))
    assert [e["name"] for e in ranked] == ["stl"]
    ingest(registry, "stl", tmp_path / "sim.bgeo.sc", role="cache")
    assert stamped(hou) == {"/obj/sim/sim": "pv-1"}
    archive = tmp_path / "archive.tar.gz"
    archive.write_bytes(b"x")
    with pytest.raises(PluginFailure, match="not a geometry file"):
        ingest(registry, "stl", archive, role="cache")


def test_parm_eval_expands_job(hou):
    node = Node(hou, "/obj/x", "file")
    node.parms["file"] = Parm("$JOB/a.bgeo", node=node)
    hou.env["JOB"] = "/proj"
    assert node.parm("file").eval() == "/proj/a.bgeo"


# -- preview ---------------------------------------------------------------------------


def preview(registry, tmp_path, **fields):
    settings = registry.get("extractor", "preview", "houdini").plugin().default_settings()
    settings.update(fields.pop("settings", {}))
    settings.update(start_frame=1001, end_frame=1003)
    fields.setdefault("preview", {"post_conversion": False})
    return make(registry, "extractor", "preview", tmp_path, settings=settings, **fields)


def test_preview_flipbooks_every_camera_and_puts_the_view_back(registry, hou, tmp_path):
    Node(hou, "/obj/shotCam", "cam")
    Node(hou, "/obj/rig", "subnet")
    Node(hou, "/obj/rig/shotCam", "cam")
    plugin, context, out = preview(
        registry,
        tmp_path,
        metadata={"resolution": [1280, 720]},
        settings={"resolution": [1280, 720]},
    )
    (element,) = plugin.extract(out, context)
    assert element.path == out / "hero_preview"
    assert set(element.meta["bundle_info"]) == {"shotCam", "shotCam_1"}
    assert element.meta["bundle_info"]["shotCam"]["path"] == "shotCam.1001-1003#.jpg"
    flips = [c for c in hou.calls if c[0] == "flipbook"]
    assert [c[2] for c in flips] == ["/obj/shotCam", "/obj/rig/shotCam"]
    assert flips[0][1]["resolution"] == (1280, 720)
    assert flips[0][1]["frameRange"] == (1001.0, 1003.0)
    assert flips[0][1]["outputToMPlay"] is False
    # The viewport looks through what it looked through before.
    assert hou.viewer.viewport.camera() is None
    assert hou.viewer.viewport.view == "perspective view"


def test_preview_takes_the_project_size_and_converts(registry, hou, tmp_path, monkeypatch):
    from tik_manager5 import media

    Node(hou, "/obj/cam1", "cam")
    made = []

    def fake_convert(sequence, folder, output, fps, crf, ffmpeg, codec="h264"):
        made.append((Path(output).name, fps, crf))
        Path(output).write_bytes(b"mp4")
        return Path(output)

    monkeypatch.setattr(media, "find_ffmpeg", lambda configured=None: "/bin/ffmpeg")
    monkeypatch.setattr(media, "sequence_to_video", fake_convert)
    project = {"resolution": [2048, 858], "resolution_percentage": 50, "crf_value": 18}
    plugin, context, out = preview(registry, tmp_path, preview=project)
    images, review = plugin.extract(out, context)
    flip = next(c for c in hou.calls if c[0] == "flipbook")
    assert flip[1]["resolution"] == (1024, 429)
    assert review.role == "review" and review.path == out / "hero_review.mp4"
    assert made == [("hero_review.mp4", 24.0, 18)]


def test_preview_skips_without_a_viewport_or_camera(registry, hou, tmp_path):
    plugin, context, out = preview(registry, tmp_path)
    with pytest.raises(PluginSkipped, match="no camera"):
        plugin.extract(out, context)
    hou.ui_available = False
    with pytest.raises(PluginSkipped, match="hython"):
        plugin.extract(out, context)


def test_preview_failure_still_puts_the_view_back(registry, hou, tmp_path):
    cam = Node(hou, "/obj/cam1", "cam")
    other = Node(hou, "/obj/cam2", "cam")
    hou.viewer.viewport.setCamera(other)
    hou.fail_render = "no OpenGL"
    plugin, context, out = preview(registry, tmp_path)
    with pytest.raises(PluginFailure, match="no OpenGL"):
        plugin.extract(out, context)
    assert hou.viewer.viewport.camera() is other
    assert cam.path() == "/obj/cam1"
