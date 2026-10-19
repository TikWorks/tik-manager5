"""ZBrush (TM5-98): the handler, tool and mesh ingest with stamps beside the project, the
plugins, the ZPlugin menu, the installer and the hub's start of ZBrush, against a pretend
``zbrush.commands`` (``fake_zbrush``)."""

from __future__ import annotations

import ast
import json
import os
import sys
import types
from pathlib import Path
from types import SimpleNamespace

import pytest

from tik_bridge import zbrush_setup
from tik_bridge.handlers import handler_for
from tik_bridge.handlers import zbrush as zbrush_handler
from tik_bridge.handlers.zbrush import ZBrushHandler, mark_dirty, stamps_path
from tik_bridge.plugins import builtin_folders
from tik_bridge.session import Session
from tik_bridge.zbrush_setup import launch, menu
from tik_manager5.integrations import Host, detect
from tik_manager5.integrations.install import install, is_installed, uninstall, zbrush_dir
from tik_manager5.plugins import (
    IngestRequest,
    PluginContext,
    PluginFailure,
    PluginRegistry,
    PublishRunner,
    load_plugin_folders,
    run_ingest,
)

from . import fake_zbrush

BRIDGE = Path(__file__).resolve().parents[2] / "bridge"


@pytest.fixture
def zb(monkeypatch):
    monkeypatch.setattr(zbrush_handler, "_STATE", {"scene": None, "stamps": [], "clean": False})
    monkeypatch.delenv("TIK_PROJECT_ROOT", raising=False)
    monkeypatch.setitem(menu._INSTALLED, "done", False)
    return fake_zbrush.install(monkeypatch)


@pytest.fixture
def registry(zb):
    found = PluginRegistry()
    load_plugin_folders(found, builtin_folders("zbrush"), "zbrush")
    assert not found.errors, [e.message for e in found.errors]
    return found


def test_handler_basics(zb, tmp_path, monkeypatch):
    handler = handler_for("zbrush")
    assert isinstance(handler, ZBrushHandler)
    monkeypatch.setattr(sys, "executable", r"C:\Program Files\Maxon ZBrush 2025\ZBrush.exe")
    assert handler.version() == "2025"
    assert handler.current_scene() is None and not handler.is_modified()
    target = tmp_path / "work" / "head_v001.zpr"
    handler.save_as(str(target))
    assert zb.pressed[-1] == ("File:Save As", target.as_posix())
    assert handler.current_scene() == str(target) and not handler.is_modified()  # just saved
    mark_dirty()  # the artist has ZBrush again: ZBrush can't say what changed
    assert handler.is_modified()
    tool = tmp_path / "head_v002.ztl"
    handler.save_as(str(tool))
    assert zb.pressed[-1][0] == "Tool:Save As"
    with monkeypatch.context() as patch:
        patch.setattr(zb, "_write", lambda path, kind: None)  # the artist cancelled
        with pytest.raises(RuntimeError, match="did not write"):
            handler.save_as(str(tmp_path / "x.zpr"))
    handler.open(str(target))
    assert zb.pressed[-1][0] == "File:Open" and handler.current_scene() == str(target)
    handler.open(str(tool))
    assert zb.pressed[-1][0] == "Tool:Load Tool"
    assert handler.capabilities() == {"ingest"}


def test_ingest_keeps_stamps_beside_the_project(zb, tmp_path):
    handler = ZBrushHandler()
    head = tmp_path / "head_v003.ztl"
    head.write_text("ztl")
    assert handler.ingest(str(head), "pv-head", 3) == "head_v003"
    zb.current = "head_v003"
    body = tmp_path / "body.obj"
    body.write_text("obj")
    handler.ingest(str(body), "pv-body", 1)
    assert ("Tool:PolyMesh3D", None) in zb.pressed  # a tool of its own, not over head_v003
    handler.write_ingest_info("body", {"mode": "import", "role": "model"})
    assert [(pv, n, node) for pv, n, node in handler.iter_input_stamps()] == [
        ("pv-head", 3, "head_v003"),
        ("pv-body", 1, "body"),
    ]
    assert handler.ingest_info("body")["role"] == "model" and handler.ingest_info("x") == {}
    assert handler.read_input_paths() == [str(head), str(body)]
    with pytest.raises(ValueError, match="only imports"):
        handler.ingest(str(body), "pv", 1, "reference")
    with pytest.raises(ValueError, match="cannot ingest .abc"):
        handler.ingest(str(tmp_path / "a.abc"), "pv", 1)

    scene = tmp_path / "sculpt_v001.zpr"
    handler.save_as(str(scene))
    saved = json.loads(Path(stamps_path(str(scene))).read_text())
    assert [s["id"] for s in saved if s.get("id")] == ["pv-head", "pv-body"]
    handler.remove_input("body")
    handler.open(str(scene))  # the stamps come back from beside the project
    assert [pv for pv, _n, _t in handler.iter_input_stamps()] == ["pv-head", "pv-body"]
    handler.remove_input("body")
    handler.remove_input("head_v003")
    handler.save_as(str(scene))
    assert not os.path.exists(stamps_path(str(scene)))
    Path(stamps_path(str(scene))).write_text("not json")
    handler.open(str(scene))
    assert list(handler.iter_input_stamps()) == []


