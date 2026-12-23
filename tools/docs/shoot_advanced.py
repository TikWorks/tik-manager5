"""Take the documentation's pictures of advanced publishes, in the real hub, in the demo project.

    python tools/docs/demo_project.py /srv/northlight
    python tools/docs/shoot_advanced.py /srv/northlight [NAME ...]

Needs what ``shoot_hub.py`` needs, and writes ``docs/source/images/hub/advanced-<name>.webp``
beside its pictures. Every picture is a window of the hub as it is on screen. For the artist's
Publish window a stand-in plays Maya's part: it only says which scene is open, and the hub and
the bridge do the rest.

The two plugins of ``demo_plugins.py`` and the advanced publishes are put into the demo project
for the pictures and taken out again, so ``shoot_hub.py`` shows the same project before and after.
"""

from __future__ import annotations

import contextlib
import os
import shutil
import sys
import types
from pathlib import Path

from shoot_hub import HERE, Studio

from tik_bridge.handlers.base import DccHandler

NAME = "anim_usd"
#: Animation's own checks and files, then two steps that use the USD file.
WORKFLOW = {
    "name": NAME,
    "label": "Animation USD",
    "description": "USD for lighting, with a movie to review.",
    "steps": [
        {"id": "unique_names", "kind": "validator", "plugin": "unique_names"},
        {"id": "fps", "kind": "validator", "plugin": "fps"},
        {"id": "source", "kind": "extractor", "plugin": "source"},
        {"id": "usd", "kind": "extractor", "plugin": "usd", "after": ["fps"]},
        {"id": "usd_check", "kind": "validator", "plugin": "usd_check", "after": ["usd"]},
        {
            "id": "usd_preview",
            "kind": "extractor",
            "plugin": "usd_preview",
            "after": ["usd"],
            "when": {"metadata": "stage", "not_equals": "blocking"},
        },
    ],
}


class OpenScene(DccHandler):
    """Maya, as far as the Publish window asks: the scene that is open."""

    name = "maya"
    formats = [".mb"]

    def __init__(self, scene: str):
        self.scene = scene

    def get_dcc_version(self) -> str:
        return "2027"

    def current_scene(self) -> str:
        return self.scene

    def is_modified(self) -> bool:
        return False


class Advanced:
    """The demo project with the plugins and the advanced publishes of the pictures."""

    def __init__(self, studio: Studio):
        self.s, self.api = studio, studio.window.api
        self.root = Path(studio.info["root"])
        self.project = self.api.project["projects"][0]["id"]
        self.plugins = self.root / ".tik" / "plugins" / "demo_plugins.py"
        self.workflows = self.root / ".tik" / "workflows"

    def __enter__(self) -> Advanced:
        from tik_manager5 import cli

        self.plugins.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(HERE / "demo_plugins.py", self.plugins)
        with contextlib.redirect_stdout(sys.stderr):
            cli.main(
                ["studio", "approve-plugins", self.s.info["studio"], "--project", str(self.root)]
            )
        for description in ("First try", "With the check", WORKFLOW["description"]):
            self.save({**WORKFLOW, "description": description})  # each is a version
        self.choose(NAME, "Animation")
        return self

    def __exit__(self, *_error) -> None:
        for category in ("Animation", "Model"):
            self.choose(None, category)
        self.plugins.unlink()
        shutil.rmtree(self.workflows)

    def save(self, document: dict) -> None:
        self.api.call("workflows.save", workflow=document, overwrite=True)

    def choose(self, name: str | None, category: str) -> None:
        self.api.call("workflows.select", record_id=self.project, name=name, categories=[category])

    def editor(self, size=(1360, 640)):
        from tik_manager5_hub.views.graph_editor import GraphEditor

        editor = GraphEditor(
            self.api, self.api.call("plugins.catalog", actions=True), parent=self.s.window
        )
        editor.resize(*size)
        editor.show()
        return editor

    def ready(self, editor) -> None:
        """Wait for the check of the last edit."""
        while editor.checking:
            self.s.settle(0.05)
        editor.view.frame_all()
        self.s.settle(0.2)


