"""Helpers Tik Manager's Photoshop plugins share.

The plugins run in Tik Manager's Photoshop host, not inside Photoshop: they ask the
handler (``tik_bridge.handlers.photoshop``), which asks the Tik Manager panel. The loader
skips this file: its name starts with ``_``.

Python 3.9 syntax.
"""

from __future__ import annotations

from typing import Any, Callable, Optional

from tik_manager5.plugins.api import PluginContext, PluginFailure


def handler(context: Optional[PluginContext] = None):
    """The run's Photoshop handler, or a new one."""
    found = getattr(context, "dcc", None)
    if found is not None and getattr(found, "name", "") == "photoshop":
        return found
    from tik_bridge.handlers.photoshop import PhotoshopHandler

    return PhotoshopHandler()


def run(label: str, action: Callable[[], Any]) -> Any:
    """Run a Photoshop step; Photoshop's error (or a lost panel) becomes a
    :class:`PluginFailure` with Photoshop's text."""
    try:
        return action()
    except (RuntimeError, ValueError) as exc:
        text = str(exc).strip() or type(exc).__name__
        raise PluginFailure("%s failed: %s" % (label, text.splitlines()[0]), text) from exc


def plural(count: int, word: str, many: str = "") -> str:
    return "%d %s" % (count, word if count == 1 else (many or word + "s"))
