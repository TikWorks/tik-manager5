"""Bring a USD file in: import it or reference it (TM4's ``ingest/usd.py``).

Import runs ``mayaUSDImport`` from the root prim. Per category, as TM4: ``Model``,
``LookDev`` and ``Assembly`` leave the animation out; ``Layout``, ``Animation``, ``Fx`` and
``Lighting`` read it as an animation cache; any other category reads animation data
without the cache. Reference makes a Maya file reference, as TM4.

Fixed from TM4:

* a missing ``mayaUsdPlugin`` skips the ingest (``PluginSkipped``) instead of raising from
  the constructor;
* the import lands under a unique namespace (TM4 imported into the root);
* the per-category switches are settings a studio can override;
* the new top nodes, or the reference node, carry the input stamp; selection is kept.

Python 3.9 syntax: this runs inside Maya.
"""

from __future__ import annotations

from tik_bridge.plugins.maya import _maya
from tik_manager5.plugins import Ingestor, IngestRequest, InputStamp, PluginContext, Setting


def _options(read_anim_data: bool, use_as_animation_cache: bool) -> dict:
    return {
        "read_anim_data": Setting(read_anim_data, "bool", "Read animation data"),
        "use_as_animation_cache": Setting(
            use_as_animation_cache, "bool", "Bring animation in as a cache"
        ),
    }


class Usd(Ingestor):
    name = "usd"
    label = "Ingest USD"
    dcc = "maya"
    roles = ("usd",)
    extensions = (".usd", ".usda", ".usdc")
    modes = ("import", "reference")
    settings = dict(
        _options(True, False),
        prim_path=Setting("/", "str", "Prim to import from"),
        Model=_options(False, False),
        LookDev=_options(False, False),
        Assembly=_options(False, False),
        Layout=_options(True, True),
        Animation=_options(True, True),
        Fx=_options(True, True),
        Lighting=_options(True, True),
    )

    def ingest(self, request: IngestRequest, context: PluginContext) -> InputStamp:
        _maya.require_plugin("mayaUsdPlugin", self.label)
        path = request.path
        namespace = _maya.unique_namespace(request.namespace or path.stem)
        if request.mode == "reference":
            nodes = [_maya.reference_file(self.label, path, namespace)]
        else:
            options = _maya.for_category(context.settings, context.category)

            def action():
                with _maya.in_namespace(namespace):
                    _maya.cmds().mayaUSDImport(
                        file=str(path).replace("\\", "/"),
                        primPath=options.get("prim_path") or "/",
                        readAnimData=bool(options.get("read_anim_data", True)),
                        useAsAnimationCache=bool(options.get("use_as_animation_cache", False)),
                    )

            nodes = _maya.bring_in(self.label, path, action)
        _maya.write_stamps(context, nodes, request)
        return self.stamp(request)
