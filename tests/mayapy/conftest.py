"""Tik Manager's Maya plugins on real scenes. These run only under ``mayapy``
(``maya.standalone``); everywhere else they are skipped.

Run them with Maya's Python, from the checkout::

    "C:/Program Files/Autodesk/Maya2025/bin/mayapy.exe" -m pytest tests/mayapy -q

(``python -m pip install pytest`` into mayapy once.)
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
for _folder in ("src", "bridge"):
    if str(ROOT / _folder) not in sys.path:
        sys.path.insert(0, str(ROOT / _folder))

try:  # a fake ``maya`` from another test module has no standalone
    import maya.standalone  # noqa: F401

    HAVE_MAYA = hasattr(maya.standalone, "initialize")
except ImportError:
    HAVE_MAYA = False


def pytest_collection_modifyitems(config, items):
    if HAVE_MAYA:
        return
    skip = pytest.mark.skip(reason="needs mayapy (maya.standalone)")
    for item in items:
        if "mayapy" in str(item.fspath):
            item.add_marker(skip)


@pytest.fixture(scope="session")
def maya():
    import maya.standalone

    maya.standalone.initialize(name="python")
    from maya import cmds

    for plugin in ("AbcExport", "AbcImport", "fbxmaya", "mayaUsdPlugin", "stlTranslator"):
        try:
            cmds.loadPlugin(plugin, quiet=True)
        except RuntimeError:
            pass
    yield cmds


@pytest.fixture
def cmds(maya):
    """A new, empty scene."""
    maya.file(new=True, force=True)
    return maya


@pytest.fixture
def registry(maya):
    """Every built-in Maya plugin, loaded the way a publish inside Maya loads them."""
    from tik_bridge.plugins import builtin_folders
    from tik_manager5.plugins import PluginRegistry, load_plugin_folders

    found = PluginRegistry()
    load_plugin_folders(found, builtin_folders("maya"), "maya")
    assert not found.errors, [e.message for e in found.errors]
    return found


@pytest.fixture
def context(maya):
    """``make(**fields)``: a PluginContext with the real Maya handler."""
    from tik_bridge.handlers.maya import MayaHandler
    from tik_manager5.plugins import PluginContext

    def make(**fields):
        fields.setdefault("dcc", MayaHandler())
        fields.setdefault("name", "hero")
        return PluginContext(**fields)

    return make


def run(registry, kind, name, context):
    """Run built-in plugin ``name`` of ``kind`` with its default settings."""
    plugin = registry.get(kind, name, "maya").plugin()
    return plugin, context.with_settings(plugin.default_settings())