def pictures(s: Studio) -> None:
    s.open()
    with Advanced(s) as demo:
        graph(s, demo)
        category(s, demo)
        page(s, demo)
        artist(s, demo)


def graph(s: Studio, demo: Advanced) -> None:
    editor = demo.editor()
    assert editor.open_workflow(NAME)
    demo.ready(editor)
    editor.view.select(["usd_preview"])
    demo.ready(editor)
    s.shot("advanced-graph", editor)
    s.shot("advanced-step", editor, crop=[editor.side], height=478)
    editor.view.select([])
    editor.strip.pick("houdini")
    demo.ready(editor)
    s.shot("advanced-preview", editor)
    editor.strip.pick("")

    # A step that lost its file: the red port and the chip that names it.
    editor.graph.disconnect("usd", "usd_check")
    editor.view.refresh()
    demo.ready(editor)
    s.shot("advanced-problem", editor)
    editor.undo()

    editor.done(0)


def category(s: Studio, demo: Advanced) -> None:
    from tik_manager5_hub.views.settings_dialog import SettingsDialog

    w = s.window
    dialog = SettingsDialog(
        w.api, w.settings, parent=w, page="project/categories", background=w.background
    )
    window = dialog.pages["project/categories"].edit_publish("Model", exec_dialog=False)
    window.resize(1080, 680)
    window.show()
    editor = window.open_advanced(exec_dialog=False)
    editor.resize(1360, 640)
    editor.show()
    demo.ready(editor)
    s.shot("advanced-from-lists", editor)
    assert editor.save()
    editor.reject()
    s.shot("advanced-line", window, crop=[window.advanced_line])
    window.close()


def page(s: Studio, demo: Advanced) -> None:
    from tik_manager5_hub.views.workflows_page import UsedByDialog

    s.dialog("advanced-page", lambda: s.window.open_settings("project/workflows"), size=(1180, 560))
    used = UsedByDialog(demo.api, NAME, ["Model", "Rig", "Layout", "Animation", "Lighting"])
    used.setStyleSheet(s.app.styleSheet())
    used.pick_place(s.info["task:SH0020"])
    used.tick("Animation")
    used.show()
    s.shot("advanced-used-by", used)
    used.close()


def artist(s: Studio, demo: Advanced) -> None:
    from tik_bridge.session import Session, open_engine
    from tik_manager5_hub.views.publish_window import PublishWindow

    # Maya's own plugins load only where its Python module is. None of them runs here.
    sys.modules["maya"] = maya = types.ModuleType("maya")
    sys.modules["maya.cmds"] = maya.cmds = types.ModuleType("maya.cmds")
    engine = open_engine(str(demo.root))
    work = s.info["anim_work"]
    latest = engine.latest_work_version(work)
    session = Session(engine, OpenScene(str(demo.root / latest.body["scene_path"])))

    class Dcc:
        """The one call of the DCC's sidecar the window makes when it opens."""

        def call(self, method: str, **params):
            assert method == "dcc.publish_plan", method
            return session.publish_plan()

    window = PublishWindow(Dcc(), s.window.background)
    window.resize(1000, 700)
    window.show()
    window.load()
    while not window.plan:
        s.settle(0.05)
    window.extracts.selectRow(2)
    s.shot("advanced-publish-window", window)
    window.close()


def main(argv: list[str]) -> int:
    if not argv:
        raise SystemExit(__doc__)
    studio = Studio(Path(argv[0]).resolve(), argv[1:])
    pictures(studio)
    studio.window.background.shutdown()
    return 0


if __name__ == "__main__":
    code = main(sys.argv[1:])
    sys.stdout.flush()
    os._exit(code)  # Qt's own teardown order is not worth waiting for
