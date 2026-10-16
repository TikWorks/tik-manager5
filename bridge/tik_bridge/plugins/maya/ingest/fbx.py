"""Bring an FBX file in: import it or reference it (TM4's ``ingest/fbx.py``).

Import resets the FBX import options and sets the merge mode and animation switch per
category, as TM4: ``Model`` adds the content without animation; ``Rig``, ``Animation``,
``Fx``, ``Layout``, ``Lighting`` and any other category merge it with animation.

Fixed from TM4:

* a missing ``fbxmaya`` plug-in skips the ingest (``PluginSkipped``) instead of raising
  from the constructor;
* TM4 set the current namespace for the import and left it set when the import failed;
  here it is always put back, and the namespace is unique;
* the FBX warnings window and log are always off, so an import never waits on a dialog;
* the per-category options are settings a studio can override;
* the new top nodes, or the reference node, carry the input stamp; selection is kept.

Python 3.9 syntax: this runs inside Maya.
"""

from __future__ import annotations

from tik_bridge.plugins.maya import _maya
from tik_manager5.plugins import Ingestor, IngestRequest, InputStamp, PluginContext, Setting

MERGE_MODES = ("add", "merge", "exmerge", "exmergekeyedxforms")


def _options(merge_mode: str, animation: bool) -> dict:
    return {
        "merge_mode": Setting(merge_mode, "str", "FBX import mode", MERGE_MODES),
        "animation": Setting(animation, "bool", "Import animation"),
    }


def import_commands(path: str, merge_mode: str, animation: bool) -> list:
    """The MEL commands that import ``path`` with these options, in order."""
    quoted = str(path).replace("\\", "/").replace('"', '\\"')
    return [
        "FBXResetImport",
        "FBXImportMode -v %s" % merge_mode,
        "FBXProperty Import|IncludeGrp|Animation -v %s" % ("true" if animation else "false"),
        "FBXProperty Import|AdvOptGrp|UI|ShowWarningsManager -v false",
        "FBXProperty Import|AdvOptGrp|UI|GenerateLogData -v false",
        'FBXImport -f "%s" -t -1' % quoted,
    ]


class Fbx(Ingestor):
    name = "fbx"
    label = "Ingest FBX"
    dcc = "maya"
    roles = ("fbx",)
    extensions = (".fbx",)
    modes = ("import", "reference")
    settings = dict(
        _options("merge", True),
        Model=_options("add", False),
        Rig=_options("merge", True),
        Animation=_options("merge", True),
        Fx=_options("merge", True),
        Layout=_options("merge", True),
        Lighting=_options("merge", True),
    )

    def ingest(self, request: IngestRequest, context: PluginContext) -> InputStamp:
        _maya.require_plugin("fbxmaya", self.label)
        path = request.path
        namespace = _maya.unique_namespace(request.namespace or path.stem)
        if request.mode == "reference":
            nodes = [_maya.reference_file(self.label, path, namespace, "FBX")]
        else:
            options = _maya.for_category(context.settings, context.category)
            merge_mode = options.get("merge_mode", "merge")
            if merge_mode not in MERGE_MODES:
                merge_mode = "merge"
            commands = import_commands(path, merge_mode, bool(options.get("animation", True)))

            def action():
                mel = _maya.mel()
                with _maya.in_namespace(namespace):
                    for command in commands:
                        mel.eval(command)

            nodes = _maya.bring_in(self.label, path, action)
        _maya.write_stamps(context, nodes, request)
        return self.stamp(request)
