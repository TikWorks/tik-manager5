"""Starting the hub.

``tik-hub [PROJECT_ROOT] [--focus ID] [--runtime-dir DIR] [--smoke] [--version]``
``tik-hub --pick KIND [--extensions .tr,.trg] [--published] [PROJECT_ROOT]``
``tik-hub --dialog publish|increment|review --runtime-dir DIR [PROJECT_ROOT]``
``tik-hub --new-work DCC --category ID [--name NAME] PROJECT_ROOT``

Also reads ``TIK_PROJECT_ROOT`` and ``TIK_FOCUS_ID``, which a DCC's shelf sets. With
``--runtime-dir`` the hub attaches to the DCC whose discovery file is there (the DCC's
"Tik Manager" button passes it). Without a project the hub reopens the last one, or shows
its project picker. ``--pick`` shows only the version picker (TM5-168) and prints the
chosen version as one JSON line (``tik_bridge.picker``), exiting 1 when cancelled;
``--published`` offers only published versions (a field that only reads).
``--dialog`` is a DCC menu's Publish Scene, New Version or Send to Review: only that dialog
of the hub, in front of the DCC, and the hub exits when it closes (``scene_dialogs``); the
full hub opens instead when the DCC's scene is no work version (Send to Review says to save
it first). ``--new-work`` is Save New Work for
a file the DCC writes itself (Trigger's data): only that dialog, starting at
``--category``; it prints where and what name as one JSON line and writes nothing
(``data_work``). ``--smoke`` opens the project with
no window and exits 0 when that worked, for the installers' smoke tests.
"""

from __future__ import annotations

from tik_manager5_hub import startup_clock

startup_clock.mark("python")

import argparse  # noqa: E402
import os  # noqa: E402
import sys  # noqa: E402
from typing import TYPE_CHECKING  # noqa: E402

if TYPE_CHECKING:
    from tik_manager5_hub.api import HubApi
    from tik_manager5_hub.main_window import MainWindow

__all__ = ["close_on_exit", "main", "parse_args"]


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="tik-hub", description="Tik Manager 5's hub.")
    parser.add_argument("project", nargs="?", help="project folder to open")
    parser.add_argument("--focus", help="a record id to show once the project is open")
    parser.add_argument("--runtime-dir", help="attach to the DCC serving from this folder")
    parser.add_argument("--no-attach", action="store_true", help="ignore --runtime-dir")
    parser.add_argument("--smoke", action="store_true", help="open the project and exit")
    parser.add_argument("--version", action="store_true", help="print the version and exit")
    parser.add_argument("--pick", metavar="KIND", help="pick a version's path and print it")
    parser.add_argument(
        "--dialog",
        choices=("publish", "increment", "review"),
        help="show only this scene dialog",
    )
    parser.add_argument("--extensions", default="", help="with --pick: .tr,.trg (any if empty)")
    parser.add_argument(
        "--published", action="store_true", help="with --pick: published versions only"
    )
    parser.add_argument(
        "--new-work", metavar="DCC", help="ask where a new work of this DCC goes and print it"
    )
    parser.add_argument("--category", default="", help="with --new-work: the category to start at")
    parser.add_argument("--name", default="", help="with --new-work: the suggested work name")
    # Accepted for compatibility with launchers made for the earlier hub; unused.
    parser.add_argument("--python", help=argparse.SUPPRESS)
    parser.add_argument("--engine-path", help=argparse.SUPPRESS)
    return parser.parse_args(argv)


def smoke(project: str | None) -> int:
    from tik_manager5_hub.api import HubError, local_api

    api = local_api()
    hello = api.hello()
    print(f"engine {hello.get('engine_version')} on Python {hello.get('python_version')}")
    if project:
        try:
            opened = api.open_project(project)
        except HubError as exc:
            print(f"could not open {project}: {exc.message}", file=sys.stderr)
            return 1
        nodes = api.call("project.tree")["nodes"]
        print(f"opened {opened['project_root']}: {len(nodes)} records in the tree")
    # Build the main window off screen, so a broken Qt install fails here and not on a desk.
    import tempfile

    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6 import __version__ as pyside_version
    from PySide6.QtWidgets import QApplication

    from tik_manager5_hub.main_window import MainWindow
    from tik_manager5_hub.settings import HubSettings

    app = QApplication.instance() or QApplication(sys.argv[:1])
    with tempfile.TemporaryDirectory() as scratch:
        settings = HubSettings.load(os.path.join(scratch, "hub.json"))
        window = MainWindow(api, settings, live_updates=False)
        window.background.shutdown()
        window.deleteLater()
    app.processEvents()
    print(f"main window built with PySide6 {pyside_version}")
    print("smoke ok")
    return 0


