"""An ingestor: brings a published notes file in (worked example,
docs/source/developers_guide.md). Try it: ``tik plugins test notes_in shot_v001_notes.txt``.

A real ingestor imports or references the file into the open scene with the DCC's own
commands; this one reads it and says what it found, so it runs anywhere.
"""

import sys
from pathlib import Path

from tik_manager5.plugins import Ingestor, InputStamp


class NotesIn(Ingestor):
    name = "notes_in"
    label = "Notes"
    dcc = "*"
    version = "1"
    roles = ("notes",)  # the element roles it accepts
    extensions = (".txt",)
    modes = ("import",)  # add "reference" when the DCC can reference it

    def ingest(self, request, context):
        notes = Path(request.path).read_text().splitlines()
        print(f"Brought in {len(notes)} notes from {request.path.name}", file=sys.stderr)
        # The stamp tells Tik Manager which publish version the scene now uses.
        return InputStamp(request.publish_version_id, request.number)