def test_session_over_the_zbrush_handler(zb, project):
    handler = ZBrushHandler()
    session = Session(project["engine"], handler)
    result = session.new_work(project["category"].id, "head", "from zbrush")
    assert result.ok, result.message
    assert result.work_version.body["file_format"] == ".zpr"
    obj = Path(project["root"]) / "body.obj"
    obj.write_text("obj")
    handler.ingest(str(obj), "pub-body", 1)
    up = session.increment_version("with body")
    assert up.ok, up.message
    assert up.work_version.body["inputs"] == ["pub-body"]
    assert session.inventory()[0]["nodes"] == ["body"]
    published = session.publish("first")
    assert published.ok, (published.message, published.details)


# -- plugins ---------------------------------------------------------------------------------


def test_every_plugin_loads(registry):
    assert {i.name for i in registry.plugins("extractor", "zbrush")} >= {
        "source",
        "tool",
        "obj",
        "alembic",
        "fbx",
    }
    assert {i.name for i in registry.plugins("ingestor", "zbrush")} >= {"tool", "mesh"}


def test_without_zbrush_nothing_loads(monkeypatch):
    monkeypatch.setitem(sys.modules, "zbrush", None)
    monkeypatch.setitem(sys.modules, "zbrush.commands", None)
    assert builtin_folders("zbrush") == []


def make(registry, kind, plugin_name, tmp_path):
    found = registry.get(kind, plugin_name, "zbrush").plugin()
    context = PluginContext(name="head", dcc=ZBrushHandler()).with_settings(
        found.default_settings()
    )
    out = tmp_path / "publish"
    out.mkdir(parents=True, exist_ok=True)
    return found, context, out


def test_extracts(registry, zb, tmp_path):
    extractor, context, out = make(registry, "extractor", "source", tmp_path)
    with pytest.raises(PluginFailure, match="not been saved"):
        extractor.extract(out, context)
    ZBrushHandler().save_as(str(tmp_path / "head_v001.zpr"))
    (element,) = extractor.extract(out, context)
    assert element.path == out / "head.zpr" and element.path.is_file()
    ZBrushHandler().save_as(str(tmp_path / "head_v002.ztl"))
    (element,) = extractor.extract(out, context)
    assert element.path.name == "head.ztl"
    for name, file_name in (
        ("tool", "head.ztl"),
        ("obj", "head.obj"),
        ("alembic", "head.abc"),
        ("fbx", "head.fbx"),
    ):
        extractor, context, out = make(registry, "extractor", name, tmp_path)
        (element,) = extractor.extract(out, context)
        assert element.path.name == file_name and element.path.is_file()
    extractor, context, out = make(registry, "extractor", "obj", tmp_path / "x")
    out.rmdir()
    with pytest.raises(PluginFailure, match="OBJ failed: ZBrush did not write head.obj"):
        extractor.extract(out, context)


def test_runner_publishes_every_extract(registry, zb, tmp_path):
    ZBrushHandler().save_as(str(tmp_path / "head_v001.zpr"))
    runner = PublishRunner(registry, "zbrush")
    outcomes = runner.extract(
        tmp_path / "v001", runner.context(category="Model", name="head", publish_version=1)
    )
    states = {o.plugin: o.state for o in outcomes}
    assert states == dict.fromkeys(("source", "tool", "obj", "alembic", "fbx"), "ok")


def test_ingestors(registry, zb, tmp_path):
    for name, file_name, role in (("tool", "head.ztl", "tool"), ("mesh", "body.fbx", "fbx")):
        (tmp_path / file_name).write_text("x")
        found = registry.get("ingestor", name, "zbrush").plugin()
        request = IngestRequest("pv-" + name, 2, role, tmp_path / file_name, "import")
        run_ingest(found, request, PluginContext(dcc=ZBrushHandler()))
        zb.current = "PolyMesh3D"
    assert [pv for pv, _n, _t in ZBrushHandler().iter_input_stamps()] == ["pv-tool", "pv-mesh"]