def pick(
    project: str | None,
    kind: str,
    extensions: str,
    settings=None,
    published_only: bool = False,
) -> int:
    """``--pick``: the version picker on ``project`` (else the last one opened); prints
    the chosen version as JSON. 0 when one was chosen, 1 otherwise."""
    import json

    from PySide6.QtWidgets import QApplication

    from tik_manager5_hub import (
        qt_boot,  # noqa: F401 - first: Qt without the source scan
        theme,
    )
    from tik_manager5_hub.api import HubError, local_api
    from tik_manager5_hub.settings import HubSettings
    from tik_manager5_hub.views.picker_dialog import PickerDialog

    app = QApplication.instance() or QApplication(sys.argv[:1])
    app.setStyle("Fusion")
    settings = settings or HubSettings.load()
    theme.apply_theme(app, settings.theme)
    root = project or (settings.recent_projects[0] if settings.recent_projects else None)
    if not root:
        print("tik-hub: no project to pick from", file=sys.stderr)
        return 1
    api = local_api()
    try:
        api.hello()
        api.open_project(root)
    except HubError as exc:
        print(f"tik-hub: could not open {root}: {exc.message}", file=sys.stderr)
        return 1
    opened = [api]

    def open_project(other: str):
        found = local_api()
        found.hello()
        found.open_project(other)
        opened.append(found)
        return found

    dialog = PickerDialog(
        api,
        kind,
        [extension.strip() for extension in extensions.split(",") if extension.strip()],
        published_only=published_only,
        projects=settings.recent_projects,
        open_project=open_project,
    )
    try:
        dialog.exec()
    finally:
        for each in opened:
            each.close_project()
    if not dialog.chosen:
        return 1
    print(json.dumps(dialog.chosen, sort_keys=True), flush=True)
    return 0


