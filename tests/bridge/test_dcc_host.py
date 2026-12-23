"""The sidecar inside a DCC: the hub attaches to it and drives the scene through dcc.*."""

from __future__ import annotations

import threading
import time

import pytest

from tik_bridge.dcc_host import DccHost
from tik_bridge.session import Session
from tik_manager5.sidecar.client import SidecarClient, SidecarRpcError


@pytest.fixture
def host(tmp_path, handler):
    calls = []

    def in_main(fn):
        calls.append(threading.current_thread().name)
        return fn()

    def make_session(engine, h):
        return Session(engine, h, launcher=lambda a, e: None, hub_finder=lambda: None)

    handler.imported = []
    handler.import_scene = lambda path: handler.imported.append(("import", path))
    handler.reference_scene = lambda path, namespace="": handler.imported.append(
        ("reference", path)
    )
    started = DccHost(
        handler, in_main, runtime_dir=str(tmp_path / "rt"), session_factory=make_session
    ).start()
    started.main_calls = calls
    yield started
    started.stop()


def _client(host):
    return SidecarClient.from_discovery(host.discovery, timeout=10)


def test_hello_says_which_dcc(host):
    client = _client(host)
    hello = client.call("engine.hello")
    assert hello["dcc"]["name"] == "maya" and hello["dcc"]["formats"] == [".ma", ".mb"]
    assert hello["dcc"]["can_import"] and hello["dcc"]["can_reference"]
    assert hello["dcc"]["can_save_selection"]
    assert "dcc.save_new_work" in hello["capabilities"]["methods"]
    assert "project.open" in hello["capabilities"]["methods"]  # the whole sidecar is there
    assert hello["dcc"]["window_handle"] is None  # no owner window: the hub floats free


def test_hello_carries_the_dcc_window_for_the_hub_to_sit_on(tmp_path, handler):
    started = DccHost(handler, runtime_dir=str(tmp_path / "rt"), window_handle=0x2040A).start()
    try:
        assert _client(started).call("engine.hello")["dcc"]["window_handle"] == 0x2040A
    finally:
        started.stop()


def test_hello_says_the_dcc_version_read_on_the_main_thread(tmp_path, handler):
    """Maya answers cmds.about only on its main thread: the hub got an empty version
    from the sidecar thread (seen in Maya 2027). The host reads it on the main thread."""
    main = {"inside": False}

    def in_main(fn):
        main["inside"] = True
        try:
            return fn()
        finally:
            main["inside"] = False

    def version():
        if not main["inside"]:
            raise RuntimeError("not on the main thread")
        return "2027"

    handler.get_dcc_version = version
    started = DccHost(handler, in_main, runtime_dir=str(tmp_path / "rt")).start()
    try:
        assert _client(started).call("engine.hello")["dcc"]["version"] == "2027"
    finally:
        started.stop()


def test_save_increment_publish_load_from_the_hub(host, project, handler):
    client = _client(host)
    handle = client.call("project.open", project_root=str(project["root"]))["handle"]
    state = client.call("dcc.state", handle=handle)
    assert state["context"] is None and state["scene"] == ""

    saved = client.call(
        "dcc.save_new_work",
        handle=handle,
        category_id=project["category"].id,
        name="main",
        notes="first",
        file_format=".mb",
    )
    assert saved["ok"], saved["message"]
    assert handler.scene.endswith("anim_Animation_main_v001.mb")
    assert host.main_calls  # scene work ran through call_in_main

    state = client.call("dcc.state", handle=handle)
    assert (
        state["context"]["number"] == 1 and state["context"]["work_name"] == "anim_Animation_main"
    )
    assert "SH010" in state["context"]["label"]

    second = client.call("dcc.increment_version", handle=handle, notes="second")
    assert second["ok"] and handler.scene.endswith("_v002.mb")
    published = client.call("dcc.publish", handle=handle, notes="pub")
    assert published["ok"], published["message"]
    assert published["publish_version_id"]

    loaded = client.call("dcc.load", handle=handle, work_version_id=saved["work_version_id"])
    assert loaded["ok"] and handler.scene.endswith("_v001.mb")

    done = client.call("dcc.import", handle=handle, path="/tmp/x.ma")
    assert done["ok"] and handler.imported == [("import", "/tmp/x.ma")]
    done = client.call("dcc.reference", handle=handle, path="/tmp/y.ma")
    assert handler.imported[-1] == ("reference", "/tmp/y.ma")


