"""Unique Names: no two objects share a name. 3ds Max allows it, but Alembic, FBX and USD
exports, and every tool that finds objects by name, then pick the wrong one or rename one
on the way out.

New in TM5. Select picks the objects with shared names; a warning, so the publish goes
on. Fix gives every duplicate after the first a unique name (3ds Max's own
``uniqueName``).
"""

from __future__ import annotations

from tik_bridge.plugins import _max
from tik_manager5.plugins import ValidationResult, Validator


def _shared():
    by_name = {}
    for node in list(_max.rt().objects):
        by_name.setdefault(str(node.name), []).append(node)
    return {name: nodes for name, nodes in by_name.items() if len(nodes) > 1}


class UniqueNames(Validator):
    name = "unique_names"
    fast = True  # runs after every save too (TM5-108)
    label = "Unique Names"
    dcc = "3dsmax"

    def check(self, context):
        shared = _shared()
        if not shared:
            return ValidationResult.ok("Every object has its own name.")
        names = sorted(shared)
        return ValidationResult.warning(
            "%s shared by more than one object: %s"
            % (_max.plural(len(names), "name"), ", ".join(names[:5])),
            items=names,
        )

    def fix(self, context, result):
        rt = _max.rt()
        for name, nodes in _shared().items():
            for node in nodes[1:]:
                node.name = rt.uniqueName(name)
        return self.check(context)

    def select(self, context, result):
        rt = _max.rt()
        wanted = set(result.items)
        nodes = [n for n in list(rt.objects) if str(n.name) in wanted]
        rt.clearSelection()
        if nodes:
            rt.select(nodes)