# -- the menu, the installer and the hub ---------------------------------------------------------


def test_menu_and_prompts(zb, monkeypatch):
    menu.install()
    menu.install()  # run from two plugin folders: still one subpalette
    assert zb.palettes == ["ZPlugin:Tik Manager"]
    assert [path for path, _cb in zb.buttons] == [
        "ZPlugin:Tik Manager:Tik Manager",
        "ZPlugin:Tik Manager:New Version",
        "ZPlugin:Tik Manager:Publish Scene",
        "ZPlugin:Tik Manager:Hub Sync",
    ]
    # The hub wakes ZBrush with Hub Sync's hotkey (ZBrush runs no Python while idle).
    assert zb.hotkeys == {"ZPlugin:Tik Manager:Hub Sync": launch.WAKE_HOTKEY}
    ran = []
    monkeypatch.setattr(launch.ATTACH, "run_action", lambda action, notes=None: ran.append(action))
    zb.buttons[2][1]()
    monkeypatch.setattr(launch.ATTACH, "run_action", lambda *a: 1 / 0)
    zb.buttons[1][1]()  # the error is printed, ZBrush goes on
    assert ran == ["publish"]
    zb.answers.append("detail")
    assert launch._ask_notes("New Version", "Save") == "detail"
    assert launch._ask_notes("New Version", "Save") is None
    launch._tell("no")
    launch._flash("saved")
    assert zb.messages == ["no"] and zb.notes == ["Tik Manager: saved"]
    assert launch.call_in_main(lambda: 3) == 3


def test_new_version_from_the_menu(zb, project, monkeypatch, hubs):
    session = Session(project["engine"], ZBrushHandler())
    assert session.new_work(project["category"].id, "head", "start").ok
    monkeypatch.setattr(launch.ATTACH, "ask_notes", lambda title, button: "more")
    monkeypatch.setattr(launch.ATTACH, "flash", lambda message: None)
    assert launch.menu_action("new_version").ok  # the hub's Increment Version dialog
    assert hubs.dialogs() == ["increment"]
    no_hub = SimpleNamespace(ok=False, message="no hub")
    monkeypatch.setattr(launch.ATTACH, "show_dialog", lambda action: no_hub)
    result = launch.menu_action("new_version")  # no hub: the notes prompt still saves
    assert result.ok and ZBrushHandler().current_scene().endswith("_v002.zpr")


def test_install_writes_the_startup_script(tmp_path):
    (path,) = zbrush_setup.install(str(tmp_path), str(BRIDGE), "/engine")
    text = Path(path).read_text()
    ast.parse(text, feature_version=(3, 9))
    assert "_tik_menu.install()" in text
    assert zbrush_setup.uninstall(str(tmp_path)) == [path]
    Path(path).write_text("# mine\n")
    assert zbrush_setup.uninstall(str(tmp_path)) == []


def _zbrush_host(tmp_path, *folders):
    program_files = tmp_path / "Program Files"
    for folder in folders:
        (program_files / folder).mkdir(parents=True)
        (program_files / folder / "ZBrush.exe").write_text("")
    home = tmp_path / "home"
    env = {"LOCALAPPDATA": str(home / "AppData" / "Local")}
    env["APPDATA"] = str(home / "AppData" / "Roaming")
    host = Host(
        system="windows",
        home=home,
        env=env,
        program_files=(program_files,),
        registry=lambda dcc: [],
    )
    return host, Path(env["LOCALAPPDATA"]), Path(env["APPDATA"]) / "Maxon"


