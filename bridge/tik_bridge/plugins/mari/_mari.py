"""Helpers Tik Manager's Mari plugins share. The loader skips this file:
its name starts with ``_``.

Python 3.9 syntax: this runs inside Mari.
"""

from __future__ import annotations

from typing import Any, Callable, Optional

from tik_manager5.plugins.api import PluginContext, PluginFailure


def handler(context: Optional[PluginContext] = None):
    """The run's Mari handler, or a new one."""
    found = getattr(context, "dcc", None)
    if found is not None and getattr(found, "name", "") == "mari":
        return found
    from tik_bridge.handlers.mari import MariHandler

    return MariHandler()


def run(label: str, action: Callable[[], Any]) -> Any:
    """Run an export; Mari's error becomes a :class:`PluginFailure`."""
    try:
        return action()
    except (RuntimeError, ValueError) as exc:
        text = str(exc).strip() or type(exc).__name__
        raise PluginFailure("%s failed: %s" % (label, text.splitlines()[0]), text) from exc


def plural(count: int, word: str, many: str = "") -> str:
    return "%d %s" % (count, word if count == 1 else (many or word + "s"))
