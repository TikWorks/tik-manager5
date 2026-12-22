"""Run by Blender (``shoot_blender.py``): Bolt in a tidy viewport, ready for its picture."""

import math
import sys
from pathlib import Path

import bpy

MODEL = Path(__file__).resolve().parent / "demo" / "robot.fbx"
COLOURS = {
    "body": (0.05, 0.42, 0.45),
    "trim": (0.85, 0.78, 0.64),
    "brass": (0.85, 0.55, 0.2),
    "dark": (0.05, 0.05, 0.07),
    "eye": (0.6, 0.97, 1.0),
    "lamp": (1.0, 0.45, 0.15),
}


def clear() -> None:
    for item in list(bpy.data.objects):
        bpy.data.objects.remove(item)


def fill() -> None:
    clear()
    bpy.ops.import_scene.fbx(filepath=str(MODEL))
    for material in bpy.data.materials:
        for name, colour in COLOURS.items():
            if material.name.startswith(name):
                material.diffuse_color = (*colour, 1)
                material.roughness = 0.35


def frame(aside: float = 0.0) -> None:
    """Look at Bolt; ``aside`` moves the view right, so Bolt stands left of a window."""
    for window in bpy.context.window_manager.windows:
        for area in window.screen.areas:
            if area.type != "VIEW_3D":
                continue
            space = area.spaces.active
            space.shading.type = "SOLID"
            space.shading.light, space.shading.color_type = "STUDIO", "MATERIAL"
            space.shading.show_cavity = True
            space.overlay.show_floor = space.overlay.show_axis_x = space.overlay.show_axis_y = False
            space.overlay.show_extras = space.overlay.show_relationship_lines = False
            view = space.region_3d
            view.view_perspective = "PERSP"
            view.view_location = (0.927 * aside, -0.375 * aside, 1.25)
            view.view_distance = 6.0
            view.view_rotation = (
                __import__("mathutils")
                .Euler((math.radians(80), 0, math.radians(-22)))
                .to_quaternion()
            )
    bpy.ops.object.select_all(action="DESELECT")


def start():
    if "--empty" not in sys.argv:
        fill()
    frame()
    print("SCENE READY", flush=True)


def orders():
    """Run what ``shoot_blender.py`` asks for (a new scene, another frame rate)."""
    order = Path(sys.argv[-1])
    if order.suffix == ".order" and order.exists():
        code = order.read_text(encoding="utf-8")
        order.unlink()
        exec(code, globals())  # noqa: S102 - our own script's lines
    return 0.2


if __name__ == "__main__":
    # As a module of its own: opening a file in Blender empties the script it was started with.
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import blender_scene

    bpy.context.preferences.view.show_splash = False
    bpy.context.preferences.view.ui_scale = 1.15
    bpy.app.timers.register(blender_scene.start, first_interval=1.5)
    bpy.app.timers.register(blender_scene.orders, first_interval=2.0, persistent=True)
