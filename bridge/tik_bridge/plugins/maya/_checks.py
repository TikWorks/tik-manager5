"""What Tik Manager's Maya validators share: which nodes are the artist's to check and
fix, and how a finding reads.

Every check leaves out referenced nodes (their own publish checked them, and a fix
could not stick) and Maya's startup nodes (the default cameras). Findings go in the
result's ``items`` (full node paths) with a one-line message that counts them; the
publish window lists the items, Select picks them.

Python 3.9 syntax: this runs inside Maya. Skipped by the loader (its name starts with ``_``).
"""

from __future__ import annotations

from typing import Iterable, List, Sequence

from tik_bridge.plugins.maya._maya import cmds


def plural(count: int, one: str, many: str = "") -> str:
    return "%d %s" % (count, one if count == 1 else (many or one + "s"))


def short(node: str) -> str:
    return node.rsplit("|", 1)[-1]


def referenced() -> set:
    return set(cmds().ls(referencedNodes=True, long=True) or [])


def startup_nodes() -> set:
    """The default cameras' transforms and shapes, and Maya's default nodes."""
    c = cmds()
    found = set(c.ls(defaultNodes=True, long=True) or [])
    for camera in c.ls(type="camera", long=True) or []:
        if c.camera(camera, query=True, startupCamera=True):
            found.add(camera)
            found.update(c.listRelatives(camera, parent=True, fullPath=True) or [])
    return found


def own(nodes: Iterable[str]) -> List[str]:
    """``nodes`` without referenced and startup nodes, order kept."""
    nodes = list(nodes)
    if not nodes:
        return []  # ls([]) with flags can list the whole scene
    # Filter the candidates only, not every node of every reference (this runs after
    # every save, and referenced rigs hold far more nodes than the candidates).
    skip = set(cmds().ls(nodes, referencedNodes=True, long=True) or []) | startup_nodes()
    return [n for n in nodes if n not in skip]


def own_meshes() -> List[str]:
    """The artist's mesh shapes (full paths), intermediate (deformer input) shapes left out."""
    # noIntermediate in the one ls call, not a getAttr per mesh (this runs after every save).
    return own(cmds().ls(type="mesh", long=True, noIntermediate=True) or [])


def parent_of(shape: str) -> str:
    parents = cmds().listRelatives(shape, parent=True, fullPath=True)
    return parents[0] if parents else shape


def parent_path(node: str) -> str:
    """``parent_of`` read off a full path (no Maya call); asks Maya when the path does not
    hold the parent (a short name, a world node, an underworld node)."""
    if node.startswith("|") and "->" not in node:
        parent = node.rsplit("|", 1)[0]
        if parent:
            return parent
    return parent_of(node)


def delete(nodes: Sequence[str]) -> None:
    """Delete what still exists, unlocking locked nodes first."""
    c = cmds()
    for node in nodes:
        if c.objExists(node):
            if c.lockNode(node, query=True, lock=True)[0]:
                c.lockNode(node, lock=False)
            c.delete(node)


def select(items: Sequence[str]) -> None:
    c = cmds()
    present = [i for i in items if c.objExists(i.split(".", 1)[0])]
    if present:
        c.select(present, replace=True)
    else:
        c.select(clear=True)
