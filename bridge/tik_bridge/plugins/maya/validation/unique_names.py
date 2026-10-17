"""Unique names: no two DAG nodes share a short name.

Better than TM4: referenced nodes (renaming them cannot stick) and namespaced nodes from
an ingest are left out, and Fix renames the deepest nodes first so the paths it holds
stay valid while it works.
"""

from __future__ import annotations

from tik_bridge.plugins.maya import _checks
from tik_bridge.plugins.maya._maya import cmds, unique_name
from tik_manager5.plugins import ValidationResult, Validator


class UniqueNames(Validator):
    name = "unique_names"
    fast = True  # runs after every save too (TM5-108)
    label = "Unique Names"
    dcc = "maya"

    def _clashing(self):
        # ``ls`` gives a path only to a node whose short name is not unique.
        c = cmds()
        clashing = [n for n in c.ls(dag=True) or [] if "|" in n]
        return [
            n for n in _checks.own(c.ls(clashing, long=True) or []) if ":" not in _checks.short(n)
        ]

    def check(self, context):
        clashing = self._clashing()
        if not clashing:
            return ValidationResult.ok("Every name is unique.")
        names = sorted({_checks.short(n) for n in clashing})
        return ValidationResult.failed(
            "%s used more than once: %s."
            % (_checks.plural(len(names), "name is", "names are"), ", ".join(names[:10])),
            items=clashing,
        )

    def fix(self, context, result):
        c = cmds()
        # Deepest first: renaming a parent would change the paths of its children.
        for node in sorted(result.items, key=lambda n: n.count("|"), reverse=True):
            if c.objExists(node):
                c.rename(node, unique_name(_checks.short(node)))
        return self.check(context)

    def select(self, context, result):
        _checks.select(result.items)
