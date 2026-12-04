"""Nuke attached to the hub (TM5-47): the built-in validators, extractors and ingestors,
the handler's scene-inventory methods, the script callbacks and the launcher, against the
scripted fake ``nuke`` in ``fake_nuke``."""

from __future__ import annotations

import sys
import types
from pathlib import Path

import pytest

from tik_bridge.handlers import nuke as nuke_handler
from tik_bridge.handlers.nuke import STAMP_ID_KNOB, NukeHandler, set_project_directory
from tik_bridge.nuke_setup import launch, startup
from tik_bridge.plugins import builtin_folders
from tik_bridge.session import Session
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

from .fake_nuke import Node, make_nuke, write_node

EXPECTED = {
    "validator": {"fps", "frame_range", "write_paths"},
    "extractor": {"source", "render", "preview"},
    "ingestor": {"source", "sequence", "geometry"},
}


@pytest.fixture
def nuke(monkeypatch):
    module = make_nuke()
    monkeypatch.setitem(sys.modules, "nuke", module)
    monkeypatch.delenv("TIK_PROJECT_ROOT", raising=False)
    return module


@pytest.fixture
def registry(nuke):
    found = PluginRegistry()
    load_plugin_folders(found, builtin_folders("nuke"), "nuke")
    assert not found.errors, [e.message for e in found.errors]
    return found


def make(registry, kind, name, tmp_path, **fields):
    plugin = registry.get(kind, name, "nuke").plugin()
    settings = plugin.default_settings()
    settings.update(fields.pop("settings", {}))
    fields.setdefault("name", "comp")
    fields.setdefault("dcc", NukeHandler())
    context = PluginContext(**fields).with_settings(settings)
    out = tmp_path / "publish"
    out.mkdir(exist_ok=True)
    return plugin, context, out


def test_every_plugin_loads_from_the_builtin_folder(registry):
    for kind, names in EXPECTED.items():
        found = {i.name for i in registry.plugins(kind, "nuke")}
        assert names <= found, (kind, found)


def test_without_nuke_nothing_loads(monkeypatch):
    monkeypatch.setitem(sys.modules, "nuke", None)
    assert builtin_folders("nuke") == []


# -- render ------------------------------------------------------------------------------


def test_render_writes_each_write_and_puts_it_back(registry, nuke, tmp_path):
    nuke.root_node["first_frame"]._value = 1001
    nuke.root_node["last_frame"]._value = 1003
    beauty = write_node(nuke, "Write1", file="/renders/beauty.####.dpx", file_type="dpx")
    write_node(nuke, "WriteOff", file="/renders/off.####.exr", disable=True)
    plugin, context, out = make(registry, "extractor", "render", tmp_path)
    (element,) = plugin.extract(out, context)
    assert element.path == out / "comp_render"
    info = element.meta["bundle_info"]
    assert info == {
        "Write1": {
            "extension": ".exr",
            "path": "Write1.1001-1003#.exr",
            "sequential": True,
            "colorspace": "scene_linear",
        }
    }
    (rendered,) = nuke.rendered
    assert rendered["file_type"] == "exr"
    assert rendered["file"].endswith("comp_render/Write1.####.exr")
    # The artist's Write is as it was, and the script is not left modified.
    assert beauty["file"].value() == "/renders/beauty.####.dpx"
    assert beauty["file_type"].value() == "dpx"
    assert not nuke.modified()


def test_render_keeps_node_format_and_overrides_colorspace(registry, nuke, tmp_path):
    write_node(nuke, "Write1", file="/x.####.jpg", file_type="jpeg", colorspace="sRGB")
    settings = {"file_format": "node", "colorspace": "ACEScg", "start_frame": 1, "end_frame": 2}
    plugin, context, out = make(registry, "extractor", "render", tmp_path, settings=settings)
    (element,) = plugin.extract(out, context)
    piece = element.meta["bundle_info"]["Write1"]
    assert piece["path"] == "Write1.1-2#.jpg"
    assert piece["colorspace"] == "ACEScg"
    assert nuke.toNode("Write1")["colorspace"].value() == "sRGB"