def test_export_selection_as_work_over_rpc(host, project, handler):
    client = _client(host)
    handle = client.call("project.open", project_root=str(project["root"]))["handle"]
    handler.picked = ["lamp"]
    result = client.call(
        "dcc.save_selection_as_work",
        handle=handle,
        category_id=project["category"].id,
        name="props",
        file_format=".mb",
    )
    assert result["ok"], result["message"]
    assert handler.scene is None  # the open scene was not renamed
    assert handler.saves[-1][0] == "save_selection"
    assert handler.saves[-1][1].endswith("anim_Animation_props_v001.mb")


def test_increment_outside_a_work_says_why(host, project):
    client = _client(host)
    handle = client.call("project.open", project_root=str(project["root"]))["handle"]
    result = client.call("dcc.increment_version", handle=handle)
    assert result["ok"] is False and result["message"]


def test_wait_wakes_on_scene_change_and_raise(host):
    client = _client(host)
    first = client.call("dcc.wait", since=0, timeout_ms=0)
    seq = first["seq"]
    threading.Timer(0.1, host.notify).start()
    woke = client.call("dcc.wait", since=seq, timeout_ms=5000)
    assert woke["seq"] > seq and woke["raise"] is False
    host.request_raise()
    raised = client.call("dcc.wait", since=woke["seq"], timeout_ms=5000)
    assert raised["raise"] is True


def test_held_long_polls_are_not_work(host, project):
    """ZBrush serves the hub while requests run: the hub's held live-updates poll must
    not keep it busy for as long as a project is open."""
    client = _client(host)
    handle = client.call("project.open", project_root=str(project["root"]))["handle"]
    cursor = client.call("events.poll", handle=handle, after={}, wait_ms=0)["cursor"]
    held = threading.Thread(
        target=lambda: _client(host).call("events.poll", handle=handle, after=cursor, wait_ms=1500),
        daemon=True,
    )
    held.start()
    time.sleep(0.5)
    assert host.server.active == 1 and not host.busy()
    assert not host.hub_attached()  # live updates alone are not a hub following the DCC
    held.join()


def test_forgotten_hubs_no_longer_count_as_attached(host):
    """A raise nobody heard: the waits of the gone hub, held or just returned, must not
    make the next hub think another one is attached and close itself."""
    client = _client(host)
    seq = client.call("dcc.wait", since=0, timeout_ms=0)["seq"]
    held = threading.Thread(
        target=lambda: _client(host).call("dcc.wait", since=seq, timeout_ms=1000),
        daemon=True,
    )
    held.start()
    time.sleep(0.3)
    assert host.hub_attached()
    host.forget_hubs()
    assert not host.hub_attached()  # held, but a gone hub's
    held.join()
    assert not host.hub_attached()  # and just returned
    client.call("dcc.wait", since=seq, timeout_ms=0)  # a new hub polls
    assert host.hub_attached()


def test_a_hub_that_says_it_closed_is_gone_at_once(host):
    """``dcc.hub_closed``: the Tik Manager button starts the next hub without first asking
    the closed one to come forward (that wait froze the DCC about half a second)."""
    client = _client(host)
    seq = client.call("dcc.wait", since=0, timeout_ms=0)["seq"]
    assert host.hub_attached() and not host.hub_gone()
    client.call("dcc.hub_closed")
    assert not host.hub_attached() and host.hub_gone()
    client.call("dcc.wait", since=seq, timeout_ms=0)  # the next hub follows the DCC
    assert host.hub_attached() and not host.hub_gone()


def test_a_live_hub_is_heard_waiting_again_after_a_raise(host):
    client = _client(host)
    seq = client.call("dcc.wait", since=0, timeout_ms=0)["seq"]
    raised = host.request_raise()
    assert raised > seq and not host.heard(raised)
    client.call("dcc.wait", since=seq, timeout_ms=0)  # a hub gone since: an old ``since``
    assert not host.heard(raised)
    client.call("dcc.wait", since=raised, timeout_ms=0)
    assert host.heard(raised)


