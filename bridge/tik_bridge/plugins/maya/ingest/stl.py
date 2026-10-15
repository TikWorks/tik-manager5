"""Import an STL mesh (TM4's ``ingest/stl.py``). STL cannot be referenced.

Fixed from TM4:

* a missing ``stlTranslator`` plug-in skips the ingest (``PluginSkipped``) instead of
  raising from the constructor;
* the import lands under a unique namespace (TM4 imported into the root);
* the new top nodes carry the input stamp; selection is kept.

Python 3.9 syntax: this runs inside Maya.
"""

from __future__ import annotations

from tik_bridge.plugins.maya import _maya
from tik_manager5.plugins import Ingestor, IngestRequest, InputStamp, PluginContext


class Stl(Ingestor):
    name = "stl"
    label = "Ingest STL"
    dcc = "maya"
    roles = ("stl",)
    extensions = (".stl",)
    modes = ("import",)

    def ingest(self, request: IngestRequest, context: PluginContext) -> InputStamp:
        _maya.require_plugin("stlTranslator", self.label)
        path = request.path
        namespace = _maya.unique_namespace(request.namespace or path.stem)

        def action():
            _maya.cmds().file(
                str(path).replace("\\", "/"),
                i=True,
                type="STLImport",
                namespace=namespace,
                mergeNamespacesOnClash=False,
            )

        nodes = _maya.bring_in(self.label, path, action)
        _maya.write_stamps(context, nodes, request)
        return self.stamp(request)
