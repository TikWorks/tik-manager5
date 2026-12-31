"""Trigger3 (TM5-168): the handler over Trigger's version control host, the session bundle,
guides and rig extracts, the guides and session ingest, the ``tik_manager`` provider, the
Tik Publish action, the plugin installer, and the generic version picker (``tik-hub
--pick``, ``pick.candidates``), against a pretend ``tik.trigger`` (``fake_trigger``)."""

from __future__ import annotations

import ast
import json
import os
import subprocess
import types
from pathlib import Path

import pytest

from tik_bridge import icons, picker, trigger3_setup
from tik_bridge.handlers import handler_for
from tik_bridge.handlers.trigger3 import RIG_EXTRAS, Trigger3Handler, session_file_in
from tik_bridge.plugins import builtin_folders
from tik_bridge.session import Session
from tik_bridge.trigger3_setup import provider, publish
from tik_manager5.core.dccs import spec_for
from tik_manager5.engine import streams
from tik_manager5.engine.pick import pick_candidates
from tik_manager5.engine.protect import unprotect
from tik_manager5.integrations import Host, detect
from tik_manager5.integrations.install import install, is_installed, trigger3_dir, uninstall
from tik_manager5.plugins import (
    IngestRequest,
    PluginContext,
    PluginFailure,
    PluginRegistry,
    load_plugin_folders,
    run_ingest,
)

from . import fake_trigger

BRIDGE = Path(__file__).resolve().parents[2] / "bridge"


@pytest.fixture
def trigger(monkeypatch, tmp_path_factory):
    monkeypatch.delenv("TIK_PROJECT_ROOT", raising=False)
    # The hub's recent projects (where another project's references are looked for) are
    # a test's own, never this machine's.
    home = tmp_path_factory.mktemp("hub-home")
    monkeypatch.setenv("APPDATA", str(home))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(home))
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setattr(provider, "_ENGINES", {})
    fake = fake_trigger.install(monkeypatch)
    # The hub's Save New Work dialog (``tik-hub --new-work``): the artist keeps where it
    # starts and the suggested name, unless a test answers otherwise.
    fake.new_work_asked = []
    fake.new_work_answer = None

    fake.new_work_roots = []

    def ask_new_work(root, dcc, category_id, name="", **_kwargs):
        fake.new_work_asked.append((dcc, category_id, name))
        fake.new_work_roots.append(str(root))
        if fake.new_work_answer is not None:
            return fake.new_work_answer or None
        return {"category_id": category_id, "name": name, "notes": ""}

    monkeypatch.setattr(picker, "ask_new_work", ask_new_work)
    return fake


@pytest.fixture
def registry(trigger):
    found = PluginRegistry()
    load_plugin_folders(found, builtin_folders("trigger3"), "trigger3")
    assert not found.errors, [e.message for e in found.errors]
    return found


def _guides(path: Path, modules) -> Path:
    path.write_text(json.dumps({"guides": list(modules)}))
    return path


def _started(trigger, project, name="rig"):
    """A Trigger session saved as v001 of a new work, with one guide module."""
    trigger.host.session.guides.modules = ["spine"]
    session = Session(project["engine"], Trigger3Handler(trigger.host))
    result = session.new_work(project["category"].id, name, "from Trigger")
    assert result.ok, result.message
    return session, result


# -- the handler -------------------------------------------------------------------------------


def test_the_dcc_table_knows_trigger_and_retires_v1():
    spec = spec_for("trigger")
    assert spec is not None and spec.id == "trigger3" and spec.extensions == (".tr",)
    assert spec_for("tik.trigger").id == "trigger3"
    assert isinstance(handler_for("trigger"), Trigger3Handler)


def test_handler_basics(trigger, tmp_path):
    handler = Trigger3Handler()
    assert handler.host is trigger.host  # tik.trigger.vcs.host unless given
    assert handler.capabilities() == frozenset({"ingest"})
    assert handler.get_dcc_version() == "3.1.0"
    assert handler.current_scene() is None and not handler.is_modified()
    scene = tmp_path / "rig_v001.tr"
    trigger.host.session.guides.modules = ["arm"]
    handler.save_as(str(scene))
    assert handler.current_scene() == str(scene) and json.loads(scene.read_text())["guides"]
    assert trigger.host.refreshed == 1  # post_save: Trigger's panel shows the version
    trigger.host.is_modified = True
    with pytest.raises(RuntimeError, match="unsaved changes"):
        handler.open(str(scene), force=False)
    handler.open(str(scene))
    assert trigger.host.session.guides.modules == ["arm"] and trigger.host.refreshed == 2

    bundle = tmp_path / "SOURCE_rig_v001"
    bundle.mkdir()
    (bundle / "rig.tr").write_text(json.dumps({"guides": ["leg"]}))
    assert session_file_in(str(bundle)) == str(bundle / "rig.tr")
    handler.open(str(bundle))  # a published bundle opens its session
    assert trigger.host.session.guides.modules == ["leg"]
    (tmp_path / "empty").mkdir()
    with pytest.raises(ValueError, match="no .tr inside"):
        session_file_in(str(tmp_path / "empty"))

    trigger.host.session = None
    with pytest.raises(RuntimeError, match="No Trigger session is open"):
        handler.session()


def test_handlers_keep_their_own_host_and_session_path(trigger, tmp_path):
    other = fake_trigger.Host()
    mine = Trigger3Handler(other, session_path=str(tmp_path / "x_v003.tr"))
    assert mine.host is other and mine.host is not trigger.host
    assert mine.current_scene() == str(tmp_path / "x_v003.tr")


def test_guides_ingest_is_stamped_and_saved_beside_the_session(trigger, tmp_path):
    handler = Trigger3Handler()
    handler.save_as(str(tmp_path / "rig_v001.tr"))
    guides = _guides(tmp_path / "biped.trg", ["spine", "neck"])
    assert handler.ingest(str(guides), "pv-biped", 4) == "biped"
    assert trigger.host.session.guides.modules == ["spine", "neck"]
    assert list(handler.iter_input_stamps()) == [("pv-biped", 4, "biped")]
    handler.write_ingest_info("biped", {"mode": "import"})
    assert handler.ingest_info("biped") == {"mode": "import"} and handler.ingest_info("x") == {}
    assert handler.read_input_paths() == [str(guides)]

    v002 = tmp_path / "rig_v002.tr"
    handler.save_as(str(v002))
    stamps = json.loads(Path(str(v002) + ".tik.json").read_text())
    assert stamps[0]["id"] == "pv-biped"
    trigger.host.open(str(v002))  # a new session object: the stamps come from the file
    assert list(Trigger3Handler().iter_input_stamps()) == [("pv-biped", 4, "biped")]
    handler.remove_input("biped")
    handler.save_as(str(tmp_path / "rig_v003.tr"))
    assert not Path(str(tmp_path / "rig_v003.tr") + ".tik.json").exists()

    with pytest.raises(ValueError, match="only imports"):
        handler.ingest(str(guides), "pv", 1, "reference")
    with pytest.raises(ValueError, match="cannot ingest a.ma"):
        handler.ingest(str(tmp_path / "a.ma"), "pv", 1)
    assert handler.ingest(str(v002), "pv-session", 2) is None  # a session is opened
    assert trigger.host.session_path == str(v002)


def test_exports_without_a_publish_set(trigger, tmp_path):
    handler = Trigger3Handler()
    with pytest.raises(RuntimeError, match="Save the Trigger session"):
        handler.write_session(str(tmp_path / "out" / "rig_v001.tr"))
    trigger.host.session.guides.modules = ["spine"]
    handler.save_as(str(tmp_path / "rig_v001.tr"))

    trg = tmp_path / "out.trg"
    handler.export_guides(str(trg))
    assert json.loads(trg.read_text()) == {"guides": ["spine"], "drawn": True}
    assert trigger.host.session.guides.drawn is False  # put back as it was

    # The session is the .tr alone; the guides go in the rig extras, with the manifest.
    published = tmp_path / "publish" / "rig_v001.tr"
    handler.write_session(str(published))
    assert sorted(p.name for p in published.parent.iterdir()) == ["_store", "rig_v001.tr"]
    assert json.loads(published.read_text())["guides"] == ["spine"]
    extras = tmp_path / "publish" / "rig_rig_extras"
    pieces = handler.write_extras(str(extras), "rig_v001.tr")
    assert pieces == {"guides": "rig_v001.trg", "manifest": "manifest.json"}
    assert json.loads((extras / "manifest.json").read_text())["session"] == "rig_v001.tr"

    rig = tmp_path / "rig.mb"
    handler.build_rig(str(rig))
    assert trigger.host.session.built == 1 and rig.read_text() == "maya binary"
    assert trigger.cmds.saved == [(str(rig), "mayaBinary")]
    assert trigger.cmds.scene == "/maya/scene.ma"  # the Maya scene keeps its name
    assert trigger.cmds.type == "mayaAscii" and trigger.cmds.modified  # and its state

    # An untitled scene is exported: never renamed to the publish file, nor to nothing.
    trigger.cmds.scene = ""
    untitled = tmp_path / "rig_untitled.mb"
    handler.build_rig(str(untitled))
    assert untitled.read_text() == "maya binary"
    assert trigger.cmds.exported == [(str(untitled), "mayaBinary")]
    assert trigger.cmds.scene == "" and trigger.cmds.modified
    assert len(trigger.cmds.saved) == 1


def test_exports_copy_what_the_publish_set_holds(trigger, tmp_path):
    session_file = tmp_path / "rig_v001.tr"
    session_file.write_text(json.dumps({"guides": []}))
    built = tmp_path / "built.mb"
    built.write_text("trigger's rig")
    guides = _guides(tmp_path / "built.trg", ["arm"])
    publish_set = fake_trigger.PublishSet(
        session_file,
        guides,
        [fake_trigger.Artifact("guides", guides), fake_trigger.Artifact("rig", built)],
    )
    handler = Trigger3Handler(publish_set=publish_set)
    handler.build_rig(str(tmp_path / "rig.mb"))
    handler.export_guides(str(tmp_path / "g.trg"))
    assert (tmp_path / "rig.mb").read_text() == "trigger's rig"
    assert json.loads((tmp_path / "g.trg").read_text())["guides"] == ["arm"]
    assert trigger.host.session.built == 0 and trigger.cmds.saved == []
    pieces = handler.write_extras(str(tmp_path / "pub" / "rig_rig_extras"), "rig_v001.tr")
    assert pieces["guides"] == "built.trg"
    handler.write_session(str(tmp_path / "pub" / "rig_v001.tr"))
    assert sorted(p.name for p in (tmp_path / "pub").iterdir()) == [
        "_store",
        "rig_rig_extras",
        "rig_v001.tr",
    ]
    publish_set.artifacts = []
    with pytest.raises(RuntimeError, match="carries no rig"):
        handler.build_rig(str(tmp_path / "rig2.mb"))


# -- the plugins -------------------------------------------------------------------------------


def test_every_plugin_loads(registry):
    # Arda: the session (.tr), the rig (.mb), and everything else in the rig extras.
    assert {i.name for i in registry.plugins("extractor", "trigger3")} == {
        "source",
        "rig",
        RIG_EXTRAS,
    }
    assert {i.name for i in registry.plugins("ingestor", "trigger3")} == {
        "guides",
        "source",
        "as_built",
    }


def test_without_trigger_nothing_loads(monkeypatch):
    monkeypatch.setitem(__import__("sys").modules, "tik.trigger", None)
    assert builtin_folders("trigger3") == []


def test_ingestors_and_extract_failures(registry, trigger, tmp_path):
    handler = Trigger3Handler()
    handler.save_as(str(tmp_path / "rig_v001.tr"))
    guides = _guides(tmp_path / "hand.trg", ["hand"])
    found = registry.get("ingestor", "guides", "trigger3").plugin()
    request = IngestRequest("pv-hand", 3, "guides", guides, "import")
    run_ingest(found, request, PluginContext(dcc=handler))
    assert list(handler.iter_input_stamps()) == [("pv-hand", 3, "hand")]

    extractor = registry.get("extractor", "rig", "trigger3").plugin()
    trigger.host.session = None
    out = tmp_path / "out"
    out.mkdir()
    with pytest.raises(PluginFailure, match="Rig failed: No Trigger session is open"):
        extractor.extract(out, PluginContext(name="rig", dcc=handler))