def test_render_failure_still_puts_the_write_back(registry, nuke, tmp_path):
    write = write_node(nuke, "Write1", file="/renders/a.####.exr")
    nuke.fail_execute = "Write1: cannot open file for writing"
    plugin, context, out = make(registry, "extractor", "render", tmp_path)
    with pytest.raises(PluginFailure, match="Rendering Write1 failed: Write1: cannot open"):
        plugin.extract(out, context)
    assert write["file"].value() == "/renders/a.####.exr"


def test_render_without_writes_skips(registry, nuke, tmp_path):
    plugin, context, out = make(registry, "extractor", "render", tmp_path)
    with pytest.raises(PluginSkipped, match="no enabled Write"):
        plugin.extract(out, context)


# -- source ------------------------------------------------------------------------------


def test_source_copies_the_saved_script(registry, nuke, tmp_path):
    scene = tmp_path / "comp_v003.nk"
    NukeHandler().save_as(str(scene))
    plugin, context, out = make(registry, "extractor", "source", tmp_path)
    (element,) = plugin.extract(out, context)
    assert element.path == out / "comp.nk"
    assert element.path.read_bytes() == scene.read_bytes()


def test_source_of_a_modified_script_never_renames_it(registry, nuke, tmp_path):
    scene = tmp_path / "comp_v003.nknc"
    nuke.env["nc"] = True
    NukeHandler().save_as(str(scene))
    nuke.root_node.modified = True
    plugin, context, out = make(registry, "extractor", "source", tmp_path)
    (element,) = plugin.extract(out, context)
    assert element.path == out / "comp.nknc"
    assert element.path.read_text() == "#! temp copy of " + str(scene).replace("\\", "/")
    assert nuke.root_node["name"].value() == str(scene).replace("\\", "/")
    assert nuke.modified()


def test_runner_publishes_source_and_render(registry, nuke, tmp_path):
    NukeHandler().save_as(str(tmp_path / "comp_v001.nk"))
    write_node(nuke, "Write1", file="/x.####.exr")
    runner = PublishRunner(registry, "nuke", studio_settings={"render": {"end_frame": 1002}})
    outcomes = runner.extract(
        tmp_path / "v002", runner.context(category="Comp", name="comp", publish_version=2)
    )
    states = {o.plugin: o.state for o in outcomes}
    # No Viewer is open in this script, so its (optional) preview skips.
    assert states == {"source": "ok", "render": "ok", "preview": "skipped"}, [
        o.message for o in outcomes
    ]
    assert sorted(p.name for p in (tmp_path / "v002").iterdir()) == ["comp.nk", "comp_render"]


# -- validators ------------------------------------------------------------------------------


def check(registry, name, tmp_path, **fields):
    plugin, context, _out = make(registry, "validator", name, tmp_path, **fields)
    return plugin.run(context)


def test_fps_and_frame_range_check_and_fix(registry, nuke, tmp_path):
    assert check(registry, "frame_range", tmp_path).passed
    result = check(
        registry, "frame_range", tmp_path, metadata={"start_frame": 1001, "end_frame": 1050}
    )
    assert result.message == "The script runs 1001-1100; the metadata says 1001-1050."
    assert result.fix().passed
    assert nuke.root_node["last_frame"].value() == 1050
    result = check(registry, "fps", tmp_path, metadata={"fps": 25})
    assert not result.passed and result.fix().passed
    assert nuke.root_node["fps"].value() == 25


def test_write_paths(registry, nuke, project, tmp_path):
    root = Path(project["root"])
    NukeHandler().save_as(str(root / "comp" / "comp_v001.nk"))
    assert check(registry, "write_paths", tmp_path).message == "No Write nodes."
    empty = write_node(nuke, "WriteEmpty")
    result = check(registry, "write_paths", tmp_path)
    assert not result.passed and result.message == "WriteEmpty has no file to write."
    result.select()
    assert empty.selected
    empty["file"].setValue(str(root / "renders" / "a.####.exr"))
    write_node(nuke, "WriteOut", file="/elsewhere/b.####.exr")
    result = check(registry, "write_paths", tmp_path)
    assert result.passed and result.state.value == "warning"
    assert result.message == "1 Write writes outside the project."
    assert result.items == ("WriteOut",)


# -- ingest ------------------------------------------------------------------------------


def ingest(registry, name, path, mode="import", **fields):
    plugin = registry.get("ingestor", name, "nuke").plugin()
    request = IngestRequest("pv-1", 3, fields.pop("role", "render"), Path(path), mode, **fields)
    return run_ingest(plugin, request, PluginContext(dcc=NukeHandler(), category="Comp"))


