"""Shape Author's working files and packs in Tik Manager.

Shape Author (tikworks' ``tik.tools.shape_author``) never imports a pipeline: it
loads plugins from ``TIK_SHAPE_AUTHOR_PLUGIN_PATH``, which the Trigger Maya module
appends to, and this module's :func:`register` (run by that plugin) hands it a
**store**: the working file kept as an ordinary Tik Manager work of the
``shape_author`` tool, each version one ``.usda`` file Shape Author writes itself
(``tik_bridge.documents``; Open from, Save New Work, New Version), whose Publish is one
publish with two elements, the working file (``shapes``) and the pack (``pack``),
which the morph action picks. Shape Author also poses on a rig publish's ``joints``
element (:meth:`TikManagerStore.pick_joints`).

It goes through Trigger's Tik Manager provider, so a work starts where the open
Maya scene's work is (the asset task's category), never a category of its own.

Python 3.9 syntax: this runs inside Maya.
"""

from __future__ import annotations

import os
import shutil
import tempfile

#: The data kind, as tik.trigger.core.kinds names it.
WORKING_KIND = "shape_author"
EXTENSIONS = [".usda"]
#: The publish's elements: the working file (its entry) and the pack.
SHAPES_ROLE = "shapes"
PACK_ROLE = "pack"
#: The rig publish's element Trigger's Shape Joints action writes (``joints``, or
#: ``joints_<mesh>`` for several meshes).
JOINTS_ROLE = "joints"


def _vcs():
    """Trigger's Tik Manager provider (registered when Trigger has not yet)."""
    from tik.trigger import vcs

    from tik_bridge.trigger3_setup import provider

    if provider.PROVIDER_NAME not in vcs.provider_names():
        provider.register()
    active = vcs.active()
    if active is None:
        raise LookupError("Tik Manager is not available here (no project)")
    return active


def _parse(ref: str):
    from tik.trigger.core import references

    return references.parse(ref)


def _path_of(active, ref: str) -> str:
    resolved = active.resolve(_parse(ref))
    return str(getattr(resolved, "path", resolved) or "")


class TikManagerStore:
    """Shape Author's working file as Tik Manager versions."""

    label = "Tik Manager"

    def icon(self, verb: str) -> str:
        try:
            return str(_vcs().verb_icon(verb) or "")
        except LookupError:
            return ""

    def _found(self, path: str):
        if not path:
            return None
        return _vcs().manages(path, WORKING_KIND)

    def manages(self, path: str) -> str:
        found = self._found(path)
        if found is None:
            return ""
        if found.kind == "work":
            return "frozen" if found.frozen else "work"
        return found.kind  # "publish" or "project"

    def open(self, current: str) -> str:
        active = _vcs()
        found = self._found(current)
        picked = active.pick(
            WORKING_KIND, EXTENSIONS, True, current=found.ref if found and found.ref else ""
        )
        return _path_of(active, picked) if picked else ""

    def launch(self) -> None:
        """Tik Manager's main window."""
        _vcs().launch(None)

    def pick_joints(self, current: str) -> str:
        """A rig publish's Joints file, picked: its reference (``via=live`` when the
        LIVE pointer is picked, so the document follows the rig), or ``""``.
        ``current`` is the reference the document poses on now."""
        active = _vcs()
        return str(
            active.pick(JOINTS_ROLE, EXTENSIONS, False, current=current, roles=[JOINTS_ROLE]) or ""
        )

    def resolve(self, value: str) -> str:
        """The Joints file a reference names now."""
        return _path_of(_vcs(), value)

    def new_work(self, name: str, save) -> str:
        """A new Shape Author work (the quick Save New Work): its v001 is the working
        file ``save(path)`` writes while Tik Manager makes the version; its path."""
        active = _vcs()
        made = active.new_document_work(WORKING_KIND, name, save)
        return _path_of(active, made) if made else ""

    def new_version(self, path: str, save) -> str:
        """The next version of the working file's work, written by ``save(path)``."""
        active = _vcs()
        found = self._found(path)
        if found is None or found.kind != "work":
            raise ValueError("the working file is no Tik Manager work version")
        made = active.new_document_version(_parse(found.ref), save)
        return _path_of(active, made) if made else ""

    def _work(self, path: str):
        found = self._found(path)
        if found is None or found.kind != "work":
            raise ValueError("the working file is no Tik Manager work version")
        if found.frozen:
            raise ValueError("published already: make a New Version")
        return found

    def pack_path(self, working: str) -> str:
        """Where Publish writes the pack before it is published: a folder of its
        own outside the project (nothing of Shape Author's naming sits beside a Tik
        Manager item), named after the working file."""
        self._work(working)
        stem = os.path.splitext(os.path.basename(working))[0]
        folder = tempfile.mkdtemp(prefix="shape_author_pack_")
        return os.path.join(folder, f"{stem}_pack.usda")

    def publish_pack(self, working: str, pack: str, notes: str) -> str:
        """One publish of the working file's version: the working file (``shapes``)
        and the pack (``pack``). The pack's own folder is taken away afterwards."""
        active = _vcs()
        found = self._work(working)
        try:
            pinned = active.publish_elements(
                _parse(found.ref),
                [(SHAPES_ROLE, working), (PACK_ROLE, pack)],
                SHAPES_ROLE,
                notes,
            )
        finally:
            folder = os.path.dirname(pack)
            if os.path.basename(folder).startswith("shape_author_pack_"):
                shutil.rmtree(folder, ignore_errors=True)
        return f"published {found.label} with its pack ({pinned})"

    def publish(self, path: str, notes: str) -> str:
        active = _vcs()
        found = self._found(path)
        if found is None or found.kind != "work":
            raise ValueError("the working file is no Tik Manager work version")
        pinned = active.publish_data(_parse(found.ref), notes)
        return f"published {found.label} ({pinned})"


_STORE = TikManagerStore()


def register() -> None:
    """Give Shape Author the Tik Manager store (the plugin calls this)."""
    from tik.tools.shape_author import stores

    stores.register_store(_STORE)
