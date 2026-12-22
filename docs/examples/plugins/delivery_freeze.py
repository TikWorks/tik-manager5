"""A hook: no publish while a DELIVERY_FREEZE file sits above the scene (worked example,
docs/source/developers_guide.md). Put the file in the project folder to freeze every
publish, or in one sequence's folder to freeze only that sequence.
Try it: ``tik plugins test delivery_freeze shot.ma``.
"""

from pathlib import Path

from tik_manager5.plugins import Hook

FREEZE = "DELIVERY_FREEZE"


class DeliveryFreeze(Hook):
    name = "delivery_freeze"
    label = "Delivery freeze"
    dcc = "*"
    version = "1"
    records = ("publish_version",)  # publishes only; add "work_version" for saves
    actions = ("publish",)
    stage = "before_extract"  # runs as a workflow step, before any file is written

    def pre(self, event):
        scene = event.context.dcc.get_scene_file() if event.context else None
        if not scene:
            return
        for folder in Path(scene).resolve().parents:
            freeze = folder / FREEZE
            if freeze.is_file():
                why = freeze.read_text().strip() or "ask production"
                self.veto(f"deliveries are frozen ({why})")

    def post(self, event):
        # Runs once the publish version exists; the line is shown and recorded with it.
        number = event.record.body["number"]
        return f"v{number:03d} of {event.info.get('work', 'the work')} is free to deliver."