def stamped(nuke):
    return {
        n.fullName(): n.knob(STAMP_ID_KNOB).value() for n in nuke.all_nodes if n.knob(STAMP_ID_KNOB)
    }


def test_sequence_ingest_sets_range_and_colorspace(registry, nuke, tmp_path):
    first = tmp_path / "plate.1001.exr"
    first.write_bytes(b"x")
    frames = {"pattern": "plate.####.exr", "first": 1001, "last": 1100}
    ingest(registry, "sequence", first, sequential=True, frames=frames, colorspace="ACEScg")
    (read,) = [n for n in nuke.all_nodes if n.node_class == "Read"]
    assert read["file"].value() == (tmp_path / "plate.####.exr").as_posix()
    assert (read["first"].value(), read["last"].value()) == (1001, 1100)
    assert (read["origfirst"].value(), read["origlast"].value()) == (1001, 1100)
    assert read["colorspace"].value() == "ACEScg"
    assert stamped(nuke) == {read.fullName(): "pv-1"}


def test_render_bundle_comes_in_whole(registry, nuke, tmp_path):
    bundle = tmp_path / "comp_render"
    bundle.mkdir()
    for name in ("Write1.0001.exr", "Write1.0002.exr", "Write2.0001.jpg", "notes.txt"):
        (bundle / name).write_bytes(b"x")
    ingest(registry, "sequence", bundle)
    reads = sorted(
        (n["file"].value(), n["first"].value(), n["last"].value()) for n in nuke.all_nodes
    )
    assert reads == [
        ((bundle / "Write1.####.exr").as_posix(), 1, 2),
        ((bundle / "Write2.####.jpg").as_posix(), 1, 1),
    ]
    assert len(stamped(nuke)) == 2


def test_bundle_takes_underscore_framed_sequences(registry, nuke, tmp_path):
    """``plate_1001.dpx`` is a sequence to the engine, so it is one to the ingest too."""
    bundle = tmp_path / "plates"
    bundle.mkdir()
    for name in ("plate_1001.dpx", "plate_1002.dpx", "beauty.1001.exr", "beauty.1002.exr"):
        (bundle / name).write_bytes(b"x")
    (bundle / "notes.txt").write_text("x")
    ingest(registry, "sequence", bundle)
    reads = sorted(
        (n["file"].value(), n["first"].value(), n["last"].value()) for n in nuke.all_nodes
    )
    assert reads == [
        ((bundle / "beauty.####.exr").as_posix(), 1001, 1002),
        ((bundle / "plate_####.dpx").as_posix(), 1001, 1002),
    ]


def test_still_and_geometry_and_script(registry, nuke, tmp_path):
    still = tmp_path / "ref.jpg"
    still.write_bytes(b"x")
    ingest(registry, "sequence", still, role="image")
    read = nuke.all_nodes[-1]
    assert read["file"].value() == still.as_posix()
    assert read.knob("first") is None  # a still is not a sequence
    ingest(registry, "geometry", tmp_path / "cam.abc", role="alembic")
    assert nuke.all_nodes[-1].node_class == "ReadGeo2"
    ingest(registry, "source", tmp_path / "bg.nk", "reference", role="source")
    assert nuke.all_nodes[-1].node_class == "Precomp"
    assert len(stamped(nuke)) == 3


# -- the handler's scene inventory ---------------------------------------------------------


def test_read_input_paths_resolve_as_nuke_reads_them(nuke, tmp_path, monkeypatch):
    """A relative Read resolves in the project directory, not the process's cwd; a path
    saved on another OS is mapped as the filename filter maps it."""
    handler = NukeHandler()
    nuke.root()["project_directory"].setValue(str(tmp_path))
    read = nuke.nodes.Read()
    read["file"].setValue("publish/plate.####.exr")
    assert handler.read_input_paths() == [str(tmp_path / "publish" / "plate.####.exr")]
    read["file"].setValue("Z:/proj/publish/a.exr")
    monkeypatch.setattr(nuke_handler, "_REMAP", {"Z:/proj": str(tmp_path)})
    assert handler.read_input_paths() == [str(tmp_path / "publish" / "a.exr")]
    nuke.root()["project_directory"].setValue("")
    nuke.root()["name"].setValue(str(tmp_path / "comp" / "main_v001.nk"))
    read["file"].setValue("plates/bg.exr")
    assert handler.read_input_paths() == [str(tmp_path / "comp" / "plates" / "bg.exr")]


