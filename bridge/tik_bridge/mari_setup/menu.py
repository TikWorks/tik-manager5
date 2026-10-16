"""The Tik Manager menu in Mari's menu bar (TM4's three actions, under ``MainWindow/Tik
Manager``) and the project signals that refresh an attached hub. Mari's Scripts folder
script calls :func:`install`.

Python 3.9 syntax: this runs inside Mari.
"""

from __future__ import annotations

from tik_bridge.mari_setup import launch

__all__ = ["MENU", "SIGNALS", "install", "run"]

MENU = "MainWindow/Tik Manager"
#: ``mari.projects`` signals that change what an attached hub shows.
SIGNALS = ("opened", "saved", "closed")


def run(name: str) -> None:
    """A menu action's script calls this."""
    try:
        launch.menu_action(name)
    except Exception as exc:  # never let a click take Mari down
        print("Tik Manager: %s failed: %s" % (name, exc))


def install() -> None:
    import mari

    for name, label, _run in launch.MENU_ACTIONS:
        script = "from tik_bridge.mari_setup import menu; menu.run(%r)" % name
        action = mari.actions.create(label, script)
        mari.menus.addAction(action, MENU)
    for signal in SIGNALS:
        found = getattr(mari.projects, signal, None)
        if found is not None:
            mari.utils.connect(found, launch.notify)
    # Launched from the hub (TM5-174): serve it, so it attaches to this Mari on its own.
    launch.ATTACH.attach_on_start()
