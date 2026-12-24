"""Opening the hub fast: the remembered view first, everything else after it."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path


def _reopened(qtbot, window, project, settings, monkeypatch):
    """A second window on ``project``, where the first one left the anim work selected;
    returns it and the jobs it ran on its worker threads, by name, in order."""
    from tik_manager5_hub.api import local_api
    from tik_manager5_hub.main_window import MainWindow
    from tik_manager5_hub.settings import HubSettings

    root, info = project
    window.open_project(str(root))
    window.settle()
    window.reveal(info["anim_category_id"], info["anim_work_id"])
    window.settle()
    window.close_project()  # remembers the selection
    settings.save()

    names: list[str] = []
    api = local_api(read_max_age=0.0)
    api.hello()
    again = MainWindow(api, HubSettings.load(settings.path), live_updates=False)
    qtbot.addWidget(again)
    real = again.background.run

    def run(fn, done=None, failed=None):
        names.append(fn.__qualname__.split(".<locals>")[0])
        real(fn, done, failed)

    monkeypatch.setattr(again.background, "run", run)
    again.open_project(str(root))
    again.settle()
    return again, names


def test_reopening_reads_the_remembered_works_versions_once(
    qtbot, window, project, settings, monkeypatch
):
    again, names = _reopened(qtbot, window, project, settings, monkeypatch)
    try:
        assert again.works_panel.selected_work()["id"] == project[1]["anim_work_id"]
        assert again.works_panel.versions.count() > 0
        assert names.count("MainWindow.on_work_selected") == 1
    finally:
        again.background.shutdown()
        again.api.close_project()


def test_the_extras_wait_for_the_first_view(qtbot, window, project, settings, monkeypatch):
    again, names = _reopened(qtbot, window, project, settings, monkeypatch)
    try:
        versions = names.index("MainWindow.on_work_selected")
        for extra in (
            "StatusActions.refresh_status_chips",
            "StructureActions.load_conflicts",
            "LocalWorkActions.load_local_overview",
            "LaunchActions.warm_installed_dccs",
        ):
            assert extra in names, extra
            assert names.index(extra) > versions, extra
        # ...and they ran: the chips show the person, the DCC scan is cached.
        assert again.person_chip.loaded
        assert again._installed_dccs is not None
    finally:
        again.background.shutdown()
        again.api.close_project()


def test_the_extras_run_when_there_is_nothing_to_open(window):
    """No recent project: nothing to wait for (the start page's chips load at once)."""
    assert window._first_view_shown
    window.settle()
    assert window._installed_dccs is not None


def test_the_studio_is_not_read_on_the_ui_thread_while_opening(window, project, monkeypatch):
    import threading

    root, _info = project
    on_ui: list[str] = []
    raw = window.api.raw

    def watched(method, **params):
        if method in ("studio.show", "access.whoami"):
            if threading.current_thread() is threading.main_thread():
                on_ui.append(method)
        return raw(method, **params)

    monkeypatch.setattr(window.api, "raw", watched)
    window.open_project(str(root))
    window.settle()
    assert window.person_chip.loaded
    assert on_ui == []


def test_the_start_up_clock_reports_each_step(tmp_path, project):
    """``TIK_HUB_TIMING``: a real hub process notes each step and exits once idle."""
    root, _info = project
    log = tmp_path / "timing.jsonl"
    hub = Path(__file__).resolve().parent.parent
    env = dict(
        os.environ,
        TIK_HUB_TIMING=str(log),
        TIK_HUB_TIMING_EXIT="1",
        QT_QPA_PLATFORM="offscreen",
        PYTHONPATH=os.pathsep.join([str(hub.parent / "src"), str(hub)]),
    )
    subprocess.run(
        [sys.executable, str(hub / "run_hub.py"), str(root)], env=env, timeout=120, check=True
    )
    entry = json.loads(log.read_text("utf-8").splitlines()[-1])
    steps = entry["marks"]
    for step in ("python", "imports", "qt", "window", "painted", "tree", "idle"):
        assert step in steps, step
    assert steps["python"] <= steps["imports"] <= steps["window"] <= steps["tree"] <= steps["idle"]
    assert entry["project"] == str(root)


def test_starting_the_hub_does_not_load_the_graph_editor(tmp_path, project):
    """The hub as it is started, its window open and idle: what only the advanced publishes
    need is not loaded. In a process of its own, as other tests import it."""
    hub = Path(__file__).resolve().parent.parent
    code = (
        "import sys\n"
        "from tik_manager5_hub.app import main\n"
        "try:\n    code = main()\nexcept SystemExit as end:\n    code = end.code\n"
        "names = ('main_window', 'views.graph_canvas', 'views.graph_editor', "
        "'views.workflows_page')\n"
        "print([n for n in names if 'tik_manager5_hub.' + n in sys.modules], code)\n"
    )
    env = dict(
        os.environ,
        TIK_HUB_TIMING=str(tmp_path / "timing.jsonl"),
        TIK_HUB_TIMING_EXIT="1",
        QT_QPA_PLATFORM="offscreen",
        PYTHONPATH=os.pathsep.join([str(hub.parent / "src"), str(hub)]),
    )
    out = subprocess.run(
        [sys.executable, "-c", code, str(project[0])],
        env=env,
        timeout=120,
        check=True,
        capture_output=True,
        text=True,
    )
    assert out.stdout.splitlines()[-1] == "['main_window'] 0"
