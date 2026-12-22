"""An extractor: the scene's NOTE lines as a text file in the publish version (worked
example, docs/source/developers_guide.md). Try it: ``tik plugins test notes_txt shot.ma``.
"""

from pathlib import Path

from tik_manager5.plugins import Extractor, PluginSkipped


class NotesTxt(Extractor):
    name = "notes_txt"
    label = "Notes"
    dcc = "*"
    version = "1"
    role = "notes"  # ingestors and the hub find elements by role
    extensions = (".txt",)
    optional = True  # the artist may switch it off in the Publish window

    def extract(self, output_dir, context):
        scene = Path(context.dcc.get_scene_file())
        notes = [line for line in scene.read_text().splitlines() if line.startswith("NOTE:")]
        if not notes:
            raise PluginSkipped("The scene has no NOTE lines.")
        path = Path(output_dir) / f"{context.name}_v{context.publish_version:03d}_notes.txt"
        path.write_text("\n".join(notes) + "\n")
        return [self.element(path)]