def test_session_new_version_ingest_and_publish(trigger, project, registry):
    session, created = _started(trigger, project)
    assert created.work_version.body["file_format"] == ".tr"
    assert session.context().number == 1 and session.context().is_latest
    guides = _guides(Path(project["root"]) / "biped.trg", ["arm"])
    session.handler.ingest(str(guides), "pub-biped", 2)
    up = session.increment_version("arm guides")
    assert up.ok, up.message
    assert up.work_version.body["inputs"] == ["pub-biped"]
    assert trigger.host.refreshed >= 1  # Trigger's panel shows the new version

    published = session.publish("first")
    assert published.ok, (published.message, published.details)
    elements = {e["role"]: e["path"] for e in published.publish_version.body["elements"]}
    assert set(elements) == {"source", "rig", RIG_EXTRAS}
    root = Path(project["root"])
    bundle = root / elements["source"]  # the .tr alone, as a work version is
    assert bundle.is_file() and bundle.name.endswith("_v001.tr")
    assert (bundle.parent / "_store" / "shared.bin").is_file()  # beside it, kept
    extras = root / elements[RIG_EXTRAS]
    assert sorted(p.suffix for p in extras.iterdir()) == [".json", ".trg"]
    (extras_element,) = [
        e for e in published.publish_version.body["elements"] if e["role"] == RIG_EXTRAS
    ]
    assert set(extras_element["pieces"]) == {"guides", "manifest"}
    assert (root / elements["rig"]).suffix == ".mb"

    # The picker offers LIVE, what was published, then the work versions, newest first;
    # every choice names its work and publish.
    work_id = created.work_version.parent_id
    found = pick_candidates(project["engine"], work_id, [".tr"])
    assert [(c["kind"], c["number"], c["role"]) for c in found] == [
        ("publish", 1, "source"),
        ("publish_version", 1, "source"),
        ("work_version", 2, ""),
        ("work_version", 1, ""),
    ]
    publish_id = project["engine"].publish_of(work_id).id
    assert found[0]["via"] == "live" and {c["publish_id"] for c in found} == {publish_id}
    assert {c["work_id"] for c in found} == {work_id}
    assert found[1]["path"] == bundle.as_posix()
    assert found[0]["path"] == found[1]["path"]
    published_only = pick_candidates(project["engine"], work_id, [".tr"], published_only=True)
    assert [c["kind"] for c in published_only] == ["publish", "publish_version"]
    guides_only = pick_candidates(project["engine"], work_id, ["trg"])
    # The rig extras bundle offers the guides inside it.
    assert {(c["kind"], c["role"]) for c in guides_only} == {
        ("publish", RIG_EXTRAS),
        ("publish_version", RIG_EXTRAS),
    }
    everything = pick_candidates(project["engine"], work_id)
    assert {c["role"] for c in everything if c["kind"] == "publish_version"} == {
        "source",
        "rig",
        RIG_EXTRAS,
    }
    assert [c for c in everything if c["role"] == "source"][0]["path"] == bundle.as_posix()


# -- the provider and the Tik Publish action ---------------------------------------------------


def test_provider(trigger, project, monkeypatch):
    registered = provider.register()
    assert trigger.providers == {"tik_manager": registered}
    vcs = registered()
    assert vcs.available() and vcs.label == "Tik Manager"
    assert vcs.context("") is None
    assert vcs.context(str(Path(project["root"]) / "elsewhere.tr")) is None

    session, created = _started(trigger, project)
    path = trigger.host.session_path
    ctx = vcs.context(path)
    assert (ctx.version, ctx.is_latest) == (1, True)
    assert ctx.label == "anim / anim_Animation_rig" and "rig" in ctx.detail

    assert vcs.new_version(trigger.host).endswith("_v002.tr")
    assert vcs.context(path).is_latest is False  # v001 is behind now
    assert vcs.context(trigger.host.session_path).version == 2

    asked = []
    monkeypatch.setattr(
        picker, "pick", lambda root, kind, ext: asked.append((root, kind, ext)) or {"path": path}
    )
    assert vcs.browse("guides", [".trg"], "import") == path
    assert asked == [(str(project["root"]), "guides", [".trg"])]
    assert vcs.open(trigger.host) == path and trigger.host.session_path == path

    stray = fake_trigger.Host()
    stray.session.file_path = Path(project["root"]).parent / "nowhere_v001.tr"
    assert vcs.new_version(stray) == ""
    assert stray.feedback.errors == ["The session is not a Tik Manager work."]
    assert not hasattr(vcs, "publish_file")  # a stream is found by its reference
    launched = []
    from tik_bridge.trigger3_setup import launch

    monkeypatch.setattr(launch.ATTACH, "show_hub", lambda: launched.append(True))
    vcs.launch(trigger.host)
    assert launched == [True]


def test_new_version_of_a_publish_is_the_next_version_of_its_work(trigger, project, monkeypatch):
    # Arda (13 Dec 2026): New Version works on a read-only publish in every tool: a
    # session (or a Shape Author working file) opened from a publish is saved as the
    # next version of the work it was published from, and writable there.
    vcs = provider.register()()
    session, created = _started(trigger, project)
    _same_artist(project)
    assert session.publish().ok
    engine = project["engine"]
    engine.refresh()
    work_id = created.work_version.parent_id
    (published,) = engine.index.publish_versions(engine.publish_of(work_id).id)
    source = engine.locate(published.id, "source").path
    trigger.host.open(str(source))
    assert vcs.manages(str(source)).kind == "publish"
    made = vcs.new_version(trigger.host)
    assert made.endswith("_v002.tr") and trigger.host.session_path == made
    engine.refresh()
    newest = max(engine.index.work_versions(work_id), key=lambda v: v.body["number"])
    assert newest.body["number"] == 2
    assert newest.body["from_publish_version"] == published.id
    assert vcs.manages(made).kind == "work" and not vcs.manages(made).frozen

    from tik_bridge.trigger3_setup import shape_author

    monkeypatch.setattr(shape_author, "_vcs", lambda: vcs)
    store = shape_author.TikManagerStore()

    def save(path):
        Path(path).write_text("#usda 1.0")
        return True

    first = store.new_work("elf", save)
    assert store.publish(first, "first").startswith("published ")
    engine.refresh()
    shapes = engine.publish_of(vcs.manages(first, "shape_author").ref.split("?")[0][4:])
    (shapes_v1,) = engine.index.publish_versions(shapes.id)
    opened = str(engine.locate(shapes_v1.id).path)
    assert store.manages(opened) == "publish"
    second = store.new_version(opened, save)
    assert second.endswith("_v002.usdc") and store.manages(second) == "work"


def test_provider_save_saves_over_the_work_version_and_re_records_it(trigger, project):
    # Trigger's File > Save of a work (Arda's face_Rig_v006): over its own unpublished
    # version, and Tik Manager records the file, so a publish later finds it unchanged.
    vcs = provider.register()()
    session, created = _started(trigger, project)
    _same_artist(project)
    path = trigger.host.session_path
    trigger.host.session.guides.modules = ["spine", "arm"]
    trigger.host.is_modified = True
    assert vcs.save(trigger.host) == path
    engine = project["engine"]
    assert not engine.scene_changed(created.work_version.id)
    assert "arm" in Path(path).read_text()
    engine.refresh()
    work_id = created.work_version.parent_id
    assert [v.body["number"] for v in engine.index.work_versions(work_id)] == [1]
    # Arda (14 Dec 2026): a Save after a publish made a new version each time. The publish
    # holds its own .tr, so Save stays on the version and the publish does not change.
    assert session.publish().ok
    engine.refresh()
    (published,) = engine.index.publish_versions(engine.publish_of(work_id).id)
    source = Path(engine.locate(published.id, "source").path)
    approved = source.read_bytes()
    for module in ("leg", "tail"):
        trigger.host.session.guides.modules.append(module)
        trigger.host.is_modified = True
        assert vcs.save(trigger.host) == path
        assert module in Path(path).read_text()
    engine.refresh()
    assert [v.body["number"] for v in engine.index.work_versions(work_id)] == [1]
    assert source.read_bytes() == approved and not engine.scene_changed(created.work_version.id)

    stray = fake_trigger.Host()
    stray.session.file_path = Path(project["root"]).parent / "nowhere_v001.tr"
    assert vcs.save(stray) == ""
    assert stray.feedback.errors == ["The session is not a Tik Manager work."]


def _stream(trigger, project, vcs, data=b"weights v1"):
    """A session saved in the anim task, and a new ``body`` weights stream Capture wrote."""
    session, created = _started(trigger, project)
    ref = vcs.new_work("weights", "body")
    path = vcs.resolve(fake_trigger.parse(ref)).path
    assert path.read_bytes() == b""  # v001 is an empty file of the kind, for Capture
    path.write_bytes(data)  # Capture writes the work version
    return session, created, ref


def _number_of(version) -> int:
    return int(version.body.get("number", 0))


