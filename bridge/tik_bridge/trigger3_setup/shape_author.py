"""Shape Author's working files and packs in Tik Manager.

Shape Author (tikworks' ``tik.tools.shape_author``) never imports a pipeline: it
loads plugins from ``TIK_SHAPE_AUTHOR_PLUGIN_PATH``, which the Trigger Maya module
appends to, and this module's :func:`register` (run by that plugin) hands it a
**store**: the working file kept as an ordinary Tik Manager work of the
``shape_author`` tool, each version one ``.usdc`` file Shape Author writes itself
(``tik_bridge.documents``; Open from, Save New Work, New Version), whose Publish is one
publish with two elements, the working file (``shapes``) and the pack (``pack``),
which the morph action picks. Shape Author also poses on a rig publish's Shape Joints:
a piece of its Rig Extras, which the ``shape_joints`` ingestor brings in
(:meth:`TikManagerStore.pick_joints`).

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
#: Binary first (what Shape Author writes); text, from before, still read.
EXTENSIONS = [".usdc", ".usda"]
#: The publish's elements: the working file (its entry) and the pack.
SHAPES_ROLE = "shapes"
PACK_ROLE = "pack"
#: The ingestor that brings a rig publish's Shape Joints piece in.
JOINTS_INGESTOR = "shape_joints"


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

    def status(self, path: str):
        """``(text, state, detail)`` of the working file for Shape Author's status
        bar: Trigger's ``vcs.file_status``, so it reads as Trigger's and Face
        Designer's do (``face / shapes · v003``, ``Not a Tik Manager work``)."""
        from tik.trigger import vcs

        _vcs()  # the provider is registered before it is asked
        found = vcs.file_status(path, WORKING_KIND)
        return found.text, found.state, found.detail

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

    def launch_document(self, path, save, open_path=None) -> None:
        """Tik Manager's main window attached to the working file (``path()``), so its Save
        New Work and New Version write a ``.usdc`` through ``save(path)``, never a Trigger
        session."""
        _vcs().launch_document(WORKING_KIND, path, save, open_path)

    def pick_joints(self, current: str) -> str:
        """A rig publish's Shape Joints, picked (one mesh's piece of its Rig Extras) and
        ingested by the ``shape_joints`` ingestor: its reference (``via=live`` when the
        LIVE pointer is picked, so the document follows the rig), or ``""``. ``current``
        is the reference the document poses on now."""
        from tik_bridge.handlers.trigger3 import RIG_EXTRAS

        active = _vcs()
        ref = str(
            active.pick(RIG_EXTRAS, EXTENSIONS, False, current=current, roles=[RIG_EXTRAS]) or ""
        )
        if ref:
            self._ingest(active, ref)
        return ref

    @staticmethod
    def _ingest(active, ref: str) -> str:
        """Run the ``shape_joints`` ingestor on the piece ``ref`` names; the joints file
        it took. Raises with the ingest's own sentence when it refuses."""
        from tik_bridge.handlers.shape_author import ShapeAuthorHandler
        from tik_bridge.handlers.trigger3 import RIG_EXTRAS
        from tik_bridge.session import Session

        parsed = _parse(ref)
        piece = str(parsed.query.get("piece") or "")
        if not piece:
            raise LookupError("Pick one mesh's Shape Joints in the rig's Rig Extras.")
        engine = active._engine(parsed)
        _publish, version = active._publish_version(engine, parsed)
        handler = ShapeAuthorHandler()
        result = Session(engine, handler).ingest(
            version.id, element=RIG_EXTRAS, ingestor=JOINTS_INGESTOR, piece=piece
        )
        if not result.ok:
            raise RuntimeError(result.message)
        return handler.taken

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
        """The next version of the working file's work, written by ``save(path)``; a
        working file opened from a publish starts the next version of the work it was
        published from."""
        active = _vcs()
        found = self._found(path)
        if found is None or found.kind not in ("work", "publish"):
            raise ValueError("the working file is no Tik Manager work or publish version")
        made = active.new_document_version(_parse(found.ref), save)
        return _path_of(active, made) if made else ""

    def _work(self, path: str):
        """The work version ``path`` is. A published one publishes again (a new
        publish version), as in every DCC; Shape Author saves its unsaved changes as
        a New Version first, since a published version never changes."""
        found = self._found(path)
        if found is None or found.kind != "work":
            raise ValueError("the working file is no Tik Manager work version")
        return found

    def pack_path(self, working: str) -> str:
        """Where Publish writes the pack before it is published: a folder of its
        own outside the project (nothing of Shape Author's naming sits beside a Tik
        Manager item), named after the working file."""
        self._work(working)
        stem = os.path.splitext(os.path.basename(working))[0]
        folder = tempfile.mkdtemp(prefix="shape_author_pack_")
        return os.path.join(folder, f"{stem}_pack{EXTENSIONS[0]}")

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
        """A publish of the working file's version (a new publish version each time)."""
        active = _vcs()
        found = self._work(path)
        pinned = active.publish_data(_parse(found.ref), notes, again=True)
        return f"published {found.label} ({pinned})"


_STORE = TikManagerStore()


def register() -> None:
    """Give Shape Author the Tik Manager store (the plugin calls this)."""
    from tik.tools.shape_author import stores

    stores.register_store(_STORE)
