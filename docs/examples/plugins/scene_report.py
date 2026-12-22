"""An extension: a Tools menu entry that reports on the open work version (worked
example, docs/source/developers_guide.md). The hub lists it under Tools > Studio and runs it
inside the DCC; ``preview`` makes the hub show what it would say and ask first.
"""

from pathlib import Path

from tik_manager5.plugins import Extension, PluginFailure


class SceneReport(Extension):
    """Count the open scene's lines and TODOs."""

    name = "scene_report"
    label = "Scene Report"
    dcc = "*"
    version = "1"
    menu = "Studio"  # the submenu under Tools; "" puts it at the top
    order = 10  # lower comes first
    needs_work = True  # disabled until the scene is a work version

    def _lines(self, context):
        scene = context.dcc.get_scene_file() if context.dcc else None
        if not scene or not Path(scene).is_file():
            raise PluginFailure("Save the scene first.")
        return Path(scene).read_text().splitlines()

    def preview(self, context):
        return [f"Reads {Path(context.dcc.get_scene_file()).name}; changes nothing."]

    def run(self, context):
        lines = self._lines(context)
        todo = sum("TODO" in line for line in lines)
        scene = context.scene or {}
        work, number = scene.get("work_name", "scene"), int(scene.get("number") or 0)
        return f"{work} v{number:03d}: {len(lines)} lines, {todo} TODO."