def test_detect_and_install_zbrush(tmp_path):
    host, local, maxon = _zbrush_host(tmp_path, "Maxon ZBrush 2026", "Pixologic/ZBrush 2022")
    found = detect(host, ["zbrush"])
    assert [(i.version, i.python, i.supported) for i in found] == [
        ("2026", "3.11", True),
        ("2022", None, False),  # ZBrush has Python from 2026
    ]
    # ZBrush keeps its own asset folder on ZBRUSH_PLUGIN_PATH: Tik Manager loads there
    # without the hub. 2025's has no Python to run it.
    assets = maxon / "Maxon ZBrush 2026_91EA3DFD"
    old_assets = maxon / "Maxon ZBrush 2025_1A2B3C4D"
    assets.mkdir(parents=True)
    old_assets.mkdir()
    (assets / "tik_manager5.py").write_text(zbrush_setup.startup_text(str(BRIDGE)))
    actions = install(host, ["zbrush"], found, BRIDGE, "")
    assert [(a.label, a.status) for a in actions] == [
        ("ZBrush", "installed"),
        ("ZBrush 2026", "installed"),
    ]
    assert (local / "Tik" / "zbrush" / "tik_manager5.py").is_file()
    # ZBrush runs its asset folder's ZStartup/ZPlugs64, not the asset folder itself; an
    # earlier install's copy there is taken out.
    assert (assets / "ZStartup" / "ZPlugs64" / "tik_manager5.py").is_file()
    assert not (assets / "tik_manager5.py").exists()
    assert not (old_assets / "tik_manager5.py").exists()
    assert zbrush_dir(host) == local / "Tik" / "zbrush"
    assert is_installed(host, found[0]) and not is_installed(host, found[1])
    removed = uninstall(host, ["zbrush"], found, BRIDGE)
    assert [a.status for a in removed] == ["removed", "removed"]
    assert not is_installed(host, found[0])


def test_zbrush_without_python_is_skipped(tmp_path):
    """ZBrush 2025 has no Python: saying "installed" would leave the artist looking for a
    menu that can never appear."""
    host, local, _maxon = _zbrush_host(tmp_path, "Maxon ZBrush 2025")
    found = detect(host, ["zbrush"])
    assert [(i.version, i.supported) for i in found] == [("2025", False)]
    (action,) = install(host, ["zbrush"], found, BRIDGE, "")
    assert action.status == "skipped"
    assert action.note == "ZBrush 2025 has no Python: Tik Manager needs ZBrush 2026 or newer"
    assert not (local / "Tik" / "zbrush").exists()


def test_hub_starts_zbrush_with_the_plugin_folder(monkeypatch, tmp_path):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "hub"))
    try:
        from tik_manager5_hub import dccs
    finally:
        sys.path.pop(0)
    assert dccs.dcc_for_file("/art/head_v001.zpr") == "zbrush"
    assert dccs.dcc_for_file("/art/head_v001.ztl") == "zbrush"
    monkeypatch.setenv("HOME", str(tmp_path))
    env = dccs.launch_env("/proj", base={"ZBRUSH_PLUGIN_PATH": "/studio"}, dcc="zbrush")
    folders = env["ZBRUSH_PLUGIN_PATH"].split(os.pathsep)
    # Windows keeps it under %LOCALAPPDATA%\Tik; its paths ignore case.
    plugin_folder = os.path.normcase(folders[0])
    assert plugin_folder.endswith(os.path.normcase(os.path.join("tik", "zbrush")))
    assert folders[1] == "/studio"
    again = dccs.launch_env("/proj", base=env, dcc="zbrush")
    assert again["ZBRUSH_PLUGIN_PATH"] == env["ZBRUSH_PLUGIN_PATH"]
    assert "ZBRUSH_PLUGIN_PATH" not in dccs.launch_env("/proj", base={}, dcc="maya")
    # The hub's Launch goes through launch_dcc: ZBrush must get the folder there too.
    monkeypatch.setenv("ZBRUSH_PLUGIN_PATH", "/studio")
    started = []
    for dcc in ("zbrush", "maya"):
        exe = dccs.DccExecutable(dcc, "/apps/" + dcc, "test")
        dccs.launch_dcc(exe, str(tmp_path), popen=lambda args, **kw: started.append(kw["env"]))
    zbrush_env, maya_env = started
    assert zbrush_env["ZBRUSH_PLUGIN_PATH"].split(os.pathsep)[1:] == ["/studio"]
    # normcase turns "/studio" into "\studio" on Windows: only the plugin folder goes through it
    assert os.path.normcase(zbrush_env["ZBRUSH_PLUGIN_PATH"].split(os.pathsep)[0]).endswith(
        os.path.normcase(os.path.join("tik", "zbrush"))
    )
    assert maya_env["ZBRUSH_PLUGIN_PATH"] == "/studio"