def new_work(project: str | None, dcc: str, category_id: str, name: str, settings=None) -> int:
    """``--new-work``: the Save New Work dialog on ``project``; prints where and what name
    as JSON. 0 when chosen, 1 otherwise."""
    import json

    from PySide6.QtWidgets import QApplication

    from tik_manager5_hub import (
        qt_boot,  # noqa: F401 - first: Qt without the source scan
        theme,
    )
    from tik_manager5_hub.api import HubError, local_api
    from tik_manager5_hub.data_work import run_new_work
    from tik_manager5_hub.settings import HubSettings

    app = QApplication.instance() or QApplication(sys.argv[:1])
    app.setStyle("Fusion")
    settings = settings or HubSettings.load()
    theme.apply_theme(app, settings.theme)
    if not project:
        print("tik-hub: --new-work needs the project", file=sys.stderr)
        return 1
    api = local_api()
    try:
        api.hello()
        chosen = run_new_work(api, project, category_id, dcc, name)
    except HubError as exc:
        print(f"tik-hub: {project}: {exc.message}", file=sys.stderr)
        return 1
    if not chosen:
        return 1
    print(json.dumps(chosen, sort_keys=True), flush=True)
    return 0


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    from tik_manager5_hub import __version__

    if args.version:
        print(f"Tik Manager hub {__version__}")
        return 0
    project = args.project or os.environ.get("TIK_PROJECT_ROOT") or None
    focus = args.focus or os.environ.get("TIK_FOCUS_ID") or None
    if args.smoke:
        return smoke(project)
    if args.pick:
        return pick(project, args.pick, args.extensions, published_only=args.published)
    if args.new_work:
        return new_work(project, args.new_work, args.category, args.name)

    from PySide6.QtCore import Qt
    from PySide6.QtGui import QFont, QIcon
    from PySide6.QtWidgets import QApplication, QMessageBox

    from tik_manager5_hub import (
        qt_boot,  # noqa: F401 - first: Qt without the source scan
        theme,
    )
    from tik_manager5_hub.api import HubError, connect_dcc, local_api
    from tik_manager5_hub.main_window import MainWindow
    from tik_manager5_hub.settings import HubSettings

    startup_clock.mark("imports")
    QApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )
    app = QApplication.instance() or QApplication(sys.argv[:1])
    app.setApplicationName("Tik Manager")
    app.setOrganizationName("Tik")
    app.setStyle("Fusion")
    font = QFont(app.font())
    font.setFamilies(["Inter", "Segoe UI", "SF Pro Text", "Helvetica Neue", "Arial"])
    app.setFont(font)
    from tik_manager5_hub import icons

    icon = icons.path("tik_hub.png")  # the one icon folder, tik_bridge.icons
    if icon:
        app.setWindowIcon(QIcon(icon))
    settings = HubSettings.load()
    theme.apply_theme(app, settings.theme)
    from tik_manager5.support import logs

    logs.start("hub")
    startup_clock.mark("qt")

    api = None
    if args.runtime_dir and not args.no_attach:
        try:
            # Taken only once every step passed: after a failure the hub opens on its own,
            # as it says, never through the DCC (which may already have a hub, TM5-155).
            dcc_api = connect_dcc(args.runtime_dir)
            if args.dialog:
                from tik_manager5_hub.scene_dialogs import run_scene_dialog

                root = project or (
                    settings.recent_projects[0] if settings.recent_projects else None
                )
                code = run_scene_dialog(dcc_api, args.dialog, root, settings)
                if code is not None:
                    return code
            if (dcc_api.dcc or {}).get("hub_attached"):
                # One hub per DCC (TM5-155): bring the one already attached forward.
                dcc_api.raw("dcc.raise_hub")
                return 0
            api = dcc_api
        except (OSError, ValueError, HubError) as exc:
            QMessageBox.warning(
                None,
                "Tik Manager",
                f"Could not connect to the DCC that opened the hub ({exc}). "
                "The hub opens on its own instead.",
            )
    if api is None:
        api = local_api()
        api.hello()

    window = MainWindow(api, settings)
    startup_clock.mark("window")
    root = project or (settings.recent_projects[0] if settings.recent_projects else None)
    if root:
        window.show_opening(root)  # straight into the project, no start page first
    window.show()
    window.attach_dcc()
    if window.own_by_dcc():
        # Opened from a DCC's menu: come up in front of it, not behind (3ds Max).
        window.bring_to_front()
    if root:
        # A failed open shows why on the start page and keeps the project in the recent
        # list: a network drive that is not connected yet must not cost the project.
        window.open_project(root, focus=focus)
    if startup_clock.enabled():
        _time_startup(app, window)
    code = app.exec()
    close_on_exit(window, api)
    return code


def _time_startup(app, window: MainWindow) -> None:
    """``TIK_HUB_TIMING``: note the first frame, then report once nothing is loading."""
    from PySide6.QtCore import QTimer

    QTimer.singleShot(0, lambda: startup_clock.mark("painted"))
    checks = {"quiet": 0}

    def check():
        if window._opening or window.background.busy():
            checks["quiet"] = 0
        else:
            checks["quiet"] += 1
        if checks["quiet"] < 3:  # nothing loading for 3 checks in a row
            return
        timer.stop()
        startup_clock.mark("idle")
        startup_clock.report(project=window.api.project_root if window.api.is_open else "")
        if os.environ.get("TIK_HUB_TIMING_EXIT"):
            app.quit()

    timer = QTimer(window, interval=20)
    timer.timeout.connect(check)
    timer.start()


def close_on_exit(window: MainWindow, api: HubApi) -> None:
    """Close the project the window works through: after it adopted a DCC it launched,
    that is the DCC's sidecar, which runs on and would keep the project open; then the
    API the hub started with, should it differ (closing twice does nothing)."""
    window.background.shutdown()
    window.api.close_project()
    if api is not window.api:
        api.close_project()
