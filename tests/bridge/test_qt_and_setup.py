"""Qt shim import safety, the panel, Python 3.9 syntax of the bridge, and the Maya setup."""

from __future__ import annotations

import ast
import builtins
import importlib
import os
import sys
from pathlib import Path

import pytest

BRIDGE = Path(__file__).resolve().parents[2] / "bridge"


def _reload_qt_without_bindings(monkeypatch):
    real_import = builtins.__import__

    def blocked(name, *args, **kwargs):
        if name.split(".")[0] in ("PySide6", "PySide2", "shiboken6", "shiboken2"):
            raise ImportError("blocked for the test: " + name)
        return real_import(name, *args, **kwargs)

    for mod in list(sys.modules):
        if mod.split(".")[0] in ("PySide6", "PySide2"):
            monkeypatch.delitem(sys.modules, mod)
    monkeypatch.setattr(builtins, "__import__", blocked)
    monkeypatch.setattr(importlib, "import_module", lambda n, *a: blocked(n, fromlist=["x"]))
    import tik_bridge.qt as qt

    return importlib.reload(qt)


def test_qt_shim_imports_without_bindings(monkeypatch):
    qt = _reload_qt_without_bindings(monkeypatch)
    try:
        assert qt.QT_API is None
        assert not qt.available()
        assert not qt.QtWidgets
        with pytest.raises(qt.QtUnavailable, match="PySide6 or PySide2"):
            qt.QtWidgets.QWidget  # noqa: B018 - the lookup is what raises
        with pytest.raises(qt.QtUnavailable):
            qt.require()
        with pytest.raises(ImportError):  # QtUnavailable is an ImportError
            qt.Signal()
        # The panel module still imports; building a panel raises the clear error.
        import tik_bridge.panel as panel

        panel = importlib.reload(panel)
        with pytest.raises(qt.QtUnavailable):
            panel.TikPanel(session=None)
    finally:
        monkeypatch.undo()
        importlib.reload(qt)
        importlib.reload(importlib.import_module("tik_bridge.panel"))


def test_qt_shim_rejects_unknown_forced_api(monkeypatch):
    monkeypatch.setenv("TIK_QT_API", "PyQt4")
    import tik_bridge.qt as qt

    try:
        qt = importlib.reload(qt)
        assert qt.QT_API is None
        with pytest.raises(qt.QtUnavailable, match="PyQt4"):
            qt.require()
    finally:
        monkeypatch.delenv("TIK_QT_API")
        importlib.reload(qt)


def _qt_or_skip():
    if not os.environ.get("QT_QPA_PLATFORM"):
        os.environ["QT_QPA_PLATFORM"] = "offscreen"  # headless: never open a display
    from tik_bridge import qt

    if not qt.available():
        pytest.skip("no working PySide6/PySide2 here")
    app = qt.QtWidgets.QApplication.instance() or qt.QtWidgets.QApplication([])
    return qt, app


def test_panel_smoke(session, project, handler):
    _qt_or_skip()
    from tik_bridge.panel import BUTTONS, TikPanel

    panel = TikPanel(session)
    assert set(panel.buttons) == {b[0] for b in BUTTONS}
    assert panel.context_label.text() == "Untitled scene"
    assert panel.chip_label.text() == project["engine"].chip()
    assert panel.chip_label.text().endswith("No studio")
    assert not panel.buttons["save"].isEnabled()
    assert panel.buttons["send"].isHidden()  # only for work saved on this machine

    # Save New Work, with the dialog answered.
    category_id = project["category"].id
    panel.ask_new_work = lambda: (category_id, "main")
    panel.notes.setPlainText("first pass")
    result = panel.run("new_work")
    assert result.ok
    assert panel.context_label.text() == "anim / Animation / v001, yours"
    assert panel.buttons["save"].isEnabled()
    assert panel.notes_text() == ""

    # Publish, then Save: saved over the same version (decision 0018).
    panel.buttons["publish"].click()
    assert panel.last_result.ok, panel.last_result.message
    handler.modified = True
    panel.buttons["save"].click()
    assert panel.last_result.ok and not panel.last_result.fell_back
    assert panel.context_label.text() == "anim / Animation / v001, yours"

    # Published with no copy of the scene: the panel says Save became Increment Version.
    def extract(folder):
        (folder / "mesh.abc").write_bytes(b"mesh")
        return [("model", folder / "mesh.abc")]

    project["engine"].publish(panel.last_result.work_version.id, extract, "model")
    handler.modified = True
    panel.buttons["save"].click()
    assert panel.last_result.fell_back
    assert panel.status.text().startswith("Save became Increment Version:")
    assert "bold" in panel.status.styleSheet()
    assert panel.context_label.text() == "anim / Animation / v002, yours"

    session.hub_command = None
    panel.run("open_hub")
    assert not panel.last_result.ok
    assert "Could not find the Tik Manager hub" in panel.status.text()
    assert "Animation" in panel.context_label.text()  # a failed action keeps the context

    # Presence: the timer heartbeats, closing the panel clears the note.
    engine = project["engine"]
    work_id = session.context().work_id
    assert panel.heartbeat_timer.isActive()
    assert panel.heartbeat_timer.interval() == int(session.heartbeat_interval * 1000)
    panel.heartbeat()
    assert [p.user for p in engine.store.read_presence(work_id)] == ["arda"]
    panel.close()
    assert engine.store.read_presence(work_id) == []
    assert not panel.heartbeat_timer.isActive()
    panel.deleteLater()


