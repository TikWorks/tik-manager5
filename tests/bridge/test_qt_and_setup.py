"""Qt shim import safety, Python 3.9 syntax of the bridge, and the Maya setup."""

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
    finally:
        monkeypatch.undo()
        importlib.reload(qt)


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

    assert [label for label, _, _ in menu.ITEMS] == [
        "Tik Manager",
        "New Version",
        "Publish Scene",
        "Send to Review",
    ]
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
    names = (icons.HUB, icons.NEW_VERSION, icons.PUBLISH, icons.REVIEW)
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