def test_hub_sync_serves_until_the_requests_stop(zb, monkeypatch, tmp_path):
    """Hub Sync keeps ZBrush's Python running while the hub's requests are answered, and
    returns once none has run for a moment."""
    launch.serve_hub()  # no sidecar yet: nothing to serve
    busy = iter([True, True, False])

    class Host:
        running = True
        runtime_dir = str(tmp_path)

        def busy(self):
            return next(busy, False)

    monkeypatch.setattr(launch.ATTACH, "started", Host())
    clock = {"now": 0.0}
    monkeypatch.setattr(launch.time, "monotonic", lambda: clock["now"])
    monkeypatch.setattr(launch.time, "sleep", lambda s: clock.__setitem__("now", clock["now"] + s))
    zbrush_handler._STATE.update(scene="head_v001.zpr", clean=True)  # the hub just saved
    launch.serve_hub(quiet=0.1, step=0.02)
    # two busy steps, then 0.1 s of quiet; the artist has ZBrush again
    assert 0.13 < clock["now"] < 0.15
    assert ZBrushHandler().is_modified()
    clock["now"] = 0.0
    zbrush_handler._STATE["clean"] = True
    busy = iter(lambda: True, None)  # a long or stuck request: never more than ``most``
    launch.serve_hub(quiet=0.1, step=0.25)
    assert clock["now"] == launch.MOST_SECONDS
    assert not ZBrushHandler().is_modified()  # still mid-request: the next press goes on
    assert "capped" in (tmp_path / launch.SERVE_LOG).read_text()
    clock["now"] = 0.0
    busy = iter([])  # a press left over from an answered request
    launch.serve_hub(step=0.02)
    assert clock["now"] < 0.13


def test_hub_sync_never_runs_inside_itself(zb, monkeypatch):
    slept = []

    class Host:
        running = True

        def busy(self):
            return False

    monkeypatch.setattr(launch.ATTACH, "started", Host())
    monkeypatch.setitem(launch._SERVING, "now", True)
    monkeypatch.setattr(launch.time, "sleep", slept.append)
    launch.serve_hub()
    assert slept == []


def test_hub_wakes_zbrush_for_every_request_but_the_held_polls(monkeypatch, tmp_path):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "hub"))
    try:
        from tik_manager5_hub import api as hub_api
    finally:
        sys.path.pop(0)
    from tik_manager5.sidecar import client as sidecar_client
    from tik_manager5.sidecar import discovery, wake

    info = {"pid": 4242, "port": 1, "token": "t", "dcc": "zbrush", "wake_hotkey": "ALT+k"}
    monkeypatch.setattr(discovery, "read_discovery", lambda path=None: info)
    monkeypatch.setattr(sidecar_client, "read_discovery", lambda path=None: info)
    calls, posted = [], []
    monkeypatch.setattr(
        sidecar_client.SidecarClient, "call", lambda self, m, p=None: calls.append(m) or {}
    )
    monkeypatch.setattr(wake, "post_hotkey", lambda pid, hotkey: posted.append((pid, hotkey)))
    api = hub_api.connect_dcc(str(tmp_path))  # hello: woken
    api.raw("dcc.wait", since=0, timeout_ms=10)  # held until ZBrush is next awake
    api.raw("events.poll", handle="h", after={}, wait_ms=10)  # live updates: the same
    assert calls == ["engine.hello", "dcc.wait", "events.poll"]
    assert posted and set(posted) == {(4242, "ALT+k")}
    count = len(posted)
    api.raw("dcc.state")
    assert len(posted) > count


def test_wake_messages_are_a_real_key_press():
    from tik_manager5.sidecar import wake

    assert wake.parse_hotkey("alt+K") == ("ALT", "k")
    for bad in ("k", "SHIFT+k", "ALT+F12", "ALT+"):
        with pytest.raises(ValueError):
            wake.parse_hotkey(bad)
    messages = [m for m, _w, _l in wake._messages("ALT+k")]
    assert messages == [0x0104, 0x0104, 0x0106, 0x0105, 0x0101]
    # ZBrush takes a hotkey only while it believes it is active: activation goes first
    posted = [m for m, _w, _l in wake.wake_messages("ALT+k")]
    assert posted == [0x001C, 0x0086, 0x0006, 0x0007] + messages
    if sys.platform != "win32":
        assert wake.post_hotkey(1, "ALT+k") is False


