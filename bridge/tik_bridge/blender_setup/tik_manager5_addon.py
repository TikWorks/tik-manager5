"""Tik Manager 5 for Blender: a top-bar menu and a sidebar panel, from TM4's ``tik_4_init.py``.

TM4's three tools: **Tik Manager** opens the hub attached to this Blender, **New
Version** and **Publish Scene** open only the hub's New Version dialog or Publish
window for the open file (a script can pass ``notes`` to run them without it), and **Send
to Review** opens the hub's dialog of that name. The panel (3D View sidebar, "Tik" tab)
also shows where the open file sits in the project.

Install with ``tik_bridge.blender_setup.install_addon()`` (it fills in
``TIK_PATHS``), or set ``TIK_BRIDGE_PATH`` to the ``bridge`` folder, then
enable the add-on.

Python 3.9 syntax.
"""

import os
import sys

import bpy

bl_info = {
    "name": "Tik Manager 5",
    "author": "Arda Kutlu",
    "version": (5, 0, 0),
    "blender": (3, 0, 0),
    "location": "View3D > Sidebar > Tik; Top bar > Tik Manager",
    "description": "Tik Manager hub, New Version, Publish Scene and Send to Review.",
    "category": "System",
}

TIK_PATHS = []  # filled in by tik_bridge.blender_setup.install_addon


def _add_paths():
    paths = list(TIK_PATHS)
    env = os.environ.get("TIK_BRIDGE_PATH")
    if env:
        paths.extend(p for p in env.split(os.pathsep) if p)
    for path in paths:
        if path and path not in sys.path:
            sys.path.append(path)


_add_paths()


def _actions():
    from tik_bridge.blender_setup import actions

    return actions


def _launch():
    from tik_bridge.blender_setup import launch

    return launch


def _report(operator, level_message):
    level, message = level_message
    if message:
        operator.report({level}, message)
    return {"FINISHED"} if level != "ERROR" else {"CANCELLED"}


class TIK_OT_hub(bpy.types.Operator):
    """Open the Tik Manager hub attached to this Blender"""

    bl_idname = "tik.hub"
    bl_label = "Tik Manager"

    def execute(self, context):
        launch = _launch()
        return _report(self, launch.report(launch.show_hub))


def _notes():
    """The operators' notes property. Blender reads properties from each class's own
    ``__annotations__``; it is set directly so the file needs no annotation syntax (and
    no PEP 563 string annotations)."""
    return {
        "notes": bpy.props.StringProperty(name="Notes", description="What changed in this version")
    }


class _NotesOperator:
    """New Version and Publish Scene: the hub's dialog for them; given ``notes`` (from a
    script), they run without it."""

    action = ""

    def execute(self, context):
        launch = _launch()
        notes = self.notes or None
        result = _report(self, launch.report(lambda: launch.run_action(self.action, notes)))
        _actions().refresh()
        return result


class TIK_OT_new_version(_NotesOperator, bpy.types.Operator):
    """Save the next work version of the open work"""

    bl_idname = "tik.new_version"
    bl_label = "New Version"
    action = "increment_version"
    __annotations__ = _notes()


class TIK_OT_publish(_NotesOperator, bpy.types.Operator):
    """Publish the open work version"""

    bl_idname = "tik.publish"
    bl_label = "Publish Scene"
    action = "publish"
    __annotations__ = _notes()


class TIK_OT_send_to_review(bpy.types.Operator):
    """Send the open work version for review"""

    bl_idname = "tik.send_to_review"
    bl_label = "Send to Review"

    def execute(self, context):
        launch = _launch()
        return _report(self, launch.report(lambda: launch.run_action("send_to_review", None)))


class TIK_OT_refresh(bpy.types.Operator):
    """Read where the open file sits in the project again"""

    bl_idname = "tik.refresh"
    bl_label = "Refresh"

    def execute(self, context):
        _actions().refresh()
        return {"FINISHED"}


def _draw_actions(layout):
    layout.operator("tik.hub", text="Tik Manager")
    layout.operator("tik.new_version", text="New Version")
    layout.operator("tik.publish", text="Publish Scene")
    layout.operator("tik.send_to_review", text="Send to Review")


