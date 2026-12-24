"""Photoshop through its Tik Manager panel (TM5-96): the WebSocket link, the handler, the
plugins, the host and the installer, against a pretend panel (``fake_photoshop``)."""

from __future__ import annotations

import ast
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
import types
import zipfile
from pathlib import Path

import pytest

from tik_bridge import photoshop_link, photoshop_setup
from tik_bridge.actions import SHELF_ACTIONS
from tik_bridge.handlers import handler_for
from tik_bridge.handlers.photoshop import (
    Layer,
    PhotoshopHandler,
    image_options,
    read_inputs,
    write_inputs,
)
from tik_bridge.photoshop_link import PhotoshopError, PhotoshopLink, PhotoshopUnavailable
from tik_bridge.photoshop_setup import host
from tik_bridge.plugins import builtin_folders
from tik_bridge.session import Session
from tik_manager5.integrations import Host, detect
from tik_manager5.integrations.install import (
    PHOTOSHOP_REGISTER,
    install,
    is_installed,
    uninstall,
)
from tik_manager5.plugins import (
    IngestRequest,
    PluginContext,
    PluginFailure,
    PluginRegistry,
    PublishRunner,
    load_plugin_folders,
    run_ingest,
)

from .fake_photoshop import FakePhotoshop, handshake, send_text

BRIDGE = Path(__file__).resolve().parents[2] / "bridge"
UXP = BRIDGE / "tik_bridge" / "photoshop_setup" / "uxp"


@pytest.fixture
def link(tmp_path):
    served = PhotoshopLink().start(str(tmp_path / "run" / "photoshop" / "link.json"))
    photoshop_link.set_current(served)
    yield served
    photoshop_link.set_current(None)
    served.close()


@pytest.fixture
def ps(link):
    panel = FakePhotoshop(link)
    assert link.wait_connected(5)
    yield panel
    panel.close()


