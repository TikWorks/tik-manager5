"""Fixtures for the PySide6 hub's tests: the sample project, a stand-in Maya, the window.

The tests run with Qt's offscreen platform, so they need no display. Without PySide6 (the
engine's own CI jobs) every hub test is skipped.
"""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
# The hub keeps project caches in the machine's cache folder; tests keep theirs apart.
os.environ["TIK_CACHE_DIR"] = tempfile.mkdtemp(prefix="tik-hub-test-cache-")
if not all(importlib.util.find_spec(name) for name in ("PySide6", "pytestqt")):
    # A skip raised here would be a collection error; ignoring the files skips them cleanly.
    collect_ignore_glob = ["test_*.py"]

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
SAMPLE = HERE / "sample_project.py"


#: User settings for a sample build that runs before the autouse fixture below (the
#: session's sample template): never the machine's own, which may name a real studio.
_PRIVATE = Path(tempfile.mkdtemp(prefix="tik-hub-test-user-"))


def _env() -> dict[str, str]:
    paths = [str(REPO / "src"), str(REPO / "bridge")]
    env = {**os.environ, "PYTHONPATH": os.pathsep.join(paths + [os.environ.get("PYTHONPATH", "")])}
    # Found on a PC whose real studio had people and roles: the sample build asked it,
    # and was refused "Create projects needs Admin". Isolated here as well.
    env["TIK_USER_SETTINGS"] = os.environ.get("TIK_USER_SETTINGS") or str(
        _PRIVATE / "settings.json"
    )
    env["TIK_INSTALL_DEFAULTS"] = os.environ.get("TIK_INSTALL_DEFAULTS") or str(
        _PRIVATE / "defaults.json"
    )
    env["TIK_LOCAL_FILES"] = os.environ.get("TIK_LOCAL_FILES") or str(_PRIVATE / "local-files")
    env.pop("TIK_STUDIO", None)
    return env


def sample(*args: str) -> dict:
    """Run ``sample_project.py`` with ``args`` and return what it printed (JSON)."""
    out = subprocess.run(
        [sys.executable, str(SAMPLE), *args],
        check=True,
        capture_output=True,
        text=True,
        env=_env(),
    ).stdout
    return json.loads(out) if out.strip() else {}


@pytest.fixture(autouse=True)
def _private_user_settings(tmp_path_factory, monkeypatch):
    """Engine settings: a user settings file of our own and no studio folder."""
    path = tmp_path_factory.mktemp("user-settings") / "settings.json"
    monkeypatch.setenv("TIK_USER_SETTINGS", str(path))
    monkeypatch.delenv("TIK_STUDIO", raising=False)
    # No installer-given default studio (TM5-172).
    monkeypatch.setenv("TIK_INSTALL_DEFAULTS", str(path.parent / "defaults.json"))
    monkeypatch.delenv("TIK_PLUGIN_PATH", raising=False)
    # Tracker sessions in trackers.json, never the real Keychain or keyring (TM5-146).
    monkeypatch.setenv("TIK_SECRET_STORE", "file")
    monkeypatch.setenv("TIK_USER_TEMPLATES", str(tmp_path_factory.mktemp("user-templates")))
    # Local work (decision 0014): a Local Cache Folder of our own, never the user's.
    monkeypatch.setenv("TIK_LOCAL_FILES", str(tmp_path_factory.mktemp("local-files")))


@pytest.fixture(autouse=True)
def opened_outside(monkeypatch) -> list[str]:
    """What the hub opened in other programs (a video player, Explorer, the browser): listed
    here, never really opened on the machine that runs the tests."""
    from PySide6.QtGui import QDesktopServices

    from tik_manager5_hub import actions, locate

    opened: list[str] = []

    def view(path, viewers):
        opened.append(path)
        return "the system viewer"

    monkeypatch.setattr(actions, "open_with_viewer", view)
    monkeypatch.setattr(actions, "reveal", opened.append)
    monkeypatch.setattr(locate, "reveal", opened.append)
    monkeypatch.setattr(
        QDesktopServices, "openUrl", lambda url: opened.append(url.toString()) or True
    )
    return opened


@pytest.fixture(autouse=True)
def _delete_leftover_widgets():
    """Delete every window and dialog a test left behind. Closed is not deleted: a settings
    dialog's combo boxes each keep a top-level popup, and every later ``apply_theme``
    restyles them all, so a long run slowed to a crawl."""
    yield
    if "PySide6.QtWidgets" not in sys.modules:
        return
    from PySide6.QtCore import QCoreApplication, QEvent
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance()
    if app is None:
        return
    for widget in QApplication.topLevelWidgets():
        widget.close()
        widget.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    app.processEvents()


