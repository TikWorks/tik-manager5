"""A validator: the scene file has no TODO left (worked example, docs/source/developers_guide.md).

It works on any DCC whose scene is a text file (Maya ASCII, a Nuke script, a USDA layer).
Try it: ``tik plugins test no_todo shot.ma`` (``--fix`` runs its fix too).
"""

from pathlib import Path

from tik_manager5.plugins import Setting, ValidationResult, Validator


class NoTodo(Validator):
    name = "no_todo"  # what categories and workflows list; never change it
    label = "No TODO left"  # what artists read
    dcc = "*"  # every DCC; "maya" would load it only in Maya
    version = "1"  # bump it whenever the behaviour changes (recorded on each publish)
    fast = True  # also runs after every save, as an advisory badge
    settings = {"marker": Setting("TODO", label="Marker", help="The word that must not remain.")}

    def check(self, context):
        marker = context.settings["marker"]
        scene = Path(context.dcc.get_scene_file())
        lines = [line.strip() for line in scene.read_text().splitlines() if marker in line]
        if lines:
            return ValidationResult.failed(f"{marker} is still in the scene.", lines)
        return ValidationResult.ok(f"No {marker} in the scene.")

    def fix(self, context, result):
        marker = context.settings["marker"]
        scene = Path(context.dcc.get_scene_file())
        scene.write_text(scene.read_text().replace(marker, "DONE"))
        return self.check(context)
