"""Standalone handler: no DCC. Ported in spirit from TM4's ``dcc/standalone``.

A "save" copies a source file (or writes a placeholder) to the work version path;
``open`` hands the file to the operating system's default application. The
open scene and its input stamps are kept in memory, which also makes this
handler a convenient base for tests.

Python 3.9 syntax.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from typing import Dict, List, Optional, Tuple

from tik_bridge.handlers.base import DccHandler

__all__ = ["StandaloneHandler", "open_with_default_app"]


def open_with_default_app(path: str) -> None:
    """Open ``path`` with the OS default application, without waiting for it."""
    path = str(path)
    if sys.platform.startswith("win"):
        os.startfile(path)  # type: ignore[attr-defined]
    elif sys.platform == "darwin":
        subprocess.Popen(["open", path])
    else:
        subprocess.Popen(["xdg-open", path])


class StandaloneHandler(DccHandler):
    name = "standalone"
    #: Its stamps live only while the session runs, so a save cannot tell what the file
    #: still holds: the engine's ingest records carry its inputs (TM5-175).
    stamps_inputs = False

    def __init__(
        self,
        formats: Optional[List[str]] = None,
        source_path: Optional[str] = None,
        launch: bool = True,
        name: Optional[str] = None,
        file_formats: Optional[List[str]] = None,
        dcc_name: Optional[str] = None,
    ):
        """``file_formats`` and ``dcc_name`` are older spellings of ``formats`` and ``name``."""
        name = name or dcc_name
        if name:
            self.name = name
        formats = formats if formats is not None else file_formats
        if formats is None:
            ext = os.path.splitext(source_path)[1] if source_path else ""
            formats = [ext or ".txt"]
        self.formats = list(formats)
        #: The file or folder a save copies. None writes a placeholder, as TM4.
        self.source_path = source_path
        #: False keeps ``open`` from launching anything (tests, headless).
        self.launch = launch
        self.modified = False
        self._scene: Optional[str] = None
        self._stamps: Dict[str, Tuple[str, int]] = {}

    def get_dcc_version(self) -> str:
        return "%d.%d" % sys.version_info[:2]

    def _save_as(self, abs_path: str) -> str:
        if self.source_path and os.path.isdir(self.source_path):
            shutil.copytree(self.source_path, abs_path)
        elif self.source_path:
            shutil.copyfile(self.source_path, abs_path)
        else:
            with open(abs_path, "w") as handle:
                handle.write("tik standalone placeholder\n")
        self._scene = os.path.abspath(abs_path)
        self.modified = False
        return abs_path

    def _save(self, abs_path: str) -> None:
        if (
            self.source_path
            and os.path.isfile(self.source_path)
            and os.path.abspath(self.source_path) != os.path.abspath(abs_path)
        ):
            shutil.copyfile(self.source_path, abs_path)
        self.modified = False

    def open(self, path, force: bool = True) -> None:
        self._scene = os.path.abspath(os.fspath(path))
        self.modified = False
        if self.launch:
            open_with_default_app(self._scene)

    def is_modified(self) -> bool:
        return self.modified

    def current_scene(self) -> Optional[str]:
        return self._scene

    def iter_input_stamps(self):
        for node, (publish_version_id, number) in self._stamps.items():
            yield publish_version_id, number, node

    def write_input_stamp(self, node, publish_version_id: str, number: int) -> None:
        self._stamps[str(node)] = (str(publish_version_id), int(number))