def test_provider_references(trigger, project, monkeypatch):
    vcs = provider.register()()
    parse = fake_trigger.parse
    session, created, ref = _stream(trigger, project, vcs)
    engine = project["engine"]
    engine.refresh()
    context = session.context()
    # Save New Work asked where, starting at the session's own category, with the name
    assert trigger.new_work_asked == [("trigger3", context.category_id, "body")]
    works = {w.body["name"]: w for w in engine.children(context.category_id, "work")}
    assert sorted(works) == ["anim_Animation_body", "anim_Animation_rig"]  # beside the rig
    work = works["anim_Animation_body"]
    assert work.body == {"name": "anim_Animation_body", "dcc": "trigger3"}
    assert ref == f"tik:{work.id}?role=weights&wv=1"
    assert len(engine.children(context.task_id, "category")) == 1  # none was made
    other = engine.create_category(context.task_id, "Rig")  # the artist picks elsewhere
    trigger.new_work_answer = {"category_id": other.id, "name": "hands", "notes": "for hands"}
    hands = vcs.new_work("weights", "body")
    engine.refresh()
    (moved,) = engine.children(other.id, "work")
    assert moved.body["name"] == "anim_Rig_hands" and hands.startswith(f"tik:{moved.id}?")
    trigger.new_work_answer = {}  # cancelled
    assert vcs.new_work("weights", "body") == ""
    assert vcs.new_work_from_file("weights", "body", trigger.host.session.file_path) == ""
    trigger.new_work_answer = None

    info = vcs.describe(parse(ref))
    assert (info.label, info.policy, info.number, info.read_only) == (
        "anim_Animation_body",
        "work",
        1,
        False,
    )
    # Arda (13 Dec 2026): the chip's tooltip leads with where the work is.
    names = [engine.label(r.id) for r in reversed(engine.index.ancestors(work.id))]
    assert info.location == "/".join(names[1:]) and info.location.endswith("/Animation")
    assert vcs.check(parse(ref)) == ""  # changed, but unpublished and ours: recorded
    pinned = vcs.publish_data(parse(ref), "body weights")
    engine.refresh()
    publish = engine.publish_of(work.id)
    assert pinned == f"tik:{publish.id}?role=weights&v=1"
    (version,) = engine.index.publish_versions(publish.id)
    assert [e["role"] for e in version.body["elements"]] == ["weights"]
    assert vcs.publish_data(parse(ref), "again") == pinned  # unchanged: reused
    resolved = vcs.resolve(parse(pinned))
    assert resolved.path.read_bytes() == b"weights v1" and "publish" in str(resolved.path)
    live = f"tik:{publish.id}?role=weights&via=live"
    assert vcs.resolve(parse(live)).path == resolved.path
    with pytest.raises(LookupError, match="no promoted publish version"):
        vcs.resolve(parse(f"tik:{publish.id}?role=weights&via=promoted"))
    with pytest.raises(LookupError, match="no work version v009"):
        vcs.resolve(parse(f"tik:{work.id}?wv=9"))

    # Captured over the published work version: allowed, its publish is a copy.
    vcs.resolve(parse(ref)).path.write_bytes(b"weights v2")
    assert vcs.check(parse(ref)) == ""
    made = vcs.new_data_version(parse(pinned))  # Create a work version of the publish
    assert made == f"tik:{work.id}?role=weights&wv=2"
    assert vcs.resolve(parse(made)).path.read_bytes() == b"weights v1"  # what was published
    vcs.resolve(parse(made)).path.write_bytes(b"weights v3")
    assert vcs.publish_data(parse(made), "v3") == f"tik:{publish.id}?role=weights&v=2"
    assert vcs.pinned(parse(live)) == f"tik:{publish.id}?role=weights&v=2"

    listed = [(i.policy, i.number, i.ref) for i in vcs.versions(parse(live))]
    assert listed == [
        ("live", 2, live),
        ("pinned", 2, f"tik:{publish.id}?role=weights&v=2"),
        ("pinned", 1, pinned),
    ]
    writable = [(i.policy, i.number) for i in vcs.versions(parse(live), writable=True)]
    assert writable[-2:] == [("work", 2), ("work", 1)]
    assert vcs.describe(parse(pinned)).newest == 2
    assert vcs.input_ids([pinned, live, "plain/path.trw", made]) == [
        version.id,
        engine.resolve(publish.id).id,
    ]

    # The picker: published only unless the field is written; the choice becomes a reference.
    asked = []

    held = []

    def pick(root, kind, extensions, published_only=False, current=None, **_kwargs):
        asked.append(published_only)
        held.append(current)
        return chosen

    monkeypatch.setattr(picker, "pick", pick)
    chosen = {
        "kind": "publish",
        "via": "live",
        "publish_id": publish.id,
        "role": "weights",
        "number": 2,
        "work_id": work.id,
        "path": "x",
    }
    assert vcs.pick("weights", [".trw"], False) == live
    chosen = dict(chosen, kind="publish_version", number=1)
    assert vcs.pick("weights", [".trw"], False) == pinned
    chosen = {"kind": "work_version", "work_id": work.id, "number": 2, "role": "", "path": "x"}
    assert vcs.pick("weights", [".trw"], True) == made
    chosen = None
    assert vcs.pick("weights", [".trw"], True) == ""
    assert asked == [True, True, False, False]
    assert held == [None] * 4

    # The field's reference tells the picker where to start and what to mark.
    chosen = None
    vcs.pick("weights", [".trw"], False, current=pinned)
    vcs.pick("weights", [".trw"], True, current=made)
    vcs.pick("weights", [".trw"], False, current=live)
    vcs.pick("weights", [".trw"], False, current="plain/path.trw")
    assert held[4:] == [
        {"work_id": work.id, "kind": "publish_version", "number": 1},
        {"work_id": work.id, "kind": "work_version", "number": 2},
        {"work_id": work.id, "kind": "publish", "via": "live"},
        None,
    ]

    # A version from another project keeps that project in its reference, and what is
    # made from it keeps it too; one this machine does not know says so.
    chosen = dict(
        chosen or {},
        kind="publish_version",
        publish_id=publish.id,
        role="weights",
        number=1,
        work_id=work.id,
        project_root=str(project["root"].parent / "elsewhere"),
        project_id="0190aaaa-0000-7000-8000-000000000000",
    )
    away = vcs.pick("weights", [".trw"], False)
    assert away == f"{pinned}&project=0190aaaa-0000-7000-8000-000000000000"
    provider._PROJECT_ROOTS.clear()
    with pytest.raises(LookupError, match="another Tik Manager project"):
        vcs.resolve(parse(away))
    own = f"{pinned}&project={engine.ctx.project_id()}"
    assert vcs.resolve(parse(own)).path == vcs.resolve(parse(pinned)).path
    assert all(
        i.ref.endswith(f"project={engine.ctx.project_id()}") for i in vcs.versions(parse(own))
    )
    chosen = dict(chosen, project_root=str(project["root"]))
    assert vcs.pick("weights", [".trw"], False) == pinned  # the session's own: no tag
    # An artist's own Publish (again=True) is a new publish version even of a work
    # version published already and unchanged; Tik Publish's pinning reuses it.
    newest = max(engine.index.publish_versions(publish.id), key=_number_of)
    again = vcs.publish_data(parse(made), "again", again=True)
    assert again == f"tik:{publish.id}?role=weights&v={newest.body['number'] + 1}"


def test_a_stream_version_carries_what_trigger_keeps_beside_its_data_file(trigger, project):
    vcs = provider.register()()
    parse = fake_trigger.parse
    _session, _created, ref = _stream(trigger, project, vcs)
    data = vcs.resolve(parse(ref)).path
    assert data.name == "weights.trw" and data.parent.is_dir()  # the version is a folder
    payloads = data.with_suffix("")  # where Trigger's weights keep their payloads
    payloads.mkdir()
    (payloads / "skinCluster1.twp").write_bytes(b"maps")
    pinned = vcs.publish_data(parse(ref), "with payloads")
    published = vcs.resolve(parse(pinned)).path
    assert published.name == "weights.trw" and published.read_bytes() == b"weights v1"
    assert (published.with_suffix("") / "skinCluster1.twp").read_bytes() == b"maps"
    made = vcs.resolve(parse(vcs.new_data_version(parse(pinned)))).path
    assert (made.with_suffix("") / "skinCluster1.twp").read_bytes() == b"maps"
    (data.parent / "weights.trw").unlink()
    (data.parent / "notes.txt").write_text("one file of another kind is read")
    assert vcs.resolve(parse(ref)).path.name == "notes.txt"
    (data.parent / "more.txt").write_text("two are not")
    with pytest.raises(LookupError, match="holds no weights file"):
        vcs.resolve(parse(ref))


def test_save_new_work_brings_a_local_file_in_with_its_payloads(trigger, project, tmp_path):
    vcs = provider.register()()
    parse = fake_trigger.parse
    _started(trigger, project)
    local = tmp_path / "local"
    (local / "body_v003").mkdir(parents=True)
    (local / "body_v003.trw").write_bytes(b"local weights")
    (local / "body_v003" / "skinCluster1.twp").write_bytes(b"maps")
    ref = vcs.new_work_from_file("weights", "body", local / "body_v003.trw", local / "body_v003")
    data = vcs.resolve(parse(ref)).path
    assert data.name == "body_v003.trw" and data.read_bytes() == b"local weights"
    assert (data.with_suffix("") / "skinCluster1.twp").read_bytes() == b"maps"
    assert vcs.check(parse(ref)) == ""  # recorded as it came in: publishable at once
    pinned = vcs.publish_data(parse(ref), "local weights")
    published = vcs.resolve(parse(pinned)).path
    assert (published.with_suffix("") / "skinCluster1.twp").read_bytes() == b"maps"
    alone = vcs.new_work_from_file("weights", "face", local / "body_v003.trw")
    assert not vcs.resolve(parse(alone)).path.with_suffix("").exists()
    with pytest.raises(LookupError, match="there is no file"):
        vcs.new_work_from_file("weights", "x", local / "missing.trw")


def test_a_local_file_comes_in_with_the_files_that_lie_beside_it(trigger, project, tmp_path):
    """An Animation action keeps its clip as a file beside its data file."""
    vcs = provider.register()()
    parse = fake_trigger.parse
    _started(trigger, project)
    local = tmp_path / "local"
    local.mkdir()
    (local / "anna_poses.tra").write_text("{}")
    (local / "anna_poses.atom").write_bytes(b"the clip")
    ref = vcs.new_work_from_file(
        "animation", "anna", local / "anna_poses.tra", also=[local / "anna_poses.atom"]
    )
    data = vcs.resolve(parse(ref)).path
    assert data.name == "anna_poses.tra"
    assert data.with_suffix(".atom").read_bytes() == b"the clip"
    assert vcs.check(parse(ref)) == ""
    with pytest.raises(LookupError, match="there is no file"):
        vcs.new_work_from_file(
            "animation", "ben", local / "anna_poses.tra", also=[local / "missing.atom"]
        )


def test_references_need_a_project(trigger, project, monkeypatch):
    vcs = provider.register()()
    trigger.host.session.file_path = Path(project["root"]).parent / "nowhere_v001.tr"
    with pytest.raises(LookupError, match="not in a Tik Manager project"):
        vcs.resolve(fake_trigger.parse("tik:abc?via=live"))


def test_tik_publish_action_delivers_trigger_s_publish_set(trigger, project, registry):
    action_cls = publish.register()
    assert trigger.actions["tik_publish"] == (
        action_cls,
        {"category": "delivery", "icon": icons.path(icons.HUB), "scope": "publish"},
    )
    session, created = _started(trigger, project)
    logged = []
    ctx = types.SimpleNamespace(session=trigger.host.session, log=logged.append)
    action = action_cls()
    assert action.validate(ctx) == []
    assert action.validate(types.SimpleNamespace(session=fake_trigger.TriggerSession())) == [
        "tik_publish: the session is not saved in a Tik Manager work"
    ]

    root = Path(project["root"])
    built = root / "built.mb"
    built.write_text("trigger's rig")
    guides = _guides(root / "built.trg", ["spine"])
    publish_set = fake_trigger.PublishSet(
        trigger.host.session.file_path,
        guides,
        [fake_trigger.Artifact("guides", guides), fake_trigger.Artifact("rig", built)],
    )
    action.notes = "rig v1"
    action.deliver(publish_set, ctx)
    assert logged == ["Published to Tik Manager: v001"]
    assert trigger.host.session.built == 0  # nothing built twice
    project["engine"].refresh()  # the provider wrote through its own engine
    version = project["engine"].publish_of(created.work_version.parent_id)
    assert version is not None

    with pytest.raises(fake_trigger.ActionExecutionError, match="not saved"):
        action.deliver(publish_set, types.SimpleNamespace(session=None, log=logged.append))
    publish_set.artifacts = []
    with pytest.raises(fake_trigger.ActionExecutionError, match="tik_publish: "):
        action.deliver(publish_set, ctx)


def test_tik_publish_publishes_the_data_first(trigger, project, registry):
    vcs = provider.register()()
    parse = fake_trigger.parse
    session, created, work_ref = _stream(trigger, project, vcs)
    face = vcs.new_work("weights", "face")
    vcs.resolve(parse(face)).path.write_bytes(b"face")
    face_pinned = vcs.publish_data(parse(face), "face")
    face_live = face_pinned.replace("v=1", "via=live")
    root = Path(project["root"])
    built = root / "built.mb"
    built.write_text("trigger's rig")
    guides = _guides(root / "built.trg", ["spine"])
    publish_set = fake_trigger.PublishSet(
        trigger.host.session.file_path,
        guides,
        [fake_trigger.Artifact("guides", guides), fake_trigger.Artifact("rig", built)],
        document={"body": work_ref, "face": face_live, "model": "plain/model.abc"},
    )
    logged = []
    ctx = types.SimpleNamespace(session=trigger.host.session, log=logged.append)
    action = publish.register()()
    action.notes = "rig v1"
    action.deliver(publish_set, ctx)

    engine = project["engine"]
    engine.refresh()
    body = engine.publish_of(engine.get(parse(work_ref).item).id)
    body_pinned = f"tik:{body.id}?role=weights&v=1"
    # The published copy is frozen: the data pinned, LIVE pinned too; a plain path stays.
    assert publish_set.document == {
        "body": body_pinned,
        "face": face_pinned,
        "model": "plain/model.abc",
    }
    assert publish_set.inputs == [body_pinned, face_pinned]
    assert logged[0] == f"body: published {work_ref} as {body_pinned}"
    assert logged[-1] == "Published to Tik Manager: v001"
    rig = engine.publish_of(created.work_version.parent_id)
    (rig_version,) = engine.index.publish_versions(rig.id)
    expected = [engine.resolve(body.id).id, engine.resolve(parse(face_pinned).item).id]
    assert sorted(rig_version.body["inputs"]) == sorted(expected)

    # Open as Built pins every reference back to what the rig read (a publish made
    # before the copy was pinned names LIVE: write one like it).
    tr = root / [e["path"] for e in rig_version.body["elements"] if e["role"] == "source"][0]
    meta = json.loads(tr.read_text())["meta"]  # the inputs the publish read
    assert meta["published_inputs"] == [body_pinned, face_pinned]
    unprotect(tr)  # the package is read-only (protect.py); Windows refuses the write
    older = dict(publish_set.document, face=face_live)
    tr.write_text(json.dumps({"guides": [], "document": older, "meta": meta}))
    vcs.resolve(parse(face)).path.write_bytes(b"face v2")
    face_v2 = vcs.new_data_version(parse(face_live))
    vcs.resolve(parse(face_v2)).path.write_bytes(b"face v2")
    vcs.publish_data(parse(face_v2), "face v2")  # LIVE moves on to v002
    handler = Trigger3Handler(trigger.host)
    assert handler.open_as_built(str(tr)) == 1
    assert trigger.host.session.document["face"] == face_pinned
    assert trigger.host.session.document["body"] == body_pinned
    assert trigger.host.session.touched == 1
    (as_built,) = [i for i in registry.plugins("ingestor", "trigger3") if i.name == "as_built"]
    assert as_built.label == "Open as Built"


