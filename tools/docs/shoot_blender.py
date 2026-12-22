"""Take the documentation's Blender pictures: a real Blender with the hub attached to it.

    python tools/docs/demo_project.py /srv/northlight
    python tools/docs/shoot_blender.py /srv/northlight /opt/blender-4.2/blender

Linux only: needs Xvfb, openbox and ImageMagick's ``import``, PySide6 and Pillow, and Tik
Manager installed into that Blender (``tik dcc install blender``). Blender and the hub open on
a virtual screen, the hub saves, checks and publishes the open scene through Blender, and each
step is photographed into ``docs/source/images/dcc/blender-<step>.webp``.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
DISPLAY = ":97"
os.environ.update(DISPLAY=DISPLAY, QT_QPA_PLATFORM="xcb", QT_SCALE_FACTOR="0.9")

import demo_project  # noqa: E402
import shoot_hub  # noqa: E402

OUT = HERE.parents[1] / "docs" / "source" / "images" / "dcc"


#: Bolt and a small dialog beside him: what is left when the empty part of the screen goes.
CLOSE_UP = (0.02, 0.2, 0.79, 0.8)


def screen(name: str, part=(0, 0, 1, 1), dcc: str = "blender") -> None:
    """The whole screen, or the ``part`` of it (left, top, right and bottom, from 0 to 1)."""
    from PIL import Image

    OUT.mkdir(parents=True, exist_ok=True)
    raw = Path(tempfile.gettempdir()) / "tik-docs-screen.png"
    subprocess.run(["import", "-window", "root", str(raw)], check=True)
    image = Image.open(raw).convert("RGB")
    left, top, right, bottom = part
    box = (left * image.width, top * image.height, right * image.width, bottom * image.height)
    image = image.crop([round(edge) for edge in box])
    image.save(OUT / f"{dcc}-{name}.webp", quality=88, method=6)
    print(f"{dcc}-{name}")


class Set:
    """A DCC (Blender) on a virtual screen, and the hub attached to it."""

    dcc = "Blender"

    def __init__(self, folder: Path, program: str):
        self.runtime = Path(tempfile.mkdtemp(prefix="tik-docs-"))
        self.order = self.runtime / "blender.order"
        env = {**os.environ, **demo_project.environment(folder)}
        del env["XDG_CONFIG_HOME"]  # the DCC's own add-ons folder
        for name in ("QT_SCALE_FACTOR", "QT_QPA_PLATFORM"):
            env.pop(name, None)
        env.update(
            TIK_PROJECT_ROOT=str(folder / "projects" / "The_Lighthouse"),
            TIK_HUB_RUNTIME_DIR=str(self.runtime),
        )
        quiet = {"stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}
        self.started = [
            subprocess.Popen(["Xvfb", DISPLAY, "-screen", "0", "1920x1080x24"], **quiet)
        ]
        time.sleep(1)
        self.started.append(subprocess.Popen(["openbox"], **quiet))
        self.started.append(subprocess.Popen(self.command(program), env=env, **quiet))
        for _ in range(120):
            if (self.runtime / "sidecar.json").exists():
                break
            time.sleep(0.25)
        else:
            raise SystemExit(f"{self.dcc} did not attach: is Tik Manager installed in it?")
        time.sleep(3)
        self.studio = shoot_hub.Studio(folder, [])
        self.window = self.attach(folder)

    def command(self, program: str) -> list[str]:
        """What starts the DCC, filling the screen, with something open."""
        command = [program, "--window-geometry", "0", "0", "1920", "1080"]
        return [*command, "--python", str(HERE / "blender_scene.py"), "--", str(self.order)]

    def attach(self, folder: Path):
        from tik_manager5_hub.api import connect_dcc
        from tik_manager5_hub.main_window import MainWindow

        old = self.studio.window
        settings = old.settings
        old.hide()
        window = MainWindow(connect_dcc(str(self.runtime)), settings, live_updates=False)
        window.attach_dcc()
        window.resize(1390, 800)
        window.show()
        self.studio.window = window
        return window

    def blender(self, code: str) -> None:
        self.order.write_text(code, encoding="utf-8")
        for _ in range(100):
            if not self.order.exists():
                break
            time.sleep(0.1)
        else:
            raise SystemExit(f"Blender did not run: {code}")
        time.sleep(1)

    def step(
        self, name: str | None, open_it, prepare=None, press=None, wait=3.0, part=(0, 0, 1, 1)
    ) -> None:
        """Run ``open_it``, photograph the dialog it opens over Blender, then ``press``
        (a function of the dialog) and give it time, or cancel. With no name there is no picture."""
        from PySide6.QtWidgets import QDialog

        real = QDialog.exec

        def fake(dialog) -> int:
            dialog.show()
            self.place(dialog)
            self.studio.settle(1.5)
            if prepare is not None:
                prepare(dialog)
                self.studio.settle(1.5)
            if name:
                screen(name, part)
            if press is None:
                dialog.hide()
                return int(QDialog.DialogCode.Rejected)
            press(dialog)
            self.studio.settle(wait)
            dialog.hide()
            return QDialog.result(dialog)

        QDialog.exec = fake
        try:
            open_it()
            self.studio.settle(1)
        finally:
            QDialog.exec = real

    @staticmethod
    def place(widget) -> None:
        """Right of Bolt, who stands in the left of the viewport."""
        left, width = 720, 1380
        widget.move(
            left + max(0, (width - widget.width()) // 2), max(80, 530 - widget.height() // 2)
        )
        widget.raise_()

    def beside(self) -> None:
        """The hub against the right edge of the screen, whatever width its bar asked for."""
        self.window.move(int(1905 / 0.9) - self.window.width(), 110)
        self.studio.settle(1)

    def close(self) -> None:
        for process in reversed(self.started):
            process.terminate()
        shutil.rmtree(self.runtime, ignore_errors=True)


def pictures(s: Set, info: dict) -> None:
    w, settle = s.window, s.studio.settle
    w.hide()
    settle(1)
    subprocess.run(["xdotool", "mousemove", "344", "36", "click", "1"], check=False)
    time.sleep(0.4)
    screen("menu")
    subprocess.run(["xdotool", "mousemove", "1500", "900", "key", "Escape"], check=False)
    s.blender("frame(2.75)")
    w.show()
    settle(1)
    w.open_project(info["root"])
    settle(1)
    w.reveal_work(info["model_work"])
    settle(1)
    s.beside()
    screen("hub")

    def describe(dialog) -> None:
        if "name" in dialog.fields:
            dialog.fields["name"].setText("hero")
        dialog.fields["notes"].setPlainText("Bolt, cleaned up for rigging")

    def ok(dialog) -> None:
        dialog.ok_button.click()

    w.hide()
    s.step("save-new-work", w.save_new_work, prepare=describe, press=ok, wait=6, part=CLOSE_UP)
    w.refresh_dcc_state()
    settle(1)

    def notes(dialog) -> None:
        dialog.fields["notes"].setPlainText("Rounder boots, wider visor")

    s.step("new-version", w.increment_version, prepare=notes, press=ok, wait=6, part=CLOSE_UP)

    def check(window) -> None:
        settle(2)
        window.notes.setPlainText("Ready for rigging")
        window.validate()
        settle(4)

    def publish(window) -> None:
        window.publish()
        for _ in range(60):
            settle(0.25)
            if window.result is not None:
                break
        print("published:", (window.result or {}).get("message"))

    s.step("publish", w.publish_scene, prepare=check, press=publish)
    w.show()
    w.reload()
    settle(2)
    w.show_scene_work()
    w.works_panel.set_tab(1)
    settle(3)
    s.beside()
    screen("published")
    hero = w.works_panel.selected_version()

    # A shot that references what was just published.
    s.blender("bpy.ops.wm.read_homefile(use_empty=False)\nfill()\nclear()")
    w.refresh_dcc_state()
    settle(1)
    w.import_publish(hero, reference=True)
    settle(4)
    s.blender("frame(2.75)")
    category = next(
        n
        for n in w.nodes
        if n["kind"] == "category" and n["parent_id"] == info["task:SH0020"]
        and n["label"] == "Animation"
    )  # fmt: skip
    w.focus_record(category["id"])
    settle(1)
    w.hide()

    def shot(dialog) -> None:
        dialog.fields["name"].setText("lookback")
        dialog.fields["notes"].setPlainText("Bolt looks back at the lamp")

    s.step(None, lambda: w.save_new_work(category=category), prepare=shot, press=ok, wait=6)
    w.refresh_dcc_state()
    settle(1)
    s.step("inventory", w.show_inventory, prepare=lambda d: settle(2))


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        raise SystemExit(__doc__)
    stage = Set(Path(argv[0]).resolve(), argv[1])
    try:
        pictures(stage, stage.studio.info)
    finally:
        stage.close()
    return 0


if __name__ == "__main__":
    code = 1
    try:
        code = main(sys.argv[1:])
    except BaseException:
        import traceback

        traceback.print_exc()
    sys.stdout.flush()
    os._exit(code)
