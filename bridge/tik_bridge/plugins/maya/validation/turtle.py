"""Turtle: no Turtle render nodes, which break scenes on machines without Turtle.

Better than TM4: Fix says when the Turtle plugin cannot be unloaded, and the check
finds the nodes by type as well as by TM4's fixed names.
"""

from __future__ import annotations

from tik_bridge.plugins.maya import _checks
from tik_bridge.plugins.maya._maya import cmds
from tik_manager5.plugins import ValidationResult, Validator

TURTLE_NODES = (
    "TurtleDefaultBakeLayer",
    "TurtleBakeLayerManager",
    "TurtleRenderOptions",
    "TurtleUIOptions",
)
TURTLE_TYPES = ("ilrBakeLayer", "ilrBakeLayerManager", "ilrOptionsNode", "ilrUIOptionsNode")


def turtle_nodes():
    c = cmds()
    found = dict.fromkeys(c.ls(list(TURTLE_NODES), long=True) or [])  # an ordered set
    # Only types Maya knows now: asked for one of a plug-in that is not loaded, it prints a
    # warning after every save, whatever is caught here.
    known = set(c.allNodeTypes() or []).intersection(TURTLE_TYPES)
    for kind in sorted(known):
        found.update(dict.fromkeys(c.ls(type=kind, long=True) or []))
    return list(found)


class Turtle(Validator):
    name = "turtle"
    fast = True  # runs after every save too (TM5-108)
    label = "Turtle Nodes"
    dcc = "maya"

    def check(self, context):
        found = turtle_nodes()
        if not found:
            return ValidationResult.ok("No Turtle nodes.")
        return ValidationResult.failed(
            "%s in the scene." % _checks.plural(len(found), "Turtle node"), items=found
        )

    def fix(self, context, result):
        c = cmds()
        _checks.delete(turtle_nodes())
        if c.pluginInfo("Turtle", query=True, loaded=True):
            try:
                c.unloadPlugin("Turtle", force=True)
            except RuntimeError as exc:
                fixed = self.check(context)
                if fixed.passed:
                    return ValidationResult.warning(
                        "Turtle nodes deleted; the plugin stays loaded: %s" % exc
                    )
                return fixed
        return self.check(context)

    def select(self, context, result):
        _checks.select(result.items)
