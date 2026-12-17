"""Trigger3 (``tik.trigger``, workflow v3): the rigging tool that runs inside Maya, as a
DCC of its own (TM4's ``dcc/trigger3``, TM5-168).

A work is a Trigger session (``.tr``). Everything goes through Trigger's version
control host (``tik.trigger.vcs.host``): its session, ``save_as``, ``open``,
``is_modified`` and ``refresh``. Each handler holds its own host and its own publish set,
so Trigger3 and the Maya integration live side by side in one Maya: nothing is
re-initialised globally (TM4 re-initialised tik_manager4 for Trigger before every call).

A publish is the session (the ``.tr``, the same file a work version is, with the folder it
was authored in and the inputs its publish read in its ``meta``; nothing is copied, unless
the publish action's *Self-contained copy* is ticked, when its paths are rewritten into
``_store`` beside it), the built rig (a Maya binary scene) and the rig extras (a bundle:
the guides ``.trg``, one Shape Joints ``.usdc`` per mesh the rig declares, and the manifest
of every file the session depends on, each a piece). When Trigger's own **Tik Publish**
action runs, it hands its publish set over (``publish_set``) and the extracts copy from it
instead of collecting or building again.

Ingest brings published guides into the session's guides; a published session bundle is
opened (TM4's Open Trigger Session). Guides imported are stamped in
``<session>.tr.tik.json`` beside the session, written with every save.

Python 3.9 syntax: this runs inside Maya. ``tik.trigger`` and ``maya`` are imported
inside methods, so the module imports anywhere.
"""

from __future__ import annotations

import json
import os
import shutil
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional

from tik_bridge.handlers.base import DccHandler

__all__ = [
    "RIG_EXTRAS",
    "STAMPS_SUFFIX",
    "Trigger3Handler",
    "default_host",
    "session_file_in",
]

#: The rig extras element's role: the bundle with a rig publish's guides, Shape Joints files
#: and manifest (one name, so a rename is one line).
RIG_EXTRAS = "rig_extras"

STAMPS_SUFFIX = ".tik.json"
#: Where a self-contained bundle's dependencies go, beside it in the publish folder (only
#: when the publish action's Self-contained copy is ticked; a bundle copies none).
STORE_DIR = "_store"


def default_host():
    """``tik.trigger.vcs.host``: Trigger's session, open, save and refresh."""
    from tik.trigger import vcs

    return vcs.host


def session_file_in(path) -> str:
    """The session file for ``path``: the first ``.tr`` inside a bundle folder; anything
    that is not a folder comes back as it is."""
    found = Path(path)
    if found.is_dir():
        inside = sorted(found.glob("*.tr"))
        if not inside:
            raise ValueError("There is no .tr inside %s" % found)
        found = inside[0]
    return str(found)


