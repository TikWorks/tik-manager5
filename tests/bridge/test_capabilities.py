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
    # Not a DCC of TM5 (decision 0020): imported works keep their name, a .psd is a file.
    assert dccs.normalise("photoshop") is None
    assert dccs.display_name("photoshop") == "Photoshop"
    assert dcc_for_file("paint.psd") == "standalone"
    assert dccs.normalise("unknown") is None
    assert dccs.display_name("3dsmax") == "3ds Max" and dccs.display_name("modo") == "Modo"
    # The engine, the hub and the bridge agree, Nuke Indie's .nkind included.
    assert dcc_for_file("comp/shot.nkind") == "nuke"
    assert dcc_for_file("look.hiplc") == "houdini"
    assert dcc_for_file("notes.pdf") == "standalone"
    assert dccs.spec_for_file("a.b/scene") is None


def test_handlers_come_from_the_table_and_can_be_added():
    with pytest.raises(ValueError, match="no Tik Manager handler"):
        handler_for("modo")

    class Modo(DccHandler):
        name = "modo"
        formats = [".lxo"]

    register_handler("Modo", Modo)
    try:
        assert isinstance(handler_for("modo"), Modo)
    finally:
        from tik_bridge import handlers

        handlers._REGISTERED.pop("modo")
    assert handler_for("standalone").name == "standalone"


def test_every_dcc_menu_comes_from_one_actions_table():
    from tik_bridge import actions
    from tik_bridge.houdini_setup import menu as houdini
    from tik_bridge.maya_setup import menu as maya
    from tik_bridge.nuke_setup import menu as nuke

    labels = [a.label for a in actions.SHELF_ACTIONS]
    assert labels == ["Tik Manager", "New Version", "Publish Scene", "Send to Review"]
    assert [i[0] for i in maya.ITEMS] == labels
    assert [i[0] for i in nuke.ITEMS] == labels
    assert [i[1] for i in houdini.ITEMS] == labels
    assert nuke.ITEMS[1][1].endswith("launch.run_action('increment_version')")
    assert nuke.ITEMS[0][2] == "ctrl+alt+shift+T"
    assert nuke.ITEMS[3][1].endswith("launch.run_action('send_to_review')")
    assert nuke.ITEMS[3][2] == ""  # no default hotkey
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

    def __init__(self, hotkey_set, taken=None):
        self.set = hotkey_set
        # As Maya: keyString -> the bound nameCommand's annotation; Shift is upper case.
        self.taken = dict(taken or {})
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
        return self.taken.get(keyString, "")

    def hotkey(self, name, **keys):
        self.hotkeys.append((name, keys["keyShortcut"]))
        letter = keys["keyShortcut"]
        self.taken[letter.upper() if keys.get("shiftModifier") else letter] = next(
            kw["label"] for n, kw in self.runtime.items() if n + "NameCommand" == name
        )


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
        "TikManager5_send_to_review",
    ]
    assert locked.runtime["TikManager5_publish"]["commandLanguage"] == "python"
    # Ctrl+Alt+Shift+V is the artist's; plain Ctrl+Alt+T is another chord.
    studio = _FakeCmds("Studio", taken={"V": "Artist Tool", "t": "Other"})
    assert install(studio) == ["Ctrl+Alt+Shift+T", "Ctrl+Alt+Shift+P"]  # V is taken
    assert install(studio) == ["Ctrl+Alt+Shift+T", "Ctrl+Alt+Shift+P"]  # again: replaced


def test_maya_drag_and_drop_puts_the_engine_on_this_sessions_path(monkeypatch):
    import sys
    import types

    from tik_bridge import maya_setup
    from tik_bridge.maya_setup import dragAndDropMe, menu

    engine = maya_setup.engine_src_dir()
    assert engine  # the tests run from a TM5 checkout
    cmds = types.SimpleNamespace(confirmDialog=lambda **kw: None)
    maya = types.ModuleType("maya")
    maya.cmds = cmds
    monkeypatch.setitem(sys.modules, "maya", maya)
    monkeypatch.setitem(sys.modules, "maya.cmds", cmds)
    monkeypatch.setattr(maya_setup, "install_module", lambda: "/modules/TikManager5.mod")
    monkeypatch.setattr(menu, "install", lambda: None)
    monkeypatch.setattr(sys, "path", [p for p in sys.path if p != engine])
    dragAndDropMe.onMayaDroppedPythonFile()
    # The new shelf works before the next Maya start, when the .mod file takes over.
    assert engine in sys.path