def test_a_published_stream_saved_over_is_published_again_not_reused(trigger, project):
    vcs = provider.register()()
    parse = fake_trigger.parse
    _same_artist(project)
    _session, _created, work_ref = _stream(trigger, project, vcs)
    first = vcs.publish_data(parse(work_ref), "first")
    vcs.resolve(parse(work_ref)).path.write_bytes(b"second")
    engine = project["engine"]
    _work, version = vcs._work_version(engine, parse(work_ref))
    engine.save(version.id, provider._Recorded())  # recorded, not published yet
    second = vcs.publish_data(parse(work_ref), "second")
    assert second != first and vcs.resolve(parse(second)).path.read_bytes() == b"second"
    assert vcs.publish_data(parse(work_ref), "unchanged") == second


def test_tik_publish_stops_before_publishing_anything(trigger, project, monkeypatch):
    vcs = provider.register()()
    parse = fake_trigger.parse
    session, created, work_ref = _stream(trigger, project, vcs)
    vcs.publish_data(parse(work_ref), "first")
    vcs.resolve(parse(work_ref)).path.write_bytes(b"changed after the publish")
    monkeypatch.setattr(type(project["engine"]), "is_frozen", lambda *_args: True)
    publish_set = fake_trigger.PublishSet(
        trigger.host.session.file_path, None, [], document={"body": work_ref}
    )
    ctx = types.SimpleNamespace(session=trigger.host.session, log=lambda _m: None)
    with pytest.raises(fake_trigger.ActionExecutionError, match="tik_publish: nothing was"):
        publish.register()().deliver(publish_set, ctx)
    project["engine"].refresh()
    assert project["engine"].publish_of(created.work_version.parent_id) is None


# -- the installer ------------------------------------------------------------------------------


def test_install_writes_the_trigger_and_shape_author_plugins(tmp_path):
    written = trigger3_setup.install(str(tmp_path), str(BRIDGE), "/engine")
    assert [Path(p).relative_to(tmp_path).as_posix() for p in written] == [
        "plugins/tik_manager/tik_manager.py",
        "plugins/tik_publish/tik_publish.py",
        "shape_author_plugins/tik_manager/tik_manager.py",
    ]
    shapes = Path(written[2]).read_text()
    assert "from tik_bridge.trigger3_setup.shape_author import register" in shapes
    text = Path(written[0]).read_text()
    ast.parse(text, feature_version=(3, 9))
    assert "from tik_bridge.trigger3_setup.provider import register" in text
    assert "'/engine'" in text
    assert trigger3_setup.plugin_folder(str(tmp_path)) == str(tmp_path / "plugins")
    removed = trigger3_setup.uninstall(str(tmp_path))
    assert len(removed) == 3 and not (tmp_path / "plugins" / "tik_manager").exists()
    mine = tmp_path / "plugins" / "tik_manager" / "tik_manager.py"
    mine.parent.mkdir(parents=True)
    mine.write_text("# someone else's\n")
    assert trigger3_setup.uninstall(str(tmp_path)) == [] and mine.is_file()


def test_install_trigger_when_named(tmp_path):
    home = tmp_path / "home"
    host = Host(system="linux", home=home, env={}, root=tmp_path / "root", path_dirs=())
    assert detect(host, ["trigger3"]) == []  # it runs inside Maya: nothing to find
    actions = install(host, ["trigger3"], [], BRIDGE, "")
    assert [(a.status, a.label) for a in actions] == [("installed", "Trigger")]
    folder = trigger3_dir(host)
    assert folder == home / ".local" / "share" / "tik" / "trigger3"
    assert (folder / "plugins" / "tik_publish" / "tik_publish.py").is_file()
    module = home / "maya" / "modules" / "tik_trigger3.mod"
    assert str(module) in actions[0].paths
    assert module.read_text().splitlines() == [
        f"+ tik_trigger3 5.0.0 {folder.as_posix()}",
        f"TRIGGER_PLUGIN_PATH+={(folder / 'plugins').as_posix()}",
        f"TIK_SHAPE_AUTHOR_PLUGIN_PATH+={(folder / 'shape_author_plugins').as_posix()}",
    ]
    fake = types.SimpleNamespace(dcc="trigger3", pref_version="")
    assert is_installed(host, fake)
    removed = uninstall(host, ["trigger3"], [], BRIDGE)
    assert [a.status for a in removed] == ["removed"] and not is_installed(host, fake)
    assert not module.exists()


def test_the_maya_module_is_removed_only_when_ours(tmp_path):
    other = tmp_path / "tik_trigger3.mod"
    other.write_text("+ somebody_else 1.0 /there\n")
    assert trigger3_setup.uninstall_maya_module(str(tmp_path)) == [] and other.is_file()
    written = trigger3_setup.install_maya_module(str(tmp_path / "modules"), "C:\\Tik\\trigger3")
    assert Path(written).read_text() == (
        "+ tik_trigger3 5.0.0 C:/Tik/trigger3\nTRIGGER_PLUGIN_PATH+=C:/Tik/trigger3/plugins\n"
        "TIK_SHAPE_AUTHOR_PLUGIN_PATH+=C:/Tik/trigger3/shape_author_plugins\n"
    )


# -- the picker ---------------------------------------------------------------------------------


def test_pick_arguments_and_choice():
    assert picker.pick_arguments("/p", "guides", ["trg", ".tr", ""]) == [
        "--pick",
        "guides",
        "--extensions",
        ".trg,.tr",
        "/p",
    ]
    assert picker.pick_arguments(None) == ["--pick", "file"]
    assert picker.pick_arguments(None, "weights", published_only=True) == [
        "--pick",
        "weights",
        "--published",
    ]
    line = json.dumps({"id": "pv", "path": "/a/b.trg"})
    assert picker.read_choice("engine 1.0\n" + line + "\n") == {"id": "pv", "path": "/a/b.trg"}
    assert picker.read_choice("") is None
    assert picker.read_choice("{not json") is None
    assert picker.read_choice('{"id": "no path"}') is None


def test_pick_runs_the_hub(monkeypatch, capsys):
    calls = []

    def runner(args, env):
        calls.append((args, env))
        return subprocess.CompletedProcess(args, 0, json.dumps({"path": "/x.tr"}) + "\n", "")

    monkeypatch.setenv("TIK_FOCUS_ID", "abc")
    monkeypatch.delenv("TIK_HUB_COMMAND", raising=False)
    found = picker.pick("/proj", "session", [".tr"], hub_command=["tik-hub"], runner=runner)
    assert found == {"path": "/x.tr"}
    args, env = calls[0]
    assert args == ["tik-hub", "--pick", "session", "--extensions", ".tr", "/proj"]
    assert "TIK_FOCUS_ID" not in env

    monkeypatch.setenv("TIK_HUB_COMMAND", "py -m hub")
    picker.pick("/proj", runner=runner)
    assert calls[-1][0][:3] == ["py", "-m", "hub"]

    def cancelled(args, env):
        return subprocess.CompletedProcess(args, 1, "", "")

    assert picker.pick("/proj", runner=cancelled) is None
    monkeypatch.delenv("TIK_HUB_COMMAND")
    monkeypatch.setattr(picker, "find_hub_command", lambda: None)
    assert picker.pick("/proj", runner=runner) is None
    assert "could not find the Tik Manager hub" in capsys.readouterr().out


def test_the_provider_shows_tik_manager_s_icons(trigger):
    vcs = provider.register()()
    assert vcs.icon_path().name == "tik_hub.png" and vcs.icon_path().is_file()
    assert vcs.verb_icon("new_version").name == "tik_new_version.png"
    assert vcs.verb_icon("publish").name == "tik_publish.png"
    assert vcs.verb_icon("something else") is None
    # the one icon folder (tik_bridge.icons); Save New Work has no icon of its own
    from tik_bridge import icons

    assert vcs.icon_path().parent == vcs.verb_icon("publish").parent == Path(icons.FOLDER)
    assert vcs.verb_icon("new_work") is None


def test_ask_new_work_runs_the_hub_s_save_new_work(monkeypatch):
    calls = []
    answer = {"category_id": "cat", "name": "body", "notes": "n"}

    def runner(args, env):
        calls.append(args)
        return subprocess.CompletedProcess(args, 0, "hello\n" + json.dumps(answer) + "\n", "")

    monkeypatch.delenv("TIK_HUB_COMMAND", raising=False)
    found = picker.ask_new_work("/proj", "trigger3", "cat", "body", ["tik-hub"], runner)
    assert found == answer
    assert calls[0] == [
        "tik-hub",
        "--new-work",
        "trigger3",
        "--category",
        "cat",
        "--name",
        "body",
        "/proj",
    ]
    assert picker.new_work_arguments("/p", "trigger3", "c") == [
        "--new-work",
        "trigger3",
        "--category",
        "c",
        "/p",
    ]
    assert picker.read_new_work('{"name": "no category"}') is None
    assert picker.read_new_work("") is None

    def cancelled(args, env):
        return subprocess.CompletedProcess(args, 1, "", "")

    assert (
        picker.ask_new_work("/proj", "trigger3", "cat", runner=cancelled, hub_command=["h"]) is None
    )

    def failed(args, env):
        return subprocess.CompletedProcess(args, 1, "", "Traceback...\nKeyError: 'nodes'\n")

    with pytest.raises(RuntimeError, match="hub failed: KeyError: 'nodes'"):
        picker.ask_new_work("/proj", "trigger3", "cat", runner=failed, hub_command=["h"])


def test_the_provider_says_what_a_file_is(trigger, project):
    vcs = provider.register()()
    parse = fake_trigger.parse
    session, _created, ref = _stream(trigger, project, vcs)
    path = vcs.resolve(parse(ref)).path
    found = vcs.manages(str(path))
    assert (found.kind, found.ref, found.frozen) == ("work", ref, False)
    assert found.label == "anim_Animation_body"
    assert found.status == "Tik Manager work: anim_Animation_body v001"  # the footer's
    beside = path.parent.parent / "body_v002.trw"  # Trigger's own _v### beside the work
    assert vcs.manages(str(beside)).kind == "project"
    assert vcs.manages(str(project["root"].parent / "elsewhere.trw")) is None
    pinned = vcs.publish_data(parse(ref), "body weights")
    published = vcs.resolve(parse(pinned)).path
    found = vcs.manages(str(published))
    assert (found.kind, found.ref, found.frozen) == ("publish", pinned, True)
    assert found.status == "Tik Manager publish: anim_Animation_body v001, read-only"
    found = vcs.manages(str(path))  # published now, and still saved over
    assert found.published and not found.frozen
    assert vcs.manages(str(path)).status.endswith(", published")
    # the kind a designer reads it as goes into the reference
    assert vcs.manages(str(path), "face_scheme").ref.startswith(f"tik:{parse(ref).item}?role=face")


def test_a_new_stream_starts_at_the_scene_s_work_without_a_session(trigger, project, monkeypatch):
    vcs = provider.register()()
    session, _created = _started(trigger, project)
    scene = session.context()
    saved = trigger.host.session_path
    trigger.host.session = None  # a Face Designer scheme with no Trigger session
    assert trigger.host.session_path == ""
    monkeypatch.setattr(provider, "scene_path", lambda: saved)  # the rig's scene
    made = vcs.new_work("face_scheme", "face")
    assert made and trigger.new_work_asked[-1] == ("trigger3", scene.category_id, "face")