class TIK_PT_panel(bpy.types.Panel):
    bl_label = "Tik Manager"
    bl_idname = "TIK_PT_panel"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Tik"

    def draw(self, context):
        layout = self.layout
        row = layout.row()
        row.label(text=_actions().context_label())
        row.operator("tik.refresh", text="", icon="FILE_REFRESH")
        _draw_actions(layout.column(align=True))


class TIK_MT_menu(bpy.types.Menu):
    bl_label = "Tik Manager"
    bl_idname = "TIK_MT_menu"

    def draw(self, context):
        _draw_actions(self.layout)


def _menu_func(self, context):
    self.layout.menu(TIK_MT_menu.bl_idname)


@bpy.app.handlers.persistent
def _on_file_event(*_args):
    """After every save: re-read the context, tell the hub."""
    try:
        _actions().refresh()
        _launch().notify()
    except Exception as exc:  # never break loading or saving
        print("Tik Manager: %s" % exc)


@bpy.app.handlers.persistent
def _on_load(*_args):
    """After every load (new files too): the open file is another one, so the ingests held
    for the one before are dropped; then as after a save."""
    try:
        _launch().scene_replaced()
    except Exception as exc:  # never break loading
        print("Tik Manager: %s" % exc)
    _on_file_event()


CLASSES = (
    TIK_OT_hub,
    TIK_OT_new_version,
    TIK_OT_publish,
    TIK_OT_send_to_review,
    TIK_OT_refresh,
    TIK_PT_panel,
    TIK_MT_menu,
)


#: The keymap items this add-on added, removed again on unregister.
_KEYMAPS = []
#: Which operator each action of ``tik_bridge.actions`` runs.
_OPERATORS = {
    "hub": "tik.hub",
    "new_version": "tik.new_version",
    "publish": "tik.publish",
    "send_to_review": "tik.send_to_review",
}


def _register_hotkeys():
    """The default hotkeys of ``tik_bridge.actions`` (Ctrl+Alt+Shift+T, V, P) in the add-on
    keyconfig, so a user keymap still wins and Preferences > Keymap can change them."""
    keyconfig = bpy.context.window_manager.keyconfigs.addon
    if keyconfig is None:  # background mode has no keyconfigs
        return
    from tik_bridge import actions

    keymap = keyconfig.keymaps.new(name="Window", space_type="EMPTY")
    for action in actions.SHELF_ACTIONS:
        keys = actions.blender_keymap(action.hotkey)
        operator = _OPERATORS.get(action.key)
        if keys is None or operator is None:
            continue
        _KEYMAPS.append((keymap, keymap.keymap_items.new(operator, **keys)))


def _attach_on_start():
    try:
        _launch().ATTACH.attach_on_start()
    except Exception as exc:  # Blender starts; the hub stays on its own
        print("Tik Manager: could not attach to the hub: %s" % exc)
    return None  # once


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    bpy.types.TOPBAR_MT_editor_menus.append(_menu_func)
    bpy.app.handlers.load_post.append(_on_load)
    bpy.app.handlers.save_post.append(_on_file_event)
    # Launched from the hub (TM5-174): serve it once Blender is up, so it attaches here.
    # Persistent: the hub starts Blender on a scene, and loading it drops other timers.
    bpy.app.timers.register(_attach_on_start, first_interval=1.0, persistent=True)
    try:
        _register_hotkeys()
    except Exception as exc:  # the menu works without hotkeys
        print("Tik Manager: could not add the hotkeys: %s" % exc)


def unregister():
    while _KEYMAPS:
        keymap, item = _KEYMAPS.pop()
        keymap.keymap_items.remove(item)
    for handlers, handler in (
        (bpy.app.handlers.load_post, _on_load),
        (bpy.app.handlers.save_post, _on_file_event),
    ):
        if handler in handlers:
            handlers.remove(handler)
    bpy.types.TOPBAR_MT_editor_menus.remove(_menu_func)
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)


if __name__ == "__main__":
    register()