def test_tik_manager_opens_a_new_hub_when_the_attached_one_has_closed(zb, monkeypatch):
    """ZBrush ran no Python while a hub closed, so its long poll still looks attached: the
    button opens a new hub unless the attached one answers the raise."""
    from tik_bridge import hub_attach

    class Host:
        runtime_dir = "rt"
        heard_it = False

        def hub_attached(self):
            return True

        def request_raise(self):
            return 7

        def heard(self, seq):
            return self.heard_it

        def forget_hubs(self):
            forgot.append(True)

    host = Host()
    launched, forgot = [], []
    monkeypatch.setattr(launch.ATTACH, "started", host)
    monkeypatch.setattr(launch.ATTACH, "hub", None)
    monkeypatch.setattr(launch.ATTACH, "project_root", lambda: None)
    monkeypatch.setattr(
        hub_attach._session,
        "launch_hub",
        lambda *a, **k: launched.append(k) or types.SimpleNamespace(ok=True, message=""),
    )
    clock = {"now": 0.0}
    monkeypatch.setattr(launch.time, "monotonic", lambda: clock["now"])
    monkeypatch.setattr(launch.time, "sleep", lambda s: clock.__setitem__("now", clock["now"] + s))
    launch.ATTACH.show_hub()
    assert len(launched) == 1 and clock["now"] >= launch.CONFIRM_SECONDS
    assert forgot  # so the new hub does not take the gone one's wait for a live hub
    # the hub process this button started is still exiting: still a new hub
    monkeypatch.setattr(launch.ATTACH, "hub", types.SimpleNamespace(poll=lambda: None))
    launch.ATTACH.show_hub()
    assert len(launched) == 2
    host.heard_it = True  # a live hub waits again: it only comes forward
    launch.ATTACH.show_hub()
    assert len(launched) == 2


def test_the_hub_is_owned_by_zbrushs_window(zb, monkeypatch):
    """ZBrush has no Qt: its Win32 main window owns the hub and the hub's dialogs."""
    from tik_bridge import hub_attach, native_window
    from tik_bridge.handlers import zbrush as zbrush_module

    hints = []
    monkeypatch.setattr(
        zbrush_module,
        "process_main_window",
        lambda hint: hints.append(hint) or native_window.NativeWindow(4242),
    )
    # hub_attach.sys and native_window.sys are the one sys module: the real platform is back
    # before the host starts, or the engine takes the other OS's paths (``pwd`` on Windows)
    with monkeypatch.context() as patch:
        patch.setattr(hub_attach.sys, "platform", "win32")
        assert hub_attach.main_window_handle(ZBrushHandler()) == 4242 and hints == ["zbrush"]
        patch.setattr(native_window.sys, "platform", "linux")
        assert native_window.process_main_window("zbrush") is None
    # ZBrush's window may not be shown when its startup script starts the host: it is
    # looked for on each hub connection.
    from tik_bridge.dcc_host import DccHost

    found = {"hwnd": None}
    host = DccHost(ZBrushHandler(), window_handle=lambda: found["hwnd"])
    assert host.info()["window_handle"] is None
    found["hwnd"] = 4242
    assert host.info()["window_handle"] == 4242
    monkeypatch.setattr(launch.ATTACH, "started", None)
    monkeypatch.setattr(hub_attach, "launch_runtime_dir", lambda: None)
    started = launch.ATTACH.host()
    try:
        assert callable(started.window_handle)
    finally:
        started.stop()


def test_zbrushs_window_is_looked_for_until_found(monkeypatch):
    from tik_bridge import hub_attach

    answers = [None, 77, 88]
    monkeypatch.setattr(hub_attach, "main_window_handle", lambda handler: answers.pop(0))
    find = hub_attach.HubAttach._window_finder(object(), None)
    assert find() is None
    assert find() == 77 and find() == 77  # found once: kept, never looked for again
    assert answers == [88]


# -- ZBrush's export options window (zbrush_options) ---------------------------------------


class _Clock:
    def __init__(self):
        self.now = 0.0
        self.ticks = []

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds
        for tick in list(self.ticks):
            tick(self.now)


@pytest.fixture
def zbrush_install(tmp_path, monkeypatch):
    install = tmp_path / "Program Files" / "Maxon ZBrush 2027"
    program = install / "ZData" / "ZPlugs64" / "ExportImportData" / "ExportImport.exe"
    program.parent.mkdir(parents=True)
    program.write_text("exe")
    appdata = tmp_path / "AppData"
    folder = appdata / "Maxon" / "Maxon ZBrush 2027_2E8D1E7C" / "ExportImport"
    folder.mkdir(parents=True)
    (appdata / "Maxon" / "Maxon ZBrush 2026_11111111").mkdir()
    monkeypatch.setenv("APPDATA", str(appdata))
    monkeypatch.setattr(sys, "executable", str(install / "ZBrush.exe"))
    return SimpleNamespace(install=install, program=program, folder=folder)


