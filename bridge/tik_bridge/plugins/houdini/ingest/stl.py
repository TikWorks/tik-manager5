"""Bring geometry files in with a File SOP (TM4's ``ingest/stl.py``, for every format a
File SOP reads: STL, OBJ, PLY, bgeo, VDB).

A bundle (TM4's STL extract writes one file per object) comes in whole: one geometry
object per file, each stamped. Import and Reference make the same node: the File SOP
reads from disk and is repathed in place on update.

Python 3.9 syntax: this runs inside Houdini.
"""

from __future__ import annotations

from tik_bridge.handlers.houdini import FILE_SOP_EXTENSIONS, _split_ext
from tik_bridge.plugins.houdini import _houdini
from tik_manager5.plugins import Ingestor, IngestRequest, InputStamp, PluginContext
from tik_manager5.plugins.api import PluginFailure


class Stl(Ingestor):
    name = "stl"
    label = "Ingest Geometry File"
    dcc = "houdini"
    roles = ()
    # Extensions are matched on the last suffix only, so ``sim.bgeo.sc`` (Houdini's
    # default cache) is offered as ``.sc``; ingest() checks the whole extension.
    extensions = tuple(dict.fromkeys("." + e.rsplit(".", 1)[-1] for e in FILE_SOP_EXTENSIONS))
    modes = ("import", "reference")

    def ingest(self, request: IngestRequest, context: PluginContext) -> InputStamp:
        dcc = _houdini.handler(context)
        path = request.path
        if path.is_dir():
            files = [
                p for p in sorted(path.iterdir()) if _split_ext(str(p))[1] in FILE_SOP_EXTENSIONS
            ]
            if not files:
                raise PluginFailure("%s holds no geometry files." % path.name)
        elif _split_ext(str(path))[1] in FILE_SOP_EXTENSIONS:
            files = [path]
        else:  # a bare .sc or .gz, such as an archive.tar.gz
            raise PluginFailure("%s is not a geometry file a File SOP reads." % path.name)
        for found in files:
            node = dcc.import_file(str(found))
            dcc.write_input_stamp(node, request.publish_version_id, request.number)
        return self.stamp(request)
