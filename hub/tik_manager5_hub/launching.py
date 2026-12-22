"""Launching DCCs from the hub with the project's launch profiles (TM5-174).

TM4 could not start a DCC. Here Launch starts one for the selected task, with or without a
scene, through a launch profile from the project's or the studio's settings
(``tik_manager5.engine.launch``): the version it must be, its environment, extra paths and
arguments. The DCC gets ``TIK_PROJECT_ROOT``, ``TIK_TASK_ID`` and ``TIK_HUB_RUNTIME_DIR``;
its bridge serves the hub from that folder at start, and the hub, watching the folder,
attaches to it on its own: the DCC bar appears and Save New Work, Publish and Load act on
that DCC. When the DCC closes the hub goes back to working on its own.

A hub already attached to a DCC still launches others; they run on their own (their Tik
Manager menu opens a hub of their own), since one hub follows one DCC.
"""

from __future__ import annotations

import os
import time
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QMenu

from tik_manager5.engine.launch import (
    LaunchProfile,
    default_profile,
    handshake_dir,
    profiles_from,
    version_constraint,
)
from tik_manager5_hub.api import HubError, connect_dcc
from tik_manager5_hub.dccs import (
    KNOWN_DCCS,
    DccResolver,
    display_name,
    launch_dcc,
    normalise_dcc,
    starts_through_launcher,
)
from tik_manager5_hub.views.dcc_icons import dcc_icon

if TYPE_CHECKING:
    from tik_manager5_hub.main_window import MainWindow

__all__ = ["LAUNCH_WAIT_S", "LaunchActions"]

#: How long the hub waits for a launched DCC to attach (a cold Maya takes minutes).
LAUNCH_WAIT_S = 600.0
#: How often it looks.
WATCH_MS = 500


def _set_logo(action: Any, dcc: str | None) -> None:
    """Put the DCC's own logo on a launch menu ``action``, where it has one."""
    icon = dcc_icon(dcc)
    if icon is not None:
        action.setIcon(icon)


def _installed_key(configured: dict[str, str]) -> tuple:
    """What the installed DCCs depend on besides the disk: the paths set in Settings and the
    environment the resolver reads."""
    env = [os.environ.get(f"TIK_{d.upper()}_EXE") for d in KNOWN_DCCS]
    return (
        tuple(sorted(configured.items())),
        os.environ.get("PATH"),
        os.environ.get("ProgramFiles"),
        tuple(env),
    )


def _scan_installed(configured: dict[str, str]) -> tuple[str, ...]:
    """The KNOWN_DCCS found on this machine, in their order: thousands of stats and dozens
    of globs on Windows, so the hub does it once, not on every menu."""
    resolver = DccResolver(configured)
    found = []
    for dcc in KNOWN_DCCS:
        try:
            exe = resolver.resolve(dcc)
        except OSError:
            exe = None
        if exe is not None:
            found.append(dcc)
    return tuple(found)


