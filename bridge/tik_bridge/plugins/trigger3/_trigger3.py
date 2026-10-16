"""Helpers Tik Manager's Trigger3 plugins share. The loader skips this file: its name
starts with ``_``.

Python 3.9 syntax: this runs inside Maya.
"""

from __future__ import annotations

from typing import Any, Callable, Optional

from tik_manager5.plugins.api import PluginContext, PluginFailure


def handler(context: Optional[PluginContext] = None):
    """The run's Trigger3 handler (it may carry Trigger's publish set), or a new one."""
    found = getattr(context, "dcc", None)
    if found is not None and getattr(found, "name", "") == "trigger3":
        return found
    from tik_bridge.handlers.trigger3 import Trigger3Handler

    return Trigger3Handler()


def run(label: str, action: Callable[[], Any]) -> Any:
    """Run an export; Trigger's error becomes a :class:`PluginFailure`."""
    try:
        return action()
    except (RuntimeError, ValueError, OSError) as exc:
        text = str(exc).strip() or type(exc).__name__
        raise PluginFailure("%s failed: %s" % (label, text.splitlines()[0]), text) from exc