def test_shape_author_keeps_its_working_file_and_pack_in_tik_manager(trigger, project, monkeypatch):
    from tik_bridge.trigger3_setup import shape_author

    vcs = provider.register()()
    monkeypatch.setattr(shape_author, "_vcs", lambda: vcs)
    _started(trigger, project)
    store = shape_author.TikManagerStore()

    def writes(text):
        def save(path):
            Path(path).write_text(text)
            return True

        return save

    first = store.new_work("elf", writes("#usda 1.0 first"))
    # A work of Shape Author's own, asked for as such, starting on the scene's category.
    assert trigger.new_work_asked[-1] == ("shape_author", project["category"].id, "elf")
    assert store.manages(first) == "work"
    # Its version is one .usdc file, in the work's usual place, holding what Shape
    # Author wrote (never a folder with an empty placeholder, never under trigger3).
    first_path = Path(first)
    assert first_path.is_file() and first_path.read_text() == "#usda 1.0 first"
    assert first_path.name.endswith("_elf_v001.usdc")
    assert "shape_author" in first_path.parts and "trigger3" not in first_path.parts
    engine = project["engine"]
    engine.refresh()
    work = engine.get(fake_trigger.parse(vcs.manages(first, "shape_author").ref).item)
    assert work.body["dcc"] == "shape_author"
    (version,) = engine.index.work_versions(work.id)
    assert not version.body.get("folder") and version.body["file_format"] == ".usdc"
    assert version.body["scene_sha256"]  # the real file's hash, recorded as it was saved
    second = store.new_version(first, writes("#usda 1.0"))
    assert second != first and store.manages(second) == "work"
    assert Path(second).read_text() == "#usda 1.0"
    assert store.publish(second, "first").startswith("published ")
    assert store.manages(second) == "work"  # published, and still saved over
    assert store.manages(str(project["root"] / "by_hand.usda")) == "project"

    # Publish: one publish of a version, the working file and its pack together.
    third = store.new_version(second, writes("#usda 1.0 shapes"))
    pack = store.pack_path(third)
    assert str(project["root"]) not in pack  # written outside the project first
    assert pack.endswith("_pack.usdc")  # binary, as Shape Author writes it
    Path(pack).write_text("#usda 1.0 pack")
    said = store.publish_pack(third, pack, "with the pack")
    assert said.startswith("published ") and "with its pack" in said
    assert store.manages(third) == "work" and not Path(pack).parent.exists()
    engine.refresh()
    newest = max(
        engine.index.publish_versions(engine.publish_of(work.id).id),
        key=lambda version: version.body["number"],
    )
    elements = {e["role"]: e["path"] for e in newest.body["elements"]}
    assert set(elements) == {"shapes", "pack"}
    assert (project["root"] / elements["pack"]).read_text() == "#usda 1.0 pack"
    assert newest.body["notes"] == "with the pack"
    # Arda (TW-152): published, the same work version publishes again, as in every
    # DCC: a second publish version from it, with its own pack.
    pack = store.pack_path(third)
    Path(pack).write_text("#usda 1.0 pack again")
    assert store.publish_pack(third, pack, "again").startswith("published ")
    assert store.publish(third, "and again").startswith("published ")
    engine.refresh()
    from_third = [
        version
        for version in engine.index.publish_versions(engine.publish_of(work.id).id)
        if version.body["notes"] in ("with the pack", "again", "and again")
    ]
    assert sorted(v.body["notes"] for v in from_third) == ["again", "and again", "with the pack"]
    assert len({v.body["number"] for v in from_third}) == 3
    assert len({v.body["work_version_id"] for v in from_third}) == 1
    assert len(trigger.new_work_asked) == 1


def test_every_tool_s_status_bar_says_what_its_file_is_to_tik_manager(
    trigger, project, monkeypatch
):
    # Arda (TW-152): Face Designer said a work it published was no Tik Manager file,
    # and Shape Author said nothing. Every tool shows vcs.file_status, Trigger's own
    # answer; asked while Save New Work writes the file, it is no work yet, so the
    # tools ask again once the verb is done.
    from tik.trigger import vcs as trigger_vcs

    from tik_bridge.trigger3_setup import shape_author

    vcs = provider.register()()
    monkeypatch.setattr(shape_author, "_vcs", lambda: vcs)
    monkeypatch.setattr(trigger_vcs, "active", lambda: vcs, raising=False)
    _started(trigger, project)
    store = shape_author.TikManagerStore()
    loose = project["root"].parent / "loose.usda"
    loose.write_text("#usda 1.0")
    assert store.status(str(loose)) == ("Not a Tik Manager work", "none", "")
    assert store.status("")[0] == "Not a Tik Manager work"  # untitled
    during = []

    def save(path):
        Path(path).write_text("#usda 1.0")
        during.append(store.status(path))
        return True

    first = store.new_work("elf", save)
    assert during == [("Not a Tik Manager work", "none", "")]  # not made yet
    text, state, detail = store.status(first)
    assert text.endswith("elf · v001") and state == "latest" and detail
    assert store.publish(first, "first").startswith("published ")
    text, state, _detail = store.status(first)
    assert text.endswith("elf · v001 · published") and state == "latest"
    second = store.new_version(first, save)
    assert store.status(second)[0].endswith("elf · v002")
    assert store.status(first)[1] == "older"  # v002 is the newest now
    engine = project["engine"]
    engine.refresh()
    work = engine.get(fake_trigger.parse(vcs.manages(first, "shape_author").ref).item)
    (published,) = engine.index.publish_versions(engine.publish_of(work.id).id)
    path = vcs.resolve(
        fake_trigger.parse(f"tik:{engine.publish_of(work.id).id}?role=shapes&v=1")
    ).path
    text, state, _detail = store.status(str(path))
    assert text.endswith("elf · publish v001 · read-only") and state == "publish"


def test_save_new_work_into_another_project_the_dialog_picked(trigger, project, tmp_path_factory):
    from tik_bridge.session import open_engine

    vcs = provider.register()()
    _started(trigger, project)
    root = tmp_path_factory.mktemp("other")
    other = open_engine(str(root), user="arda")
    show = other.create_project("Other")
    asset = other.create_subproject(show.id, "elf", "asset")
    task = other.create_task(asset.id, "face", ["Rig"])
    (category,) = other.children(task.id, "category")
    trigger.new_work_answer = {
        "root": str(root),
        "category_id": category.id,
        "name": "face",
        "notes": "",
    }
    ref = vcs.new_work("face_scheme", "face")
    assert f"project={show.id}" in ref  # the reference says which project
    path = vcs.resolve(fake_trigger.parse(ref)).path
    assert str(root) in str(path) and path.suffix == ".json"  # the fake's face_scheme
    # Its chip's tooltip names that project before the place in it.
    assert vcs.describe(fake_trigger.parse(ref)).location == "Other: elf/face/Rig"
    assert len(project["engine"].children(project["category"].id, "work")) == 1  # the rig only


def test_a_text_shape_author_work_takes_its_next_version_binary(trigger, project, monkeypatch):
    # The Elf's working file is a work of .usda versions from before the files went
    # binary: its next version is a .usdc, and the format check lets it through.
    import sys

    from tik_bridge.trigger3_setup import shape_author

    vcs = provider.register()()
    monkeypatch.setattr(shape_author, "_vcs", lambda: vcs)
    _started(trigger, project)
    store = shape_author.TikManagerStore()

    def save(path):
        Path(path).write_text("shapes")
        return True

    extensions = sys.modules["tik.trigger.vcs"].kinds.EXTENSIONS
    monkeypatch.setitem(extensions, "shape_author", (".usda",))
    first = store.new_work("elf", save)
    assert first.endswith("_elf_v001.usda")
    monkeypatch.setitem(extensions, "shape_author", (".usdc", ".usda"))
    second = store.new_version(first, save)
    assert second.endswith("_elf_v002.usdc") and store.manages(second) == "work"
    again = store.new_work("elf", save)  # the quick Save New Work by the same name
    assert again.endswith("_elf_v003.usdc")


def test_shape_author_ingests_a_mesh_s_shape_joints_from_the_rig_extras(
    trigger, project, registry, monkeypatch
):
    # Arda (TW-152): Tik Publish's elements are the session (.tr), the rig (.mb) and the
    # Rig Extras bundle (guides, manifest, one Shape Joints file per mesh, each a piece).
    # Shape Author's rig-joints entries pick one mesh's piece and run the shape_joints
    # ingestor on it.
    action = publish.register()()
    session, created = _started(trigger, project)
    _same_artist(project)
    root = Path(project["root"])
    built = root / "built.mb"
    built.write_text("trigger's rig")
    tmp = root / "_publish_tmp"
    tmp.mkdir()
    # head binary, as Trigger writes it now; teeth text, as one published before
    head = tmp / "head_joints.usdc"
    head.write_text("PXR-USDC head")
    teeth = tmp / "teeth_joints.usda"
    teeth.write_text("#usda 1.0 teeth")
    guides = _guides(root / "built.trg", ["spine"])
    publish_set = fake_trigger.PublishSet(
        trigger.host.session.file_path,
        guides,
        [
            fake_trigger.Artifact("guides", guides),
            fake_trigger.Artifact("rig", built),
            fake_trigger.Artifact("shape_joints", head),
            fake_trigger.Artifact("shape_joints", teeth),
        ],
    )
    action.notes = "rig v1"
    action.deliver(publish_set, types.SimpleNamespace(session=trigger.host.session, log=print))
    engine = project["engine"]
    engine.refresh()
    work_id = created.work_version.parent_id
    rig = engine.publish_of(work_id)
    (version,) = engine.index.publish_versions(rig.id)
    elements = {e["role"]: e for e in version.body["elements"]}
    assert set(elements) == {"source", "rig", RIG_EXTRAS}
    assert elements["source"]["path"].endswith("_v001.tr")
    assert set(elements[RIG_EXTRAS]["pieces"]) == {
        "guides",
        "manifest",
        "shape_joints_head",
        "shape_joints_teeth",
    }
    # The picker offers each mesh's Shape Joints, by piece, and nothing else.
    found = pick_candidates(
        engine, work_id, [".usdc", ".usda"], published_only=True, roles=[RIG_EXTRAS]
    )
    assert {(c["kind"], c["piece"]) for c in found} == {
        ("publish", "shape_joints_head"),
        ("publish", "shape_joints_teeth"),
        ("publish_version", "shape_joints_head"),
        ("publish_version", "shape_joints_teeth"),
    }
    from tik_bridge.trigger3_setup import shape_author

    vcs = provider.register()()
    asked = []

    def pick(root, kind, extensions, published_only=False, current=None, roles=()):
        asked.append((kind, published_only, list(roles), current))
        return next(
            c for c in found if c["kind"] == "publish" and c["piece"] == "shape_joints_teeth"
        )

    monkeypatch.setattr(picker, "pick", pick)
    monkeypatch.setattr(shape_author, "_vcs", lambda: vcs)
    store = shape_author.TikManagerStore()
    ingested = []
    real = shape_author.TikManagerStore._ingest
    monkeypatch.setattr(
        shape_author.TikManagerStore,
        "_ingest",
        staticmethod(lambda active, ref: ingested.append(real(active, ref)) or ingested[-1]),
    )
    ref = store.pick_joints("")
    assert asked == [(RIG_EXTRAS, True, [RIG_EXTRAS], None)]
    assert ref == f"tik:{rig.id}?role={RIG_EXTRAS}&via=live&piece=shape_joints_teeth"
    # The ingestor took that mesh's file, and the reference resolves to it.
    assert Path(ingested[0]).read_text() == "#usda 1.0 teeth"
    assert Path(store.resolve(ref)).read_text() == "#usda 1.0 teeth"
    # The picker marks it when Shape Author asks again.
    store.pick_joints(ref)
    assert asked[-1][3] == {
        "work_id": work_id,
        "kind": "publish",
        "via": "live",
        "piece": "shape_joints_teeth",
    }