@pytest.fixture(scope="session")
def sample_template(tmp_path_factory) -> tuple[Path, dict]:
    """The sample project, built once; tests copy it."""
    root = tmp_path_factory.mktemp("sample") / "demo"
    info = sample("build", str(root))
    return root, info


@pytest.fixture
def project(sample_template, tmp_path) -> tuple[Path, dict]:
    """A fresh copy of the sample project, with everyone's presence beating."""
    import shutil

    source, info = sample_template
    root = tmp_path / "demo"
    shutil.copytree(source, root)
    sample("heartbeat", str(root))
    # Absolute paths in the build's answer point at the template; re-root them.
    fixed = {
        k: (v.replace(str(source), str(root)) if isinstance(v, str) else v) for k, v in info.items()
    }
    return root, fixed


@pytest.fixture
def settings(tmp_path):
    from tik_manager5_hub.settings import HubSettings

    return HubSettings.load(tmp_path / "hub.json")


@pytest.fixture
def window(qtbot, settings):
    """The hub on the engine in this process, no project open."""
    from tik_manager5_hub.api import local_api
    from tik_manager5_hub.main_window import MainWindow

    api = local_api(read_max_age=0.0)  # other "machines" write in tests and are seen at once
    api.hello()
    win = MainWindow(api, settings, live_updates=False)
    qtbot.addWidget(win)
    win.resize(1440, 880)
    win.show()
    yield win
    win.background.shutdown()
    api.close_project()


@pytest.fixture
def fake_maya(tmp_path):
    """A stand-in Maya serving the hub from inside (``sample_project.py maya``)."""
    runtime = tmp_path / "maya-runtime"
    runtime.mkdir()
    process = subprocess.Popen(
        [sys.executable, str(SAMPLE), "maya", str(runtime)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
        env=_env(),
    )
    line = process.stdout.readline()
    assert line, "the stand-in Maya did not start"
    yield runtime
    process.stdin.close()
    process.wait(timeout=20)


class DialogDriver:
    """Answers the next dialogs the hub opens: fills fields, then presses the main button.

    ``answers`` is a list of ``{field: value}`` (or None to cancel), one per dialog.
    """

    def __init__(self, monkeypatch):
        from PySide6.QtCore import QEventLoop, QTimer
        from PySide6.QtWidgets import QDialog

        from tik_manager5_hub.views import dialogs

        self.answers: list[dict | None] = []
        self.seen: list = []
        driver = self

        def fake_exec(dialog):
            driver.seen.append(dialog)
            answer = driver.answers.pop(0) if driver.answers else {}
            if answer is None:
                return QDialog.DialogCode.Rejected
            for key, value in answer.items():
                if key.startswith("_"):
                    continue
                widget = dialog.fields[key]
                if hasattr(widget, "setPlainText"):
                    widget.setPlainText(value)
                elif hasattr(widget, "setChecked") and isinstance(value, bool):
                    widget.setChecked(value)
                elif hasattr(widget, "setEditText") and widget.isEditable():
                    widget.setEditText(value)
                elif hasattr(widget, "findData"):
                    widget.setCurrentIndex(widget.findData(value))
                else:
                    widget.setText(value)
            if callable(answer.get("_before")):
                answer["_before"](dialog)
            dialog.recheck()
            loop = QEventLoop()
            dialog.finished.connect(loop.quit)
            dialog.problem_shown.connect(lambda _text: loop.quit())
            dialog._on_ok()
            if dialog.result() == 0 and dialog.background is not None:
                QTimer.singleShot(30000, loop.quit)
                loop.exec()
            return dialog.result()

        monkeypatch.setattr(dialogs.FormDialog, "exec", fake_exec)


@pytest.fixture
def dialogs(monkeypatch) -> DialogDriver:
    return DialogDriver(monkeypatch)


@pytest.fixture(autouse=True)
def _log_folder(tmp_path_factory, monkeypatch):
    """Log files (TM5-162) go to a scratch folder, and no test leaves a handler behind."""
    monkeypatch.setenv("TIK_LOG_DIR", str(tmp_path_factory.mktemp("logs")))
    yield
    from tik_manager5.support import logs

    logs.shutdown()
