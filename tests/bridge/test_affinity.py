"""Affinity (TM5-98): file-based work driven from Tik Manager's own Python. The working
copy, the session over it, the Source extract, the host, the launcher and detection."""

from __future__ import annotations

import ast
import json
import os
import sys
import types
from pathlib import Path

import pytest

from tik_bridge import affinity_setup
from tik_bridge.affinity_setup import host
from tik_bridge.handlers import affinity as affinity_handler
from tik_bridge.handlers import handler_for
from tik_bridge.handlers.affinity import AffinityHandler, load_state, working_copy_for
from tik_bridge.plugins import builtin_folders
from tik_bridge.session import Session
from tik_manager5.engine.works import dcc_for_file
from tik_manager5.integrations import Host, detect
from tik_manager5.integrations.install import install, is_installed, uninstall
from tik_manager5.plugins import PluginContext, PluginFailure, PluginRegistry, load_plugin_folders

BRIDGE = Path(__file__).resolve().parents[2] / "bridge"


@pytest.fixture
def folder(tmp_path, monkeypatch):
    path = tmp_path / "tik-affinity"
    monkeypatch.setenv(affinity_handler.FOLDER_ENV, str(path))
    monkeypatch.delenv("TIK_PROJECT_ROOT", raising=False)
    opened: list = []
    monkeypatch.setattr(affinity_handler, "open_in_affinity", opened.append)
    return types.SimpleNamespace(path=path, opened=opened)


def test_work_versions_are_never_edited_in_place(folder, tmp_path):
    handler = handler_for("affinity")
    assert isinstance(handler, AffinityHandler) and handler.capabilities() == frozenset()
    assert handler.current_scene() is None and not handler.is_modified()
    assert handler.formats[0] == ".af"
    with pytest.raises(RuntimeError, match="No Affinity document is checked out"):
        handler.save_as(str(tmp_path / "poster_v002.afdesign"))

    v001 = tmp_path / "works" / "poster" / "poster_v001.afdesign"
    v001.parent.mkdir(parents=True)
    v001.write_bytes(b"designer v1")
    handler.open(str(v001))
    working = Path(working_copy_for(str(v001)))
    assert working.name == "poster.afdesign" and working.read_bytes() == b"designer v1"
    assert folder.opened == [str(working)]  # Affinity opens the working copy
    assert handler.current_scene() == str(v001) and handler.formats[0] == ".afdesign"
    assert not handler.is_modified()

    working.write_bytes(b"designer v2")  # the artist saves in Affinity
    assert handler.is_modified() and v001.read_bytes() == b"designer v1"
    with pytest.raises(RuntimeError, match="not a work version yet"):
        handler.open(str(v001), force=False)
    v002 = v001.with_name("poster_v002.afdesign")
    handler.save_as(str(v002))
    assert v002.read_bytes() == b"designer v2" and handler.current_scene() == str(v002)
    assert not handler.is_modified()
    with pytest.raises(RuntimeError, match="never written over"):
        handler.save(str(v002))

    copy = tmp_path / "copy.afdesign"
    working.write_bytes(b"designer v3, unsaved")
    handler.save_copy(str(copy))
    assert copy.read_bytes() == b"designer v2"  # the work version, not the working copy
    handler.open(str(v001))  # force: the change is dropped
    assert working.read_bytes() == b"designer v1"
    assert load_state()["scene"] == str(v001)
    with pytest.raises(RuntimeError, match="no Affinity document"):
        handler.open(str(tmp_path / "gone.afphoto"))


