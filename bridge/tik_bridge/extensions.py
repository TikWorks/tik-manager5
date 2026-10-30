"""The hub's Tools menu for the attached DCC: extension plugins (TM5-154).

TM4 added DCC utilities to its main window with Qt classes inside the DCC (``ExtensionCore``:
Set FPS, Set Ranges, Create Preview, Reload All References), and studios added their own in
``commons/plugins/<dcc>/extension``. TM5 keeps the idea with no Qt in the DCC: an
:class:`~tik_manager5.plugins.Extension` runs here through ``dcc.run_extension`` and the hub
draws the menu from ``dcc.extensions``.

Where extensions come from, in load order (a later one replaces an earlier one by name):

1. the ones below, for every DCC (Apply Project Settings, Set FPS, Set Frame Range, Update
   All Inputs, Reload All Inputs), each shown only where the DCC has what it needs;
2. Tik Manager's own per DCC (``tik_bridge/plugins/<dcc>/extension``: Maya's Reload All
   References);
3. the studio's, the project's and the person's plugin folders (decision 0012's scopes), in
   ``<folder>/<dcc>/extension`` or anywhere a plugin file may sit.

Python 3.9 syntax: this runs inside DCCs.
"""

from __future__ import annotations

import copy
import dataclasses
import logging
import traceback
from typing import Any, Dict, List, Optional

from tik_manager5.plugins.api import Extension, ExtensionContext, PluginFailure

LOG = logging.getLogger(__name__)

__all__ = [
    "BUILTIN_EXTENSIONS",
    "ApplyProjectSettings",
    "ReloadAllInputs",
    "SetFps",
    "SetFrameRange",
    "UpdateAllInputs",
    "extension_registry",
    "list_extensions",
    "reload_input",
    "run_extension",
]


#: How each ``metadata_mismatches`` line starts, by what it is about.
_MISMATCH_STARTS = {
    "fps": "The scene runs at",
    "frame_range": "The scene's frame range",
    "resolution": "The scene renders at",
}


def _findings(context: ExtensionContext, keys) -> List[str]:
    """What applying ``keys`` (None: all) would change, one line each: TM4's metadata
    pre-check (``metadata_mismatches``) for the open work, previewed before applying."""
    if context.session is None or not context.scene:
        return []
    lines = context.session.metadata_mismatches(context.scene["work_id"])
    if keys is None:
        return list(lines)
    starts = tuple(_MISMATCH_STARTS[k] for k in keys)
    return [line for line in lines if line.startswith(starts)]


def _apply(context: ExtensionContext, keys) -> str:
    result = context.session.apply_project_settings(None, keys)
    if not result.ok:
        raise PluginFailure(result.message)
    return result.message


class ApplyProjectSettings(Extension):
    """Set the scene's fps, frame range (with handles and rolls) and resolution from the
    project's metadata: the same call the pre-flight's Fix makes."""

    name = "apply_project_settings"
    label = "Apply Project Settings"
    menu = "Scene"
    order = 10
    needs_work = True

    def available(self, context: ExtensionContext) -> str:
        caps = set(context.dcc.capabilities()) if context.dcc is not None else set()
        if not caps & {"fps", "ranges", "resolution"}:
            return "This application has no fps, frame range or resolution to set."
        return super().available(context)

    def preview(self, context: ExtensionContext) -> Optional[List[str]]:
        return _findings(context, None)

    def run(self, context: ExtensionContext) -> str:
        return _apply(context, None)


class SetFps(Extension):
    """TM4's Set FPS: the scene's frame rate from the project's metadata."""

    name = "set_fps"
    label = "Set FPS"
    menu = "Scene"
    order = 20
    needs_work = True
    needs_capabilities = ("fps",)

    def preview(self, context: ExtensionContext) -> Optional[List[str]]:
        return _findings(context, ("fps",))

    def run(self, context: ExtensionContext) -> str:
        return _apply(context, ["fps"])


class SetFrameRange(Extension):
    """TM4's Set Ranges, with the handles and rolls: the animation range is start - pre
    roll - pre handle to end + post roll + post handle, playback the range with handles."""

    name = "set_ranges"
    label = "Set Frame Range"
    menu = "Scene"
    order = 30
    needs_work = True
    needs_capabilities = ("ranges",)

    def preview(self, context: ExtensionContext) -> Optional[List[str]]:
        return _findings(context, ("frame_range",))

    def run(self, context: ExtensionContext) -> str:
        return _apply(context, ["frame_range"])