def test_bad_params_are_refused(host):
    with pytest.raises(SidecarRpcError):
        _client(host).call("dcc.save_new_work", handle="nope")


def test_stop_removes_the_discovery_file(tmp_path, handler):
    host = DccHost(handler, runtime_dir=str(tmp_path / "rt")).start()
    path = host.discovery
    assert host.start() is host  # idempotent
    host.stop()
    import os

    assert not os.path.exists(path)
    host.stop()


def test_checks_and_ignore_reasons_over_rpc(host, project, handler):
    client = _client(host)
    handle = client.call("project.open", project_root=str(project["root"]))["handle"]
    assert client.call(
        "dcc.save_new_work", handle=handle, category_id=project["category"].id, name="main"
    )["ok"]
    project["engine"].set_setting(
        "categories", "Animation", {"type": "shot", "validations": ["turtle"]}
    )
    checked = client.call("dcc.validate", handle=handle)
    assert checked["checks"][0]["state"] == "unavailable" and checked["ok"]
    refused = client.call("dcc.fix", handle=handle, plugin="turtle")
    assert refused["ok"] is False
    published = client.call("dcc.publish", handle=handle, ignore={})
    assert published["ok"], published["message"]
    assert published["checks"] == []


def test_a_publish_job_reports_its_steps_and_result(host, project):
    import time

    client = _client(host)
    handle = client.call("project.open", project_root=str(project["root"]))["handle"]
    assert client.call(
        "dcc.save_new_work", handle=handle, category_id=project["category"].id, name="main"
    )["ok"]
    plan = client.call("dcc.publish_plan", handle=handle)
    assert plan["ok"] and plan["expected_number"] == 1
    started = client.call("dcc.publish_start", handle=handle, notes="job")
    assert started["started"]
    for _ in range(200):
        state = client.call("dcc.publish_progress", handle=handle)
        if not state["running"]:
            break
        time.sleep(0.05)
    assert state["result"]["ok"], state["result"]["message"]
    assert state["result"]["publish_version_id"]
    assert state["job"] == started["job"]


def test_capture_the_view_as_a_thumbnail(host, project, handler):
    client = _client(host)
    handle = client.call("project.open", project_root=str(project["root"]))["handle"]
    assert client.call("engine.hello")["dcc"]["can_capture_thumbnail"]
    saved = client.call(
        "dcc.save_new_work", handle=handle, category_id=project["category"].id, name="main"
    )
    done = client.call("dcc.capture_thumbnail", handle=handle, record_id=saved["work_version_id"])
    assert done["ok"], done["message"]
    history = client.call("records.thumbnails", handle=handle, record_id=saved["work_version_id"])
    assert [h["source"] for h in history["thumbnails"]] == ["viewport", "saved"]


def test_create_preview_needs_a_preview_extractor(host, project, handler):
    client = _client(host)
    handle = client.call("project.open", project_root=str(project["root"]))["handle"]
    assert client.call("engine.hello")["dcc"]["can_preview"]  # Maya ships one
    assert not client.call("dcc.preview_options", handle=handle)["ok"]  # untitled
    client.call("dcc.save_new_work", handle=handle, category_id=project["category"].id, name="m")
    options = client.call("dcc.preview_options", handle=handle)
    assert not options["ok"] and "makes no previews here" in options["message"]  # no Maya
    done = client.call("dcc.create_preview", handle=handle, label="x")
    assert not done["ok"]


def test_one_hub_per_dcc(host, monkeypatch):
    """TM5-155: while a hub polls dcc.wait the DCC knows one is attached, so the Tik
    Manager button and a second hub raise it instead of opening another."""
    from tik_bridge import dcc_host

    client = _client(host)
    assert not host.hub_attached()
    assert client.call("engine.hello")["dcc"]["hub_attached"] is False
    seq = client.call("dcc.wait", since=0, timeout_ms=0)["seq"]
    assert host.hub_attached()  # it polled a moment ago
    assert client.call("engine.hello")["dcc"]["hub_attached"] is True
    assert client.call("dcc.raise_hub") == {"ok": True}
    assert client.call("dcc.wait", since=seq, timeout_ms=0)["raise"] is True
    monkeypatch.setattr(dcc_host, "HUB_GONE_AFTER_S", 0.0)
    assert not host.hub_attached()  # it stopped polling: gone
    assert "capabilities" in client.call("engine.hello")["dcc"]