def test_an_unchanged_working_copy_is_not_hashed_again(folder, tmp_path, monkeypatch):
    hashed: list = []
    sha256 = affinity_handler._sha256
    monkeypatch.setattr(affinity_handler, "_sha256", lambda p: hashed.append(p) or sha256(p))
    v001 = tmp_path / "poster_v001.afphoto"
    v001.write_bytes(b"photo v1")
    handler = AffinityHandler()
    handler.open(str(v001))
    working = handler.working_copy()
    assert not handler.is_modified()  # just written: its timestamp cannot be trusted yet
    assert len(hashed) == 2

    old = os.stat(working).st_mtime_ns - 10 * 10**9
    os.utime(working, ns=(old, old))  # long since saved
    del hashed[:]
    assert not handler.is_modified() and not handler.is_modified() and not handler.is_modified()
    assert len(hashed) == 1  # hashed once at its new mtime, then trusted

    Path(working).write_bytes(b"photo v2")  # the artist saves: same size, new mtime
    os.utime(working, ns=(old + 10**9, old + 10**9))
    assert handler.is_modified() and len(hashed) == 2
    Path(working).write_bytes(b"photo v1")  # saved back as it was
    os.utime(working, ns=(old + 2 * 10**9, old + 2 * 10**9))
    assert not handler.is_modified() and len(hashed) == 3

    # The state written elsewhere (another host run) is read each time, not remembered.
    state = load_state()
    state["sha256"] = "0" * 64
    (folder.path / "state.json").write_text(json.dumps(state), encoding="utf-8")
    assert handler.is_modified() and len(hashed) == 3


def test_two_works_of_one_name_get_their_own_working_copies(folder, tmp_path):
    a = working_copy_for(str(tmp_path / "a" / "poster_v003.afphoto"))
    b = working_copy_for(str(tmp_path / "b" / "poster_v001.afphoto"))
    assert os.path.basename(a) == os.path.basename(b) == "poster.afphoto" and a != b


def test_session_over_affinity(folder, project):
    engine, category = project["engine"], project["category"]
    start = Path(project["root"]) / "incoming" / "Key Art.afphoto"
    start.parent.mkdir()
    start.write_bytes(b"photo")
    assert dcc_for_file(str(start)) == "affinity"
    _work, version, _created = engine.create_work_from_file(category.id, "keyart", str(start))
    assert version.body["file_format"] == ".afphoto"
    scene = Path(project["root"]) / version.body["scene_path"]

    handler = AffinityHandler()
    handler.open(str(scene))
    session = Session(engine, handler)
    assert session.context().number == 1
    Path(handler.working_copy()).write_bytes(b"photo, retouched")
    up = session.increment_version("retouched")
    assert up.ok, up.message
    assert up.work_version.body["file_format"] == ".afphoto"
    assert (
        Path(project["root"]) / up.work_version.body["scene_path"]
    ).read_bytes() == b"photo, retouched"

    registry = PluginRegistry()
    load_plugin_folders(registry, builtin_folders("affinity"), "affinity")
    assert {i.name for i in registry.plugins("extractor", "affinity")} == {"source"}
    published = session.publish("first")
    assert published.ok, (published.message, published.details)
    elements = published.publish_version.body["elements"]
    assert [e["role"] for e in elements] == ["source"], elements


def test_source_extract_needs_a_checked_out_work_version(folder, tmp_path):
    registry = PluginRegistry()
    load_plugin_folders(registry, builtin_folders("affinity"), "affinity")
    extractor = registry.get("extractor", "source", "affinity").plugin()
    with pytest.raises(PluginFailure, match="no Affinity work version"):
        extractor.extract(tmp_path, PluginContext(name="poster"))
    scene = tmp_path / "poster_v001.af"
    scene.write_bytes(b"af")
    AffinityHandler().open(str(scene))
    (element,) = extractor.extract(tmp_path, PluginContext(name="poster"))
    assert element.path.name == "poster.af" and element.path.read_bytes() == b"af"


def test_host_checks_out_and_serves_the_hub(folder, tmp_path, monkeypatch):
    scene = tmp_path / "poster_v001.afpub"
    scene.write_bytes(b"pub")
    shown = []
    monkeypatch.setattr(host.ATTACH, "show_hub", lambda: shown.append(1))
    monkeypatch.setattr(host, "_attached", lambda: False)
    assert host.main([str(scene)], tick_s=0.0, grace_s=0.0) == 0
    assert shown == [1] and AffinityHandler().current_scene() == str(scene)
    Path(AffinityHandler().working_copy()).write_bytes(b"changed")
    assert host.main([str(scene)], tick_s=0.0, grace_s=0.0) == 1  # never over unsaved work
    assert host.call_in_main(lambda: 4) == 4
    assert host._ask_notes("New Version", "Save") == ""
    host._tell("hello")
    host._flash("hi")


