"""Bring a published Maya scene in: import it or reference it (TM4's ``ingest/source.py``).

Fixed from TM4:

* an import lands under a namespace too (the request's, else one made from the file name),
  so two imports of the same publish version never clash or merge;
* the namespace is unique: TM4 passed the file name and let Maya rename on a clash;
* the new top nodes, or the reference node, carry the input stamp;
* a Maya error is a clear ``PluginFailure``, and the selection is left as it was.

Python 3.9 syntax: this runs inside Maya.
"""

from __future__ import annotations

from tik_bridge.plugins.maya import _maya
from tik_manager5.plugins import Ingestor, IngestRequest, InputStamp, PluginContext

#: Extension -> ``cmds.file(type=...)``.
FILE_TYPES = {".ma": "mayaAscii", ".mb": "mayaBinary"}


class Source(Ingestor):
    name = "source"
    label = "Ingest Source Scene"
    dcc = "maya"
    roles = ("source", "maya")  # "maya": a .ma another DCC wrote (ZBrush)
    extensions = (".ma", ".mb")
    modes = ("import", "reference")

    def ingest(self, request: IngestRequest, context: PluginContext) -> InputStamp:
        path = request.path
        file_type = FILE_TYPES.get(path.suffix.lower(), "")
        namespace = _maya.unique_namespace(request.namespace or path.stem)
        if request.mode == "reference":
            nodes = [_maya.reference_file(self.label, path, namespace, file_type)]
        else:

            def action():
                _maya.cmds().file(
                    str(path).replace("\\", "/"),
                    i=True,
                    type=file_type,
                    namespace=namespace,
                    mergeNamespacesOnClash=False,
                    preserveReferences=True,
                )

            nodes = _maya.bring_in(self.label, path, action)
        _maya.write_stamps(context, nodes, request)
        return self.stamp(request)
