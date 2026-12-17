"""Tik Manager's main window opened from a tool's own document (Face Designer's scheme, Shape
Author's working file, or a tool registered from its own package), attached to that document.

Trigger's File > Tik Manager attaches the hub to the Trigger session (``launch.ATTACH``), so
its Save New Work writes a ``.tr``. A tool's "Tik Manager Main UI" opens the hub attached to
the tool's document instead: its Save New Work, New Version and Load act on that document,
in the tool's own format, through the tool's own write and open. Each document kind has its
own attachment (its own sidecar), so the session's hub and a tool's hub never mix.

Python 3.9 syntax: this runs inside Maya.
"""

from __future__ import annotations

import os
from typing import Callable, Dict, Optional

from tik_bridge.handlers.base import DccHandler
from tik_bridge.hub_attach import HubAttach

__all__ = ["DocumentSource", "ToolDocumentHandler", "launch_document"]


class DocumentSource:
    """What a tool tells the hub about its open document: ``path()`` (``""`` when it is not
    saved), ``write(path) -> bool`` (the tool saves its document there), ``open_path(path)
    -> bool`` (the tool opens that file) and ``modified() -> bool``."""

    def __init__(
        self,
        path: Callable[[], str],
        write: Callable[[str], object],
        open_path: Optional[Callable[[str], object]] = None,
        modified: Optional[Callable[[], bool]] = None,
    ):
        self.path = path
        self.write = write
        self.open_path = open_path
        self.modified = modified or (lambda: False)


class ToolDocumentHandler(DccHandler):
    """The scene handler of a tool's open document: the hub's Save New Work and New Version
    have the tool write it in its format, and Load has the tool open the file."""

    CAPABILITIES = frozenset()

    def __init__(self, dcc: str, formats, source: DocumentSource):
        self.name = dcc
        self.formats = list(formats)
        self.source = source

    def current_scene(self) -> Optional[str]:
        path = str(self.source.path() or "")
        return os.path.normpath(path) if path else None

    def is_modified(self) -> bool:
        return bool(self.source.modified())

    def _save_as(self, abs_path: str) -> str:
        if not self.source.write(abs_path):
            raise RuntimeError("the document was not saved, so no version was made")
        return abs_path

    def _save(self, abs_path: str) -> None:
        self._save_as(abs_path)

    def open(self, path, force: bool = True) -> None:
        if self.source.open_path is None:
            raise RuntimeError("%s opens its documents itself: use its Open" % self.name)
        if not force and self.is_modified():
            raise RuntimeError("The document has unsaved changes.")
        if not self.source.open_path(str(path)):
            raise RuntimeError("%s did not open %s" % (self.name, path))

    def main_window(self):
        try:
            from maya import OpenMayaUI as omui
        except ImportError:
            return None
        from tik_bridge import qt

        try:
            pointer = omui.MQtUtil_mainWindow()
        except AttributeError:  # Maya 2025+
            pointer = omui.MQtUtil.mainWindow()
        return qt.wrap_instance(pointer, qt.QtWidgets.QMainWindow) if pointer else None


#: One attachment per document kind, made at the first launch.
_ATTACHED: Dict[str, HubAttach] = {}
#: The document each kind's hub acts on: the last tool window that opened it.
_SOURCES: Dict[str, DocumentSource] = {}


def _attachment(kind: str, dcc: str, formats) -> HubAttach:
    from tik_bridge.trigger3_setup import launch

    found = _ATTACHED.get(kind)
    if found is None:

        class _Attach(HubAttach):
            def host(self):
                launch.MAIN.install()  # on the main thread: the tool's menu click
                return super().host()

        found = _Attach(
            lambda: ToolDocumentHandler(dcc, formats, _SOURCES[kind]),
            "Maya 2023 or newer",
            call_in_main=launch.MAIN.call,
            tell=launch._tell,
            flash=launch._flash,
            ask_notes=launch._ask_notes,
        )
        _ATTACHED[kind] = found
    return found


def launch_document(kind: str, dcc: str, formats, source: DocumentSource):
    """Open (or raise) the hub attached to a tool's document of ``kind``, a work of the tool
    ``dcc`` saved as ``formats`` (preferred first)."""
    _SOURCES[kind] = source
    return _attachment(kind, dcc, formats).show_hub()
