"""Tik Manager 5 for Blender: a sidebar panel and a top-bar menu, from TM4's ``tik_4_init.py``.

Install with ``tik_bridge.blender_setup.install_addon()`` (it fills in
``TIK_PATHS``), or set ``TIK_BRIDGE_PATH`` to the ``bridge`` folder, then
enable the add-on. The panel lives in the 3D View sidebar (N), "Tik" tab.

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
    "description": "Save, increment, start and publish Tik Manager works.",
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


def _report(operator, level_message):
    level, message = level_message
    operator.report({level}, message)
    return {"FINISHED"} if level != "ERROR" else {"CANCELLED"}


class TIK_OT_action(bpy.types.Operator):
    """Run a Tik Manager action on the open file"""

    bl_idname = "tik.action"
    bl_label = "Tik Manager Action"

    # Blender reads properties from ``__annotations__``; set it directly so the
    # file needs no annotation syntax (and no PEP 563 string annotations).
    __annotations__ = {
        "action": bpy.props.EnumProperty(
            items=[
                ("save", "Save", "Save over the open work version"),
                (
                    "increment_version",
                    "Increment Version",
                    "Save the next work version of this work",
                ),
                ("publish", "Publish Scene", "Publish the open work version"),
                ("open_hub", "Hub", "Open the Tik Manager hub"),
            ]
        )
    }

    def execute(self, context):
        notes = context.window_manager.tik_notes
        result = _report(self, _actions().run(self.action, notes))
        if result == {"FINISHED"} and self.action != "open_hub":
            context.window_manager.tik_notes = ""
        return result


def _category_items(self, context):
    items = _actions().category_items()
    # Blender keeps only references to the strings: hold them on the class.
    TIK_OT_new_work._items = items or [("", "No task categories in this project", "")]
    return TIK_OT_new_work._items


class TIK_OT_new_work(bpy.types.Operator):
    """Start a new work in a category from the open file"""

    bl_idname = "tik.new_work"
    bl_label = "Save New Work"

    _items = []
    __annotations__ = {
        "category": bpy.props.EnumProperty(name="Category", items=_category_items),
        "work_name": bpy.props.StringProperty(name="Name", default="main"),
    }

    def invoke(self, context, event):
        return context.window_manager.invoke_props_dialog(self)

    def execute(self, context):
        notes = context.window_manager.tik_notes
        return _report(self, _actions().new_work(self.category, self.work_name, notes))


class TIK_OT_refresh(bpy.types.Operator):
    """Read where the open file sits in the project again"""

    bl_idname = "tik.refresh"
    bl_label = "Refresh"

    def execute(self, context):
        _actions().refresh()
        return {"FINISHED"}


class TIK_OT_qt_panel(bpy.types.Operator):
    """Open the Qt panel in its own window (needs PySide in Blender's Python)"""

    bl_idname = "tik.qt_panel"
    bl_label = "Qt Panel"

    def execute(self, context):
        return _report(self, _actions().show_qt_panel())


def _draw_actions(layout):
    layout.operator("tik.action", text="Save").action = "save"
    layout.operator("tik.action", text="Increment Version").action = "increment_version"
    layout.operator("tik.new_work", text="Save New Work")
    layout.operator("tik.action", text="Publish Scene").action = "publish"
    layout.operator("tik.action", text="Hub").action = "open_hub"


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
        layout.prop(context.window_manager, "tik_notes", text="")
        _draw_actions(layout.column(align=True))


class TIK_MT_menu(bpy.types.Menu):
    bl_label = "Tik Manager"
    bl_idname = "TIK_MT_menu"

    def draw(self, context):
        _draw_actions(self.layout)
        self.layout.separator()
        self.layout.operator("tik.qt_panel")


def _menu_func(self, context):
    self.layout.menu(TIK_MT_menu.bl_idname)


@bpy.app.handlers.persistent
def _on_load(*_args):
    try:
        _actions().refresh()
    except Exception as exc:  # never break file loading
        print("Tik Manager: %s" % exc)


CLASSES = (
    TIK_OT_action,
    TIK_OT_new_work,
    TIK_OT_refresh,
    TIK_OT_qt_panel,
    TIK_PT_panel,
    TIK_MT_menu,
)


def register():
    bpy.types.WindowManager.tik_notes = bpy.props.StringProperty(
        name="Notes", description="Notes for this work version or publish version"
    )
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    bpy.types.TOPBAR_MT_editor_menus.append(_menu_func)
    bpy.app.handlers.load_post.append(_on_load)
    bpy.app.handlers.save_post.append(_on_load)


def unregister():
    for handlers in (bpy.app.handlers.load_post, bpy.app.handlers.save_post):
        if _on_load in handlers:
            handlers.remove(_on_load)
    bpy.types.TOPBAR_MT_editor_menus.remove(_menu_func)
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
    del bpy.types.WindowManager.tik_notes


if __name__ == "__main__":
    register()