def test_the_shape_joints_ingestor_refuses_anything_but_a_joints_file(registry, tmp_path):
    from tik_bridge.handlers.shape_author import JOINTS_NODE, ShapeAuthorHandler

    handler = ShapeAuthorHandler()
    joints = tmp_path / "head_joints.usda"
    joints.write_text("#usda 1.0")
    assert handler.take_joints(str(joints), "pv-rig", 3) == JOINTS_NODE
    assert list(handler.iter_input_stamps()) == [("pv-rig", 3, JOINTS_NODE)]
    binary = tmp_path / "teeth_joints.usdc"
    binary.write_bytes(b"PXR-USDC")
    assert handler.take_joints(str(binary), "pv-rig", 4) == JOINTS_NODE
    with pytest.raises(ValueError, match="Joints file"):
        handler.take_joints(str(tmp_path / "rig.trg"), "pv-rig", 3)


def test_shape_author_s_files_are_binary_first_and_text_still_read():
    from tik_bridge.handlers.shape_author import ShapeAuthorHandler
    from tik_bridge.plugins.shape_author.ingest.shape_joints import ShapeJoints
    from tik_bridge.plugins.trigger3.extract.rig_extras import RigExtras
    from tik_bridge.trigger3_setup import shape_author

    assert ShapeAuthorHandler.formats == [".usdc", ".usda"]
    assert shape_author.EXTENSIONS == [".usdc", ".usda"]
    assert ShapeJoints.extensions == (".usdc", ".usda")
    assert {".usdc", ".usda"} <= set(RigExtras.extensions)


def test_save_new_work_saves_the_session_as_a_new_work(trigger, project):
    vcs = provider.register()()
    _started(trigger, project)
    first = trigger.host.session_path
    trigger.new_work_answer = {"category_id": project["category"].id, "name": "face", "notes": ""}
    made = vcs.save_new_work(trigger.host)
    # asked where, starting on the session's work's category; a work suggests no name
    assert trigger.new_work_asked[-1] == ("trigger3", project["category"].id, "")
    assert made == trigger.host.session_path and made != first
    engine = project["engine"]
    engine.refresh()
    names = sorted(w.body["name"] for w in engine.children(project["category"].id, "work"))
    assert names == ["anim_Animation_face", "anim_Animation_rig"]
    assert vcs.manages(made).kind == "work"
    trigger.new_work_answer = {}  # cancelled
    assert vcs.save_new_work(trigger.host) == ""


def test_home_project_is_the_file_s_then_the_env_s_then_the_last_used(
    trigger, project, tmp_path_factory, monkeypatch
):
    root = str(project["engine"].project_root)
    inside = os.path.join(root, "anything.usda")
    outside = str(tmp_path_factory.mktemp("loose") / "shapes.usda")
    monkeypatch.setattr(picker, "in_dcc", lambda: None)
    assert picker.home_project(inside) == root
    assert picker.home_project("", outside, inside) == root  # the first in a project
    assert picker.home_project(outside) == ""  # nothing known: the dialog asks
    monkeypatch.setattr(picker, "in_dcc", lambda: types.SimpleNamespace(last_project=lambda: root))
    assert picker.home_project(outside) == root  # the project the artist used last
    monkeypatch.setenv("TIK_PROJECT_ROOT", "/studio/show")
    assert picker.home_project(outside) == "/studio/show"
    assert picker.home_project(inside) == root


def test_save_new_work_outside_a_project_never_refuses(
    trigger, project, tmp_path_factory, monkeypatch
):
    # Arda's Shape Author file, saved before any project: Save New Work opens the dialog
    # on the project used last instead of refusing.
    vcs = provider.register()()
    root = str(project["engine"].project_root)
    loose = tmp_path_factory.mktemp("loose") / "loose_rig.tr"
    trigger.host.save_as(str(loose))
    monkeypatch.setattr(picker, "in_dcc", lambda: types.SimpleNamespace(last_project=lambda: root))
    trigger.new_work_answer = {
        "root": root,
        "category_id": project["category"].id,
        "name": "loose",
        "notes": "",
    }
    made = vcs.save_new_work(trigger.host)
    assert trigger.new_work_roots[-1] == root
    assert made and vcs.manages(made).kind == "work"
    # And a designer's data (Face Designer, Shape Author): the same project, no refusal.
    ref = vcs.new_work("face_scheme", "face")
    assert trigger.new_work_roots[-1] == root and ref.startswith("tik:")
    # No project known at all: the dialog is still opened, with no project to start on.
    trigger.host.save_as(str(loose))
    monkeypatch.setattr(picker, "in_dcc", lambda: None)
    trigger.new_work_answer = {}
    assert vcs.save_new_work(trigger.host) == ""
    assert trigger.new_work_roots[-1] == ""


def test_shape_author_needs_no_trigger_session(trigger, project, monkeypatch):
    # Arda's case: Shape Author on a file saved before any project, no Trigger session:
    # Save New Work, then the working file is found and published, never "the session
    # is not in a Tik Manager project".
    from tik_bridge.trigger3_setup import shape_author

    vcs = provider.register()()
    monkeypatch.setattr(shape_author, "_vcs", lambda: vcs)
    root = str(project["engine"].project_root)
    monkeypatch.setattr(picker, "in_dcc", lambda: types.SimpleNamespace(last_project=lambda: root))
    trigger.host.session = None
    assert trigger.host.session_path == ""
    trigger.new_work_answer = {
        "root": root,
        "category_id": project["category"].id,
        "name": "Shapes",
        "notes": "",
    }
    store = shape_author.TikManagerStore()

    def save(path):
        Path(path).write_text("#usda 1.0")
        return True

    first = store.new_work("Shapes", save)
    assert Path(first).is_file() and store.manages(first) == "work"
    assert "project=" in vcs.manages(first, "shape_author").ref  # resolves on its own
    second = store.new_version(first, save)
    assert store.publish(second, "n").startswith("published ")


def test_a_document_save_that_fails_makes_no_version(trigger, project, monkeypatch):
    vcs = provider.register()()
    _started(trigger, project)
    with pytest.raises(RuntimeError, match="not saved"):
        vcs.new_document_work("shape_author", "elf", lambda path: False)
    engine = project["engine"]
    engine.refresh()
    works = [w for w in engine.children(project["category"].id, "work")]
    shape = [w for w in works if w.body["dcc"] == "shape_author"]
    assert all(not engine.index.work_versions(w.id) for w in shape)


def test_a_session_kept_elsewhere_is_never_recorded_as_the_version(trigger, project, monkeypatch):
    # An older Trigger whose Save As was cancelled answered the old session path; Tik
    # Manager recorded face_Rig_v001.tr as v002 and v003. It now refuses the version.
    session, _created = _started(trigger, project)
    first = trigger.host.session_path
    monkeypatch.setattr(trigger.host, "save_as", lambda path: Path(first))
    result = session.increment_version("again")
    assert not result.ok and "did not save" in result.message
    engine = project["engine"]
    engine.refresh()
    (work,) = engine.children(project["category"].id, "work")
    assert [v.body["number"] for v in engine.index.work_versions(work.id)] == [1]


def _same_artist(project):
    """The provider's engine for the project is the test's: one artist, as in Maya (the
    publish action opens its own, as the machine's user, otherwise)."""
    from tik_bridge.trigger3_setup.provider import project_root

    root = project_root(str(project["root"] / "x.tr")) or str(project["root"])
    provider._ENGINES[root] = project["engine"]


def test_tik_publish_with_unsaved_changes_publishes_the_open_version(trigger, project, registry):
    # Arda's v006: saved over by hand behind Tik Manager's back, then the publish list
    # edited, then Tik Publish. It saves the session over the open version (decision 0017),
    # publishes that one and stays on it: no version on top.
    action = publish.register()()
    session, created = _started(trigger, project)
    _same_artist(project)
    logged = []
    ctx = types.SimpleNamespace(session=trigger.host.session, log=logged.append)
    root = Path(project["root"])
    built = root / "built.mb"
    built.write_text("trigger's rig")
    guides = _guides(root / "built.trg", ["spine"])
    publish_set = fake_trigger.PublishSet(
        trigger.host.session.file_path,
        guides,
        [fake_trigger.Artifact("guides", guides), fake_trigger.Artifact("rig", built)],
    )
    opened = trigger.host.session_path
    Path(opened).write_text(json.dumps({"guides": ["by hand"]}))
    trigger.host.is_modified = True
    action.deliver(publish_set, ctx)
    assert logged == ["Published to Tik Manager: v001"]
    assert trigger.host.session_path == opened
    engine = project["engine"]
    engine.refresh()
    work_id = created.work_version.parent_id
    assert [v.body["number"] for v in engine.index.work_versions(work_id)] == [1]
    (published,) = engine.index.publish_versions(engine.publish_of(work_id).id)
    assert published.body["work_version_id"] == created.work_version.id
    assert not engine.scene_changed(created.work_version.id)


def test_tik_publish_of_a_published_version_with_changes_publishes_it_again(
    trigger, project, registry
):
    # Its publish holds its own .tr: the changes are saved over v001, which is published
    # again (decision 0018).
    action = publish.register()()
    session, created = _started(trigger, project)
    _same_artist(project)
    assert session.publish().ok
    logged = []
    ctx = types.SimpleNamespace(session=trigger.host.session, log=logged.append)
    root = Path(project["root"])
    built = root / "built.mb"
    built.write_text("trigger's rig")
    guides = _guides(root / "built.trg", ["spine"])
    publish_set = fake_trigger.PublishSet(
        trigger.host.session.file_path,
        guides,
        [fake_trigger.Artifact("guides", guides), fake_trigger.Artifact("rig", built)],
    )
    trigger.host.is_modified = True
    action.deliver(publish_set, ctx)
    assert logged == ["Published to Tik Manager: v002"]
    assert trigger.host.session_path.endswith("_v001.tr")
    engine = project["engine"]
    engine.refresh()
    work_id = created.work_version.parent_id
    newest = engine.index.publish_versions(engine.publish_of(work_id).id)[-1]
    assert engine.get(newest.body["work_version_id"]).body["number"] == 1


def test_a_tool_registered_from_its_own_package_keeps_its_documents_as_works(
    trigger, project, monkeypatch, tmp_path_factory
):
    # A tool Tik Manager does not ship declares itself (a *.tiktool.json on
    # TIK_TOOL_PATH); its documents are then works of its own, as Shape Author's are,
    # with nothing of the tool in Tik Manager.
    from tik_manager5.core import dccs

    folder = tmp_path_factory.mktemp("tools")
    (folder / "drawer.tiktool.json").write_text(
        json.dumps(
            {"id": "drawer", "name": "Drawer", "extensions": [".drw"], "document_kind": "drawing"}
        )
    )
    monkeypatch.setenv(dccs.TOOL_PATH, str(folder))
    vcs = provider.register()()
    _started(trigger, project)

    def writes(text):
        def save(path):
            Path(path).write_text(text)
            return True

        return save

    made = vcs.new_document_work("drawing", "sketch", writes("first"))
    assert trigger.new_work_asked[-1] == ("drawer", project["category"].id, "sketch")
    first = Path(vcs.resolve(fake_trigger.parse(made)).path)
    assert first.suffix == ".drw" and first.read_text() == "first"
    engine = project["engine"]
    engine.refresh()
    work = engine.get(fake_trigger.parse(vcs.manages(str(first), "drawing").ref).item)
    assert work.body["dcc"] == "drawer"
    second = vcs.new_document_version(fake_trigger.parse(made), writes("second"))
    second_path = Path(vcs.resolve(fake_trigger.parse(second)).path)
    assert second_path != first and second_path.read_text() == "second"

    extra = tmp_path_factory.mktemp("extra") / "notes.json"
    extra.write_text("{}")
    published = vcs.publish_elements(
        fake_trigger.parse(vcs.manages(str(second_path), "drawing").ref),
        [("drawing", str(second_path)), ("notes", str(extra))],
        "drawing",
        "first publish",
    )
    resolved = Path(vcs.resolve(fake_trigger.parse(published)).path)
    assert resolved.suffix == ".drw" and resolved.read_text() == "second"


