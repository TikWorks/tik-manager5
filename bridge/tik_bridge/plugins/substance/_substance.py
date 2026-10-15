"""Helpers Tik Manager's Substance Painter plugins share. The loader skips this file:
its name starts with ``_``.

Python 3.9 syntax: this runs inside Substance Painter.
"""

from __future__ import annotations

from typing import Any, Callable, Optional

from tik_manager5.plugins.api import PluginContext, PluginFailure


def handler(context: Optional[PluginContext] = None):
    """The run's Substance Painter handler, or a new one."""
    found = getattr(context, "dcc", None)
    if found is not None and getattr(found, "name", "") == "substance":
        return found
    from tik_bridge.handlers.substance import SubstanceHandler

    return SubstanceHandler()


def run(label: str, action: Callable[[], Any]) -> Any:
    """Run an export; Substance Painter's error becomes a :class:`PluginFailure`."""
    try:
        return action()
    except (RuntimeError, ValueError) as exc:
        text = str(exc).strip() or type(exc).__name__
        raise PluginFailure("%s failed: %s" % (label, text.splitlines()[0]), text) from exc


def plural(count: int, word: str, many: str = "") -> str:
    return "%d %s" % (count, word if count == 1 else (many or word + "s"))
