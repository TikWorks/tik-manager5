"""Empty groups: transforms with nothing under them.

Better than TM4: only plain transforms count (a leaf joint, a locator or a constraint
is not an empty group), referenced nodes are left alone, and the message says empty
groups (TM4's said "forbidden nodes").
"""

from __future__ import annotations

from tik_bridge.plugins.maya import _checks
from tik_bridge.plugins.maya._maya import cmds
from tik_manager5.plugins import ValidationResult, Validator


class EmptyGroups(Validator):
    name = "empty_groups"
    fast = True  # runs after every save too (TM5-108)
    label = "Empty Groups"
    dcc = "maya"

    def check(self, context):
        c = cmds()
        # exactType: joints, constraints and other transform kinds are not groups.
        groups = _checks.own(c.ls(exactType="transform", long=True) or [])
        # One ls for the whole DAG, not a listRelatives per group (this runs after every
        # save): a group is full when some path ends under it. allPaths, so a child that
        # is an instance counts under each of its parents.
        full = {p.rsplit("|", 1)[0] for p in c.ls(dag=True, long=True, allPaths=True) or []}
        empty = [
            node
            for node in groups
            # An underworld path ("...->|curve1") is asked about directly.
            if not (c.listRelatives(node, children=True) if "->" in node else node in full)
        ]
        if not empty:
            return ValidationResult.ok("No empty groups.")
        return ValidationResult.failed(
            "%s with nothing under them." % _checks.plural(len(empty), "empty group"),
            items=empty,
        )

    def fix(self, context, result):
        # Deleting a group can empty its parent: run until nothing is left.
        for _ in range(100):
            _checks.delete(result.items)
            result = self.check(context)
            if result.passed:
                break
        return result

    def select(self, context, result):
        _checks.select(result.items)