def wait_for(condition, timeout=5.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if condition():
            return True
        time.sleep(0.01)
    return False


# -- the link ---------------------------------------------------------------------------------


def test_link_file_is_private_and_goes_with_the_link(tmp_path):
    path = tmp_path / "run" / "photoshop" / "link.json"
    served = PhotoshopLink().start(str(path))
    info = json.loads(path.read_text())
    assert info["port"] == served.port and info["token"] == served.token
    assert info["pid"] == os.getpid()
    if os.name == "posix":
        assert path.stat().st_mode & 0o777 == 0o600
    assert photoshop_link.read_link(str(path)) == info
    served.close()
    assert not path.exists()
    assert photoshop_link.read_link(str(path)) is None


def test_only_the_token_holder_connects(link):
    sock, status, _ = handshake(link.port, "wrong")
    assert status.startswith("HTTP/1.1 403")
    sock.close()
    sock, status, _ = handshake(link.port, link.token, path="/other")
    assert status.startswith("HTTP/1.1 400")
    sock.close()
    assert not link.connected
    with pytest.raises(PhotoshopUnavailable, match="Open the Tik Manager panel"):
        link.call("info")


def test_calls_round_trip(ps, link):
    assert link.call("info")["document"] is None
    assert wait_for(lambda: link.hello.get("photoshop") == "26.1.0")
    ps.new_document("poster")
    assert link.call("info")["document"]["name"] == "poster"
    ps.fail["save"] = "The disk is full."
    with pytest.raises(PhotoshopError, match="The disk is full."):
        link.call("save", path="x", format={}, extra={}, copy=True)


def test_big_and_fragmented_messages(ps, link):
    doc = ps.new_document()
    doc["xmp"] = "x" * 200000  # a 64-bit length frame each way
    assert link.call("xmp_get") == doc["xmp"]
    got = []
    link.on_message = got.append
    send_text(ps.sock, json.dumps({"type": "event", "event": "changed", "pad": "y" * 500}), 3)
    assert wait_for(lambda: got)
    assert got[0]["event"] == "changed"


def test_ping_is_answered(link):
    sock, status, _ = handshake(link.port, link.token)
    assert status.startswith("HTTP/1.1 101")
    sock.sendall(photoshop_link.encode_frame(0x9, b"hi", mask=os.urandom(4)))
    _fin, opcode, payload = photoshop_link.read_frame(sock, require_mask=False)
    assert (opcode, payload) == (0xA, b"hi")
    sock.close()


@pytest.mark.parametrize("size", [0, 1, 3, 4, 5, 125, 126, 65535, 65536, 1 << 20])
def test_masking_matches_rfc_6455_byte_by_byte(size):
    payload, mask = os.urandom(size), os.urandom(4)
    masked = photoshop_link._unmask(payload, mask)
    assert masked == bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
    assert photoshop_link._unmask(masked, mask) == payload
    left, right = socket.socketpair()
    try:
        sender = threading.Thread(
            target=left.sendall, args=(photoshop_link.encode_frame(0x2, payload, mask=mask),)
        )
        sender.start()
        assert photoshop_link.read_frame(right) == (True, 0x2, payload)
        sender.join()
    finally:
        left.close()
        right.close()


def test_a_lost_panel_fails_the_waiting_call(link):
    sock, _status, _ = handshake(link.port, link.token)
    assert link.wait_connected(5)
    errors = []

    def call():
        try:
            link.call("layers")
        except PhotoshopUnavailable as exc:
            errors.append(str(exc))

    thread = threading.Thread(target=call)
    thread.start()
    time.sleep(0.1)
    sock.close()
    thread.join(5)
    assert errors and "Open the Tik Manager panel" in errors[0]
    assert wait_for(lambda: not link.connected)


def test_a_new_panel_replaces_the_old(link):
    first = FakePhotoshop(link)
    assert link.wait_connected(5)
    second = FakePhotoshop(link, version="27.0.0")
    assert wait_for(lambda: link.hello.get("photoshop") == "27.0.0")
    assert link.call("info")["version"] == "27.0.0"
    first.close()
    second.close()


def test_a_new_panel_fails_the_calls_sent_to_the_old(link):
    sock, _status, _ = handshake(link.port, link.token)  # never answers
    assert link.wait_connected(5)
    errors = []

    def call():
        started = time.monotonic()
        try:
            link.call("layers", timeout=5)
        except PhotoshopUnavailable as exc:
            errors.append((str(exc), time.monotonic() - started))
        except PhotoshopError as exc:
            errors.append((f"timed out: {exc}", time.monotonic() - started))

    thread = threading.Thread(target=call)
    thread.start()
    time.sleep(0.1)
    ps = FakePhotoshop(link, version="27.0.0")
    thread.join(5)
    assert errors and "Open the Tik Manager panel" in errors[0][0]
    assert errors[0][1] < 2
    assert link.connected
    assert link.call("info")["version"] == "27.0.0"
    ps.close()
    sock.close()


def test_unmasked_client_frames_are_refused(link):
    sock, _status, _ = handshake(link.port, link.token)
    assert link.wait_connected(5)
    sock.sendall(photoshop_link.encode_frame(0x1, b"{}"))
    assert wait_for(lambda: not link.connected)
    sock.close()


# -- stamps in XMP and the save options ----------------------------------------------------------


def test_inputs_live_in_the_documents_xmp():
    assert read_inputs("") == {} and read_inputs(None) == {}
    stamped = write_inputs("", {"7": {"id": "pv<1>&", "number": 3}})
    assert 'xmlns:tik="http://tikmanager.com/ns/tm5/1.0/"' in stamped
    assert "<tik:inputs>" in stamped and "pv<1>" not in stamped  # escaped
    assert read_inputs(stamped) == {"7": {"id": "pv<1>&", "number": 3}}

    photoshop = (
        '<x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:RDF xmlns:rdf="r">'
        '<rdf:Description rdf:about="" xmlns:xmp="http://ns.adobe.com/xap/1.0/">'
        "<xmp:CreatorTool>Adobe Photoshop 26.1</xmp:CreatorTool>"
        "</rdf:Description></rdf:RDF></x:xmpmeta>"
    )
    once = write_inputs(photoshop, {"7": {"id": "a"}})
    twice = write_inputs(once, {"7": {"id": "b"}, "9": {"id": "c"}})
    assert twice.count("<tik:inputs>") == 1 and twice.count("xmlns:tik=") == 1
    assert "<xmp:CreatorTool>Adobe Photoshop 26.1</xmp:CreatorTool>" in twice
    assert read_inputs(twice) == {"7": {"id": "b"}, "9": {"id": "c"}}
    cleared = write_inputs(twice, {})
    assert read_inputs(cleared) == {} and "CreatorTool" in cleared
    with pytest.raises(ValueError, match="no rdf:Description"):
        write_inputs("<x:xmpmeta/>", {"1": {}})


def test_inputs_photoshop_wrote_back_as_an_attribute_are_read_and_replaced():
    packet = (
        '<x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:RDF xmlns:rdf="r">'
        '<rdf:Description rdf:about="" xmlns:xmp="http://ns.adobe.com/xap/1.0/"'
        ' xmlns:tik="http://tikmanager.com/ns/tm5/1.0/" xmp:CreatorTool="Adobe Photoshop 26.1"'
        ' tik:inputs="{&quot;7&quot;: {&quot;id&quot;: &quot;a&amp;b&quot;,'
        ' &quot;number&quot;: 3}}"/>'
        "</rdf:RDF></x:xmpmeta>"
    )
    assert read_inputs(packet) == {"7": {"id": "a&b", "number": 3}}
    rewritten = write_inputs(packet, {"9": {"id": "c"}})
    assert rewritten.count("tik:inputs") == 2 and "tik:inputs=" not in rewritten  # one element
    assert rewritten.count("xmlns:tik=") == 1 and 'xmp:CreatorTool="Adobe' in rewritten
    assert read_inputs(rewritten) == {"9": {"id": "c"}}
    cleared = write_inputs(packet, {})
    assert "tik:inputs" not in cleared and read_inputs(cleared) == {}


def test_image_options_follow_tm4():
    fmt, extra = image_options("jpg", quality=20, embed_profile=False)
    assert fmt["_obj"] == "JPEG" and fmt["extendedQuality"] == 12
    assert extra == {"embedProfiles": False}
    fmt, extra = image_options("tif", alpha=False, layers=True)
    assert fmt["_obj"] == "TIFF" and extra["layers"] and not extra["alphaChannels"]
    assert image_options("tga")[0]["bitDepth"] == 32
    assert image_options(".png")[0]["_obj"] == "PNGFormat"
    with pytest.raises(ValueError, match="jpg, png, tif or tga"):
        image_options("gif")


# -- the handler --------------------------------------------------------------------------------


def test_handler_basics(ps, tmp_path):
    handler = handler_for("photoshop")
    assert isinstance(handler, PhotoshopHandler)
    assert handler.version() == "26.1.0"
    assert handler.current_scene() is None and handler.get_resolution() is None
    ps.new_document(width=4000, height=3000)
    assert handler.is_modified() and handler.get_resolution() == (4000, 3000)
    target = tmp_path / "work" / "poster_v001.psd"
    assert handler.save_as(str(target)) == str(target)
    assert handler.current_scene() == os.path.normpath(str(target))
    assert not handler.is_modified()
    assert json.loads(target.read_text())["as"]["_obj"] == "photoshop35Format"
    big = tmp_path / "work" / "poster_v002.psb"
    handler.save_as(str(big))
    assert json.loads(big.read_text())["as"]["_obj"] == "largeDocumentFormat"
    with pytest.raises(ValueError, match="cannot save"):
        handler.save_as(str(tmp_path / "x.png"))
    thumb = handler.thumbnail(str(tmp_path / "thumbs" / "t.jpg"), 220, 124)
    assert thumb and Path(thumb).read_bytes().endswith(b"220x124")
    handler.open(str(target))
    assert ps.active["path"] == str(target)
    assert handler.main_window() is None or sys.platform.startswith("win")


def test_without_a_panel_the_handler_says_how_to_connect(link):
    handler = PhotoshopHandler()
    assert handler.current_scene() is None and handler.version() == ""
    assert list(handler.iter_input_stamps()) == [] and handler.read_input_paths() == []
    with pytest.raises(PhotoshopUnavailable, match="Plugins > Tik Manager 5"):
        handler.save_as("/tmp/x.psd")
    photoshop_link.set_current(None)
    with pytest.raises(PhotoshopUnavailable):
        PhotoshopHandler().call("info")


def test_ingest_stamps_and_inventory(ps, tmp_path):
    handler = PhotoshopHandler()
    with pytest.raises(PhotoshopError, match="No document"):
        handler.ingest(str(tmp_path / "a.png"), "pv-1", 1)
    ps.new_document()
    texture = tmp_path / "pub" / "wood_v003.png"
    texture.parent.mkdir()
    texture.write_text("png")
    linked = handler.ingest(str(texture), "pv-wood", 3, "reference")
    embedded = handler.ingest(str(tmp_path / "logo.psd"), "pv-logo", 1, "import")
    handler.write_ingest_info(linked, {"role": "image", "mode": "reference", "ingestor": "image"})
    assert str(linked) == "wood_v003" and linked != embedded
    stamps = list(handler.iter_input_stamps())
    assert [(pv, n, str(layer)) for pv, n, layer in stamps] == [
        ("pv-wood", 3, "wood_v003"),
        ("pv-logo", 1, "logo"),
    ]
    assert handler.read_input_stamps() == ["pv-wood", "pv-logo"]
    assert handler.ingest_info(linked)["mode"] == "reference"
    assert handler.read_input_paths() == [os.path.normpath(str(texture))]
    handler.select_nodes([linked, embedded])
    assert ps.selected == [linked.id, embedded.id]
    newer = tmp_path / "pub" / "wood_v004.png"
    assert handler.replace_input(linked, str(newer))
    assert handler.read_input_paths() == [str(newer)]
    assert not handler.replace_input(embedded, str(newer))  # embedded: placed again
    handler.remove_input(embedded)
    assert [pv for pv, _n, _l in handler.iter_input_stamps()] == ["pv-wood"]
    ps.active["layers"] = [la for la in ps.active["layers"] if la["id"] != linked.id]
    assert list(handler.iter_input_stamps()) == []  # deleted by the artist
    with pytest.raises(ValueError, match="mode"):
        handler.ingest(str(texture), "pv", 1, "merge")


def test_stamps_and_relinks_fetch_the_xmp_and_layers_once(ps, tmp_path):
    """The XMP packet can be megabytes and listing layers costs a batchPlay per smart
    object: a write fetches the XMP once, the inventory once in all, and a relink of a
    layer the listing found does not list the layers again."""
    handler = PhotoshopHandler()
    ps.new_document()
    layers = []
    for name in ("a", "b", "c"):
        layer = handler.ingest(str(tmp_path / (name + ".png")), "pv-" + name, 1, "reference")
        handler.write_ingest_info(layer, {"mode": "reference", "role": name})
        layers.append(layer)
    embedded = handler.ingest(str(tmp_path / "logo.psd"), "pv-logo", 1, "import")
    del ps.calls[:]
    handler.write_input_stamp(layers[0], "pv-a", 2)
    assert ps.calls == ["xmp_get", "xmp_set"]
    del ps.calls[:]
    found = {str(node): node for _pv, _n, node in handler.iter_input_stamps()}
    infos = {name: handler.ingest_info(node) for name, node in found.items()}
    assert ps.calls.count("xmp_get") == 1
    assert infos == {
        "a": {"mode": "reference", "role": "a"},
        "b": {"mode": "reference", "role": "b"},
        "c": {"mode": "reference", "role": "c"},
        "logo": {},
    }
    # A write keeps the listed layer's stamp current; a bare layer still reads the XMP.
    handler.write_ingest_info(found["b"], {"mode": "import"})
    assert handler.ingest_info(found["b"]) == {"mode": "import"}
    assert handler.ingest_info(Layer(found["b"].id)) == {"mode": "import"}
    del ps.calls[:]
    newer = str(tmp_path / "a_v002.png")
    assert handler.replace_input(found["a"], newer)
    assert not handler.replace_input(found["logo"], newer)  # embedded: placed again
    assert ps.calls.count("layers") == 1  # only the embedded one is looked up
    assert handler.replace_input(Layer(found["c"].id), newer)  # known by its id alone
    assert not handler.replace_input(Layer(embedded.id), newer)
    assert handler.read_input_paths().count(os.path.normpath(newer)) == 2


def test_session_over_the_photoshop_handler(ps, project):
    ps.new_document()
    handler = PhotoshopHandler()
    session = Session(project["engine"], handler)
    result = session.new_work(project["category"].id, "matte", "from photoshop")
    assert result.ok, result.message
    assert result.work_version.body["file_format"] == ".psd"
    assert result.work_version.body["dcc_version"] == "26.1.0"
    assert Path(handler.current_scene()).name == "anim_Animation_matte_v001.psd"
    plate = Path(project["root"]) / "plate_v001.exr"
    plate.write_text("exr")
    handler.ingest(str(plate), "pub-plate", 1)
    up = session.increment_version("with plate")
    assert up.ok, up.message
    assert up.work_version.body["inputs"] == ["pub-plate"]
    published = session.publish("first")
    assert published.ok, (published.message, published.details)


# -- plugins -----------------------------------------------------------------------------------


@pytest.fixture
def registry():
    found = PluginRegistry()
    load_plugin_folders(found, builtin_folders("photoshop"), "photoshop")
    assert not found.errors, [e.message for e in found.errors]
    return found


def test_every_plugin_loads(registry):
    expected = {
        "validator": {"missing_links"},
        "extractor": {"source", "image"},
        "ingestor": {"source", "image"},
    }
    for kind, names in expected.items():
        assert {i.name for i in registry.plugins(kind, "photoshop")} >= names


def make(registry, kind, name, tmp_path, **fields):
    plugin = registry.get(kind, name, "photoshop").plugin()
    settings = plugin.default_settings()
    settings.update(fields.pop("settings", {}))
    fields.setdefault("name", "poster")
    fields.setdefault("dcc", PhotoshopHandler())
    context = PluginContext(**fields).with_settings(settings)
    out = tmp_path / "publish"
    out.mkdir(exist_ok=True)
    return plugin, context, out


def test_source_and_image_extracts(registry, ps, tmp_path):
    ps.new_document()
    plugin, context, out = make(registry, "extractor", "source", tmp_path, category="Concept")
    (element,) = plugin.extract(out, context)
    assert element.path == out / "poster.psd"
    PhotoshopHandler().save_as(str(tmp_path / "big.psb"))
    (element,) = plugin.extract(out, context)
    assert element.path == out / "poster.psb"
    assert ps.active["path"] == str(tmp_path / "big.psb")  # copies keep the name

    plugin, context, out = make(registry, "extractor", "image", tmp_path, category="Concept")
    (element,) = plugin.extract(out, context)
    assert element.path == out / "poster.png"
    settings = {"file_format": "jpg", "quality": 8, "embed_profile": False}
    plugin, context, out = make(
        registry, "extractor", "image", tmp_path, category="Concept", settings=settings
    )
    (element,) = plugin.extract(out, context)
    written = json.loads(element.path.read_text())
    assert written["as"]["extendedQuality"] == 8 and written["extra"]["embedProfiles"] is False

    ps.fail["save"] = "Photoshop is busy."
    with pytest.raises(PluginFailure, match="Image failed: Photoshop is busy."):
        plugin.extract(out, context)


def test_runner_publishes_every_extract(registry, ps, tmp_path):
    ps.new_document()
    PhotoshopHandler().save_as(str(tmp_path / "poster_v001.psd"))
    runner = PublishRunner(registry, "photoshop")
    outcomes = runner.extract(
        tmp_path / "v001", runner.context(category="Concept", name="poster", publish_version=1)
    )
    assert {o.plugin: o.state for o in outcomes} == {"source": "ok", "image": "ok"}


def test_missing_links(registry, ps, tmp_path):
    ps.new_document()
    plugin, context, _out = make(registry, "validator", "missing_links", tmp_path)
    assert plugin.run(context).passed
    here = tmp_path / "here.png"
    here.write_text("png")
    handler = PhotoshopHandler()
    handler.place(str(here), linked=True)
    gone = handler.place(str(tmp_path / "gone.png"), linked=True)
    handler.place(str(tmp_path / "embedded.png"), linked=False)
    result = plugin.run(context)
    assert result.message == "1 linked file is missing: gone.png"
    result.select()
    assert ps.selected == [gone.id]


def test_ingestors(registry, ps, tmp_path):
    ps.new_document()

    def ingest(name, path, mode):
        plugin = registry.get("ingestor", name, "photoshop").plugin()
        request = IngestRequest("pv-1", 2, name, Path(path), mode)
        return run_ingest(plugin, request, PluginContext(dcc=PhotoshopHandler()))

    ingest("image", tmp_path / "plate.exr", "reference")
    ingest("source", tmp_path / "logo.psd", "import")
    layers = PhotoshopHandler().layers()
    assert [(la.name, bool(la.link)) for la in layers[1:]] == [("plate", True), ("logo", False)]
    assert registry.get("ingestor", "image", "photoshop").plugin().modes == ("reference", "import")


# -- the host ------------------------------------------------------------------------------------


def test_panel_clicks_run_tm4s_actions(ps, link, monkeypatch, project):
    monkeypatch.setenv("TIK_PROJECT_ROOT", str(project["root"]))
    opened = []
    monkeypatch.setattr(host.ATTACH, "show_hub", lambda: opened.append(1))  # no real hub
    link.on_message = host.on_message
    ps.new_document()
    ps.send({"type": "action", "action": "publish", "notes": "first"})
    assert wait_for(lambda: any(m.get("type") == "done" for m in ps.received))
    done = [m for m in ps.received if m.get("type") == "done"][-1]
    assert done["action"] == "publish" and not done["ok"] and opened == []
    assert "not a Tik Manager work version" in " ".join(
        m.get("text", "") for m in ps.received if m.get("type") == "message"
    )

    session = Session(project["engine"], PhotoshopHandler())
    assert session.new_work(project["category"].id, "matte", "start").ok
    ps.received.clear()
    ps.send({"type": "action", "action": "increment_version", "notes": "v2"})
    assert wait_for(lambda: any(m.get("type") == "done" for m in ps.received))
    done = [m for m in ps.received if m.get("type") == "done"][-1]
    assert done["ok"], done
    assert Path(PhotoshopHandler().current_scene()).name.endswith("_v002.psd")

    ps.received.clear()
    ps.send({"type": "action", "action": "format_disk"})
    assert wait_for(lambda: ps.received)
    assert "does not know" in ps.received[0]["text"]

    notified = []
    monkeypatch.setattr(host.ATTACH, "notify", lambda: notified.append("notify"))
    monkeypatch.setattr(host.ATTACH, "scene_replaced", lambda: notified.append("replaced"))
    ps.send({"type": "event", "event": "changed"})  # a save: what the document holds stays
    assert wait_for(lambda: notified)
    assert notified == ["notify"]
    notified.clear()
    ps.send({"type": "event", "event": "changed", "replaced": True})  # TM5-175
    assert wait_for(lambda: len(notified) == 2)
    assert notified == ["replaced", "notify"]


def test_the_panels_send_to_review_opens_the_hubs_dialog(ps, link, monkeypatch, project, hubs):
    monkeypatch.setenv("TIK_PROJECT_ROOT", str(project["root"]))
    monkeypatch.setattr(host.ATTACH, "host", lambda: types.SimpleNamespace(runtime_dir="run"))
    link.on_message = host.on_message
    ps.new_document()
    session = Session(project["engine"], PhotoshopHandler())
    assert session.new_work(project["category"].id, "matte", "start").ok
    ps.send({"type": "action", "action": "send_to_review"})
    assert wait_for(lambda: any(m.get("type") == "done" for m in ps.received))
    assert hubs.dialogs() == ["review"]


def test_the_panel_has_a_button_for_every_action():
    page, script = (UXP / "index.html").read_text(), (UXP / "index.js").read_text()
    buttons = re.findall(r'<sp-button id="(\w+)"[^>]*>([^<]+)<', page)
    assert [label for _id, label in buttons] == [a.label for a in SHELF_ACTIONS]
    clicks = re.findall(
        r'getElementById\("(\w+)"\)\.addEventListener\("click", \(\) => run\("(\w+)"', script
    )
    assert clicks == [(a.key, a.action) for a in SHELF_ACTIONS]
    assert set(host.ACTIONS) == {a.action for a in SHELF_ACTIONS}


def test_host_main_serves_until_idle(tmp_path, monkeypatch):
    monkeypatch.setattr(host.ATTACH, "hub", None)
    monkeypatch.setattr(photoshop_link, "link_path", lambda: str(tmp_path / "ps" / "link.json"))
    assert host.main(idle_s=0.05, tick_s=0.01) == 0
    assert not (tmp_path / "ps" / "link.json").exists()
    assert (tmp_path / "ps" / "host.log").is_file()
    assert photoshop_link.current() is None

    other = PhotoshopLink().start(str(tmp_path / "ps" / "link.json"))
    try:
        assert host.already_running(str(tmp_path / "ps" / "link.json"))
        assert host.main(idle_s=10) == 0  # leaves the running one to serve
    finally:
        other.close()
    assert not host.already_running(str(tmp_path / "ps" / "link.json"))


# -- the panel and the installer ---------------------------------------------------------------


def test_the_panel_answers_every_call_the_handler_makes():
    source = (BRIDGE / "tik_bridge" / "handlers" / "photoshop.py").read_text()
    used = set(re.findall(r'call\(\s*"(\w+)"', source))
    script = (UXP / "index.js").read_text()
    answered = set(re.findall(r"^  async (\w+)\(", script, re.MULTILINE))
    assert used and used <= answered, used - answered
    manifest = json.loads((UXP / "manifest.json").read_text())
    assert manifest["manifestVersion"] == 5 and manifest["host"]["app"] == "PS"
    assert manifest["id"] == photoshop_setup.PLUGIN_ID
    assert manifest["requiredPermissions"]["network"]["domains"][0] == "ws://127.0.0.1"
    if shutil.which("node"):
        subprocess.run(["node", "--check", str(UXP / "index.js")], check=True)


@pytest.mark.parametrize("platform", ["win32", "darwin"])
def test_install_writes_the_panel_and_its_launcher(tmp_path, platform):
    folder = tmp_path / "Tik" / "photoshop"
    link_file = str(tmp_path / "run" / "photoshop" / "link.json")
    python = str(tmp_path / "python" / "python.exe")
    paths = photoshop_setup.install(
        str(folder), str(BRIDGE), "/engine", link_file=link_file, python=python, platform=platform
    )
    plugin, ccx, launcher = (Path(p) for p in paths)
    config = json.loads((plugin / "tik.json").read_text())
    assert config["link"] == link_file and config["launcher"] == str(launcher)
    with zipfile.ZipFile(ccx) as archive:
        assert {"manifest.json", "index.html", "index.js", "tik.json"} <= set(archive.namelist())
    if platform == "win32":
        text = launcher.read_text(encoding="utf-16")
        assert text.startswith("' Tik Manager 5") and ", 0, False" in text
        assert '""' + python + '""' in text
    else:
        script = launcher / "Contents" / "MacOS" / "tik_photoshop"
        assert os.access(script, os.X_OK) and "exec '" + python + "'" in script.read_text()
        assert "LSUIElement" in (launcher / "Contents" / "Info.plist").read_text()
    code = photoshop_setup.launcher_command(python, [str(BRIDGE), "/engine"])[2]
    ast.parse(code, feature_version=(3, 9))


def launcher_paths(code):
    """What a launcher's ``-c`` code puts on ``sys.path``."""
    tree = ast.parse(code, feature_version=(3, 9))
    assign = next(n for n in tree.body if isinstance(n, ast.Assign))
    return ast.literal_eval(assign.value)


def test_an_apostrophe_in_a_path_keeps_the_windows_launcher_valid(tmp_path):
    bridge = r"C:\Users\O'Brien\tik\bridge"
    (launcher,) = photoshop_setup.install(
        str(tmp_path), bridge, "/engine", python="pythonw.exe", platform="win32"
    )[2:]
    text = Path(launcher).read_text(encoding="utf-16")
    code = text.split('""-c"" ""', 1)[1].split('""', 1)[0]  # the VBS keeps no double quote
    assert launcher_paths(code) == ["C:/Users/O'Brien/tik/bridge", "/engine"]
    assert '"' not in photoshop_setup.launcher_command("python", [bridge])[2]


def test_a_non_ascii_path_keeps_the_windows_launcher_valid(tmp_path):
    # Windows Script Host reads a .vbs as ANSI or UTF-16, never UTF-8.
    python = "C:/Users/J\u00fcrgen/AppData/Local/Programs/Python/Python311/pythonw.exe"
    bridge = "C:/Users/Jos\u00e9/tik/bridge"
    (launcher,) = photoshop_setup.install(
        str(tmp_path), bridge, "/engine", python=python, platform="win32"
    )[2:]
    raw = Path(launcher).read_bytes()
    assert raw.startswith(b"\xff\xfe")
    text = raw.decode("utf-16")
    assert '""' + python + '""' in text and "\r\r\n" not in text
    code = text.split('""-c"" ""', 1)[1].split('""', 1)[0]
    assert launcher_paths(code) == [bridge, "/engine"]


def test_launcher_command_starts_the_host(tmp_path):
    command = photoshop_setup.launcher_command(sys.executable, [str(BRIDGE)])
    code = command[2].replace("sys.exit(host.main())", "print(host.ACTIONS)")
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
    assert "publish" in done.stdout


def test_register_uses_adobes_installer_when_it_is_there(tmp_path):
    ccx = str(tmp_path / "tik_manager5.ccx")
    assert "Double-click" in photoshop_setup.register(ccx, upia=None, runner=None) or (
        photoshop_setup.find_upia() is not None
    )
    seen = []
    note = photoshop_setup.register(ccx, upia="upia", runner=lambda a: seen.append(a) or (0, ""))
    assert note == "Panel added: Plugins > Tik Manager 5 in Photoshop."
    assert seen[0][0] == "upia" and seen[0][1].endswith("install") and seen[0][2] == ccx
    note = photoshop_setup.register(ccx, upia="upia", runner=lambda a: (1, "boom\nsigned?"))
    assert "could not add the panel (signed?)" in note


def test_a_hung_or_missing_adobe_installer_is_a_note_not_a_crash(tmp_path):
    ccx = str(tmp_path / "tik_manager5.ccx")

    def hangs(args):
        raise subprocess.TimeoutExpired(args, 300)

    def gone(args):
        raise FileNotFoundError(2, "No such file", args[0])

    for runner in (hangs, gone):
        note = photoshop_setup.register(ccx, upia="upia", runner=runner)
        assert "could not add the panel" in note and "double-click" in note
        assert photoshop_setup.unregister(upia="upia", runner=runner) == (
            "Remove the panel in Creative Cloud."
        )


def photoshop_host(tmp_path):
    pf = tmp_path / "C" / "Program Files"
    for year in ("2025", "2022"):
        folder = pf / "Adobe" / f"Adobe Photoshop {year}"
        folder.mkdir(parents=True)
        (folder / "Photoshop.exe").write_text("")
    home = tmp_path / "Users" / "artist"
    return Host(
        system="windows",
        home=home,
        env={"LOCALAPPDATA": str(home / "AppData" / "Local")},
        program_files=(pf,),
        registry=lambda dcc: [],
    )


def test_detect_and_install_photoshop(tmp_path, monkeypatch):
    monkeypatch.setitem(PHOTOSHOP_REGISTER, "enabled", False)
    host_ = photoshop_host(tmp_path)
    found = detect(host_, ["photoshop"])
    assert [(i.version, i.python, i.supported) for i in found] == [
        ("2025", None, True),
        ("2022", None, False),
    ]
    assert found[0].label == "Photoshop 2025"
    actions = install(host_, ["photoshop"], found, BRIDGE, "")
    assert [(a.label, a.status) for a in actions] == [("Photoshop", "installed")]
    folder = Path(host_.env["LOCALAPPDATA"]) / "Tik" / "photoshop"
    assert Path(actions[0].paths[0]) == folder / "plugin"
    assert all(is_installed(host_, i) for i in found)
    removed = uninstall(host_, ["photoshop"], found, BRIDGE)
    assert [a.status for a in removed] == ["removed"]
    assert not is_installed(host_, found[0])
    assert detect(Host(system="linux", home=tmp_path), ["photoshop"]) == []


def test_tik_dcc_list_shows_photoshop(tmp_path, capsys):
    from argparse import Namespace

    from tik_manager5.commands.dcc import run_list

    run_list(Namespace(json=False), host=photoshop_host(tmp_path))
    out = capsys.readouterr().out
    assert re.search(r"Photoshop 2025\s+none \(panel\)\s+yes", out)
    assert "no, needs 2023+" in out


def test_hub_knows_photoshop_documents():
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "hub"))
    try:
        from tik_manager5_hub import dccs
    finally:
        sys.path.pop(0)
    assert dccs.dcc_for_file("C:/art/poster.psd") == "photoshop"
    assert dccs.dcc_for_file("C:/art/poster.psb") == "photoshop"
    path = r"C:\Program Files\Adobe\Adobe Photoshop 2025\Photoshop.exe"
    assert dccs.version_in_path(path) == "2025"