def test_inventory_methods(nuke, tmp_path):
    handler = NukeHandler()
    (read,) = handler.ingest(str(tmp_path / "plate.####.exr"), "pv-1", 1)
    handler.write_ingest_info(read, {"role": "render", "mode": "import", "ingestor": "sequence"})
    assert handler.ingest_info(read)["ingestor"] == "sequence"
    assert handler.read_input_paths() == [str(tmp_path / "plate.####.exr")]
    assert handler.replace_input(read, str(tmp_path / "v2" / "plate.####.exr")) is True
    assert nuke.toNode(read)["file"].value().endswith("v2/plate.####.exr")
    blur = Node(nuke, "Blur", "Blur1")
    assert handler.replace_input(blur, "/x") is False
    # A bundle's folder or a TM4 range is not one file: the session brings it in again.
    assert handler.replace_input(read, str(tmp_path)) is False
    assert handler.replace_input(read, str(tmp_path / "cam.1001-1100#.jpg")) is False
    assert nuke.toNode(read)["file"].value().endswith("v2/plate.####.exr")
    handler.select_nodes([read])
    assert nuke.toNode(read).selected
    handler.remove_input(read)
    assert nuke.toNode(read) is None
    with pytest.raises(LookupError):
        handler.remove_input("Nothing1")


def test_inventory_update_brings_a_render_bundle_in_again(nuke, project):
    from tik_manager5.plugins import ExtractedElement

    engine = project["engine"]
    session = Session(engine, NukeHandler())
    made = session.new_work(project["category"].id, "comp", "comp")
    assert made.ok, made.message
    versions = []
    for number in (1, 2):

        def extract(directory, number=number):
            bundle = directory / "render"
            bundle.mkdir()
            for frame in (1, 2):
                (bundle / f"Write1.{frame:04d}.exr").write_text(f"v{number}")
            (bundle / "Write2.0001.jpg").write_text(f"v{number}")
            return [ExtractedElement("render", bundle)]

        versions.append(engine.publish(made.work_version.id, extract, "render"))
    v1, v2 = versions
    result = session.ingest(v1.id, "import", element="render")
    assert result.ok, result.message
    assert len(stamped(nuke)) == 2

    result = session.update_input(v1.id)
    assert result.ok, result.message
    reads = sorted(n["file"].value() for n in nuke.all_nodes if n.node_class == "Read")
    assert [r.rsplit("/", 1)[-1] for r in reads] == ["Write1.####.exr", "Write2.####.jpg"]
    assert all("/v002/" in r for r in reads), reads
    assert set(stamped(nuke).values()) == {v2.id}


def test_project_directory_follows_the_script(nuke, project):
    assert set_project_directory("") is False
    nuke.root_node.modified = True
    assert set_project_directory("C:\\proj\\")
    assert nuke.root_node["project_directory"].value() == "C:/proj"
    assert nuke.modified()  # kept as it was
    assert set_project_directory("C:/proj") is False  # unchanged

    calls = []
    startup._STATE["registered"] = False
    startup.run()
    startup.run()
    assert [len(v) for v in nuke.callbacks.values()] == [1, 1, 1]
    launch.ATTACH.started = types.SimpleNamespace(
        notify=lambda: calls.append("notify"), scene_replaced=lambda: calls.append("replaced")
    )
    try:
        NukeHandler().save_as(str(Path(project["root"]) / "comp" / "a.nk"))
        nuke.callbacks["load"][0]()
        assert nuke.root_node["project_directory"].value() == str(project["root"]).replace(
            "\\", "/"
        )
        nuke.callbacks["close"][0]()
        # An open or close drops the ingests held for the script before (TM5-175).
        assert calls == ["replaced", "notify", "replaced", "notify"]
        calls.clear()
        nuke.callbacks["save"][0]()  # the same script: what it holds stays
        assert calls == ["notify"]
    finally:
        launch.ATTACH.started = None


