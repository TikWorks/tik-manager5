"""FBX of the scene (TM4's ``extract/fbx.py`` and ``dcc/maya/fbx_utility.py``).

Per category, as TM4: Model drops animation, skins, blend shapes, cameras, lights and
audio; Rig keeps skins and blend shapes; Animation, Layout and Lighting keep animation
(Layout and Lighting with cameras and lights); Fx bakes; other categories use the FBX
defaults below.

Fixed from TM4: the artist's FBX export options are pushed and popped around the export
(TM4 reset them for good); Layout and Lighting read their own settings (TM4 sent ``None``
for options their groups did not declare, and Lighting read Layout's); the bake step is
called what it is, a frame step (TM4 passed "sub steps" to it); a missing fbxmaya plugin
skips this extractor; the current frame and the timeline are put back.

Python 3.9 syntax: this runs inside Maya.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List

from tik_bridge.plugins.maya import _extract, _maya
from tik_manager5.plugins.api import ExtractedElement, Extractor, PluginContext
from tik_manager5.plugins.settings import Setting

#: Option -> ``FBXProperty`` path. ``"{}"``-quoted ones take strings.
EXPORT_PROPERTIES = {
    "smoothing_groups": "Export|IncludeGrp|Geometry|SmoothingGroups",
    "split_per_vertex_normals": "Export|IncludeGrp|Geometry|expHardEdges",
    "tangents_and_binormals": "Export|IncludeGrp|Geometry|TangentsandBinormals",
    "smooth_mesh": "Export|IncludeGrp|Geometry|SmoothMesh",
    "selection_sets": "Export|IncludeGrp|Geometry|SelectionSet",
    "convert_to_null_objects": "Export|IncludeGrp|PivotToNulls",
    "preserve_instances": "Export|IncludeGrp|Geometry|Instances",
    "referenced_assets_content": "Export|IncludeGrp|Geometry|ContainerObjects",
    "triangulate": "Export|IncludeGrp|Geometry|Triangulate",
    "convert_nurbs_surface_to": "Export|IncludeGrp|Geometry|GeometryNurbsSurfaceAs",
    "animation": "Export|IncludeGrp|Animation",
    "use_scene_name": "Export|IncludeGrp|Animation|ExtraGrp|UseSceneName",
    "remove_single_key": "Export|IncludeGrp|Animation|ExtraGrp|RemoveSingleKey",
    "quaternion_interpolation_mode": "Export|IncludeGrp|Animation|ExtraGrp|Quaternion",
    "bake_animation": "Export|IncludeGrp|Animation|BakeComplexAnimation",
    "bake_start": "Export|IncludeGrp|Animation|BakeComplexAnimation|BakeFrameStart",
    "bake_end": "Export|IncludeGrp|Animation|BakeComplexAnimation|BakeFrameEnd",
    "bake_step": "Export|IncludeGrp|Animation|BakeComplexAnimation|BakeFrameStep",
    "bake_resample_all": "Export|IncludeGrp|Animation|BakeComplexAnimation|ResampleAnimationCurves",
    "hide_complex_animation_warning": (
        "Export|IncludeGrp|Animation|BakeComplexAnimation|HideComplexAnimationBakedWarning"
    ),
    "deformed_models": "Export|IncludeGrp|Animation|Deformation",
    "skins": "Export|IncludeGrp|Animation|Deformation|Skins",
    "blend_shapes": "Export|IncludeGrp|Animation|Deformation|Shape",
    "curve_filters": "Export|IncludeGrp|Animation|CurveFilter",
    "geometry_cache": "Export|IncludeGrp|Animation|PointCache",
    "geometry_cache_set": "Export|IncludeGrp|Animation|PointCache|SelectionSetNameAsPointCache",
    "constraints": "Export|IncludeGrp|Animation|ConstraintsGrp|Constraint",
    "skeleton_definitions": "Export|IncludeGrp|Animation|ConstraintsGrp|Character",
    "cameras": "Export|IncludeGrp|CameraGrp|Camera",
    "lights": "Export|IncludeGrp|LightGrp|Light",
    "audio": "Export|IncludeGrp|Audio",
    "embed_media": "Export|IncludeGrp|EmbedTextureGrp|EmbedTexture",
    "include_children": "Export|IncludeGrp|InputConnectionsGrp|IncludeChildren",
    "input_connections": "Export|IncludeGrp|InputConnectionsGrp|InputConnections",
    "automatic_scale_factor": "Export|AdvOptGrp|UnitsGrp|DynamicScaleConversion",
    "up_axis": "Export|AdvOptGrp|AxisConvGrp|UpAxis",
    "show_warning_manager": "Export|AdvOptGrp|UI|ShowWarningsManager",
    "generate_log_data": "Export|AdvOptGrp|UI|GenerateLogData",
    "animation_only": "Export|IncludeGrp|Geometry|AnimationOnly",
    "blind_data": "Export|IncludeGrp|Geometry|BlindData",
    "bind_pose": "Export|IncludeGrp|BindPose",
}

#: TM4's ``fbx_utility.save`` defaults: every export starts from these.
DEFAULT_OPTIONS: Dict[str, Any] = {
    "smoothing_groups": False,
    "split_per_vertex_normals": False,
    "tangents_and_binormals": False,
    "smooth_mesh": True,
    "selection_sets": False,
    "convert_to_null_objects": False,
    "preserve_instances": False,
    "referenced_assets_content": True,
    "triangulate": False,
    "convert_nurbs_surface_to": "NURBS",
    "animation": True,
    "use_scene_name": False,
    "remove_single_key": False,
    "quaternion_interpolation_mode": "Resample As Euler Interpolation",
    "bake_animation": False,
    "bake_start": 0,
    "bake_end": 200,
    "bake_step": 1,
    "bake_resample_all": False,
    "hide_complex_animation_warning": True,
    "deformed_models": True,
    "skins": True,
    "blend_shapes": True,
    "curve_filters": False,
    "geometry_cache": False,
    "geometry_cache_set": " ",
    "constraints": False,
    "skeleton_definitions": False,
    "cameras": True,
    "lights": True,
    "audio": True,
    "embed_media": False,
    "include_children": True,
    "input_connections": True,
    "automatic_scale_factor": True,
    "up_axis": "Y",
    "show_warning_manager": False,
    "generate_log_data": False,
    "animation_only": False,
    "blind_data": True,
    "bind_pose": True,
}

_NO_EXTRAS = {"cameras": False, "lights": False, "audio": False}


def _frames() -> Dict[str, Any]:
    return {
        "start_frame": Setting(
            None,
            type="float",
            label="Start Frame",
            help="Empty: the timeline's start.",
            from_metadata="start_frame",
        ),
        "end_frame": Setting(
            None,
            type="float",
            label="End Frame",
            help="Empty: the timeline's end.",
            from_metadata="end_frame",
        ),
    }


def _animation_group() -> Dict[str, Any]:
    group = _frames()
    group.update(
        {
            "bake_step": Setting(1, type="int", label="Bake Step", help="Bake every Nth frame."),
            "bake_animation": Setting(False, type="bool", label="Bake Animation"),
            "bake_resample_all": Setting(False, type="bool", label="Bake Resample All"),
            "animation_only": Setting(
                False, type="bool", label="Animation Only", help="Export only the animation data"
            ),
        }
    )
    return group


#: Category -> its settings group. Names match TM4's category_definitions.json.
CATEGORY_SETTINGS: Dict[str, Dict[str, Any]] = {
    "Animation": _animation_group(),
    "Layout": _animation_group(),
    "Fx": dict(
        _frames(),
        bake_step=Setting(1, type="int", label="Bake Step", help="Bake every Nth frame."),
        geometry_cache=Setting(False, type="bool", label="Geometry Cache"),
        geometry_cache_set=Setting(" ", type="str", label="Geometry Cache Set"),
    ),
    "Lighting": _frames(),
}


class Fbx(Extractor):
    """Write the scene to FBX with options chosen by the work's category."""

    name = "fbx"
    label = "FBX"
    dcc = "maya"
    role = "fbx"
    extensions = (".fbx",)
    uses_publish_version = False
    settings = CATEGORY_SETTINGS

    def default_settings(self) -> Dict[str, Any]:
        return _extract.fill_frame_defaults(super().default_settings())

    def options(self, context: PluginContext) -> Dict[str, Any]:
        """Every FBX export option for ``context.category`` (TM4's per-category ``save``)."""
        options = dict(DEFAULT_OPTIONS)
        category = context.category
        if category == "Model":
            options.update(
                _NO_EXTRAS, animation=False, skins=False, blend_shapes=False, audio=False
            )
        elif category == "Rig":
            options.update(_NO_EXTRAS, animation=False, skins=True, blend_shapes=True)
        elif category in ("Animation", "Layout", "Lighting"):
            values = _extract.category_settings(self, context, category)
            start, end = _extract.frame_range(values)
            options.update(
                animation=True,
                animation_only=bool(values.get("animation_only", False)),
                bake_animation=bool(values.get("bake_animation", False)),
                bake_start=start,
                bake_end=end,
                bake_step=_extract.sub_steps(values, "bake_step"),
                bake_resample_all=bool(values.get("bake_resample_all", False)),
                audio=True,
            )
            if category != "Animation":
                options.update(cameras=True, lights=True)
        elif category == "Fx":
            values = _extract.category_settings(self, context, category)
            start, end = _extract.frame_range(values)
            options.update(
                _NO_EXTRAS,
                animation=True,
                animation_only=False,
                bake_animation=True,
                bake_start=start,
                bake_end=end,
                bake_step=_extract.sub_steps(values, "bake_step"),
                bake_resample_all=True,
                geometry_cache=bool(values.get("geometry_cache", False)),
                geometry_cache_set=str(values.get("geometry_cache_set") or " "),
            )
        return options

    def extract(self, output_dir: Path, context: PluginContext) -> List[ExtractedElement]:
        _extract.ensure_plugin("fbxmaya", self.label)
        target = _extract.output_file(self, output_dir, context, ".fbx")
        commands = export_commands(self.options(context), target)
        mel = _maya.mel()
        with _extract.keep_time():
            mel.eval("FBXPushSettings;")
            try:
                for command in commands:
                    mel.eval(command)
            except RuntimeError as exc:
                raise _extract.failure(self.label, exc) from exc
            finally:
                mel.eval("FBXPopSettings;")
        return [self.element(target)]


def mel_value(value: Any) -> str:
    """An FBXProperty value: ``true``/``false``, a number or a quoted string."""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        return "%g" % value
    return '"%s"' % str(value).replace('"', '\\"')


def export_commands(options: Dict[str, Any], path: Path, selected: bool = False) -> List[str]:
    """The MEL lines of one export: reset, every option, then ``FBXExport``."""
    lines = ["FBXResetExport;"]
    for key, value in options.items():
        prop = EXPORT_PROPERTIES.get(key)
        if prop is not None:
            lines.append("FBXProperty %s -v %s;" % (prop, mel_value(value)))
    lines.append("FBXExport -f %s%s;" % (_extract.mel_path(path), " -s" if selected else ""))
    return lines