def test_options_command_names_the_format(zbrush_install):
    from tik_bridge.handlers import zbrush_options

    assert zbrush_options.options_folder() == str(zbrush_install.folder)
    command = zbrush_options.answer_command(".ABC", "py")
    assert command[:5] == [
        "py",
        "-I",
        zbrush_options.__file__,
        str(zbrush_install.folder),
        str(zbrush_install.program),
    ]
    style, index, zero, script, settings = command[5:]
    assert style.endswith("ExportImport/style.zxt") and "\\" not in style
    assert (index, zero) == ("13", "0")
    assert script.endswith("3DFileFormats/EXP_Alembic ZBC_abc.zsc")
    assert settings.endswith("ExportImport/ABC_ExpSettings.dat")
    assert zbrush_options.answer_command(".fbx", "py")[6] == "0"
    assert zbrush_options.answer_command(".obj", "py") is None  # OBJ asks nothing
    zbrush_install.program.unlink()
    assert zbrush_options.answer_command(".abc", "py") is None


def _lock(folder, on=True):
    lock = folder / "lock.bin"
    if on:
        lock.write_bytes(b"processing" + b"\0" * 500)
    elif lock.exists():
        lock.unlink()


def test_answerer_presses_return_in_the_window_zbrush_started(tmp_path):
    from tik_bridge.handlers.zbrush_options import answer

    clock, pressed, launched = _Clock(), [], []
    _lock(tmp_path)
    shown = [7]

    def press_return(hwnd):
        pressed.append(hwnd)
        shown.clear()
        _lock(tmp_path, on=False)  # OK: the program deletes the lock

    done = answer(
        str(tmp_path),
        ["exe"],
        lambda: list(shown),
        press_return,
        lambda cmd, cwd: launched.append(cmd),
        clock,
        clock.sleep,
    )
    assert done == 0 and pressed == [7] and launched == []


def test_answerer_starts_the_program_when_zbrush_does_not(tmp_path):
    """ZBrush's Home Page open: the lock waits and no options window comes."""
    from tik_bridge.handlers.zbrush_options import LAUNCH_AFTER, answer

    clock, shown, launched = _Clock(), [], []
    clock.ticks.append(
        lambda now: (
            now > 0.5 and not (tmp_path / "lock.bin").exists() and not launched and _lock(tmp_path)
        )
    )

    def launch(cmd, cwd):
        launched.append((list(cmd), cwd, clock.now))
        shown.append(9)

    def press_return(hwnd):
        shown.clear()
        _lock(tmp_path, on=False)

    done = answer(
        str(tmp_path), ["exe", "a"], lambda: list(shown), press_return, launch, clock, clock.sleep
    )
    assert done == 0
    ((cmd, cwd, when),) = launched
    assert cmd == ["exe", "a"] and cwd == str(tmp_path) and when >= 0.5 + LAUNCH_AFTER


def test_answerer_gives_up_when_no_export_asks(tmp_path):
    from tik_bridge.handlers.zbrush_options import answer

    clock = _Clock()
    assert answer(str(tmp_path), ["exe"], list, None, None, clock, clock.sleep, most=1.0) == 1


class _Answerer:
    def __init__(self, command):
        self.command, self.killed = command, False

    def poll(self):
        return None

    def kill(self):
        self.killed = True


def test_export_waits_for_the_file_zbrush_writes_after_the_press(
    zbrush_install, tmp_path, monkeypatch
):
    from tik_bridge.handlers import zbrush_options

    monkeypatch.setattr(zbrush_options, "_answerer_python", lambda: "py")
    target = tmp_path / "out" / "head.abc"
    target.parent.mkdir()
    clock, started = _Clock(), []

    def start(command):
        started.append(_Answerer(command))
        return started[-1]

    def press():
        clock.ticks.append(
            lambda now: now > 0.4 and not target.exists() and target.write_bytes(b"abc" * 100)
        )
        # ZBrush's own second export; from the main thread it arrives as a SystemError
        raise SystemError("error return without exception set") from ValueError(
            "Unknown Script Error"
        )

    assert zbrush_options.export(str(target), press, start, clock, clock.sleep) == str(target)
    (answerer,) = started
    assert answerer.command[6] == "13" and answerer.killed
    assert clock.now >= 0.4 + zbrush_options.SETTLE_SECONDS