def test_a_dcc_the_hub_launched_serves_it_from_the_launch_folder(tmp_path, handler, monkeypatch):
    """TM5-174: started with TIK_HUB_RUNTIME_DIR, the DCC serves from that folder at start
    (the hub watching it attaches on its own), and takes the variable once."""
    import os

    from tik_bridge.hub_attach import LAUNCH_RUNTIME_ENV, HubAttach, launch_focus
    from tik_manager5.engine.launch import RUNTIME_ENV

    assert LAUNCH_RUNTIME_ENV == RUNTIME_ENV
    attach = HubAttach(
        lambda: handler,
        "Maya 2023 or newer",
        call_in_main=lambda fn: fn(),
        tell=print,
        flash=print,
        ask_notes=lambda title, button: "",
    )
    monkeypatch.delenv(RUNTIME_ENV, raising=False)
    assert attach.attach_on_start() is None  # started by hand: nothing to serve
    assert attach.started is None
    folder = tmp_path / "launch" / "maya-1"
    monkeypatch.setenv(RUNTIME_ENV, str(folder))
    host = attach.attach_on_start()
    try:
        assert host is not None and host.runtime_dir == str(folder)
        assert RUNTIME_ENV not in os.environ  # a DCC this one starts does not answer
        client = SidecarClient.from_discovery(str(folder), timeout=10)
        assert client.call("engine.hello")["dcc"]["name"] == handler.name
    finally:
        host.stop()
    monkeypatch.setenv("TIK_TASK_ID", "task-1")
    assert launch_focus("") == "task-1"  # the hub opened from it shows the task
    assert launch_focus("/shots/a.ma") is None  # a scene says where it is itself


def test_new_version_and_publish_open_the_hubs_own_dialog(project, handler, monkeypatch, hubs):
    """TM4's shelf opened its publish window: a DCC menu's New Version and Publish Scene
    open only the hub's dialog for the open work version (``tik-hub --dialog``)."""
    import types

    from tik_bridge.hub_attach import NOT_A_WORK_VERSION, HubAttach

    told, flashed, asked = [], [], []
    ui = {"on": True}
    attach = HubAttach(
        lambda: handler,
        "Maya 2023 or newer",
        call_in_main=lambda fn: fn(),
        tell=told.append,
        flash=flashed.append,
        ask_notes=lambda title, button: asked.append(title) or "by hand",
        has_ui=lambda: ui["on"],
    )
    attach.started = types.SimpleNamespace(runtime_dir="rt", notify=lambda: None)
    monkeypatch.setenv("TIK_PROJECT_ROOT", str(project["root"]))
    opened = []
    monkeypatch.setattr(attach, "show_hub", lambda: opened.append(1))
    assert attach.run_action("publish") is None and opened == []  # untitled: the warning only
    assert told == [NOT_A_WORK_VERSION] and hubs.started == []

    session = Session(project["engine"], handler)
    assert session.new_work(project["category"].id, "main", "first").ok
    assert attach.run_action("publish").ok
    args, env = hubs.started[-1]
    assert args[-4:] == ["--runtime-dir", "rt", "--dialog", "publish"]
    assert env["TIK_PROJECT_ROOT"] == str(project["root"]) and asked == []
    assert attach.run_action("increment_version") is None  # one dialog at a time
    assert flashed == ["Opening Tik Manager...", "Tik Manager is already showing a dialog."]
    hubs.running = False
    assert attach.run_action("increment_version").ok
    assert hubs.dialogs() == ["publish", "increment"] and asked == []

    ui["on"] = False  # a batch DCC: no dialog, the notes come from ask_notes
    result = attach.run_action("increment_version")
    assert result.ok and result.work_version.body["notes"] == "by hand" and len(asked) == 1
    ui["on"] = True
    result = attach.run_action("increment_version", "scripted")  # notes given: no dialog
    assert result.ok and result.work_version.body["notes"] == "scripted"
    assert len(hubs.started) == 2


