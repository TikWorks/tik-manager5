"""One table of DCCs and declared handler capabilities (TM5-155)."""

from __future__ import annotations

import importlib

import pytest

from tik_bridge.handlers import handler_for, register_handler
from tik_bridge.handlers.base import CAPABILITY_NAMES, DccHandler
from tik_manager5.core import dccs
from tik_manager5.engine.works import dcc_for_file


def _handler_class(spec):
    module, _, name = spec.handler.partition(":")
    return getattr(importlib.import_module(module), name)


@pytest.mark.parametrize("spec", dccs.DCC_SPECS, ids=lambda s: s.id)
def test_each_declaration_is_what_the_handler_implements(spec):
    cls = _handler_class(spec)
    handler = cls.__new__(cls)  # no DCC here: nothing runs in __init__
    assert cls.CAPABILITIES is not None, f"{spec.id} declares no capabilities"
    assert set(cls.CAPABILITIES) <= set(CAPABILITY_NAMES)
    assert set(cls.CAPABILITIES) == set(handler.implemented_capabilities())
    assert cls.name == spec.id or dccs.normalise(cls.name) == spec.id


def test_the_table_answers_names_and_files():
    assert dccs.normalise("Maya") == "maya"
    assert dccs.normalise("Max") == "3dsmax"
    assert dccs.normalise("houdini_fx") == "houdini"
    assert dccs.normalise("substance_painter") == "substance"
    assert dccs.normalise("photoshop cc") == "photoshop"
    assert dccs.normalise("unknown") is None
    assert dccs.display_name("3dsmax") == "3ds Max" and dccs.display_name("zbrush") == "Zbrush"
    # The engine, the hub and the bridge agree, Nuke Indie's .nkind included.
    assert dcc_for_file("comp/shot.nkind") == "nuke"
    assert dcc_for_file("look.hiplc") == "houdini"
    assert dcc_for_file("notes.pdf") == "standalone"
    assert dccs.spec_for_file("a.b/scene") is None


def test_handlers_come_from_the_table_and_can_be_added():
    with pytest.raises(ValueError, match="no Tik Manager handler"):
        handler_for("zbrush")

    class ZBrush(DccHandler):
        name = "zbrush"
        formats = [".zpr"]

    register_handler("ZBrush", ZBrush)
    try:
        assert isinstance(handler_for("zbrush"), ZBrush)
    finally:
        from tik_bridge import handlers

        handlers._REGISTERED.pop("zbrush")
    assert handler_for("standalone").name == "standalone"


def test_every_dcc_menu_comes_from_one_actions_table():
    from tik_bridge import actions
    from tik_bridge.houdini_setup import menu as houdini
    from tik_bridge.maya_setup import menu as maya
    from tik_bridge.nuke_setup import menu as nuke

    labels = [a.label for a in actions.SHELF_ACTIONS]
    assert labels == ["Tik Manager", "New Version", "Publish Scene"]
    assert [i[0] for i in maya.ITEMS] == labels
    assert [i[0] for i in nuke.ITEMS] == labels
    assert [i[1] for i in houdini.ITEMS] == labels
    assert nuke.ITEMS[1][1].endswith("launch.run_action('increment_version')")
    assert nuke.ITEMS[0][2] == "ctrl+alt+shift+T"
    assert actions.maya_hotkey("Ctrl+Alt+Shift+P") == {
        "keyShortcut": "p",
        "ctrlModifier": True,
        "altModifier": True,
        "shiftModifier": True,
    }
    assert actions.blender_keymap("Ctrl+V")["type"] == "V"
    assert actions.parse_hotkey("") is None
    with pytest.raises(ValueError, match="unknown modifier"):
        actions.parse_hotkey("Hyper+T")


class _FakeCmds:
    """Just enough of maya.cmds for the hotkey commands."""

    def __init__(self, hotkey_set, taken=()):
        self.set = hotkey_set
        self.taken = set(taken)
        self.runtime: dict = {}
        self.hotkeys: list = []

    def about(self, batch=False):
        return False

    def hotkeySet(self, query=False, current=False):  # noqa: N802
        return self.set

    def runTimeCommand(self, name, query=False, exists=False, edit=False, delete=False, **kw):  # noqa: N802
        if query:
            return name in self.runtime
        if delete:
            self.runtime.pop(name)
            return None
        self.runtime[name] = kw
        return name

    def nameCommand(self, name, **kw):  # noqa: N802
        return name

    def hotkeyCheck(self, keyString, ctl, alt):  # noqa: N802
        return "Other" if keyString in self.taken else ""

    def hotkey(self, name, **keys):
        self.hotkeys.append((name, keys["keyShortcut"]))


def test_maya_offers_runtime_commands_and_binds_free_keys(monkeypatch):
    import sys
    import types

    from tik_bridge.maya_setup import menu

    def install(fake):
        maya = types.ModuleType("maya")
        maya.cmds = fake
        monkeypatch.setitem(sys.modules, "maya", maya)
        monkeypatch.setitem(sys.modules, "maya.cmds", fake)
        return menu.install_hotkeys()

    locked = _FakeCmds("Maya_Default")
    assert install(locked) == []  # Maya's own set: the commands only
    assert sorted(locked.runtime) == [
        "TikManager5_hub",
        "TikManager5_new_version",
        "TikManager5_publish",
    ]
    assert locked.runtime["TikManager5_publish"]["commandLanguage"] == "python"
    studio = _FakeCmds("Studio", taken={"v"})
    assert install(studio) == ["Ctrl+Alt+Shift+T", "Ctrl+Alt+Shift+P"]  # V is taken
    assert install(studio) == ["Ctrl+Alt+Shift+T", "Ctrl+Alt+Shift+P"]  # again: replaced