class UpdateAllInputs(Extension):
    """Move every input that is not its publish's live version to the live one (the scene
    inventory's Update, for all of them)."""

    name = "update_all_inputs"
    label = "Update All Inputs to Live"
    menu = "Inputs"
    order = 10

    def _behind(self, context: ExtensionContext) -> List[dict]:
        # Only what the scene still stamps: a tracked input whose stamp is gone (or a DCC
        # that cannot stamp) has nothing for update_input to move (TM5-175).
        return [
            e
            for e in context.session.inventory()
            if e.get("out_of_date") and e.get("in_scene") is True
        ]

    def available(self, context: ExtensionContext) -> str:
        if context.session is None or not self._behind(context):
            return "Every input is up to date."
        return ""

    def preview(self, context: ExtensionContext) -> Optional[List[str]]:
        return [
            "%s: v%03d to v%03d"
            % (e.get("work_name") or e.get("label"), e["number"], e.get("live_number") or 0)
            for e in self._behind(context)
        ]

    def run(self, context: ExtensionContext) -> str:
        done, failed = [], []
        for entry in self._behind(context):
            result = context.session.update_input(entry["publish_version_id"])
            (done if result.ok else failed).append(result.message)
        if failed and not done:
            raise PluginFailure(" ".join(failed))
        text = "Updated %d input%s." % (len(done), "" if len(done) == 1 else "s")
        return text + (" Not updated: " + " ".join(failed) if failed else "")


class ReloadAllInputs(Extension):
    """Read every input the scene stamped again from disk (TM4's Reload All References,
    in every DCC that can reload)."""

    name = "reload_inputs"
    label = "Reload All Inputs"
    menu = "Inputs"
    order = 20
    needs_capabilities = ("reload",)

    def available(self, context: ExtensionContext) -> str:
        try:
            stamps = list(context.dcc.iter_input_stamps())
        except Exception:
            stamps = []
        return "" if stamps else "The scene has no inputs from the project."

    def run(self, context: ExtensionContext) -> str:
        count = 0
        for _pv, _number, node in list(context.dcc.iter_input_stamps()):
            if context.dcc.reload_input(node):
                count += 1
        return "Reloaded %d input%s." % (count, "" if count == 1 else "s")


#: The extensions every DCC gets, before Tik Manager's per-DCC ones and the studio's.
BUILTIN_EXTENSIONS = (ApplyProjectSettings, SetFps, SetFrameRange, UpdateAllInputs, ReloadAllInputs)


def extension_registry(session):
    """A registry of the extensions for ``session``'s DCC and project, freshly loaded."""
    from tik_bridge.plugins import builtin_folders
    from tik_manager5.plugins import PluginRegistry, default_plugin_folders, load_plugins

    registry = PluginRegistry()
    for cls in BUILTIN_EXTENSIONS:
        registry.register(cls, origin="builtin", scope="builtin")
    dcc = session.handler.name
    root = str(session.engine.project_root)
    try:
        folders = builtin_folders(dcc) + default_plugin_folders(root)
        load_plugins(registry, dcc, root, folders=folders)
    except Exception as exc:  # a broken folder never hides the built-in tools
        LOG.warning("could not load the extensions: %s", exc)
    return registry


def _registry(session, refresh: bool = False):
    """The session's extension registry, loaded once per project (``refresh`` reloads)."""
    root = str(session.engine.project_root)
    cached = getattr(session, "_extensions", None)
    if refresh or cached is None or cached[0] != root:
        cached = (root, extension_registry(session))
        session._extensions = cached
    return cached[1]


def _context(session, info, scene=None, metadata=None, layers=None) -> ExtensionContext:
    """``scene``, ``metadata`` and ``layers`` (the plugin settings' layers) are read from
    ``session`` when not given: a listing reads them once for all of its extensions."""
    from tik_manager5.plugins.settings import defaults_from_schema, resolve_settings

    if scene is None:
        try:
            ctx = session.context()
        except Exception as exc:  # an unreadable scene is "not a work version"
            LOG.debug("could not read the scene's context: %s", exc)
            ctx = None
        scene = dataclasses.asdict(ctx) if ctx is not None else {}
    plugin = info.plugin()
    schema = plugin.settings_schema()
    if layers is None:
        layers = session.plugin_layers()
    own = [(scope, values.get(info.name)) for scope, values in layers]
    settings = resolve_settings(defaults_from_schema(schema), schema, own).values
    if metadata is None:
        metadata = session.metadata(scene["work_id"]) if scene else {}
    else:
        metadata = copy.deepcopy(metadata)  # each extension's own, as when read for it
    return ExtensionContext(
        dcc=session.handler,
        session=session,
        scene=scene or None,
        metadata=metadata,
        settings=settings,
        project_root=session.engine.project_root,
    )