def test_send_to_review_opens_only_the_hubs_dialog(project, handler, monkeypatch, hubs):
    """Send to Review writes nothing from the DCC: the hub's dialog does it, and without
    one the artist hears why."""
    import types

    from tik_bridge.hub_attach import DIALOGS, HubAttach

    assert DIALOGS["send_to_review"] == "review"
    told, asked = [], []
    ui = {"on": True}
    attach = HubAttach(
        lambda: handler,
        "Maya 2023 or newer",
        call_in_main=lambda fn: fn(),
        tell=told.append,
        flash=lambda message: None,
        ask_notes=lambda title, button: asked.append(title) or "by hand",
        has_ui=lambda: ui["on"],
    )
    attach.started = types.SimpleNamespace(runtime_dir="rt", notify=lambda: None)
    monkeypatch.setenv("TIK_PROJECT_ROOT", str(project["root"]))
    assert attach.run_action("send_to_review") is None  # untitled
    assert told == ["Save the scene as a work first."] and hubs.started == []

    session = Session(project["engine"], handler)
    assert session.new_work(project["category"].id, "main", "first").ok
    assert attach.run_action("send_to_review").ok
    args, _env = hubs.started[-1]
    assert args[-4:] == ["--runtime-dir", "rt", "--dialog", "review"]
    assert attach.run_action("send_to_review") is None  # one dialog at a time
    hubs.running = False

    ui["on"] = False  # a batch DCC
    assert not attach.run_action("send_to_review").ok
    assert "tik review" in told[-1] and len(hubs.started) == 1
    ui["on"] = True
    no_hub = types.SimpleNamespace(ok=False, message="no hub")
    monkeypatch.setattr(attach, "show_dialog", lambda action: no_hub)
    assert attach.run_action("send_to_review") is no_hub
    assert told[-1] == "no hub" and asked == []
    assert session.context().number == 1


def test_shelf_actions_open_the_project_once_and_still_see_other_writes(
    project, handler, monkeypatch
):
    """Each New Version / Publish Scene click reads the scene's project from the engine
    the first click opened (a full read of the share once per DCC session), and that
    engine's refresh still sees work versions written elsewhere since."""
    from tik_bridge import hub_attach

    opened = []
    real_open = hub_attach.open_engine

    def counting_open(root, *args, **kwargs):
        opened.append(root)
        return real_open(root, *args, **kwargs)

    monkeypatch.setattr(hub_attach, "open_engine", counting_open)
    monkeypatch.setenv("TIK_PROJECT_ROOT", str(project["root"]))
    attach = hub_attach.HubAttach(
        lambda: handler,
        "Maya 2023 or newer",
        call_in_main=lambda fn: fn(),
        tell=print,
        flash=lambda m: None,
        ask_notes=lambda title, button: None,
        has_ui=lambda: False,
    )
    other = Session(project["engine"], handler)  # another engine: the hub, another machine
    assert other.new_work(project["category"].id, "main", "first").ok
    first = attach.run_action("increment_version", "a")
    assert first.ok and first.work_version.body["number"] == 2
    assert other.increment_version("b").ok  # v003, which the attach's engine has not seen
    second = attach.run_action("increment_version", "c")
    assert second.ok and second.work_version.body["number"] == 4
    assert opened == [str(project["root"])]


def test_runtime_folders_of_dead_dccs_are_pruned(tmp_path, handler, monkeypatch):
    import os
    import subprocess
    import sys

    from tik_bridge import dcc_host
    from tik_manager5.sidecar.discovery import pid_alive

    gone = subprocess.Popen([sys.executable, "-c", "pass"])
    gone.wait()
    assert not pid_alive(gone.pid) and pid_alive(os.getpid())
    base = tmp_path / "dcc"
    dead = base / f"maya-{gone.pid}"
    dead.mkdir(parents=True)
    (dead / "sidecar.json").write_text("{}")
    (base / f"nuke-{gone.pid}").mkdir()  # an empty one a clean exit left
    alive = base / f"houdini-{os.getpid()}"
    alive.mkdir()
    kept = base / f"blender-{gone.pid}"
    kept.mkdir()
    (kept / "notes.txt").write_text("not ours")  # something we did not write: left alone
    (base / "odd").mkdir()

    host = DccHost(handler, runtime_dir=str(base / f"maya-{os.getpid()}")).start()
    try:
        names = sorted(p.name for p in base.iterdir())
        assert names == sorted([alive.name, kept.name, "odd", f"maya-{os.getpid()}"])
    finally:
        host.stop()
    assert not (base / f"maya-{os.getpid()}").exists()  # its own folder goes on stop
    assert dcc_host.prune_runtime_dirs(str(tmp_path / "missing")) == 0


