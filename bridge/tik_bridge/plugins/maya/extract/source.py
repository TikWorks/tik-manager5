"""Source: the Maya scene itself, saved as a copy (TM4's ``extract/source.py``).

Fixed from TM4: the scene's modified flag is put back (TM4's save-as-and-rename-back left
an unsaved scene looking saved, and an ``.ma`` scene set to save as Maya Binary), an
untitled scene is exported instead of being renamed to nothing, and the file type (``.mb``
or ``.ma``) is a setting.

Python 3.9 syntax: this runs inside Maya.
"""

from __future__ import annotations

from pathlib import Path
from typing import List

from tik_bridge.plugins.maya import _extract, _maya
from tik_manager5.plugins.api import ExtractedElement, Extractor, PluginContext
from tik_manager5.plugins.settings import Setting

#: Extension -> ``cmds.file(type=...)``.
FILE_TYPES = {".mb": "mayaBinary", ".ma": "mayaAscii"}


class Source(Extractor):
    """Save a copy of the open scene into the publish version."""

    name = "source"
    label = "Source Scene"
    dcc = "maya"
    role = "source"
    extensions = (".mb", ".ma")
    uses_publish_version = False
    settings = {
        "file_type": Setting(
            ".mb",
            type="str",
            label="File Type",
            choices=(".mb", ".ma"),
            help="Maya Binary (.mb, TM4's choice) or Maya ASCII (.ma).",
        ),
    }

    def extract(self, output_dir: Path, context: PluginContext) -> List[ExtractedElement]:
        values = _extract.category_settings(self, context)
        extension = values.get("file_type") or ".mb"
        if extension not in FILE_TYPES:
            extension = ".mb"
        target = _extract.output_file(self, output_dir, context, extension)
        save_copy(str(target.as_posix()), FILE_TYPES[extension])
        return [self.element(target)]


def save_copy(path: str, file_type: str) -> None:
    """Write the open scene to ``path`` and leave the scene's name and state as they were."""
    cmds = _maya.cmds()
    original = cmds.file(query=True, sceneName=True)
    with _extract.keep_modified():
        if not original:
            # Untitled: there is no name to rename back to, so export everything.
            try:
                cmds.file(
                    path,
                    exportAll=True,
                    preserveReferences=True,
                    type=file_type,
                    force=True,
                )
            except RuntimeError as exc:
                raise _extract.failure("Source scene", exc) from exc
            return
        # A save-as keeps everything a save keeps (references, file info, settings).
        original_type = cmds.file(query=True, type=True)
        cmds.file(rename=path)
        try:
            cmds.file(save=True, type=file_type, force=True)
        except RuntimeError as exc:
            raise _extract.failure("Source scene", exc) from exc
        finally:
            cmds.file(rename=original)
            if original_type:
                # Saving with ``type`` sets the scene's type; a later Ctrl+S must not
                # write Maya Binary into the artist's .ma.
                if isinstance(original_type, (list, tuple)):
                    original_type = original_type[0]
                cmds.file(type=original_type)