def test_a_publish_number_taken_before_a_long_job_is_the_one_its_result_gets(
    trigger, project, monkeypatch, tmp_path_factory
):
    # Arda: Train and Publish takes the publish slot first and keeps it through the
    # training; a publish made meanwhile takes the next number, and the result lands in
    # the slot taken. A slot given up is abandoned at once, never used again.
    import json as _json

    from tik_manager5.core import dccs

    folder = tmp_path_factory.mktemp("tools")
    (folder / "drawer.tiktool.json").write_text(
        _json.dumps(
            {"id": "drawer", "name": "Drawer", "extensions": [".drw"], "document_kind": "drawing"}
        )
    )
    monkeypatch.setenv(dccs.TOOL_PATH, str(folder))
    vcs = provider.register()()
    _started(trigger, project)

    def save(path):
        Path(path).write_text("drawing")
        return True

    made = vcs.new_document_work("drawing", "sketch", save)
    path = Path(vcs.resolve(fake_trigger.parse(made)).path)
    ref = fake_trigger.parse(vcs.manages(str(path), "drawing").ref)
    reserved = vcs.reserve_publish(ref)
    assert reserved["number"] == 1 and reserved["label"].endswith("v001")
    _json.dumps(reserved)  # kept on disk while the job runs

    meanwhile = vcs.publish_elements(ref, [("drawing", str(path))], "drawing", "meanwhile")
    assert fake_trigger.parse(meanwhile).version == 2
    path.write_text("the job's result")
    landed = vcs.publish_elements(
        ref, [("drawing", str(path))], "drawing", "after the job", reserved=reserved
    )
    assert fake_trigger.parse(landed).version == 1
    assert Path(vcs.resolve(fake_trigger.parse(landed)).path).read_text() == "the job's result"

    given_up = vcs.reserve_publish(ref)
    assert given_up["number"] == 3
    vcs.release_publish(given_up, "the training failed")
    engine = project["engine"]
    engine.refresh()
    publish_id = engine.publish_of(ref.item).id
    abandoned = streams.abandoned_claims(engine.store, publish_id, {1, 2})
    assert [claim.number for claim in abandoned] == [3]
    with pytest.raises(Exception, match="abandoned"):
        vcs.publish_elements(ref, [("drawing", str(path))], "drawing", "late", reserved=given_up)


def test_a_tool_s_main_ui_attaches_to_its_document_never_to_the_session(
    trigger, project, monkeypatch, tmp_path
):
    # Arda: Tik Manager opened from Gandalf's File menu saved a .tr. A tool's Main UI is
    # the hub attached to the tool's document: its Save New Work writes the tool's file.
    from tik_bridge.hub_attach import HubAttach
    from tik_bridge.trigger3_setup import document_launch, launch

    shown = []
    monkeypatch.setattr(HubAttach, "show_hub", lambda self: shown.append(self) or self)
    monkeypatch.setattr(document_launch, "_ATTACHED", {})
    monkeypatch.setattr(launch.MAIN, "install", lambda: None, raising=False)
    vcs = provider.register()()
    written = []

    def write(path):
        Path(path).write_text("scheme")
        written.append(path)
        return True

    current = tmp_path / "face_ui.trf"
    vcs.launch_document("face_scheme", lambda: str(current), write)
    (attached,) = shown
    assert attached is not launch.ATTACH
    handler = attached.handler_factory()
    assert handler.name == "face_designer" and handler.formats == [".json"]
    assert handler.current_scene() == os.path.normpath(str(current))
    target = tmp_path / "face_Rig_faceUI_v001.json"
    assert handler.save_as(str(target)) == str(target) and written == [str(target)]
    with pytest.raises(ValueError, match="cannot save"):
        handler.save_as(str(tmp_path / "session.tr"))
    # A second document of another kind gets its own hub, never this one.
    vcs.launch_document("shape_author", lambda: "", write)
    assert shown[1] is not attached and shown[1].handler_factory().name == "shape_author"


# -- several works set at once (tikworks' Auto Face spec §6) -----------------------------------


def _place(project):
    return {
        "root": str(project["engine"].project_root),
        "category_id": project["category"].id,
        "label": "SEQ01 / SH010 / anim / Animation",
    }


def test_place_slots_asks_once_with_each_kind_s_application(trigger, project, monkeypatch):
    vcs = provider.register()()
    monkeypatch.setenv("TIK_PROJECT_ROOT", str(project["engine"].project_root))
    asked = []

    def ask_slots(root, tool, slots, name=""):
        asked.append((str(root), tool, [dict(slot) for slot in slots], name))
        return {
            "root": str(root),
            "name": "anna",
            "places": {s["key"]: {"category_id": "c", "label": "a / b"} for s in slots},
        }

    monkeypatch.setattr(picker, "ask_slots", ask_slots)
    slots = [
        {"key": "model", "label": "Model", "kind": "model"},
        {"key": "shapes", "label": "Shape Author", "kind": "shape_author"},
        {"key": "rig", "label": "Rig", "kind": "session"},
    ]
    answer = vcs.place_slots("auto_face", slots, "anna")
    root = str(project["engine"].project_root)
    assert asked == [
        (
            root,
            "auto_face",
            [
                {"key": "model", "label": "Model", "dcc": "maya", "file_format": ".mb"},
                {
                    "key": "shapes",
                    "label": "Shape Author",
                    "dcc": "shape_author",
                    "file_format": ".usdc",
                },
                {"key": "rig", "label": "Rig", "dcc": "trigger3", "file_format": ".tr"},
            ],
            "anna",
        )
    ]
    assert answer["name"] == "anna"
    assert answer["places"]["rig"] == {"root": root, "category_id": "c", "label": "a / b"}
    monkeypatch.setattr(picker, "ask_slots", lambda *args, **kwargs: None)
    assert vcs.place_slots("auto_face", slots, "anna") == {}


def test_a_document_work_goes_to_a_place_without_asking(trigger, project):
    vcs = provider.register()()

    def save(path):
        Path(path).write_text("#usda 1.0")
        return True

    made = vcs.new_document_work("shape_author", "anna", save, place=_place(project))
    assert trigger.new_work_asked == []
    ref = fake_trigger.parse(made)
    assert ref.work_version == 1 and "project=" in made
    engine = project["engine"]
    engine.refresh()
    (work,) = [w for w in engine.children(project["category"].id, "work")]
    assert work.id == ref.item and work.body["dcc"] == "shape_author"
    assert Path(str(vcs.resolve(ref).path)).read_text() == "#usda 1.0"


def test_a_file_goes_to_a_place_without_asking(trigger, project, tmp_path):
    vcs = provider.register()()
    data = tmp_path / "anna_weights.trw"
    data.write_text("{}")
    made = vcs.new_work_from_file("weights", "anna", data, place=_place(project))
    assert trigger.new_work_asked == []
    assert Path(str(vcs.resolve(fake_trigger.parse(made)).path)).name == "anna_weights.trw"


def test_a_session_goes_to_a_place_without_asking(trigger, project, tmp_path):
    vcs = provider.register()()
    trigger.host.session.guides.modules = ["head"]
    made = vcs.save_new_work(trigger.host, place=_place(project), name="anna")
    assert trigger.new_work_asked == []
    assert made == trigger.host.session_path and made.endswith(".tr")
    engine = project["engine"]
    engine.refresh()
    (work,) = [w for w in engine.children(project["category"].id, "work")]
    assert work.body["name"] == "anim_Animation_anna" and work.body["dcc"] == "trigger3"
    assert vcs.manages(made).kind == "work"


def test_the_open_scene_is_saved_as_a_work_and_published(trigger, project, monkeypatch):
    from .conftest import FakeHandler

    scene = FakeHandler("six meshes")
    monkeypatch.setattr(provider, "scene_handler", lambda: scene)
    project["engine"].set_setting(
        "categories", "Animation", {"type": "shot", "validations": [], "extracts": []}
    )
    vcs = provider.register()()
    made = vcs.new_scene_work(_place(project), "anna", "From Auto Face")
    ref = fake_trigger.parse(made)
    assert ref.work_version == 1
    engine = project["engine"]
    engine.refresh()
    (work,) = [w for w in engine.children(project["category"].id, "work")]
    assert work.id == ref.item and work.body["dcc"] == "maya"
    assert scene.scene and Path(scene.scene).read_text() == "six meshes"
    published = vcs.publish_scene("First model")
    found = fake_trigger.parse(published)
    version = engine.resolve(found.item, None, via="live")
    assert found.via == "live" and found.role == version.body["entry"]
    published_file = Path(str(vcs.resolve(found).path))
    assert published_file.is_file() and "publish" in published_file.parts
    assert vcs.describe(found).number == 1


def test_what_is_filed_beside_a_work_scene_resolves_after_a_new_scene(
    trigger, project, tmp_path, monkeypatch
):
    # Arda's case (Auto Face): no Trigger session, and the model just saved is the open
    # scene. The rig is then built in a new scene, from the references alone.
    from .conftest import FakeHandler

    scene = FakeHandler("six meshes")
    monkeypatch.setattr(provider, "scene_handler", lambda: scene)
    monkeypatch.setattr(provider, "scene_path", lambda: scene.scene or "")
    project["engine"].set_setting(
        "categories", "Animation", {"type": "shot", "validations": [], "extracts": []}
    )
    vcs = provider.register()()
    assert trigger.host.session_path == ""

    def save(path):
        Path(path).write_text("{}")
        return True

    data = tmp_path / "anna_weights.trw"
    data.write_text("{}")
    work = vcs.new_scene_work(_place(project), "anna")
    layout = vcs.new_document_work("face_scheme", "anna", save, place=_place(project))
    made = {
        "scene work": work,
        "model": vcs.publish_scene("First model"),
        "layout work": layout,
        "layout": vcs.publish_document(fake_trigger.parse(layout), None, "First layout"),
        "weights": vcs.new_work_from_file("weights", "anna", data, place=_place(project)),
    }
    assert provider.project_root(scene.scene)  # the open scene is in the project

    scene.scene = None  # a new scene
    for what, ref in made.items():
        assert Path(str(vcs.resolve(fake_trigger.parse(ref)).path)).exists(), what


def test_a_scene_that_is_no_work_is_not_published(trigger, project, monkeypatch):
    from .conftest import FakeHandler

    monkeypatch.setattr(provider, "scene_handler", lambda: FakeHandler())
    monkeypatch.setenv("TIK_PROJECT_ROOT", str(project["engine"].project_root))
    vcs = provider.register()()
    with pytest.raises(LookupError, match="work version"):
        vcs.publish_scene("n")


def test_a_place_in_no_project_is_refused_in_a_sentence(trigger, tmp_path):
    vcs = provider.register()()
    place = {"root": str(tmp_path), "category_id": "c", "label": "x"}
    with pytest.raises(LookupError, match="no Tik Manager project"):
        vcs.new_work_from_file("weights", "anna", tmp_path / "missing.trw", place=place)


def test_a_check_that_fails_stops_the_publish_with_its_sentence(trigger, project, monkeypatch):
    from .conftest import FakeHandler

    scene = FakeHandler("six meshes")
    monkeypatch.setattr(provider, "scene_handler", lambda: scene)
    vcs = provider.register()()
    vcs.new_scene_work(_place(project), "anna")
    # The category lists no checks, so every Maya check loaded runs, and none can here.
    with pytest.raises(LookupError, match="Validation failed; nothing was published"):
        vcs.publish_scene("First model")
    engine = project["engine"]
    engine.refresh()
    (work,) = [w for w in engine.children(project["category"].id, "work")]
    assert engine.publish_of(work.id) is None


def test_ask_slots_shows_the_hub_s_window_in_this_process_only(monkeypatch):
    slots = [{"key": "rig", "label": "Rig", "dcc": "trigger3", "file_format": ".tr"}]
    monkeypatch.setattr(picker, "in_dcc", lambda: None)
    assert picker.ask_slots("/proj", "auto_face", slots, "anna") is None
    seen = []

    def ask_slots(root, tool, asked, name=""):
        seen.append((root, tool, asked, name))
        return {"root": root, "name": name, "places": {}}

    monkeypatch.setattr(picker, "in_dcc", lambda: types.SimpleNamespace(ask_slots=ask_slots))
    assert picker.ask_slots("/proj", "auto_face", slots, "anna") == {
        "root": "/proj",
        "name": "anna",
        "places": {},
    }
    assert seen == [("/proj", "auto_face", slots, "anna")]