def test_starting_on_the_main_thread_never_waits_on_the_main_thread(tmp_path, handler):
    """Found in Maya 2027: starting the host from a command port script hung Maya, because
    start() read the version through executeInMainThreadWithResult on the main thread
    itself. start() reads it directly; only the sidecar's thread goes through the call."""
    main = threading.current_thread()

    def in_main(fn):
        if threading.current_thread() is main:
            raise AssertionError("waited on the main thread from the main thread")
        return fn()

    handler.get_dcc_version = lambda: "2027"
    started = DccHost(handler, in_main, runtime_dir=str(tmp_path / "rt")).start()
    try:
        assert _client(started).call("engine.hello")["dcc"]["version"] == "2027"
    finally:
        started.stop()


def test_the_state_never_waits_for_a_running_publish(host, project):
    """A publish's scene save woke the hub, whose dcc.state then waited for the main thread
    the publish held: the hub froze, and Maya (the hub's owner window) hung with it until
    the hub was killed. While a publish runs, the state is the last one read."""
    client = _client(host)
    handle = client.call("project.open", project_root=str(project["root"]))["handle"]
    assert client.call(
        "dcc.save_new_work", handle=handle, category_id=project["category"].id, name="main"
    )["ok"]
    before = client.call("dcc.state", handle=handle)
    assert before["publishing"] is False and before["context"]

    release = threading.Event()
    entered = threading.Event()
    main_lock = threading.Lock()  # the DCC's one main thread

    def in_main(fn):
        with main_lock:
            return fn()

    def held(session):
        entered.set()
        release.wait(10)
        return session.publish("held")

    host._call_in_main = in_main
    host.start_publish(handle, held)
    assert entered.wait(5)
    try:
        during = _client(host).call("dcc.state", handle=handle)
        assert during["publishing"] is True
        assert during["context"] == before["context"]
    finally:
        release.set()
    for _ in range(200):
        if not host.publishing(handle):
            break
        threading.Event().wait(0.05)
    assert client.call("dcc.state", handle=handle)["publishing"] is False


def test_tik_manager_after_closing_the_hub_opens_a_new_one(host, handler, monkeypatch):
    """A closed hub's long poll stays held in the sidecar until it times out, so the hub
    still looked attached and each click only raised the gone hub (Maya): the click opens
    a new hub unless a live one answers the raise."""
    import types

    from tik_bridge import hub_attach
    from tik_bridge.maya_setup import launch as maya_launch

    seq = _client(host).call("dcc.wait", since=0, timeout_ms=0)["seq"]
    closed = threading.Thread(  # the hub closed while this poll was held
        target=lambda: _client(host).call("dcc.wait", since=seq, timeout_ms=3000),
        daemon=True,
    )
    closed.start()
    time.sleep(0.2)
    assert host.hub_attached()

    launched = []

    def fake_launch_hub(*args, **kwargs):
        launched.append(kwargs)
        return types.SimpleNamespace(ok=True, message="")

    monkeypatch.setattr(hub_attach._session, "launch_hub", fake_launch_hub)
    attach = hub_attach.HubAttach(
        lambda: handler,
        "a test DCC",
        call_in_main=lambda fn: fn(),
        tell=lambda m: None,
        flash=lambda m: None,
        ask_notes=lambda t, b: None,
    )
    attach.started = host
    monkeypatch.setattr(attach, "project_root", lambda: None)
    attach.show_hub()
    assert len(launched) == 1 and not host.hub_attached()

    # Maya's own copy of the button
    monkeypatch.setattr(maya_launch, "host", lambda: host)
    monkeypatch.setattr(maya_launch, "launch_hub", fake_launch_hub)
    monkeypatch.setattr(maya_launch, "_flash", lambda m: None)
    monkeypatch.setattr(maya_launch, "MayaHandler", lambda: handler)
    monkeypatch.setitem(maya_launch._STATE, "hub", types.SimpleNamespace(poll=lambda: None))
    maya_launch.show_hub()  # its process is still exiting, and nobody answers
    assert len(launched) == 2

    stop = threading.Event()

    def live_hub():  # waits again as soon as a poll returns
        client, since = _client(host), seq
        while not stop.is_set():
            since = client.call("dcc.wait", since=since, timeout_ms=300)["seq"]

    threading.Thread(target=live_hub, daemon=True).start()
    time.sleep(0.2)
    attach.show_hub()
    maya_launch.show_hub()
    assert len(launched) == 2  # a live hub only comes forward
    stop.set()
    closed.join()