def _caps(session) -> set:
    try:
        return set(session.handler.capabilities())
    except Exception:
        return set()


def list_extensions(session, refresh: bool = False) -> Dict[str, Any]:
    """``{extensions: [...], skipped: [...], errors: [...]}`` for the hub's Tools menu.

    Each extension: name, label, menu, order, description, scope (``builtin``,
    ``studio``, ``project``, ``user``), ``enabled`` and ``reason`` (why not, for a
    disabled item), ``confirm`` and ``previews`` (the hub asks first)."""
    from tik_manager5.sidecar.plugins import describe

    registry = _registry(session, refresh)
    caps = _caps(session)
    dcc = session.handler.name
    scene = None
    metadata = None
    layers = None
    out = []
    for info in registry.plugins("extension", dcc):
        plugin = info.plugin
        if not set(getattr(plugin, "needs_capabilities", ()) or ()) <= caps:
            continue  # the DCC cannot do it: not offered at all
        if scene is None:
            layers = session.plugin_layers()
            ctx = _context(session, info, layers=layers)
            scene = ctx.scene or {}
            metadata = copy.deepcopy(ctx.metadata)  # before available() can change it
        else:
            ctx = _context(session, info, scene, metadata, layers)
        instance = plugin()
        try:
            reason = instance.available(ctx) or ""
        except Exception as exc:  # a broken check disables the item, with why
            reason = "Could not check: %s" % exc
        out.append(
            {
                "name": info.name,
                "label": info.label,
                "menu": str(getattr(plugin, "menu", "") or ""),
                "order": int(getattr(plugin, "order", 100)),
                "description": describe(plugin),
                "scope": info.scope or info.origin,
                "enabled": not reason,
                "reason": reason,
                "confirm": str(getattr(plugin, "confirm", "") or ""),
                "previews": bool(instance.previews),
            }
        )
    out.sort(key=lambda e: (e["menu"].lower(), e["order"], e["label"].lower()))

    def problems(rows):
        return [{"source": e.source, "message": e.message} for e in rows]

    return {
        "extensions": out,
        "skipped": problems(registry.skipped),
        "errors": problems(registry.errors),
    }


def run_extension(session, name: str, dry_run: bool = False):
    """Run extension ``name`` (``dry_run``: only say what it would change, from its
    ``preview``). Returns an ``ActionResult``; never raises."""
    from tik_bridge.session import ActionResult

    action = "extension"
    registry = _registry(session)
    try:
        info = registry.get("extension", name, session.handler.name)
    except KeyError:
        return ActionResult(action, False, "There is no tool %s here." % name)
    plugin = info.plugin()
    try:
        context = _context(session, info)
        missing = set(getattr(info.plugin, "needs_capabilities", ()) or ()) - _caps(session)
        reason = (
            "This application cannot %s." % ", ".join(sorted(missing))
            if missing
            else plugin.available(context)
        )
        if reason:
            return ActionResult(action, False, "%s: %s" % (info.label, reason))
        if dry_run:
            lines = plugin.preview(context) if plugin.previews else None
            text = "Nothing to change." if lines == [] else ""
            return ActionResult(action, True, text, details=list(lines or []))
        message = plugin.run(context)
    except PluginFailure as exc:
        details = [exc.detail] if exc.detail else []
        return ActionResult(action, False, exc.message, details=details, error=exc)
    except Exception as exc:
        LOG.warning("tool %s failed", name, exc_info=exc)
        return ActionResult(
            action,
            False,
            "%s failed: %s" % (info.label, str(exc) or type(exc).__name__),
            details=[traceback.format_exc()],
            error=exc,
        )
    return ActionResult(action, True, str(message or "%s done." % info.label))


def reload_input(session, publish_version_id: str):
    """Read what ``publish_version_id`` brought into the scene again from disk (the scene
    inventory's Reload). Returns an ``ActionResult``."""
    from tik_bridge.session import ActionResult

    if "reload" not in _caps(session):
        return ActionResult("reload", False, "This application cannot reload its inputs.")
    nodes = session._stamped(publish_version_id)
    if not nodes:
        return ActionResult("reload", False, "Nothing in the scene uses that version.")
    try:
        count = sum(1 for node in nodes if session.handler.reload_input(node))
    except Exception as exc:  # the DCC's own error, shown in the hub
        return ActionResult("reload", False, str(exc) or type(exc).__name__, error=exc)
    if not count:
        return ActionResult("reload", False, "Nothing it brought in reads a file to reload.")
    return ActionResult("reload", True, "Reloaded %d node%s." % (count, "" if count == 1 else "s"))
