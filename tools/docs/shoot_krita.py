"""Take the documentation's Krita pictures: a real Krita with the hub attached to it.

    python tools/docs/demo_project.py /srv/northlight
    python tools/docs/shoot_krita.py /srv/northlight /opt/krita/AppRun

``/opt/krita`` is what ``krita-5.3.5-x86_64.AppImage --appimage-extract`` unpacks.
Krita for Linux comes without Python's SQLite module, which Tik Manager needs, so this lends it
the one of the system's Python of the same version (3.13 for Krita 5.3: ``apt install python3.13``).
Linux only: needs what ``shoot_blender.py`` needs, and Tik Manager installed into Krita
(``tik dcc install krita``). Krita paints on the lighthouse concept, the hub saves it as a
work through Krita, and both steps are photographed into
``docs/source/images/dcc/krita-<step>.webp``.
"""

from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import shoot_blender  # noqa: E402

#: The part of the key art with Bolt and the lighthouse, in its own pixels, and its new width.
CROP, WIDTH = (205, 0, 485, 360), 1400
#: Where things are in a Krita that fills the screen, and how far the page moves for the hub.
MENU, CANVAS, ASIDE = (583, 11), (860, 500), 430
#: The unpacked Krita does not find the system's font settings, and picks a serif font.
FONTS = """<fontconfig>
<dir>/usr/share/fonts</dir>
<cachedir prefix="xdg">fontconfig</cachedir>
<match><edit name="family" mode="prepend" binding="strong"><string>Inter</string></edit></match>
</fontconfig>
"""


def screen(name: str) -> None:
    shoot_blender.screen(name, dcc="krita")


def xdotool(*words) -> None:
    subprocess.run(["xdotool", *(str(word) for word in words)], check=False)
    time.sleep(0.5)


class Set(shoot_blender.Set):
    """Krita on a virtual screen, and the hub attached to it."""

    dcc = "Krita"

    def __init__(self, folder: Path, program: str):
        from PIL import Image

        self.art = folder / "art" / "lighthouse_concept.png"
        self.art.parent.mkdir(exist_ok=True)
        art = Image.open(HERE / "demo" / "key_art.jpg").crop(CROP)
        height = round(WIDTH * art.height / art.width)
        art.resize((WIDTH, height), Image.Resampling.LANCZOS).save(self.art)
        super().__init__(folder, program)

    def command(self, program: str) -> list[str]:
        home = Path(program).parent / "usr"  # Krita's own Python, which AppRun does not set
        lent = self.runtime / "lent"
        lent.mkdir()
        version = next((home / "lib").glob("python3.*")).name
        module = next(Path("/usr/lib", version, "lib-dynload").glob("_sqlite3.*.so"))
        (lent / module.name).symlink_to(module)
        python = [f"PYTHONHOME={home}", f"PYTHONPATH={lent}"]
        fonts = self.runtime / "fonts.conf"
        fonts.write_text(FONTS, encoding="utf-8")
        python.append(f"FONTCONFIG_FILE={fonts}")
        return ["env", *python, program, "--nosplash", str(self.art)]


def pictures(s: Set, info: dict) -> None:
    w, settle = s.window, s.studio.settle
    w.hide()
    settle(4)
    found = ["search", "--onlyvisible", "--class", "krita"]
    xdotool(*found, "windowsize", "--sync", 1920, 1078, "windowmove", 0, 0, "windowactivate")
    xdotool("mousemove", *CANVAS, "key", "2")  # fit the page
    settle(1)
    xdotool("mousemove", *MENU, "click", 1)
    screen("menu")
    xdotool("key", "Escape", "key", "Escape")

    w.open_project(info["root"])
    settle(1)
    lookdev = next(
        n
        for n in w.nodes
        if n["kind"] == "category" and n["parent_id"] == info["task:Lighthouse"]
        and n["label"] == "LookDev"
    )  # fmt: skip

    def describe(dialog) -> None:
        dialog.fields["name"].setText("concept")
        dialog.fields["notes"].setPlainText("Dusk colours, lamp still off")

    def ok(dialog) -> None:
        dialog.ok_button.click()

    s.step(None, lambda: w.save_new_work(category=lookdev), prepare=describe, press=ok, wait=6)
    # Drag the page left, beside the hub.
    x, y = CANVAS
    xdotool("mousemove", x, y, "mousedown", 2, "mousemove", x - 200, y)
    xdotool("mousemove", x - ASIDE, y, "mouseup", 2, "mousemove", 1780, 500)
    w.refresh_dcc_state()
    w.show()
    w.reload()
    settle(2)
    w.show_scene_work()
    settle(2)
    if s.studio.app.focusWidget():
        s.studio.app.focusWidget().clearFocus()
    s.beside()
    screen("hub")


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
