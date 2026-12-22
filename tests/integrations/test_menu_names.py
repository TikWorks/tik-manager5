"""Blender, Krita, Substance Painter and Mari import the file ``tik dcc install`` writes by its
own name. Called ``tik_manager5`` it hid the engine's package, and every menu tool failed with
"cannot import name '__version__' from 'tik_manager5'"."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from tik_manager5.integrations.detect import DccInstall, Host
from tik_manager5.integrations.install import install, is_installed, uninstall

REPO = Path(__file__).resolve().parents[2]
BRIDGE = REPO / "bridge"
ENGINE = REPO / "src"

#: What the DCC does on start: its folder leads ``sys.path`` and it imports the file by name.
START = """
import importlib, sys
from types import ModuleType
from unittest.mock import MagicMock

folder, name, engine = sys.argv[1:]
bpy = MagicMock()
for kind in ("Operator", "Panel", "Menu"):
    setattr(bpy.types, kind, type(kind, (), {}))
bpy.app.handlers.persistent = lambda function: function
sys.modules["bpy"] = bpy
sys.path[:] = [folder] + [p for p in sys.path if p != engine]
importlib.import_module(name)
from tik_manager5 import __version__
import tik_manager5
print(tik_manager5.__file__)
"""


def _case(dcc: str, tmp_path: Path):
    """The host, the DCC, the folder it imports from and its menu file under ``name``."""
    home = tmp_path / "home"
    host = Host(system="linux", home=home, root=tmp_path / "root", registry=lambda _dcc: [])
    version = "4.2" if dcc == "blender" else ""
    found = DccInstall(dcc, version, tmp_path / dcc, tmp_path, python="3.11")
    folder = {
        "blender": home / ".config/blender/4.2/scripts/addons",
        "krita": home / ".local/share/krita/pykrita",
        "substance": home / "Documents/Adobe/Adobe Substance 3D Painter/python/startup",
        "mari": home / "Mari/Scripts",
    }[dcc]
    suffix = "/__init__.py" if dcc == "krita" else ".py"
    return host, found, folder, lambda name: folder / (name + suffix)


def _make_old(folder: Path, menu_file) -> Path:
    """Turn a fresh install into the one an older Tik Manager wrote."""
    new, old = menu_file("tik_manager5_menu"), menu_file("tik_manager5")
    old.parent.mkdir(parents=True, exist_ok=True)
    new.rename(old)
    if new.name == "__init__.py":
        new.parent.rmdir()
        (folder / "tik_manager5_menu.desktop").rename(folder / "tik_manager5.desktop")
    return old


@pytest.mark.parametrize("dcc", ["blender", "krita", "substance", "mari"])
def test_the_engine_imports_with_the_menu_file_loaded(dcc, tmp_path):
    host, found, folder, menu_file = _case(dcc, tmp_path)
    (action,) = install(host, [dcc], [found], BRIDGE, str(ENGINE))
    assert action.status == "installed", action.note
    assert menu_file("tik_manager5_menu").is_file()
    script = tmp_path / "start.py"
    script.write_text(START)
    done = subprocess.run(
        [sys.executable, str(script), str(folder), "tik_manager5_menu", str(ENGINE)],
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert done.returncode == 0, done.stderr
    assert Path(done.stdout.splitlines()[-1]) == ENGINE / "tik_manager5" / "__init__.py"


@pytest.mark.parametrize("dcc", ["blender", "krita", "substance", "mari"])
def test_an_older_install_is_cleared(dcc, tmp_path):
    host, found, folder, menu_file = _case(dcc, tmp_path)
    install(host, [dcc], [found], BRIDGE, str(ENGINE))
    old = _make_old(folder, menu_file)
    assert is_installed(host, found)  # so the installer's page can take it out

    install(host, [dcc], [found], BRIDGE, str(ENGINE))  # an upgrade
    assert not list(folder.glob("tik_manager5")) and not list(folder.glob("tik_manager5.*"))
    assert menu_file("tik_manager5_menu").is_file() and is_installed(host, found)

    _make_old(folder, menu_file)
    (removed,) = uninstall(host, [dcc], [found], BRIDGE)
    assert removed.status == "removed" and not is_installed(host, found)
    assert not list(folder.glob("tik_manager5*"))

    old.parent.mkdir(parents=True, exist_ok=True)
    old.write_text("# someone else's\n")
    install(host, [dcc], [found], BRIDGE, str(ENGINE))
    uninstall(host, [dcc], [found], BRIDGE)
    assert old.read_text() == "# someone else's\n"


def test_krita_switches_the_old_plugin_off(tmp_path):
    sys.path.insert(0, str(BRIDGE))
    from tik_bridge import krita_setup

    kritarc = tmp_path / "kritarc"
    kritarc.write_text("[python]\nenable_tik_manager5=true\nenable_other=true\n")
    krita_setup.enable(str(kritarc))
    lines = kritarc.read_text().splitlines()
    assert lines == ["[python]", "enable_tik_manager5_menu=true", "enable_other=true"]
