"""A Tik tool's own documents as ordinary Tik Manager works.

A Shape Author working file or a Face Designer scheme is a work whose ``dcc`` is the
tool (``tik_manager5.core.dccs.TOOL_SPECS``): each work version is one file of the
tool's format (``face_Model_Shapes_v002.usdc``), in the work's usual place, written by
the tool itself through :class:`DocumentHandler` while Tik Manager saves the version, so
the version records the real file. There is no placeholder, no folder, and nothing reads
a DCC's open scene.

Python 3.9 syntax, standard library only: this runs inside Maya.
"""

from __future__ import annotations

from typing import Callable, Optional, Sequence

__all__ = ["DocumentHandler", "find_work"]


class DocumentHandler:
    """The scene handler of a tool's document: ``save_as(path)`` has the tool write its
    document at ``path`` (``write(path)`` answering whether it did)."""

    folder = False
    stamps_inputs = False

    def __init__(self, dcc: str, formats: Sequence[str], write: Callable[[str], object]):
        self.name = dcc
        self.formats = tuple(formats)
        self._write = write

    def save_as(self, path: str) -> Optional[str]:
        if not self._write(path):
            raise RuntimeError("the document was not saved, so no version was made")
        return None

    def save(self, path: str) -> None:
        """The document written over a work version that is there (``Engine.save``)."""
        self.save_as(path)

    def version(self) -> str:
        return ""

    def thumbnail(self, path: str, width: int = 0, height: int = 0) -> bool:
        return False

    def read_input_stamps(self):
        return ()


def find_work(engine, category_id: str, name: str, dcc: str):
    """The live work ``name`` (as the artist typed it) of ``dcc`` in the category, or
    None: TM4's rule, the same name in another DCC is another work."""
    from tik_manager5.engine import naming

    category = engine.get(category_id)
    task = engine.get(category.parent_id)
    full_name = naming.construct_work_name(
        task.body.get("name", ""), category.body.get("name", ""), name.strip()
    )
    key, dcc_key = naming.collision_key(full_name), naming.collision_key(dcc)
    for work in engine.children(category_id, "work"):
        if (
            naming.collision_key(work.body.get("name", "") or "_") == key
            and naming.collision_key(work.body.get("dcc", "") or "_") == dcc_key
        ):
            return work
    return None