def test_site_folder_for_nuke_path(tmp_path):
    from tik_bridge import nuke_setup

    init_path, menu_path = nuke_setup.write_site_folder(str(tmp_path / "site"))
    for path in (init_path, menu_path):
        text = Path(path).read_text()
        compile(text, path, "exec")
        assert text.startswith(nuke_setup.START_MARKER)


# -- the launcher ----------------------------------------------------------------------------


def test_new_version_from_the_menu(nuke, monkeypatch, project, hubs, tmp_path):
    session = Session(project["engine"], NukeHandler())
    assert session.new_work(project["category"].id, "comp", "first").ok
    nuke.root_node.modified = True
    nuke.input_reply = "from the menu"
    monkeypatch.setattr(launch.ATTACH, "started", None)
    monkeypatch.setattr(launch.ATTACH, "host", lambda: types.SimpleNamespace(runtime_dir="run"))
    assert launch.run_action("publish").ok  # the hub's Publish window
    assert hubs.dialogs() == ["publish"]
    no_hub = types.SimpleNamespace(ok=False, message="no hub")
    monkeypatch.setattr(launch.ATTACH, "show_dialog", lambda action: no_hub)
    result = launch.run_action("increment_version")  # no hub: Nuke's prompt still saves
    assert result.ok, result.message
    assert result.work_version.body["notes"] == "from the menu"
    nuke.input_reply = None
    assert launch.run_action("publish") is None  # cancelled
    monkeypatch.setattr(launch.ATTACH, "show_hub", lambda: "hub")
    NukeHandler().save_as(str(tmp_path / "elsewhere.nk"))  # a scene outside the project
    assert launch.run_action("publish") is None  # the warning only, no hub
    assert "not a Tik Manager work version" in nuke.messages[-1]
    assert launch._call_in_main(lambda: 7) == 7 and ("main",) in nuke.calls


# -- preview (TM5-152) ------------------------------------------------------------------


def test_preview_renders_what_the_viewer_shows(registry, nuke, tmp_path, monkeypatch):
    from tik_manager5 import media

    from .fake_nuke import Viewer

    nuke.root_node["first_frame"]._value = 1001
    nuke.root_node["last_frame"]._value = 1003
    grade = Node(nuke, "Grade", "Grade1")
    nuke.viewer = Viewer(grade)
    made = []

    def fake_convert(sequence, folder, output, **kwargs):
        made.append((sequence["pattern"], kwargs["fps"], kwargs["codec"]))
        Path(output).write_bytes(b"mp4")
        return Path(output)

    monkeypatch.setattr(media, "find_ffmpeg", lambda configured=None: "/bin/ffmpeg")
    monkeypatch.setattr(media, "sequence_to_video", fake_convert)
    plugin, context, out = make(
        registry, "extractor", "preview", tmp_path, preview={"resolution": [1280, 720]}
    )
    assert plugin.default_settings()["cameras"] == ["Grade1"]
    images, review = plugin.extract(out, context)
    assert images.meta["bundle_info"]["Grade1"]["path"] == "Grade1.1001-1003#.jpg"
    assert review.path == out / "comp_review.mp4" and review.role == "review"
    assert made == [("Grade1.####.jpg", 24.0, "h264")]
    reformat = next(c for c in nuke.calls if c[:2] == ("create", "Reformat"))
    assert reformat
    assert [c[1] for c in nuke.calls if c[0] == "delete"] == ["Write", "Reformat"]
    assert [n.node_class for n in nuke.all_nodes] == ["Grade"] and not nuke.modified()


def test_preview_without_a_viewer_skips_and_a_failure_cleans_up(registry, nuke, tmp_path):
    from .fake_nuke import Viewer

    plugin, context, out = make(registry, "extractor", "preview", tmp_path)
    with pytest.raises(PluginSkipped, match="Open a Viewer"):
        plugin.extract(out, context.with_settings(dict(context.settings, cameras=[])))
    nuke.viewer = Viewer(Node(nuke, "Read", "Read1"))
    nuke.fail_execute = "out of memory"
    settings = dict(context.settings, cameras=["Read1"], start_frame=1, end_frame=2)
    with pytest.raises(PluginFailure, match="Preview of Read1 failed: out of memory"):
        plugin.extract(out, context.with_settings(settings))
    assert [n.node_class for n in nuke.all_nodes] == ["Read"]