class Trigger3Handler(DccHandler):
    """The session open in Trigger."""

    name = "trigger3"
    formats = [".tr"]
    #: What it does (TM5-155; tests/bridge/test_capabilities.py keeps it true).
    CAPABILITIES = frozenset({"ingest"})

    def __init__(
        self,
        host=None,
        publish_set=None,
        session_path: Optional[str] = None,
        inputs=(),
    ):
        #: Trigger's version control host (``tik.trigger.vcs.host`` unless given).
        self._host = host
        #: The publish set Trigger's Tik Publish action built, when it runs the publish.
        self.publish_set = publish_set
        #: Look at this session instead of the host's (the provider's ``context``).
        self.session_path = session_path
        #: The publish version ids the published session reads (Tik Publish's data): the
        #: Source element's ``inputs``, so the rig's publish version lists them.
        self.inputs = list(inputs)

    @property
    def host(self):
        if self._host is None:
            self._host = default_host()
        return self._host

    # -- identity and the session -----------------------------------------------------------

    def get_dcc_version(self) -> str:
        from tik.trigger import VERSION

        return str(VERSION)

    def current_scene(self) -> Optional[str]:
        path = self.session_path or self.host.session_path
        return os.path.normpath(str(path)) if path else None

    def is_modified(self) -> bool:
        return bool(self.host.is_modified)

    def session(self):
        session = self.host.session
        if session is None:
            raise RuntimeError("No Trigger session is open.")
        return session

    def _save_as(self, abs_path: str) -> str:
        written = str(self.host.save_as(abs_path) or abs_path)
        if os.path.normcase(os.path.abspath(written)) != os.path.normcase(
            os.path.abspath(abs_path)
        ):
            # Trigger kept the session elsewhere (an older Trigger whose Save As was
            # cancelled): never record that other file as this version.
            raise RuntimeError(
                "Trigger did not save the session at %s (it is still %s)" % (abs_path, written)
            )
        self._write_stamps(written)
        if self.session_path:
            # The session is that file now (a publish that saved the unsaved changes as
            # the next version first publishes from it, never from the one it was).
            self.session_path = written
        return written

    def post_save(self) -> None:
        """Trigger's version control panel shows the new version."""
        self.host.refresh()

    def open(self, path, force: bool = True) -> None:
        """Open a session, or the session inside a published bundle folder."""
        if not force and self.is_modified():
            raise RuntimeError("The Trigger session has unsaved changes.")
        self.host.open(session_file_in(path))
        self.host.refresh()

    # -- what a publish writes -----------------------------------------------------------------

    def _artifact(self, kind: str):
        if self.publish_set is None:
            return None
        for item in self.publish_set.artifacts:
            if item.kind == kind:
                return item
        raise RuntimeError("Trigger's publish set carries no %s." % kind)

    def export_guides(self, abs_path: str) -> str:
        """The session's guides as a ``.trg``. The guides are drawn from the document for
        the export (a build deletes the joints) and taken away again when the scene had
        none, so an export never changes what the rigger sees."""
        found = self._artifact("guides")
        if found is not None:
            shutil.copy2(str(found.path), abs_path)
            return abs_path
        from tik.trigger.guides.snapshot import snapshot

        session = self.session()
        was_drawn = bool(snapshot())
        session.guides.draw(poses="discard")
        session.guides.export(abs_path)
        if not was_drawn:
            session.guides.clear_rendering()
        return abs_path

    def _published(self, scratch: str):
        """Trigger's publish set: the one Tik Publish handed over, else collected now
        from the open session with its guides exported into ``scratch``."""
        if self.publish_set is not None:
            return self.publish_set
        from tik.trigger.core.publish_set import PublishSet

        session = self.session()
        if session.file_path is None:
            raise RuntimeError("Save the Trigger session before publishing it.")
        guides = Path(scratch) / (Path(str(session.file_path)).stem + ".trg")
        self.export_guides(str(guides))
        return PublishSet.collect(session.file_path, session.document, guides=guides)

    def write_session(self, abs_path: str) -> str:
        """The published session: the ``.tr`` alone at ``abs_path`` (Trigger's
        ``write_session``; ``_store`` beside it only for a self-contained copy)."""
        from tik.trigger.core.publish_set import write_session

        target = Path(abs_path)
        scratch = tempfile.mkdtemp(prefix="tik_trigger_")
        try:
            write_session(self._published(scratch), target, store_root=target.parent / STORE_DIR)
        finally:
            shutil.rmtree(scratch, ignore_errors=True)
        return abs_path

    def write_extras(self, abs_path: str, session_name: str) -> dict:
        """The rig extras bundle at the folder ``abs_path``: the guides, every Shape Joints
        file and the manifest, whose session is ``session_name``. Returns its pieces,
        ``{name: path in the folder}``."""
        from tik.trigger.core.publish_set import write_extras

        target = Path(abs_path)
        scratch = tempfile.mkdtemp(prefix="tik_trigger_")
        try:
            return write_extras(
                self._published(scratch),
                target,
                session_name=session_name,
                store_root=target.parent / STORE_DIR,
            )
        finally:
            shutil.rmtree(scratch, ignore_errors=True)

    def build_rig(self, abs_path: str) -> str:
        """The rig as a Maya binary scene: Trigger's built rig, or built now and saved; the
        Maya scene keeps its name, type and modified flag (as the Maya Source extract). An
        untitled scene is exported: there is no name to rename back to."""
        found = self._artifact("rig")
        if found is not None:
            shutil.copy2(str(found.path), abs_path)
            return abs_path
        from maya import cmds

        self.session().build()
        original = cmds.file(query=True, sceneName=True) or ""
        modified = bool(cmds.file(query=True, modified=True))
        try:
            if not original:
                cmds.file(
                    abs_path, exportAll=True, preserveReferences=True, type="mayaBinary", force=True
                )
                return abs_path
            original_type = cmds.file(query=True, type=True)
            cmds.file(rename=abs_path)
            try:
                cmds.file(save=True, type="mayaBinary", force=True)
            finally:
                cmds.file(rename=original)
                if isinstance(original_type, (list, tuple)):
                    original_type = original_type[0] if original_type else None
                if original_type:
                    # A later Ctrl+S must not write Maya Binary into the artist's .ma.
                    cmds.file(type=original_type)
        finally:
            cmds.file(modified=modified)
        return abs_path

    # -- inputs ----------------------------------------------------------------------------------

    def _stamps_file(self, scene: Optional[str] = None) -> Optional[str]:
        scene = scene or self.current_scene()
        return scene + STAMPS_SUFFIX if scene else None

    def _stamps(self) -> List[Dict[str, Any]]:
        path = self._stamps_file()
        if not path:
            return []
        try:
            with open(path, encoding="utf-8") as handle:
                found = json.load(handle)
        except (OSError, ValueError):
            return []
        return [s for s in found if isinstance(s, dict)] if isinstance(found, list) else []

    def _pending(self) -> List[Dict[str, Any]]:
        """Stamps of this session not saved yet, kept on the session object itself."""
        session = self.host.session
        if session is None:
            return []
        if not hasattr(session, "_tik_stamps"):
            session._tik_stamps = self._stamps()
        return session._tik_stamps

    def _write_stamps(self, scene: str) -> None:
        stamps = self._pending()
        path = self._stamps_file(scene)
        if not stamps:
            if path and os.path.isfile(path):
                os.remove(path)
            return
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(stamps, handle, indent=1, sort_keys=True)

    def _find(self, node: str) -> Dict[str, Any]:
        for stamp in self._pending():
            if stamp.get("node") == node:
                return stamp
        stamp = {"node": str(node)}
        self._pending().append(stamp)
        return stamp

    def iter_input_stamps(self):
        for stamp in list(self._pending()):
            if stamp.get("id"):
                yield str(stamp["id"]), int(stamp.get("number") or 0), str(stamp["node"])

    def write_input_stamp(self, node, publish_version_id: str, number: int) -> None:
        self._find(node).update(id=str(publish_version_id), number=int(number))

    def write_ingest_info(self, node, info: Mapping[str, Any]) -> None:
        self._find(node)["ingest"] = dict(info)

    def ingest_info(self, node) -> dict:
        found = [s for s in self._pending() if s.get("node") == node]
        info = found[0].get("ingest") if found else None
        return dict(info) if isinstance(info, dict) else {}

    def read_input_paths(self) -> List[str]:
        return [str(s["path"]) for s in self._pending() if s.get("path")]

    def remove_input(self, node) -> None:
        """Forget the stamp; the guides stay in the session for the rigger to delete."""
        pending = self._pending()
        pending[:] = [s for s in pending if s.get("node") != node]

    def open_as_built(self, abs_path: str) -> int:
        """Open a published session with every reference pinned to the version the
        publish read (the ``.tr``'s ``meta``): the rig as it was built, even where a
        field follows LIVE. Returns how many fields were pinned. The opened session is
        changed, not saved."""
        from tik.trigger.core.publish_set import PUBLISHED_INPUTS

        session_file = Path(session_file_in(abs_path))
        meta = json.loads(session_file.read_text(encoding="utf-8")).get("meta") or {}
        found = meta.get(PUBLISHED_INPUTS) if isinstance(meta, dict) else None
        inputs = [str(i) for i in found or () if isinstance(i, str)]
        self.open(str(abs_path))
        if not inputs:
            return 0
        from tik.trigger.core.publish_set import pin_to_inputs

        session = self.session()
        changed = pin_to_inputs(session.document, inputs)
        if changed:
            session.touch()
            self.host.refresh()
        return changed

    def ingest(self, abs_path: str, publish_version_id: str, number: int, mode: str = "import"):
        """Import published guides (``.trg``) into the session and stamp them; a session
        bundle (or ``.tr``) is opened instead."""
        if mode != "import":
            raise ValueError("Trigger only imports, not %r" % mode)
        path = os.fspath(abs_path)
        if os.path.isdir(path) or path.lower().endswith(".tr"):
            self.open(path)
            return None
        if not path.lower().endswith(".trg"):
            raise ValueError("Trigger cannot ingest %s" % os.path.basename(path))
        self.session().guides.import_(path)
        node = os.path.splitext(os.path.basename(path))[0]
        self.write_input_stamp(node, publish_version_id, number)
        self._find(node)["path"] = path
        return node