class LaunchActions:
    #: ``subprocess.Popen`` unless a test puts its own here.
    popen: Callable[..., Any] | None = None
    #: (key, names) of the installed DCCs the Launch menus list; None: not scanned yet.
    _installed_dccs: tuple[tuple, tuple[str, ...]] | None = None

    # -- what to launch ------------------------------------------------------------------

    def launch_profiles(self: MainWindow) -> list[LaunchProfile]:
        """The resolved ``launch`` settings: the studio's profiles, the project's on top."""
        if not self.api.is_open:
            return []
        try:
            resolved = self.api.raw("settings.get", handle=self.api.handle)
        except HubError:
            return []
        values = {
            i["key"]: i["value"] for i in resolved.get("items", []) if i["section"] == "launch"
        }
        return profiles_from(values)

    def installed_dccs(self: MainWindow) -> tuple[str, ...]:
        """The DCCs installed here, scanned once per DCC Applications setting (and again
        after Settings closes or a project opens); scanned now if no scan finished yet."""
        configured = dict(self.settings.dcc_executables)
        key = _installed_key(configured)
        cached = self._installed_dccs
        if cached is not None and cached[0] == key:
            return cached[1]
        names = _scan_installed(configured)
        self._installed_dccs = (key, names)
        return names

    def warm_installed_dccs(self: MainWindow) -> None:
        """Scan for the installed DCCs off the UI thread, so a Launch menu finds them ready
        (a DCC installed meanwhile shows after the next scan)."""
        configured = dict(self.settings.dcc_executables)
        key = _installed_key(configured)

        def done(names):
            if _installed_key(dict(self.settings.dcc_executables)) == key:
                self._installed_dccs = (key, names)

        self.background.run(lambda: _scan_installed(configured), done, lambda _exc: None)

    def task_of(self: MainWindow, record_id: str | None) -> dict[str, Any] | None:
        """The task ``record_id`` (a task, a category, or a work's category) is in."""
        by_id = {n["id"]: n for n in self.nodes}
        work = next((w for w in self.works if w.get("id") == record_id), None)
        node = by_id.get((work or {}).get("parent_id") or record_id or "")
        while node is not None:
            if node["kind"] == "task":
                return node
            node = by_id.get(node.get("parent_id") or "")
        return None

    def launch_target(self: MainWindow) -> dict[str, Any] | None:
        """What Launch starts for: the selected task (or the task of the selected category
        or work), else the selected subproject or the project."""
        node = self.current_node
        work = self.works_panel.selected_work()
        task = self.task_of(node["id"] if node else None)
        if task is None and work is not None:
            task = self.task_of(work.get("parent_id"))
        return task or node or self.tree_panel.root_node()

    def build_launch_menu(
        self: MainWindow, target: dict[str, Any] | None = None, parent: Any = None
    ) -> QMenu:
        """One entry per launch profile, then the installed DCCs without one."""
        target = target or self.launch_target()
        menu = QMenu(parent or self)
        if not self.api.is_open or target is None:
            menu.addAction("Open a project first").setEnabled(False)
            return menu
        where = target.get("label") or self._project_name
        menu.addAction(f"Launch for {where}").setEnabled(False)
        menu.addSeparator()
        profiles = self.launch_profiles()
        for profile in profiles:
            text = profile.title
            if profile.version and profile.version not in text:
                text += f"  \u00b7  {display_name(profile.dcc)} {profile.version}"
            action = menu.addAction(
                text, lambda p=profile: self.launch(target["id"], profile=p, target=target)
            )
            _set_logo(action, profile.dcc)
            action.setToolTip(f"Launch profile {profile.name}")
        with_profile = {p.dcc for p in profiles}
        others = [d for d in self.installed_dccs() if d not in with_profile]
        if others:
            if profiles:
                menu.addSeparator()
            for dcc in others:
                action = menu.addAction(
                    display_name(dcc),
                    lambda d=dcc: self.launch(target["id"], dcc=d, target=target),
                )
                _set_logo(action, dcc)
        if not profiles and not others:
            menu.addAction("No DCC found on this machine").setEnabled(False)
        menu.addSeparator()
        menu.addAction("Launch Profiles...", lambda: self.open_settings("project/launch"))
        return menu

    def add_launch_menu(self: MainWindow, menu: QMenu, node: dict[str, Any]) -> QMenu:
        """A task's right-click menu gets Launch."""
        sub = self.build_launch_menu(node, parent=menu)
        sub.setTitle("Launch")
        menu.addMenu(sub)
        return sub

    def show_launch_menu(self: MainWindow) -> None:
        button = self.launch_button
        menu = self.build_launch_menu()
        menu.exec(button.mapToGlobal(button.rect().bottomLeft()))
        menu.deleteLater()  # its actions have run; kept, one would pile up per click

    # -- launching -----------------------------------------------------------------------

    def launch(
        self: MainWindow,
        record_id: str | None,
        *,
        profile: LaunchProfile | None = None,
        dcc: str | None = None,
        scene: str | None = None,
        scene_version: str | None = None,
        target: dict[str, Any] | None = None,
    ) -> Any:
        """Start a DCC for ``record_id``'s task, through ``profile`` (default: the profile
        for ``dcc`` named after it, else its first). Returns the process, or None after
        saying why not."""
        if not self.api.is_open:
            return None
        if profile is None:
            profile = default_profile(self.launch_profiles(), dcc)
        dcc = profile.dcc if profile is not None else normalise_dcc(dcc)
        if not dcc:
            return None
        root = self.tree_panel.root_node()
        record_id = record_id or (root["id"] if root else None)
        task = self.task_of(record_id)
        try:
            values = self.api.call("metadata.get", record_id=record_id)["values"] or {}
        except HubError:
            values = {}
        wanted = version_constraint(values, dcc, profile)
        exe = DccResolver(self.settings.dcc_executables).resolve(dcc, scene_version, pinned=wanted)
        name = display_name(dcc)
        if exe is None:
            self.set_status(
                f"{name} {wanted or scene_version or ''}".rstrip()
                + " is not installed here. Set its path in Settings > DCC Applications, or "
                f"TIK_{dcc.upper()}_EXE.",
                error=True,
            )
            return None
        # One hub follows one DCC: while attached, a launched DCC runs on its own.
        runtime_dir = None if self.api.dcc else handshake_dir(dcc)
        try:
            process = launch_dcc(
                exe,
                self.api.project_root,
                scene=scene,
                profile=profile,
                task_id=task["id"] if task else None,
                runtime_dir=runtime_dir,
                plugin_dirs=self.settings.plugin_dirs,
                popen=self.popen,
            )
        except OSError as exc:
            self.fail(exc, f"Could not start {name}")
            return None
        what = os.path.basename(scene) if scene else (target or task or {}).get("label", "")
        self.set_status(f"Starting {name} ({exe.path})" + (f" for {what}" if what else ""))
        if runtime_dir:
            # A launcher is gone long before its DCC attaches: nothing to follow. The hub
            # still sees that DCC close, through its sidecar (``dcc_gone``).
            follow = None if starts_through_launcher(exe.path) else process
            self.watch_launch(runtime_dir, follow, dcc)
        return process

    # -- attaching -----------------------------------------------------------------------

    def watch_launch(self: MainWindow, runtime_dir: str, process: Any, dcc: str) -> None:
        """Wait for the launched DCC to serve from ``runtime_dir``, then attach to it."""
        from tik_manager5.sidecar.discovery import discovery_path

        timer = QTimer(self, interval=WATCH_MS)
        started = time.monotonic()

        def look():
            exited = process is not None and process.poll() is not None
            if exited or time.monotonic() - started > LAUNCH_WAIT_S:
                timer.stop()
                timer.deleteLater()
                return
            if not discovery_path(runtime_dir).is_file():
                return
            timer.stop()
            timer.deleteLater()

            def done(api):
                self.adopt_launched_dcc(api, process)

            def failed(exc):
                self.fail(exc, f"Could not attach to {display_name(dcc)}")

            self.background.run(lambda: connect_dcc(runtime_dir), done, failed)

        timer.timeout.connect(look)
        timer.start()
        self._launch_timers = [*getattr(self, "_launch_timers", []), timer]

    def adopt_launched_dcc(self: MainWindow, api: Any, process: Any = None) -> bool:
        """Work through ``api``, the sidecar of a DCC this hub launched: the open project
        opens again through it and the DCC bar shows. False when the hub already follows a
        DCC (the new one then runs on its own)."""
        name = display_name((api.dcc or {}).get("name"))
        if self.api.dcc:
            self.set_status(f"{name} started; it runs on its own (this hub follows another DCC).")
            return False
        root = self._root_to_reopen()
        if self.api.is_open:
            self.close_project()
        self._own_api = self.api
        self.api = api
        self.attach_dcc()
        # Its windows own the hub, as they do a hub opened from its menu: the hub stays in
        # front of the DCC however the artist clicks around it. An owned window outlives an
        # owner in another process, so the hub stays when the DCC closes.
        if self.own_by_dcc():
            self.bring_to_front()
        if root:
            self.open_project(root)
        self.set_status(f"Attached to {name}")
        if process is not None and hasattr(process, "poll"):
            timer = QTimer(self, interval=WATCH_MS * 2)
            timer.timeout.connect(lambda: self._launched_exited(api, process, timer))
            timer.start()
        return True

    def _root_to_reopen(self: MainWindow) -> str:
        """The project to open again through the api about to take over: the open one, or
        the one still being opened. An open in flight is dropped (its handle belongs to the
        old api's sidecar) so that it opens again, not "already being opened"."""
        if self.api.is_open:
            return self.api.project_root
        root = self._opening_root
        if root:
            self._open_token += 1
            self._opening = ""
            self._opening_root = ""
        return root

    def _launched_exited(self: MainWindow, api: Any, process: Any, timer: QTimer) -> None:
        if process.poll() is None:
            return
        timer.stop()
        timer.deleteLater()
        if self.api is api:
            self.detach_launched_dcc()

    def detach_launched_dcc(self: MainWindow) -> None:
        """The launched DCC closed: the hub works on its own again, on the same project."""
        own = getattr(self, "_own_api", None)
        if own is None:
            return
        name = display_name((self.api.dcc or {}).get("name"))
        root = self._root_to_reopen()
        self.stop_dcc()
        self.disown()
        if self.api.is_open:
            self.close_project()
        self.api, self._own_api = own, None
        self._dcc_state = None
        self.dcc_bar.hide()
        self.dcc_bar_holder.hide()
        self._update_project_ui()
        if root:
            self.open_project(root)
        self.set_status(f"{name} closed; the hub works on its own again.")