def test_layer_nodes_compare_by_id():
    assert Layer(3, "a") == Layer(3, "b") and len({Layer(3), Layer(3)}) == 1
    assert str(Layer(4)) == "layer 4" and repr(Layer(4, "x")) == "<Layer 4 'x'>"
    assert socket  # the link runs on plain sockets


# -- the panel's own JavaScript, in Node ------------------------------------------------------


class Panel:
    """``index.js`` running in Node (``uxp_harness.js``) against a pretend Photoshop."""

    def __init__(self, link, tmp_path):
        plugin = tmp_path / "plugin"
        shutil.copytree(UXP, plugin)
        config = {"link": link.path, "launcher": str(tmp_path / "launch.vbs"), "log": "host.log"}
        (plugin / "tik.json").write_text(json.dumps(config))
        self.log = tmp_path / "panel.log"
        self.log.write_text("")
        harness = Path(__file__).with_name("uxp_harness.js")
        self.proc = subprocess.Popen(
            ["node", str(harness), str(plugin), str(self.log)], stdin=subprocess.PIPE, text=True
        )

    def entries(self):
        return [json.loads(line) for line in self.log.read_text().splitlines() if line]

    def do(self, line):
        self.proc.stdin.write(line + "\n")
        self.proc.stdin.flush()
        assert wait_for(lambda: {"done": line} in self.entries()), line

    def played(self, kind):
        return [
            e["batchPlay"] for e in self.entries() if e.get("batchPlay", {}).get("_obj") == kind
        ]

    def close(self):
        self.proc.terminate()
        self.proc.wait(5)


