"""Shape Author's working files and packs in Tik Manager.

Shape Author (tikworks' ``tik.tools.shape_author``) never imports a pipeline: it
loads plugins from ``TIK_SHAPE_AUTHOR_PLUGIN_PATH``, which the Trigger Maya module
appends to, and this module's :func:`register` (run by that plugin) hands it

- a **store**: the working file kept as a Tik Manager data stream of kind
  ``shape_author`` (Open from, Save New Work, New Version, Publish), and
- a **destination**: Publish writes the pack into a work version of a ``model``
  stream, then publishes it, so the morph action picks it as a publish.

Both go through Trigger's Tik Manager provider, so a work starts where the open
Maya scene's work is (the asset task's category), never a category of its own.

Python 3.9 syntax: this runs inside Maya.
"""

from __future__ import annotations

from typing import Optional

#: The data kinds, as tik.trigger.core.kinds names them.
WORKING_KIND = "shape_author"
PACK_KIND = "model"
EXTENSIONS = [".usda"]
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

    def new_work(self, name: str) -> str:
        active = _vcs()
        made = active.new_work(WORKING_KIND, name)
        return _path_of(active, made) if made else ""

    def new_version(self, path: str) -> str:
        active = _vcs()
        found = self._found(path)
        if found is None or found.kind != "work":
            raise ValueError("the working file is no Tik Manager work version")
        made = active.new_data_version(_parse(found.ref))
        return _path_of(active, made) if made else ""

    def publish(self, path: str, notes: str) -> str:
        active = _vcs()
        found = self._found(path)
        if found is None or found.kind != "work":
            raise ValueError("the working file is no Tik Manager work version")
        pinned = active.publish_data(_parse(found.ref), notes)
        return f"published {found.label} ({pinned})"


class TikManagerDestination:
    """Publish's pack as a published version of a ``model`` stream.

    The first Publish of a pack name in a Maya session asks Tik Manager for a new
    work (its own window); later ones make that work's next version.
    """

    label = "Tik Manager"

    def __init__(self) -> None:
        #: pack name -> the work version reference the pack was last written to.
        self._streams: dict = {}
        self._pending: Optional[str] = None

    def describe(self) -> str:
        try:
            _vcs()
        except LookupError as error:
            return f"unavailable: {error}"
        return "a Tik Manager work of the pack, published (model)"

    def paths(self, request) -> dict:
        active = _vcs()
        name = request.name.strip()
        if not name:
            raise ValueError("give the pack a name")
        known = self._streams.get(name)
        made = active.new_data_version(_parse(known)) if known else active.new_work(PACK_KIND, name)
        if not made:
            raise ValueError("no work was made (cancelled)")
        self._streams[name] = made
        self._pending = made
        return {"usd": _path_of(active, made)}

    def written(self, paths) -> None:
        made, self._pending = self._pending, None
        if made:
            _vcs().publish_data(_parse(made), "Shape Author pack")


_STORE = TikManagerStore()
_DESTINATION = TikManagerDestination()


def register() -> None:
    """Give Shape Author the Tik Manager store and destination (the plugin calls this)."""
    from tik.tools.shape_author import destinations, stores

    stores.register_store(_STORE)
    destinations.register_destination(_DESTINATION)
