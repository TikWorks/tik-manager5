"""TM4's Reload All References (Maya): every reference and gpuCache read again from disk.

Better than TM4: references that are unloaded on purpose stay unloaded, a failure on one
names it instead of stopping the rest, and the hub shows what was reloaded. The scene
inventory's Reload and Update do the same per input, in every DCC.
"""

from __future__ import annotations

from tik_bridge.plugins.maya._maya import cmds, top_reference_nodes
from tik_manager5.plugins import Extension, PluginFailure


def _gpu_caches(c):
    try:
        return c.ls(type="gpuCache") or []
    except RuntimeError:  # the type is unknown while the gpuCache plug-in is not loaded
        return []


class ReloadReferences(Extension):
    name = "reload_references"
    label = "Reload All References"
    dcc = "maya"
    menu = "Inputs"
    order = 30

    def available(self, context):
        c = cmds()
        if c.ls(type="reference") or _gpu_caches(c):
            return ""
        return "The scene has no references or GPU caches."

    def run(self, context):
        c = cmds()
        reloaded, failed = 0, []
        caches = _gpu_caches(c)
        if caches:
            c.gpuCache(caches, edit=True, refresh=True)
        # Reloading a reference reloads what is nested in it: only this scene's own.
        for node in top_reference_nodes():
            try:
                if not c.referenceQuery(node, isLoaded=True):
                    continue  # unloaded by the artist: left as it is
                c.file(loadReference=node)
                reloaded += 1
            except Exception as exc:  # one broken reference never stops the others
                failed.append("%s: %s" % (node, exc))
        if failed and not reloaded:
            raise PluginFailure("Could not reload: " + "; ".join(failed))
        text = "Reloaded %d reference%s" % (reloaded, "" if reloaded == 1 else "s")
        if caches:
            text += " and %d GPU cache%s" % (len(caches), "" if len(caches) == 1 else "s")
        text += "."
        if failed:
            text += " Not reloaded: " + "; ".join(failed)
        return text