def test_a_document_is_published_with_what_is_beside_it(trigger, project, tmp_path):
    vcs = provider.register()()

    def save(path):
        Path(path).write_text("#usda 1.0 working")
        return True

    made = vcs.new_document_work("shape_author", "anna", save, place=_place(project))
    pack = tmp_path / "anna_pack.usdc"
    pack.write_text("the pack")
    published = vcs.publish_document(fake_trigger.parse(made), {"pack": str(pack)}, "First shapes")
    found = fake_trigger.parse(published)
    assert found.via == "live" and "project=" in published
    engine = project["engine"]
    version = engine.resolve(found.item, None, via="live")
    assert version.body["entry"] == "shapes"
    assert sorted(e["role"] for e in version.body["elements"]) == ["pack", "shapes"]
    as_pack = fake_trigger.ItemRef(found.scheme, found.item, dict(found.query, role="pack"))
    assert Path(str(vcs.resolve(as_pack).path)).read_text() == "the pack"
    assert pack.read_text() == "the pack"  # copied in, never moved


def test_a_folder_beside_a_document_is_published_as_a_bundle(trigger, project, tmp_path):
    # TikWorks' Identity: one file per filmed clip, each a piece a reader can name.
    vcs = provider.register()()

    def save(path):
        Path(path).write_text("the identity")
        return True

    made = vcs.new_document_work("shape_author", "anna", save, place=_place(project))
    fits = tmp_path / "fits"
    fits.mkdir()
    for clip in ("talk", "smile"):
        (fits / (clip + ".npz")).write_text("fit of " + clip)
    published = vcs.publish_document(fake_trigger.parse(made), {"fits": str(fits)}, "Two clips")
    found = fake_trigger.parse(published)
    version = project["engine"].resolve(found.item, None, via="live")
    bundle = next(e for e in version.body["elements"] if e["role"] == "fits")
    assert bundle["bundled"] and bundle["files"] == 2
    assert sorted(bundle["pieces"]) == ["smile.npz", "talk.npz"]

    def read(**query):
        ref = fake_trigger.ItemRef(found.scheme, found.item, dict(found.query, **query))
        return Path(str(vcs.resolve(ref).path))

    # What an ingestor is handed: the element's folder.
    folder = project["engine"].locate(version.id, "fits").path
    assert sorted(item.name for item in Path(str(folder)).iterdir()) == ["smile.npz", "talk.npz"]
    assert read(role="fits", piece="talk.npz").read_text() == "fit of talk"
    assert sorted(item.name for item in fits.iterdir()) == ["smile.npz", "talk.npz"]


def test_a_document_alone_is_published_as_it_is(trigger, project):
    vcs = provider.register()()

    def save(path):
        Path(path).write_text("{}")
        return True

    made = vcs.new_document_work("face_scheme", "anna", save, place=_place(project))
    published = vcs.publish_document(fake_trigger.parse(made), None, "First layout")
    found = fake_trigger.parse(published)
    assert found.via == "live" and found.role == "face_scheme"
    assert Path(str(vcs.resolve(found).path)).read_text() == "{}"


# -- a file published as it is (tikworks' Auto Face spec §16: the skin's texture) ---------------


def test_a_file_is_published_as_a_snapshot_at_a_place(trigger, project, tmp_path):
    vcs = provider.register()()
    picture = tmp_path / "anna_skin.png"
    picture.write_bytes(b"\x89PNG the skin")

    published = vcs.publish_snapshot(_place(project), "anna_skin", str(picture), "From photos")

    found = fake_trigger.parse(published)
    assert found.via == "live" and found.role == "snapshot" and "project=" in published
    there = Path(str(vcs.resolve(found).path))
    assert there.suffix == ".png"  # Tik Manager names the file: go by the reference
    assert there.read_bytes() == b"\x89PNG the skin"
    assert picture.exists()  # copied in, never moved
    version = project["engine"].resolve(found.item, None, via="live")
    assert version.body["notes"] == "From photos"


def test_a_snapshot_asks_nothing_and_says_why_it_was_refused(trigger, project, tmp_path):
    vcs = provider.register()()
    picture = tmp_path / "anna_skin.png"
    picture.write_bytes(b"x")

    with pytest.raises(LookupError, match="no Tik Manager project"):
        vcs.publish_snapshot({"root": "/nowhere/at/all", "category_id": "c"}, "a", str(picture))
    with pytest.raises(LookupError):
        vcs.publish_snapshot(dict(_place(project), category_id="none"), "a", str(picture))
    with pytest.raises(LookupError, match="no file"):
        vcs.publish_snapshot(_place(project), "a", str(tmp_path / "gone.png"))


def test_a_snapshot_without_notes_gets_the_provider_s_own(trigger, project, tmp_path):
    vcs = provider.register()()
    picture = tmp_path / "anna_skin.png"
    picture.write_bytes(b"x")

    published = vcs.publish_snapshot(_place(project), "anna_skin", str(picture))

    found = fake_trigger.parse(published)
    version = project["engine"].resolve(found.item, None, via="live")
    assert version.body["notes"] == "anna_skin.png from Trigger"


# -- a run made again under the same name ------------------------------------------------------

_AGAIN = [
    {"key": "model", "label": "Model", "kind": "model", "name": "anna"},
    {"key": "shapes", "label": "Shape Author", "kind": "shape_author", "name": "anna"},
    {"key": "rig", "label": "Rig", "kind": "session", "name": "anna"},
]


@pytest.fixture
def filing(trigger, project, tmp_path, monkeypatch):
    """``run(text, over)`` files a whole character ``anna`` at one place, as Auto Face
    does, every file holding ``text``; ``versions()`` is what the works then hold."""
    from .conftest import FakeHandler

    engine = project["engine"]
    engine.set_setting(
        "categories", "Animation", {"type": "shot", "validations": [], "extracts": []}
    )
    vcs = provider.register()()

    def run(text, over=False):
        trigger.host.session = fake_trigger.TriggerSession()
        scene = FakeHandler(text)
        monkeypatch.setattr(provider, "scene_handler", lambda: scene)
        monkeypatch.setattr(provider, "scene_path", lambda: scene.scene or "")
        places = {slot["key"]: _place(project) for slot in _AGAIN}
        place = (vcs.over_latest(places) if over else places)["rig"]
        made = {"model": vcs.new_scene_work(place, "anna")}
        made["model publish"] = vcs.publish_scene("The model")

        def save(path):
            Path(path).write_text(text)
            return True

        made["shapes"] = vcs.new_document_work("shape_author", "anna", save, place=place)
        made["shapes publish"] = vcs.publish_document(
            fake_trigger.parse(made["shapes"]), None, "The shapes"
        )
        folder = tmp_path / text
        payload = folder / "anna_weights" / f"{text}.twb"
        payload.parent.mkdir(parents=True)
        payload.write_text(text)
        for name in ("anna_weights.trw", "anna_poses.tra", "anna_skin.png"):
            (folder / name).write_text(text)
        made["texture publish"] = vcs.publish_snapshot(place, "anna_skin", folder / "anna_skin.png")
        made["weights"] = vcs.new_work_from_file(
            "weights", "anna", folder / "anna_weights.trw", folder / "anna_weights", place=place
        )
        made["poses"] = vcs.new_work_from_file(
            "animation", "anna", folder / "anna_poses.tra", place=place
        )
        trigger.host.session.guides.modules = [text]
        made["session"] = vcs.save_new_work(trigger.host, place=place, name="anna")
        engine.refresh()
        return made

    def versions():
        engine.refresh()
        works = engine.children(project["category"].id, "work")
        return {
            (work.body["dcc"], work.body["name"]): (
                [v.body["number"] for v in engine.index.work_versions(work.id)],
                len(engine.index.publish_versions(engine.publish_of(work.id).id))
                if engine.publish_of(work.id)
                else 0,
            )
            for work in works
        }

    def read(ref):
        return Path(str(vcs.resolve(fake_trigger.parse(ref)).path))

    return types.SimpleNamespace(vcs=vcs, run=run, versions=versions, read=read)


def _there(filing, project):
    return filing.vcs.works_there({slot["key"]: _place(project) for slot in _AGAIN}, _AGAIN)


def test_works_there_says_the_latest_version_of_each_slot(filing, project):
    assert _there(filing, project) == []
    filing.run("one")
    assert _there(filing, project) == [
        {"key": "model", "label": "anim_Animation_anna v001", "keeps": ""},
        {"key": "shapes", "label": "anim_Animation_anna v001", "keeps": ""},
        # the weights and the poses are the first two versions of the rig's work
        {"key": "rig", "label": "anim_Animation_anna v003", "keeps": ""},
    ]
    others = [dict(slot, name="ben") for slot in _AGAIN]
    places = {slot["key"]: _place(project) for slot in others}
    assert filing.vcs.works_there(places, others) == []


def test_a_run_made_again_makes_next_versions(filing):
    filing.run("one")
    before = filing.versions()
    filing.run("two")
    after = filing.versions()
    for work, (numbers, publishes) in before.items():
        assert len(after[work][0]) == 2 * len(numbers), work
        assert after[work][1] == 2 * publishes, work


def test_over_latest_saves_over_what_the_last_run_made(filing, trigger, project):
    first = filing.run("one")
    before = filing.versions()
    second = filing.run("two", over=True)

    # The same work versions, each stream over its own, and a publish of each again.
    after = filing.versions()
    assert {work: numbers for work, (numbers, _) in after.items()} == {
        work: numbers for work, (numbers, _) in before.items()
    }
    assert {work: count for work, (_, count) in after.items()} == {
        work: 2 * count for work, (_, count) in before.items()
    }
    for what in ("model", "shapes", "weights", "poses", "session"):
        assert second[what] == first[what], what
    for what in ("model", "shapes", "weights", "poses"):
        assert filing.read(second[what]).read_text() == "two", what
    for what in ("shapes publish", "texture publish"):
        assert filing.read(second[what]).read_text() == "two", what
    assert "two" in Path(second["session"]).read_text()
    # Nothing of the old weights stays beside the new ones.
    weights = filing.read(second["weights"])
    assert [p.name for p in (weights.parent / "anna_weights").iterdir()] == ["two.twb"]
    # Tik Manager's record is of what is there now, so nothing reads as changed.
    engine = project["engine"]
    for work in engine.children(project["category"].id, "work"):
        for version in engine.index.work_versions(work.id):
            assert not engine.scene_changed(version.id), version.body["scene_path"]
    # What was published first is kept as it was.
    skin = fake_trigger.parse(second["texture publish"])
    pinned = fake_trigger.ItemRef(skin.scheme, skin.item, dict(skin.query, v="1"))
    pinned.query.pop("via")
    assert Path(str(filing.vcs.resolve(pinned).path)).read_text() == "one"


def test_over_latest_with_nothing_there_makes_the_works(filing):
    filing.run("one", over=True)
    assert all(numbers[0] == 1 for numbers, _count in filing.versions().values())


def test_over_latest_never_saves_over_someone_else_s(filing, project, monkeypatch):
    filing.run("one")
    before = filing.versions()
    engine = project["engine"]
    monkeypatch.setattr(type(engine.principal), "is_me", lambda self, author: False)
    there = _there(filing, project)
    assert len(there) == 3 and all(work["keeps"].startswith("saved by ") for work in there)
    filing.run("two", over=True)
    after = filing.versions()
    assert all(len(after[work][0]) == 2 * len(before[work][0]) for work in before)


def test_a_document_goes_over_the_last_version_only(filing):
    filing.run("one")
    filing.run("two")
    third = filing.run("three", over=True)
    ref = fake_trigger.parse(third["shapes"])
    assert ref.work_version == 2
    ref.query["wv"] = "1"
    assert Path(str(filing.vcs.resolve(ref).path)).read_text() == "one"
