"""Starting the hub.

``tik-hub [PROJECT_ROOT] [--focus ID] [--runtime-dir DIR] [--smoke] [--version]``

Also reads ``TIK_PROJECT_ROOT`` and ``TIK_FOCUS_ID``, which a DCC's shelf sets. With
``--runtime-dir`` the hub attaches to the DCC whose discovery file is there (the DCC's
"Tik Manager" button passes it). Without a project the hub reopens the last one, or shows
its project picker. ``--smoke`` opens the project with no window and exits 0 when that
worked, for the installers' smoke tests.
"""

from __future__ import annotations

import argparse
import os
import sys

__all__ = ["main", "parse_args"]


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="tik-hub", description="Tik Manager 5's hub.")
    parser.add_argument("project", nargs="?", help="project folder to open")
    parser.add_argument("--focus", help="a record id to show once the project is open")
    parser.add_argument("--runtime-dir", help="attach to the DCC serving from this folder")
    parser.add_argument("--no-attach", action="store_true", help="ignore --runtime-dir")
    parser.add_argument("--smoke", action="store_true", help="open the project and exit")
    parser.add_argument("--version", action="store_true", help="print the version and exit")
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

    from PySide6.QtCore import Qt
    from PySide6.QtGui import QFont, QIcon
    from PySide6.QtWidgets import QApplication, QMessageBox

    from tik_manager5_hub import theme
    from tik_manager5_hub.api import HubError, connect_dcc, local_api
    from tik_manager5_hub.main_window import MainWindow
    from tik_manager5_hub.settings import HubSettings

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
    icon = os.path.join(os.path.dirname(__file__), "resources", "tik.png")
    if os.path.isfile(icon):
        app.setWindowIcon(QIcon(icon))
    settings = HubSettings.load()
    theme.apply_theme(app, settings.theme)

    api = None
    if args.runtime_dir and not args.no_attach:
        try:
            api = connect_dcc(args.runtime_dir)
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
    window.show()
    window.attach_dcc()
    window.own_by_dcc()
    root = project or (settings.recent_projects[0] if settings.recent_projects else None)
    if root:
        opened = window.open_project(root, focus=focus)
        if not opened and not project:
            # The last project is gone; the picker says so.
            settings.forget_project(root)
            settings.save()
            window.start_page.set_recent(settings.recent_projects)
    code = app.exec()
    window.background.shutdown()
    api.close_project()
    return code