def test_bridge_is_python39_syntax():
    files = sorted(BRIDGE.rglob("*.py"))
    assert len(files) >= 10
    for path in files:
        source = path.read_text(encoding="utf-8")
        tree = ast.parse(source, filename=str(path), feature_version=(3, 9))
        uses_annotations = any(
            isinstance(node, (ast.AnnAssign, ast.arg, ast.FunctionDef))
            and (getattr(node, "annotation", None) or getattr(node, "returns", None))
            for node in ast.walk(tree)
        )
        if uses_annotations:
            assert "from __future__ import annotations" in source, (
                f"{path} has annotations but no `from __future__ import annotations`"
            )


def test_maya_module_file(tmp_path):
    from tik_bridge import maya_setup

    text = maya_setup.module_file_text("C:\\tik\\module", "C:\\tik\\bridge", "C:\\tik\\src")
    assert text.splitlines() == [
        "+ tik_bridge 5.0.0 C:/tik/module",
        "PYTHONPATH+=C:/tik/bridge",
        "PYTHONPATH+=C:/tik/src",
    ]
    written = maya_setup.install_module(str(tmp_path / "modules"))
    content = Path(written).read_text()
    assert content.startswith("+ tik_bridge ")
    assert str(BRIDGE).replace("\\", "/") in content
    assert maya_setup.engine_src_dir() is not None
    module_dir = Path(maya_setup.HERE) / "module" / "scripts" / "userSetup.py"
    assert module_dir.is_file()
    assert (Path(maya_setup.HERE) / "tik_bridge.mod").is_file()


def test_maya_menu_items_are_python():
    from tik_bridge.maya_setup import menu

    assert [label for label, _, _ in menu.ITEMS] == ["Tik Manager", "New Version", "Publish Scene"]
    for _label, image, command in menu.ITEMS:
        assert os.path.isfile(menu.icon_path(image))
        compile(command, "<menu>", "exec")


def test_tik_manager_icons_have_one_origin():
    """Every Tik Manager icon is read from ``tik_bridge.icons``; no copy lives anywhere
    else in the bridge or the hub, so changing one there changes every DCC at once."""
    from pathlib import Path

    from tik_bridge import icons
    from tik_bridge.maya_setup import menu

    origin = Path(icons.FOLDER)
    names = (icons.HUB, icons.NEW_VERSION, icons.PUBLISH)
    for name in names:
        assert (origin / name).is_file()
        assert Path(menu.icon_path(name)) == origin / name
    repo = Path(__file__).resolve().parents[2]
    copies = [
        found
        for top in ("bridge", "hub")
        for name in names
        for found in (repo / top).rglob(name)
        if found.parent != origin
    ]
    assert copies == []
    hub = repo / "hub"
    import sys

    sys.path.insert(0, str(hub))
    try:
        from tik_manager5_hub import icons as hub_icons

        assert Path(hub_icons.path(icons.HUB)) == origin / icons.HUB
    finally:
        sys.path.remove(str(hub))


def test_panel_send_to_studio(session, project, monkeypatch, tmp_path):
    """Local work (TM5-133): the panel says the version is only here and offers Send."""
    _qt_or_skip()
    from tik_bridge.panel import TikPanel

    monkeypatch.setenv("TIK_LOCAL_FILES", str(tmp_path.parent / (tmp_path.name + "-local")))
    project["engine"].set_setting("localization", "policy", "required")
    project["engine"].local.forget_settings()
    panel = TikPanel(session)
    panel.ask_new_work = lambda: (project["category"].id, "main")
    assert panel.run("new_work").ok
    assert panel.status.text().endswith("v001 on this machine (not sent to the studio).")
    assert panel.context_label.text().endswith("on this machine (not sent)")
    assert not panel.buttons["send"].isHidden()
    panel.buttons["send"].click()
    assert panel.last_result.ok, panel.last_result.message
    assert panel.buttons["send"].isHidden()
    assert panel.context_label.text() == "anim / Animation / v001, yours"
    panel.close()
    panel.deleteLater()


def test_panel_refreshes_when_a_save_happens_elsewhere(session, project, handler):
    """A save made from the hub or a script reaches the panel through the engine's
    post-save hooks (TM5-170), with no timer tick."""
    _qt_or_skip()
    from tik_bridge.panel import TikPanel

    panel = TikPanel(session)
    assert panel.context_label.text() == "Untitled scene"
    assert session.new_work(project["category"].id, "main").ok  # not through the panel
    assert panel.context_label.text() == "anim / Animation / v001, yours"
    panel.close()
    assert panel._hook_listener not in session.engine.hooks._listeners