def test_export_raises_zbrush_error_when_nothing_is_written(zbrush_install, tmp_path, monkeypatch):
    from tik_bridge.handlers import zbrush_options

    monkeypatch.setattr(zbrush_options, "_answerer_python", lambda: "py")
    clock = _Clock()

    def press():
        raise ValueError("Unknown Script Error")

    with pytest.raises(RuntimeError, match="ZBrush: Unknown Script Error"):
        zbrush_options.export(str(tmp_path / "head.fbx"), press, _Answerer, clock, clock.sleep)
    assert clock.now >= zbrush_options.EXPORT_SECONDS


def test_answerer_script_imports_only_the_standard_library():
    """It runs with ``python -I`` in a Python of its own."""
    from tik_bridge.handlers import zbrush_options

    tree = ast.parse(Path(zbrush_options.__file__).read_text(encoding="utf-8"))
    top = [n for n in tree.body if isinstance(n, (ast.Import, ast.ImportFrom))]
    names = {a.name.split(".")[0] for n in top for a in n.names} | {
        (n.module or "").split(".")[0] for n in top if isinstance(n, ast.ImportFrom)
    }
    assert not names & {"tik_bridge", "tik_manager5", "zbrush"}


def test_export_presses_on_the_main_thread_in_hub_sync(zb, monkeypatch, tmp_path):
    """From the sidecar's thread, Tool:Export waits for Hub Sync to press it on ZBrush's
    main thread; ZBrush answers its options window only there."""
    import threading

    class Host:
        running = True
        runtime_dir = str(tmp_path)

        def busy(self):
            return worker.is_alive()

    monkeypatch.setattr(launch.ATTACH, "started", Host())
    threads = []
    real_press = zbrush_handler._press_with_file

    def press(button, path):
        threads.append(threading.current_thread())
        real_press(button, path)

    monkeypatch.setattr(zbrush_handler, "_press_with_file", press)
    target = tmp_path / "head.abc"
    done = {}
    worker = threading.Thread(
        target=lambda: done.update(path=ZBrushHandler().export_mesh(str(target)))
    )
    worker.start()
    while worker.is_alive():
        launch.serve_hub(quiet=0.05, most=0.5, step=0.01)
    assert done["path"] == str(target) and target.is_file()
    assert threads == [threading.main_thread()]


def test_a_main_thread_job_nobody_runs_gives_up(monkeypatch):
    import threading

    box = {}

    def call():
        try:
            launch.run_on_main(lambda: 1, most=0.05)
        except RuntimeError as exc:
            box["error"] = str(exc)

    worker = threading.Thread(target=call)
    worker.start()
    worker.join()
    assert "did not get to the request" in box["error"]
    assert not launch._run_main_jobs()  # the dropped job never runs later
    assert launch.run_on_main(lambda: 2) == 2  # on the main thread: at once


def test_export_turns_edit_mode_on_first(zb, tmp_path):
    """Without Edit mode ZBrush's Alembic and FBX export writes nothing."""
    zb.values["Transform:Edit"] = 0.0
    ZBrushHandler().export_mesh(str(tmp_path / "head.obj"))
    assert [b for b, _p in zb.pressed] == ["Transform:Edit", "Tool:Export"]
    ZBrushHandler().export_mesh(str(tmp_path / "head2.obj"))  # on already: left on
    assert [b for b, _p in zb.pressed][2:] == ["Tool:Export"]


def test_export_of_a_tool_not_drawn_says_so(zb, tmp_path, registry):
    """Loaded but not drawn: ZBrush keeps Edit disabled and its Alembic export writes
    nothing, so the extract fails at once with what to do."""
    zb.values["Transform:Edit"] = 0.0
    zb.press_ignored = {"Transform:Edit"}
    real_press = zb.press

    def press(button):
        if button in zb.press_ignored:
            zb.pressed.append((button, None))
            return
        real_press(button)

    import tik_bridge.handlers.zbrush as handler_module

    calls = []
    real_command = handler_module.command

    def command(name, *args, **kwargs):
        calls.append(name)
        if name == "press":
            return press(*args)
        return real_command(name, *args, **kwargs)

    from _pytest.monkeypatch import MonkeyPatch

    with MonkeyPatch.context() as patch:
        patch.setattr(handler_module, "command", command)
        extractor, context, out = make(registry, "extractor", "alembic", tmp_path)
        with pytest.raises(PluginFailure, match="Draw the tool on the canvas first"):
            extractor.extract(out, context)
        assert ("Tool:Export", None) not in [(b, None) for b, _p in zb.pressed]
        ZBrushHandler().export_mesh(str(tmp_path / "head.obj"))  # OBJ needs no Edit mode
    assert (tmp_path / "head.obj").is_file()
