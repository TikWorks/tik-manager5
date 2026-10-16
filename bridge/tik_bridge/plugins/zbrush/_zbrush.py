"""Helpers Tik Manager's ZBrush plugins share. The loader skips this file: its name
starts with ``_``.

Python 3.9 syntax: this runs inside ZBrush.
"""

from __future__ import annotations

from typing import Any, Callable, Optional

from tik_manager5.plugins.api import PluginContext, PluginFailure


def handler(context: Optional[PluginContext] = None):
    """The run's ZBrush handler, or a new one."""
    found = getattr(context, "dcc", None)
    if found is not None and getattr(found, "name", "") == "zbrush":
        return found
    from tik_bridge.handlers.zbrush import ZBrushHandler

    return ZBrushHandler()


def run(label: str, action: Callable[[], Any]) -> Any:
    """Run an export; ZBrush's error becomes a :class:`PluginFailure`."""
    try:
        return action()
    except (RuntimeError, ValueError, OSError) as exc:
        text = str(exc).strip() or type(exc).__name__
        raise PluginFailure("%s failed: %s" % (label, text.splitlines()[0]), text) from exc
