"""Bring an Alembic cache in (TM4's ``ingest/alembic.py``).

Import runs ``AbcImport``; reference makes a ``gpuCache`` node reading the file, as TM4
did. Per category, as TM4: ``Animation``, ``Fx``, ``Layout`` and ``Lighting`` fit the
timeline to the cache and go to its start frame; ``Model`` and any other category do not.

Fixed from TM4:

* a missing ``AbcImport`` / ``gpuCache`` plug-in skips the ingest (``PluginSkipped``)
  instead of raising from the constructor; TM4 also never loaded ``gpuCache``;
* the per-category switches are settings a studio can override;
* the import lands under a unique namespace; TM4's gpuCache path renamed the cache
  transform before it was namespaced and could clash with an existing node;
* the new top nodes / the gpuCache transform carry the input stamp; selection is kept.

Python 3.9 syntax: this runs inside Maya.
"""

from __future__ import annotations

from tik_bridge.plugins.maya import _maya
from tik_manager5.plugins import Ingestor, IngestRequest, InputStamp, PluginContext, Setting

_ANIMATED = {
    "fit_time_range": Setting(True, "bool", "Fit the timeline to the cache"),
    "set_to_start_frame": Setting(True, "bool", "Go to the cache's start frame"),
}


class Alembic(Ingestor):
    name = "alembic"
    label = "Ingest Alembic"
    dcc = "maya"
    roles = ("alembic",)
    extensions = (".abc",)
    modes = ("import", "reference")
    settings = {
        "fit_time_range": Setting(False, "bool", "Fit the timeline to the cache"),
        "set_to_start_frame": Setting(False, "bool", "Go to the cache's start frame"),
        "Model": {
            "fit_time_range": Setting(False, "bool", "Fit the timeline to the cache"),
            "set_to_start_frame": Setting(False, "bool", "Go to the cache's start frame"),
        },
        "Animation": dict(_ANIMATED),
        "Fx": dict(_ANIMATED),
        "Layout": dict(_ANIMATED),
        "Lighting": dict(_ANIMATED),
    }

    def ingest(self, request: IngestRequest, context: PluginContext) -> InputStamp:
        path = request.path
        namespace = _maya.unique_namespace(request.namespace or path.stem)
        if request.mode == "reference":
            nodes = [self._gpu_cache(path, namespace)]
        else:
            nodes = self._import(
                path, namespace, _maya.for_category(context.settings, context.category)
            )
        _maya.write_stamps(context, nodes, request)
        return self.stamp(request)

    def _import(self, path, namespace: str, options: dict):
        _maya.require_plugin("AbcImport", self.label)

        def action():
            with _maya.in_namespace(namespace):
                _maya.cmds().AbcImport(
                    str(path).replace("\\", "/"),
                    mode="import",
                    fitTimeRange=bool(options.get("fit_time_range", False)),
                    setToStartFrame=bool(options.get("set_to_start_frame", False)),
                )

        return _maya.bring_in(self.label, path, action)

    def _gpu_cache(self, path, namespace: str) -> str:
        """A ``namespace:<file name>`` transform holding a gpuCache shape that reads ``path``."""
        _maya.require_plugin("gpuCache", self.label)
        base = _maya.namespace_from(path.stem)
        made = []

        def action():
            c = _maya.cmds()
            with _maya.in_namespace(namespace):
                transform = c.createNode("transform", name=base)
                shape = c.createNode("gpuCache", name=base + "CacheShape", parent=transform)
            c.setAttr(shape + ".cacheFileName", str(path).replace("\\", "/"), type="string")
            made.append(transform)

        tops = _maya.bring_in(self.label, path, action)
        # createNode returns the short name; the stamp goes on the transform we made.
        long_names = [n for n in tops if n.split("|")[-1] == made[0].split("|")[-1]]
        return long_names[0] if long_names else made[0]
