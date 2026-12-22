"""``tik_manager4.dcc.blender.utils`` for TM4 plugins (see ``tik_bridge.tm4_helpers``).

One fix over TM4: the fps takes ``fps_base`` into account, so 29.97 and 23.976 read and
write as they are (a whole rate is still an int).

Python 3.9 syntax: this runs inside Blender.
"""

from __future__ import annotations

import contextlib
from functools import wraps

from tik_bridge.handlers.blender import BlenderHandler, _bpy, _kept, override_context

__all__ = [
    "get_override_context",
    "get_ranges",
    "get_scene_fps",
    "get_usd_export_kwargs",
    "keep_scene_settings",
    "set_ranges",
    "set_scene_fps",
]

#: What ``keep_scene_settings`` keeps, by owner under the scene. Put back from the last to
#: the first: the display device decides which view transforms there are.
_SETTINGS = (
    ("display_settings", ("display_device",)),
    (
        "view_settings",
        ("view_transform", "look", "exposure", "gamma", "use_curve_mapping"),
    ),
    (
        "render.ffmpeg",
        (
            "format",
            "use_autosplit",
            "codec",
            "constant_rate_factor",
            "ffmpeg_preset",
            "audio_codec",
        ),
    ),
    # Blender 5.0's media_type decides which file formats there are.
    (
        "render.image_settings",
        ("media_type", "file_format", "color_mode", "color_management"),
    ),
    ("", ("frame_start", "frame_end", "frame_step")),
    (
        "render",
        (
            "resolution_x",
            "resolution_y",
            "resolution_percentage",
            "pixel_aspect_x",
            "pixel_aspect_y",
            "use_border",
            "use_crop_to_border",
            "fps",
            "fps_base",
            "frame_map_old",
            "frame_map_new",
            "use_multiview",
            "views_format",
            "filepath",
            "use_file_extension",
            "use_render_cache",
            "metadata_input",
            "stamp_note_text",
        ),
    ),
)


def keep_scene_settings(func):
    """Decorator: the scene's render, output, color, stamp and frame range settings are
    put back after ``func``."""

    @wraps(func)
    def _keepfunc(*args, **kwargs):
        scene = _bpy().context.scene
        with contextlib.ExitStack() as kept:
            for path, names in _SETTINGS:
                owner = scene
                for part in filter(None, path.split(".")):
                    owner = getattr(owner, part, None)
                if path == "render":  # every "burn this into the image" switch
                    names += tuple(n for n in dir(owner) if n.startswith("use_stamp"))
                kept.enter_context(_kept(owner, *names))
            return func(*args, **kwargs)

    return _keepfunc


def get_ranges():
    """``[start, start, end, end]``: the scene's frame range, ints."""
    scene = _bpy().context.scene
    return [scene.frame_start, scene.frame_start, scene.frame_end, scene.frame_end]


def set_ranges(range_list):
    """Set the scene's frame range from the first and the last of ``range_list``."""
    scene = _bpy().context.scene
    scene.frame_start = int(range_list[0])
    scene.frame_end = int(range_list[-1])


def get_scene_fps():
    """The scene's fps."""
    fps = BlenderHandler().get_fps()
    return int(fps) if fps == int(fps) else fps


def set_scene_fps(fps_value):
    """Set the scene's fps."""
    BlenderHandler().set_fps(fps_value)


def get_override_context(context=None):
    """A context for ``bpy.context.temp_override`` that points at a 3D view or an image
    editor. ``context`` is not used, as in TM4."""
    return override_context()


def get_usd_export_kwargs(
    file_path,
    animation=False,
    uvmaps=True,
    hair=True,
    materials=True,
    mesh_colors=True,
    textures=True,
    export_textures_mode="NEW",
    convert_orientation=True,
    global_up_selection="Y",
):
    """The options for ``bpy.ops.wm.usd_export`` that this Blender version knows."""
    version = tuple(_bpy().app.version)
    options = {
        "filepath": file_path,
        "export_animation": animation,
        "export_uvmaps": uvmaps,
        "export_hair": hair,
        "export_materials": materials,
        "export_mesh_colors": mesh_colors,
    }
    if version >= (4, 2, 0):
        options["convert_orientation"] = convert_orientation
        options["export_global_up_selection"] = global_up_selection
    if version >= (5, 0, 0):  # the mode replaced the switch
        options["export_textures_mode"] = export_textures_mode
    else:
        options["export_textures"] = textures
    return options