@pytest.mark.skipif(shutil.which("node") is None, reason="needs Node for the panel script")
def test_the_panels_javascript_over_the_real_link(link, tmp_path):
    panel = Panel(link, tmp_path)
    try:
        assert link.wait_connected(10), panel.entries()
        assert wait_for(lambda: link.hello.get("plugin") == "5.0.0")
        handler = PhotoshopHandler()
        assert handler.document() is None and handler.version() == "26.1.0"
        panel.do("doc poster")
        assert handler.get_resolution() == (400, 200) and handler.is_modified()

        work = tmp_path / "work" / "poster_v001.psd"
        handler.save_as(str(work))
        (save,) = panel.played("save")
        assert save["as"]["_obj"] == "photoshop35Format" and save["copy"] is False
        assert save["in"] == {"_path": "token:" + str(work), "_kind": "local"}
        assert save["_options"] == {"dialogOptions": "dontDisplay"}
        assert handler.current_scene() == str(work) and not handler.is_modified()
        image = tmp_path / "pub" / "poster.jpg"
        handler.save_image(str(image), "jpg", quality=9)
        jpg = panel.played("save")[-1]
        assert jpg["as"]["extendedQuality"] == 9 and jpg["copy"] is True
        assert jpg["embedProfiles"] is True and handler.current_scene() == str(work)

        handler.thumbnail(str(tmp_path / "thumb.jpg"), 100, 100)
        entries = panel.entries()
        assert {"resizeImage": [100, 50], "bits": 8} in entries  # 8-bit, fitted
        assert {"resizeCanvas": [100, 100]} in entries
        assert {"closed": "tik_thumbnail"} in entries and (tmp_path / "thumb.jpg").is_file()

        panel.do("group")
        plate = tmp_path / "plate.exr"
        plate.write_text("exr")
        linked = handler.ingest(str(plate), "pv-plate", 4, "reference")
        logo = handler.ingest(str(work), "pv-logo", 1, "import")
        names = [layer.name for layer in handler.layers()]
        assert names == ["Background", "props", "chair", "plate", "poster_v001"]
        assert handler.read_input_paths() == [str(plate)]
        assert [pv for pv, _n, _l in handler.iter_input_stamps()] == ["pv-plate", "pv-logo"]
        newer = tmp_path / "plate_v005.exr"
        newer.write_text("exr")
        assert handler.replace_input(linked, str(newer))
        assert handler.read_input_paths() == [str(newer)]
        handler.select_nodes([linked, logo])
        selects = panel.played("select")[-2:]
        assert "selectionModifier" not in selects[0] and "selectionModifier" in selects[1]
        handler.remove_input(logo)
        assert [layer.name for layer in handler.layers()][-1] == "plate"
        with pytest.raises(PhotoshopError, match="does not know explode"):
            link.call("explode")
        with pytest.raises(PhotoshopError, match="cannot find"):
            handler.open(str(tmp_path / "missing.psd"))

        got = []
        link.on_message = got.append
        panel.do("click publish")  # the hub's Publish window asks for the notes
        assert wait_for(lambda: got)
        assert got[-1] == {"type": "action", "action": "publish"}
        panel.do("click hub")
        assert wait_for(lambda: got[-1].get("action") == "open_hub")
        link.send({"type": "done", "action": "publish", "ok": True, "message": "Published v001"})
        assert wait_for(lambda: {"status": "Published v001"} in panel.entries())

        panel.do("event select")  # the first document the panel sees
        assert wait_for(lambda: got)
        time.sleep(0.6)
        got.clear()
        panel.do("event select")  # the same document: a layer was selected, no change
        panel.do("event save")
        assert wait_for(lambda: got)
        time.sleep(0.6)
        assert got == [{"type": "event", "event": "changed"}]

        # Another document is the open one: the held ingests are dropped (TM5-175).
        got.clear()
        panel.do("doc other.psd")
        panel.do("event select")
        assert wait_for(lambda: got)
        assert got == [{"type": "event", "event": "changed", "replaced": True}]
        # A new layer in the same document keeps the held ingests.
        got.clear()
        panel.do("event make")
        assert wait_for(lambda: got)
        time.sleep(0.6)
        assert got == [{"type": "event", "event": "changed"}]
        # A new document drops them, and a select in it afterwards does not again.
        got.clear()
        panel.do("doc new.psd")
        panel.do("event make")
        assert wait_for(lambda: got)
        time.sleep(0.6)
        assert got == [{"type": "event", "event": "changed", "replaced": True}]
        got.clear()
        panel.do("event select")
        panel.do("event save")
        assert wait_for(lambda: got)
        time.sleep(0.6)
        assert got == [{"type": "event", "event": "changed"}]
    finally:
        panel.close()


@pytest.mark.skipif(shutil.which("node") is None, reason="needs Node for the panel script")
def test_the_panel_starts_the_host_when_it_is_not_running(tmp_path):
    link = PhotoshopLink()  # never started: no link file
    link.path = str(tmp_path / "run" / "link.json")
    panel = Panel(link, tmp_path)
    try:
        assert wait_for(lambda: {"loaded": True} in panel.entries())
        panel.do("click hub")
        launcher = str(tmp_path / "launch.vbs")
        assert wait_for(lambda: {"openPath": launcher} in panel.entries())
        assert {"status": "Starting Tik Manager..."} in panel.entries()
    finally:
        panel.close()