@pytest.mark.parametrize("platform", ["win32", "darwin", "linux"])
def test_install_writes_the_launcher(tmp_path, platform):
    paths = affinity_setup.install(str(tmp_path), str(BRIDGE), "/engine", "/py/python", platform)
    launcher, config = paths
    assert json.loads(Path(config).read_text()) == {"launcher": launcher}
    if platform == "win32":
        assert launcher.endswith(".vbs") and "affinity_setup import host" in Path(
            launcher
        ).read_text(encoding="utf-16")
    elif platform == "darwin":
        script = Path(launcher) / "Contents" / "MacOS" / "tik_affinity"
        assert "host.main(sys.argv[1:])" in script.read_text()
    else:
        assert os.access(launcher, os.X_OK)
    (tmp_path / "working").mkdir()
    assert sorted(affinity_setup.uninstall(str(tmp_path))) == sorted(paths)
    assert (tmp_path / "working").is_dir()  # the working copies stay
    assert affinity_setup.uninstall(str(tmp_path)) == []


def test_an_apostrophe_in_a_path_keeps_the_windows_launcher_valid(tmp_path):
    bridge = r"C:\Users\O'Brien\tik\bridge"
    launcher, _config = affinity_setup.install(str(tmp_path), bridge, "/engine", "py", "win32")
    text = Path(launcher).read_text(encoding="utf-16")
    code = text.split('""-c"" ""', 1)[1].split('""', 1)[0]  # the VBS keeps no double quote
    tree = ast.parse(code, feature_version=(3, 9))
    assign = next(n for n in tree.body if isinstance(n, ast.Assign))
    assert ast.literal_eval(assign.value) == ["C:/Users/O'Brien/tik/bridge", "/engine"]


def test_a_non_ascii_path_keeps_the_windows_launcher_valid(tmp_path):
    # Windows Script Host reads a .vbs as ANSI or UTF-16, never UTF-8.
    python = "C:/Users/J\u00fcrgen/AppData/Local/Programs/Python/Python311/pythonw.exe"
    launcher, _config = affinity_setup.install(
        str(tmp_path), "C:/Users/Jos\u00e9/tik/bridge", "/engine", python, "win32"
    )
    raw = Path(launcher).read_bytes()
    assert raw.startswith(b"\xff\xfe")
    text = raw.decode("utf-16")
    assert '""' + python + '""' in text and "Jos\u00e9" in text and "\r\r\n" not in text


def test_detect_and_install_affinity(tmp_path):
    root = tmp_path / "Applications"
    for app in ("Affinity Photo 2", "Affinity Designer 2"):
        exe = root / (app + ".app") / "Contents" / "MacOS" / app
        exe.parent.mkdir(parents=True)
        exe.write_text("")
    v3 = root / "Affinity.app" / "Contents" / "MacOS" / "Affinity"
    v3.parent.mkdir(parents=True)
    v3.write_text("")
    home = tmp_path / "home"
    host_ = Host(system="macos", home=home, root=tmp_path, registry=lambda dcc: [])
    found = detect(host_, ["affinity"])
    assert sorted((i.version, i.install_dir.name, i.supported) for i in found) == [
        ("2", "Affinity Designer 2.app", True),
        ("2", "Affinity Photo 2.app", True),
        ("3", "Affinity.app", True),
    ]
    actions = install(host_, ["affinity"], found, BRIDGE, "")
    assert [a.status for a in actions] == ["installed"]
    folder = home / "Library" / "Application Support" / "Tik" / "affinity"
    assert (folder / "tik.json").is_file() and is_installed(host_, found[0])
    removed = uninstall(host_, ["affinity"], found, BRIDGE)
    assert [a.status for a in removed] == ["removed"] and not is_installed(host_, found[0])


def test_hub_knows_affinity_documents():
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "hub"))
    try:
        from tik_manager5_hub import dccs
    finally:
        sys.path.pop(0)
    for name in ("a.af", "a.afphoto", "a.afdesign", "a.afpub"):
        assert dccs.dcc_for_file(name) == "affinity"
    resolver = dccs.DccResolver(platform="win32", env=lambda k: None, drives=[])
    assert r"C:\Program Files\Affinity\Photo *\Photo.exe" in resolver.patterns("affinity")
