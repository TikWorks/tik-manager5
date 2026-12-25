"""The hub's one window: projects, the structure tree, works and versions, details.

Opened from a DCC's shelf it is also that DCC's Tik Manager window: the DCC bar shows the
open scene, and Save New Work, New Version, Ingest Version, Publish Scene, Load,
Import and Reference run inside the DCC. Opened on its own none of that shows, and Open
starts the right DCC on the scene instead.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import TYPE_CHECKING, Any

from PySide6.QtCore import QEventLoop, QPoint, Qt, QTimer
from PySide6.QtGui import QAction, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMenu,
    QPushButton,
    QSplitter,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from tik_manager5_hub import startup_clock, theme
from tik_manager5_hub.actions import DccActions, StructureActions, VersionActions
from tik_manager5_hub.api import HubApi, HubError
from tik_manager5_hub.browse import categories_for
from tik_manager5_hub.dccs import display_name, normalise_dcc
from tik_manager5_hub.first_run import FirstRunActions
from tik_manager5_hub.help import HelpActions
from tik_manager5_hub.launching import LaunchActions
from tik_manager5_hub.layout import LayoutActions
from tik_manager5_hub.local_work import LocalWorkActions
from tik_manager5_hub.locate import LocateActions
from tik_manager5_hub.plugin_actions import PluginActions
from tik_manager5_hub.settings import HubSettings
from tik_manager5_hub.shortcuts import ShortcutActions
from tik_manager5_hub.status import badge, badges_tooltip
from tik_manager5_hub.status_actions import StatusActions
from tik_manager5_hub.structure_moves import StructureMoveActions
from tik_manager5_hub.studio_defaults import load_studio_defaults
from tik_manager5_hub.task_actions import TaskActions
from tik_manager5_hub.theme import set_role
from tik_manager5_hub.version_info import VersionInfoActions
from tik_manager5_hub.views.dcc_bar import DccBar
from tik_manager5_hub.views.details_panel import DetailsPanel, issue_badge
from tik_manager5_hub.views.display import author_name
from tik_manager5_hub.views.opening_page import OpeningPage
from tik_manager5_hub.views.purge_dialog import PurgeDialog
from tik_manager5_hub.views.start_page import StartPage
from tik_manager5_hub.views.thumbs import is_image, thumbnails
from tik_manager5_hub.views.tracker_sync import (
    INTERVAL_MS,
    OFFLINE_INTERVAL_MS,
    TrackerFindingsDialog,
)
from tik_manager5_hub.views.tree_panel import TreePanel, is_omitted
from tik_manager5_hub.views.works_panel import WorksPanel
from tik_manager5_hub.wheel_guard import install_wheel_guard
from tik_manager5_hub.workers import POLL_MS, Background, Poller

if TYPE_CHECKING:  # imported when a review is opened, never at start (TM5-200)
    from tik_manager5_hub.views.review_window import ReviewWindow

__all__ = ["FIRST_VIEW_WAIT_MS", "MainWindow"]

#: The longest the extras of opening a project (status chips, tracker sync, the DCC scan,
#: live updates) wait for its first view; after that they run anyway.
FIRST_VIEW_WAIT_MS = 4000


def _type_card(path_or_ext: str) -> str:
    """The file type a row shows when there is no image: "MA", "EXR", "PSD"..."""
    ext = str(path_or_ext or "").rsplit("/", 1)[-1]
    ext = ext.rsplit(".", 1)[-1] if "." in ext else ext
    return ext.upper()[:6]


def _badges(keys: list[str], detail: dict[str, Any]) -> list[tuple[str, str, str]]:
    """The badges of ``keys``, in words (TM5-173): "2 inputs behind"."""
    behind = int(detail.get("out_of_date") or 0)
    words = detail.get("badge_words") or {}  # the engine's own words: "On ADAM-PC (not sent)"
    shown = [
        badge(k, f"{behind} input{'s' if behind != 1 else ''} behind")
        if k == "inputs_behind"
        else badge(k, words.get(k))
        for k in keys
    ]
    issues = issue_badge(detail.get("checks"))  # validate while you work (TM5-108)
    return shown + [issues] if issues is not None else shown


def mark_not_latest(
    versions: list[dict[str, Any]], dcc_open: str | None = None
) -> list[dict[str, Any]]:
    """Mark "not latest" on the work versions someone has open (or the attached DCC has
    open) while a newer one exists: whoever has it open is behind (TM5-173). Every other
    row keeps its badges, so a long list does not shout on every old version."""
    live = [int(v.get("number") or 0) for v in versions if not v.get("deleted")]
    newest = max(live) if live else 0
    out = []
    for v in versions:
        keys = [k for k in v.get("badge_keys") or [] if k != "not_latest"]
        opened = bool(v.get("open_by_names")) or (dcc_open is not None and v["id"] == dcc_open)
        if opened and int(v.get("number") or 0) < newest:
            keys.append("not_latest")
        out.append(
            {**v, "badge_keys": keys, "badges": _badges(keys, v), "badge_tip": badges_tooltip(keys)}
        )
    return out


class MainWindow(
    StructureActions,
    LocalWorkActions,
    VersionActions,
    DccActions,
    PluginActions,
    LaunchActions,
    StatusActions,
    LocateActions,
    VersionInfoActions,
    StructureMoveActions,
    TaskActions,
    LayoutActions,
    ShortcutActions,
    FirstRunActions,
    HelpActions,
    QMainWindow,
):
    def __init__(
        self,
        api: HubApi,
        settings: HubSettings,
        background: Background | None = None,
        *,
        live_updates: bool = True,
        tracker_sync: bool = True,
    ):
        super().__init__()
        install_wheel_guard()  # TM5-165: the wheel never changes an unfocused field
        #: Settings > Preview > Thumbnail resolution: a replaced thumbnail fits in it.
        self.thumbnail_size: tuple[int, int] | None = None
        #: The folder a thumbnail file was last picked from, where the picker opens next.
        self._thumbnail_folder = ""
        self.api = api
        self.settings = settings
        self.background = background or Background()
        #: Work that can wait until the opened project's first view is on screen (the
        #: tree, and the remembered work's versions): it would only slow that view down,
        #: since every read shares one Python (``after_first_view``).
        self._first_view_shown = False
        self._after_view: list = []
        self._view_deadline = QTimer(self, singleShot=True, interval=FIRST_VIEW_WAIT_MS)
        self._view_deadline.timeout.connect(self.first_view_shown)
        # The Launch menus list the DCCs without scanning the disk.
        self.after_first_view(self.warm_installed_dccs)
        self.live_updates = live_updates
        #: Sync with the linked tracker on opening a project and every few minutes.
        self.tracker_sync = tracker_sync
        self.tracker_status: dict[str, Any] | None = None
        self._tracker_token = 0
        self._tracker_timer = QTimer(self, singleShot=True, interval=INTERVAL_MS)
        self._tracker_timer.timeout.connect(self.auto_sync_tracker)
        self._project_name = ""
        self.nodes: list[dict[str, Any]] = []
        self.works: list[dict[str, Any]] = []
        self.presence: dict[str, list[dict[str, Any]]] = {}
        self._versions_token = 0
        #: What the details asked the engine about each listed publish version (its
        #: source_text, promote_refused and used_by), by id, so a redraw does not ask
        #: again. A row's data comes back as a fresh copy, so this cannot live on it.
        #: Emptied whenever the versions are read again.
        self._version_extras: dict[str, dict[str, Any]] = {}
        #: The same answers from before the versions were read again, and by path whether a
        #: file exists: the details show them until the new answers come, so a reload does
        #: not take away and give back what it draws. Emptied when another list is shown.
        self._version_known: dict[str, dict[str, Any]] = {}
        self._files_known: dict[str, bool] = {}
        self._known_list: tuple | None = None
        #: (version id, key) of those questions still in flight, so a redraw meanwhile
        #: does not ask twice.
        self._version_asking: set[tuple[str, str]] = set()
        self._open_token = 0
        #: The review window while it is open (``open_review``); there is one at a time.
        self.review_window: ReviewWindow | None = None
        self._queue_loading = False
        self._queue_again = False
        #: The API that turned out not to know ``reviews.queue`` (an older DCC's), if any.
        self._api_without_reviews: HubApi | None = None
        #: (work id, tab, version id) picked in To review and not shown yet.
        self._review_asked: tuple[str, int, str] | None = None
        #: (work id, version id) ``reveal`` is showing, for the versions read it starts.
        self._reveal_version: tuple[str, str] | None = None
        self._opening = ""  # the project being opened, by name
        self._opening_root = ""  # ... and its folder
        self._tree_token = 0
        self.last_problem = ""
        #: Where the project being opened was before (``locate_project``, path roots).
        self._moved_from = ""
        self._presence_token = 0
        #: The attached DCC's ingestors for the open project (None: not asked yet).
        self.ingestors: list[dict[str, Any]] | None = None
        self._ingestors_for: str | None = None
        self._event_poller: Poller | None = None
        self._dcc_poller: Poller | None = None
        self._reload_timer = QTimer(self, singleShot=True, interval=300)
        self._reload_timer.timeout.connect(self._live_reload)
        self.setWindowTitle("Tik Manager 5")
        self.resize(1440, 880)

        root = QWidget()
        root.setObjectName("HubRoot")
        self.setCentralWidget(root)
        layout = QVBoxLayout(root)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self._build_header()
        from tik_manager5_hub.views.access_chips import StudioLockBanner

        self.studio_banner = StudioLockBanner(api)
        self.studio_chip.changed.connect(self.studio_banner.show_for)
        self.studio_banner.located.connect(lambda: self.studio_chip.load(self.api))
        self.studio_banner.located.connect(self.load_review_queue)
        layout.addWidget(self.studio_banner)

        self.dcc_bar = DccBar()
        self.dcc_bar.hide()
        bar_holder = QWidget()
        bar_layout = QVBoxLayout(bar_holder)
        bar_layout.setContentsMargins(14, 10, 14, 0)
        bar_layout.addWidget(self.dcc_bar)
        self.dcc_bar_holder = bar_holder
        bar_holder.hide()
        layout.addWidget(bar_holder)

        self.stack = QStackedWidget()
        layout.addWidget(self.stack, 1)
        self.start_page = StartPage()
        self.stack.addWidget(self.start_page)
        self.stack.addWidget(self._build_body())
        # While a project is being read (no start page flashing first).
        self.opening_page = OpeningPage()
        self.stack.addWidget(self.opening_page)

        self.status_text = QLabel("")
        self.statusBar().addWidget(self.status_text, 1)
        self.statusBar().setSizeGripEnabled(False)
        # Studio, tracker, relay and person (TM5-173) as quiet words at the bottom right,
        # each only when it has something to say.
        self.statusBar().addPermanentWidget(self.chips)

        self.start_page.open_folder_requested.connect(self.choose_project)
        self.start_page.open_recent_requested.connect(self.open_project)
        self.start_page.locate_requested.connect(self.locate_project)
        self.start_page.new_project_requested.connect(self.new_project)
        self.start_page.import_tm4_requested.connect(self.import_tm4_project)
        self.start_page.set_recent(settings.recent_projects)
        self.setup_local_work()  # local work (TM5-135): badges, Send, Ask to Send
        self._update_project_ui()
        # TM5-161: the remembered layout, the command registry, the first-run card.
        self.project_id: str | None = None
        self.install_commands()
        self.restore_window_layout()
        QTimer.singleShot(0, self.maybe_show_first_run)
        QTimer.singleShot(1500, self._check_updates_later)  # TM5-162: only when opted in
        if settings.recent_projects:
            self._view_deadline.start()  # opening one restarts it
        else:
            self.first_view_shown()  # nothing will be opened: nothing to wait for

    # -- start-up order ------------------------------------------------------------------

    def after_first_view(self, callback) -> None:
        """Call ``callback`` once the project's first view is on screen (now if it is)."""
        if self._first_view_shown:
            callback()
        elif callback not in self._after_view:
            self._after_view.append(callback)

    def first_view_shown(self) -> None:
        """The tree and the remembered versions are on screen (or waited for long enough):
        run what ``after_first_view`` held back, a moment later so the view paints first."""
        self._view_deadline.stop()
        if self._first_view_shown:
            return
        self._first_view_shown = True
        waiting, self._after_view = self._after_view, []

        def run():
            for callback in waiting:
                try:
                    callback()
                except RuntimeError as exc:  # the window was closed meanwhile
                    if "already deleted" not in str(exc):
                        raise

        QTimer.singleShot(0, run)

    def _expect_first_view(self) -> None:
        """A project is being opened: hold the extras back until it shows (at most
        ``FIRST_VIEW_WAIT_MS`` more)."""
        self._first_view_shown = False
        self._view_deadline.start()

    # -- layout --------------------------------------------------------------------------

    def _build_header(self) -> QWidget:
        """The menu bar, as every DCC has one (no logo, no web-style buttons): Project,
        View, Settings and Help, with the project's name and the search at its right."""
        bar = self.menuBar()
        self.header_bar = bar
        self._header_on = True
        self.projects_menu = QMenu("Project", bar)
        self.projects_menu.aboutToShow.connect(self._fill_projects_menu)
        bar.addMenu(self.projects_menu)
        self.view_menu = QMenu("View", bar)  # TM5-161
        self.view_menu.aboutToShow.connect(lambda: self.build_view_menu(self.view_menu))
        bar.addMenu(self.view_menu)
        self.settings_action = bar.addAction("Settings")
        self.settings_action.setToolTip("Your settings, the project's and the studio's")
        self.settings_action.triggered.connect(lambda: self.open_settings())
        self.help_menu = QMenu("Help", bar)  # TM5-162
        self.help_menu.setObjectName("help_menu")
        self.help_menu.aboutToShow.connect(lambda: self.build_help_menu(self.help_menu))
        bar.addMenu(self.help_menu)
        self.refresh_action = QAction("Refresh", self)
        self.refresh_action.triggered.connect(self.refresh)

        corner = QWidget(bar)
        self.corner_layout = QHBoxLayout(corner)
        self.corner_layout.setContentsMargins(0, 3, 6, 3)
        self.corner_layout.setSpacing(8)
        self.sync_button = QPushButton("Sync")
        self.sync_button.setToolTip("Bring the linked tracker's changes into this project")
        self.sync_button.clicked.connect(lambda: self.sync_tracker())
        set_role(self.sync_button, "ghost")
        self.sync_button.hide()
        self.corner_layout.addWidget(self.sync_button)
        self.project_label = QLabel("")
        set_role(self.project_label, "muted")
        self.corner_layout.addWidget(self.project_label)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search works, or paste a path")
        self.search.setToolTip(
            "Works by work, category, task or subproject name; a scene path opens its work"
        )
        self.search.setMinimumWidth(340)
        self.search.setClearButtonEnabled(True)
        set_role(self.search, "search")
        self.corner_layout.addWidget(self.search)
        bar.setCornerWidget(corner)
        self._corner = corner  # PySide does not keep it alive for us
        self._search_timer = QTimer(self, singleShot=True, interval=200)
        self._search_timer.timeout.connect(self._run_search)
        self.search.textEdited.connect(lambda _t: self._search_timer.start())
        self.search.returnPressed.connect(self._search_enter)
        self.search_results = QListWidget(self)
        self.search_results.setWindowFlags(Qt.WindowType.ToolTip)
        self.search_results.setMinimumWidth(520)
        self.search_results.itemClicked.connect(self._search_pick)
        self.search_results.hide()
        self.build_chip_row()
        return bar

    def _build_body(self) -> QWidget:
        body = QWidget()
        self.body_widget = body
        layout = QHBoxLayout(body)
        layout.setContentsMargins(0, 0, 0, 0)
        split = QSplitter(Qt.Orientation.Horizontal)
        self.body_split = split
        split.setObjectName("body")  # its panes meet at hairlines
        self.density = "comfortable"
        self._dcc_bar_wanted = True
        split.setHandleWidth(1)
        split.setChildrenCollapsible(False)
        layout.addWidget(split)

        self.tree_panel = TreePanel()
        self.tree_panel.menu_gate = self.gate_menu
        self.works_panel = WorksPanel()
        self.details = DetailsPanel()
        self.tree_panel.setMinimumWidth(240)
        self.details.setMinimumWidth(280)
        split.addWidget(self.tree_panel)
        split.addWidget(self.works_panel)
        split.addWidget(self.details)
        split.setSizes([300, 700, 400])
        split.setStretchFactor(1, 1)

        self.save_new_work_button = self.works_panel.add_action(QPushButton("Save New Work"))
        set_role(self.save_new_work_button, "primary")
        self.ingest_button = self.works_panel.add_action(QPushButton("Ingest Version"))
        # One button for the other ways a work starts: from a file, from a scene template,
        # or from the DCC's selection (the same entries as the works list's menu).
        self.new_work_button = self.works_panel.add_action(QPushButton("+ New Work \u25be"))
        self.save_new_work_button.clicked.connect(lambda: self.save_new_work())
        self.ingest_button.clicked.connect(lambda: self.ingest_version())
        self.new_work_button.setToolTip(
            "Start a work from a file or folder, from a scene template, or from the "
            "DCC's selection (or drop files and folders on the works)"
        )
        self.new_work_button.clicked.connect(
            lambda: self.build_new_work_menu(self.selected_category()).exec(
                self.new_work_button.mapToGlobal(self.new_work_button.rect().bottomLeft())
            )
        )
        self.works_panel.blank_menu.connect(lambda pos: self.build_works_menu().exec(pos))
        # Start a DCC for the selected task through a launch profile (TM5-174).
        self.launch_button = self.works_panel.add_action(QPushButton("Launch \u25be"))
        self.launch_button.setToolTip(
            "Start a DCC for the selected task with the project's launch profile; it "
            "attaches to this hub on its own"
        )
        self.launch_button.clicked.connect(self.show_launch_menu)
        self.tree_panel.menu_extender = self.add_launch_menu
        self.tree_panel.save_extender = self.add_tree_save_items
        self.works_panel.paths_dropped.connect(self.work_from_file)

        self.tree_panel.node_selected.connect(self.on_node_selected)
        self.tree_panel.locate.connect(lambda node, what: self.locate(node["id"], what))
        self.tree_panel.show_deleted_changed.connect(lambda _on: self.reload())
        self.tree_panel.show_omitted_changed.connect(lambda _on: self.reload())
        self.tree_panel.everything_below_changed.connect(
            lambda _on: self.on_node_selected(self.current_node)
        )
        self.works_panel.tab_changed.connect(lambda _t: self.on_node_selected(self.current_node))
        self.works_panel.work_selected.connect(self.on_work_selected)
        self.works_panel.browse_changed.connect(self.remember_selection)
        self.works_panel.version_selected.connect(self.on_version_selected)
        self.works_panel.version_activated.connect(self.open_version)
        self.works_panel.work_menu.connect(self.work_context_menu)
        self.works_panel.version_menu.connect(self.version_context_menu)
        self.details.open_requested.connect(self.open_version)
        self.details.reveal_requested.connect(self.reveal_path)
        self.details.edit_notes_requested.connect(self.edit_notes)
        self.details.info_requested.connect(self.show_info)
        self.details.ingest_requested.connect(self.ingest_element)
        self.details.bundle_requested.connect(self.ingest_pieces)
        self.details.promote_requested.connect(self.promote)
        self.details.dependencies_requested.connect(self.show_dependencies)
        self.details.work_from_publish_requested.connect(self.work_from_publish)
        self.details.read_only_requested.connect(self.open_read_only)
        self.details.snapshot_requested.connect(self.publish_snapshot)
        self.details.view_requested.connect(self.view_file)
        self.details.thumbnail_requested.connect(self.view_thumbnail)
        self.details.thumbnail_menu_requested.connect(self.show_thumbnail_menu)
        self.details.thumbnail_replace_requested.connect(self.replace_thumbnail)
        self.details.check_requested.connect(self.run_quick_check)
        self.details.send_review_requested.connect(self.send_to_review)
        self.details.withdraw_review_requested.connect(self.withdraw_review)
        self.details.review_resolve_requested.connect(self.resolve_review_note)
        self.details.review_reply_requested.connect(self.reply_to_review_note)
        self.details.review_requested.connect(self.review_shown)
        self.tree_panel.review_requested.connect(self.open_review)
        # Space shows the selected version's thumbnail in full, as TM4's lightbox.
        space = QShortcut(QKeySequence(Qt.Key.Key_Space), self.works_panel.versions)
        space.setContext(Qt.ShortcutContext.WidgetShortcut)
        space.activated.connect(lambda: self.view_thumbnail())
        self.connect_structure_signals()
        self.connect_move_signals()
        self.connect_task_signals()
        return body

    # -- status --------------------------------------------------------------------------

    def set_status(self, text: str, *, error: bool = False) -> None:
        set_role(self.status_text, "danger" if error else "")
        self.status_text.setText(text)

    def fail(self, exc: BaseException, doing: str = "") -> None:
        message = exc.message if isinstance(exc, HubError) else str(exc)
        self.set_status(f"{doing}: {message}" if doing else message, error=True)

    def set_theme(self, name: str) -> None:
        self.settings.theme = name
        self.settings.save()
        app = QApplication.instance()
        if app is not None:
            theme.apply_theme(app, name)
        self.reload_views_only()

    def open_settings(self, page: str = "") -> None:
        """TM4's Settings: user, project and studio pages (decision 0011)."""
        from tik_manager5_hub.views.settings_dialog import SettingsDialog

        def hub_applied():
            app = QApplication.instance()
            if app is not None:
                theme.apply_theme(app, self.settings.theme)
            self.reload_views_only()

        dialog = SettingsDialog(
            self.api,
            self.settings,
            on_hub_applied=hub_applied,
            parent=self,
            page=page,
            background=self.background,
        )
        dialog.exec()
        # Its DCC Applications page may have set or detected paths: scan for DCCs again.
        self._installed_dccs = None
        self.warm_installed_dccs()
        self.studio_chip.load(self.api)
        if self.api.is_open:
            self.load_display_ratio()  # the project's display ratio may have changed
            self.refresh_status_chips()  # the studio folder may have changed
            self.load_local_overview()  # the cache limit may have changed
            if dialog.synced:
                self.reload()
            else:
                self.reload_views_only()
            self.load_review_queue()  # people and roles are set there

    def load_display_ratio(self, resolved: dict[str, Any] | None = None) -> None:
        """The project's thumbnail display ratio (Settings > Preview), for the details,
        from ``resolved`` (``settings.get`` read off the UI thread) or read now."""
        from tik_manager5_hub.views.details_panel import parse_ratio

        if resolved is None:
            try:
                resolved = self.api.raw("settings.get", handle=self.api.handle)
            except Exception:  # noqa: BLE001 - an older sidecar: keep 16:9
                return
        for item in resolved.get("items", []):
            if item.get("section") == "preview" and item.get("key") == "thumbnail_display_ratio":
                self.details.display_ratio = parse_ratio(item.get("value"))
                # The versions list frames its thumbnails the same way (TM5-165).
                self.works_panel.set_display_ratio(self.details.display_ratio)
            if item.get("section") == "preview" and item.get("key") == "thumbnail_resolution":
                value = item.get("value")
                if isinstance(value, list) and len(value) == 2:
                    self.thumbnail_size = (int(value[0]), int(value[1]))

    # -- projects ------------------------------------------------------------------------

    @property
    def current_node(self) -> dict[str, Any] | None:
        return self.tree_panel.selected_node()

    def _fill_projects_menu(self) -> None:
        menu = self.projects_menu
        menu.clear()
        menu.addAction("Set Project...", self.choose_project)
        menu.addAction("New Project...", self.new_project)
        menu.addAction("Import TM4 Project...", self.import_tm4_project)
        menu.addAction("Plugins...", self.show_plugins)
        if self.settings.recent_projects:
            menu.addSeparator()
            for root in self.settings.recent_projects:
                action = menu.addAction(root, lambda r=root: self.open_project(r))
                action.setCheckable(True)
                action.setChecked(
                    os.path.normcase(os.path.normpath(root))
                    == os.path.normcase(os.path.normpath(self.api.project_root or "~"))
                )
        if self.api.is_open:
            menu.addSeparator()
            menu.addAction("Project Metadata...", self.edit_metadata)
            menu.addAction("Production Tracker...", lambda: self.open_settings("project/tracker"))
            for link in self.tracker_links():
                menu.addAction(
                    f"Sync with {link['label']}...", lambda n=link["tracker"]: self.sync_tracker(n)
                )
            menu.addAction("Save as Template...", self.save_as_template)
            menu.addAction("Purge Deleted Files...", self.purge_deleted)
            menu.addAction("Close project", self.close_project)

    def new_project(self) -> None:
        """TM4's New Project: make the folder from a structure template, then open it."""
        from tik_manager5_hub.views.new_project import NewProjectDialog

        load_studio_defaults(self.api, self.settings)  # TM5-172: the studio's projects root
        dialog = NewProjectDialog(
            self.api,
            self.settings.effective_projects_root(),
            parent=self,
            background=self.background,
        )
        if dialog.exec() == QDialog.DialogCode.Accepted and dialog.created:
            root = dialog.created["project_root"]
            self.open_project(root)
            self.set_status(f"Created {os.path.basename(os.path.normpath(root))}")

    def purge_deleted(self) -> PurgeDialog:
        """Reclaim disk from deleted items (TM5-148); owners only."""
        dialog = PurgeDialog(self.api, parent=self)
        dialog.purged.connect(self.reload)
        if dialog.load():
            dialog.exec()
        else:
            self.fail(HubError(dialog.problem.text()), "Could not list deleted files")
        return dialog

    def import_tm4_project(self) -> None:
        """Preview a Tik Manager 4 project, import it, then open it."""
        from tik_manager5_hub.views.new_project import ImportTM4Dialog

        dialog = ImportTM4Dialog(self.api, parent=self, background=self.background)
        if dialog.exec() == QDialog.DialogCode.Accepted and dialog.imported:
            self.open_project(dialog.project_root)
            self.set_status(dialog.summary_text())

    def save_as_template(self) -> None:
        from tik_manager5_hub.views.new_project import save_as_template

        status = save_as_template(self)
        if status:
            self.set_status(status)

    def choose_project(self) -> None:
        """TM4's Set Project: the projects root as a list, with bookmarks and recents."""
        from tik_manager5_hub.views.project_dialog import ProjectDialog

        def opener(root: str) -> str | None:
            return None if self.open_project(root) else self.last_problem

        load_studio_defaults(self.api, self.settings)  # TM5-172: root and bookmarks

        dialog = ProjectDialog(
            self.settings,
            opener,
            self.background,
            self.api.project_root,
            parent=self,
            adopter=self.adopt_folder,
        )
        dialog.exec()

    def adopt_folder(self, folder: str) -> bool:
        """Set Project's "Make This Folder a Project" (TM5-158): New Project's whole flow
        (structure template, metadata) on an existing folder, then open it."""
        from tik_manager5_hub.views.new_project import NewProjectDialog

        dialog = NewProjectDialog(
            self.api,
            os.path.dirname(os.path.normpath(folder)),
            parent=self,
            background=self.background,
            adopt_folder=folder,
        )
        if dialog.exec() != QDialog.DialogCode.Accepted or not dialog.created:
            return False
        root = dialog.created["project_root"]
        self.open_project(root)
        self.set_status(f"Made {os.path.basename(os.path.normpath(root))} a project")
        return True

    def open_project(self, root: str, focus: str | None = None) -> bool:
        """Start opening ``root``; it shows where it was left once read. False (and
        ``last_problem``) when it is plainly not a reachable project, and when the open one
        stays open (``close_project``); a failure while
        reading shows on the start page. The project stays in the recent list either way,
        since a share that is slow to connect after login is not a deleted project."""
        self.remember_selection()
        if not os.path.isdir(root):
            local = self._localized(root)
            if local is not None:
                self._moved_from = root
                root = local
        if not os.path.isdir(os.path.join(root, ".tik")):
            reachable = os.path.isdir(root)
            problem = (
                f"{root} is not a Tik Manager project: it has no .tik folder."
                if reachable
                else f"Cannot reach {root}. If it is on a network drive, check that the "
                "drive is connected and open it again. If the project moved, locate it."
            )
            self.last_problem = problem
            self.start_page.set_problem(problem, missing="" if reachable else root)
            self.set_status(problem, error=True)
            self.first_view_shown()
            if self._opening:
                self._opening = ""
                self._opening_root = ""
                self._update_project_ui()
            return False
        if self._opening and self._opening_root == os.path.normpath(root):
            # Already being opened (a click that also activates the recent item).
            return True
        # Opening reads the project's new events (all of them the first time on this
        # machine), so it runs off the UI thread; the opening page says what is happening.
        if self.api.is_open and not self.close_project():
            self.last_problem = "The open review has something that is not saved."
            return False
        self.stop_live_updates()
        self.ingestors, self._ingestors_for = None, None
        self._open_token += 1
        token = self._open_token
        name = os.path.basename(os.path.normpath(root)) or root
        self.last_problem = ""
        self.start_page.set_problem("")
        self._expect_first_view()
        self.show_opening(root)
        self.set_status(f"Opening {name}...")
        include_deleted = self.tree_panel.show_deleted.isChecked()

        # The worker opens a handle of its own and the UI thread adopts it only while this
        # open is still the latest: a slow open finishing after a later one must neither
        # close that one's handle nor leave the api on a project the window does not show.
        # The handle belongs to this api's sidecar: a launched DCC attaching (or exiting)
        # meanwhile swaps self.api, and the handle means nothing to the other sidecar.
        api = self.api

        def work():
            opened = api.raw("project.open", project_root=str(Path(root)))
            handle = opened["handle"]
            try:
                tree = api.raw("project.tree", handle=handle, include_deleted=include_deleted)
            except BaseException:
                self._close_handle(handle, api)
                raise
            try:  # read here, not on the UI thread: each read waits on a NAS
                opened = dict(opened, settings=api.raw("settings.get", handle=handle))
            except Exception:  # noqa: BLE001 - an older sidecar: keep the defaults
                pass
            return opened, tree["nodes"], include_deleted

        def done(result):
            if token != self._open_token or self.api is not api:
                handle = result[0]["handle"]
                self.background.run(lambda: self._close_handle(handle, api))
                return
            api.adopt(result[0])
            self._opening = ""
            self._opening_root = ""
            self._show_opened(root, focus, *result)
            # For its Launch menus (a DCC installed since shows).
            self.after_first_view(self.warm_installed_dccs)

        def failed(exc):
            if token != self._open_token or self.api is not api:
                return
            self._moved_from = ""
            self._opening = ""
            self._opening_root = ""
            self._update_project_ui()
            message = exc.message if isinstance(exc, HubError) else str(exc)
            self.last_problem = message
            self.start_page.set_problem(message)
            self.fail(exc, "Could not open the project")
            self.first_view_shown()

        self._opening_root = os.path.normpath(root)
        self.background.run(work, done, failed)
        return True

    def _close_handle(self, handle: str, api: Any = None) -> None:
        """Close ``handle``, an open nobody adopted, on ``api`` (default the window's), the
        one that opened it; a failure leaves nothing to do."""
        try:
            (api or self.api).raw("project.close", handle=handle)
        except HubError:
            pass

    def show_opening(self, root: str) -> None:
        """Show that ``root`` is being opened instead of the start page, so the hub comes
        up straight into the project; the start page shows only if opening fails."""
        self._opening = os.path.basename(os.path.normpath(root)) or root
        self.opening_page.set_project(self._opening)
        self._update_project_ui()

    def _localized(self, root: str) -> str | None:
        """``root`` through the path roots (another OS's drive, an old mount), when that
        reaches a project here."""
        try:
            found = self.api.raw("settings.localize_path", path=root)
        except Exception:  # noqa: BLE001 - no path roots: nothing to try
            return None
        local = str((found or {}).get("path") or "")
        if local and local != root and os.path.isdir(os.path.join(local, ".tik")):
            return os.path.normpath(local)
        return None

    def locate_project(self, missing: str) -> None:
        """ "Moved? Locate it": open the folder the user picks in place of ``missing``."""
        start = self.settings.effective_projects_root() or os.path.dirname(
            os.path.normpath(missing)
        )
        chosen = QFileDialog.getExistingDirectory(
            self, f"Where is {os.path.basename(os.path.normpath(missing))} now?", start
        )
        if not chosen:
            return
        self._moved_from = missing
        self.open_project(chosen)

    def _show_opened(
        self,
        root: str,
        focus: str | None,
        opened: dict[str, Any],
        nodes: list[dict],
        read_deleted: bool = False,
    ) -> None:
        projects = opened.get("projects") or []
        project_id = projects[0].get("id") if projects else None
        moved_from, self._moved_from = self._moved_from, ""
        self.settings.remember_project(root, project_id)
        if moved_from and os.path.normcase(moved_from) != os.path.normcase(root):
            self.settings.forget_project(moved_from)
        self.settings.save()
        self.start_page.set_recent(self.settings.recent_projects)
        name = (projects[0].get("body") or {}).get("name") if projects else None
        self._project_name = name or os.path.basename(os.path.normpath(root))
        self.tree_panel.reset()  # the last project's open nodes say nothing here
        self.load_display_ratio(opened.get("settings"))
        self._update_project_ui()
        self.reset_local_work()  # before the tree, whose nodes read the new overview
        self.project_id = project_id
        self._review_asked = None
        restored = self.restore_project_layout(project_id)
        if restored != read_deleted:  # the worker read the tree under the last project's box
            try:
                nodes = self.api.call("project.tree", include_deleted=restored)["nodes"]
            except HubError:
                if not restored:
                    nodes = [n for n in nodes if not n.get("deleted")]
        self.nodes = nodes
        self.tree_panel.me = self.me_id()  # My tasks, the ring on your avatar (TM5-176)
        self.tree_panel.set_nodes(self.nodes)
        startup_clock.mark("tree")
        self.set_status(f"Opened {self._project_name}")
        if focus:
            self.focus_record(focus)
        else:
            self.restore_selection()
        self.refresh_dcc_state_later()
        self.tracker_status = None
        self.show_tracker_status()
        handle = self.api.handle

        def extras():
            if not self.api.is_open or self.api.handle != handle:
                return  # another project opened meanwhile, and asked for its own
            self.start_live_updates()
            self.load_review_queue()
            if self.tracker_sync:
                self.auto_sync_tracker()

        self.after_first_view(extras)
        if self.works_panel.selected_work() is None:
            self.first_view_shown()  # no versions to wait for

    def remember_selection(self) -> None:
        """Note what the open project shows, so it opens there next time."""
        if not self.api.is_open:
            return
        node = self.tree_panel.selected_node()
        work = self.works_panel.selected_work()
        version = self.works_panel.selected_version()
        self.settings.remember_selection(
            self.api.project_root,
            {
                "node_id": node["id"] if node else None,
                "work_id": work["id"] if work else None,
                "version_id": version["id"] if version else None,
                "tab": self.works_panel.tab,
                "browse": {
                    **self.works_panel.browse_state(),
                    "everything_below": self.tree_panel.everything_below.isChecked(),
                },
            },
        )
        self.save_project_layout()  # TM5-161: by the project's id
        self.settings.save()

    def restore_selection(self) -> None:
        """Select what was selected when this project was last shown."""
        saved = self.settings.selection_for(self.api.project_root)
        browse = saved.get("browse") if isinstance(saved.get("browse"), dict) else {}
        self.works_panel.set_browse_state(browse)
        below = self.tree_panel.everything_below
        below.blockSignals(True)
        below.setChecked(bool(browse.get("everything_below")))
        below.blockSignals(False)
        node = next((n for n in self.nodes if n["id"] == saved.get("node_id")), None)
        if node is None:
            return
        tab = WorksPanel.PUBLISH if saved.get("tab") == WorksPanel.PUBLISH else WorksPanel.WORKS
        if node["kind"] == "category":
            self.reveal(node["id"], saved.get("work_id"), saved.get("version_id"), tab)
            return
        if self.works_panel.tab != tab:
            self.works_panel.set_tab(tab, emit=False)
        self.tree_panel.select(node["id"], emit=False)
        self.on_node_selected(node, select_work=saved.get("work_id"))

    def close_project(self, *, gone: bool = False) -> bool:
        """Close the open project; False when it stays open for a review with something not
        saved. ``gone``: the DCC it is open through has closed, so it closes all the same;
        that review stays, for the project opened again."""
        if not self.close_review() and not gone:
            return False
        self.remember_selection()
        self.stop_live_updates()
        self._tracker_token += 1
        self._tracker_timer.stop()
        self.tracker_status = None
        self.show_tracker_status()
        self.api.close_project()
        self.reset_local_work()
        self.nodes, self.works = [], []
        self._update_project_ui()
        self.set_status("Closed the project")
        return True

    def _update_project_ui(self) -> None:
        is_open = self.api.is_open
        if is_open:
            self.stack.setCurrentIndex(1)
        else:
            self.stack.setCurrentWidget(self.opening_page if self._opening else self.start_page)
        self.project_label.setText(self._project_name if is_open else "")
        self.refresh_action.setEnabled(is_open)
        self.search.setEnabled(is_open)
        self.launch_button.setEnabled(is_open)
        self.sync_button.setVisible(is_open and bool(self.tracker_links()))
        title = "Tik Manager 5"
        if self.api.dcc:
            title += f" - {display_name(self.api.dcc.get('name'))}"
        if is_open:
            title += f" - {self._project_name}"
        self.setWindowTitle(title)
        self.update_dcc_buttons()
        self.update_chips()
        # The studio and person chips read the studio share: off the UI thread, and not
        # before the project's first view is up.
        self.after_first_view(self.refresh_status_chips)

    def gate_menu(self, menu, record: dict[str, Any] | None) -> list[str]:
        """Grey out what the person may not do on ``record`` (TM5-124), and offer its
        History (TM5-125)."""
        from tik_manager5_hub.views.access_gate import gate_menu

        if record and record.get("id") and self.api.is_open:
            menu.addSeparator()
            menu.addAction("History...", lambda: self.show_history(record))
        return gate_menu(self.api, menu, (record or {}).get("id"))

    def show_history(self, record: dict[str, Any]) -> None:
        from tik_manager5_hub.views.history_dialog import HistoryDialog

        try:
            dialog = HistoryDialog(self.api, record, parent=self)
        except HubError as exc:
            self.fail(exc, "Could not read its history")
            return
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)  # non-modal: free it on close
        dialog.show()

    # -- loading -------------------------------------------------------------------------

    def reload(self) -> None:
        """Read the tree again and refresh what is shown, keeping every selection."""
        if not self.api.is_open:
            return
        self._tree_token += 1  # a background read still on its way is older than this one
        try:
            self.nodes = self.api.call(
                "project.tree", include_deleted=self.tree_panel.show_deleted.isChecked()
            )["nodes"]
        except HubError as exc:
            self.fail(exc, "Could not read the project")
            return
        self.tree_panel.set_nodes(self.nodes)
        self.load_review_queue()
        if self.api.dcc:  # someone may have saved a newer version of the open work
            self.refresh_dcc_state_later()

    def _live_reload(self) -> None:
        # Live updates and tracker syncs: the tree and the DCC's state are read off the
        # window's thread, so others saving does not stall the hub (or its DCC, TM5-44).
        self.refresh(quiet=True)

    def refresh(self, quiet: bool = False) -> None:
        """Refresh: read the tree again off the UI thread, keeping every selection.
        ``quiet``: no "Refreshing..." and the button stays as it is."""
        if not self.api.is_open:
            return
        # A thumbnail found missing may have synced in from another machine since.
        thumbnails().forget_missing()
        self.works_panel.forget_missing_animations()
        self._tree_token += 1
        token, root = self._tree_token, self.api.project_root
        include_deleted = self.tree_panel.show_deleted.isChecked()
        if not quiet:
            self.refresh_action.setEnabled(False)
            self.set_status("Refreshing...")

        def done(result):
            if not quiet:
                self.refresh_action.setEnabled(self.api.is_open)
            if token != self._tree_token or self.api.project_root != root:
                # A newer read (a live update, an action's reload) does not say it is done.
                if not quiet and self.status_text.text() == "Refreshing...":
                    self.set_status("")
                return
            self.nodes = result["nodes"]
            self.tree_panel.set_nodes(self.nodes)
            self.load_review_queue()
            if quiet:
                if self.api.dcc:  # someone may have saved a newer version of the open work
                    self.refresh_dcc_state_later()
            else:
                self.set_status("")

        def failed(exc):
            if not quiet:
                self.refresh_action.setEnabled(self.api.is_open)
            if token == self._tree_token:
                self.fail(exc, "Could not read the project")
            elif not quiet and self.status_text.text() == "Refreshing...":
                self.set_status("")

        try:
            self.background.run(
                lambda: self.api.call("project.tree", include_deleted=include_deleted),
                done,
                failed,
            )
        except RuntimeError:  # the worker pool was shut down: the window is closing
            if not quiet:
                raise

    def reload_views_only(self) -> None:
        for view in (self.tree_panel.tree, self.works_panel.works, self.works_panel.versions):
            view.viewport().update()
        self.on_version_selected(self.works_panel.selected_version())

    def on_node_selected(self, node: dict[str, Any] | None, select_work: str | None = None) -> None:
        if node is not None and node["kind"] == "review":  # picked in To review
            self.show_review_row(node)
            return
        picked = self.tree_panel.selected_nodes()
        if node is not None and all(n["id"] != node["id"] for n in picked):
            picked = [node]  # selected in code, not yet in the tree
        path = self.tree_panel.path_of(node["id"]) if node else []
        crumbs = [str(n.get("label", "")) for n in path[:-1]]
        title = str(node.get("label", "")) if node else ""
        if len(picked) > 1:
            crumbs = [", ".join(str(n.get("label", "")) for n in picked[:4])]
            title = f"{len(picked)} selected"
        self.works_panel.set_header(" › ".join(crumbs), title)
        self.show_task_bar(picked if node else [])
        self.update_dcc_buttons()
        nodes = self.tree_panel.nodes or {n["id"]: n for n in self.nodes}
        below = self.tree_panel.everything_below.isChecked()
        categories = categories_for(nodes, picked, below) if node else []
        if not categories:
            if node is None and self.tree_panel.mode == "review":
                hint = "Pick a version to see it."
            elif node is None:
                hint = "Pick a subproject, task or category to see its works."
            elif node["kind"] == "task":
                hint = "This task has no categories yet. Edit it to add some."
            elif node["kind"] in ("subproject", "project") and not below:
                hint = (
                    "No tasks directly here. Tick Everything below to list the works of "
                    "the tasks under it."
                )
            else:
                hint = "No tasks here yet."
            self.works = []
            self.works_panel.set_counts(None)
            self.works_panel.set_message(hint)
            self.details.show_nothing("")
            return
        by_category = {c["id"]: c for c in categories}
        tasks = {c["parent_id"] for c in categories}
        several_tasks = len(tasks) > 1
        publish_tab = self.works_panel.tab == WorksPanel.PUBLISH
        publishes = {n["parent_id"]: n for n in self.nodes if n["kind"] == "publish"}
        # The work of the version picked in To review is listed even when omitted.
        show_all = self.tree_panel.show_omitted.isChecked()
        review_work = self.tree_panel.review_work()
        works = []
        # Both tabs' counts, so publish mode can say how many works it is not showing.
        counts = [0, 0]
        for n in self.nodes:
            if n["kind"] != "work" or n["parent_id"] not in by_category:
                continue
            publish = publishes.get(n["id"])
            show_omitted = show_all or n["id"] == review_work
            if show_omitted or not is_omitted(n):
                counts[0] += 1
                if publish is not None and (show_omitted or not publish.get("omitted")):
                    counts[1] += 1
            if publish_tab and publish is None:
                continue
            # Omitted (TM5-147): hidden unless Show omitted; on the Publish tab the work's
            # publish can be omitted on its own.
            publish_omitted = (publish or {}).get("omitted") if publish_tab else None
            if not show_omitted and (is_omitted(n) or publish_omitted):
                continue
            works.append(
                {
                    **n,
                    "dcc": normalise_dcc(n.get("type")) or n.get("type"),
                    "category_label": self._category_label(
                        by_category[n["parent_id"]], node["kind"], several_tasks
                    ),
                    "task_assignees": [
                        p["id"]
                        for p in nodes.get(by_category[n["parent_id"]]["parent_id"], {}).get(
                            "assignees"
                        )
                        or []
                    ],
                    "publish_id": (publish or {}).get("id"),
                    "publish_omitted": publish_omitted,
                    # What the tab lists: publish versions on the Publish tab.
                    "version_count": (publish if publish_tab else n).get("version_count", 0),
                    "version_word": "publish version" if publish_tab else "version",
                    # Ever published, in words (TM5-173).
                    "badges": [badge("published" if publish else "never_published")],
                    "badge_tip": badges_tooltip(["published" if publish else "never_published"]),
                }
            )
        for work in works:
            work["open_by"] = self.presence.get(work["id"], [])
        self.works = works
        self.works_panel.set_counts(*counts)
        self._load_presence([w["id"] for w in works])
        if not works:
            if not publish_tab:
                hint = "No works here yet. Save New Work from a DCC, or add a Work from File."
            elif counts[0]:
                n = counts[0]
                hint = "Nothing published here yet.\n\nThis is the Publish tab. " + (
                    "1 work is here: switch to the Works tab to see it."
                    if n == 1
                    else f"{n} works are here: switch to the Works tab to see them."
                )
            else:
                hint = "Nothing published here yet."
            self.works_panel.set_message(hint)
            self.details.show_nothing("")
            return
        self.works_panel.set_message("")
        # Records name the person (principal id); the actor adds "@host", so never match it.
        self.works_panel.set_context(
            self.me_id(),
            (self.api.dcc or {}).get("name"),
            assignments=any(n.get("assignees") for n in self.nodes if n["kind"] == "task"),
        )
        self.works_panel.set_works(works, select_work)
        self.apply_local_counts()

    def _category_label(self, category: dict[str, Any], node_kind: str, several: bool) -> str:
        """A work row's category line: ``Animation`` under a task, ``anim / Animation``
        when the list mixes tasks, "" when one category is selected."""
        if several:
            task = self.tree_panel.nodes.get(category.get("parent_id") or "") or {}
            return f"{task.get('label', '')} / {category.get('label', '')}"
        return str(category.get("label", "")) if node_kind != "category" else ""

    def on_work_selected(self, work: dict[str, Any] | None, select_version: str | None = None):
        """Show ``work``'s versions. They are read on a worker thread without touching
        their files (a share answers each file call in milliseconds), so the window stays
        responsive however many versions there are; a newer selection drops older answers."""
        self.update_dcc_buttons()
        revealing = getattr(self, "_reveal_version", None)
        if revealing is not None and work is not None and work["id"] == revealing[0]:
            self._reveal_version = None  # ``reveal`` asked for this version of this work
            if select_version is None:
                select_version = revealing[1]
        # A live update can overtake the read of a version picked in To review, or come
        # before that version is synced here: it is still the one asked for.
        review = self._review_pick(work)
        if select_version is None:
            select_version = review
        review = review if select_version == review else None
        self._versions_token += 1
        known_list = (self.api.project_root, (work or {}).get("id"), self.works_panel.tab)
        if known_list != self._known_list:
            self._known_list, self._version_known, self._files_known = known_list, {}, {}
        for vid, extras in self._version_extras.items():
            # Not the reviews: the Review block keeps what it shows itself.
            kept = {k: v for k, v in extras.items() if k != "reviews"}
            self._version_known.setdefault(vid, {}).update(kept)
        self._version_extras, self._version_asking = {}, set()
        token = self._versions_token
        if work is None:
            self.works_panel.set_versions([])
            self.details.show_nothing()
            return
        include_deleted = self.tree_panel.show_deleted.isChecked()
        works_tab = self.works_panel.tab == WorksPanel.WORKS
        api = self.api

        def fetch():
            if works_tab:
                return api.call(
                    "work_versions.details",
                    work_id=work["id"],
                    include_deleted=include_deleted,
                    check_files=False,
                )["work_versions"]
            found = api.call(
                "publish_versions.details",
                work_id=work["id"],
                include_deleted=include_deleted,
                check_files=False,
            )
            stable = found.get("stable") or {}
            return [{**v, "stable": stable} for v in found["publish_versions"]]

        def show(found):
            if token != self._versions_token:
                return
            if works_tab:
                versions = [self._decorate_work_version(work, v) for v in found]
                versions = mark_not_latest(versions, self._dcc_open_version())
            else:
                versions = [self._decorate_publish_version(v) for v in found]
            versions.sort(key=lambda v: v["number"], reverse=True)
            select = select_version
            if select is None:  # a reload keeps the user's pick; the default is for a new list
                current = (self.works_panel.selected_version() or {}).get("id")
                if current and any(v["id"] == current for v in versions):
                    select = current
            if review is not None and all(v["id"] != review for v in versions):
                self.review_row_not_here()  # never another version in its place
                versions = []
            elif review is not None:
                self._review_asked = None
            versions, chosen = self.local_versions(versions, select)
            self.works_panel.set_versions(versions, chosen, asked=select_version is not None)
            startup_clock.mark("versions")
            self.first_view_shown()

        def failed(exc):
            if token == self._versions_token:
                if review is not None:  # what is listed is another work's
                    self.works_panel.set_versions([])
                self.fail(exc, "Could not read the versions")
                self.first_view_shown()

        self.background.run(fetch, show, failed)

    def _load_presence(self, work_ids: list[str]) -> None:
        """Who has these works open, read on a worker thread, then drawn on the rows."""
        self._presence_token += 1
        token = self._presence_token
        if not work_ids:
            return
        api = self.api

        def fetch():
            return api.call("presence.who_has_open", work_ids=work_ids)["works"]

        def show(found):
            if token != self._presence_token:
                return
            self.presence = found
            self.works_panel.update_rows(
                self.works_panel.works, lambda w: {**w, "open_by": found.get(w["id"], [])}
            )
            self._show_open_by()

        self.background.run(fetch, show, lambda _exc: None)

    def _dcc_open_version(self) -> str | None:
        """The work version the attached DCC has open, if any."""
        return ((self.dcc_state or {}).get("context") or {}).get("work_version_id")

    def _show_open_by(self) -> None:
        """Write who has each shown version open on its row, and draw the details again."""
        panel, work = self.works_panel, self.works_panel.selected_work()
        if work is None:
            return
        rows = [
            {**v, "open_by_names": self._open_by_names(work, v)}
            for v in panel._all_versions
            if v.get("kind") == "work_version"
        ]
        marked = {v["id"]: v for v in mark_not_latest(rows, self._dcc_open_version())}
        panel._all_versions = [marked.get(v.get("id"), v) for v in panel._all_versions]
        panel.update_rows(panel.versions, lambda v: marked.get(v.get("id"), v))
        self.on_version_selected(panel.selected_version())

    def show_author_names(self) -> None:
        """The studio people's names are read after the first view (a slow share must not
        hold the window back): put them where a raw id shows until then."""
        self.works_panel.show_author_names()
        self._show_open_by()
        for view in (self.works_panel.works, self.works_panel.versions):
            view.viewport().update()

    def _open_by_names(self, work: dict[str, Any], version: dict[str, Any]) -> list[str]:
        return [
            author_name(str(p.get("name") or p.get("user") or ""))
            for p in self.presence.get(work["id"], [])
            if p.get("work_version_id") == version["id"]
        ]

    def _decorate_work_version(self, work, detail: dict[str, Any]) -> dict[str, Any]:
        record = detail["record"]
        number = int((record.get("body") or {}).get("number") or 0)
        keys = [
            k
            for k, on in (
                ("published", detail.get("published")),
                ("deleted", detail.get("deleted")),
                ("conflict", detail.get("conflicts")),
                ("inputs_behind", detail.get("out_of_date")),
            )
            if on
        ]
        open_by = self._open_by_names(work, record)
        body = record.get("body") or {}
        scene = detail.get("abs_path") or ""
        image = scene if not body.get("folder") and is_image(scene) else None
        return {
            **detail,
            "id": record["id"],
            "kind": "work_version",
            "number": number,
            "number_text": f"v{number:03d}",
            "badge_keys": keys,
            "badges": _badges(keys, detail),
            "badge_tip": badges_tooltip(keys),
            "open_by_names": open_by,
            # What a row shows: its thumbnail, else a file work's own image (TM5-151),
            # else a card naming the file type.
            "thumb": detail.get("thumbnail_path") or image,
            "card": "FOLDER"
            if body.get("folder")
            else _type_card(body.get("file_format") or scene),
        }

    def _decorate_publish_version(self, detail: dict[str, Any]) -> dict[str, Any]:
        record = detail["record"]
        body = record.get("body") or {}
        number = int(body.get("number") or 0)
        keys = [
            k
            for k, on in (
                ("live", detail.get("is_live")),
                ("promoted", detail.get("is_promoted")),
                ("deleted", detail.get("deleted")),
                ("inputs_behind", detail.get("out_of_date")),
            )
            if on
        ]
        elements = detail.get("elements") or []
        entry = next((e for e in elements if e.get("entry")), elements[0] if elements else None)
        image = next(
            (
                e["abs_path"]
                for e in elements
                if not e.get("bundled") and is_image(e.get("abs_path"))
            ),
            None,
        )
        return {
            **detail,
            "id": record["id"],
            "kind": "publish_version",
            "number": number,
            "number_text": f"v{number:03d}",
            "badges": _badges(keys, detail),
            "badge_tip": badges_tooltip(keys),
            "open_by_names": [],
            "folder": (entry or {}).get("abs_path"),
            "thumb": detail.get("thumbnail_path") or image,
            "card": _type_card((entry or {}).get("extension") or (entry or {}).get("path") or ""),
            "source_id": body.get("work_version_id"),
            # The LIVE / PROMOTED folders holding this version (TM5-114): it can come in
            # following them.
            "follows": [
                branch
                for branch, held in (detail.get("stable") or {}).items()
                if held.get("publish_version_id") == record["id"]
            ],
        }

    def _check_files(self, version: dict[str, Any]) -> None:
        """Look up the selected version's files (listed unchecked) on a worker thread,
        then show it again with what exists."""
        if version["kind"] == "work_version":
            if version.get("scene_exists") is not None or not version.get("abs_path"):
                return
            paths = [version["abs_path"]]
        else:
            elements = version.get("elements") or []
            if all(e.get("exists") is not None for e in elements):
                return
            paths = [e["abs_path"] for e in elements if e.get("abs_path")]
            if not paths:
                return
        api, version_id = self.api, version["id"]

        def fetch():
            return api.call("files.exist", paths=paths)["exists"]

        def show(exists):
            self._files_known.update({path: bool(exists.get(path)) for path in paths})

            def checked(v):
                if v.get("id") != version_id:
                    return v
                if v["kind"] == "work_version":
                    return {**v, "scene_exists": bool(exists.get(v.get("abs_path")))}
                elements = [
                    {**e, "exists": bool(exists.get(e.get("abs_path")))}
                    for e in v.get("elements") or []
                ]
                return {**v, "elements": elements}

            self.works_panel.update_rows(self.works_panel.versions, checked)
            selected = self.works_panel.selected_version()
            if selected is not None and selected.get("id") == version_id:
                self.on_version_selected(selected)

        self.background.run(fetch, show, lambda _exc: None)

    def _as_known(self, version: dict[str, Any]) -> dict[str, Any]:
        """``version`` for the details to draw: what was not asked again yet since the
        versions were read is as it was last known."""
        files = self._files_known
        drawn = {**self._version_known.get(version["id"], {}), **version}
        if version["kind"] == "work_version":
            if version.get("scene_exists") is None:
                drawn["scene_exists"] = files.get(version.get("abs_path"))
        elif version.get("elements"):
            drawn["elements"] = [
                {**e, "exists": files.get(e.get("abs_path"))} if e.get("exists") is None else e
                for e in version["elements"]
            ]
        return drawn

    def on_version_selected(self, version: dict[str, Any] | None) -> None:
        self.update_dcc_buttons()
        work = self.works_panel.selected_work()
        if version is None or work is None:
            self.details.show_nothing()
            return
        self.details.dcc = self.api.dcc
        context = (getattr(self, "dcc_state", None) or {}).get("context") or {}
        self.details.open_work_version = context.get("work_version_id")
        self.details.ingestors = self.ingestors
        self.details.preferred = dict(self.settings.ingestors)
        self._check_files(version)
        version = {**version, **self._version_extras.get(version["id"], {})}
        if version["kind"] == "work_version":
            people = [
                p
                for p in self.presence.get(work["id"], [])
                if p.get("work_version_id") in (None, version["id"])
            ]
            self.details.version_numbers = {
                str(v.get("id")): int(
                    ((v.get("record") or {}).get("body") or {}).get("number") or 0
                )
                for v in self.works_panel._all_versions
            }
            self.details.show_work_version(work, self._as_known(version), people)
        else:
            if "source_text" not in version and version.get("source_id"):
                self._load_source_text(work, version)
            self.details.show_publish_version(work, self._as_known(version))
            self.load_ingestors()
            self._gate_promote(version)
            self._load_used_by(version)
        self._load_reviews(version)
        self.show_local_state(version)

    def _load_used_by(self, version: dict[str, Any]) -> None:
        """Which works use the shown publish version's work, off the UI thread, for the
        panel's Dependencies fold. Kept by id, so a redraw does not ask again."""
        if "used_by" in version or not self.api.is_open or self._asking(version, "used_by"):
            return
        api, vid, token = self.api, version["id"], self._versions_token

        def fetch():
            return api.call(
                "publish_versions.dependencies", record_id=vid, direction="down", depth=1
            )

        def show(result):
            self._keep_extra(token, vid, "used_by", result)
            self.details.set_used_by(vid, result)

        def failed(_exc):
            self._keep_extra(token, vid, "used_by", None, keep=False)
            self.details.set_used_by(vid, None)

        self.background.run(fetch, show, failed)

    def _load_reviews(self, version: dict[str, Any]) -> None:
        """The reviews and notes of a version that was sent for review, off the UI thread,
        for the panel's Review block. Kept by id, as "Used by" is."""
        if not version.get("review") or "reviews" in version or not self.api.is_open:
            return
        if self._asking(version, "reviews"):
            return
        api, vid, token = self.api, version["id"], self._versions_token

        def fetch():
            return api.call("reviews.get", version_id=vid)

        def show(result, keep=True):
            self._keep_extra(token, vid, "reviews", result, keep=keep)
            block = self.details.review_of(vid)
            if block is not None and token == self._versions_token:
                block.set_result(result)

        self.background.run(fetch, show, lambda _exc: show(None, keep=False))

    def _gate_promote(self, version: dict[str, Any]) -> None:
        """Ask the engine, off the UI thread, whether this person may promote the shown
        publish version; a refusal turns the panel's Promote off with its reason."""
        if not self.api.is_open or version.get("is_promoted") or "promote_refused" in version:
            return
        if self._asking(version, "promote_refused"):
            return
        api, vid, token = self.api, version["id"], self._versions_token

        def fetch():
            checks = [{"action": "promote_publish_version", "target_id": vid}]
            return api.call("access.can", checks=checks)["results"][0]

        def show(result):
            refused = "" if result.get("allowed", True) else str(result.get("reason") or "")
            self._keep_extra(token, vid, "promote_refused", refused)
            shown = self.works_panel.selected_version() or {}
            if not refused and self._version_known.get(vid, {}).get("promote_refused"):
                if token == self._versions_token and shown.get("id") == vid:
                    self.on_version_selected(shown)  # allowed since: Promote is on again
            elif refused:
                self.details.gate_promote(vid, refused)

        def failed(_exc):
            self._keep_extra(token, vid, "promote_refused", None, keep=False)

        self.background.run(fetch, show, failed)

    def _load_source_text(self, work: dict[str, Any], version: dict[str, Any]) -> None:
        """``Work version vNNN`` for a publish version's details, read off the UI thread
        (the read waits for the project, which a background fetch may hold), then shown
        if that version is still the one selected."""
        if self._asking(version, "source_text"):
            return
        api, source_id = self.api, version["source_id"]
        vid, token = version["id"], self._versions_token

        def fetch():
            return api.call("records.get", record_id=source_id)

        def show(source):
            number = ((source or {}).get("body") or {}).get("number")
            text = f"Work version v{number:03d}" if number else ""
            self._keep_extra(token, vid, "source_text", text)
            shown = self.works_panel.selected_version() or {}
            known = self._version_known.get(vid, {}).get("source_text")
            if text and text != known and shown.get("id") == vid:
                # The row as it is now (its files checked meanwhile), not the old copy.
                extras = self._version_extras.get(vid, {})
                drawn = self._as_known({**shown, **extras, "source_text": text})
                self.details.show_publish_version(work, drawn)

        def failed(_exc):
            self._keep_extra(token, vid, "source_text", None, keep=False)

        self.background.run(fetch, show, failed)

    def _asking(self, version: dict[str, Any], key: str) -> bool:
        """True when ``key`` of ``version`` is already being asked; else mark it asked."""
        asking = (str(version["id"]), key)
        if asking in self._version_asking:
            return True
        self._version_asking.add(asking)
        return False

    def _keep_extra(self, token: int, vid: str, key: str, value: Any, keep: bool = True):
        """Keep an answer about version ``vid`` for later redraws, unless the
        versions were read again since it was asked (``token``). ``keep`` False: the
        question failed, so the next redraw asks again."""
        if token != self._versions_token:
            return
        self._version_asking.discard((vid, key))
        if keep:
            self._version_extras.setdefault(vid, {})[key] = value

    def settle(self, timeout: float = 15.0) -> bool:
        """Process events until no background read is in flight (tests, benchmarks and
        scripted use; the window itself never waits). False on timeout."""
        import time

        app = QApplication.instance()
        deadline = time.monotonic() + timeout
        idle = 0
        while time.monotonic() < deadline:
            app.processEvents(QEventLoop.ProcessEventsFlag.AllEvents, 20)
            idle = idle + 1 if not self.background.busy() else 0
            if idle >= 3:
                return True
            time.sleep(0.002)
        return False

    def reveal(
        self,
        category_id: str,
        work_id: str | None = None,
        version_id: str | None = None,
        tab: int = WorksPanel.WORKS,
    ) -> None:
        """Select a category, then a work in it, then a version of that work."""
        if self.works_panel.tab != tab:
            self.works_panel.set_tab(tab, emit=False)
        self.tree_panel.select(category_id, emit=False)
        # Selecting the work reads its versions once, already aiming at ``version_id``;
        # reading them again here doubled the slowest read of opening a project.
        self._reveal_version = (work_id, version_id) if work_id and version_id else None
        try:
            self.on_node_selected(self.tree_panel.selected_node(), select_work=work_id)
        finally:
            pending, self._reveal_version = self._reveal_version, None
        if pending is not None:  # the work was not selected anew (nothing read it yet)
            work = self.works_panel.selected_work()
            if work and work["id"] == work_id:
                self.on_work_selected(work, select_version=version_id)

    def reveal_work(self, work_id: str, version_id: str | None = None, tab: int = 0) -> None:
        """Reload, then show ``work_id`` (and ``version_id``) wherever it is."""
        self.reload()
        work = next((n for n in self.nodes if n["id"] == work_id), None)
        if work is not None:
            self.reveal(work["parent_id"], work_id, version_id, tab)

    def focus_record(self, record_id: str) -> None:
        """Show a work version, publish version, work or tree node by id."""
        try:
            record = self.api.call("records.get", record_id=record_id)
        except HubError:
            return
        if not record:
            return
        kind = record.get("kind")
        if kind == "work_version":
            self.reveal_work(record["parent_id"], record["id"])
        elif kind == "work":
            self.reveal_work(record["id"])
        elif kind in ("subproject", "task", "category"):
            self.tree_panel.select(record["id"])

    # -- search --------------------------------------------------------------------------

    def _run_search(self) -> None:
        text = self.search.text().strip()
        self.search_results.clear()
        if len(text) < 2 or not self.api.is_open:
            self.search_results.hide()
            return
        try:
            if os.path.isabs(text):
                found = self.api.call("work_versions.context_for_path", path=text)
                work = next(
                    (n for n in self.nodes if n["id"] == (found or {}).get("work_id")), None
                )
                hits = []
                if found and work:
                    hits = [
                        {
                            "label": f"{work.get('label', '')} v{found.get('number', 0):03d}",
                            "detail": self.breadcrumb(work["parent_id"]),
                            "category_id": work["parent_id"],
                            "work_id": work["id"],
                            "version_id": found.get("work_version_id"),
                        }
                    ]
            else:
                result = self.api.call("search.works", query=text, limit=20)
                hits = [
                    {
                        "label": h.get("label", ""),
                        "detail": " / ".join(
                            str(p.get("label", "")) for p in h.get("path", [])[1:]
                        ),
                        "category_id": h.get("category_id"),
                        "work_id": (h.get("work") or {}).get("id"),
                        "version_id": None,
                    }
                    for h in result.get("hits", [])
                ]
        except HubError as exc:
            self.fail(exc, "Search failed")
            return
        if not hits:
            item = QListWidgetItem("No work matches.")
            item.setFlags(Qt.ItemFlag.NoItemFlags)
            self.search_results.addItem(item)
        for hit in hits:
            item = QListWidgetItem(f"{hit['label']}\n{hit['detail']}")
            item.setData(Qt.ItemDataRole.UserRole, hit)
            self.search_results.addItem(item)
        width = max(self.search.width(), 520)
        self.search_results.setFixedWidth(width)
        rows = min(8, self.search_results.count())
        self.search_results.setFixedHeight(rows * 44 + 8)
        self.search_results.move(self.search.mapToGlobal(QPoint(0, self.search.height() + 4)))
        self.search_results.show()

    def _search_enter(self) -> None:
        self._run_search()
        if self.search_results.count():
            self._search_pick(self.search_results.item(0))

    def _search_pick(self, item: QListWidgetItem) -> None:
        hit = item.data(Qt.ItemDataRole.UserRole)
        self.search_results.hide()
        if not hit:
            return
        self.reveal(hit["category_id"], hit["work_id"], hit.get("version_id"))
        self.search.clear()

    # -- live updates --------------------------------------------------------------------

    def start_live_updates(self) -> None:
        self.stop_live_updates()
        if not self.live_updates or not self.api.is_open:
            return
        api = self.api
        handle = api.handle
        try:
            cursor = {"value": api.call("events.cursor")["cursor"]}
        except HubError:
            return

        def step():
            if api.handle != handle:
                raise HubError("project changed")
            result = api.call("events.poll", after=cursor["value"], wait_ms=POLL_MS)
            cursor["value"] = result["cursor"]
            return result if result.get("events") else None

        self._event_poller = Poller(self.background, step, lambda _r: self._reload_timer.start())
        self._event_poller.start()

    def stop_live_updates(self) -> None:
        if self._event_poller is not None:
            self._event_poller.stop()
            self._event_poller = None

    # -- tracker sync --------------------------------------------------------------------

    def auto_sync_tracker(self, force: bool = False) -> None:
        """Ask the engine to sync with the linked tracker, off the UI thread. It pulls only
        when the tracker changed; the next check is scheduled when the answer arrives."""
        self._tracker_timer.stop()
        if not self.api.is_open:
            return
        self._tracker_token += 1
        token, api, handle = self._tracker_token, self.api, self.api.handle

        def work():
            return api.call("tracker.auto_sync", handle=handle, force=force)

        def done(status):
            if token == self._tracker_token:
                self.set_tracker_status(status)

        def failed(_exc):
            if token == self._tracker_token:
                self._schedule_tracker_sync(OFFLINE_INTERVAL_MS)

        self.background.run(work, done, failed)

    def set_tracker_status(self, status: dict[str, Any]) -> None:
        self.tracker_status = status
        self.show_tracker_status()
        if status.get("state") == "not_linked":
            return
        if status.get("state") == "synced":
            self._reload_timer.start()
        self._schedule_tracker_sync(
            OFFLINE_INTERVAL_MS if status.get("state") in ("offline", "busy") else INTERVAL_MS
        )

    def _schedule_tracker_sync(self, interval: int) -> None:
        if self.tracker_sync and self.api.is_open:
            self._tracker_timer.start(interval)

    def review_tracker(self) -> TrackerFindingsDialog | None:
        """The findings of the last sync, with Hide, Restore and Sync Now."""
        if not self.tracker_status:
            return None
        dialog = TrackerFindingsDialog(
            self.api, self.tracker_status, parent=self, background=self.background
        )
        handle = self.api.handle

        def changed():
            if self.api.handle != handle:  # another project opened meanwhile
                return
            self.tracker_status = dialog.status
            self.show_tracker_status()
            self._reload_timer.start()

        dialog.changed.connect(changed)
        dialog.open()
        return dialog

    def closeEvent(self, event) -> None:  # noqa: N802 - Qt's name
        if not self.close_review():
            event.ignore()
            return
        self.remember_selection()
        self.save_window_layout()
        self.stop_live_updates()
        self._tracker_token += 1
        self._tracker_timer.stop()
        self.stop_dcc()
        self.say_closed_to_dcc()
        self.search_results.hide()
        super().closeEvent(event)

    # -- shared helpers for the actions --------------------------------------------------

    def selected_category(self) -> dict[str, Any] | None:
        node = self.current_node
        if node is None:
            return None
        if node["kind"] == "category":
            return node
        work = self.works_panel.selected_work()
        if work is not None:  # a task, subprojects or several nodes: the work's category
            return next((n for n in self.nodes if n["id"] == work["parent_id"]), None)
        return None

    def category_of(self, work: dict[str, Any]) -> dict[str, Any] | None:
        """The category node ``work`` lives in."""
        return next((n for n in self.nodes if n["id"] == work.get("parent_id")), None)

    def add_tree_save_items(self, menu, node: dict[str, Any]) -> None:
        """Save New Work and New Work on a category, or on a task for each of its
        categories (TM4's right-click save, in the tree)."""
        if node.get("deleted"):
            return
        if node["kind"] == "category":
            self.add_save_items(menu, node)
            return
        categories = [
            n
            for n in self.nodes
            if n["kind"] == "category"
            and n.get("parent_id") == node["id"]
            and not n.get("deleted")
            and n.get("status") != "omitted"
        ]
        if not categories:
            return
        # The dialog's pickers move it anywhere; it starts at the task's first category.
        new_work = self.add_save_items(menu, categories[0])
        if len(categories) > 1:
            new_work.clear()
            for category in categories:
                sub = self.build_new_work_menu(category, new_work)
                sub.setTitle(str(category.get("label", "")))
                new_work.addMenu(sub)

    def breadcrumb(self, node_id: str | None) -> str:
        return " / ".join(str(n.get("label", "")) for n in self.tree_panel.path_of(node_id))