def test_a_double_click_opens_one_hub(host, handler, monkeypatch):
    """The second click of a double click comes before the first hub has attached: it
    only says the hub is opening (the menu no longer blocks while a hub starts)."""
    import types

    from tik_bridge import hub_attach
    from tik_bridge.maya_setup import launch as maya_launch

    launched, flashed = [], []
    running = types.SimpleNamespace(poll=lambda: None)

    def fake_launch_hub(*args, **kwargs):
        launched.append(kwargs)
        kwargs["launcher"](["hub"], {})
        return types.SimpleNamespace(ok=True, message="")

    monkeypatch.setattr(hub_attach._session, "launch_hub", fake_launch_hub)
    monkeypatch.setattr(hub_attach._session, "spawn_hub", lambda *a, **k: running)
    attach = hub_attach.HubAttach(
        lambda: handler,
        "a test DCC",
        call_in_main=lambda fn: fn(),
        tell=lambda m: None,
        flash=flashed.append,
        ask_notes=lambda t, b: None,
    )
    attach.started = host
    monkeypatch.setattr(attach, "project_root", lambda: None)
    attach.show_hub()
    attach.show_hub()
    assert len(launched) == 1 and flashed[-1] == "Opening Tik Manager..."

    monkeypatch.setattr(maya_launch, "host", lambda: host)
    monkeypatch.setattr(maya_launch, "launch_hub", fake_launch_hub)
    monkeypatch.setattr(maya_launch, "_flash", flashed.append)
    monkeypatch.setattr(maya_launch, "MayaHandler", lambda: handler)
    monkeypatch.setattr("tik_bridge.session.spawn_hub", lambda *a, **k: running)
    monkeypatch.setitem(maya_launch._STATE, "hub", None)
    monkeypatch.setitem(maya_launch._STATE, "hub_started_at", None)
    maya_launch.show_hub()
    maya_launch.show_hub()
    assert len(launched) == 2

    # Once that hub says it closed, the next click starts a new one at once...
    _client(host).call("dcc.hub_closed")
    maya_launch.show_hub()
    assert len(launched) == 3
    # ...and a double click right after that still opens only one.
    maya_launch.show_hub()
    assert len(launched) == 3


def test_a_replaced_scene_reaches_every_session(tmp_path, handler):
    """The scene callbacks' ``scene_replaced`` drops what each project's session held for
    the scene before (TM5-175); one session failing never stops the others."""
    seen = []

    class Held:
        def __init__(self, name, fail=False):
            self.name, self.fail = name, fail

        def scene_replaced(self):
            if self.fail:
                raise RuntimeError("broken")
            seen.append(self.name)

    host = DccHost(handler, runtime_dir=str(tmp_path / "rt"))
    host._sessions.update({"a": Held("a", fail=True), "b": Held("b")})
    host.scene_replaced()
    assert seen == ["b"]


def test_the_updates_badge_leaves_out_inputs_the_scene_no_longer_stamps(host, project, monkeypatch):
    """dcc.state's badge counts what dcc.inventory and its Update can act on: a tracked
    input whose stamp is gone (TM5-175) is not an update."""
    client = _client(host)
    handle = client.call("project.open", project_root=str(project["root"]))["handle"]
    entries = [
        {"publish_version_id": "pv1", "out_of_date": True, "in_scene": False},
        {"publish_version_id": "pv2", "out_of_date": True, "in_scene": True},
        {"publish_version_id": "pv3", "out_of_date": False, "in_scene": True},
    ]
    monkeypatch.setattr(host.session(handle), "inventory", lambda: list(entries))
    assert host.inventory(handle)["updates"] == 1
    assert host.state(handle)["updates"] == 1
