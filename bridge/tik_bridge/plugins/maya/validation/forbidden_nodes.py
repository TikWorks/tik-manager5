"""Forbidden nodes: node types a publish must not carry (TM4: polyBlindData, unknown,
blindDataTemplate).

Better than TM4: the node types are a setting the studio can change per project, and a
referenced forbidden node is reported but never deleted from here (fix it upstream).
"""

from __future__ import annotations

from tik_bridge.plugins.maya import _checks
from tik_bridge.plugins.maya._maya import cmds
from tik_manager5.plugins import Setting, ValidationResult, Validator


class ForbiddenNodes(Validator):
    name = "forbidden_nodes"
    fast = True  # runs after every save too (TM5-108)
    label = "Forbidden Nodes"
    dcc = "maya"
    settings = {
        "node_types": Setting(
            ["polyBlindData", "unknown", "blindDataTemplate"],
            type="list",
            label="Forbidden node types",
        )
    }

    def _found(self, context):
        c = cmds()
        found = {}  # an ordered set: first-seen order, no list scan per node
        for kind in context.settings.get("node_types") or []:
            try:
                nodes = c.ls(type=kind, long=True) or []
            except RuntimeError:  # the type is unknown without its plug-in
                continue
            found.update(dict.fromkeys(nodes))
        return list(found)

    def check(self, context):
        found = self._found(context)
        if not found:
            return ValidationResult.ok("No forbidden nodes.")
        upstream = _checks.referenced()
        message = "%s (%s)." % (
            _checks.plural(len(found), "forbidden node"),
            ", ".join(sorted({cmds().nodeType(n) for n in found})),
        )
        if any(n in upstream for n in found):
            message += " Referenced ones must be fixed in their own publish."
        return ValidationResult.failed(message, items=found)

    def fix(self, context, result):
        upstream = _checks.referenced()
        _checks.delete([n for n in result.items if n not in upstream])
        return self.check(context)

    def select(self, context, result):
        _checks.select(result.items)
